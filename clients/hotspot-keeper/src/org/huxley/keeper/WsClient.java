package org.huxley.keeper;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.Locale;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * A minimal WebSocket client (RFC 6455) for the Huxley voice socket: text
 * and binary frames out (masked, as a client must) and in, pings answered,
 * close. The app has no third-party libraries and Android ships no
 * WebSocket client. Plain Java (tests/WsClientTest.java runs it on the Mac).
 *
 * Nothing here blocks its caller: send() queues, and one writer thread
 * writes. A write stuck longer than WRITE_STALL_MS (a mobile uplink that
 * stopped) or a backlog over MAX_PENDING closes the socket; checkStall()
 * notices it between sends. The reader gives up after READ_TIMEOUT_MS of
 * silence: the server pings every 20 s, so a live link is never that quiet.
 * The listener hears every inbound message, then onClosed once.
 */
final class WsClient {
    interface Listener {
        void onText(String text);

        /** A binary message (an Opus packet on an `audio=opus` socket). */
        default void onBinary(byte[] data) {}

        /** Once, when the socket ends for any reason (`why` for the log). */
        void onClosed(String why);
    }

    /** The server answered the upgrade with something other than 101. */
    static final class Refused extends IOException {
        final int code;

        Refused(int code, String status) {
            super("handshake: " + status);
            this.code = code;
        }
    }

    private static final int CONNECT_TIMEOUT_MS = 5_000;
    static final int READ_TIMEOUT_MS = 60_000;
    static final long WRITE_STALL_MS = 3_000;
    // About 30 s of speech (24 kHz PCM16 in base64 is ~64 KB/s): a slow
    // uplink that still moves gets through a long sentence.
    static final int MAX_PENDING = 2 * 1024 * 1024;
    private static final int MAX_MESSAGE = 4 * 1024 * 1024;
    private static final long CLOSE_GRACE_MS = 1_000;
    private static final byte[] END = new byte[0];
    private static final SecureRandom RNG = new SecureRandom();

    private final Socket socket;
    private final InputStream in;
    private final OutputStream out;
    private final Listener listener;
    private final AtomicBoolean closed = new AtomicBoolean();
    private final AtomicBoolean started = new AtomicBoolean();
    private final LinkedBlockingQueue<byte[]> outq = new LinkedBlockingQueue<>();
    private final AtomicInteger pending = new AtomicInteger();
    private volatile long writingSince; // ms (nanoTime), 0 when not writing
    private final AtomicLong bytesOut = new AtomicLong(); // written to the socket
    private final AtomicLong bytesIn = new AtomicLong(); // message payloads read

    private WsClient(Socket socket, Listener listener) throws IOException {
        this.socket = socket;
        this.in = socket.getInputStream();
        this.out = socket.getOutputStream();
        this.listener = listener;
    }

    /**
     * Connects and completes the handshake (blocking). Nothing is read or
     * written after that until start(), so the caller can hold the client
     * before its first message arrives.
     */
    static WsClient connect(String url, String bearer, Listener listener) throws IOException {
        URI u = URI.create(url);
        boolean tls = "wss".equalsIgnoreCase(u.getScheme());
        if (!tls && !"ws".equalsIgnoreCase(u.getScheme())) throw new IOException("scheme " + u.getScheme());
        String host = u.getHost();
        if (host == null) throw new IOException("no host");
        int port = u.getPort() > 0 ? u.getPort() : (tls ? 443 : 80);
        Socket raw = new Socket();
        Socket s = raw;
        try {
            raw.connect(new InetSocketAddress(host, port), CONNECT_TIMEOUT_MS);
            raw.setTcpNoDelay(true);
            raw.setSoTimeout(CONNECT_TIMEOUT_MS);
            if (tls) {
                SSLSocket ssl = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault())
                        .createSocket(raw, host, port, true);
                s = ssl;
                // The name is checked inside the handshake (as HTTPS does),
                // the same on Android and on a desktop JDK, whose default
                // HostnameVerifier refuses everything.
                SSLParameters params = ssl.getSSLParameters();
                params.setEndpointIdentificationAlgorithm("HTTPS");
                ssl.setSSLParameters(params);
                ssl.startHandshake();
            }
            WsClient c = new WsClient(s, listener);
            c.handshake(u, host, port, tls, bearer);
            s.setSoTimeout(READ_TIMEOUT_MS);
            return c;
        } catch (IOException | RuntimeException e) {
            try {
                s.close();
            } catch (IOException ignored) {
                // failing anyway
            }
            throw e;
        }
    }

    /** Starts reading and writing (once). */
    void start() {
        if (!started.compareAndSet(false, true)) return;
        Thread reader = new Thread(this::readLoop, "ws-reader");
        reader.setDaemon(true);
        reader.start();
        Thread writer = new Thread(this::writeLoop, "ws-writer");
        writer.setDaemon(true);
        writer.start();
    }

    private void handshake(URI u, String host, int port, boolean tls, String bearer) throws IOException {
        byte[] nonce = new byte[16];
        RNG.nextBytes(nonce);
        String path = (u.getRawPath() == null || u.getRawPath().isEmpty()) ? "/" : u.getRawPath();
        if (u.getRawQuery() != null) path += "?" + u.getRawQuery();
        boolean defaultPort = port == (tls ? 443 : 80);
        StringBuilder req = new StringBuilder()
                .append("GET ").append(path).append(" HTTP/1.1\r\n")
                .append("Host: ").append(host).append(defaultPort ? "" : ":" + port).append("\r\n")
                .append("Upgrade: websocket\r\nConnection: Upgrade\r\n")
                .append("Sec-WebSocket-Key: ").append(Base64.getEncoder().encodeToString(nonce)).append("\r\n")
                .append("Sec-WebSocket-Version: 13\r\n");
        if (bearer != null && !bearer.isEmpty()) req.append("Authorization: Bearer ").append(bearer).append("\r\n");
        req.append("\r\n");
        out.write(req.toString().getBytes(StandardCharsets.US_ASCII));
        out.flush();
        // Status line and headers, up to the blank line, byte by byte: what
        // follows stays unread for the reader.
        ByteArrayOutputStream head = new ByteArrayOutputStream();
        int state = 0;
        while (state < 4) {
            int b = in.read();
            if (b < 0) throw new IOException("closed during handshake");
            head.write(b);
            if (head.size() > 16 * 1024) throw new IOException("handshake too long");
            state = (b == (state % 2 == 0 ? '\r' : '\n')) ? state + 1 : (b == '\r' ? 1 : 0);
        }
        String status = head.toString("ISO-8859-1").split("\r\n", 2)[0].trim();
        String[] parts = status.split(" ");
        int code = -1;
        try {
            if (parts.length > 1) code = Integer.parseInt(parts[1]);
        } catch (NumberFormatException ignored) {
            // stays -1
        }
        if (code != 101) throw new Refused(code, status);
    }

    /** Queues one text message; false if the socket is gone or stalled. */
    boolean send(String text) {
        if (closed.get()) return false;
        if (stalled()) {
            finish("write_stall");
            return false;
        }
        enqueue(frame(0x1, text.getBytes(StandardCharsets.UTF_8)));
        return true;
    }

    /** Queues one binary message; false if the socket is gone or stalled. */
    boolean sendBinary(byte[] data) {
        if (closed.get()) return false;
        if (stalled()) {
            finish("write_stall");
            return false;
        }
        enqueue(frame(0x2, data));
        return true;
    }

    /** Bytes written to the socket so far (frames, after the handshake). */
    long bytesOut() {
        return bytesOut.get();
    }

    /** Bytes of message payload read so far. */
    long bytesIn() {
        return bytesIn.get();
    }

    /** Closes the socket if a write is stuck; call it every few hundred ms. */
    void checkStall() {
        if (!closed.get() && stalled()) finish("write_stall");
    }

    /** A normal close: the close frame if it can go out, the socket within a second regardless. */
    void close() {
        if (closed.get()) return;
        if (started.get() && !stalled()) {
            enqueue(frame(0x8, new byte[] {0x03, (byte) 0xE8})); // 1000 normal
            outq.add(END);
            Thread t = new Thread(() -> {
                try {
                    Thread.sleep(CLOSE_GRACE_MS);
                } catch (InterruptedException ignored) {
                    // closing anyway
                }
                finish("client_close");
            }, "ws-close");
            t.setDaemon(true);
            t.start();
        } else {
            finish("client_close");
        }
    }

    boolean isClosed() {
        return closed.get();
    }

    private boolean stalled() {
        long w = writingSince;
        return (w != 0 && nowMs() - w > WRITE_STALL_MS) || pending.get() > MAX_PENDING;
    }

    private void enqueue(byte[] f) {
        pending.addAndGet(f.length);
        outq.add(f);
    }

    private static byte[] frame(int opcode, byte[] payload) {
        int n = payload.length;
        ByteArrayOutputStream f = new ByteArrayOutputStream(n + 14);
        f.write(0x80 | opcode);
        if (n < 126) {
            f.write(0x80 | n);
        } else if (n < 65536) {
            f.write(0x80 | 126);
            f.write(n >>> 8);
            f.write(n);
        } else {
            f.write(0x80 | 127);
            for (int i = 7; i >= 0; i--) f.write((int) (((long) n) >>> (8 * i)));
        }
        byte[] mask = new byte[4];
        RNG.nextBytes(mask);
        f.write(mask, 0, 4);
        byte[] masked = new byte[n];
        for (int i = 0; i < n; i++) masked[i] = (byte) (payload[i] ^ mask[i & 3]);
        f.write(masked, 0, n);
        return f.toByteArray();
    }

    private void writeLoop() {
        try {
            while (!closed.get()) {
                byte[] f = outq.take();
                if (f == END) {
                    finish("client_close");
                    return;
                }
                writingSince = nowMs();
                out.write(f);
                out.flush();
                writingSince = 0;
                bytesOut.addAndGet(f.length);
                pending.addAndGet(-f.length);
            }
        } catch (InterruptedException e) {
            finish("write: interrupted");
        } catch (IOException | RuntimeException e) {
            finish("write: " + e.getClass().getSimpleName());
        }
    }

    private void readLoop() {
        ByteArrayOutputStream message = new ByteArrayOutputStream();
        int messageOp = 0;
        try {
            while (!closed.get()) {
                int b0 = readByte();
                int b1 = readByte();
                boolean fin = (b0 & 0x80) != 0;
                int op = b0 & 0x0F;
                long len = b1 & 0x7F;
                if (len == 126) {
                    len = ((long) readByte() << 8) | readByte();
                } else if (len == 127) {
                    len = 0;
                    for (int i = 0; i < 8; i++) len = (len << 8) | readByte();
                }
                if (len < 0 || len > MAX_MESSAGE) throw new IOException("frame length " + len);
                byte[] mask = null;
                if ((b1 & 0x80) != 0) {
                    mask = new byte[4];
                    readFully(mask);
                }
                byte[] payload = new byte[(int) len];
                readFully(payload);
                bytesIn.addAndGet(payload.length);
                if (mask != null) for (int i = 0; i < payload.length; i++) payload[i] ^= mask[i & 3];
                if (op == 0x8) {
                    String why = "server_close";
                    if (payload.length >= 2) why += " " + (((payload[0] & 0xFF) << 8) | (payload[1] & 0xFF));
                    finish(why);
                    return;
                } else if (op == 0x9) {
                    enqueue(frame(0xA, payload));
                } else if (op == 0x1 || op == 0x2 || op == 0x0) {
                    if (op != 0x0) {
                        messageOp = op;
                        message.reset();
                    }
                    message.write(payload, 0, payload.length);
                    if (message.size() > MAX_MESSAGE) throw new IOException("message too big");
                    if (fin) {
                        if (!closed.get()) {
                            if (messageOp == 0x1) listener.onText(message.toString("UTF-8"));
                            else listener.onBinary(message.toByteArray());
                        }
                        message.reset();
                    }
                }
            }
        } catch (IOException | RuntimeException e) {
            finish("read: " + e.getClass().getSimpleName() + (e.getMessage() == null ? "" : " " + e.getMessage()));
        }
    }

    private int readByte() throws IOException {
        int b = in.read();
        if (b < 0) throw new IOException("eof");
        return b;
    }

    private void readFully(byte[] buf) throws IOException {
        int off = 0;
        while (off < buf.length) {
            int r = in.read(buf, off, buf.length - off);
            if (r < 0) throw new IOException("eof");
            off += r;
        }
    }

    /** Ends everything once, without waiting on a stuck write. */
    private void finish(String why) {
        if (!closed.compareAndSet(false, true)) return;
        try {
            socket.close(); // unblocks a stuck write or read
        } catch (IOException ignored) {
            // already gone
        }
        outq.clear();
        outq.add(END);
        listener.onClosed(why.toLowerCase(Locale.ROOT));
    }

    private static long nowMs() {
        return System.nanoTime() / 1_000_000;
    }
}
