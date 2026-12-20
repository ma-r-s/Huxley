import Foundation
import Testing

@testable import HuxleyKit

private let frame = Data([1, 2, 3, 4])
private let hello = ServerMessage.hello(.init(protocolVersion: 2, sessionReady: true))

/// A talk machine with a ready, conversing session.
private func ready() -> Talk {
    var t = Talk()
    _ = t.handle(.socketOpened)
    _ = t.handle(.message(hello))
    _ = t.handle(.message(.state(.conversing)))
    return t
}

private func sends(_ fx: [Talk.Effect]) -> [String] {
    fx.compactMap {
        if case .send(let m) = $0 {
            if case .audio = m { return "audio" }
            return m.json
        }
        return nil
    }
}

@Suite struct PressTests {
    @Test func aFullPressSendsStartAudioStop() {
        var t = ready()
        #expect(t.handle(.touchDown) == [.startMic])
        let commit = t.handle(.commitElapsed)
        #expect(commit.contains(.haptic(.start)))
        #expect(sends(commit) == [#"{"type":"ptt_start"}"#])
        #expect(t.phase == .listening)
        #expect(sends(t.handle(.micFrame(frame))) == ["audio"])
        let up = t.handle(.touchUp)
        #expect(up.contains(.stopMic(keepTail: true)))
        #expect(sends(t.handle(.micFrame(frame))) == ["audio"])  // the tail still goes
        #expect(sends(t.handle(.micEnded)) == [#"{"type":"ptt_stop"}"#])
        #expect(t.phase == .thinking)
    }

    @Test func framesBeforeTheCommitGoOutRightAfterPttStart() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.micFrame(frame))
        #expect(sends(t.handle(.commitElapsed)) == [#"{"type":"ptt_start"}"#, "audio", "audio"])
    }

    @Test func aTapDuringAHandsFreeListenSendsIt() {
        // Double Tap or the Talk control: touchDown + commit with no finger on the glass.
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        // A tap on the screen: its touchDown is ignored, its touchUp sends.
        #expect(t.handle(.touchDown).isEmpty)
        #expect(t.handle(.commitElapsed).isEmpty)
        #expect(t.handle(.touchUp).contains(.stopMic(keepTail: true)))
        #expect(sends(t.handle(.micEnded)) == [#"{"type":"ptt_stop"}"#])
        #expect(t.phase == .thinking)
    }

    @Test func aFailedSignInIsAProblemAndPressesOnlyBuzz() {
        var t = Talk()
        _ = t.handle(.signInFailed("revoked"))
        #expect(t.phase == .problem)
        #expect(t.handle(.touchDown) == [.haptic(.failure)])
    }

    @Test func aTapSendsNothingAndShowsTheHint() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.micFrame(frame))
        let up = t.handle(.touchUp)
        #expect(sends(up).isEmpty)
        #expect(up.contains(.stopMic(keepTail: false)))
        #expect(t.tooShort)
        #expect(!up.contains(.haptic(.click)))
        #expect(t.phase == .idle)
        #expect(sends(t.handle(.micEnded)).isEmpty)
        _ = t.handle(.hintExpired)
        #expect(!t.tooShort)
    }

    @Test func holdingBargesInOnHuxleysVoice() {
        var t = ready()
        _ = t.handle(.message(.modelSpeaking(true)))
        _ = t.handle(.playback(true))
        #expect(t.phase == .speaking)
        _ = t.handle(.touchDown)
        #expect(t.phase == .speaking)  // an accidental touch doesn't cut Huxley off
        let commit = t.handle(.commitElapsed)
        #expect(commit.contains(.clearPlayback))
        #expect(t.phase == .listening)
    }

    @Test func pressingWhileIdleWakesTheSessionThenStarts() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        // The socket wakes an idle session as soon as it hears it is idle.
        #expect(sends(t.handle(.message(.state(.idle)))) == [#"{"type":"wake_word"}"#])
        _ = t.handle(.touchDown)
        _ = t.handle(.micFrame(frame))
        #expect(sends(t.handle(.commitElapsed)).isEmpty)  // no second wake_word, no ptt_start yet
        #expect(t.phase == .listening)
        let conv = t.handle(.message(.state(.conversing)))
        #expect(sends(conv) == [#"{"type":"ptt_start"}"#, "audio"])
    }

    @Test func aHoldBeforeTheSocketIsUpIsKeptAndSent() {
        var t = Talk()
        let down = t.handle(.touchDown)
        #expect(down.contains(.connect))
        _ = t.handle(.commitElapsed)
        #expect(t.phase == .listening)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micFrame(frame))
        #expect(sends(t.handle(.micEnded)).isEmpty)
        #expect(t.press == .queued)
        #expect(t.phase == .connecting)
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        let conv = t.handle(.message(.state(.conversing)))
        #expect(sends(conv) == [#"{"type":"ptt_start"}"#, "audio", "audio", #"{"type":"ptt_stop"}"#])
        #expect(t.press == .none)
        #expect(t.phase == .thinking)
    }

    @Test func aQueuedPressGivesUpAfterTheTimeout() {
        var t = Talk()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.handle(.queuedTimedOut) == [.haptic(.failure)])
        #expect(t.backlog.isEmpty)
        #expect(t.press == .none)
    }

    @Test func theBacklogIsCapped() {
        var t = Talk()
        _ = t.handle(.touchDown)
        for _ in 0..<(Talk.maxBacklogFrames + 50) { _ = t.handle(.micFrame(frame)) }
        #expect(t.backlog.count == Talk.maxBacklogFrames)
    }

    @Test func leavingTheAppEndsAHold() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        let fx = t.handle(.resignedActive)
        #expect(fx.contains(.stopMic(keepTail: true)))
        #expect(sends(t.handle(.micEnded)) == [#"{"type":"ptt_stop"}"#])
    }

    @Test func micDeniedIsAProblemAndBlocksPresses() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.micDenied)
        #expect(t.phase == .problem)
        #expect(t.handle(.touchDown) == [.haptic(.failure)])
    }
}

@Suite struct ReplyTests {
    @Test func thinkingEndsWithModelSpeakingNotWithAudio() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.phase == .thinking)
        _ = t.handle(.message(.audio(frame)))  // a wait blip
        _ = t.handle(.playback(true))
        _ = t.handle(.playback(false))
        #expect(t.phase == .thinking)
        #expect(t.handle(.message(.modelSpeaking(true))) == [.haptic(.click)])
        #expect(t.phase == .speaking)
    }

    @Test func speakingLastsUntilTheSpeakerDrains() {
        var t = ready()
        _ = t.handle(.message(.modelSpeaking(true)))
        _ = t.handle(.playback(true))
        _ = t.handle(.message(.modelSpeaking(false)))
        #expect(t.phase == .speaking)
        _ = t.handle(.playback(false))
        #expect(t.phase == .idle)
    }

    @Test func audioClearSilencesTheSpeaker() {
        var t = ready()
        _ = t.handle(.message(.modelSpeaking(true)))
        _ = t.handle(.playback(true))
        #expect(t.phase == .speaking)
        #expect(t.handle(.message(.audioClear)) == [.clearPlayback])
        #expect(t.phase == .idle)
    }

    @Test func aStreamShowsAsPlayingUntilItEnds() {
        var t = ready()
        _ = t.handle(.message(.streamStarted(id: "s1", label: "Radio")))
        _ = t.handle(.message(.modelSpeaking(true)))
        #expect(t.phase == .playing)
        #expect(t.streamLabel == "Radio")
        _ = t.handle(.message(.streamEnded(id: "other")))
        #expect(t.phase == .playing)
        _ = t.handle(.message(.streamEnded(id: "s1")))
        #expect(t.phase == .speaking)
    }

    @Test func aCallIsLive() {
        var t = ready()
        _ = t.handle(.message(.inputMode(skillContinuous: true)))
        _ = t.handle(.message(.claimStarted(title: "Ana")))
        #expect(t.phase == .live)
        #expect(t.liveTitle == "Ana")
        _ = t.handle(.message(.inputMode(skillContinuous: false)))
        #expect(t.phase == .idle)
    }

    @Test func volumeIsScaled() {
        var t = ready()
        #expect(t.handle(.message(.setVolume(40))) == [.setVolume(0.4)])
        #expect(t.handle(.message(.setVolume(250))) == [.setVolume(1)])
    }
}

@Suite struct LinkTests {
    @Test func helloMakesItReadyAndAnnouncesTheWatch() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        #expect(t.phase == .connecting)
        let fx = t.handle(.message(hello))
        #expect(
            sends(fx).first
                == #"{"data":{"audio":"pcm","location":"1","shell":"watch_app"},"event":"device","type":"client_event"}"#)
        #expect(t.link == .ready)
    }

    @Test func wrongProtocolStops() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        #expect(t.handle(.message(.hello(.init(protocolVersion: 3)))) == [.close(1002)])
        #expect(t.problem == .incompatible)
    }

    @Test func signedOutAndOverQuotaDoNotRetry() {
        var t = ready()
        // The front says why first, then closes: one buzz, at the first word.
        #expect(
            t.handle(.message(.front(.init(state: "no_session", message: "Huxley is invite-only."))))
                == [.haptic(.failure)])
        #expect(t.handle(.socketClosed(code: 4401)) == [.clearPlayback])
        #expect(t.problem == .signedOut("Huxley is invite-only."))
        var q = ready()
        _ = q.handle(.message(.front(.init(state: "over_quota", message: "That's today's time."))))
        #expect(q.handle(.socketClosed(code: 4402)) == [.clearPlayback])
        #expect(q.phase == .problem)
        // Coming back to the app tries again; finding the same problem doesn't buzz again.
        #expect(q.handle(.becameActive) == [.connect])
        #expect(q.problem == nil)
        _ = q.handle(.socketOpened)
        #expect(q.handle(.message(.front(.init(state: "over_quota", message: "Still out.")))).isEmpty)
    }

    @Test func wakingHoldsPressesUntilHello() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(.front(.init(state: "waking"))))
        #expect(t.waking)
        _ = t.handle(.touchDown)
        #expect(sends(t.handle(.commitElapsed)).isEmpty)
        _ = t.handle(.message(hello))
        #expect(sends(t.handle(.message(.state(.conversing)))) == [#"{"type":"ptt_start"}"#])
    }

    @Test func reconnectBacksOffBeforeHelloAndIsQuickAfter() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        #expect(t.handle(.socketClosed(code: 1006)).contains(.reconnect(after: 2)))
        _ = t.handle(.socketOpened)
        #expect(t.handle(.socketClosed(code: 1006)).contains(.reconnect(after: 4)))
        var r = ready()
        #expect(r.handle(.socketClosed(code: 1006)).contains(.reconnect(after: 2)))
    }

    @Test func replacedWhileAwayWaitsForTheWrist() {
        var t = ready()
        _ = t.handle(.resignedActive)
        #expect(t.handle(.socketClosed(code: 1001)) == [.clearPlayback])
        #expect(t.handle(.becameActive) == [.connect])
    }

    @Test func serverDownRetriesInFifteenSeconds() {
        var t = ready()
        _ = t.handle(.message(.front(.init(state: "error", message: "Your Huxley didn't start."))))
        #expect(t.handle(.socketClosed(code: 4500)).contains(.reconnect(after: 15)))
        #expect(t.phase == .problem)
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        #expect(t.problem == nil)
    }

    @Test func aDroppedSocketMidHoldKeepsTheWords() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        let fx = t.handle(.socketClosed(code: 1006))
        #expect(fx.contains(.reconnect(after: 0.5)))
        #expect(t.phase == .listening)
        _ = t.handle(.micFrame(frame))
        // The words said before the drop are back in the backlog, ahead of the new ones.
        #expect(t.backlog.count == 2)
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        let start = t.handle(.message(.state(.conversing)))
        #expect(start.filter { if case .send(.audio) = $0 { true } else { false } }.count == 2)
    }
}

/// Regressions from the first code review (2026-12-11).
@Suite struct ReviewTests {
    /// A press made while the session wakes, queued, then the server's own `audio_clear`.
    @Test func audioClearKeepsAQueuedPress() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        _ = t.handle(.message(.state(.idle)))  // auto wake
        _ = t.handle(.touchDown)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.commitElapsed)
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.press == .queued)
        _ = t.handle(.message(.audioClear))
        #expect(t.press == .queued)
        let conv = t.handle(.message(.state(.conversing)))
        #expect(sends(conv) == [#"{"type":"ptt_start"}"#, "audio", #"{"type":"ptt_stop"}"#])
    }

    @Test func aFailedSessionStartIsWokenAgainByTheNextPress() {
        var t = Talk()
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        _ = t.handle(.message(.state(.idle)))  // auto wake
        _ = t.handle(.message(.state(.connecting)))
        _ = t.handle(.message(.state(.idle)))  // OpenAI failed: no second automatic wake
        _ = t.handle(.touchDown)
        #expect(sends(t.handle(.commitElapsed)) == [#"{"type":"wake_word"}"#])
    }

    @Test func aDroppedSocketWhileAwaitingTheReplyBuzzes() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        _ = t.handle(.stopSent)  // the whole question reached the server
        #expect(t.phase == .thinking)
        let fx = t.handle(.socketClosed(code: 1006))
        #expect(fx.contains(.haptic(.failure)))
        #expect(t.lost)
        _ = t.handle(.touchDown)
        #expect(!t.lost)
    }

    @Test func theSessionEndingAfterTheWordsEndsThinking() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        let fx = t.handle(.message(.state(.idle)))
        #expect(fx.contains(.haptic(.failure)))
        #expect(t.phase == .idle)
        #expect(t.lost)
    }

    @Test func aReplyThatNeverComesTimesOut() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.handle(.replyTimedOut) == [.haptic(.failure)])
        #expect(t.phase == .idle)
        _ = t.handle(.dismissLost)
        #expect(!t.lost)
    }

    /// The phone app took the session: reconnecting at once would evict it back, forever.
    @Test func beingReplacedDoesNotReconnectUntilThePress() {
        var t = ready()
        let fx = t.handle(.socketClosed(code: 1001))
        #expect(!fx.contains { if case .reconnect = $0 { true } else { false } })
        // Nothing is connecting, so the screen doesn't say so: it's ready for the next press.
        #expect(t.phase == .idle)
        #expect(t.handle(.touchDown).contains(.connect))
    }

    @Test func noRetryInTheBackgroundAfter4500() {
        var t = ready()
        _ = t.handle(.resignedActive)
        let fx = t.handle(.socketClosed(code: 4500))
        #expect(!fx.contains { if case .reconnect = $0 { true } else { false } })
    }

    @Test func signedOutBuzzesOnce() {
        var t = ready()
        #expect(t.handle(.socketClosed(code: 4401)).contains(.haptic(.failure)))
        #expect(t.phase == .problem)
    }

    @Test func aMicThatFailsToOpenDoesNotStick() {
        var t = ready()
        _ = t.handle(.touchDown)
        let fx = t.handle(.micFailed)
        #expect(fx.contains(.haptic(.failure)))
        #expect(t.phase == .idle)
        #expect(t.problem == nil)
    }

    @Test func comingBackClearsAMicDenial() {
        var t = ready()
        _ = t.handle(.micDenied)
        #expect(t.phase == .problem)
        _ = t.handle(.resignedActive)
        _ = t.handle(.becameActive)
        #expect(t.problem == nil)
    }
}

/// Regressions from the second code review (2026-12-11).
@Suite struct SecondReviewTests {
    @Test func signingOutMidHoldDropsThePress() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        let fx = t.handle(.socketClosed(code: 4401))
        #expect(fx.contains(.stopMic(keepTail: false)))
        #expect(fx.filter { $0 == .haptic(.failure) }.count == 1)
        #expect(t.press == .none)
        #expect(t.backlog.isEmpty)
        #expect(!t.lost)
    }

    @Test func aWrongVersionRefusesPresses() {
        var t = ready()
        _ = t.handle(.socketClosed(code: 1002))
        #expect(t.handle(.touchDown) == [.haptic(.failure)])
        #expect(t.press == .none)
    }

    /// Talking over Huxley with a quick press: the interrupt's clear can land after the release.
    /// It doesn't end the wait; once the server's "listening" is in, the next clear (no answer)
    /// does.
    @Test func theInterruptsOwnClearKeepsTheWait() {
        var t = ready()
        _ = t.handle(.message(.modelSpeaking(true)))
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        _ = t.handle(.stopSent)
        _ = t.handle(.message(.audioClear))  // the interrupt's
        #expect(t.thinking)
        _ = t.handle(.message(.status("Listening")))
        _ = t.handle(.message(.audioClear))  // too short: no answer
        #expect(!t.thinking)
        #expect(!t.lost)
    }

    /// The reply's tail still playing here after the server's turn ended: a press to silence it
    /// interrupts nothing on the server, which sends no clear for it. The silent press's own
    /// clear must still end the wait (a counted, owed clear would have swallowed it).
    @Test func silencingTheReplysTailThenSayingNothingEndsTheWait() {
        var t = ready()
        _ = t.handle(.message(.modelSpeaking(true)))
        _ = t.handle(.message(.modelSpeaking(false)))
        _ = t.handle(.playback(true))
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.message(.status("Listening")))
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        _ = t.handle(.stopSent)
        _ = t.handle(.message(.audioClear))
        #expect(!t.thinking)
        #expect(t.phase == .idle)
    }

    /// A clear while the release is still behind paced audio can't be about it.
    @Test func aClearBeforeTheReleaseLeavesKeepsTheWait() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.message(.status("Listening")))
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        _ = t.handle(.message(.audioClear))
        #expect(t.thinking)
        // And a drop now still resends it.
        _ = t.handle(.socketClosed(code: 1006))
        #expect(t.press == .queued)
    }

    /// During a call a press only hangs up: no turn, no answer, nothing to wait for.
    @Test func aPressDuringACallHangsUpWithoutWaiting() {
        var t = ready()
        _ = t.handle(.message(.inputMode(skillContinuous: true)))
        #expect(t.phase == .live)
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        let fx = t.handle(.micEnded)
        #expect(fx.contains(.send(.pttStop)))
        #expect(!t.thinking)
    }

    /// Too short or silent for the server: status + audio_clear, and nothing else comes.
    @Test func theServersClearEndsTheWaitForASilentPress() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        _ = t.handle(.stopSent)
        _ = t.handle(.message(.audioClear))
        #expect(!t.thinking)
        #expect(t.phase == .idle)
    }

    @Test func serverDownBuzzesOnceAcrossRetries() {
        var t = ready()
        #expect(t.handle(.message(.front(.init(state: "error")))) == [.haptic(.failure)])
        _ = t.handle(.socketClosed(code: 4500))
        _ = t.handle(.socketOpened)
        #expect(t.handle(.message(.front(.init(state: "error")))).isEmpty)
        // Working again, a new failure buzzes again.
        _ = t.handle(.message(hello))
        #expect(t.problem == nil)
        #expect(t.handle(.message(.front(.init(state: "error")))) == [.haptic(.failure)])
    }

    @Test func aGoodHelloClearsUpdateHuxley() {
        var t = ready()
        _ = t.handle(.socketClosed(code: 1002))
        #expect(t.problem == .incompatible)
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        #expect(t.problem == nil)
    }

    /// The release was still queued behind paced audio when the socket dropped: the server
    /// never got it whole, so the whole press goes again, and nothing is called lost.
    @Test func aReleaseStillInTheOutboxIsResentAfterADrop() {
        var t = ready()
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.unsentStop)
        let fx = t.handle(.socketClosed(code: 1006))
        #expect(!fx.contains(.haptic(.failure)))
        #expect(!t.lost)
        #expect(t.press == .queued)
        _ = t.handle(.socketOpened)
        _ = t.handle(.message(hello))
        let start = t.handle(.message(.state(.conversing)))
        #expect(start.first == .send(.pttStart))
        #expect(start.last == .send(.pttStop))
        #expect(start.filter { if case .send(.audio) = $0 { true } else { false } }.count == 2)
    }

    @Test func aPressWhileReplacedShowsConnectingNotReady() {
        var t = ready()
        _ = t.handle(.socketClosed(code: 1001))
        #expect(t.phase == .idle)
        _ = t.handle(.touchDown)
        _ = t.handle(.commitElapsed)
        _ = t.handle(.micFrame(frame))
        _ = t.handle(.touchUp)
        _ = t.handle(.micEnded)
        #expect(t.press == .queued)
        #expect(t.phase == .connecting)
    }
}

/// The server asks where the watch is (the rides skill pricing a ride, T1.71).
@Suite struct LocationTests {
    @Test func locationWantedAsksTheAppAndChangesNothing() {
        var t = ready()
        let before = t
        let fx = t.handle(.message(.serverEvent("location.wanted", ["id": "q-7"])))
        #expect(fx == [.locate(id: "q-7")])
        #expect(t == before)
    }

    @Test func otherEventsAndAMissingIdAskNothing() {
        var t = ready()
        let before = t
        #expect(t.handle(.message(.serverEvent("phone.call", ["id": "q-7"]))).isEmpty)
        #expect(t.handle(.message(.serverEvent("location.wanted", ["id": ""]))).isEmpty)
        #expect(t.handle(.message(.serverEvent("location.wanted", [:]))).isEmpty)
        #expect(t == before)
    }

    @Test func aFixIsSixDecimalsWholeMetresAndAnAge() {
        let data = LocationAnswer.fix(id: "q-7", latitude: 4.1419, longitude: -73.6339, accuracy: 12.4, age: 0.85)
        #expect(
            data == ["id": "q-7", "lat": "4.141900", "lng": "-73.633900", "accuracy_m": "12", "age_ms": "850"])
        // Exactly what goes on the wire.
        #expect(
            ClientMessage.clientEvent(LocationAnswer.event, data).json
                == #"{"data":{"accuracy_m":"12","age_ms":"850","id":"q-7","lat":"4.141900","lng":"-73.633900"},"event":"location","type":"client_event"}"#
        )
    }

    @Test func roundingAndAFixStampedAheadOfNow() {
        let data = LocationAnswer.fix(id: "a", latitude: -33.4489567, longitude: 151.0000004, accuracy: 12.5, age: -0.02)
        #expect(data["lat"] == "-33.448957")
        #expect(data["lng"] == "151.000000")
        #expect(data["accuracy_m"] == "13")
        #expect(data["age_ms"] == "0")
        // A fix from long ago keeps its real age.
        #expect(LocationAnswer.fix(id: "a", latitude: 0, longitude: 0, accuracy: 0, age: 3600)["age_ms"] == "3600000")
    }

    @Test func aFixWithNoValidPositionIsNoFix() {
        let noFix = ["id": "a", "error": "no_fix"]
        #expect(LocationAnswer.fix(id: "a", latitude: 4, longitude: -73, accuracy: -1, age: 0) == noFix)
        #expect(LocationAnswer.fix(id: "a", latitude: .nan, longitude: -73, accuracy: 5, age: 0) == noFix)
        #expect(LocationAnswer.fix(id: "a", latitude: 91, longitude: -73, accuracy: 5, age: 0) == noFix)
        #expect(LocationAnswer.fix(id: "a", latitude: 4, longitude: -73, accuracy: .infinity, age: 0) == noFix)
        #expect(LocationAnswer.fix(id: "a", latitude: 4, longitude: -73, accuracy: 5, age: .nan) == noFix)
    }

    @Test func failuresSayWhy() {
        #expect(LocationAnswer.failure(id: "q-7", .denied) == ["id": "q-7", "error": "denied"])
        #expect(LocationAnswer.failure(id: "q-7", .noFix) == ["id": "q-7", "error": "no_fix"])
        #expect(
            ClientMessage.clientEvent(LocationAnswer.event, LocationAnswer.failure(id: "q-7", .noFix)).json
                == #"{"data":{"error":"no_fix","id":"q-7"},"event":"location","type":"client_event"}"#)
    }
}
