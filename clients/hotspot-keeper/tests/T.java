package org.huxley.keeper;

import java.util.Objects;

/** The smallest test helper: a failed check prints and counts. */
final class T {
    private T() {}

    static int failures;
    static int checks;

    static void check(boolean ok, String what) {
        checks++;
        if (!ok) fail(what);
    }

    static void eq(Object got, Object want, String what) {
        checks++;
        if (!Objects.equals(got, want)) fail(what + ": got " + got + ", want " + want);
    }

    static synchronized void fail(String what) {
        failures++;
        System.out.println("FAIL " + what);
    }
}
