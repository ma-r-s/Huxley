package org.huxley.keeper;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;

/**
 * The periodic alarms (TickReceiver): the hotspot check, and the assistant
 * recheck while the button is on Gemini (T1.67). Each has its own alarm, so
 * neither delays the other; re-arming one replaces only its previous one.
 */
final class Ticks {
    private Ticks() {}

    /** When the service is missing: try again this often until it is back. */
    static final long FALLBACK_MS = 15 * 60_000;

    static final String ACTION_ASSIST = "org.huxley.keeper.ASSIST_CHECK";

    static void arm(Context ctx, long delayMs) {
        set(ctx, 0, new Intent(ctx, TickReceiver.class), delayMs);
    }

    static void armAssist(Context ctx, long delayMs) {
        set(ctx, 1, new Intent(ctx, TickReceiver.class).setAction(ACTION_ASSIST), delayMs);
    }

    private static void set(Context ctx, int code, Intent intent, long delayMs) {
        AlarmManager am = (AlarmManager) ctx.getSystemService(Context.ALARM_SERVICE);
        PendingIntent pi = PendingIntent.getBroadcast(ctx, code, intent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP,
                SystemClock.elapsedRealtime() + delayMs, pi);
    }
}
