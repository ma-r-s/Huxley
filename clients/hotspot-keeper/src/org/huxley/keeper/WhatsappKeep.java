package org.huxley.keeper;

/**
 * When to open WhatsApp on his phone (T1.70). Huxley reads and sends his
 * messages as a linked device, and WhatsApp unlinks those when its own app
 * hasn't been used for about 14 days. He never opens it: he can't see it.
 *
 * By day, every four days, so three openings in a row can fail before the
 * link is in danger. KeeperService does it, with the screen off and nobody
 * using the phone.
 *
 * Plain Java: tests/WhatsappKeepTest.java runs it on the Mac.
 */
final class WhatsappKeep {
    private WhatsappKeep() {}

    static final int FROM_HOUR = 10;
    static final int TO_HOUR = 17;
    private static final long HOUR_MS = 60 * 60_000L;
    static final long EVERY_MS = 4 * 24 * HOUR_MS;
    /** After one that didn't open: not at every check. */
    static final long RETRY_MS = 3 * HOUR_MS;

    /** `openedAt` and `triedAt`: wall clock, 0 for never. A clock set back counts as long ago. */
    static boolean due(long now, long openedAt, long triedAt, int hour) {
        if (hour < FROM_HOUR || hour >= TO_HOUR) return false;
        return past(now, openedAt, EVERY_MS) && past(now, triedAt, RETRY_MS);
    }

    private static boolean past(long now, long at, long every) {
        return at == 0 || now < at || now - at >= every;
    }
}
