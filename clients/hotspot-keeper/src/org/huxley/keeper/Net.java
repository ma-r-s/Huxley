package org.huxley.keeper;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;

/** Whether the phone has any way out. */
final class Net {
    private Net() {}

    /**
     * False only when there is certainly none (no signal, data off). The
     * VPN (Tailscale, always on) doesn't count: it stays up with nothing
     * under it, so the active network says nothing.
     */
    static boolean up(Context ctx) {
        try {
            ConnectivityManager cm = ctx.getSystemService(ConnectivityManager.class);
            for (Network n : cm.getAllNetworks()) {
                NetworkCapabilities c = cm.getNetworkCapabilities(n);
                if (c != null && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                        && c.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)) {
                    return true;
                }
            }
            return false;
        } catch (RuntimeException e) {
            return true; // can't tell: try
        }
    }
}
