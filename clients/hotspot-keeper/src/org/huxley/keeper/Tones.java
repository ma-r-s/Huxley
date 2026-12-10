package org.huxley.keeper;

/**
 * The few sounds the phone makes on its own (PCM16, 24 kHz, mono): a rising
 * pair when it starts listening, a falling pair when it gives up without
 * hearing anything, and a low pair when something went wrong. Everything
 * else he hears comes from the server.
 */
final class Tones {
    private Tones() {}

    // About -18 LUFS (BYE -19.5), just above Huxley's speech (-20): a
    // signal he notices, not a jolt 11 dB over the voice.
    static final byte[] LISTEN = notes(new double[] {784, 1175}, 110, 0.18);
    static final byte[] BYE = notes(new double[] {784, 523}, 140, 0.15);
    static final byte[] ERROR = notes(new double[] {330, 0, 330}, 160, 0.18);

    /**
     * The error sound with no session to play it (the service couldn't
     * start, the speaker couldn't be opened): best effort, on its own
     * track, else the system's tone generator. Never throws.
     */
    static void errorNow() {
        try {
            android.media.AudioTrack t = new android.media.AudioTrack.Builder()
                    .setAudioAttributes(new android.media.AudioAttributes.Builder()
                            .setUsage(android.media.AudioAttributes.USAGE_MEDIA)
                            .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build())
                    .setAudioFormat(new android.media.AudioFormat.Builder()
                            .setSampleRate(24_000)
                            .setChannelMask(android.media.AudioFormat.CHANNEL_OUT_MONO)
                            .setEncoding(android.media.AudioFormat.ENCODING_PCM_16BIT)
                            .build())
                    .setBufferSizeInBytes(ERROR.length)
                    .setTransferMode(android.media.AudioTrack.MODE_STATIC)
                    .build();
            t.write(ERROR, 0, ERROR.length);
            t.play();
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(t::release, 1_500);
        } catch (RuntimeException e) {
            try {
                new android.media.ToneGenerator(android.media.AudioManager.STREAM_MUSIC, 80)
                        .startTone(android.media.ToneGenerator.TONE_PROP_NACK, 400);
            } catch (RuntimeException ignored) {
                // nothing left to sound with
            }
        }
    }

    private static byte[] notes(double[] hz, int ms, double gain) {
        int per = 24_000 * ms / 1000;
        byte[] out = new byte[per * hz.length * 2];
        int fade = 24_000 * 8 / 1000;
        for (int k = 0; k < hz.length; k++) {
            for (int i = 0; i < per; i++) {
                double env = Math.min(1, Math.min(i, per - 1 - i) / (double) fade);
                double v = hz[k] == 0 ? 0 : Math.sin(2 * Math.PI * hz[k] * i / 24_000.0) * gain * env;
                short s = (short) (v * 32767);
                int p = (k * per + i) * 2;
                out[p] = (byte) s;
                out[p + 1] = (byte) (s >> 8);
            }
        }
        return out;
    }
}
