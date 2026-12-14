package org.huxley.keeper;

import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import java.util.Calendar;

/**
 * The anchor. The system keeps an enabled notification listener bound and
 * rebinds it after a force-stop (which also clears the app's stopped state);
 * each time it connects, the guard checks the accessibility service is on
 * and the periodic alarm is armed. It reads no notifications: the manifest
 * limits it to ongoing ones and every callback is ignored.
 *
 * It also keeps the phone's notifications silent at night (T1.67): a
 * WhatsApp message rang at full volume whatever the hour, where everyone
 * sleeps. Only their sound: they still arrive, calls still ring, no volume
 * or "do not disturb" is touched, and if this stops running the sounds are
 * simply back.
 */
public class GuardListener extends NotificationListenerService {
    private static GuardListener instance;

    /** Notifications make no sound at night. Called at every check; a no-op when already so. */
    static synchronized void hush(int hour, KeeperLog log) {
        GuardListener l = instance;
        if (l == null) return;
        int want = BatteryVoice.night(hour) ? HINT_HOST_DISABLE_NOTIFICATION_EFFECTS : 0;
        try {
            int was = l.getCurrentListenerHints();
            if (was == want) return;
            l.requestListenerHints(want);
            log.i("night.notifications silent=" + (want != 0) + " was=" + was + " hour=" + hour);
        } catch (RuntimeException e) {
            log.w("night.failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
        }
    }

    private static synchronized void connected(GuardListener l) {
        instance = l;
    }

    @Override
    public void onListenerConnected() {
        connected(this);
        hush(Calendar.getInstance().get(Calendar.HOUR_OF_DAY), new KeeperLog(this));
        boolean reenabled = Guard.ensure(this, "listener");
        new KeeperLog(this).i("listener.connected service=" + (KeeperService.instance != null)
                + " reenabled=" + reenabled);
        if (KeeperService.instance == null) Ticks.arm(this, Ticks.FALLBACK_MS);
    }

    @Override
    public void onListenerDisconnected() {
        connected(null);
        new KeeperLog(this).w("listener.disconnected");
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {}

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {}
}
