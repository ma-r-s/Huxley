package org.huxley.keeper;

import java.text.Normalizer;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Which saved contact a spoken name means (calls by name, T1.67). Plain
 * Java, no Android: tests/ContactMatchTest.java runs it on the Mac.
 *
 * Accents, case and punctuation are ignored. A name scores 3 when it is the
 * whole name, 2 when every spoken word is a word of the contact's name (or
 * the start of one, from 3 letters), 1 when some 3-letter word is; only the
 * best score counts. Names that sound the same ("María", "Maria") are one
 * contact. Per contact: its default number, else a mobile, else the first.
 */
final class ContactMatch {
    private ContactMatch() {}

    /** One phone number of a contact. `rank`: 2 default, 1 mobile, 0 other. */
    static final class Number {
        final String name;
        final String number;
        final int rank;

        Number(String name, String number, int rank) {
            this.name = name;
            this.number = number;
            this.rank = rank;
        }
    }

    /** The best-matching contact names, each with its number; empty if none. */
    static Map<String, String> best(Iterable<Number> numbers, String asked) {
        String q = norm(asked);
        String[] qt = q.split(" ");
        // Keyed by the name as said (normalized): two spellings he can't tell
        // apart must not be offered as a choice.
        Map<String, Number> best = new LinkedHashMap<>();
        int bestScore = 0;
        for (Number n : numbers) {
            if (n.name == null || n.number == null) continue;
            String key = norm(n.name);
            int score = score(qt, q, key);
            if (score == 0 || score < bestScore) continue;
            if (score > bestScore) {
                best.clear();
                bestScore = score;
            }
            Number had = best.get(key);
            if (had == null || n.rank > had.rank) best.put(key, n);
        }
        Map<String, String> out = new LinkedHashMap<>();
        for (Number n : best.values()) out.put(n.name, n.number);
        return out;
    }

    static int score(String[] qt, String q, String name) {
        if (q.isEmpty() || name.isEmpty()) return 0;
        if (name.equals(q)) return 3;
        String[] nt = name.split(" ");
        boolean all = true;
        boolean any = false;
        for (String t : qt) {
            boolean hit = false;
            for (String w : nt) {
                if (w.equals(t) || (t.length() >= 3 && w.startsWith(t))) {
                    hit = true;
                    break;
                }
            }
            all &= hit;
            any |= hit && t.length() >= 3;
        }
        return all ? 2 : (any ? 1 : 0);
    }

    static String norm(String s) {
        String d = Normalizer.normalize(s == null ? "" : s, Normalizer.Form.NFD).replaceAll("\\p{M}", "");
        return d.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9 ]", " ").trim().replaceAll(" +", " ");
    }
}
