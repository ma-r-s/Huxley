package org.huxley.keeper;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.os.Bundle;

/**
 * Invisible trampoline: wakes the screen, dismisses the lock screen (the
 * phone has no PIN, so nothing is asked) and opens the hotspot settings page
 * for KeeperService to click, or, as EXTRA_OPEN says: Gemini, for a
 * power-button press Huxley couldn't take (TalkService; T1.67); WhatsApp,
 * so its linked device stays linked (WhatsappKeep; T1.70).
 */
public class WakeActivity extends Activity {
    static final String EXTRA_OPEN = "open";
    static final String OPEN_GEMINI = "gemini";
    static final String OPEN_WHATSAPP = "whatsapp";
    static final String WHATSAPP = "com.whatsapp";

    /** Opens Gemini on the unlocked phone (the button already goes to it). */
    static void openGemini(android.content.Context ctx) {
        try {
            ctx.startActivity(new Intent(ctx, WakeActivity.class)
                    .putExtra(EXTRA_OPEN, OPEN_GEMINI)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } catch (RuntimeException e) {
            new KeeperLog(ctx).w("ui.open_gemini_failed err=" + e.getClass().getSimpleName());
        }
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setShowWhenLocked(true);
        setTurnScreenOn(true);
        KeeperLog log = new KeeperLog(this);
        KeyguardManager km = (KeyguardManager) getSystemService(KEYGUARD_SERVICE);
        if (km == null || !km.isKeyguardLocked()) {
            open(log, "unlocked");
            return;
        }
        km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
            @Override
            public void onDismissSucceeded() {
                open(log, "dismissed");
            }

            @Override
            public void onDismissError() {
                open(log, "dismiss_error");
            }

            @Override
            public void onDismissCancelled() {
                open(log, "dismiss_cancelled");
            }
        });
    }

    private void open(KeeperLog log, String keyguard) {
        String what = getIntent().getStringExtra(EXTRA_OPEN);
        if (OPEN_GEMINI.equals(what)) {
            openGemini(log, keyguard);
        } else if (OPEN_WHATSAPP.equals(what)) {
            openWhatsapp(log, keyguard);
        } else {
            openSettings(log, keyguard);
        }
    }

    private void openGemini(KeeperLog log, String keyguard) {
        log.i("ui.open_gemini keyguard=" + keyguard);
        try {
            startActivity(new Intent(Intent.ACTION_VOICE_COMMAND)
                    .setPackage("com.google.android.googlequicksearchbox")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } catch (RuntimeException e) {
            log.w("ui.open_gemini_failed err=" + e);
        }
        finish();
    }

    private void openWhatsapp(KeeperLog log, String keyguard) {
        log.i("ui.open_whatsapp keyguard=" + keyguard);
        try {
            Intent app = getPackageManager().getLaunchIntentForPackage(WHATSAPP);
            if (app == null) {
                log.w("ui.open_whatsapp_failed err=no_app");
            } else {
                startActivity(app.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            }
        } catch (RuntimeException e) {
            log.w("ui.open_whatsapp_failed err=" + e);
        }
        finish();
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
