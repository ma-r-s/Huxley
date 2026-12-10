package org.huxley.keeper;

import java.text.Normalizer;
import java.util.Locale;
import java.util.regex.Pattern;

/**
 * What an answer's text says about the next step. Plain Java:
 * tests/AnswerTest.java runs it on the Mac.
 */
final class Answer {
    private Answer() {}

    // Spanish ways of asking him to speak without a question mark
    // ("Repíteme el nombre una vez más, por favor", said on the phone
    // 2026-12-10), accents and case removed.
    // Not "se repite" ("el recordatorio se repite cada lunes"): that is
    // about something else, not him.
    private static final Pattern TELL_ME = Pattern.compile(
            "(?<!\\bse )\\b(repite|repitelo|repiteme|repitemelo|repitame|repitalo|repitamelo"
            + "|dime|dimelo|digame|digamelo|cuentame|cuenteme|vuelve a decir\\w*|vuelva a decir\\w*)\\b");

    /**
     * True when the answer asks him something, so the mic opens again: a
     * question, or a "tell me", in either of its last two sentences, because
     * the model often adds one after it ("¿Me dices el nombre otra vez? Así
     * lo intento.").
     */
    static boolean asks(String text) {
        if (text == null) return false;
        String t = text.trim();
        if (t.isEmpty()) return false;
        if (t.endsWith("?")) return true;
        String[] parts = t.split("(?<=[.!?…])\\s+");
        for (int i = Math.max(0, parts.length - 2); i < parts.length; i++) {
            if (parts[i].indexOf('?') >= 0) return true;
            if (TELL_ME.matcher(plain(parts[i])).find()) return true;
        }
        return false;
    }

    private static String plain(String s) {
        return Normalizer.normalize(s, Normalizer.Form.NFD).replaceAll("\\p{M}", "").toLowerCase(Locale.ROOT);
    }
}
