package org.huxley.keeper;

import android.content.Context;
import android.os.Bundle;
import android.service.voice.VoiceInteractionSession;
import java.lang.ref.WeakReference;

/**
 * One hold of the power button. It has nothing to show: it starts
 * TalkService (allowed while the session is visible, and the assistant may
 * use the microphone) and goes away as soon as that service is in the
 * foreground.
 */
public final class AssistSession extends VoiceInteractionSession {
    private static WeakReference<AssistSession> current = new WeakReference<>(null);

    AssistSession(Context context) {
        super(context);
    }

    @Override
    public void onShow(Bundle args, int showFlags) {
        super.onShow(args, showFlags);
        current = new WeakReference<>(this);
        int type = args == null ? -1 : args.getInt("invocation_type", -1);
        KeeperLog log = new KeeperLog(getContext());
        log.i("assist.show type=" + type + " flags=" + showFlags);
        try {
            TalkService.press(getContext());
        } catch (RuntimeException e) {
            // The system refused the service: this press goes to Gemini.
            log.w("assist.press_failed err=" + e.getClass().getSimpleName() + " " + e.getMessage());
            hide();
            if (AssistMode.set(getContext(), false, "press_failed", log)) WakeActivity.openGemini(getContext());
            AssistMode.armRecheck(getContext());
        }
    }

    /** Called by TalkService once it is in the foreground. */
    static void hideCurrent() {
        AssistSession s = current.get();
        current = new WeakReference<>(null);
        if (s != null) s.hide();
    }
}
