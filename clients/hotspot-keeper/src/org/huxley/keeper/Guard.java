package org.huxley.keeper;

import android.content.ComponentName;
import android.content.Context;
import android.provider.Settings;

/**
 * Keeps the accessibility service switched on. Android switches an
 * accessibility service off for good when its app is force-stopped (Xiaomi's
 * cleaner does that), and then nothing of the app runs again until someone
 * opens it. The notification listener (GuardListener) is rebound by the
 * system after a force-stop, so it brings the app back and calls this.
 * Needs WRITE_SECURE_SETTINGS, granted once over adb (install.sh).
 */
final class Guard {
    private Guard() {}

    static final ComponentName SERVICE =
            new ComponentName("org.huxley.keeper", "org.huxley.keeper.KeeperService");

    /** Puts the service back in the enabled list if it is missing. Returns true if it had to. */
    static boolean ensure(Context ctx, String why) {
        KeeperLog log = new KeeperLog(ctx);
        String cur = Settings.Secure.getString(ctx.getContentResolver(),
                Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if (contains(cur)) {
            return false;
        }
        String next = cur == null || cur.isEmpty() || "null".equals(cur)
                ? SERVICE.flattenToShortString()
                : cur + ":" + SERVICE.flattenToShortString();
        try {
            Settings.Secure.putString(ctx.getContentResolver(),
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES, next);
            Settings.Secure.putInt(ctx.getContentResolver(), Settings.Secure.ACCESSIBILITY_ENABLED, 1);
            log.w("guard.reenabled why=" + why);
            return true;
        } catch (SecurityException e) {
            log.w("guard.no_permission why=" + why + " err=" + e.getMessage());
            return false;
        }
    }

    private static boolean contains(String list) {
        if (list == null) return false;
        for (String part : list.split(":")) {
            ComponentName c = ComponentName.unflattenFromString(part.trim());
            if (SERVICE.equals(c)) return true;
        }
        return false;
    }
}
