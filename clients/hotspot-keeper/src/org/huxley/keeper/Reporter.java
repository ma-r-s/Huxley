package org.huxley.keeper;

import android.content.Context;
import android.os.PowerManager;
import android.os.SystemClock;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/**
 * Tells the Huxley server how the phone is: battery, charger, hotspot. One
 * GET per report, `<report_url>?data=<JSON>` with `Authorization: Bearer`
 * (the server's event route takes GET only). It goes over mobile data, so it
 * arrives even while the hotspot is off. A report that fails is not queued:
 * the next one (at most 15 min later) carries the newer state anyway.
 * The URL and token come from build.sh (never from the repo); without them
 * nothing is sent.
 */
final class Reporter {
    private Reporter() {}

    private static final ExecutorService NET = Executors.newSingleThreadExecutor();
    private static final int TIMEOUT_MS = 15_000;

    static boolean configured(Context ctx) {
        return !ctx.getString(R.string.report_url).isEmpty()
                && !ctx.getString(R.string.report_token).isEmpty();
    }

    static void send(Context ctx, JSONObject data, KeeperLog log) {
        if (!configured(ctx)) return;
        Context app = ctx.getApplicationContext();
        PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
        PowerManager.WakeLock wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "keeper:report");
        wl.acquire(TIMEOUT_MS * 2L);
        NET.execute(() -> {
            long t0 = SystemClock.elapsedRealtime();
            HttpURLConnection c = null;
            try {
                String url = app.getString(R.string.report_url) + "?data="
                        + URLEncoder.encode(data.toString(), StandardCharsets.UTF_8.name());
                c = (HttpURLConnection) new URL(url).openConnection();
                c.setConnectTimeout(TIMEOUT_MS);
                c.setReadTimeout(TIMEOUT_MS);
                c.setUseCaches(false);
                c.setRequestProperty("Authorization", "Bearer " + app.getString(R.string.report_token));
                c.setRequestProperty("User-Agent", "hotspot-keeper/" + data.optString("version"));
                int code = c.getResponseCode();
                long ms = SystemClock.elapsedRealtime() - t0;
                String line = "report reason=" + data.optString("reason") + " pct=" + data.optInt("pct")
                        + " plugged=" + data.optString("plugged") + " hotspot=" + data.optString("hotspot")
                        + " http=" + code + " ms=" + ms;
                if (code / 100 == 2) log.i(line); else log.w(line);
            } catch (Exception e) {
                log.w("report.failed reason=" + data.optString("reason") + " err="
                        + e.getClass().getSimpleName() + ":" + e.getMessage()
                        + " ms=" + (SystemClock.elapsedRealtime() - t0));
            } finally {
                if (c != null) c.disconnect();
                if (wl.isHeld()) wl.release();
            }
        });
    }
}
