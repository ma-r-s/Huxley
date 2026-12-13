package org.huxley.keeper;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;

/**
 * What became of an update (UpdateJob). Success never arrives as a result:
 * the app is replaced, and the new build hears MY_PACKAGE_REPLACED instead.
 */
public class UpdateReceiver extends BroadcastReceiver {
    static final String ACTION_RESULT = "org.huxley.keeper.UPDATE_RESULT";

    @Override
    public void onReceive(Context ctx, Intent intent) {
        KeeperLog log = new KeeperLog(ctx);
        if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(intent.getAction())) {
            long v = -1;
            try {
                v = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).getLongVersionCode();
            } catch (Exception ignored) {
                // keep -1
            }
            boolean reenabled = Guard.ensure(ctx, "updated");
            log.i("update.installed version=" + v + " reenabled=" + reenabled);
            UpdateJob.arm(ctx, log);
            return;
        }
        if (Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            UpdateJob.arm(ctx, log); // here too: the main process may be the broken part
            return;
        }
        if (!ACTION_RESULT.equals(intent.getAction())) return;
        int status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        long version = intent.getLongExtra("version", -1);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            // The phone wants a tap on a screen he can't see: never show it.
            log.w("update.needs_tap version=" + version);
            try {
                ctx.getPackageManager().getPackageInstaller()
                        .abandonSession(intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1));
            } catch (RuntimeException ignored) {
                // already gone
            }
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            log.w("update.refused version=" + version + " status=" + status + " msg="
                    + intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
        }
    }
}
