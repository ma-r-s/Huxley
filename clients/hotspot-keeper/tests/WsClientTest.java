package org.huxley.keeper;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * The WebSocket client against a tiny server on this machine: messages both
 * ways, pings, closes, a refused upgrade, and an uplink that stops taking
 * data (the write must not hang its caller, and the socket must close).
 * Run by tests/run.sh.
 */
final class WsClientTest {
    private WsClientTest() {}

    /** Records what the client hears. */
    static final class Ears implements WsClient.Listener {
        final LinkedBlockingQueue<String> texts = new LinkedBlockingQueue<>();
        final CountDownLatch closed = new CountDownLatch(1);
        final AtomicInteger closes = new AtomicInteger();
        volatile String why;

        @Override
        public void onText(String text) {
            texts.add(text);
        }

        @Override
        public void onClosed(String why) {
            this.why = why;
            closes.incrementAndGet();
            closed.countDown();
        }
    }

    /** One accepted connection, upgraded (or refused with `status`). */
    static final class Peer {
        final Socket s;
        final InputStream in;
        final OutputStream out;

        Peer(Socket s) throws IOException {
            this.s = s;
            this.in = s.getInputStream();
            this.out = s.getOutputStream();
        }

        void upgrade(String status) throws Exception {
            String key = null;
            StringBuilder line = new StringBuilder();
            while (true) {
                int b = in.read();
                if (b < 0) throw new IOException("eof");
                if (b == '\n') {
                    String l = line.toString().trim();
                    if (l.isEmpty()) break;
                    if (l.toLowerCase().startsWith("sec-websocket-key:")) key = l.substring(18).trim();
                    line.setLength(0);
                } else {
                    line.append((char) b);
                }
            }
            if (status != null) {
                out.write(("HTTP/1.1 " + status + "\r\nContent-Length: 0\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
                out.flush();
                return;
            }
            String accept = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-1")
                    .digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").getBytes(StandardCharsets.US_ASCII)));
            out.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    + "Sec-WebSocket-Accept: " + accept + "\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
            out.flush();
        }

        void send(int op, byte[] payload) throws IOException {
            ByteArrayOutputStream f = new ByteArrayOutputStream();
            f.write(0x80 | op);
            if (payload.length < 126) {
                f.write(payload.length);
            } else {
                f.write(126);
                f.write(payload.length >>> 8);
                f.write(payload.length);
            }
            f.write(payload, 0, payload.length);
            out.write(f.toByteArray());
            out.flush();
        }

        /** {opcode, payload...} of the next client frame (unmasked). */
        byte[][] read() throws IOException {
            int b0 = in.read();
            int b1 = in.read();
            if (b0 < 0 || b1 < 0) throw new IOException("eof");
            T.check((b1 & 0x80) != 0, "client frames are masked");
            long len = b1 & 0x7F;
            if (len == 126) len = (in.read() << 8) | in.read();
            else if (len == 127) {
                len = 0;
                for (int i = 0; i < 8; i++) len = (len << 8) | in.read();
            }
            byte[] mask = in.readNBytes(4);
            byte[] p = in.readNBytes((int) len);
            for (int i = 0; i < p.length; i++) p[i] ^= mask[i & 3];
            return new byte[][] {{(byte) (b0 & 0x0F)}, p};
        }
    }

    static void run() throws Exception {
        try (ServerSocket server = new ServerSocket(0)) {
            String url = "ws://127.0.0.1:" + server.getLocalPort() + "/";
            roundTrip(server, url);
            refused(server, url);
            serverClose(server, url);
            stalledUplink(server, url);
        }
    }

    private static Peer accept(ServerSocket server, String status) throws Exception {
        Peer p = new Peer(server.accept());
        p.upgrade(status);
        return p;
    }

    private static void roundTrip(ServerSocket server, String url) throws Exception {
        Ears ears = new Ears();
        Thread t = new Thread(() -> {
            try {
                Peer p = accept(server, null);
                p.send(0x1, "{\"type\":\"hello\"}".getBytes(StandardCharsets.UTF_8));
                p.send(0x9, "ping!".getBytes(StandardCharsets.UTF_8));
                // The pong and the client's messages may come in either order.
                String pong = null;
                java.util.List<String> texts = new java.util.ArrayList<>();
                while (pong == null || texts.size() < 2) {
                    byte[][] f = p.read();
                    if (f[0][0] == 0xA) pong = new String(f[1], StandardCharsets.UTF_8);
                    else if (f[0][0] == 0x1) texts.add(new String(f[1], StandardCharsets.UTF_8));
                    else T.fail("unexpected opcode " + f[0][0]);
                }
                T.eq(pong, "ping!", "a ping is answered with a pong carrying its payload");
                T.eq(texts.get(0), "hi \u00f1", "a text message arrives whole");
                T.eq(texts.get(1).length(), 70_000, "a 70 KB message (64-bit length) arrives whole");
                byte[][] close = p.read();
                T.eq(close[0][0], (byte) 0x8, "close() sends a close frame");
                p.s.close();
            } catch (Exception e) {
                T.fail("server: " + e);
            }
        });
        t.start();
        WsClient c = WsClient.connect(url, "token", ears);
        T.check(ears.texts.isEmpty(), "nothing is read before start()");
        c.start();
        T.eq(ears.texts.poll(2, TimeUnit.SECONDS), "{\"type\":\"hello\"}", "the server's message is heard");
        T.check(c.send("hi ñ"), "send queues");
        T.check(c.send("x".repeat(70_000)), "a big send queues");
        c.close();
        T.check(ears.closed.await(3, TimeUnit.SECONDS), "onClosed after close()");
        t.join(3_000);
        T.eq(ears.closes.get(), 1, "onClosed exactly once");
        T.check(!c.send("late"), "send after close says no");
    }

    private static void refused(ServerSocket server, String url) throws Exception {
        Thread t = new Thread(() -> {
            try {
                accept(server, "403 Forbidden").s.close();
            } catch (Exception e) {
                T.fail("server: " + e);
            }
        });
        t.start();
        try {
            WsClient.connect(url, "", new Ears());
            T.fail("a 403 must not connect");
        } catch (WsClient.Refused e) {
            T.eq(e.code, 403, "the refusal carries its HTTP code");
        }
        t.join(3_000);
    }

    private static void serverClose(ServerSocket server, String url) throws Exception {
        Ears ears = new Ears();
        Thread t = new Thread(() -> {
            try {
                Peer p = accept(server, null);
                p.send(0x8, new byte[] {0x03, (byte) 0xF0}); // 1008
                Thread.sleep(200);
                p.s.close();
            } catch (Exception e) {
                T.fail("server: " + e);
            }
        });
        t.start();
        WsClient c = WsClient.connect(url, "", ears);
        c.start();
        T.check(ears.closed.await(3, TimeUnit.SECONDS), "a server close is heard");
        T.eq(ears.why, "server_close 1008", "with its code");
        T.check(c.isClosed(), "and the client is closed");
        t.join(3_000);
    }

    /** The server stops reading: sends must keep returning at once, and the socket must close. */
    private static void stalledUplink(ServerSocket server, String url) throws Exception {
        Ears ears = new Ears();
        CountDownLatch done = new CountDownLatch(1);
        server.setReceiveBufferSize(4096);
        Thread t = new Thread(() -> {
            try {
                Peer p = accept(server, null);
                done.await(15, TimeUnit.SECONDS); // never reads
                p.s.close();
            } catch (Exception e) {
                T.fail("server: " + e);
            }
        });
        t.start();
        WsClient c = WsClient.connect(url, "", ears);
        c.start();
        String audio = "{\"type\":\"audio\",\"data\":\"" + "A".repeat(6_400) + "\"}"; // 100 ms of speech
        long t0 = System.nanoTime();
        long slowest = 0;
        int sent = 0;
        while (!c.isClosed() && System.nanoTime() - t0 < 10_000_000_000L) {
            long s0 = System.nanoTime();
            if (c.send(audio)) sent++;
            slowest = Math.max(slowest, System.nanoTime() - s0);
            c.checkStall();
            Thread.sleep(20);
        }
        long ms = (System.nanoTime() - t0) / 1_000_000;
        T.check(slowest < 50_000_000L, "no send blocks (slowest " + slowest / 1_000_000 + " ms)");
        T.check(ears.closed.await(1, TimeUnit.SECONDS), "a stalled uplink closes the socket (after " + ms + " ms, "
                + sent + " sends)");
        T.check(ms < 8_000, "within a few seconds (" + ms + " ms)");
        T.eq(ears.why, "write_stall", "as a stall");
        done.countDown();
        t.join(3_000);
    }
}
