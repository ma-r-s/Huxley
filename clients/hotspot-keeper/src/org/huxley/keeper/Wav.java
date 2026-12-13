package org.huxley.keeper;

import java.util.Arrays;

/** The samples of a recorded phrase (a PCM WAV file). Plain Java: tests/WavTest.java. */
final class Wav {
    private Wav() {}

    /** What is in the `data` chunk; empty if there is none. */
    static byte[] pcm(byte[] wav) {
        int at = 12; // after RIFF, size, WAVE
        while (at + 8 <= wav.length) {
            int size = (wav[at + 4] & 255) | (wav[at + 5] & 255) << 8 | (wav[at + 6] & 255) << 16 | (wav[at + 7] & 255) << 24;
            boolean data = wav[at] == 'd' && wav[at + 1] == 'a' && wav[at + 2] == 't' && wav[at + 3] == 'a';
            if (size < 0) break;
            if (data) return Arrays.copyOfRange(wav, at + 8, (int) Math.min(wav.length, at + 8L + size));
            long next = at + 8L + size + (size & 1);
            if (next > wav.length) break;
            at = (int) next;
        }
        return new byte[0];
    }
}
