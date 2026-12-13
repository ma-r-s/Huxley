package org.huxley.keeper;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.net.URLDecoder;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.Random;
import java.util.zip.GZIPInputStream;

/** The server's addresses and the log in slices. Run by tests/run.sh. */
final class CompanionTest {
    private CompanionTest() {}

    static void run() throws Exception {
        T.eq(Companion.base("wss://h.example.com/ws?lang=es"), "https://h.example.com", "wss is https");
        T.eq(Companion.base("wss://h.example.com"), "https://h.example.com", "no path");
        T.eq(Companion.base("wss://h.example.com?x=1"), "https://h.example.com", "a query right after the host");
        T.eq(Companion.base("ws://localhost:8799/"), "http://localhost:8799", "ws is http, the port stays");
        for (String bad : new String[] {null, "", "https://h", "wss://", "wss:///x"}) {
            T.eq(Companion.base(bad), null, "not a voice address: " + bad);
        }
        T.eq(Companion.sha256("abc".getBytes()),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", "sha256");

        byte[] log = new byte[40_000];
        new Random(7).nextBytes(log); // doesn't compress: several slices
        List<String> paths = Companion.logPaths("ask-1", log);
        T.eq(paths.size(), 5, "40 KB in 9 KB slices");
        ByteArrayOutputStream all = new ByteArrayOutputStream();
        for (int i = 0; i < paths.size(); i++) {
            String p = paths.get(i);
            T.check(p.length() < 14_000, "fits in a URL: " + p.length());
            T.check(p.startsWith("/companion/log?id=ask-1&part=" + i + "&parts=5&data="), "its address: " + i);
            String data = URLDecoder.decode(p.substring(p.indexOf("&data=") + 6), "UTF-8");
            all.write(Base64.getUrlDecoder().decode(data));
        }
        byte[] back = new GZIPInputStream(new ByteArrayInputStream(all.toByteArray())).readAllBytes();
        T.check(Arrays.equals(back, log), "the slices joined are the log");
        T.eq(Companion.logPaths("x", new byte[0]).size(), 1, "an empty log is one slice");
    }
}
