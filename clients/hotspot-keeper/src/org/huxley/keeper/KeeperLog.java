package org.huxley.keeper;

import android.content.Context;
import android.util.Log;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * One line per event, to logcat (tag HotspotKeeper) and to
 * Android/data/org.huxley.keeper/files/keeper.log, which adb can pull
 * without root. Kept under 256 KB by dropping the older half.
 */
final class KeeperLog {
    private static final String TAG = "HotspotKeeper";
    private static final long MAX_BYTES = 256 * 1024;
    // Every instance writes the same file, from several threads.
    private static final Object LOCK = new Object();
    private final File file;

    KeeperLog(Context context) {
        File dir = context.getExternalFilesDir(null);
        file = dir == null ? null : new File(dir, "keeper.log");
    }

    void i(String line) {
        Log.i(TAG, line);
        write("I " + line);
    }

    void w(String line) {
        Log.w(TAG, line);
        write("W " + line);
    }

    private void write(String line) {
        if (file == null) return;
        String ts = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ssZ", Locale.US).format(new Date());
        synchronized (LOCK) {
            try {
                if (file.length() > MAX_BYTES) trim();
                try (FileWriter w = new FileWriter(file, true)) {
                    w.write(ts + " " + line + "\n");
                }
            } catch (IOException e) {
                Log.w(TAG, "log.write_failed " + e);
            }
        }
    }

    private void trim() throws IOException {
        byte[] tail;
        try (RandomAccessFile f = new RandomAccessFile(file, "r")) {
            long keep = f.length() / 2;
            f.seek(f.length() - keep);
            tail = new byte[(int) keep];
            f.readFully(tail);
        }
        try (java.io.FileOutputStream out = new java.io.FileOutputStream(file, false)) {
            out.write(tail);
        }
    }
}
