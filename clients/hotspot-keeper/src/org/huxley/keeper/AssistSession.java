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
        new KeeperLog(getContext()).i("assist.show type=" + type + " flags=" + showFlags);
        TalkService.press(getContext());
    }

    /** Called by TalkService once it is in the foreground. */
    static void hideCurrent() {
        AssistSession s = current.get();
        current = new WeakReference<>(null);
        if (s != null) s.hide();
    }
}
