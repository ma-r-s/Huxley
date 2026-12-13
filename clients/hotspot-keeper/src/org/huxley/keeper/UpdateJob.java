package org.huxley.keeper;

import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.media.AudioManager;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Lets the app be fixed with nobody near the phone (T1.67): every 15 min or
 * so it asks the server which build to run and installs it, and hands in
 * its log when asked, or once a day. The cable's adb is lost at every
 * restart; this isn't.
 *
 * In its own process (AndroidManifest), so a build whose main process keeps
 * crashing can still be replaced. Installing needs no tap: the app updates
 * itself. Android refuses a build signed with another key or older than this
 * one. Never while he is on a call or talking to Huxley.
 */
public class UpdateJob extends JobService {
    private static final int JOB_ID = 1;
    private static final long EVERY_MS = 15 * 60_000L;
    private static final long LOG_EVERY_MS = 24 * 60 * 60_000L;
    private static final int TIMEOUT_MS = 20_000;
    private static final int MAX_APK = 32 * 1024 * 1024;
    private static final int MAX_JSON = 64 * 1024;
    /** A build that failed to install this often is left alone. */
    static final int MAX_TRIES = 3;
    static final String PREFS = "update";

    private volatile Thread worker;

    /** Idempotent: called whenever the app starts doing something. */
    static void arm(Context ctx, KeeperLog log) {
        if (Companion.base(ctx.getString(R.string.talk_url)) == null) return;
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js.getPendingJob(JOB_ID) != null) return;
        int r = js.schedule(new JobInfo.Builder(JOB_ID, new ComponentName(ctx, UpdateJob.class))
                .setPeriodic(EVERY_MS)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true)
                .build());
        log.i("update.armed ok=" + (r == JobScheduler.RESULT_SUCCESS));
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        KeeperLog log = new KeeperLog(this);
        Thread t = new Thread(() -> {
            try {
                run(log);
            } catch (Exception e) {
                log.w("update.failed err=" + e.getClass().getSimpleName() + ":" + e.getMessage());
            } finally {
                worker = null;
                jobFinished(params, false); // the next period tries again
            }
        }, "update");
        worker = t;
        t.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        Thread t = worker;
        if (t != null) t.interrupt();
        return false;
    }

    private void run(KeeperLog log) throws IOException, JSONException, PackageManager.NameNotFoundException {
        String base = Companion.base(getString(R.string.talk_url));
        if (base == null) return;
        JSONObject manifest = new JSONObject(new String(
                get(base + "/companion/manifest.json", MAX_JSON), StandardCharsets.UTF_8));
        sendLog(base, manifest.isNull("log") ? null : manifest.getString("log"), log);
        JSONObject app = manifest.optJSONObject("app");
        if (app == null) return;
        long offered = app.getLong("version_code");
        long mine = getPackageManager().getPackageInfo(getPackageName(), 0).getLongVersionCode();
        if (offered <= mine) return;
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        int tries = prefs.getLong("code", 0) == offered ? prefs.getInt("tries", 0) : 0;
        if (tries >= MAX_TRIES) return; // logged when it gave up
        String busy = busy();
        if (busy != null) {
            log.i("update.waits version=" + offered + " why=" + busy);
            return;
        }
        byte[] apk = get(base + app.getString("url"), MAX_APK);
        if (apk.length != app.getLong("size") || !Companion.sha256(apk).equals(app.getString("sha256"))) {
            log.w("update.bad_download version=" + offered + " bytes=" + apk.length);
            return;
        }
        busy = busy(); // the download can take a minute
        if (busy != null) {
            log.i("update.waits version=" + offered + " why=" + busy);
            return;
        }
        prefs.edit().putLong("code", offered).putInt("tries", tries + 1).commit();
        log.i("update.install from=" + mine + " to=" + offered + " bytes=" + apk.length + " try=" + (tries + 1)
                + (tries + 1 == MAX_TRIES ? " last_try=true" : ""));
        install(apk, offered, log);
    }

    /** Installing restarts the app: never under a call, a talk or a phrase. */
    private String busy() {
        AudioManager am = getSystemService(AudioManager.class);
        if (am.getMode() != AudioManager.MODE_NORMAL) return "call";
        if (!am.getActiveRecordingConfigurations().isEmpty()) return "listening";
        if (am.isMusicActive()) return "sound";
        return null;
    }

    private void install(byte[] apk, long version, KeeperLog log) throws IOException {
        File f = new File(getCacheDir(), "update.apk");
        Files.write(f.toPath(), apk);
        try {
            PackageInfo info = getPackageManager().getPackageArchiveInfo(f.getPath(), 0);
            if (info == null || !getPackageName().equals(info.packageName) || info.getLongVersionCode() != version) {
                log.w("update.not_this_app version=" + version + " file="
                        + (info == null ? "unreadable" : info.packageName + "/" + info.getLongVersionCode()));
                return;
            }
        } finally {
            f.delete();
        }
        PackageInstaller pi = getPackageManager().getPackageInstaller();
        for (PackageInstaller.SessionInfo old : pi.getMySessions()) {
            try {
                pi.abandonSession(old.getSessionId());
            } catch (RuntimeException ignored) {
                // already gone
            }
        }
        PackageInstaller.SessionParams p =
                new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        p.setAppPackageName(getPackageName());
        p.setSize(apk.length);
        p.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        int id = pi.createSession(p);
        try (PackageInstaller.Session s = pi.openSession(id)) {
            try (OutputStream out = s.openWrite("app", 0, apk.length)) {
                out.write(apk);
                s.fsync(out);
            }
            PendingIntent done = PendingIntent.getBroadcast(this, id,
                    new Intent(this, UpdateReceiver.class).setAction(UpdateReceiver.ACTION_RESULT)
                            .putExtra("version", version),
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
            s.commit(done.getIntentSender());
        }
    }

    /** The whole log when someone asked for it, and once a day by itself. */
    private void sendLog(String base, String wanted, KeeperLog log) throws IOException {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        long now = System.currentTimeMillis();
        long since = now - prefs.getLong("log_at", 0);
        String id = wanted;
        if (id == null) {
            if (since >= 0 && since < LOG_EVERY_MS) return;
            id = "daily-" + now / 1000;
        }
        File dir = getExternalFilesDir(null);
        File f = dir == null ? null : new File(dir, "keeper.log");
        if (f == null || !f.exists()) return;
        byte[] text = Files.readAllBytes(f.toPath());
        java.util.List<String> paths = Companion.logPaths(id, text);
        for (String path : paths) get(base + path, MAX_JSON);
        prefs.edit().putLong("log_at", now).apply();
        log.i("log.sent id=" + id + " bytes=" + text.length + " parts=" + paths.size());
    }

    private byte[] get(String url, int max) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(TIMEOUT_MS);
            c.setReadTimeout(TIMEOUT_MS);
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false); // the token goes to this host only
            c.setRequestProperty("Authorization", "Bearer " + getString(R.string.talk_token));
            int code = c.getResponseCode();
            if (code != 200) throw new IOException("http " + code); // never the URL: it can hold the log
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] b = new byte[16 * 1024];
                for (int n; (n = in.read(b)) >= 0; ) {
                    if (Thread.interrupted()) throw new IOException("stopped");
                    out.write(b, 0, n);
                    if (out.size() > max) throw new IOException("too big");
                }
                return out.toByteArray();
            }
        } finally {
            c.disconnect();
        }
    }
}
