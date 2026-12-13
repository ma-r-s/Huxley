package org.huxley.keeper;

import android.app.role.RoleManager;
import android.content.ComponentName;
import android.content.ContentResolver;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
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
 * The server check is a plain HTTP request to the talk URL: a 4xx means
 * the server is there (it answers a non-WebSocket request with 426, or 401
 * behind a connect secret, and nobody is evicted); a 5xx (the tunnel with
 * nothing behind it), a 2xx or 3xx (a captive portal) or no answer means
 * it isn't. Some failures only a press can see (the provider
 * refuses the account, the server refuses the phone): TalkService then
 * holds the button on Gemini for a while, and the check leaves it there.
 */
final class AssistMode {
    private AssistMode() {}

    static final String GEMINI =
            "com.google.android.googlequicksearchbox/com.google.android.voiceinteraction.GsaVoiceInteractionService";
    /** On Gemini, the server is checked this often (its own alarm, Ticks.armAssist). */
    static final long RECHECK_MS = 2 * 60_000;

    private static final int TIMEOUT_MS = 10_000;
    private static final String PREFS = "assist";
    private static final String HOLD_UNTIL = "gemini_until"; // wall clock ms
    /** The longest hold TalkService asks for: a clock that jumped can't make one longer. */
    static final long MAX_HOLD_MS = 30 * 60_000L;
    private static final ExecutorService NET = Executors.newSingleThreadExecutor();

    /** "huxley", "gemini", or "off" (the role is someone else's). */
    static String state(Context ctx) {
        if (!holdsRole(ctx)) return "off";
        return ours(ctx).equals(current(ctx)) ? "huxley" : "gemini";
    }

    /**
     * Points the button at Huxley (when it has a server to talk to) or
     * Gemini. True when the button now goes where asked.
     */
    static synchronized boolean set(Context ctx, boolean huxley, String why, KeeperLog log) {
        if (!holdsRole(ctx)) return false;
        boolean toHuxley = huxley && configured(ctx);
        ComponentName want = toHuxley ? ours(ctx) : ComponentName.unflattenFromString(GEMINI);
        if (want.equals(current(ctx))) return huxley == toHuxley;
        if (!toHuxley && !geminiInstalled(ctx)) {
            log.w("assist.mode_failed why=" + why + " err=no_gemini");
            return false;
        }
        ContentResolver cr = ctx.getContentResolver();
        String value = want.flattenToShortString();
        try {
            Settings.Secure.putString(cr, "voice_interaction_service", value);
            Settings.Secure.putString(cr, "assistant", value);
        } catch (SecurityException e) {
            log.w("assist.mode_failed why=" + why + " err=" + e.getMessage());
            return false;
        }
        boolean ok = want.equals(current(ctx));
        log.i("assist.mode to=" + (toHuxley ? "huxley" : "gemini") + " why=" + why + " ok=" + ok);
        return ok && huxley == toHuxley;
    }

    /**
     * Gemini for at least `minutes`, whatever the server check says: for
     * failures only a press can see. True when the button is now on Gemini.
     */
    static boolean hold(Context ctx, int minutes, String why, KeeperLog log) {
        long until = System.currentTimeMillis() + minutes * 60_000L;
        prefs(ctx).edit().putLong(HOLD_UNTIL, until).apply();
        log.i("assist.hold min=" + minutes + " why=" + why);
        return set(ctx, false, why, log);
    }

    /** Checks the server off the main thread and sets the mode from the answer. */
    static void check(Context ctx, String why, KeeperLog log) {
        if (!holdsRole(ctx)) return;
        if (!configured(ctx)) {
            set(ctx, false, "no_talk_url", log);
            return;
        }
        if (TalkService.inSession) {
            // The button never moves under a press: the next one would open
            // Gemini while Huxley is still talking.
            Ticks.armAssist(ctx, RECHECK_MS);
            return;
        }
        if (!Net.up(ctx)) {
            // No signal says nothing about the server, and Gemini needs it
            // too: the button stays where it is (a press says "no signal").
            log.i("assist.check why=" + why + " up=unknown no_signal=true");
            Ticks.armAssist(ctx, RECHECK_MS);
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
                c.setInstanceFollowRedirects(false); // a captive portal's 302 is not the server
                code = c.getResponseCode();
            } catch (Exception e) {
                err = e.getClass().getSimpleName() + ":" + e.getMessage();
            } finally {
                if (c != null) c.disconnect();
            }
            // Our server answers a plain GET with 426 (401 behind a connect
            // secret): any 4xx is a server that is there. A 2xx or 3xx is
            // something else answering (a captive portal), a 5xx a server in trouble.
            boolean up = code >= 400 && code < 500;
            long now = System.currentTimeMillis();
            long heldMs = prefs(app).getLong(HOLD_UNTIL, 0) - now;
            if (heldMs > MAX_HOLD_MS) {
                heldMs = MAX_HOLD_MS;
                prefs(app).edit().putLong(HOLD_UNTIL, now + MAX_HOLD_MS).apply();
            }
            log.i("assist.check why=" + why + " up=" + up + " http=" + code
                    + (err.isEmpty() ? "" : " err=" + err)
                    + (heldMs > 0 ? " held_s=" + heldMs / 1000 : "")
                    + " ms=" + (SystemClock.elapsedRealtime() - t0));
            if (up && heldMs > 0) {
                set(app, false, "held", log);
                Ticks.armAssist(app, Math.max(RECHECK_MS, heldMs + 1_000));
                return;
            }
            set(app, up, up ? "server_up" : "server_down", log);
            if (!up) Ticks.armAssist(app, RECHECK_MS);
        });
    }

    /** The next check soon, on its own alarm (the hotspot's keeps its schedule). */
    static void armRecheck(Context ctx) {
        Ticks.armAssist(ctx, RECHECK_MS);
    }

    /** Whether a press can be handed to Gemini. */
    static boolean canHandOver(Context ctx) {
        return holdsRole(ctx) && geminiInstalled(ctx);
    }

    static boolean configured(Context ctx) {
        return !ctx.getString(R.string.talk_url).isEmpty();
    }

    private static boolean geminiInstalled(Context ctx) {
        try {
            ctx.getPackageManager().getServiceInfo(ComponentName.unflattenFromString(GEMINI), 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    private static SharedPreferences prefs(Context ctx) {
        return ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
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
