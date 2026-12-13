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

        // Misheard: one word right, the other close to only one of them.
        List<ContactMatch.Number> anas = Arrays.asList(n("Ana Hija", "700", 0), n("Ana Gómez", "300", 0));
        ContactMatch.Result r = ContactMatch.match(anas, "Ana hera");
        T.eq(r.names.keySet().toString(), "[Ana Hija]", "\"Ana hera\" is Ana Hija, not Ana Gómez");
        T.check(!r.sure(), "and he is asked before it dials");
        List<ContactMatch.Number> one = Arrays.asList(n("Ana Hija", "+57 300 000 0001", 0), n("Ana Gómez", "3000000001", 1));
        T.eq(ContactMatch.best(one, "Ana").size(), 1, "one person saved twice is no choice");
        r = ContactMatch.match(one, "Ana hija");
        T.eq(r.names.keySet().toString(), "[Ana Hija]", "by the name he used");
        T.check(r.sure(), "and it dials at once");
        T.eq(ContactMatch.best(one, "Ana hera").keySet().toString(), "[Ana Hija]", "misheard too");
        T.eq(ContactMatch.best(anas, "Ana tulipán").size(), 2, "close to neither: he chooses");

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

        sureness();
        soundsLike();
    }

    /** Only a whole name, or every word a whole word, dials without asking him. */
    private static void sureness() {
        T.eq(ContactMatch.match(BOOK, "maria perez").sure(), true, "the whole name: dial");
        T.eq(ContactMatch.match(BOOK, "Marco").sure(), true, "a whole word of one name: dial");
        T.eq(ContactMatch.match(BOOK, "oscar").sure(), true, "a whole word, title ignored: dial");
        T.eq(ContactMatch.match(BOOK, "maría gonzález").sure(), false, "one word of two: ask first");
        T.eq(ContactMatch.match(BOOK, "Mar").sure(), false, "a start of a word: ask first");
        List<ContactMatch.Number> book = Arrays.asList(n("Mariana Ríos", "800", 0), n("Hijo Pedro", "801", 0));
        ContactMatch.Result r = ContactMatch.match(book, "maria");
        T.eq(r.names.keySet().toString(), "[Mariana Ríos]", "María finds only Mariana");
        T.eq(r.sure(), false, "but never dials her without asking");
        r = ContactMatch.match(book, "mi hijo");
        T.eq(r.names.keySet().toString(), "[Hijo Pedro]", "'mi hijo' finds the one saved as Hijo");
        T.eq(r.sure(), false, "and asks first");
    }

    /** Names a transcription spells another way still find the contact, never dial it. */
    private static void soundsLike() {
        List<ContactMatch.Number> book = Arrays.asList(
                n("Víctor Pérez", "900", 0),
                n("Víctor López", "901", 0),
                n("Yolanda Herrera", "902", 0),
                n("Gerardo Vázquez", "903", 0),
                n("Guillermo Chávez", "904", 0),
                n("Bartolo Sánchez", "905", 0));
        ContactMatch.Result r = ContactMatch.match(book, "bictor peres");
        T.eq(r.names.keySet().toString(), "[Víctor Pérez]", "b/v and s/z");
        T.eq(r.sure(), false, "a sound-alike asks first");
        r = ContactMatch.match(book, "victor peres");
        T.eq(r.names.keySet().toString(), "[Víctor Pérez]", "one word exact, one by sound: the one that fits both");
        r = ContactMatch.match(book, "llolanda errera");
        T.eq(r.names.keySet().toString(), "[Yolanda Herrera]", "ll/y and a silent h");
        r = ContactMatch.match(book, "jerardo basques");
        T.eq(r.names.keySet().toString(), "[Gerardo Vázquez]", "g/j, v/b, z/s, qu/k");
        r = ContactMatch.match(book, "guiyermo chabes");
        T.eq(r.names.keySet().toString(), "[Guillermo Chávez]", "gui, ll/y, ch kept");
        r = ContactMatch.match(book, "bartolome sanches");
        T.eq(r.names.keySet().toString(), "[Bartolo Sánchez]", "the surname by its sound");
        r = ContactMatch.match(book, "pedro");
        T.eq(r.names.size(), 0, "nothing that sounds close: nobody");
        T.eq(ContactMatch.sound("chavez"), "Cabes", "ch is its own sound");
        T.eq(ContactMatch.sound("guerrero"), "gerero", "gue keeps a hard g");
        T.eq(ContactMatch.sound("quique"), "kike", "qu is k");
        T.eq(ContactMatch.oneOff("perez", "peres"), true, "one letter changed");
        T.eq(ContactMatch.oneOff("ana", "anna"), true, "one letter added");
        T.eq(ContactMatch.oneOff("ana", "eva"), false, "two letters changed");
    }
}
