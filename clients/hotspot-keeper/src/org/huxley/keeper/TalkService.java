package org.huxley.keeper;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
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
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.ContactsContract;
import android.telecom.TelecomManager;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.LinkedBlockingQueue;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * One conversation with Huxley per hold of the power button (T1.67).
 *
 * The phone's assistant session (AssistSession) starts this service on every
 * hold. It plays a short rising tone, listens, and decides on the phone when
 * the user has finished speaking (an energy detector: the power button's
 * release never reaches an app, so silence ends the turn, as with Gemini).
 * Meanwhile it opens the Huxley voice socket (docs/protocol.md) and sends
 * `ptt_start`, the audio, `ptt_stop`, then plays the answer on the
 * loudspeaker. A radio or book keeps playing until it ends or the next hold.
 * A `phone.call` request is matched against the phone's own contacts and
 * dialled once the answer has been said. With no server in 5 s it hands
 * over to Gemini, so he can still call people.
 *
 * Everything runs on one thread ("talk"); the mic, the socket's reader and
 * the speaker each have their own and post to it.
 */
public final class TalkService extends Service {
    static final String ACTION_PRESS = "org.huxley.keeper.PRESS";

    private static final int SR = 24_000;
    private static final int FRAME = 480; // 20 ms
    private static final int CHUNK_FRAMES = 5; // 100 ms per audio message
    private static final int PROTOCOL = 2;

    // End of speech, tuned for an old man who pauses mid-sentence.
    private static final long SPEECH_START_MS = 160;
    private static final long END_SILENCE_MS = 2_000;
    private static final long NO_SPEECH_MS = 7_000;
    // After an answer that ends in a question: the mic opens again (with
    // the same tone) for this long, so he can just answer it.
    private static final long FOLLOW_NO_SPEECH_MS = 6_000;
    private static final int MAX_FOLLOW_UPS = 3;
    // The mic runs from the press (he talks straight away), but the first
    // part is the tone itself: no speech detection over it.
    private static final long TONE_GUARD_MS = 350;
    // All-zero input this long: the system is silencing our capture.
    private static final long SILENCED_MS = 600;
    private static final long MAX_TURN_MS = 30_000;
    private static final double SPEECH_OVER_FLOOR_DB = 12;
    private static final double SILENCE_OVER_FLOOR_DB = 8;
    private static final double MIN_SPEECH_DB = -55;

    // From the press to a live voice session (hello, then CONVERSING; the
    // server's first connection of a while opens one with OpenAI).
    private static final long HELLO_TIMEOUT_MS = 6_000;
    private static final long ANSWER_TIMEOUT_MS = 15_000;
    // Nothing playing this long after an answer: the session ends. Long
    // enough for a waiting reminder that fires at the turn's end to start.
    private static final long IDLE_GRACE_MS = 3_000;
    private static final long FOLLOW_GRACE_MS = 300;
    private static final long MAX_SESSION_MS = 4 * 60 * 60 * 1000L;

    // No connection by then: the tone plays anyway (it is probably coming).
    private static final long TONE_WAIT_MS = 1_500;
    private static final String CHANNEL = "talk";

    private Handler h;
    private KeeperLog log;
    private PowerManager.WakeLock wake;
    private AudioManager audio;
    private AudioFocusRequest focus;
    private Player player;

    // The session (one socket, any number of presses).
    private WsClient ws;
    // Bumped on every connect and close: callbacks from an older socket are ignored.
    private int wsGen;
    private boolean connecting;
    private boolean helloOk;
    // The server takes a press only once its voice session is up
    // (state CONVERSING); an IDLE one is started with wake_word.
    private boolean ready;
    private boolean wakeSent;
    private long sessionAt;
    private int press;

    // The current press.
    private Mic mic;
    private boolean listening;
    private boolean pttSent;
    private boolean stopPending;
    private final List<String> preHello = new ArrayList<>();
    private final ByteBuilder chunk = new ByteBuilder();
    private int chunkFrames;
    private long micAt;
    private double floorDb = -60;
    private double peakDb = -120;
    private boolean heardSignal;
    private boolean followUp;
    private int followUps;
    private long noSpeechMs = NO_SPEECH_MS;
    private long guardUntil;
    private long toneAt;
    private boolean tonePending;
    private long loudMs;
    private long quietMs;
    private boolean speech;
    private long speechMs;

    // The answer.
    private boolean awaitingAnswer;
    private long pttStopAt;
    private boolean modelSpeaking;
    private boolean streamActive;
    private long lastAudioAt;
    private String callNumber;
    private String callName;
    private String lastAssistant;
    private long idleSince;

    @Override
    public void onCreate() {
        super.onCreate();
        HandlerThread t = new HandlerThread("talk");
        t.start();
        h = new Handler(t.getLooper());
        log = new KeeperLog(this);
        audio = getSystemService(AudioManager.class);
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Huxley", NotificationManager.IMPORTANCE_LOW));
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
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
            stopSelf();
            return START_NOT_STICKY;
        }
        AssistSession.hideCurrent();
        if (intent != null && ACTION_PRESS.equals(intent.getAction())) h.post(this::onPress);
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // ---- press ----

    private void onPress() {
        press++;
        boolean live = ws != null && ready;
        log.i("talk.press n=" + press + " live=" + live + " stream=" + streamActive
                + " speaking=" + modelSpeaking);
        if (sessionAt == 0) {
            sessionAt = SystemClock.elapsedRealtime();
            PowerManager pm = getSystemService(PowerManager.class);
            wake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "huxley:talk");
            wake.acquire(MAX_SESSION_MS);
            player = new Player();
            requestFocus();
            h.postDelayed(this::watchdog, 250);
        }
        if (listening) stopMic();
        player.clear();
        awaitingAnswer = false;
        callNumber = null;
        callName = null;
        followUps = 0;
        toneAt = 0;
        if (ws == null && !connecting) connect();
        // The tone means "Huxley hears you": it waits for the server (at most
        // TONE_WAIT_MS), so in an outage he hears only Gemini's.
        startListening(false);
        if (ws != null) {
            playListenTone();
        } else {
            tonePending = true;
            final int n = press;
            h.postDelayed(() -> {
                if (n == press && tonePending && sessionAt != 0) playListenTone();
            }, TONE_WAIT_MS);
        }
    }

    private void playListenTone() {
        tonePending = false;
        toneAt = SystemClock.elapsedRealtime();
        guardUntil = toneAt + Tones.LISTEN.length / 2 * 1000L / SR + TONE_GUARD_MS;
        player.tone(Tones.LISTEN);
    }

    private void startListening(boolean follow) {
        listening = true;
        followUp = follow;
        noSpeechMs = follow ? FOLLOW_NO_SPEECH_MS : NO_SPEECH_MS;
        guardUntil = 0;
        lastAssistant = null;
        idleSince = 0;
        peakDb = -120;
        heardSignal = false;
        pttSent = false;
        stopPending = false;
        preHello.clear();
        chunk.reset();
        chunkFrames = 0;
        speech = false;
        loudMs = quietMs = speechMs = 0;
        floorDb = getSharedPreferences("talk", MODE_PRIVATE).getFloat("floor_db", -60f);
        micAt = SystemClock.elapsedRealtime();
        if (ready) sendPttStart();
        mic = new Mic();
        mic.start();
        log.i("talk.listen n=" + press + " follow=" + follow + " source=" + mic.source
                + " floor_db=" + Math.round(floorDb));
    }

    // ---- mic + end of speech ----

    private void onFrame(byte[] pcm, double db, boolean zero) {
        if (!listening) return;
        long now = SystemClock.elapsedRealtime();
        long t = now - micAt;
        heardSignal |= !zero;
        chunk.add(pcm);
        if (++chunkFrames >= CHUNK_FRAMES) {
            String msg = audioMessage(chunk.take());
            chunkFrames = 0;
            if (pttSent) {
                ws.send(msg);
            } else {
                preHello.add(msg);
            }
        }
        if (!heardSignal && t >= SILENCED_MS) {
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
                log.i("talk.speech_start at_ms=" + t + " floor_db=" + Math.round(floorDb));
                getSharedPreferences("talk", MODE_PRIVATE).edit()
                        .putFloat("floor_db", (float) Math.max(-75, Math.min(-35, floorDb))).apply();
            } else if (t >= noSpeechMs) {
                endListening("no_speech");
            }
            return;
        }
        speechMs += 20;
        double off = Math.max(floorDb + SILENCE_OVER_FLOOR_DB, MIN_SPEECH_DB - 4);
        quietMs = db < off ? quietMs + 20 : 0;
        if (quietMs >= END_SILENCE_MS) {
            endListening("silence");
        } else if (t >= MAX_TURN_MS) {
            endListening("max_length");
        }
    }

    private void endListening(String why) {
        long t = SystemClock.elapsedRealtime() - micAt;
        if (chunkFrames > 0) {
            String msg = audioMessage(chunk.take());
            chunkFrames = 0;
            if (pttSent) ws.send(msg);
            else preHello.add(msg);
        }
        stopMic();
        log.i("talk.end n=" + press + " why=" + why + " follow=" + followUp + " ms=" + t
                + " speech_ms=" + speechMs + " floor_db=" + Math.round(floorDb)
                + " peak_db=" + Math.round(peakDb) + " connected=" + ready);
        if ("mic_silenced".equals(why)) {
            // The system gives us zeros (a call, another app recording).
            player.clear();
            player.tone(Tones.ERROR);
            h.postDelayed(this::finishSession, 900);
            return;
        }
        if ("no_speech".equals(why)) {
            // Nothing to answer. The press is dropped by leaving (no
            // ptt_stop: the tone is in the recording, and the server's
            // silent-press check would commit it).
            preHello.clear();
            if (!followUp) player.tone(Tones.BYE);
            closeSocket();
            h.postDelayed(this::checkIdle, 600);
            return;
        }
        if (pttSent) {
            ws.send("{\"type\":\"ptt_stop\"}");
        } else {
            stopPending = true;
        }
        awaitingAnswer = true;
        pttStopAt = SystemClock.elapsedRealtime();
    }

    private void stopMic() {
        listening = false;
        if (mic != null) mic.stop();
        mic = null;
    }

    private void sendPttStart() {
        ws.send("{\"type\":\"ptt_start\"}");
        pttSent = true;
        for (String m : preHello) ws.send(m);
        preHello.clear();
    }

    private static String audioMessage(byte[] pcm) {
        return "{\"type\":\"audio\",\"data\":\"" + Base64.getEncoder().encodeToString(pcm) + "\"}";
    }

    // ---- socket ----

    private void connect() {
        connecting = true;
        final String url = getString(R.string.talk_url);
        final String token = getString(R.string.talk_token);
        final int g = ++wsGen;
        h.postDelayed(() -> {
            if (g == wsGen && !ready && sessionAt != 0) fallback(helloOk ? "no_session" : "no_hello");
        }, HELLO_TIMEOUT_MS);
        new Thread(() -> {
            long t0 = SystemClock.elapsedRealtime();
            try {
                WsClient c = WsClient.connect(url, token, new WsClient.Listener() {
                    @Override
                    public void onText(String text) {
                        h.post(() -> {
                            if (g == wsGen) onMessage(text);
                        });
                    }

                    @Override
                    public void onClosed(String why) {
                        h.post(() -> {
                            if (g == wsGen) onSocketClosed(why);
                        });
                    }
                });
                long ms = SystemClock.elapsedRealtime() - t0;
                h.post(() -> {
                    if (sessionAt == 0 || g != wsGen) {
                        c.close();
                        return;
                    }
                    connecting = false;
                    ws = c;
                    log.i("talk.connected ms=" + ms);
                    if (tonePending) playListenTone();
                });
            } catch (IOException | RuntimeException e) {
                String why = e.getClass().getSimpleName() + (e.getMessage() == null ? "" : " " + e.getMessage());
                h.post(() -> {
                    if (g != wsGen) return;
                    connecting = false;
                    log.w("talk.connect_failed err=" + why);
                    if (sessionAt != 0 && !ready) fallback("connect_failed");
                });
            }
        }, "ws-connect").start();
    }

    private void onMessage(String text) {
        if (sessionAt == 0) return;
        JSONObject m;
        try {
            m = new JSONObject(text);
        } catch (JSONException e) {
            log.w("talk.bad_message");
            return;
        }
        String type = m.optString("type");
        switch (type) {
            case "hello":
                onHello(m);
                break;
            case "audio":
                if (!listening) {
                    player.write(Base64.getDecoder().decode(m.optString("data")));
                    lastAudioAt = SystemClock.elapsedRealtime();
                    awaitingAnswer = false;
                }
                break;
            case "audio_clear":
                player.clear();
                break;
            case "model_speaking":
                modelSpeaking = m.optBoolean("value");
                if (modelSpeaking) {
                    awaitingAnswer = false;
                    idleSince = 0;
                } else {
                    h.postDelayed(this::checkIdle, FOLLOW_GRACE_MS);
                }
                break;
            case "stream_started":
                streamActive = true;
                awaitingAnswer = false;
                log.i("talk.stream_started");
                break;
            case "stream_ended":
                streamActive = false;
                log.i("talk.stream_ended reason=" + m.optString("end_reason"));
                h.postDelayed(this::checkIdle, FOLLOW_GRACE_MS);
                break;
            case "status":
                log.i("talk.status " + m.optString("message"));
                break;
            case "state":
                onState(m.optString("value"));
                break;
            case "transcript":
                if ("assistant".equals(m.optString("role"))) lastAssistant = m.optString("text");
                break;
            case "server_event":
                if ("phone.call".equals(m.optString("event"))) onCall(m.optJSONObject("data"));
                break;
            default:
                break;
        }
    }

    private void onHello(JSONObject m) {
        int protocol = m.optInt("protocol");
        if (protocol != PROTOCOL) {
            log.w("talk.protocol_mismatch got=" + protocol);
            fallback("protocol");
            return;
        }
        helloOk = true;
        log.i("talk.hello persona=" + m.optString("current_persona") + " ready="
                + m.optBoolean("session_ready", true));
        try {
            JSONObject device = new JSONObject()
                    .put("shell", "native_app")
                    .put("app", "keeper-assistant")
                    .put("version", versionName());
            ws.send(new JSONObject().put("type", "client_event").put("event", "device")
                    .put("data", device).toString());
        } catch (JSONException ignored) {
            // constant keys
        }
    }

    /** `state`: start an IDLE session; once CONVERSING, the press goes through. */
    private void onState(String value) {
        log.i("talk.state " + value);
        if ("IDLE".equals(value) && !wakeSent) {
            ws.send("{\"type\":\"wake_word\"}");
            wakeSent = true;
        } else if ("CONVERSING".equals(value) && !ready) {
            ready = true;
            if (listening || stopPending) {
                sendPttStart();
                if (stopPending) {
                    ws.send("{\"type\":\"ptt_stop\"}");
                    stopPending = false;
                }
            }
        } else if ("IDLE".equals(value) && ready) {
            // The voice session dropped under us; the next press restarts it.
            ready = false;
            wakeSent = false;
        }
    }

    private void onSocketClosed(String why) {
        log.i("talk.closed why=" + why + " hello=" + helloOk + " ready=" + ready);
        ws = null;
        boolean wasLive = ready;
        helloOk = false;
        ready = false;
        wakeSent = false;
        if (sessionAt == 0) return;
        if (!wasLive) {
            fallback("closed_before_hello");
        } else if (listening || awaitingAnswer || modelSpeaking || streamActive) {
            stopMic();
            player.clear();
            player.tone(Tones.ERROR);
            AssistMode.check(this, "talk_lost", log);
            h.postDelayed(this::finishSession, 900);
        } else {
            checkIdle();
        }
    }

    // ---- calls ----

    private void onCall(JSONObject data) {
        if (data == null) return;
        String id = data.optString("id");
        String asked = data.optString("name");
        String status;
        List<String> candidates = new ArrayList<>();
        if (checkSelfPermission(android.Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            status = "no_permission";
        } else {
            Map<String, String> best = matchContacts(asked);
            if (best.isEmpty()) {
                status = "not_found";
            } else if (best.size() == 1) {
                status = "dialing";
                Map.Entry<String, String> e = best.entrySet().iterator().next();
                callName = e.getKey();
                callNumber = e.getValue();
            } else {
                status = "ambiguous";
                candidates.addAll(best.keySet());
            }
        }
        if ("dialing".equals(status)
                && checkSelfPermission(android.Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            status = "no_permission";
            callNumber = null;
        }
        log.i("talk.call status=" + status + " candidates=" + candidates.size());
        try {
            JSONObject r = new JSONObject().put("id", id).put("status", status);
            if (callName != null) r.put("name", callName);
            if (!candidates.isEmpty()) r.put("candidates", new JSONArray(candidates));
            ws.send(new JSONObject().put("type", "client_event").put("event", "phone.call_result")
                    .put("data", r).toString());
        } catch (JSONException ignored) {
            // constant keys
        }
    }

    /** The best-matching contacts (display name to number); empty if none. */
    private Map<String, String> matchContacts(String asked) {
        String q = norm(asked);
        String[] qt = q.split(" ");
        Map<String, String> best = new LinkedHashMap<>();
        Map<String, Integer> rank = new java.util.HashMap<>();
        int bestScore = 0;
        try (Cursor c = getContentResolver().query(
                ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                new String[] {
                    ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                    ContactsContract.CommonDataKinds.Phone.NUMBER,
                    ContactsContract.CommonDataKinds.Phone.IS_SUPER_PRIMARY,
                    ContactsContract.CommonDataKinds.Phone.TYPE
                },
                null, null, null)) {
            if (c == null) return best;
            while (c.moveToNext()) {
                String name = c.getString(0);
                String number = c.getString(1);
                if (name == null || number == null) continue;
                int score = score(qt, q, norm(name));
                if (score == 0 || score < bestScore) continue;
                if (score > bestScore) {
                    best.clear();
                    rank.clear();
                    bestScore = score;
                }
                // The contact's default number, else a mobile, else the first.
                int r = c.getInt(2) == 1 ? 2
                        : c.getInt(3) == ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE ? 1 : 0;
                Integer had = rank.get(name);
                if (had == null || r > had) {
                    best.put(name, number);
                    rank.put(name, r);
                }
            }
        } catch (RuntimeException e) {
            log.w("talk.contacts_failed err=" + e.getClass().getSimpleName());
        }
        return best;
    }

    private static int score(String[] qt, String q, String name) {
        if (q.isEmpty()) return 0;
        if (name.equals(q)) return 3;
        String[] nt = name.split(" ");
        boolean all = true;
        boolean any = false;
        for (String t : qt) {
            boolean hit = false;
            for (String n : nt) {
                if (n.equals(t) || (t.length() >= 3 && n.startsWith(t))) {
                    hit = true;
                    break;
                }
            }
            all &= hit;
            any |= hit && t.length() >= 3;
        }
        return all ? 2 : (any ? 1 : 0);
    }

    private static String norm(String s) {
        String d = Normalizer.normalize(s == null ? "" : s, Normalizer.Form.NFD).replaceAll("\\p{M}", "");
        return d.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9 ]", " ").trim().replaceAll(" +", " ");
    }

    private void dial() {
        String number = callNumber;
        log.i("talk.dial");
        callNumber = null;
        try {
            // From the background: placeCall, not an ACTION_CALL activity.
            getSystemService(TelecomManager.class).placeCall(Uri.fromParts("tel", number, null), new Bundle());
        } catch (RuntimeException e) {
            log.w("talk.dial_failed err=" + e.getClass().getSimpleName());
            player.tone(Tones.ERROR);
        }
    }

    // ---- ending ----

    /** Ends the session once nothing is listening, waiting, speaking or playing. */
    private void checkIdle() {
        if (sessionAt == 0 || listening || modelSpeaking || streamActive || stopPending) return;
        if (awaitingAnswer) return; // the watchdog times it out
        long now = SystemClock.elapsedRealtime();
        if (!player.drained() || now - lastAudioAt < FOLLOW_GRACE_MS) {
            idleSince = 0;
            h.postDelayed(this::checkIdle, 200);
            return;
        }
        if (callNumber != null) {
            closeSocket();
            dial();
            finishSession();
            return;
        }
        if (ws != null && ready && isQuestion(lastAssistant) && followUps < MAX_FOLLOW_UPS) {
            followUps++;
            log.i("talk.follow_up n=" + followUps);
            startListening(true);
            playListenTone();
            return;
        }
        if (idleSince == 0) idleSince = now;
        if (ws != null && now - idleSince < IDLE_GRACE_MS) {
            h.postDelayed(this::checkIdle, 200);
            return;
        }
        finishSession();
    }

    private static boolean isQuestion(String text) {
        return text != null && text.trim().endsWith("?");
    }

    private void watchdog() {
        if (sessionAt == 0) return;
        long now = SystemClock.elapsedRealtime();
        int mode = audio.getMode();
        if (mode == AudioManager.MODE_RINGTONE || mode == AudioManager.MODE_IN_CALL
                || mode == AudioManager.MODE_IN_COMMUNICATION) {
            if (callNumber == null) {
                log.i("talk.phone_busy mode=" + mode);
                finishSession();
                return;
            }
        }
        if (awaitingAnswer && now - pttStopAt > ANSWER_TIMEOUT_MS) {
            log.w("talk.no_answer");
            awaitingAnswer = false;
            player.tone(Tones.ERROR);
            h.postDelayed(this::finishSession, 900);
        }
        h.postDelayed(this::watchdog, 250);
    }

    /**
     * No server: the button goes to Gemini (AssistMode) until the server
     * answers again, and this press opens Gemini on the unlocked phone, so
     * he can still call. A sound first only if he heard our tone.
     */
    private void fallback(String why) {
        if (sessionAt == 0) return;
        log.w("talk.fallback why=" + why + " heard_tone=" + (toneAt != 0));
        stopMic();
        closeSocket();
        player.clear();
        tonePending = false;
        AssistMode.set(this, false, "press_" + why, log);
        Ticks.arm(this, AssistMode.RECHECK_MS);
        boolean heardTone = toneAt != 0;
        if (heardTone) player.tone(Tones.ERROR);
        h.postDelayed(() -> {
            try {
                startActivity(new Intent(this, WakeActivity.class)
                        .putExtra(WakeActivity.EXTRA_OPEN, WakeActivity.OPEN_GEMINI)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } catch (RuntimeException e) {
                log.w("talk.gemini_failed err=" + e.getClass().getSimpleName());
            }
            finishSession();
        }, heardTone ? 700 : 200);
    }

    private void closeSocket() {
        WsClient c = ws;
        ws = null;
        wsGen++;
        connecting = false;
        helloOk = false;
        ready = false;
        wakeSent = false;
        if (c != null) c.close();
    }

    private void finishSession() {
        if (sessionAt == 0) return;
        log.i("talk.done presses=" + press + " s=" + (SystemClock.elapsedRealtime() - sessionAt) / 1000);
        stopMic();
        closeSocket();
        sessionAt = 0;
        press = 0;
        modelSpeaking = streamActive = awaitingAnswer = stopPending = false;
        if (player != null) player.release();
        player = null;
        if (focus != null) audio.abandonAudioFocusRequest(focus);
        if (wake != null && wake.isHeld()) wake.release();
        h.removeCallbacksAndMessages(null);
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    private void requestFocus() {
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(Player.ATTRS)
                .build();
        audio.requestAudioFocus(focus);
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

        private void runMic() {
            int min = AudioRecord.getMinBufferSize(SR, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
            AudioRecord rec;
            try {
                rec = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, SR,
                        AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(min, FRAME * 2 * 10));
                rec.startRecording();
            } catch (RuntimeException e) {
                log.w("talk.mic_failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
                h.post(() -> endListening("mic_failed"));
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
                log.w("talk.mic_read_failed " + e.getMessage());
            } finally {
                rec.stop();
                rec.release();
            }
        }

        /** Test builds: plays inject.wav (24 kHz mono 16-bit) into the turn in real time, then silence. */
        private void runFile(File f) {
            byte[] buf = new byte[FRAME * 2];
            long next = SystemClock.elapsedRealtime();
            try (InputStream in = new FileInputStream(f)) {
                if (in.skip(44) != 44) return;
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
                log.w("talk.inject_failed " + e.getMessage());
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
            h.post(() -> onFrame(pcm, db, z));
        }
    }

    /** The loudspeaker: answers, streams and tones, in order, on their own thread. */
    private static final class Player {
        static final AudioAttributes ATTRS = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build();
        private final AudioTrack track;
        private final LinkedBlockingQueue<byte[]> queue = new LinkedBlockingQueue<>();
        private final java.util.concurrent.atomic.AtomicInteger queued =
                new java.util.concurrent.atomic.AtomicInteger();
        private final Thread thread;
        private volatile boolean running = true;
        // When everything handed to the track so far will have played
        // (elapsedRealtime), from durations: no reliance on the playhead.
        private volatile long endAt;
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
            queue.add(pcm);
        }

        void tone(byte[] pcm) {
            write(pcm);
        }

        /** Drops everything not yet heard. */
        void clear() {
            generation++;
            List<byte[]> dropped = new ArrayList<>();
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
                    byte[] pcm = queue.take();
                    int gen = generation;
                    endAt = Math.max(endAt, SystemClock.elapsedRealtime()) + pcm.length / 2 * 1000L / SR;
                    queued.decrementAndGet();
                    int off = 0;
                    while (off < pcm.length && running && gen == generation) {
                        int w = track.write(pcm, off, pcm.length - off);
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
