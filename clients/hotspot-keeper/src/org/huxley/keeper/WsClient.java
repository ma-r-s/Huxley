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
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/**
 * A minimal WebSocket client (RFC 6455) for the Huxley voice socket: text
 * frames out (masked, as a client must), text frames in, ping answered,
 * close. The app has no third-party libraries and Android ships no
 * WebSocket client. One reader thread delivers every inbound text message
 * and the close to the listener; send() may be called from any thread.
 */
final class WsClient {
    interface Listener {
        void onText(String text);

        /** Once, when the socket ends for any reason (`why` for the log). */
        void onClosed(String why);
    }

    private static final int CONNECT_TIMEOUT_MS = 5_000;
    private static final int MAX_MESSAGE = 4 * 1024 * 1024;
    private static final SecureRandom RNG = new SecureRandom();

    private final Socket socket;
    private final InputStream in;
    private final OutputStream out;
    private final Listener listener;
    private volatile boolean closed;

    private WsClient(Socket socket, Listener listener) throws IOException {
        this.socket = socket;
        this.in = socket.getInputStream();
        this.out = socket.getOutputStream();
        this.listener = listener;
    }

    /** Connects and completes the handshake (blocking), then starts the reader. */
    static WsClient connect(String url, String bearer, Listener listener) throws IOException {
        URI u = URI.create(url);
        boolean tls = "wss".equalsIgnoreCase(u.getScheme());
        if (!tls && !"ws".equalsIgnoreCase(u.getScheme())) throw new IOException("scheme " + u.getScheme());
        String host = u.getHost();
        int port = u.getPort() > 0 ? u.getPort() : (tls ? 443 : 80);
        Socket raw = new Socket();
        raw.connect(new InetSocketAddress(host, port), CONNECT_TIMEOUT_MS);
        raw.setTcpNoDelay(true);
        Socket s = raw;
        if (tls) {
            SSLSocket ssl = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault())
                    .createSocket(raw, host, port, true);
            ssl.startHandshake();
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(host, ssl.getSession())) {
                ssl.close();
                throw new IOException("hostname mismatch");
            }
            s = ssl;
        }
        s.setSoTimeout(CONNECT_TIMEOUT_MS);
        WsClient c = new WsClient(s, listener);
        c.handshake(u, host, port, tls, bearer);
        s.setSoTimeout(0);
        Thread reader = new Thread(c::readLoop, "ws-reader");
        reader.setDaemon(true);
        reader.start();
        return c;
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
        // Status line and headers, up to the blank line.
        ByteArrayOutputStream head = new ByteArrayOutputStream();
        int state = 0;
        while (state < 4) {
            int b = in.read();
            if (b < 0) throw new IOException("closed during handshake");
            head.write(b);
            if (head.size() > 16 * 1024) throw new IOException("handshake too long");
            state = (b == (state % 2 == 0 ? '\r' : '\n')) ? state + 1 : (b == '\r' ? 1 : 0);
        }
        String status = head.toString("ISO-8859-1").split("\r\n", 2)[0];
        if (!status.contains(" 101")) throw new IOException("handshake: " + status.trim());
    }

    /** Sends one text message; false if the socket is gone. */
    boolean send(String text) {
        if (closed) return false;
        try {
            writeFrame(0x1, text.getBytes(StandardCharsets.UTF_8));
            return true;
        } catch (IOException e) {
            finish("send: " + e.getClass().getSimpleName());
            return false;
        }
    }

    void close() {
        if (closed) return;
        try {
            writeFrame(0x8, new byte[] {0x03, (byte) 0xE8}); // 1000 normal
        } catch (IOException ignored) {
            // closing anyway
        }
        finish("client_close");
    }

    private synchronized void writeFrame(int opcode, byte[] payload) throws IOException {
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
        f.write(mask);
        byte[] masked = new byte[n];
        for (int i = 0; i < n; i++) masked[i] = (byte) (payload[i] ^ mask[i & 3]);
        f.write(masked);
        out.write(f.toByteArray());
        out.flush();
    }

    private void readLoop() {
        ByteArrayOutputStream message = new ByteArrayOutputStream();
        int messageOp = 0;
        try {
            while (!closed) {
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
                if (len > MAX_MESSAGE) throw new IOException("frame too big: " + len);
                byte[] mask = null;
                if ((b1 & 0x80) != 0) {
                    mask = new byte[4];
                    readFully(mask);
                }
                byte[] payload = new byte[(int) len];
                readFully(payload);
                if (mask != null) for (int i = 0; i < payload.length; i++) payload[i] ^= mask[i & 3];
                if (op == 0x8) {
                    String why = "server_close";
                    if (payload.length >= 2) why += " " + (((payload[0] & 0xFF) << 8) | (payload[1] & 0xFF));
                    try {
                        writeFrame(0x8, payload.length >= 2 ? new byte[] {payload[0], payload[1]} : new byte[0]);
                    } catch (IOException ignored) {
                        // closing anyway
                    }
                    finish(why);
                    return;
                } else if (op == 0x9) {
                    writeFrame(0xA, payload);
                } else if (op == 0x1 || op == 0x2 || op == 0x0) {
                    if (op != 0x0) {
                        messageOp = op;
                        message.reset();
                    }
                    message.write(payload);
                    if (message.size() > MAX_MESSAGE) throw new IOException("message too big");
                    if (fin) {
                        if (messageOp == 0x1) listener.onText(message.toString("UTF-8"));
                        message.reset();
                    }
                }
            }
        } catch (IOException e) {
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

    private void finish(String why) {
        synchronized (this) {
            if (closed) return;
            closed = true;
        }
        try {
            socket.close();
        } catch (IOException ignored) {
            // already gone
        }
        listener.onClosed(why.toLowerCase(Locale.ROOT));
    }
}
