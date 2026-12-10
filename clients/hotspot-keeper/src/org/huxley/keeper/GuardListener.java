package org.huxley.keeper;

import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;

/**
 * The anchor. The system keeps an enabled notification listener bound and
 * rebinds it after a force-stop (which also clears the app's stopped state);
 * each time it connects, the guard checks the accessibility service is on
 * and the periodic alarm is armed. It reads no notifications: the manifest
 * limits it to ongoing ones and every callback is ignored.
 */
public class GuardListener extends NotificationListenerService {
    @Override
    public void onListenerConnected() {
        boolean reenabled = Guard.ensure(this, "listener");
        new KeeperLog(this).i("listener.connected service=" + (KeeperService.instance != null)
                + " reenabled=" + reenabled);
        if (KeeperService.instance == null) Ticks.arm(this, Ticks.FALLBACK_MS);
    }

    @Override
    public void onListenerDisconnected() {
        new KeeperLog(this).w("listener.disconnected");
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {}

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {}
}
