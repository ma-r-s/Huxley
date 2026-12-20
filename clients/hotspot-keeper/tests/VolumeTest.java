package org.huxley.keeper;

/** The server's volume level as a phone volume step. Run by tests/run.sh. */
final class VolumeTest {
    private VolumeTest() {}

    static void run() {
        T.eq(Volume.index(100, 15), 15, "100 is the top step");
        T.eq(Volume.index(50, 15), 8, "half, rounded");
        T.eq(Volume.index(0, 15), 3, "zero still leaves him a voice (20 %)");
        T.eq(Volume.index(10, 15), 3, "under the floor is the floor");
        T.eq(Volume.index(150, 15), 15, "out of range is clamped");
        T.eq(Volume.index(-5, 15), 3, "below zero is the floor");
        T.eq(Volume.index(0, 4), 1, "a small range keeps at least one step");

        long h = 3600_000L;
        T.eq(Volume.pressIndex(-1, 0, 15), 9, "never asked: a press lifts it to 60 %");
        T.eq(Volume.pressIndex(40, h, 15), 6, "asked quieter an hour ago: his word holds");
        T.eq(Volume.pressIndex(100, h, 15), 15, "asked louder an hour ago: that holds too");
        T.eq(Volume.pressIndex(0, h, 15), 3, "asked for nothing: still the 20 % floor");
        T.eq(Volume.pressIndex(40, 13 * h, 15), 9, "a night's 'mas bajo' is over by the next day");
        T.eq(Volume.pressIndex(100, 13 * h, 15), 9, "an old 'subele' too");
        T.eq(Volume.pressIndex(40, -h, 15), 9, "a clock gone back: not trusted");
        T.eq(Volume.pressIndex(-1, 0, 4), 2, "a small range: 60 % rounded");
    }
}
