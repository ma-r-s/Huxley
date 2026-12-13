package org.huxley.keeper;

final class QuietTest {
    private QuietTest() {}

    /** Milliseconds of `after` until done, or -1 within 30 s. */
    private static int wait(double voice, double after, int clickEvery) {
        Quiet q = new Quiet(-57, voice, 2000, 20);
        for (int i = 0; i < 150; i++) q.done(i % 10 < 7 ? voice : voice - 12); // 3 s of talk
        for (int i = 1; i <= 1500; i++) {
            double db = clickEvery > 0 && i % clickEvery == 0 ? voice : after;
            if (q.done(db)) return i * 20;
        }
        return -1;
    }

    static void run() {
        T.check(wait(-25, -70, 0) <= 2100, "a quiet room: the 2 s wait");
        int noisy = wait(-20, -42, 0);
        T.check(noisy > 0 && noisy <= 2400, "a loud room under his voice also ends it: " + noisy);
        int clicks = wait(-25, -60, 45);
        T.check(clicks > 0 && clicks <= 2400, "a click now and then doesn't: " + clicks);
        T.eq(wait(-25, -30, 0), -1, "someone as loud as him: only the cap");
        Quiet q = new Quiet(-57, -25, 2000, 20);
        boolean cut = false;
        for (int i = 0; i < 1000; i++) cut |= q.done(i % 110 < 60 ? -25 : -65); // 1 s pauses
        T.check(!cut, "pauses of a second never end it");
    }
}
