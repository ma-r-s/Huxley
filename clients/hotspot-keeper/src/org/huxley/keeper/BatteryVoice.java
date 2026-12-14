package org.huxley.keeper;

/**
 * When the phone itself says something about its battery (T1.67). He can't
 * see it, and a flat phone leaves him with no way to call anyone: on
 * 2026-12-12 it went from 69 % to nothing in 19 hours and nobody was told.
 * The server's reminders are heard only at his next press, so this one is
 * the phone's own, with no server and no signal needed.
 *
 * By day only: in the home where he lives everyone sleeps by 20:00 (Mario,
 * 2026-12-13), and the phone speaks out loud. Off the charger it speaks in
 * the evening when the phone wouldn't last the next day (it lost 3-4 % an
 * hour), and at any hour of the day once it is low, three times at each
 * level. Back on the charger after a warning, it says so once: he can't see
 * the charging light.
 *
 * Plain Java: tests/BatteryVoiceTest.java runs it on the Mac.
 */
final class BatteryVoice {
    enum Say { NOTHING, EVENING, LOW, VERY_LOW, CHARGING }

    static final int WAKE_HOUR = 7;
    static final int QUIET_HOUR = 19;
    static final int EVENING_HOUR = 17;
    /** Below this in the evening it won't last until the next one. */
    static final int EVENING_BELOW = 80;
    static final int LOW_AT = 30;
    static final int VERY_LOW_AT = 10;
    private static final long MIN = 60_000L;
    static final long EVENING_EVERY_MS = 45 * MIN;
    static final long LOW_EVERY_MS = 60 * MIN;
    static final long VERY_LOW_EVERY_MS = 30 * MIN;
    /** A plug that slips while he is still fitting it: don't scold him at once. */
    static final long AFTER_PLUG_MS = 2 * MIN;
    /** Said this often and still not charging, he can't do it: more is only nagging. */
    static final int MAX_TIMES = 3;
    static final long NEW_DAY_MS = 10 * 60 * MIN;
    /** This far above the level of the last warning, it has been charged. */
    static final int CHARGED_POINTS = 5;

    private long saidAt; // wall clock of the last warning
    private Say said = Say.NOTHING; // NOTHING: none since it last really charged
    private int saidPct; // the level then
    private int times; // how often `said` was said
    private boolean thanked; // "I'm charging" said since the last warning
    private long chargedAt; // when it was last seen charging; not saved here

    /** People sleep: nothing on this phone makes a sound by itself, but a call. */
    static boolean night(int hour) {
        return hour < WAKE_HOUR || hour >= QUIET_HOUR;
    }

    /** From this time of day to a minute into the next start or end of the night. */
    static long toNightEdgeMs(int hour, int minute) {
        int edge = hour < WAKE_HOUR ? WAKE_HOUR : hour < QUIET_HOUR ? QUIET_HOUR : 24 + WAKE_HOUR;
        return ((edge - hour) * 60L - minute + 1) * 60_000;
    }

    /** What to say now. A warning returned counts as said: the caller says it. */
    Say next(int pct, boolean charging, long nowMs, int hour) {
        if (pct < 0) return Say.NOTHING; // unknown: nothing true to say
        // Charged is a level that rose, not a contact: a loose cable would
        // start the count over at every touch, and a phone charged while it
        // was off never says it was plugged in.
        boolean charged = said != Say.NOTHING && pct >= saidPct + CHARGED_POINTS;
        if (charging) {
            chargedAt = nowMs;
            // He plugged it in because of us: answer him, but wake nobody.
            boolean thank = said != Say.NOTHING && !thanked && !charged && !night(hour);
            thanked = true;
            if (charged) forget();
            return thank ? Say.CHARGING : Say.NOTHING;
        }
        if (charged) forget();
        if (night(hour)) return Say.NOTHING;
        long unplugged = nowMs - chargedAt;
        if (chargedAt != 0 && unplugged >= 0 && unplugged < AFTER_PLUG_MS) return Say.NOTHING;
        Say now;
        long every;
        if (pct <= VERY_LOW_AT) {
            now = Say.VERY_LOW;
            every = VERY_LOW_EVERY_MS;
        } else if (pct <= LOW_AT) {
            now = Say.LOW;
            every = LOW_EVERY_MS;
        } else if (hour >= EVENING_HOUR && pct < EVENING_BELOW) {
            now = Say.EVENING;
            every = EVENING_EVERY_MS;
        } else {
            return Say.NOTHING;
        }
        boolean worse = now.ordinal() > said.ordinal();
        long since = nowMs - saidAt;
        // Another day, or the clock was set back: not the same nagging.
        if (worse || since >= NEW_DAY_MS || since < 0) times = 0;
        if (times >= MAX_TIMES) return Say.NOTHING;
        if (said != Say.NOTHING && !worse && since >= 0 && since < every) return Say.NOTHING;
        saidAt = nowMs;
        said = now;
        saidPct = pct;
        times++;
        thanked = false;
        return now;
    }

    private void forget() {
        said = Say.NOTHING;
        saidAt = 0;
        saidPct = 0;
        times = 0;
    }

    /** For the app's preferences: a restart must not repeat or forget a warning. */
    String save() {
        return saidAt + " " + said + " " + times + " " + saidPct + " " + thanked;
    }

    static BatteryVoice load(String saved, long chargedAt) {
        BatteryVoice v = new BatteryVoice();
        v.chargedAt = chargedAt;
        if (saved == null) return v;
        String[] p = saved.split(" ");
        try {
            long at = Long.parseLong(p[0]);
            Say say = Say.valueOf(p[1]);
            int n = Integer.parseInt(p[2]);
            int pct = Integer.parseInt(p[3]);
            boolean told = Boolean.parseBoolean(p[4]);
            v.saidAt = at;
            v.said = say;
            v.times = n;
            v.saidPct = pct;
            v.thanked = told;
        } catch (RuntimeException ignored) {
            // unreadable: as if nothing had been said
        }
        return v;
    }
}
