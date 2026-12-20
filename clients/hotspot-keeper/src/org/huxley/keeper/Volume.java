package org.huxley.keeper;

/**
 * The server's `set_volume` level (0-100) as a step of the phone's media
 * volume, and how loud a press makes it. Plain Java: tests/VolumeTest.java
 * runs it on the Mac.
 */
final class Volume {
    private Volume() {}

    /** Never below this share of the maximum: a blind man who turned it to nothing would think it broken. */
    static final int FLOOR_PERCENT = 20;

    /**
     * A level he hears: the tone reached the mic at about -11 dB from 40 %
     * up, at -34 dB at 20 % (his presses, 2026-12-15 to 12-19). At 20 % he
     * waited in silence: 46 % of those presses were dropped, 18 % over 80 %.
     * A press lifts the media volume to at least this; spoken reminders too.
     */
    static final int HEARD_PERCENT = 60;

    /** What he asked for by voice holds this long; then a press goes back to HEARD_PERCENT. */
    static final long VOICE_HOLDS_MS = 12 * 3600_000L;

    static int index(int level, int max) {
        int l = Math.max(0, Math.min(100, level));
        int floor = Math.max(1, (max * FLOOR_PERCENT + 50) / 100);
        return Math.max(floor, Math.min(max, (l * max + 50) / 100));
    }

    /**
     * The step a press lifts the media volume to, at least. `voiceLevel` is
     * the last level he asked for by voice (-1: never), `voiceAgeMs` how long
     * ago: for 12 h his word holds, quieter or louder (never under the
     * floor); after that, or a clock gone back, HEARD_PERCENT.
     */
    static int pressIndex(int voiceLevel, long voiceAgeMs, int max) {
        boolean holds = voiceLevel >= 0 && voiceAgeMs >= 0 && voiceAgeMs < VOICE_HOLDS_MS;
        return index(holds ? voiceLevel : HEARD_PERCENT, max);
    }
}
