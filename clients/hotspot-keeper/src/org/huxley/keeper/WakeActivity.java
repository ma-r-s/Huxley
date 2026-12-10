package org.huxley.keeper;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.os.Bundle;

/**
 * Invisible trampoline: wakes the screen, dismisses the lock screen (the
 * phone has no PIN, so nothing is asked) and opens the hotspot settings page
 * for KeeperService to click.
 */
public class WakeActivity extends Activity {
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setShowWhenLocked(true);
        setTurnScreenOn(true);
        KeeperLog log = new KeeperLog(this);
        KeyguardManager km = (KeyguardManager) getSystemService(KEYGUARD_SERVICE);
        if (km == null || !km.isKeyguardLocked()) {
            openSettings(log, "unlocked");
            return;
        }
        km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
            @Override
            public void onDismissSucceeded() {
                openSettings(log, "dismissed");
            }

            @Override
            public void onDismissError() {
                openSettings(log, "dismiss_error");
            }

            @Override
            public void onDismissCancelled() {
                openSettings(log, "dismiss_cancelled");
            }
        });
    }

    private void openSettings(KeeperLog log, String keyguard) {
        log.i("ui.open_settings keyguard=" + keyguard);
        try {
            startActivity(new Intent("android.settings.TETHER_SETTINGS")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK));
        } catch (RuntimeException e) {
            log.w("ui.open_settings_failed err=" + e);
        }
        finish();
    }
}
