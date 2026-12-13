package org.huxley.keeper;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;

/** The recorded phrases as samples. Run by tests/run.sh. */
final class WavTest {
    private WavTest() {}

    static void run() throws Exception {
        byte[] wav = "RIFF....WAVEfmt \2\0\0\0xxLIST\1\0\0\0y\0data\4\0\0\0abcdtail".getBytes("ISO-8859-1");
        T.eq(new String(Wav.pcm(wav)), "abcd", "the data chunk, past the others and padding");
        T.eq(new String(Wav.pcm(Arrays.copyOf(wav, wav.length - 6))), "ab", "a cut file gives what it has");
        T.eq(Wav.pcm(new byte[0]).length, 0, "empty");
        T.eq(Wav.pcm("RIFF....WAVEjunk\377\377\377\377".getBytes("ISO-8859-1")).length, 0, "a bad size ends it");
        int n = 0;
        try (var dir = Files.newDirectoryStream(Path.of("../../server/personas/abuelos/sounds"), "phone_*.wav")) {
            for (Path p : dir) {
                byte[] all = Files.readAllBytes(p);
                int ms = Wav.pcm(all).length / 2 * 1000 / 24_000;
                T.check(ms > 2_000 && ms < 8_000, p.getFileName() + " lasts " + ms + " ms");
                n++;
            }
        }
        T.eq(n, 10, "every phrase the app plays");
    }
}
