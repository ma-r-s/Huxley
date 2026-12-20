package org.huxley.keeper;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.database.Cursor;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.ContactsContract;
import android.telecom.TelecomManager;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * One conversation with Huxley per hold of the power button (T1.67).
 *
 * The phone's assistant session (AssistSession) starts this service on every
 * hold. It records from the press, plays a short rising tone once the server
 * answers, and decides on the phone when he has finished speaking (an
 * energy detector: the power button's release never reaches an app, so
 * silence ends the turn, as with Gemini). It talks over the Huxley voice
 * socket (docs/protocol.md): `ptt_start`, the audio, `ptt_stop`, then plays
 * the answer on the loudspeaker. It listens only on a press, after a
 * question too. A `phone.call` request is matched against the phone's own
 * contacts and dialled once the answer has been said.
 *
 * When Huxley can't take the press (no server, no voice session, an account
 * the provider refuses, no answer), the button goes to Gemini (AssistMode)
 * and Gemini opens, so he can still call people.
 *
 * Everything runs on one thread ("talk"). The mic, the speaker and the
 * socket each have their own threads and post to it; nothing on it blocks,
 * but for the Opus codecs' calls (a few ms a packet, at most ~0.35 s to
 * finish a press; a codec that breaks turns Opus off and ends in Gemini).
 * One tick every TICK_MS drives every timeout and the end of the session.
 */
public final class TalkService extends Service {
    static final String ACTION_PRESS = "org.huxley.keeper.PRESS";
    /** A conversation is open: the phone's own phrases wait (KeeperService). */
    static volatile boolean inSession;
    /** Only a stream is going on (a book, the radio): nobody is talking. */
    static volatile boolean onlyStream;
    private static volatile TalkService live;

    /** One of the phone's own phrases in a pause of the stream, if it still plays. */
    static boolean sayInStream(int clip, String name) {
        TalkService s = live;
        if (s == null || !onlyStream) return false;
        s.h.post(s.safe(() -> {
            if (s.sessionAt != 0 && s.streaming()) s.say(clip, name);
        }));
        return true;
    }

    private boolean streaming() {
        return streamActive && !ending && !listening && !awaitingAnswer && !modelSpeaking && callNumber == null;
    }

    private static final int SR = 24_000;
    private static final int FRAME = 480; // 20 ms
    private static final int CHUNK_FRAMES = 5; // 100 ms per audio message
    private static final int PROTOCOL = 2;
    private static final long TICK_MS = 250;

    // End of speech, tuned for an old man who pauses mid-sentence.
    private static final long SPEECH_START_MS = 160;
    private static final long END_SILENCE_MS = 2_000;
    private static final long NO_SPEECH_MS = 7_000;
    // A press this long into his words sends them; sooner, it starts over.
    private static final long PRESS_ENDS_MS = 1_500;
    // 99 % of his 679 walkie presses were under 11 s. In a room that never
    // goes quiet this is how long he waits for an answer.
    private static final long MAX_TURN_MS = 15_000;
    // No frames from the mic this long past the cap: it died under us.
    private static final long MIC_STUCK_MS = MAX_TURN_MS + 3_000;
    private static final double SPEECH_OVER_FLOOR_DB = 12;
    private static final double SILENCE_OVER_FLOOR_DB = 8;
    private static final double MIN_SPEECH_DB = -55;
    // Armed but not dialled by then: never.
    private static final long CALL_EXPIRES_MS = 20_000;
    // A stream with no sound this long is over (a new song has up to 10 s).
    private static final long STREAM_SILENT_MS = 15_000;
    // With a call to place it waits no longer than for a pause in speech.
    private static final long CALL_STREAM_WAIT_MS = 4_000;
    // The mic runs from the press (he talks straight away), but the tone
    // itself is in the recording: no speech detection over it.
    private static final long TONE_GUARD_MS = 350;
    // All-zero input this long: the system is silencing our capture.
    private static final long SILENCED_MS = 600;
    // No connection by then: the tone plays anyway (it is probably coming).
    private static final long TONE_WAIT_MS = 1_500;

    // From the press to a live voice session (hello, then CONVERSING).
    private static final long READY_TIMEOUT_MS = 6_000;
    // After ptt_stop: nothing at all this long is no answer.
    private static final long ANSWER_TIMEOUT_MS = 15_000;
    // The server's wait cue blips every 1.5 s until the answer: a gap this
    // long means it stopped (its 30 s cap) with no answer.
    private static final long CUE_GAP_MS = 5_000;
    // The server answers ptt_stop at once ("Enviado", within ~10 ms on a
    // good link). Nothing at all from it this long after we sent it: the
    // uplink died under us (a stalled mobile link took 40 s to show as a
    // closed socket, measured), so Gemini now, not after ANSWER_TIMEOUT_MS.
    private static final long ACK_WAIT_MS = 5_000;
    // A connect waits this long for the Opus self-test, then goes PCM.
    private static final long OPUS_WAIT_MS = 300;
    // The server dropped the press (silent, too short): an audio_clear and
    // then nothing this long. A refusal is an audio_clear and a clip.
    private static final long DROPPED_MS = 2_500;
    // Nothing playing this long after an answer: the session ends. Long
    // enough for a waiting reminder that fires at the turn's end to start.
    private static final long IDLE_GRACE_MS = 3_000;
    private static final long AFTER_SOUND_MS = 300;
    // model_speaking stayed true with nothing playing this long: the
    // provider stalled mid-answer.
    private static final long SPEAKING_STUCK_MS = 20_000;
    private static final long MAX_SESSION_MS = 4 * 60 * 60 * 1000L;

    // How long the button stays on Gemini after a failure the server check
    // can't see (it answers HTTP but can't take a press).
    private static final int REFUSED_HOLD_MIN = 30;
    private static final int NO_SESSION_HOLD_MIN = 10;
    private static final int NO_ANSWER_HOLD_MIN = 5;
    // The link dropped mid-conversation twice within LOST_WINDOW_MS: his
    // signal can't carry Huxley right now (the server check, a few bytes,
    // still passes), so the button goes to Gemini for a while.
    private static final long LOST_WINDOW_MS = 30 * 60_000L;
    private static final int LOST_HOLD_MIN = 10;
    // A call is dialled once he has heard who it is for: after the answer
    // spoken since the phone said yes, or this long after the last sound
    // if the model says nothing more.
    private static final long CALL_SAY_WAIT_MS = 8_000;

    private static final String CHANNEL = "talk";

    private Handler h;
    private Handler main;
    private KeeperLog log;
    private PowerManager.WakeLock wake;
    private AudioManager audio;
    private AudioFocusRequest focus;
    private Player player;
    private static final long AFTER_LOST_CHECK_MS = 8_000;
    /** What ends a fallback, once its phrase is said or he presses again. */
    private Runnable leave;
    private boolean leavingToGoogle;
    // Main thread writes; the talk thread reads (finishing).
    private volatile int lastStartId;
    // The start id of the last press the talk thread took (talk thread only).
    private int handledStartId;
    // Token of the session's own timers (tick, tone, hand-over), removed
    // together when it ends; presses and socket messages are never removed.
    private final Object timers = new Object();

    // The session (one socket, any number of presses).
    private WsClient ws;
    // Bumped on every connect and close: callbacks from an older socket are ignored.
    private int wsGen;
    private boolean connecting;
    private boolean helloOk;
    // Opus both ways (docs/protocol.md "Opus audio"): asked for in the URL
    // when this phone's codecs work, used once the hello confirms it.
    private boolean askedOpus;
    private boolean opus;
    private Opus.Decoder dec;
    private int decodeFails; // this session's
    private int decodeFailRun; // in a row, this socket
    private boolean breakOpus; // test builds: `opus_break` exists, every decode fails
    private long upBytes; // this session's, over all its sockets
    private long downBytes;
    private java.io.FileOutputStream heardDump; // test builds: what played
    // The server takes a press only once its voice session is up (state
    // CONVERSING); an IDLE one is started with wake_word.
    private boolean ready;
    private boolean wakeSent;
    private long readyDeadline;
    private long sessionAt;
    private int press;
    // Handing over to Gemini: nothing else may end the session meanwhile.
    private boolean ending;

    // The current press.
    private Mic mic;
    private boolean listening;
    private boolean pttSent;
    // Statuses since our ptt_start: the server sends one as it takes the
    // ptt_start and one as it takes the ptt_stop, in the order it reads
    // them, so an audio_clear before the second is the press's own
    // interrupt, never a drop or a refusal.
    private int statusSinceStart;
    private int framesSeen;
    private boolean stopPending;
    // Mic frames (PCM, 20 ms) held until the server takes the press: the
    // audio format is known only from its hello.
    private final List<byte[]> preHello = new ArrayList<>();
    private final ByteBuilder chunk = new ByteBuilder();
    private int chunkFrames;
    private Opus.Encoder enc; // this press's, on an Opus socket
    private boolean encFailed; // this press goes on as PCM
    private long micAt;
    private volatile long pressAt; // the last press, for the volume keys' log (read on the main thread)
    private volatile long ownVolumeAt; // when we last changed the volume ourselves
    private android.content.BroadcastReceiver volumeKeys; // during a session
    private long lastFrameAt;
    private double floorDb = -60;
    private double peakDb = -120;
    private boolean heardSignal;
    private long guardUntil;
    private long toneAt;
    private boolean tonePending;
    private long loudMs;
    private Quiet quiet; // once he has started talking
    private boolean speech;
    private long speechMs;

    // The answer.
    private boolean awaitingAnswer;
    private long pttStopAt;
    private long stopSentAt; // when ptt_stop went out (0: not yet)
    private long serverMsgAt; // the last message from the server
    private long clearedAt;
    private long sideAudioAt;
    private boolean modelSpeaking;
    private long speakingAt;
    private boolean streamActive;
    private long streamAt; // when it started
    private long lastAudioAt;
    private long idleSince;

    // A call the server asked for, dialled once the answer has been said.
    private String callId;
    private String callNumber;
    private String callName;
    private long callArmedAt;

    @Override
    public void onCreate() {
        super.onCreate();
        HandlerThread t = new HandlerThread("talk");
        t.start();
        h = new Handler(t.getLooper());
        main = new Handler(Looper.getMainLooper());
        log = new KeeperLog(this);
        Opus.prewarm(log);
        audio = getSystemService(AudioManager.class);
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Huxley", NotificationManager.IMPORTANCE_LOW));
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        lastStartId = startId;
        Notification n = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_fg)
                .setContentTitle("Huxley")
                .setOngoing(true)
                .build();
        try {
            startForeground(2, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                    | ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        } catch (RuntimeException e) {
            log.w("talk.fgs_failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
            try {
                // A service started for the foreground must enter it before
                // it stops, or the system kills the app (and the keeper).
                startForeground(2, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } catch (RuntimeException e2) {
                log.w("talk.fgs_failed_again err=" + e2.getClass().getSimpleName());
            }
            AssistSession.hideCurrent();
            if (AssistMode.set(this, false, "fgs_failed", log)) {
                WakeActivity.openGemini(this);
            } else {
                Tones.errorNow();
            }
            AssistMode.armRecheck(this);
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf(startId);
            return START_NOT_STICKY;
        }
        AssistSession.hideCurrent();
        if (intent != null && ACTION_PRESS.equals(intent.getAction())) {
            final int sid = startId;
            h.post(safe(() -> onPress(sid)));
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        h.post(safe(() -> finishSession("destroyed")));
        h.getLooper().quitSafely();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // ---- press ----

    private void onPress(int startId) {
        if (leave != null && !leavingToGoogle) {
            leave.run(); // "no signal", and he tries again: so do we (before this press's id)
        }
        handledStartId = startId;
        press++;
        pressAt = SystemClock.elapsedRealtime();
        log.i("talk.press n=" + press + " live=" + (ws != null && ready) + " stream=" + streamActive
                + " speaking=" + modelSpeaking + " vol=" + mediaVolume());
        if (sessionAt == 0) startSession();
        if (ending) { // handing over to Gemini: he needn't hear the rest
            if (leave != null) leave.run();
            return;
        }
        if (listening && speech && speechMs >= PRESS_ENDS_MS) {
            // He has spoken and presses again, unsure he was heard: that is
            // "I'm done". Starting over threw his question away.
            endListening("press");
            return;
        }
        if (listening) stopMic();
        player.clear();
        awaitingAnswer = false;
        clearedAt = sideAudioAt = idleSince = 0;
        disarmCall();
        toneAt = 0;
        if (ws == null && !connecting) {
            connect();
        } else if (!ready && readyDeadline == 0) {
            readyDeadline = SystemClock.elapsedRealtime() + READY_TIMEOUT_MS;
        }
        startListening();
        // The tone means "Huxley hears you": it waits for the server (at most
        // TONE_WAIT_MS), so in an outage he hears only Gemini's.
        if (ws != null) {
            playListenTone();
        } else {
            tonePending = true;
            final int n = press;
            h.postDelayed(safe(() -> {
                if (n == press && tonePending && sessionAt != 0 && !ending) playListenTone();
            }), timers, TONE_WAIT_MS);
        }
    }

    private void startSession() {
        sessionAt = SystemClock.elapsedRealtime();
        inSession = true;
        live = this;
        PhoneVoice.stop();
        lostAt = getSharedPreferences("talk", MODE_PRIVATE).getLong("lost_at", 0);
        ending = false;
        volumeFloor(); // a failure said before the tone (no signal, Gemini) must be heard
        watchVolumeKeys();
        upBytes = downBytes = 0;
        decodeFails = 0;
        breakOpus = false;
        if ("1".equals(getString(R.string.talk_inject))) {
            breakOpus = new File(getExternalFilesDir(null), "opus_break").isFile();
            try {
                heardDump = new java.io.FileOutputStream(new File(getExternalFilesDir(null), "heard.pcm"));
            } catch (IOException e) {
                heardDump = null;
            }
        }
        PowerManager pm = getSystemService(PowerManager.class);
        wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "huxley:talk");
        wake.acquire(MAX_SESSION_MS);
        player = new Player();
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(Player.ATTRS)
                .build();
        audio.requestAudioFocus(focus);
        h.postDelayed(safe(this::tick), timers, TICK_MS);
    }

    private void playListenTone() {
        tonePending = false;
        volumeFloor(); // he must hear that it listens, also after a wait for the server
        toneAt = SystemClock.elapsedRealtime();
        guardUntil = toneAt + Tones.LISTEN.length / 2 * 1000L / SR + TONE_GUARD_MS;
        player.write(Tones.LISTEN);
        buzz();
    }

    private void startListening() {
        listening = true;
        guardUntil = 0;
        idleSince = 0;
        peakDb = -120;
        heardSignal = false;
        pttSent = false;
        stopPending = false;
        stopSentAt = 0;
        framesSeen = 0;
        preHello.clear();
        dropUplink();
        encFailed = false;
        speech = false;
        loudMs = speechMs = 0;
        floorDb = getSharedPreferences("talk", MODE_PRIVATE).getFloat("floor_db", -60f);
        micAt = lastFrameAt = SystemClock.elapsedRealtime();
        if (ready) sendPttStart();
        mic = new Mic();
        mic.start();
        log.i("talk.listen n=" + press + " source=" + mic.source
                + " floor_db=" + Math.round(floorDb));
    }

    // ---- mic + end of speech ----

    private void onFrame(Mic from, byte[] pcm, double db, boolean zero) {
        if (from != mic || !listening) return;
        long now = SystemClock.elapsedRealtime();
        lastFrameAt = now;
        long t = now - micAt;
        framesSeen++;
        heardSignal |= !zero;
        if (pttSent) sendAudio(pcm);
        else preHello.add(pcm);
        // Counted in frames received, not time: a mic slow to start is not silenced.
        if (!heardSignal && framesSeen * 20L >= SILENCED_MS) {
            endListening("mic_silenced");
            return;
        }
        if (now < guardUntil) return;
        peakDb = Math.max(peakDb, db);
        if (!speech) {
            // The floor follows the room while nobody speaks (fast down, slow up).
            floorDb = db < floorDb ? db : floorDb + (db - floorDb) * 0.02;
            double on = Math.max(floorDb + SPEECH_OVER_FLOOR_DB, MIN_SPEECH_DB);
            loudMs = db > on ? loudMs + 20 : 0;
            if (loudMs >= SPEECH_START_MS) {
                speech = true;
                quiet = new Quiet(Math.max(floorDb + SILENCE_OVER_FLOOR_DB, MIN_SPEECH_DB - 4),
                        db, END_SILENCE_MS, 20);
                log.i("talk.speech_start at_ms=" + t + " floor_db=" + Math.round(floorDb));
                getSharedPreferences("talk", MODE_PRIVATE).edit()
                        .putFloat("floor_db", (float) Math.max(-75, Math.min(-35, floorDb))).apply();
            } else if (t >= NO_SPEECH_MS) {
                endListening("no_speech");
            }
            return;
        }
        speechMs += 20;
        if (quiet.done(db)) {
            endListening("silence");
        } else if (t >= MAX_TURN_MS) {
            endListening("max_length");
        }
    }

    private void endListening(String why) {
        if (!listening) return;
        tonePending = false; // nothing listens any more: no "I hear you" after this
        long t = SystemClock.elapsedRealtime() - micAt;
        stopMic();
        log.i("talk.end n=" + press + " why=" + why + " ms=" + t
                + " speech_ms=" + speechMs + " voice_db=" + (speech ? Math.round(quiet.voiceDb()) : 0) + " floor_db=" + Math.round(floorDb)
                + " peak_db=" + Math.round(peakDb) + " connected=" + ready + " vol=" + mediaVolume());
        if ("mic_silenced".equals(why) || "mic_failed".equals(why)) {
            // No usable mic (a call, another app, audioserver trouble). The
            // press is dropped by leaving; the session ends after the tone.
            preHello.clear();
            dropUplink();
            player.clear();
            // Silenced is another app or a call with the mic: no words over it.
            if ("mic_failed".equals(why)) say(R.raw.phone_lost, "lost");
            else player.write(Tones.ERROR);
            closeSocket();
            return;
        }
        if ("no_speech".equals(why)) {
            // Nothing to answer. The press is dropped by leaving (no
            // ptt_stop: the tone is in the recording, and the server's
            // silent-press check would commit it).
            preHello.clear();
            dropUplink();
            // He heard "I'm listening", so he must hear it end.
            player.write(Tones.BYE);
            closeSocket();
            return;
        }
        stopSentAt = 0;
        if (pttSent) {
            endUplink();
            send("{\"type\":\"ptt_stop\"}");
            stopSentAt = SystemClock.elapsedRealtime();
        } else {
            stopPending = true;
        }
        awaitingAnswer = true;
        pttStopAt = SystemClock.elapsedRealtime();
        clearedAt = sideAudioAt = 0;
    }

    private void stopMic() {
        listening = false;
        if (mic != null) mic.stop();
        mic = null;
    }

    private void sendPttStart() {
        // The server's decoder starts afresh at every ptt_start (also one
        // re-sent mid-press after its session restarted): so does our encoder.
        if (enc != null) enc.release();
        enc = null;
        send("{\"type\":\"ptt_start\"}");
        pttSent = true;
        statusSinceStart = 0;
        for (byte[] f : preHello) sendAudio(f);
        preHello.clear();
    }

    private boolean send(String m) {
        WsClient c = ws;
        return c != null && c.send(m);
    }

    /** One 20 ms mic frame to the server: an Opus packet, or PCM in JSON (100 ms each). */
    private void sendAudio(byte[] pcm) {
        if (opus && !encFailed) {
            try {
                if (enc == null) enc = new Opus.Encoder();
                WsClient c = ws;
                for (byte[] packet : enc.encode(pcm)) {
                    if (c != null) c.sendBinary(packet);
                }
                return;
            } catch (IOException | RuntimeException e) {
                // The server takes JSON audio on an Opus socket too.
                log.w("talk.opus_encode_failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
                encFailed = true;
                dropUplink();
            }
        }
        chunk.add(pcm);
        if (++chunkFrames >= CHUNK_FRAMES) {
            send(audioMessage(chunk.take()));
            chunkFrames = 0;
        }
    }

    /** Right before ptt_stop: the encoder's tail or the last partial chunk. */
    private void endUplink() {
        if (enc != null) {
            try {
                WsClient c = ws;
                for (byte[] packet : enc.finish()) {
                    if (c != null) c.sendBinary(packet);
                }
            } catch (RuntimeException e) {
                log.w("talk.opus_encode_failed at=finish err=" + e.getClass().getSimpleName());
            }
        }
        if (chunkFrames > 0) {
            send(audioMessage(chunk.take()));
            chunkFrames = 0;
        }
        dropUplink();
    }

    /** Forgets this press's unsent audio and its encoder. */
    private void dropUplink() {
        if (enc != null) enc.release();
        enc = null;
        chunk.reset();
        chunkFrames = 0;
    }

    /** An Opus packet of the server's audio. */
    private void onAudioPacket(byte[] packet) {
        if (sessionAt == 0 || ending) return;
        serverMsgAt = SystemClock.elapsedRealtime();
        boolean creating = false;
        byte[] pcm;
        try {
            // Decoded even while he talks: the decoder follows the server's stream.
            if (dec == null) {
                creating = true;
                dec = new Opus.Decoder();
                creating = false;
            }
            if (breakOpus) throw new IllegalStateException("test: opus_break");
            pcm = dec.decode(packet);
            decodeFailRun = 0;
        } catch (IOException | RuntimeException e) {
            decodeFails++;
            String err = e.getClass().getSimpleName() + " " + e.getMessage();
            if (decodeFails == 1) log.w("talk.opus_decode_failed err=" + err);
            dropDecoder();
            // A decoder that can't be made, or fails again and again, would
            // leave every answer silent while the server hears him: Opus off
            // for this process (the next press reconnects as PCM), Gemini now.
            if (creating || ++decodeFailRun >= 3) {
                Opus.disable("decode " + err);
                log.w("talk.opus_disabled run=" + decodeFailRun + " err=" + err);
                fallback("opus", 0);
            }
            return;
        }
        if (!listening) onAudio(pcm);
    }

    /** The server's audio, either format: to the speaker. */
    private void onAudio(byte[] pcm) {
        player.write(pcm);
        lastAudioAt = SystemClock.elapsedRealtime();
        // A wait cue, a refusal clip (anything before the server took
        // the ptt_stop belongs to what the press interrupted).
        if (awaitingAnswer && statusSinceStart >= 2) sideAudioAt = lastAudioAt;
        if (heardDump != null) {
            try {
                heardDump.write(pcm);
            } catch (IOException e) {
                heardDump = null;
            }
        }
    }

    private void dropDecoder() {
        if (dec != null) dec.release();
        dec = null;
    }

    private static String audioMessage(byte[] pcm) {
        return "{\"type\":\"audio\",\"data\":\"" + Base64.getEncoder().encodeToString(pcm) + "\"}";
    }

    // ---- socket ----

    private void connect() {
        connecting = true;
        readyDeadline = SystemClock.elapsedRealtime() + READY_TIMEOUT_MS;
        final String base = getString(R.string.talk_url);
        final String token = getString(R.string.talk_token);
        final int g = ++wsGen;
        new Thread(() -> {
            long t0 = SystemClock.elapsedRealtime();
            // Opus (~1/16th of the bytes) whenever this phone's codecs pass
            // their self-test (once per process, started with the app); PCM
            // while it hasn't answered.
            final boolean wantOpus = Opus.works(log, OPUS_WAIT_MS);
            final String url = wantOpus ? base + (base.contains("?") ? "&" : "?") + "audio=opus" : base;
            try {
                WsClient c = WsClient.connect(url, token, new WsClient.Listener() {
                    @Override
                    public void onText(String text) {
                        h.post(safe(() -> {
                            if (g == wsGen) onMessage(text);
                        }));
                    }

                    @Override
                    public void onBinary(byte[] data) {
                        h.post(safe(() -> {
                            if (g == wsGen) onAudioPacket(data);
                        }));
                    }

                    @Override
                    public void onClosed(String why) {
                        h.post(safe(() -> {
                            if (g == wsGen) onSocketClosed(why);
                        }));
                    }
                });
                long ms = SystemClock.elapsedRealtime() - t0;
                // From this thread: logged even when the press already gave
                // up on it, or a slow link would leave no trace.
                log.i("talk.ws_open ms=" + ms + " gen=" + g);
                h.post(safe(() -> onConnected(g, c, ms, wantOpus)));
            } catch (WsClient.Refused e) {
                long ms = SystemClock.elapsedRealtime() - t0;
                log.w("talk.connect_failed http=" + e.code + " ms=" + ms + " gen=" + g + " err=" + e.getMessage());
                h.post(safe(() -> onConnectFailed(g, e.getMessage(), e.code, ms)));
            } catch (IOException | RuntimeException e) {
                String why = e.getClass().getSimpleName() + (e.getMessage() == null ? "" : " " + e.getMessage());
                long ms = SystemClock.elapsedRealtime() - t0;
                log.w("talk.connect_failed http=-1 ms=" + ms + " gen=" + g + " err=" + why);
                h.post(safe(() -> onConnectFailed(g, why, -1, ms)));
            }
        }, "ws-connect").start();
    }

    private void onConnected(int g, WsClient c, long ms, boolean wantOpus) {
        if (g != wsGen || sessionAt == 0 || ending) {
            c.close(); // too late for its press (talk.ws_open said when)
            return;
        }
        connecting = false;
        askedOpus = wantOpus;
        ws = c;
        c.start(); // only now: its messages find `ws` set
        log.i("talk.connected ms=" + ms);
        if (tonePending) playListenTone();
    }

    private void onConnectFailed(int g, String why, int code, long ms) {
        if (g != wsGen) return;
        connecting = false;
        if (sessionAt == 0) return;
        // Refused by the server itself (a token, a busy slot): the HTTP
        // check can't see that, so Gemini keeps the button for a while.
        // Unreachable, or the tunnel with nothing behind it (5xx): the
        // check decides when it comes back.
        boolean refused = code >= 400 && code < 500;
        fallback(refused ? "upgrade_" + code : "connect_failed", refused ? REFUSED_HOLD_MIN : 0);
    }

    private void onMessage(String text) {
        if (sessionAt == 0 || ending) return;
        serverMsgAt = SystemClock.elapsedRealtime();
        JSONObject m;
        try {
            m = new JSONObject(text);
        } catch (JSONException e) {
            log.w("talk.bad_message");
            return;
        }
        switch (m.optString("type")) {
            case "hello":
                onHello(m);
                break;
            case "state":
                onState(m.optString("value"));
                break;
            case "audio":
                if (listening) break; // he is talking; the press already cleared what played
                onAudio(Base64.getDecoder().decode(m.optString("data")));
                break;
            case "audio_clear":
                // The server's encoder starts afresh after a clear: so does ours.
                dropDecoder();
                // While he talks there is nothing of the server's to clear
                // (the press did it), only our tone, which must stay.
                if (listening) break;
                player.clear();
                if (awaitingAnswer && statusSinceStart >= 2) clearedAt = SystemClock.elapsedRealtime();
                break;
            case "set_volume":
                setVolume(m.optInt("level", -1));
                break;
            case "model_speaking":
                modelSpeaking = m.optBoolean("value");
                // An answer delivered whole over this link (its end comes
                // after all its audio): the link carries Huxley again.
                if (!modelSpeaking && lostAt != 0) clearLost();
                if (modelSpeaking) {
                    awaitingAnswer = false;
                    idleSince = 0;
                    speakingAt = SystemClock.elapsedRealtime();
                }
                break;
            case "stream_started":
                streamActive = true;
                streamAt = SystemClock.elapsedRealtime();
                awaitingAnswer = false;
                log.i("talk.stream_started");
                break;
            case "stream_ended":
                streamActive = false;
                log.i("talk.stream_ended reason=" + m.optString("end_reason"));
                break;
            case "status":
                statusSinceStart++;
                log.i("talk.status " + m.optString("message"));
                break;
            case "server_event":
                String event = m.optString("event");
                if ("phone.call".equals(event)) onCall(m.optJSONObject("data"));
                else if ("phone.call_cancel".equals(event)) onCallCancel(m.optJSONObject("data"));
                break;
            default:
                break;
        }
    }

    private void onHello(JSONObject m) {
        int protocol = m.optInt("protocol");
        if (protocol != PROTOCOL) {
            log.w("talk.protocol_mismatch got=" + protocol);
            fallback("protocol", REFUSED_HOLD_MIN);
            return;
        }
        helloOk = true;
        JSONObject params = m.optJSONObject("audio_params");
        opus = askedOpus && params != null && "opus".equals(params.optString("format"));
        log.i("talk.hello persona=" + m.optString("current_persona") + " ready="
                + m.optBoolean("session_ready", true)
                + " audio=" + (opus ? "opus" : askedOpus ? "pcm_server" : "pcm"));
        try {
            JSONObject device = new JSONObject()
                    .put("shell", "native_app")
                    .put("app", "keeper-assistant")
                    .put("version", versionName());
            send(new JSONObject().put("type", "client_event").put("event", "device")
                    .put("data", device).toString());
        } catch (JSONException ignored) {
            // constant keys
        }
        reportVolume();
        reportBattery();
    }

    /** `state`: start an IDLE session; once CONVERSING, the press goes through. */
    private void onState(String value) {
        log.i("talk.state " + value);
        if ("IDLE".equals(value) && !wakeSent) {
            send("{\"type\":\"wake_word\"}");
            wakeSent = true;
            if (ready) {
                // The voice session dropped under us; the next press restarts it.
                ready = false;
            }
        } else if ("CONVERSING".equals(value) && !ready) {
            ready = true;
            wakeSent = false;
            readyDeadline = 0;
            if (listening || stopPending) {
                sendPttStart();
                if (stopPending) {
                    endUplink();
                    send("{\"type\":\"ptt_stop\"}");
                    stopPending = false;
                    stopSentAt = SystemClock.elapsedRealtime();
                }
            }
        }
    }

    private void onSocketClosed(String why) {
        boolean wasReady = ready;
        log.i("talk.closed why=" + why + " hello=" + helloOk + " ready=" + ready);
        boolean busy = listening || awaitingAnswer || modelSpeaking || streamActive || stopPending;
        clearSocketState();
        if (sessionAt == 0 || ending) return;
        if (!wasReady) {
            // Gemini only for a press that is waiting; otherwise (a stream
            // ended, the link dropped between turns) the tick just ends it.
            if (busy) fallback("closed_before_ready", 0);
        } else if (busy) {
            stopMic();
            player.clear();
            say(R.raw.phone_lost, "lost");
            if (lostAgain()) {
                boolean held = AssistMode.hold(this, LOST_HOLD_MIN, "lost_twice", log);
                AssistMode.armRecheck(this);
                log.w("talk.lost_twice gemini=" + held + " hold_min=" + LOST_HOLD_MIN);
            } else {
                Ticks.armAssist(this, AFTER_LOST_CHECK_MS); // once this session has ended
            }
        }
        // Otherwise nothing was going on; the tick ends the session.
    }

    private void closeSocket() {
        WsClient c = ws;
        clearSocketState();
        if (c != null) c.close();
    }

    private void clearSocketState() {
        if (ws != null) {
            upBytes += ws.bytesOut();
            downBytes += ws.bytesIn();
        }
        ws = null;
        askedOpus = opus = false;
        decodeFailRun = 0;
        dropDecoder();
        wsGen++;
        connecting = false;
        helloOk = ready = wakeSent = false;
        readyDeadline = 0;
        modelSpeaking = streamActive = stopPending = awaitingAnswer = false;
    }

    // ---- calls ----

    private void onCall(JSONObject data) {
        disarmCall();
        if (data == null) return;
        String id = data.optString("id");
        String asked = data.optString("name");
        String status;
        String name = null;
        String number = null;
        int score = 0;
        List<String> candidates = new ArrayList<>();
        if (checkSelfPermission(android.Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(android.Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            status = "no_permission";
        } else {
            ContactMatch.Result best = ContactMatch.match(readNumbers(), asked);
            score = best.score;
            if (best.names.isEmpty()) {
                status = "not_found";
            } else if (best.names.size() == 1) {
                Map.Entry<String, String> e = best.names.entrySet().iterator().next();
                name = e.getKey();
                if (best.sure()) {
                    status = "dialing";
                    number = e.getValue();
                } else {
                    // Part of the name, or a name that only sounds like it:
                    // the model asks him "¿Llamo a ...?" before anything rings.
                    status = "confirm";
                }
            } else {
                status = "ambiguous";
                candidates.addAll(best.names.keySet());
            }
        }
        log.i("talk.call status=" + status + " candidates=" + candidates.size() + " score=" + score);
        try {
            JSONObject r = new JSONObject().put("id", id).put("status", status);
            if (name != null) r.put("name", name);
            if (!candidates.isEmpty()) r.put("candidates", new JSONArray(candidates));
            // Not while he is talking: a request in flight from the turn his
            // new press replaced is answered, never dialled.
            if (send(new JSONObject().put("type", "client_event").put("event", "phone.call_result")
                    .put("data", r).toString()) && number != null && !listening) {
                callId = id;
                callName = name;
                callNumber = number;
                callArmedAt = SystemClock.elapsedRealtime();
            }
        } catch (JSONException ignored) {
            // constant keys
        }
    }

    /** The server gave up waiting for our answer and told the model no call: don't dial. */
    private void onCallCancel(JSONObject data) {
        if (data != null && callId != null && callId.equals(data.optString("id"))) {
            log.i("talk.call_cancelled");
            disarmCall();
        }
    }

    private void disarmCall() {
        callId = callName = callNumber = null;
    }

    private List<ContactMatch.Number> readNumbers() {
        List<ContactMatch.Number> out = new ArrayList<>();
        try (Cursor c = getContentResolver().query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                new String[] {
                    ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                    ContactsContract.CommonDataKinds.Phone.NUMBER,
                    ContactsContract.CommonDataKinds.Phone.IS_SUPER_PRIMARY,
                    ContactsContract.CommonDataKinds.Phone.TYPE
                },
                null, null, null)) {
            if (c == null) return out;
            while (c.moveToNext()) {
                int rank = c.getInt(2) == 1 ? 2
                        : c.getInt(3) == ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE ? 1 : 0;
                out.add(new ContactMatch.Number(c.getString(0), c.getString(1), rank));
            }
        } catch (RuntimeException e) {
            log.w("talk.contacts_failed err=" + e.getClass().getSimpleName());
        }
        return out;
    }

    /** True once the call is placed. */
    private boolean dial() {
        String number = callNumber;
        disarmCall();
        log.i("talk.dial");
        try {
            // From the background: placeCall, not an ACTION_CALL activity.
            getSystemService(TelecomManager.class).placeCall(Uri.fromParts("tel", number, null), new Bundle());
            return true;
        } catch (RuntimeException e) {
            log.w("talk.dial_failed err=" + e.getClass().getSimpleName());
            return false;
        }
    }

    // ---- the tick: timeouts and the end of the session ----

    private void tick() {
        if (sessionAt == 0) return;
        // The next tick first: a failure below must not stop the clock.
        h.postDelayed(safe(this::tick), timers, TICK_MS);
        long now = SystemClock.elapsedRealtime();
        onlyStream = streaming();
        WsClient c = ws;
        if (c != null) c.checkStall();
        int mode = audio.getMode();
        // Also while a failure is being said: no words, and no Gemini, over his call.
        if (callNumber == null && (mode == AudioManager.MODE_RINGTONE
                || mode == AudioManager.MODE_IN_CALL || mode == AudioManager.MODE_IN_COMMUNICATION)) {
            log.i("talk.phone_busy mode=" + mode);
            finishSession("phone_busy");
            return;
        }
        if (now - sessionAt > MAX_SESSION_MS) {
            finishSession("max_session");
            return;
        }
        if (!ending) {
            if (!ready && readyDeadline != 0 && now > readyDeadline) {
                readyDeadline = 0;
                if (helloOk) fallback("no_session", NO_SESSION_HOLD_MIN);
                else fallback("no_hello", 0);
            } else {
                if (listening && now - lastFrameAt > MIC_STUCK_MS - MAX_TURN_MS) endListening("mic_failed");
                if (awaitingAnswer) checkAnswer(now);
                if (!ending) checkSpeaking(now);
                if (!ending) checkIdle(now);
            }
        }
    }

    /** model_speaking with nothing playing for long: the provider stalled. */
    private void checkSpeaking(long now) {
        if (!modelSpeaking || streamActive || !player.drained()) return;
        if (now - Math.max(lastAudioAt, speakingAt) < SPEAKING_STUCK_MS) return;
        log.w("talk.speaking_stuck");
        modelSpeaking = false;
        say(R.raw.phone_lost, "lost");
        closeSocket(); // the session ends once it has been said
    }

    /** After ptt_stop, until the answer starts: what the server did instead. */
    private void checkAnswer(long now) {
        if (clearedAt != 0 && sideAudioAt < clearedAt) {
            if (now - clearedAt > DROPPED_MS) {
                // Dropped by the server (silent, too short, the session lost).
                log.i("talk.press_dropped");
                awaitingAnswer = false;
                player.write(Tones.BYE);
                closeSocket();
            }
            return;
        }
        if (clearedAt != 0) {
            // The refusal clip ("I can't right now"): the provider refuses
            // the account. Gemini, once he has heard it.
            if (player.drained() && now - sideAudioAt > 1_000) {
                log.w("talk.refused");
                awaitingAnswer = false;
                fallback("refused", REFUSED_HOLD_MIN);
            }
            return;
        }
        if (stopSentAt != 0 && serverMsgAt < stopSentAt && now - stopSentAt > ACK_WAIT_MS) {
            log.w("talk.no_ack ms=" + (now - stopSentAt) + " silent_ms=" + (now - serverMsgAt));
            awaitingAnswer = false;
            fallback("no_ack", NO_ANSWER_HOLD_MIN);
            return;
        }
        long last = Math.max(pttStopAt, sideAudioAt);
        if (now - last > (sideAudioAt == 0 ? ANSWER_TIMEOUT_MS : CUE_GAP_MS)) {
            log.w("talk.no_answer cues=" + (sideAudioAt != 0));
            awaitingAnswer = false;
            fallback("no_answer", NO_ANSWER_HOLD_MIN);
        }
    }

    /** Ends the session once nothing is listening, waiting, speaking or playing. */
    private void checkIdle(long now) {
        if (callNumber != null && now - callArmedAt > CALL_EXPIRES_MS) {
            // He isn't waiting for it any more. On 2026-12-13 one was held
            // back by a stream that never ended, and rang out by itself
            // five minutes later.
            log.w("talk.call_expired s=" + (now - callArmedAt) / 1000);
            disarmCall();
            say(R.raw.phone_call_failed, "call_failed");
            return;
        }
        if (streamActive && !listening && !awaitingAnswer && !modelSpeaking
                && now - Math.max(Math.max(lastAudioAt, speakingAt), streamAt) > (callNumber != null ? CALL_STREAM_WAIT_MS : STREAM_SILENT_MS)
                && player.drained()) {
            // The server never said it ended. Nothing plays: a call must
            // not wait for it, nor the session stay open.
            streamActive = false;
            log.w("talk.stream_silent");
        }
        if (listening || awaitingAnswer || modelSpeaking || streamActive || stopPending || tonePending) {
            idleSince = 0;
            return;
        }
        if (!player.drained() || now - lastAudioAt < AFTER_SOUND_MS) {
            idleSince = 0;
            return;
        }
        if (callNumber != null) {
            // Not before "Llamando a ..." has been said: a short "Un momento"
            // can end before the phone's yes, and the call would cut in.
            if (speakingAt <= callArmedAt && now - Math.max(callArmedAt, lastAudioAt) < CALL_SAY_WAIT_MS) {
                return;
            }
            closeSocket();
            if (dial()) {
                finishSession("call");
            } else {
                say(R.raw.phone_call_failed, "call_failed"); // he heard "calling": never silence
            }
            return;
        }
        // After a question too: it listens only when he presses (Mario,
        // 2026-12-13). Opening the mic by itself heard the room, not him.
        if (idleSince == 0) idleSince = now;
        if (ws != null && now - idleSince < IDLE_GRACE_MS) return;
        finishSession("idle");
    }

    /** Felt in his hand with the tone: it is listening, even with a TV on. */
    private void buzz() {
        try {
            getSystemService(Vibrator.class).vibrate(
                    VibrationEffect.createOneShot(80, VibrationEffect.DEFAULT_AMPLITUDE));
        } catch (RuntimeException e) {
            log.w("talk.buzz_failed err=" + e.getClass().getSimpleName());
        }
    }

    /**
     * The volume keys sit just above the power button: his fingers take the
     * media volume (what the tones and answers play at) down to nothing
     * several times a day, and he can't see it. Every press starts at the
     * press level at least (Volume.pressIndex), unmuted, before the tone.
     */
    private void volumeFloor() {
        try {
            int max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
            android.content.SharedPreferences p = getSharedPreferences("talk", MODE_PRIVATE);
            int voice = p.getInt("voice_level", -1);
            long age = System.currentTimeMillis() - p.getLong("voice_at", 0);
            int floor = Volume.pressIndex(voice, age, max);
            // A muted stream reads 0: unmuted first, it is back where he had it.
            boolean muted = audio.isStreamMute(AudioManager.STREAM_MUSIC);
            if (muted) {
                ownVolumeAt = SystemClock.elapsedRealtime();
                audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_UNMUTE, 0);
            }
            int cur = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
            if (cur >= floor && !muted) return;
            if (cur < floor) {
                ownVolumeAt = SystemClock.elapsedRealtime();
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, floor, 0);
            }
            log.i("talk.volume_floor was=" + cur + " muted=" + muted + " now=" + Math.max(cur, floor) + " max=" + max
                    + " voice=" + voice + (voice >= 0 ? " voice_age_min=" + age / 60_000 : ""));
            reportVolume(); // mid-session the server would step "louder" from the old level
        } catch (RuntimeException e) {
            log.w("talk.volume_floor_failed err=" + e.getClass().getSimpleName());
        }
    }

    /**
     * Every change of the media volume while he uses it, with the time since
     * his press: whether his fingers are on the volume keys as he presses
     * (the keys sit just above the power button), and whether they undo
     * volumeFloor before the tone. Ours are logged too, as talk.volume_floor.
     */
    private void watchVolumeKeys() {
        if (volumeKeys != null) return;
        volumeKeys = new android.content.BroadcastReceiver() {
            @Override
            public void onReceive(Context c, Intent i) {
                if (i.getIntExtra("android.media.EXTRA_VOLUME_STREAM_TYPE", -1) != AudioManager.STREAM_MUSIC) return;
                long now = SystemClock.elapsedRealtime();
                long ms = pressAt == 0 ? -1 : now - pressAt;
                // Ours fire the same broadcast; Android may merge quick steps into one.
                String by = now - ownVolumeAt < 1_000 ? " by=us" : "";
                if ("android.media.STREAM_MUTE_CHANGED_ACTION".equals(i.getAction())) {
                    log.i("talk.volume_key muted=" + i.getBooleanExtra("android.media.EXTRA_STREAM_VOLUME_MUTED", false)
                            + " ms=" + ms + by);
                } else {
                    int to = i.getIntExtra("android.media.EXTRA_VOLUME_STREAM_VALUE", -1);
                    int was = i.getIntExtra("android.media.EXTRA_PREV_VOLUME_STREAM_VALUE", -1);
                    if (to != was) log.i("talk.volume_key now=" + to + " was=" + was + " ms=" + ms + by);
                }
            }
        };
        IntentFilter f = new IntentFilter("android.media.VOLUME_CHANGED_ACTION");
        f.addAction("android.media.STREAM_MUTE_CHANGED_ACTION");
        try {
            registerReceiver(volumeKeys, f, Context.RECEIVER_NOT_EXPORTED);
        } catch (RuntimeException e) {
            volumeKeys = null;
            log.w("talk.volume_keys_failed err=" + e.getClass().getSimpleName());
        }
    }

    private void unwatchVolumeKeys() {
        if (volumeKeys == null) return;
        try {
            unregisterReceiver(volumeKeys);
        } catch (IllegalArgumentException ignored) {
            // already gone with the service
        }
        volumeKeys = null;
    }

    /** "cur/max" of the media volume, "?" if it can't be read: for the logs. */
    private String mediaVolume() {
        try {
            return audio.getStreamVolume(AudioManager.STREAM_MUSIC) + "/"
                    + audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                    + (audio.isStreamMute(AudioManager.STREAM_MUSIC) ? "m" : "");
        } catch (RuntimeException e) {
            return "?";
        }
    }

    /**
     * The server's set_volume: the media volume Huxley plays at, never below
     * the floor. Kept as his word for 12 h: a press lifts the volume to it,
     * quieter or louder than usual (volumeFloor, Volume.pressIndex).
     */
    private void setVolume(int level) {
        if (level < 0) return;
        int max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        int index = Volume.index(level, max);
        getSharedPreferences("talk", MODE_PRIVATE).edit().putInt("voice_level", Math.min(100, level))
                .putLong("voice_at", System.currentTimeMillis()).apply();
        try {
            ownVolumeAt = SystemClock.elapsedRealtime();
            audio.setStreamVolume(AudioManager.STREAM_MUSIC, index, 0);
            log.i("talk.volume level=" + level + " index=" + index + " max=" + max);
            reportVolume(); // the floor may have changed it: "louder" steps from what it is
        } catch (RuntimeException e) {
            log.w("talk.volume_failed level=" + level + " err=" + e.getClass().getSimpleName());
        }
    }

    /**
     * The battery, as the keeper's report (`phone.status`) but over this
     * socket: "¿cuánta batería?" is known at once, even right after the
     * server restarted (the keeper's own reports come every 15 min).
     */
    private void reportBattery() {
        Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (b == null) return;
        int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
        int scale = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
        if (level < 0 || scale <= 0) return;
        try {
            JSONObject d = new JSONObject()
                    .put("schema", 1)
                    .put("reason", "press")
                    .put("pct", level * 100 / scale)
                    .put("plugged", KeeperService.pluggedName(b.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1)))
                    .put("battery", KeeperService.statusName(b.getIntExtra(BatteryManager.EXTRA_STATUS, -1)));
            send(new JSONObject().put("type", "client_event").put("event", "phone.status")
                    .put("data", d).toString());
        } catch (JSONException ignored) {
            // constant keys
        }
    }

    /** The media volume as the server's 0-100, so its "louder" steps from what it really is. */
    private void reportVolume() {
        int max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        int cur = audio.getStreamVolume(AudioManager.STREAM_MUSIC);
        if (max <= 0) return;
        try {
            send(new JSONObject().put("type", "client_event").put("event", "system.volume")
                    .put("data", new JSONObject().put("level", (cur * 100 + max / 2) / max)).toString());
        } catch (JSONException ignored) {
            // constant keys
        }
    }

    // The last time the link dropped mid-conversation (wall clock), 0 if
    // not since a good answer. Kept in prefs: the process may not live
    // between his presses.
    private long lostAt;

    private boolean lostAgain() {
        android.content.SharedPreferences p = getSharedPreferences("talk", MODE_PRIVATE);
        long now = System.currentTimeMillis();
        long was = p.getLong("lost_at", 0);
        boolean again = was != 0 && now - was < LOST_WINDOW_MS && now >= was;
        lostAt = again ? 0 : now;
        p.edit().putLong("lost_at", lostAt).apply();
        return again;
    }

    private void clearLost() {
        lostAt = 0;
        getSharedPreferences("talk", MODE_PRIVATE).edit().putLong("lost_at", 0).apply();
    }

    /**
     * Huxley can't take this press. He is told in words (a sound means
     * nothing to him) and then:
     * - no signal: that is all. Gemini needs it too, and the button stays
     *   Huxley's, so the next press works as soon as there is some;
     * - otherwise the button goes to Gemini (for `holdMin` minutes at
     *   least, when the server check can't see the problem) and Gemini
     *   opens on the unlocked phone, so he can still call. Nothing is said
     *   first if he hasn't heard our tone: Gemini's is then the first.
     * The button moves only once it has been said: a press meanwhile comes
     * here (onPress), not to a Gemini that our words would talk over.
     */
    private void fallback(String why, int holdMin) {
        if (sessionAt == 0 || ending) return;
        ending = true;
        stopMic();
        closeSocket();
        disarmCall();
        if (player != null) player.clear();
        tonePending = false;
        boolean signal = Net.up(this);
        boolean google = signal && AssistMode.canHandOver(this);
        boolean heardTone = toneAt != 0;
        log.w("talk.fallback why=" + why + " heard_tone=" + heardTone + " signal=" + signal
                + " gemini=" + google + " hold_min=" + holdMin);
        long ms = !signal ? say(R.raw.phone_no_signal, "no_signal")
                : !google ? say(R.raw.phone_try_later, "try_later")
                : heardTone ? say(R.raw.phone_handover, "handover") : 0;
        leavingToGoogle = google;
        leave = () -> {
            leave = null;
            if (google) {
                if (holdMin > 0) AssistMode.hold(this, holdMin, "press_" + why, log);
                else AssistMode.set(this, false, "press_" + why, log);
                WakeActivity.openGemini(this);
            }
            AssistMode.armRecheck(this);
            finishSession("fallback");
        };
        h.postDelayed(safe(() -> {
            if (leave != null) leave.run();
        }), timers, ms + 200);
    }

    /** One of the phone's own phrases, in this session's player. Returns how long it lasts. */
    private long say(int clip, String name) {
        byte[] pcm = new byte[0];
        try (java.io.InputStream in = getResources().openRawResource(clip)) {
            pcm = Wav.pcm(in.readAllBytes());
        } catch (IOException | RuntimeException e) {
            log.w("talk.say_failed clip=" + name + " err=" + e.getClass().getSimpleName());
        }
        if (pcm.length == 0 || player == null) {
            if (player != null) player.write(Tones.ERROR);
            else Tones.errorNow();
            return 700;
        }
        log.i("talk.say clip=" + name);
        player.write(pcm);
        return pcm.length / 2 * 1000L / SR;
    }

    private void finishSession(String why) {
        if (sessionAt == 0) return;
        stopMic();
        closeSocket();
        dropUplink();
        log.i("talk.done why=" + why + " presses=" + press + " s=" + (SystemClock.elapsedRealtime() - sessionAt) / 1000
                + " up_kb=" + upBytes / 1024 + " down_kb=" + downBytes / 1024
                + (decodeFails > 0 ? " decode_fails=" + decodeFails : ""));
        if (heardDump != null) {
            try {
                heardDump.close();
            } catch (IOException ignored) {
                // test builds only
            }
            heardDump = null;
        }
        disarmCall();
        unwatchVolumeKeys();
        sessionAt = 0;
        inSession = onlyStream = false;
        live = null;
        press = 0;
        ending = tonePending = false;
        leave = null;
        if (player != null) player.release();
        player = null;
        if (focus != null) audio.abandonAudioFocusRequest(focus);
        focus = null;
        if (wake != null && wake.isHeld()) wake.release();
        wake = null;
        h.removeCallbacksAndMessages(timers);
        final int id = handledStartId;
        // On the main thread: a hold that came after the last press this
        // thread took has a newer id (its press is queued here, and starts
        // the next session), so the service stays. Not lastStartId: a hold
        // whose start ran before this point would be stopped with its press
        // still in the queue.
        main.post(() -> {
            if (id != lastStartId) return;
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf(id);
        });
    }

    /** Runs `r` on the talk thread's terms: a failure ends in Gemini or a sound, never in a dead app. */
    private Runnable safe(Runnable r) {
        return () -> {
            try {
                r.run();
            } catch (RuntimeException e) {
                onCrash(e);
            }
        };
    }

    private void onCrash(RuntimeException e) {
        StackTraceElement[] st = e.getStackTrace();
        log.w("talk.crash err=" + e.getClass().getSimpleName() + " " + e.getMessage()
                + " at=" + (st.length > 0 ? st[0] : "?"));
        if (sessionAt == 0) return;
        try {
            if (ending) finishSession("crash");
            else fallback("crash", 0);
        } catch (RuntimeException e2) {
            log.w("talk.crash_again err=" + e2.getClass().getSimpleName());
            Tones.errorNow();
            try {
                finishSession("crash");
            } catch (RuntimeException ignored) {
                // the session is lost; the next hold starts a new one
                unwatchVolumeKeys();
                sessionAt = 0;
                inSession = onlyStream = false;
                live = null;
            }
        }
    }

    private String versionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "?";
        }
    }

    // ---- pieces ----

    /** The microphone (or, in a test build, a WAV file) in 20 ms frames, to the talk thread. */
    private final class Mic {
        final String source;
        private volatile boolean running = true;
        private final Thread thread;

        Mic() {
            File inject = new File(getExternalFilesDir(null), "inject.wav");
            boolean useFile = "1".equals(getString(R.string.talk_inject)) && inject.isFile();
            source = useFile ? "file" : "mic";
            thread = new Thread(useFile ? () -> runFile(inject) : this::runMic, "mic");
        }

        void start() {
            thread.start();
        }

        void stop() {
            running = false;
        }

        private void failed(String line) {
            log.w(line);
            h.post(safe(() -> {
                if (mic == Mic.this && listening) endListening("mic_failed");
            }));
        }

        private void runMic() {
            int min = AudioRecord.getMinBufferSize(SR, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            AudioRecord rec = null;
            try {
                rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SR,
                        AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, FRAME * 2 * 10));
                rec.startRecording();
            } catch (RuntimeException e) {
                if (rec != null) rec.release();
                failed("talk.mic_failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
                return;
            }
            byte[] buf = new byte[FRAME * 2];
            try {
                while (running) {
                    int off = 0;
                    while (off < buf.length && running) {
                        int r = rec.read(buf, off, buf.length - off);
                        if (r <= 0) throw new IOException("read " + r);
                        off += r;
                    }
                    if (!running) break;
                    deliver(buf.clone());
                }
            } catch (IOException e) {
                failed("talk.mic_read_failed " + e.getMessage());
            } finally {
                try {
                    rec.stop();
                } catch (RuntimeException ignored) {
                    // already dead
                }
                rec.release();
            }
        }

        /** Test builds: plays inject.wav (24 kHz mono 16-bit) into the turn in real time, then silence. */
        private void runFile(File f) {
            byte[] buf = new byte[FRAME * 2];
            long next = SystemClock.elapsedRealtime();
            try (InputStream in = new FileInputStream(f)) {
                if (in.skip(44) != 44) throw new IOException("short file");
                while (running) {
                    int off = 0;
                    while (off < buf.length) {
                        int r = in.read(buf, off, buf.length - off);
                        if (r <= 0) break;
                        off += r;
                    }
                    for (int i = off; i < buf.length; i++) buf[i] = 0;
                    next += 20;
                    long wait = next - SystemClock.elapsedRealtime();
                    if (wait > 0) SystemClock.sleep(wait);
                    deliver(buf.clone());
                }
            } catch (IOException e) {
                failed("talk.inject_failed " + e.getMessage());
            }
        }

        private void deliver(byte[] pcm) {
            double sum = 0;
            boolean zero = true;
            for (int i = 0; i + 1 < pcm.length; i += 2) {
                short v = (short) ((pcm[i] & 0xFF) | (pcm[i + 1] << 8));
                zero &= v == 0;
                double s = v / 32768.0;
                sum += s * s;
            }
            double db = 10 * Math.log10(sum / (pcm.length / 2.0) + 1e-12);
            final boolean z = zero;
            h.post(safe(() -> onFrame(Mic.this, pcm, db, z)));
        }
    }

    /** The loudspeaker: answers, streams and tones, in order, on their own thread. */
    private static final class Player {
        static final AudioAttributes ATTRS = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build();

        private static final class Chunk {
            final byte[] pcm;
            final int gen;

            Chunk(byte[] pcm, int gen) {
                this.pcm = pcm;
                this.gen = gen;
            }
        }

        private final AudioTrack track;
        private final LinkedBlockingQueue<Chunk> queue = new LinkedBlockingQueue<>();
        private final AtomicInteger queued = new AtomicInteger();
        private final Thread thread;
        private volatile boolean running = true;
        // When everything handed to the track so far will have played
        // (elapsedRealtime), from durations: no reliance on the playhead.
        private volatile long endAt;
        // A chunk from before the last clear() is never played.
        private volatile int generation;

        Player() {
            int min = AudioTrack.getMinBufferSize(SR, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
            track = new AudioTrack.Builder()
                    .setAudioAttributes(ATTRS)
                    .setAudioFormat(new AudioFormat.Builder()
                            .setSampleRate(SR)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .build())
                    .setBufferSizeInBytes(Math.max(min, SR / 5 * 2))
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build();
            track.play();
            thread = new Thread(this::run, "speaker");
            thread.start();
        }

        void write(byte[] pcm) {
            queued.incrementAndGet();
            queue.add(new Chunk(pcm, generation));
        }

        /** Drops everything not yet heard. */
        void clear() {
            generation++;
            List<Chunk> dropped = new ArrayList<>();
            queue.drainTo(dropped);
            queued.addAndGet(-dropped.size());
            track.pause();
            track.flush();
            endAt = 0;
            track.play();
        }

        boolean drained() {
            return queued.get() == 0 && SystemClock.elapsedRealtime() >= endAt + 150;
        }

        void release() {
            running = false;
            queue.clear();
            thread.interrupt();
        }

        private void run() {
            try {
                while (running) {
                    Chunk c = queue.take();
                    if (c.gen == generation) {
                        endAt = Math.max(endAt, SystemClock.elapsedRealtime()) + c.pcm.length / 2 * 1000L / SR;
                    }
                    queued.decrementAndGet();
                    int off = 0;
                    while (off < c.pcm.length && running && c.gen == generation) {
                        int w = track.write(c.pcm, off, c.pcm.length - off);
                        if (w <= 0) break;
                        off += w;
                    }
                }
            } catch (InterruptedException ignored) {
                // released
            } finally {
                track.stop();
                track.release();
            }
        }
    }

    /** A growable byte buffer for 100 ms audio chunks. */
    private static final class ByteBuilder {
        private byte[] buf = new byte[FRAME * 2 * CHUNK_FRAMES];
        private int n;

        void add(byte[] b) {
            if (n + b.length > buf.length) {
                byte[] nb = new byte[Math.max(buf.length * 2, n + b.length)];
                System.arraycopy(buf, 0, nb, 0, n);
                buf = nb;
            }
            System.arraycopy(b, 0, buf, n, b.length);
            n += b.length;
        }

        byte[] take() {
            byte[] out = new byte[n];
            System.arraycopy(buf, 0, out, 0, n);
            n = 0;
            return out;
        }

        void reset() {
            n = 0;
        }
    }

    static void press(Context ctx) {
        ctx.startForegroundService(new Intent(ctx, TalkService.class).setAction(ACTION_PRESS));
    }
}
