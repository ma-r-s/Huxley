package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Marks each restart in the log; the accessibility service runs the check itself. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        new KeeperLog(context).i("boot service_connected=" + (KeeperService.instance != null));
    }
}
