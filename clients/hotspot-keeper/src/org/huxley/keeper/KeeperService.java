package org.huxley.keeper;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.NotificationManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.media.AudioManager;
import android.os.BatteryManager;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;
import java.util.Locale;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Keeps the Wi-Fi hotspot on. Android forgets the hotspot on every restart
 * and has no setting to remember it, so the walkie (which only knows this
 * hotspot) goes offline until someone switches it on by hand.
 *
 * Or keeps it off, while `files/hotspot_off` exists (hotspot.sh off: no
 * walkie, the phone is the device). Same path both ways: a check that finds
 * the hotspot not as wanted switches it through the settings page; one
 * switched by hand the other way is switched back 30 s later.
 *
 * A check runs 45 s after the service connects (after a restart), whenever
 * the hotspot reports itself off, and every 15 minutes. If the hotspot is
 * off it is switched on through the screen: wake it, dismiss the lock screen
 * (the phone has no PIN), open the hotspot settings page and click the
 * switch by its title, then go home and switch the screen off again if it
 * was off. No app can start the hotspot directly on Android 16: the
 * tethering service answers TETHER_ERROR_NO_CHANGE_TETHERING_PERMISSION (14)
 * to anything without TETHER_PRIVILEGED, even with "modify system settings"
 * (measured on the Redmi 14C, HyperOS 3, 2026-12-09).
 *
 * The state: each check reads the sticky TETHER_STATE_CHANGED broadcast (the
 * interfaces being shared); WIFI_AP_STATE_CHANGED (not sticky) reports
 * changes as they happen. When neither says, the settings page does: finding
 * the switch on counts as success.
 *
 * It also reports the phone's battery, charger and hotspot to the Huxley
 * server (Reporter): on each check, when the charger is plugged or
 * unplugged, and when the percentage changes (at most once a minute), so the
 * walkie can remind him to charge it.
 *
 * Every step logs a line to files/keeper.log (adb-pullable) and logcat.
 */
public class KeeperService extends AccessibilityService {
    static KeeperService instance;

    static final int AP_DISABLING = 10;
    static final int AP_DISABLED = 11;
    static final int AP_ENABLING = 12;
    static final int AP_ENABLED = 13;
    static final int AP_FAILED = 14;

    private static final String ACTION_AP_STATE = "android.net.wifi.WIFI_AP_STATE_CHANGED";
    private static final String ACTION_TETHER_STATE = "android.net.conn.TETHER_STATE_CHANGED";
    private static final String WIFI_TETHER_IFACE = "(softap|ap|ap_br_ap|swlan)\\d+";
    private static final long FIRST_CHECK_MS = 45_000;
    private static final long TICK_OK_MS = 15 * 60_000;
    /** After a failure: 2, 5, 10, 30 min, 1 h, then every 2 h. */
    private static final long[] RETRY_MS = {
        2 * 60_000, 5 * 60_000, 10 * 60_000, 30 * 60_000, 60 * 60_000, 120 * 60_000,
    };
    private static final long UI_WINDOW_MS = 25_000;
    /** The switch must read the same for this long before we act on it. */
    private static final long STEADY_MS = 900;
    /** A percentage change is reported at most this often (the charger, at once). */
    private static final long REPORT_PCT_MS = 60_000;
    /** While this file exists in the app's files dir, the hotspot is kept off. */
    static final String HOTSPOT_OFF = "hotspot_off";
    /** Under this share of the maximum the ringer goes back to the maximum, his level. */
    private static final int RING_AT_LEAST_PERCENT = 60;
    /** "I'm ready" only this soon after a restart: later he has already used it. */
    private static final long READY_WITHIN_MS = 10 * 60_000;
    /** WhatsApp (WhatsappKeep): seen open after this long, and closed after the second. */
    private static final long WHATSAPP_SEEN_MS = 7_000;
    private static final long WHATSAPP_OPEN_MS = 25_000; // time to reach its servers on a slow link
    private static final long WHATSAPP_LATER_MS = 60_000; // the phone was in use: look again
    private static final String SETTINGS = "com.android.settings"; // res/xml/keeper_service.xml
    /** Held 3.5 s, the button opened the power menu: 0 is "does nothing". */
    private static final String VERY_LONG_PRESS = "power_button_very_long_press";

    /** The hotspot row's title on the settings page, per language. */
    private static final String[] TITLES = {
        "Punto de acceso portátil", "Zona Wi-Fi portátil", "Zona wifi portátil",
        "Portable hotspot", "Wi-Fi hotspot",
    };

    private final Handler handler = new Handler(Looper.getMainLooper());
    /** Fields, or the garbage collector lets go of them early. Both time out. */
    private PowerManager.WakeLock whatsappAwake;
    private PowerManager.WakeLock whatsappLit;
    private KeeperLog log;
    private int apState = -1;
    private int failures = 0;
    private boolean busy = false;
    private long uiUntil = 0;
    private boolean uiClicked = false;
    private boolean screenWasOff = false;
    private long enableStarted = 0;
    private boolean uiWant = true; // what the running switch is for: on or off
    private Boolean seenChecked = null;
    private long seenSince = 0;
    private int batteryPct = -1;
    private String plugged = "unknown";
    private String batteryStatus = "unknown";
    private int sentPct = -1;
    private String sentPlugged = null;
    private long sentAt = 0;
    private long lastCharging = 0; // wall clock, for BatteryVoice
    private String version = "?";

    private final BroadcastReceiver batteryReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            readBattery(intent);
            batteryVoice();
            long now = SystemClock.elapsedRealtime();
            if (sentPlugged != null && !plugged.equals(sentPlugged)) {
                log.i("battery.plugged now=" + plugged + " was=" + sentPlugged + " pct=" + batteryPct);
                report("plugged");
            } else if (batteryPct != sentPct && now - sentAt >= REPORT_PCT_MS) {
                report("battery");
            }
        }
    };

    private final BroadcastReceiver apReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            int state = intent.getIntExtra("wifi_state", -1);
            int prev = apState;
            apState = state;
            log.i("ap.state state=" + name(state) + " prev=" + name(prev) + " busy=" + busy);
            if (busy && ((state == AP_ENABLED && uiWant) || (state == AP_DISABLED && !uiWant))) {
                finish(true, "ui");
            } else if ((state == AP_DISABLED || state == AP_FAILED) && !busy && prev != -1 && wantOn()) {
                // Switched off while the phone runs (a tap, low battery): back on soon.
                schedule("ap_off", 30_000);
            } else if (state == AP_ENABLED && !busy && prev != -1 && !wantOn()) {
                // Switched on by hand while it is to stay off: off again soon.
                schedule("ap_on", 30_000);
            }
        }
    };

    private final Runnable uiPoll = new Runnable() {
        @Override
        public void run() {
            if (uiUntil == 0) return;
            if (SystemClock.elapsedRealtime() > uiUntil) {
                uiTimeout();
                return;
            }
            if (!uiClicked) tryClick("poll");
            handler.postDelayed(this, 500);
        }
    };

    @Override
    protected void onServiceConnected() {
        instance = this;
        log = new KeeperLog(this);
        UpdateJob.arm(this, log); // first: a force-stop cancels it, and the rest may fail
        Opus.prewarm(log); // the codecs' self-test, ready before the first press
        registerReceiver(apReceiver, new IntentFilter(ACTION_AP_STATE), Context.RECEIVER_NOT_EXPORTED);
        apState = -1; // nothing heard yet on this connection: don't trust an old value
        try {
            version = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception ignored) {
            // keep "?"
        }
        readBattery(registerReceiver(batteryReceiver,
                new IntentFilter(Intent.ACTION_BATTERY_CHANGED), Context.RECEIVER_NOT_EXPORTED));
        String src = refreshFromTether();
        log.i("service.connected ap=" + name(apState) + " src=" + src + " version=" + version
                + " pct=" + batteryPct + " plugged=" + plugged + " report=" + Reporter.configured(this)
                + " uptime_s=" + SystemClock.elapsedRealtime() / 1000);
        Guard.ensure(this, "connected"); // no-op unless the setting was rewritten meanwhile
        noPowerMenu();
        report("connected");
        sayReady();
        schedule("connected", FIRST_CHECK_MS);
        // Backup for the first check: a Handler delay only counts awake time.
        setTick(FIRST_CHECK_MS + 15_000);
    }

    @Override
    public boolean onUnbind(Intent intent) {
        log.i("service.unbound busy=" + busy);
        instance = null;
        for (BroadcastReceiver r : new BroadcastReceiver[] {apReceiver, batteryReceiver}) {
            try {
                unregisterReceiver(r);
            } catch (IllegalArgumentException ignored) {
                // not registered
            }
        }
        handler.removeCallbacksAndMessages(null);
        return super.onUnbind(intent);
    }

    @Override
    public void onInterrupt() {}

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (uiUntil != 0 && !uiClicked) tryClick("event");
    }

    // ---- the check ----

    void schedule(String reason, long delayMs) {
        handler.postDelayed(() -> check(reason), delayMs);
    }

    void check(String reason) {
        String src = busy ? "skip" : refreshFromTether();
        boolean on = isOn();
        boolean want = wantOn();
        log.i("check reason=" + reason + " on=" + on + " want=" + (want ? "on" : "off") + " ap=" + name(apState)
                + " src=" + src + " busy=" + busy + " failures=" + failures);
        batteryVoice();
        ringerFloor();
        GuardListener.hush(Calendar.getInstance().get(Calendar.HOUR_OF_DAY), log);
        noPowerMenu();
        if (busy) {
            setTick(TICK_OK_MS); // what is going on arms its own when it ends, if it ends
            return;
        }
        report(reason);
        AssistMode.check(this, reason, log);
        if (on == want) {
            failures = 0;
            setTick(TICK_OK_MS);
            keepWhatsapp();
            return;
        }
        if (inCall()) {
            log.i("check.skip why=in_call");
            setTick(RETRY_MS[0]);
            return;
        }
        switchTo(want);
    }

    private boolean isOn() {
        return apState == AP_ENABLED || apState == AP_ENABLING;
    }

    /** On, unless `files/hotspot_off` exists (no files dir: on, as always). */
    boolean wantOn() {
        java.io.File dir = getExternalFilesDir(null);
        return dir == null || !new java.io.File(dir, HOTSPOT_OFF).isFile();
    }

    /**
     * Read the sticky tethering broadcast (sent by the network stack, so it
     * needs RECEIVER_EXPORTED). Wi-Fi among the shared interfaces means on.
     * None means off only when nothing was heard yet: an "enabled" heard on
     * this connection wins (the AP can be up with tethering not yet listed).
     * Says where the state came from: "tether[...]", "broadcast" or "unknown".
     */
    private String refreshFromTether() {
        try {
            Intent sticky = registerReceiver(null, new IntentFilter(ACTION_TETHER_STATE),
                    Context.RECEIVER_EXPORTED);
            ArrayList<String> active = sticky == null ? null : sticky.getStringArrayListExtra("tetherArray");
            if (active != null) {
                boolean wifi = false;
                for (String iface : active) wifi |= iface.matches(WIFI_TETHER_IFACE);
                if (wifi) {
                    apState = AP_ENABLED;
                } else if (apState == -1) {
                    apState = AP_DISABLED;
                }
                return "tether" + active;
            }
        } catch (RuntimeException e) {
            log.w("tether.read_failed err=" + e);
        }
        return apState == -1 ? "unknown" : "broadcast";
    }

    private void switchTo(boolean want) {
        busy = true;
        uiWant = want;
        enableStarted = SystemClock.elapsedRealtime();
        startUi();
    }

    private void finish(boolean ok, String path) {
        long ms = SystemClock.elapsedRealtime() - enableStarted;
        boolean viaUi = uiUntil != 0;
        busy = false;
        uiUntil = 0;
        handler.removeCallbacks(uiPoll);
        // "enable" for on, as always (the server watches enable_failed); "disable" for off.
        String verb = uiWant ? "enable" : "disable";
        if (ok) {
            failures = 0;
            log.i(verb + ".ok path=" + path + " ms=" + ms);
            setTick(TICK_OK_MS);
        } else {
            failures++;
            long retry = RETRY_MS[Math.min(failures - 1, RETRY_MS.length - 1)];
            log.w(verb + ".failed path=" + path + " ms=" + ms + " failures=" + failures
                    + " retry_s=" + retry / 1000);
            setTick(retry);
        }
        report(verb + (ok ? "_ok" : "_failed"));
        if (wantOn() != uiWant) {
            // hotspot.sh changed its mind while this switch ran: the other way now.
            log.i("check.changed want=" + (uiWant ? "off" : "on"));
            schedule("changed", 1_000);
        }
        if (!viaUi) return;
        if (inCall()) {
            // A call rang meanwhile: leave its screen alone.
            log.i("ui.leave_skipped why=in_call");
            return;
        }
        performGlobalAction(GLOBAL_ACTION_HOME);
        if (screenWasOff) {
            handler.postDelayed(() -> {
                if (!inCall()) performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN);
            }, 800);
        }
    }

    // ---- screen path ----

    private void startUi() {
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        screenWasOff = !pm.isInteractive();
        uiUntil = SystemClock.elapsedRealtime() + UI_WINDOW_MS;
        uiClicked = false;
        seenChecked = null;
        seenSince = 0;
        log.i("ui.start want=" + (uiWant ? "on" : "off") + " screen_was_off=" + screenWasOff);
        Intent wake = new Intent(this, WakeActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
        try {
            startActivity(wake);
        } catch (RuntimeException e) {
            log.w("ui.wake_failed err=" + e);
            finish(false, "ui");
            return;
        }
        handler.postDelayed(uiPoll, 1_000);
    }

    private void uiTimeout() {
        log.w("ui.timeout clicked=" + uiClicked + " ap=" + name(apState) + " seen=" + seenChecked);
        finish(isOn() == uiWant, "ui");
    }

    /**
     * Find the hotspot row on the settings page. Act only once it has read
     * the same for STEADY_MS (a row drawn before its real state loads must not
     * be clicked): already as wanted is done, otherwise one click.
     */
    private void tryClick(String why) {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return;
        CharSequence pkg = root.getPackageName();
        if (pkg == null || !"com.android.settings".contentEquals(pkg)) return;
        AccessibilityNodeInfo row = findHotspotRow(root);
        if (row == null) return;
        boolean checked = row.isChecked();
        long now = SystemClock.elapsedRealtime();
        if (seenChecked == null || seenChecked != checked) {
            seenChecked = checked;
            seenSince = now;
            return;
        }
        if (now - seenSince < STEADY_MS) return;
        uiClicked = true;
        if (checked == uiWant) {
            // The state we had was stale or unknown: it already is as wanted.
            String state = checked ? "on" : "off";
            log.i("ui.already_" + state + " why=" + why);
            apState = checked ? AP_ENABLED : AP_DISABLED;
            finish(true, "ui_already_" + state);
            return;
        }
        boolean clicked = row.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        log.i("ui.click why=" + why + " ok=" + clicked + " desc=" + shorten(row.getContentDescription()));
        if (!clicked) uiClicked = false;
    }

    private static AccessibilityNodeInfo findHotspotRow(AccessibilityNodeInfo root) {
        for (String title : TITLES) {
            List<AccessibilityNodeInfo> hits = root.findAccessibilityNodeInfosByText(title);
            if (hits == null) continue;
            for (AccessibilityNodeInfo n : hits) {
                // The row itself: a checkable node whose description starts with the title.
                CharSequence desc = n.getContentDescription();
                if (n.isCheckable() && desc != null && startsWith(desc, title)) return n;
                // Or the title text (exactly, not "Establecer punto de acceso portátil"):
                // climb to the checkable row that holds it.
                CharSequence text = n.getText();
                if (text != null && text.toString().trim().equalsIgnoreCase(title)) {
                    for (AccessibilityNodeInfo p = n.getParent(); p != null; p = p.getParent()) {
                        if (p.isCheckable()) return p;
                    }
                }
            }
        }
        return null;
    }

    /**
     * The volume keys can take the ringer down, and he can't see it: he
     * would miss every call. Every check puts it back. Not while it rings
     * (a key then silences that call, on purpose) nor in a call.
     */
    private void ringerFloor() {
        if (inCall()) return;
        AudioManager am = getSystemService(AudioManager.class);
        NotificationManager nm = getSystemService(NotificationManager.class);
        try {
            // "Do not disturb" silences calls whatever the volume says. The
            // notification listener (GuardListener) gives the access.
            int filter = nm.getCurrentInterruptionFilter();
            if (filter != NotificationManager.INTERRUPTION_FILTER_ALL
                    && filter != NotificationManager.INTERRUPTION_FILTER_UNKNOWN) {
                nm.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_ALL);
                log.i("ringer.dnd_off was=" + filter + " now=" + nm.getCurrentInterruptionFilter());
            }
            int max = am.getStreamMaxVolume(AudioManager.STREAM_RING);
            int cur = am.getStreamVolume(AudioManager.STREAM_RING);
            int mode = am.getRingerMode();
            int least = Volume.index(RING_AT_LEAST_PERCENT, max);
            if (mode == AudioManager.RINGER_MODE_NORMAL && cur >= least) return;
            if (mode != AudioManager.RINGER_MODE_NORMAL) am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
            am.setStreamVolume(AudioManager.STREAM_RING, max, 0);
            log.i("ringer.restored was=" + cur + "/" + max + " mode=" + mode
                    + " now=" + am.getStreamVolume(AudioManager.STREAM_RING) + " mode_now=" + am.getRingerMode());
        } catch (RuntimeException e) {
            log.w("ringer.failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
        }
    }

    /**
     * Holding the button a little too long opened the power menu, where one
     * touch turns the phone off. Every restart brings that back, and the
     * cable that had set it is not there then (visit.sh).
     */
    private void noPowerMenu() {
        if ("off".equals(AssistMode.state(this))) return; // the button isn't ours
        try {
            int was = Settings.Global.getInt(getContentResolver(), VERY_LONG_PRESS, -1);
            if (was == 0) return;
            Settings.Global.putInt(getContentResolver(), VERY_LONG_PRESS, 0);
            log.i("power_menu.off was=" + was + " now="
                    + Settings.Global.getInt(getContentResolver(), VERY_LONG_PRESS, -1));
        } catch (RuntimeException e) {
            log.w("power_menu.failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
        }
    }

    // ---- WhatsApp, opened now and then so it stays linked (WhatsappKeep) ----

    private void keepWhatsapp() {
        SharedPreferences prefs = getSharedPreferences("whatsapp", MODE_PRIVATE);
        long now = System.currentTimeMillis();
        int hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY);
        if (!WhatsappKeep.due(now, prefs.getLong("opened", 0), prefs.getLong("tried", 0), hour)) return;
        if (getPackageManager().getLaunchIntentForPackage(WakeActivity.WHATSAPP) == null) return;
        if (((PowerManager) getSystemService(POWER_SERVICE)).isInteractive() || inUse()) return; // the next check
        if (!Net.up(this)) return; // open with no signal, it can't reach its servers
        prefs.edit().putLong("tried", now).apply();
        busy = true;
        log.i("whatsapp.open");
        // His screen goes off after 15 s, and WhatsApp stops with it; and in
        // a sleeping phone these delays would stand still.
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        whatsappAwake = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "keeper:whatsapp");
        whatsappAwake.acquire(WHATSAPP_OPEN_MS + 10_000);
        whatsappLit = pm.newWakeLock(PowerManager.SCREEN_DIM_WAKE_LOCK, "keeper:whatsapp_screen");
        whatsappLit.acquire(WHATSAPP_OPEN_MS + 2_000);
        watch(SETTINGS, WakeActivity.WHATSAPP);
        try {
            startActivity(new Intent(this, WakeActivity.class)
                    .putExtra(WakeActivity.EXTRA_OPEN, WakeActivity.OPEN_WHATSAPP)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION));
        } catch (RuntimeException e) {
            log.w("whatsapp.open_failed err=" + e);
            watch(SETTINGS);
            busy = false;
            return;
        }
        handler.postDelayed(this::sawWhatsapp, WHATSAPP_SEEN_MS);
    }

    private void sawWhatsapp() {
        String front = front();
        if (WakeActivity.WHATSAPP.equals(front)) {
            getSharedPreferences("whatsapp", MODE_PRIVATE).edit()
                    .putLong("opened", System.currentTimeMillis()).apply();
            log.i("whatsapp.opened");
        } else {
            log.w("whatsapp.not_opened front=" + front);
        }
        // Closed either way: it may be there without being seen.
        handler.postDelayed(this::closeWhatsapp, WHATSAPP_OPEN_MS - WHATSAPP_SEEN_MS);
    }

    /**
     * Never left as the top app: after the next unlock his fingers would be
     * on a list of chats. If he pressed the button or a call came in, the
     * screen is his now, and it closes once he is done.
     */
    private void closeWhatsapp() {
        busy = false;
        if (inUse()) {
            handler.postDelayed(this::closeWhatsapp, WHATSAPP_LATER_MS);
            return;
        }
        String front = front();
        boolean lit = ((PowerManager) getSystemService(POWER_SERVICE)).isInteractive();
        watch(SETTINGS);
        // Somebody is using another app: leave them there.
        if (lit && !WakeActivity.WHATSAPP.equals(front) && !"none".equals(front)) {
            log.i("whatsapp.left front=" + front);
            return;
        }
        // By intent, not GLOBAL_ACTION_HOME: that is a key, ignored with the screen off.
        try {
            startActivity(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            log.i("whatsapp.closed lit=" + lit);
        } catch (RuntimeException e) {
            log.w("whatsapp.close_failed err=" + e);
        }
        if (lit) {
            handler.postDelayed(() -> {
                if (!inUse()) performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN);
            }, 800);
        }
    }

    /**
     * Whose windows Android tells this service about: Settings', and
     * WhatsApp's only while it is opened here. Without its events the
     * "active window" stays an old one, and it is never seen open.
     */
    private void watch(String... packages) {
        AccessibilityServiceInfo info = getServiceInfo();
        if (info == null) return;
        info.packageNames = packages;
        setServiceInfo(info);
    }

    /** The app on the screen, or "none". */
    private String front() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        return root == null || root.getPackageName() == null ? "none" : root.getPackageName().toString();
    }

    /** A call, a press, a book, or someone being listened to. */
    private boolean inUse() {
        AudioManager am = getSystemService(AudioManager.class);
        return inCall() || TalkService.inSession || am.isMusicActive()
                || !am.getActiveRecordingConfigurations().isEmpty();
    }

    /** After a restart he can't tell the phone is back: it says so, in waking hours. */
    private void sayReady() {
        long up = SystemClock.elapsedRealtime();
        SharedPreferences prefs = getSharedPreferences("battery_voice", MODE_PRIVATE);
        int boot = Settings.Global.getInt(getContentResolver(), Settings.Global.BOOT_COUNT, -1);
        if (boot == -1 || prefs.getInt("boot", boot) == boot || up > READY_WITHIN_MS) {
            prefs.edit().putInt("boot", boot).apply();
            return;
        }
        prefs.edit().putInt("boot", boot).apply();
        int hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY);
        if (BatteryVoice.night(hour) || inCall() || TalkService.inSession) {
            log.i("ready.skipped hour=" + hour);
            return;
        }
        PhoneVoice.say(this, R.raw.phone_ready, "ready", log);
    }

    // ---- the battery, said out loud ----

    /**
     * The phone tells him itself (BatteryVoice says when). Not over a call
     * or a conversation with Huxley: nothing counts as said then, so the next
     * battery change or check says it.
     */
    private void batteryVoice() {
        if (inCall()) return;
        // A book or the radio can last hours: said in a pause of it, not after.
        boolean stream = TalkService.inSession && TalkService.onlyStream;
        if (TalkService.inSession && !stream) return;
        // Someone is being listened to (Gemini, a voice message): not over him.
        if (!getSystemService(AudioManager.class).getActiveRecordingConfigurations().isEmpty()) return;
        SharedPreferences prefs = getSharedPreferences("battery_voice", MODE_PRIVATE);
        BatteryVoice v = BatteryVoice.load(prefs.getString("state", null), lastCharging);
        // On the charger but not charging (a dead socket, a bad cable) is off it.
        boolean charging = "charging".equals(batteryStatus) || "full".equals(batteryStatus);
        long now = System.currentTimeMillis();
        BatteryVoice.Say say = v.next(batteryPct, charging, now, Calendar.getInstance().get(Calendar.HOUR_OF_DAY));
        if (charging) lastCharging = now;
        if (say == BatteryVoice.Say.NOTHING) { // it may have forgotten (charged)
            String state = v.save();
            if (!state.equals(prefs.getString("state", null))) prefs.edit().putString("state", state).apply();
            return;
        }
        int clip;
        switch (say) {
            case EVENING: clip = R.raw.phone_battery_evening; break;
            case LOW: clip = R.raw.phone_battery_low; break;
            case VERY_LOW: clip = R.raw.phone_battery_very_low; break;
            case CHARGING: clip = R.raw.phone_battery_charging; break;
            default: return;
        }
        log.i("battery.say what=" + say + " pct=" + batteryPct + " plugged=" + plugged + " status=" + batteryStatus);
        String name = say.name().toLowerCase(Locale.ROOT);
        if (!(stream ? TalkService.sayInStream(clip, name) : PhoneVoice.say(this, clip, name, log))) return;
        prefs.edit().putString("state", v.save()).apply();
    }

    // ---- the report ----

    private void readBattery(Intent b) {
        if (b == null) return;
        int level = b.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
        int scale = b.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
        if (level >= 0 && scale > 0) batteryPct = level * 100 / scale;
        plugged = pluggedName(b.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1));
        batteryStatus = statusName(b.getIntExtra(BatteryManager.EXTRA_STATUS, -1));
    }

    /** The report's `plugged` (the phone skill's KNOWN_PLUGGED). */
    static String pluggedName(int extra) {
        switch (extra) {
            case 0: return "none";
            case BatteryManager.BATTERY_PLUGGED_AC: return "ac";
            case BatteryManager.BATTERY_PLUGGED_USB: return "usb";
            case BatteryManager.BATTERY_PLUGGED_WIRELESS: return "wireless";
            case BatteryManager.BATTERY_PLUGGED_DOCK: return "dock";
            default: return "unknown";
        }
    }

    /** The report's `battery`. */
    static String statusName(int extra) {
        switch (extra) {
            case BatteryManager.BATTERY_STATUS_CHARGING: return "charging";
            case BatteryManager.BATTERY_STATUS_DISCHARGING: return "discharging";
            case BatteryManager.BATTERY_STATUS_FULL: return "full";
            case BatteryManager.BATTERY_STATUS_NOT_CHARGING: return "not_charging";
            default: return "unknown";
        }
    }

    /** One status report to the server (see Reporter); no-op when not configured. */
    private void report(String reason) {
        JSONObject d = new JSONObject();
        try {
            d.put("schema", 1);
            d.put("reason", reason);
            d.put("pct", batteryPct);
            d.put("plugged", plugged);
            d.put("battery", batteryStatus);
            // "disabled": off because hotspot.sh said so (the server warns only on "off").
            d.put("hotspot", !isOn() && !wantOn() ? "disabled" : apState == -1 ? "unknown" : isOn() ? "on" : "off");
            d.put("failures", failures);
            d.put("version", version);
            d.put("uptime_s", SystemClock.elapsedRealtime() / 1000);
            d.put("assistant", AssistMode.state(this));
        } catch (JSONException e) {
            return;
        }
        sentPct = batteryPct;
        sentPlugged = plugged;
        sentAt = SystemClock.elapsedRealtime();
        Reporter.send(this, d, log);
    }

    // ---- helpers ----

    private boolean inCall() {
        AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
        int mode = am.getMode();
        return mode == AudioManager.MODE_IN_CALL || mode == AudioManager.MODE_IN_COMMUNICATION
                || mode == AudioManager.MODE_RINGTONE;
    }

    /** At most until the night starts or ends: the sounds change then. */
    private void setTick(long delayMs) {
        Calendar c = Calendar.getInstance();
        long edge = BatteryVoice.toNightEdgeMs(c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE));
        Ticks.arm(this, Math.min(delayMs, edge));
    }

    static String name(int state) {
        switch (state) {
            case AP_DISABLING: return "disabling";
            case AP_DISABLED: return "disabled";
            case AP_ENABLING: return "enabling";
            case AP_ENABLED: return "enabled";
            case AP_FAILED: return "failed";
            default: return "unknown(" + state + ")";
        }
    }

    private static boolean startsWith(CharSequence s, String prefix) {
        return s.toString().toLowerCase().startsWith(prefix.toLowerCase());
    }

    private static String shorten(CharSequence s) {
        if (s == null) return "-";
        String t = s.toString();
        return t.length() > 40 ? t.substring(0, 40) : t;
    }
}
