package org.huxley.keeper;

/**
 * Has he stopped talking? Fed one loudness a frame once he has started.
 *
 * Silence is two things, whichever is louder: near the room's floor, or well
 * under his own voice. The floor alone never came with people talking or a
 * TV on (2026-12-13: the room at -35 dB, his voice at -25): the turn ran to
 * its cap and the answer came 30 s late.
 *
 * Measured over 324 of his walkie presses: cuts him short in 0.9 %, the
 * floor alone in 0.3 %.
 */
final class Quiet {
    static final double UNDER_VOICE_DB = 16;
    static final double SHARE = 0.95; // a click or a cough doesn't start the wait over
    private static final double RISE = 0.2; // a frame: his level is known in ~0.1 s
    private static final double FALL_DB = 0.02; // a frame: 1 dB/s, he may trail off

    private final double floorOff;
    private final boolean[] win;
    private int at;
    private int filled;
    private int quiet;
    private double voice;

    Quiet(double floorOffDb, double firstDb, long silenceMs, int frameMs) {
        floorOff = floorOffDb;
        voice = firstDb;
        win = new boolean[(int) (silenceMs / frameMs)];
    }

    /** One frame; true when he has been quiet for the whole wait. */
    boolean done(double db) {
        voice = db > voice ? voice + (db - voice) * RISE : voice - FALL_DB;
        boolean q = db < Math.max(floorOff, voice - UNDER_VOICE_DB);
        if (filled == win.length && win[at]) quiet--;
        win[at] = q;
        at = (at + 1) % win.length;
        if (filled < win.length) filled++;
        if (q) quiet++;
        return q && filled == win.length && quiet >= SHARE * win.length;
    }

    double voiceDb() {
        return voice;
    }
}
