package org.huxley.keeper;

import android.content.Intent;
import android.speech.RecognitionService;

/** Required by the assistant role's declaration; never used. */
public final class AssistRecognizer extends RecognitionService {
    @Override
    protected void onStartListening(Intent intent, Callback callback) {}

    @Override
    protected void onCancel(Callback callback) {}

    @Override
    protected void onStopListening(Callback callback) {}
}
