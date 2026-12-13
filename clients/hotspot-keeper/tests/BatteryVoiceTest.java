package org.huxley.keeper;

import org.huxley.keeper.BatteryVoice.Say;

/** When the phone speaks about its battery. Run by tests/run.sh. */
final class BatteryVoiceTest {
    private BatteryVoiceTest() {}

    private static final long MIN = 60_000L;
    private static final long HOUR = 60 * MIN;
    private static final long DAY0 = 1_000 * 24 * HOUR; // any midnight

    private static Say at(BatteryVoice v, int pct, boolean charging, double hour) {
        return v.next(pct, charging, DAY0 + (long) (hour * HOUR), (int) hour % 24);
    }

    static void run() {
        theDayItDied();
        BatteryVoice v = new BatteryVoice();
        T.eq(at(v, 60, false, 12), Say.NOTHING, "60 % at noon is fine");
        T.eq(at(v, 85, false, 20), Say.NOTHING, "85 % in the evening lasts the next day");
        T.eq(at(v, 60, false, 20), Say.EVENING, "60 % in the evening doesn't");
        T.eq(at(v, 60, false, 20.5), Say.NOTHING, "not again 30 min later");
        T.eq(at(v, 59, false, 20.75), Say.EVENING, "again after 45 min");
        T.eq(at(v, 57, false, 22), Say.NOTHING, "quiet from 22:00");
        T.eq(at(v, 8, false, 27), Say.NOTHING, "quiet at 3:00, even at 8 %");
        T.eq(at(v, 4, false, 31), Say.VERY_LOW, "and said at 7:00");

        v = new BatteryVoice();
        T.eq(at(v, 30, false, 10), Say.LOW, "30 % is low");
        T.eq(at(v, 28, false, 10.5), Say.NOTHING, "not twice in an hour");
        T.eq(at(v, 10, false, 10.6), Say.VERY_LOW, "worse is said at once");
        T.eq(at(v, 11, false, 10.7), Say.NOTHING, "a point back up says nothing");
        T.eq(at(v, 9, false, 11.2), Say.VERY_LOW, "very low: every 30 min");
        T.eq(at(v, 9, true, 11.3), Say.CHARGING, "plugged in after a warning: he is told");
        T.eq(at(v, 10, true, 11.4), Say.NOTHING, "once");
        T.eq(at(v, 10, false, 11.41), Say.NOTHING, "a slipping plug doesn't scold him at once");
        T.eq(at(v, 10, false, 11.8), Say.VERY_LOW, "left out, it does");
        T.eq(at(v, 40, true, 13), Say.NOTHING, "charged");
        T.eq(at(v, 9, false, 19), Say.VERY_LOW, "and the next time down it warns again");

        v = new BatteryVoice();
        T.eq(at(v, 50, true, 9), Say.NOTHING, "charging with no warning before: silence");
        T.eq(at(v, -1, false, 9), Say.NOTHING, "an unknown level says nothing");

        // Reproduced by a reviewer: three warnings, flat, charged while off.
        v = new BatteryVoice();
        for (double h = 8; h < 12; h += 0.25) at(v, 6, false, h);
        v = BatteryVoice.load(v.save(), 0);
        T.eq(at(v, 100, false, 15), Say.NOTHING, "back on, charged while it was off");
        T.eq(at(v, 29, false, 19), Say.LOW, "the next discharge isn't silent");

        // And a loose cable: 3 min off, 1 min on, for two hours.
        v = new BatteryVoice();
        int loose = 0;
        for (int m = 0; m < 120; m++) {
            if (at(v, 25, m % 4 == 3, 10 + m / 60.0) != Say.NOTHING) loose++;
        }
        T.check(loose >= 2 && loose <= 6, "a loose cable is not endless talk: " + loose);

        v = new BatteryVoice();
        for (double h = 20; h < 22; h += 0.25) at(v, 60, false, h);
        T.eq(at(v, 45, false, 44), Say.EVENING, "the next evening it asks again");

        v = new BatteryVoice();
        at(v, 25, false, 10);
        BatteryVoice back = BatteryVoice.load(v.save(), 0);
        T.eq(at(back, 25, false, 10.5), Say.NOTHING, "a restart doesn't repeat a warning");
        T.eq(at(back, 25, true, 10.6), Say.CHARGING, "nor forget it");
        for (String bad : new String[] {null, "", "x", "12", "12 WHAT", "5 LOW 3"}) {
            T.eq(at(BatteryVoice.load(bad, 0), 25, false, 10), Say.LOW, "unreadable state '" + bad + "' still warns");
        }
        v = new BatteryVoice();
        int said = 0;
        for (double h = 8; h < 20; h += 0.25) if (at(v, 25, false, h) != Say.NOTHING) said++;
        T.eq(said, 3, "three times, then it stops nagging");
        T.eq(at(v, 9, false, 20), Say.VERY_LOW, "worse starts over");

        v = new BatteryVoice();
        at(v, 25, false, 18);
        T.eq(at(v, 25, false, 9), Say.LOW, "a clock set back doesn't silence it");
    }

    /** 2026-12-11 17:31 (69 %) to 12-12 12:23 (1 %), never charged: what he'd have heard. */
    private static void theDayItDied() {
        BatteryVoice v = new BatteryVoice();
        int evening = 0;
        int low = 0;
        int veryLow = 0;
        double first = 0;
        for (double h = 17.5; h <= 36.4; h += 0.25) { // a check every 15 min
            int pct = (int) Math.round(h <= 22.6 ? 69 - (h - 17.5) * 17 / 5.1 : 52 - (h - 22.6) * 51 / 13.8);
            Say s = at(v, pct, false, h);
            if (s != Say.NOTHING && first == 0) first = h;
            if (s == Say.EVENING) evening++;
            if (s == Say.LOW) low++;
            if (s == Say.VERY_LOW) veryLow++;
        }
        T.eq(first, 20.0, "that Friday: first told at 20:00, 16 hours before it died");
        T.check(evening >= 2, "more than once that evening: " + evening);
        T.eq(low, 3, "three times when low, the next morning");
        T.check(veryLow >= 1 && veryLow <= 3, "and at the end: " + veryLow);
    }
}
