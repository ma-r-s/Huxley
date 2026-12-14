package org.huxley.keeper;

/** When WhatsApp is opened so it stays linked. Run by tests/run.sh. */
final class WhatsappKeepTest {
    private WhatsappKeepTest() {}

    private static final long HOUR = 60 * 60_000L;
    private static final long DAY = 24 * HOUR;
    private static final long NOON = 1_000 * DAY + 12 * HOUR;

    static void run() {
        T.eq(WhatsappKeep.due(NOON, 0, 0, 12), true, "never opened: today");
        T.eq(WhatsappKeep.due(NOON, 0, 0, 9), false, "not before 10:00");
        T.eq(WhatsappKeep.due(NOON, 0, 0, 17), false, "not from 17:00");
        T.eq(WhatsappKeep.due(NOON, 0, 0, 3), false, "never at night");
        T.eq(WhatsappKeep.due(NOON, NOON - 3 * DAY, 0, 12), false, "3 days ago is recent");
        T.eq(WhatsappKeep.due(NOON, NOON - 4 * DAY, NOON - 4 * DAY, 12), true, "4 days ago isn't");
        T.eq(WhatsappKeep.due(NOON, NOON - 9 * DAY, NOON - HOUR, 12), false, "just failed: later");
        T.eq(WhatsappKeep.due(NOON, NOON - 9 * DAY, NOON - 3 * HOUR, 12), true, "and again 3 h on");
        T.eq(WhatsappKeep.due(NOON, NOON + 400 * DAY, NOON + 400 * DAY, 12), true, "a clock set back doesn't stop it");

        // The phone is off or in use for days: still far inside the 14 days.
        long opened = NOON;
        long worst = 0;
        for (long t = NOON; t < NOON + 60 * DAY; t += HOUR / 4) {
            int hour = (int) (t / HOUR % 24);
            boolean canOpen = (t / DAY) % 3 == 0; // two days out of three it can't
            if (canOpen && WhatsappKeep.due(t, opened, opened, hour)) opened = t;
            worst = Math.max(worst, t - opened);
        }
        T.check(worst < 8 * DAY, "never 8 days without it: " + worst / HOUR + " h");
    }
}
