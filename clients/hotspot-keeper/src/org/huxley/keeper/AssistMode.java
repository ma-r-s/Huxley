package org.huxley.keeper;

import android.app.role.RoleManager;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.Context;
import android.os.SystemClock;
import android.provider.Settings;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Who answers the power-button hold while this app holds the assistant role
 * (assistant.sh on): Huxley while its server answers, Gemini while it
 * doesn't, so he can always call people (T1.67).
 *
 * The role stays ours; only the active voice-interaction setting moves
 * (WRITE_SECURE_SETTINGS, granted by install.sh). The system then opens
 * Gemini over the lock screen exactly as before Huxley. Nothing else can:
 * an app starting Gemini on a locked phone gets no window.
 *
 * The server check is a plain HTTP request to the talk URL: any answer
 * under 500 means the server is there (it refuses a non-WebSocket request,
 * and nobody is evicted); 5xx (the tunnel with nothing behind it) or no
 * answer means it isn't.
 */
final class AssistMode {
    private AssistMode() {}

    static final String GEMINI =
            "com.google.android.googlequicksearchbox/com.google.android.voiceinteraction.GsaVoiceInteractionService";
    /** On Gemini, the server is checked this often (KeeperService). */
    static final long RECHECK_MS = 2 * 60_000;

    private static final int TIMEOUT_MS = 10_000;
    private static final ExecutorService NET = Executors.newSingleThreadExecutor();

    /** "huxley", "gemini", or "off" (the role is someone else's). */
    static String state(Context ctx) {
        if (!holdsRole(ctx)) return "off";
        return ours(ctx).equals(current(ctx)) ? "huxley" : "gemini";
    }

    static boolean onGemini(Context ctx) {
        return "gemini".equals(state(ctx));
    }

    /** Points the button at Huxley (when it has a server to talk to) or Gemini. */
    static synchronized void set(Context ctx, boolean huxley, String why, KeeperLog log) {
        if (!holdsRole(ctx)) return;
        boolean toHuxley = huxley && configured(ctx);
        ComponentName want = toHuxley ? ours(ctx) : ComponentName.unflattenFromString(GEMINI);
        if (want.equals(current(ctx))) return;
        ContentResolver cr = ctx.getContentResolver();
        String value = want.flattenToShortString();
        try {
            Settings.Secure.putString(cr, "voice_interaction_service", value);
            Settings.Secure.putString(cr, "assistant", value);
            log.i("assist.mode to=" + (toHuxley ? "huxley" : "gemini") + " why=" + why);
        } catch (SecurityException e) {
            log.w("assist.mode_failed err=" + e.getMessage());
        }
    }

    /** Checks the server off the main thread and sets the mode from the answer. */
    static void check(Context ctx, String why, KeeperLog log) {
        if (!holdsRole(ctx)) return;
        if (!configured(ctx)) {
            set(ctx, false, "no_talk_url", log);
            return;
        }
        Context app = ctx.getApplicationContext();
        NET.execute(() -> {
            long t0 = SystemClock.elapsedRealtime();
            String url = app.getString(R.string.talk_url).replaceFirst("^ws", "http");
            HttpURLConnection c = null;
            int code = -1;
            String err = "";
            try {
                c = (HttpURLConnection) new URL(url).openConnection();
                c.setConnectTimeout(TIMEOUT_MS);
                c.setReadTimeout(TIMEOUT_MS);
                c.setUseCaches(false);
                code = c.getResponseCode();
            } catch (Exception e) {
                err = e.getClass().getSimpleName() + ":" + e.getMessage();
            } finally {
                if (c != null) c.disconnect();
            }
            boolean up = code > 0 && code < 500;
            log.i("assist.check why=" + why + " up=" + up + " http=" + code
                    + (err.isEmpty() ? "" : " err=" + err) + " ms=" + (SystemClock.elapsedRealtime() - t0));
            set(app, up, up ? "server_up" : "server_down", log);
            // On Gemini, look again soon (the hotspot check's alarm).
            if (!up) Ticks.arm(app, RECHECK_MS);
        });
    }

    static boolean configured(Context ctx) {
        return !ctx.getString(R.string.talk_url).isEmpty();
    }

    private static boolean holdsRole(Context ctx) {
        RoleManager rm = ctx.getSystemService(RoleManager.class);
        return rm != null && rm.isRoleHeld(RoleManager.ROLE_ASSISTANT);
    }

    private static ComponentName ours(Context ctx) {
        return new ComponentName(ctx, AssistService.class);
    }

    private static ComponentName current(Context ctx) {
        String v = Settings.Secure.getString(ctx.getContentResolver(), "voice_interaction_service");
        return v == null ? null : ComponentName.unflattenFromString(v);
    }
}
