package org.huxley.keeper;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.PowerManager;

/**
 * Plays one of the phone's own recorded phrases (res/raw/phone_*, the
 * persona's voice, rendered by scripts/render_persona_clip.py): what it has
 * to tell him with no server and no signal. Never louder than the volume it
 * finds, but never too low to notice either: a warning he can't hear is no
 * warning. The volume he had is put back afterwards.
 */
final class PhoneVoice {
    private PhoneVoice() {}

    /** At least this share of the media volume, for as long as the phrase lasts. */
    private static final int AT_LEAST_PERCENT = 60;

    private static Runnable stopCurrent; // guarded by the class

    /** He pressed the button: quiet at once, or the mic hears the phone, not him. */
    static synchronized void stop() {
        if (stopCurrent != null) stopCurrent.run();
    }

    /** False if nothing will be heard (logged). */
    static synchronized boolean say(Context ctx, int clip, String name, KeeperLog log) {
        if (TalkService.inSession) return false; // he pressed just now
        stop(); // one phrase at a time, and his volume is back before it is read
        Context app = ctx.getApplicationContext();
        AudioManager am = app.getSystemService(AudioManager.class);
        int stream = AudioManager.STREAM_MUSIC;
        int before = -1;
        MediaPlayer p = null;
        try {
            p = MediaPlayer.create(app, clip, new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(), am.generateAudioSessionId());
            if (p == null) {
                log.w("voice.failed clip=" + name + " err=no_player");
                return false;
            }
            p.setWakeMode(app, PowerManager.PARTIAL_WAKE_LOCK);
            int max = am.getStreamMaxVolume(stream);
            int cur = am.getStreamVolume(stream);
            int least = Volume.index(AT_LEAST_PERCENT, max);
            if (cur < least) {
                before = cur;
                am.setStreamVolume(stream, least, 0);
            }
            final int restore = before;
            final int raised = least;
            final MediaPlayer mp = p;
            p.setOnCompletionListener(x -> done(am, restore, raised, mp));
            p.setOnErrorListener((x, what, extra) -> {
                log.w("voice.failed clip=" + name + " err=" + what + "/" + extra);
                done(am, restore, raised, mp);
                return true;
            });
            stopCurrent = () -> done(am, restore, raised, mp);
            p.start();
            log.i("voice.say clip=" + name + " ms=" + p.getDuration() + " volume=" + Math.max(cur, least) + "/" + max
                    + (before >= 0 ? " was=" + before : ""));
            return true;
        } catch (RuntimeException e) {
            log.w("voice.failed clip=" + name + " err=" + e.getClass().getSimpleName());
            if (p != null) done(am, before, -1, p);
            return false;
        }
    }

    /** Puts the volume back, unless he changed it while it spoke. */
    private static synchronized void done(AudioManager am, int restore, int raised, MediaPlayer p) {
        stopCurrent = null;
        try {
            if (restore >= 0 && (raised < 0 || am.getStreamVolume(AudioManager.STREAM_MUSIC) == raised)) {
                am.setStreamVolume(AudioManager.STREAM_MUSIC, restore, 0);
            }
        } catch (RuntimeException ignored) {
            // the volume stays a little higher: better than silence
        }
        p.release();
    }
}
