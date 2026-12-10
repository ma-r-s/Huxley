package org.huxley.keeper;

import java.text.Normalizer;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Which saved contact a spoken name means (calls by name, T1.67). Plain
 * Java, no Android: tests/ContactMatchTest.java runs it on the Mac.
 *
 * Accents, case and punctuation are ignored. Scores, best first: 5 the
 * whole name; 4 every spoken word is a word of the name; 3 every word is a
 * word or the start of one (from 3 letters); 2 every word sounds like one
 * (Spanish spelling: b/v, s/z/c, ll/y, g/j, silent h; or one letter off);
 * 1 some word of 3+ letters matches any of those ways. Only the best score
 * counts, and only 4 and 5 are sure enough to dial without asking him.
 * Names that sound the same ("María", "Maria") are one contact. Per
 * contact: its default number, else a mobile, else the first.
 */
final class ContactMatch {
    private ContactMatch() {}

    static final int SURE = 4;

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

    /** The best-matching names with their numbers, and whether to dial without asking. */
    static final class Result {
        final Map<String, String> names;
        final int score;

        Result(Map<String, String> names, int score) {
            this.names = names;
            this.score = score;
        }

        boolean sure() {
            return score >= SURE;
        }
    }

    /** The best-matching contact names, each with its number; empty if none. */
    static Map<String, String> best(Iterable<Number> numbers, String asked) {
        return match(numbers, asked).names;
    }

    static Result match(Iterable<Number> numbers, String asked) {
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
        return new Result(out, bestScore);
    }

    static int score(String[] qt, String q, String name) {
        if (q.isEmpty() || name.isEmpty()) return 0;
        if (name.equals(q)) return 5;
        String[] nt = name.split(" ");
        String[] ns = new String[nt.length];
        for (int i = 0; i < nt.length; i++) ns[i] = sound(nt[i]);
        int worst = 3; // the weakest way every spoken word matched so far
        boolean any = false;
        for (String t : qt) {
            int hit = hit(t, nt, ns);
            if (hit == 0) worst = 0;
            else worst = Math.min(worst, hit);
            any |= hit > 0 && t.length() >= 3;
        }
        if (worst > 0) return worst + 1; // 4 words, 3 starts, 2 sounds
        return any ? 1 : 0;
    }

    /** How one spoken word matches the name's words: 3 a word, 2 its start, 1 its sound, 0 not. */
    private static int hit(String t, String[] nt, String[] ns) {
        int best = 0;
        String ts = sound(t);
        for (int i = 0; i < nt.length; i++) {
            String w = nt[i];
            if (w.equals(t)) return 3;
            if (t.length() >= 3 && w.startsWith(t)) best = Math.max(best, 2);
            else if (t.length() >= 3 && (ns[i].equals(ts) || ns[i].startsWith(ts)
                    || (ts.length() >= 4 && ns[i].length() >= 4 && oneOff(ts, ns[i])))) {
                best = Math.max(best, 1);
            }
        }
        return best;
    }

    /**
     * A spoken word as it sounds in Spanish, so that spellings a
     * transcription mixes up meet: b/v/w, s/z/c(e,i), k/c/qu, j/g(e,i), y/ll,
     * silent h, doubled letters. "ch" stays its own sound.
     */
    static String sound(String w) {
        StringBuilder o = new StringBuilder();
        int len = w.length();
        for (int i = 0; i < len; i++) {
            char c = w.charAt(i);
            char next = i + 1 < len ? w.charAt(i + 1) : 0;
            char after = i + 2 < len ? w.charAt(i + 2) : 0;
            switch (c) {
                case 'h':
                    continue;
                case 'v':
                case 'w':
                    c = 'b';
                    break;
                case 'z':
                    c = 's';
                    break;
                case 'c':
                    if (next == 'h') {
                        c = 'C';
                        i++;
                    } else {
                        c = next == 'e' || next == 'i' ? 's' : 'k';
                    }
                    break;
                case 'q':
                    c = 'k';
                    if (next == 'u') i++;
                    break;
                case 'g':
                    if (next == 'e' || next == 'i') c = 'j';
                    else if (next == 'u' && (after == 'e' || after == 'i')) i++;
                    break;
                case 'l':
                    if (next == 'l') {
                        c = 'y';
                        i++;
                    }
                    break;
                case 'y':
                    if (i == len - 1) c = 'i';
                    break;
                default:
                    break;
            }
            if (o.length() > 0 && o.charAt(o.length() - 1) == c) continue;
            o.append(c);
        }
        return o.toString();
    }

    /** True when a and b differ by one letter added, removed or changed. */
    static boolean oneOff(String a, String b) {
        if (a.equals(b)) return true;
        int la = a.length();
        int lb = b.length();
        if (Math.abs(la - lb) > 1) return false;
        int i = 0;
        int j = 0;
        boolean used = false;
        while (i < la && j < lb) {
            if (a.charAt(i) == b.charAt(j)) {
                i++;
                j++;
                continue;
            }
            if (used) return false;
            used = true;
            if (la > lb) i++;
            else if (lb > la) j++;
            else {
                i++;
                j++;
            }
        }
        return !used || (i == la && j == lb);
    }

    static String norm(String s) {
        String d = Normalizer.normalize(s == null ? "" : s, Normalizer.Form.NFD).replaceAll("\\p{M}", "");
        return d.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9 ]", " ").trim().replaceAll(" +", " ");
    }
}
