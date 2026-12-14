package org.huxley.keeper;

/** Runs the plain-Java tests of the app's Android-free parts. */
final class TestMain {
    private TestMain() {}

    public static void main(String[] args) throws Exception {
        ContactMatchTest.run();
        VolumeTest.run();
        BatteryVoiceTest.run();
        CompanionTest.run();
        QuietTest.run();
        WavTest.run();
        WhatsappKeepTest.run();
        WsClientTest.run();
        System.out.println((T.failures == 0 ? "OK " : "FAILED ") + T.checks + " checks, "
                + T.failures + " failures");
        System.exit(T.failures == 0 ? 0 : 1);
    }
}
