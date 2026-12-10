package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** The periodic alarm: runs a check, or brings the service back if it is gone. */
public class TickReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        KeeperService s = KeeperService.instance;
        if (s != null) {
            s.check("tick");
            return;
        }
        boolean reenabled = Guard.ensure(context, "tick");
        new KeeperLog(context).w("tick.no_service reenabled=" + reenabled);
        Ticks.arm(context, Ticks.FALLBACK_MS);
    }
}
