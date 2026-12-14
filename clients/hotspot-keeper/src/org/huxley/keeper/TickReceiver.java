package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import java.util.Calendar;

/**
 * The periodic alarms: the hotspot check (or bringing the service back if
 * it is gone), and the assistant recheck.
 */
public class TickReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (Ticks.ACTION_ASSIST.equals(intent.getAction())) {
            AssistMode.check(context, "recheck", new KeeperLog(context));
            return;
        }
        KeeperService s = KeeperService.instance;
        if (s != null) {
            s.check("tick");
            return;
        }
        // Or a night's silence would last into the day.
        GuardListener.hush(Calendar.getInstance().get(Calendar.HOUR_OF_DAY), new KeeperLog(context));
        boolean reenabled = Guard.ensure(context, "tick");
        new KeeperLog(context).w("tick.no_service reenabled=" + reenabled);
        Ticks.arm(context, Ticks.FALLBACK_MS);
    }
}
