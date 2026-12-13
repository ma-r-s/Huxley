package org.huxley.keeper;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.zip.GZIPOutputStream;

/**
 * The plain-Java half of looking after itself from afar (UpdateJob): the
 * server's `/companion` addresses (docs/protocol.md) and the log cut into
 * slices that fit in a URL. Tested by tests/CompanionTest.java.
 */
final class Companion {
    private Companion() {}

    /** Bytes per slice: 12 KB of base64, under the tunnel's 16 KB URL limit. */
    static final int PART_BYTES = 9 * 1024;

    /** `wss://host/path?x` to `https://host`; null if it isn't a ws URL. */
    static String base(String talkUrl) {
        if (talkUrl == null || !talkUrl.matches("^wss?://[^/?#]+.*")) return null;
        String http = talkUrl.replaceFirst("^ws", "http");
        int end = http.indexOf("://") + 3;
        while (end < http.length() && "/?#".indexOf(http.charAt(end)) < 0) end++;
        return http.substring(0, end);
    }

    /** The paths that hand in `log` under `id`, in order. */
    static List<String> logPaths(String id, byte[] log) throws IOException {
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        try (GZIPOutputStream gz = new GZIPOutputStream(buf)) {
            gz.write(log);
        }
        byte[] all = buf.toByteArray();
        int parts = (all.length + PART_BYTES - 1) / PART_BYTES;
        List<String> out = new ArrayList<>();
        for (int i = 0; i < parts; i++) {
            int from = i * PART_BYTES;
            byte[] part = java.util.Arrays.copyOfRange(all, from, Math.min(all.length, from + PART_BYTES));
            out.add("/companion/log?id=" + id + "&part=" + i + "&parts=" + parts + "&data="
                    + new String(Base64.getUrlEncoder().encode(part), StandardCharsets.US_ASCII).replace("=", "%3D"));
        }
        return out;
    }

    static String sha256(byte[] data) {
        try {
            StringBuilder hex = new StringBuilder();
            for (byte b : MessageDigest.getInstance("SHA-256").digest(data)) hex.append(String.format("%02x", b));
            return hex.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
