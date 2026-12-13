package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Marks each restart in the log and makes sure the service is on; the service runs the check. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        boolean reenabled = Guard.ensure(context, "boot");
        new KeeperLog(context).i("boot service_connected=" + (KeeperService.instance != null)
                + " reenabled=" + reenabled);
        UpdateJob.arm(context, new KeeperLog(context));
        if (KeeperService.instance == null) Ticks.arm(context, Ticks.FALLBACK_MS);
    }
}
