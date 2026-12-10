package org.huxley.keeper;

import android.service.voice.VoiceInteractionService;

/**
 * Makes the app eligible for the phone's assistant role (T1.67): holding the
 * power button then opens an AssistSession instead of Gemini. The role is
 * switched with clients/hotspot-keeper/assistant.sh.
 */
public final class AssistService extends VoiceInteractionService {
    @Override
    public void onReady() {
        super.onReady();
        new KeeperLog(this).i("assist.ready");
    }
}
