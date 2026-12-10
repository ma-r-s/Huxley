package org.huxley.keeper;

import java.util.Arrays;
import java.util.List;
import java.util.Map;

/** Which contact a spoken name means. Run by tests/run.sh. */
final class ContactMatchTest {
    private ContactMatchTest() {}

    private static ContactMatch.Number n(String name, String number, int rank) {
        return new ContactMatch.Number(name, number, rank);
    }

    private static final List<ContactMatch.Number> BOOK = Arrays.asList(
            n("María Pérez", "100", 0),
            n("María Pérez", "101", 1), // her mobile
            n("Marco Ruiz", "200", 1),
            n("Marco Ruiz", "201", 2), // his default
            n("Ana Gómez", "300", 0),
            n("Ana Lucía", "400", 0),
            n("Dr. Óscar", "500", 0),
            n(null, "600", 0),
            n("Sin número", null, 0));

    static void run() {
        Map<String, String> m;

        m = ContactMatch.best(BOOK, "maria perez");
        T.eq(m.size(), 1, "exact name, accents ignored");
        T.eq(m.get("María Pérez"), "101", "the mobile over another number");

        m = ContactMatch.best(BOOK, "Marco");
        T.eq(m.keySet().toString(), "[Marco Ruiz]", "one word that is a whole word of one name");
        T.eq(m.get("Marco Ruiz"), "201", "the default number over the mobile");

        m = ContactMatch.best(BOOK, "Ana");
        T.eq(m.size(), 2, "two Anas: ambiguous");

        m = ContactMatch.best(BOOK, "ana lucia");
        T.eq(m.keySet().toString(), "[Ana Lucía]", "the exact one wins over a partial one");

        m = ContactMatch.best(BOOK, "oscar");
        T.eq(m.keySet().toString(), "[Dr. Óscar]", "punctuation and accents ignored");

        m = ContactMatch.best(BOOK, "Mar");
        T.eq(m.size(), 2, "a 3-letter start matches both María and Marco");

        m = ContactMatch.best(BOOK, "Pedro");
        T.eq(m.size(), 0, "nobody");

        m = ContactMatch.best(BOOK, "");
        T.eq(m.size(), 0, "no name, nobody");

        m = ContactMatch.best(BOOK, "a");
        T.eq(m.size(), 0, "one letter matches nobody");

        m = ContactMatch.best(BOOK, "maría gonzález");
        T.eq(m.keySet().toString(), "[María Pérez]", "some words match: the best partial");

        m = ContactMatch.best(BOOK, "sin numero");
        T.eq(m.size(), 0, "a contact without a number is never offered");

        List<ContactMatch.Number> twins = Arrays.asList(
                n("María", "700", 0), n("Maria", "701", 1), n("MARÍA", "702", 0));
        m = ContactMatch.best(twins, "maria");
        T.eq(m.size(), 1, "spellings that sound the same are one contact, never a choice");
        T.eq(m.values().iterator().next(), "701", "and the best-ranked number among them");
    }
}
