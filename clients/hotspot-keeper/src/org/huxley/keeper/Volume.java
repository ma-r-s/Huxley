package org.huxley.keeper;

/**
 * The server's `set_volume` level (0-100) as a step of the phone's media
 * volume. Plain Java: tests/VolumeTest.java runs it on the Mac.
 */
final class Volume {
    private Volume() {}

    /** Never below this share of the maximum: a blind man who turned it to nothing would think it broken. */
    static final int FLOOR_PERCENT = 20;

    static int index(int level, int max) {
        int l = Math.max(0, Math.min(100, level));
        int floor = Math.max(1, (max * FLOOR_PERCENT + 50) / 100);
        return Math.max(floor, Math.min(max, (l * max + 50) / 100));
    }
}
