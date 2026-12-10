package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** The periodic alarm: runs a check if the service is connected. */
public class TickReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        KeeperService s = KeeperService.instance;
        if (s == null) {
            new KeeperLog(context).w("tick.no_service");
            return;
        }
        s.check("tick");
    }
}
