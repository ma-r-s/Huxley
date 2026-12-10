package org.huxley.keeper;

import android.media.MediaCodec;
import android.media.MediaFormat;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.ArrayList;
import java.util.List;

/**
 * Opus both ways with Android's own codecs (c2.android.opus.encoder and
 * decoder, there since Android 10), for the server's `?audio=opus`
 * (docs/protocol.md "Opus audio"): 24 kHz mono, one raw packet per binary
 * message, no container. About 1/16th of the PCM-in-JSON bytes, which is
 * what a weak mobile uplink can carry.
 *
 * Synchronous use from one thread (the talk thread): each call queues its
 * input and collects what the codec has ready. A frame's packet can come out
 * on the next call; finish() collects the rest, so nothing is left behind
 * before ptt_stop.
 */
final class Opus {
    private Opus() {}

    static final int SR = 24_000;
    // Speech up; 32 kbit/s is what the server sends down (its BITRATE).
    private static final int BITRATE = 32_000;
    private static final long INPUT_WAIT_US = 50_000;
    private static final long DECODE_WAIT_US = 40_000;
    private static final long FINISH_WAIT_MS = 300;

    private static volatile Boolean works;
    private static volatile String why = "";
    private static final java.util.concurrent.CountDownLatch TESTED = new java.util.concurrent.CountDownLatch(1);
    private static Thread tester;

    /**
     * Starts the self-test (once per process) on its own thread: encodes
     * 100 ms of a tone and decodes it back. A codec that hangs blocks only
     * that thread; callers wait at most what they ask in works().
     */
    static synchronized void prewarm(KeeperLog log) {
        if (tester != null) return;
        tester = new Thread(() -> {
            boolean ok = selfTest();
            synchronized (Opus.class) {
                if (works == null) works = ok; // disable() may have come first
            }
            TESTED.countDown();
            if (log != null) log.i("opus.selftest ok=" + ok + " " + why);
        }, "opus-selftest");
        tester.setDaemon(true);
        tester.start();
    }

    /** The self-test's verdict, waiting at most `waitMs` for it; false until there is one. */
    static boolean works(KeeperLog log, long waitMs) {
        prewarm(log);
        try {
            TESTED.await(waitMs, java.util.concurrent.TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        Boolean w = works;
        return w != null && w;
    }

    /** No more Opus in this process (a codec that broke after its self-test). */
    static void disable(String reason) {
        synchronized (Opus.class) {
            works = false;
            why = "disabled: " + reason;
        }
    }

    /** What the self-test saw (or why Opus was turned off), for the log. */
    static String why() {
        return why;
    }

    private static boolean selfTest() {
        Encoder e = null;
        Decoder d = null;
        try {
            e = new Encoder();
            List<byte[]> packets = new ArrayList<>();
            byte[] frame = new byte[480 * 2];
            for (int f = 0; f < 5; f++) {
                for (int i = 0; i < 480; i++) {
                    short v = (short) (8000 * Math.sin(2 * Math.PI * 440 * (f * 480 + i) / SR));
                    frame[2 * i] = (byte) v;
                    frame[2 * i + 1] = (byte) (v >> 8);
                }
                packets.addAll(e.encode(frame));
            }
            packets.addAll(e.finish());
            d = new Decoder();
            int samples = 0;
            for (byte[] p : packets) samples += d.decode(p).length / 2;
            why = "packets=" + packets.size() + " samples=" + samples + " out_hz=" + d.outRate;
            // 100 ms in is 2400 samples at 24 kHz (plus the padded tail);
            // twice that would be a 48 kHz decoder not halved: half speed.
            return !packets.isEmpty() && samples >= 480 * 4 && samples <= 480 * 6;
        } catch (IOException | RuntimeException x) {
            why = x.getClass().getSimpleName() + " " + x.getMessage();
            return false;
        } finally {
            if (e != null) e.release();
            if (d != null) d.release();
        }
    }

    /** 24 kHz PCM16 frames in, Opus packets out (20 ms each, the codec's own frame). */
    static final class Encoder {
        private final MediaCodec codec;
        private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        private long samples;
        private boolean ended;

        Encoder() throws IOException {
            MediaFormat f = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, SR, 1);
            f.setInteger(MediaFormat.KEY_BIT_RATE, BITRATE);
            MediaCodec c = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS);
            try {
                c.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
                c.start();
            } catch (RuntimeException e) {
                c.release();
                throw e;
            }
            codec = c;
        }

        /** One PCM frame in; the packets ready so far out (often one, sometimes none). */
        List<byte[]> encode(byte[] pcm) {
            queue(pcm, 0);
            return drain(false);
        }

        /** The end of the press: the codec's tail, padded, then nothing more. */
        List<byte[]> finish() {
            if (ended) return new ArrayList<>();
            ended = true;
            queue(new byte[0], MediaCodec.BUFFER_FLAG_END_OF_STREAM);
            return drain(true);
        }

        void release() {
            try {
                codec.stop();
            } catch (RuntimeException ignored) {
                // releasing anyway
            }
            codec.release();
        }

        private void queue(byte[] pcm, int flags) {
            int i = codec.dequeueInputBuffer(INPUT_WAIT_US);
            if (i < 0) throw new IllegalStateException("encoder input busy");
            ByteBuffer b = codec.getInputBuffer(i);
            b.clear();
            b.put(pcm);
            codec.queueInputBuffer(i, 0, pcm.length, samples * 1_000_000L / SR, flags);
            samples += pcm.length / 2;
        }

        private List<byte[]> drain(boolean toEnd) {
            List<byte[]> out = new ArrayList<>();
            long deadline = System.nanoTime() / 1_000_000 + FINISH_WAIT_MS;
            while (true) {
                int o = codec.dequeueOutputBuffer(info, toEnd ? 10_000 : 0);
                if (o == MediaCodec.INFO_TRY_AGAIN_LATER) {
                    if (!toEnd || System.nanoTime() / 1_000_000 > deadline) break;
                    continue;
                }
                if (o < 0) continue; // format or buffers changed
                if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0 && info.size > 0) {
                    ByteBuffer b = codec.getOutputBuffer(o);
                    byte[] p = new byte[info.size];
                    b.position(info.offset);
                    b.get(p);
                    out.add(p);
                }
                boolean end = (info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0;
                codec.releaseOutputBuffer(o, false);
                if (end) break;
            }
            return out;
        }
    }

    /** Opus packets in, 24 kHz PCM16 out (the codec decodes at 48 kHz: halved here). */
    static final class Decoder {
        private final MediaCodec codec;
        private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        private long packets;
        private int pending; // packets queued whose PCM hasn't come out yet
        int outRate = SR;

        Decoder() throws IOException {
            MediaFormat f = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, SR, 1);
            f.setByteBuffer("csd-0", ByteBuffer.wrap(opusHead()));
            f.setByteBuffer("csd-1", ByteBuffer.wrap(nativeLong(0))); // pre-skip: none
            f.setByteBuffer("csd-2", ByteBuffer.wrap(nativeLong(80_000_000))); // seek pre-roll
            MediaCodec c = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS);
            try {
                c.configure(f, null, null, 0);
                c.start();
                // Known before the first buffer, not only from its format change.
                MediaFormat o = c.getOutputFormat();
                if (o.containsKey(MediaFormat.KEY_SAMPLE_RATE)) outRate = o.getInteger(MediaFormat.KEY_SAMPLE_RATE);
            } catch (RuntimeException e) {
                c.release();
                throw e;
            }
            codec = c;
        }

        /**
         * One packet in; its PCM out (waits for it: decoding takes about a
         * millisecond). A packet whose PCM came late is returned with the
         * next one, which is then waited for too, so it never stays behind.
         */
        byte[] decode(byte[] packet) {
            int i = codec.dequeueInputBuffer(INPUT_WAIT_US);
            if (i < 0) throw new IllegalStateException("decoder input busy");
            ByteBuffer in = codec.getInputBuffer(i);
            in.clear();
            in.put(packet);
            codec.queueInputBuffer(i, 0, packet.length, packets++ * 60_000L, 0);
            // A decoder that never answers some packets must not make every
            // later call wait its whole deadline.
            pending = Math.min(pending, 2) + 1;
            java.io.ByteArrayOutputStream pcm = new java.io.ByteArrayOutputStream();
            long deadline = System.nanoTime() / 1_000 + DECODE_WAIT_US;
            boolean last = false;
            while (pending > 0) {
                // One last look at the deadline, however late this thread woke.
                if (!last && System.nanoTime() / 1_000 > deadline) last = true;
                int o = codec.dequeueOutputBuffer(info, last ? 0 : 5_000);
                if (o == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    outRate = codec.getOutputFormat().getInteger(MediaFormat.KEY_SAMPLE_RATE);
                    continue;
                }
                if (o == MediaCodec.INFO_TRY_AGAIN_LATER) {
                    if (last) break;
                    continue;
                }
                if (o < 0) continue;
                pending--;
                ByteBuffer b = codec.getOutputBuffer(o);
                byte[] p = new byte[info.size];
                b.position(info.offset);
                b.get(p);
                codec.releaseOutputBuffer(o, false);
                byte[] s = outRate == SR * 2 ? halve(p) : p;
                pcm.write(s, 0, s.length);
            }
            return pcm.toByteArray();
        }

        void release() {
            try {
                codec.stop();
            } catch (RuntimeException ignored) {
                // releasing anyway
            }
            codec.release();
        }
    }

    /**
     * 48 kHz to 24 kHz: every other sample. The stream was coded from 24 kHz,
     * so nothing above 12 kHz is in it to fold back.
     */
    static byte[] halve(byte[] pcm48) {
        byte[] out = new byte[pcm48.length / 4 * 2];
        for (int i = 0, j = 0; j + 1 < out.length; i += 4, j += 2) {
            out[j] = pcm48[i];
            out[j + 1] = pcm48[i + 1];
        }
        return out;
    }

    /** RFC 7845's identification header: mono, no pre-skip, 24 kHz, family 0. */
    static byte[] opusHead() {
        ByteBuffer b = ByteBuffer.allocate(19).order(ByteOrder.LITTLE_ENDIAN);
        b.put("OpusHead".getBytes(java.nio.charset.StandardCharsets.US_ASCII));
        b.put((byte) 1); // version
        b.put((byte) 1); // channels
        b.putShort((short) 0); // pre-skip
        b.putInt(SR); // input sample rate
        b.putShort((short) 0); // output gain
        b.put((byte) 0); // mapping family
        return b.array();
    }

    private static byte[] nativeLong(long v) {
        return ByteBuffer.allocate(8).order(ByteOrder.nativeOrder()).putLong(v).array();
    }
}
