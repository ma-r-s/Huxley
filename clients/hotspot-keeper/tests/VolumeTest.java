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
    }
}
