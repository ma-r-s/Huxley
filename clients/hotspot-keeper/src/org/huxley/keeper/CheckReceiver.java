package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/**
 * A check now, from the USB cable (hotspot.sh): `am broadcast -n
 * org.huxley.keeper/.CheckReceiver`. Only a sender holding DUMP gets in
 * (the shell has it; ordinary apps don't), so nothing else on the phone can
 * poke it.
 */
public class CheckReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        KeeperService s = KeeperService.instance;
        new KeeperLog(context).i("check.requested service=" + (s != null));
        if (s != null) s.schedule("requested", 0);
    }
}
