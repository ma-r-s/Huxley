import Foundation

/// The watch's talk logic as a pure reducer: `talk.handle(event)` changes the state and
/// returns what the app must do. No timers, sockets or audio in here, so every rule is tested
/// on the Mac (Tests/HuxleyKitTests/TalkTests.swift).
///
/// The rules mirror the phone app against huxley-front (clients/pwa/src/App.tsx, useWs.ts),
/// with three watch changes, each to make a raise-and-hold work first time:
/// - a touch becomes a press only after `commitDelay` (a palm or a sleeve sends nothing);
/// - you may hold before the socket is up: the mic buffers and the backlog goes once the
///   session is ready (the phone app drops a press made while connecting);
/// - the session is woken (`wake_word`) as soon as the socket says hello, not at the press.
public struct Talk: Equatable, Sendable {
    public enum Link: Equatable, Sendable {
        case down
        /// Socket open, no `hello` yet (the front may be waking the Huxley).
        case opening
        /// `hello` received.
        case ready
    }

    public enum Press: Equatable, Sendable {
        case none
        /// Finger down. `committed` once held past the commit delay; `started` once `ptt_start`
        /// went out.
        case holding(committed: Bool, started: Bool)
        /// Finger up after a committed hold; the mic is flushing its last frame.
        case releasing(started: Bool)
        /// Released and flushed, but the session wasn't ready: the backlog waits for it.
        case queued
    }

    /// What stops the watch until something changes (shown in place of the caption).
    public enum Problem: Equatable, Sendable {
        /// The front says signed out / revoked (4401). No retry.
        case signedOut(String)
        /// Out of allowance (4402). No retry until the app comes back.
        case overQuota(String)
        /// The person's Huxley didn't start (4500); retried in 15 s.
        case serverDown(String)
        /// Microphone permission denied (sticky until the app comes back).
        case micDenied
        /// The server's protocol is not ours.
        case incompatible

        var kind: String {
            switch self {
            case .signedOut: "signedOut"
            case .overQuota: "overQuota"
            case .serverDown: "serverDown"
            case .micDenied: "micDenied"
            case .incompatible: "incompatible"
            }
        }
    }

    public enum Haptic: Equatable, Sendable { case start, stop, click, failure, success }

    public enum Effect: Equatable, Sendable {
        case send(ClientMessage)
        case startMic
        /// Stop the mic; `keepTail` sends the last partial frame (a real press) or drops it.
        case stopMic(keepTail: Bool)
        case clearPlayback
        case haptic(Haptic)
        /// Open a socket now (if none is open or opening).
        case connect
        /// Close the socket with this code.
        case close(UInt16)
        /// Reconnect after this many seconds.
        case reconnect(after: Double)
        case setVolume(Double)
        /// Find where the watch is and answer the server's `location.wanted` with this id
        /// (`LocationAnswer`).
        case locate(id: String)
    }

    public static let commitDelay: Double = 0.22
    /// A queued press waits this long for the session, then is dropped.
    public static let queuedTimeout: Double = 12
    /// At most this much of one press is kept (40 ms frames: a minute), to send once the
    /// session takes it or again after a dropped socket. The app paces it out under the
    /// front's audio limit (TalkModel's outbox), so a long backlog arrives whole.
    public static let maxBacklogFrames = 1500

    public private(set) var link: Link = .down
    public private(set) var waking = false
    public private(set) var sessionReady = false
    public private(set) var server: ServerMessage.SessionState = .idle
    public private(set) var press: Press = .none
    public private(set) var thinking = false
    public private(set) var modelSpeaking = false
    /// Huxley's voice is audible: true from `model_speaking` until the speaker drains.
    public private(set) var voice = false
    public private(set) var playing = false
    public private(set) var streamId: String?
    public private(set) var streamLabel: String?
    public private(set) var live = false
    public private(set) var liveTitle: String?
    public private(set) var problem: Problem?
    /// The last press was too short: show the hint.
    public private(set) var tooShort = false
    /// The last question didn't go through (the socket dropped, no reply came): say so.
    public private(set) var lost = false
    /// Mic frames waiting for `ptt_start`.
    public private(set) var backlog: [Data] = []
    /// Every frame of the current press: a socket that drops mid-press resends all of it
    /// (the server drops what the dead socket carried).
    private var pressFrames: [Data] = []
    /// The link is down on purpose (another client took the person's Huxley): ready to
    /// reconnect on the next press, so not "Connecting".
    public private(set) var parked = false
    /// The problem last buzzed for, until things work again: the front announces one before
    /// closing, and a recheck on coming back finds it again; one buzz for all of that.
    private var buzzed: String?
    /// The press being committed may interrupt something (a reply still playing, a stream, a
    /// turn in flight). Only a guess: the server's turn can be over while its reply still plays
    /// here, and then it interrupts nothing.
    private var pressInterrupts = false
    /// Our `ptt_start` may be answered with the interrupt's `audio_clear`, until the server's
    /// "listening" status (always sent after it) shows it has been. Such a clear isn't "no
    /// answer is coming". Never counted: a clear owed but never sent would swallow the real one.
    private var mayInterrupt = false
    /// The press only ends a call: the server hangs up and starts no turn, so no answer comes.
    private var pressHangsUp = false
    /// A `ptt_stop` handed to the app but not yet on the wire (the outbox paces audio ahead
    /// of it): the reply can't be late yet, and a drop now resends the press.
    public private(set) var unsentStop = false
    /// Reconnect attempts since the last hello (2, 4, 8, 16, then 30 s).
    public private(set) var failures = 0
    /// True while the app is in front.
    public private(set) var active = true
    /// The socket's own wake (once per socket, when hello says the session is asleep).
    private var autoWoke = false
    /// A wake went out since the server last said IDLE (so a press doesn't send a second).
    private var wokeSinceIdle = false

    public init() {}

    // MARK: Derived

    public var phase: TalkPhase {
        if problem != nil { return .problem }
        if case .holding(true, _) = press { return .listening }
        if link != .ready { return parked && press == .none ? .idle : .connecting }
        if live { return .live }
        if streamId != nil { return .playing }
        if voice { return .speaking }
        if thinking { return .thinking }
        switch press {
        case .releasing, .queued: return .thinking
        default: return .idle
        }
    }

    /// The session takes a `ptt_start` right now.
    public var canStart: Bool { link == .ready && sessionReady && server == .conversing }

    // MARK: Events

    public enum Event: Equatable, Sendable {
        case touchDown
        /// The finger has stayed down for `commitDelay`.
        case commitElapsed
        case touchUp
        case micFrame(Data)
        /// The mic stopped; the tail frame (if any) was delivered before this.
        case micEnded
        case micDenied
        /// The mic didn't open for another reason: this press is dropped, nothing sticks.
        case micFailed
        /// A reply was awaited too long with nothing arriving.
        case replyTimedOut
        /// "Didn't go through" has been shown long enough.
        case dismissLost
        /// "Hold to talk" after a too-short tap has been up long enough.
        case hintExpired
        /// The app put the `ptt_stop` on the wire (after any audio paced ahead of it).
        case stopSent
        /// Signing in failed for good (the link is used up, or the front said no).
        case signInFailed(String)
        case queuedTimedOut
        case socketOpened
        case socketClosed(code: Int)
        case message(ServerMessage)
        /// Local playback started (true) or drained (false).
        case playback(Bool)
        case becameActive
        case resignedActive
    }

    public mutating func handle(_ event: Event) -> [Effect] {
        switch event {
        case .touchDown: return touchDown()
        case .commitElapsed: return commit()
        case .touchUp: return touchUp()
        case .micFrame(let data): return micFrame(data)
        case .micEnded: return micEnded()
        case .micDenied:
            problem = .micDenied
            press = .none
            backlog = []
            return [.stopMic(keepTail: false), .haptic(.failure)]
        case .micFailed:
            press = .none
            backlog = []
            return [.stopMic(keepTail: false), .haptic(.failure)]
        case .replyTimedOut:
            guard thinking, press == .none else { return [] }
            thinking = false
            lost = true
            return [.haptic(.failure)]
        case .dismissLost:
            lost = false
            return []
        case .hintExpired:
            tooShort = false
            return []
        case .stopSent:
            unsentStop = false
            return []
        case .signInFailed(let why):
            problem = .signedOut(why)
            return buzzOnce()
        case .queuedTimedOut:
            guard press == .queued else { return [] }
            press = .none
            backlog = []
            thinking = false
            lost = true
            return [.haptic(.failure)]
        case .socketOpened:
            link = .opening
            parked = false
            mayInterrupt = false
            autoWoke = false
            wokeSinceIdle = false
            return []
        case .socketClosed(let code): return closed(code: code)
        case .message(let m): return message(m)
        case .playback(let on):
            playing = on
            if !on && !modelSpeaking { voice = false }
            return []
        case .becameActive:
            active = true
            // Coming back re-checks: the socket's next answer says whether it still holds, and
            // the next press whether the mic is allowed now.
            switch problem {
            case .overQuota, .signedOut, .micDenied: problem = nil
            default: break
            }
            return link == .down ? [.connect] : []
        case .resignedActive:
            active = false
            // A hold can't survive leaving the app (wrist down, Wrist Flick, palm cover).
            switch press {
            case .holding(true, _): return touchUp()
            case .holding(false, _):
                press = .none
                backlog = []
                return [.stopMic(keepTail: false)]
            default: return []
            }
        }
    }

    private var isSignedOut: Bool {
        if case .signedOut = problem { return true }
        return false
    }

    // MARK: Press

    private mutating func touchDown() -> [Effect] {
        if case .signedOut = problem { return [.haptic(.failure)] }
        if case .overQuota = problem { return [.haptic(.failure)] }
        if problem == .micDenied || problem == .incompatible { return [.haptic(.failure)] }
        if case .holding = press { return [] }
        if case .releasing = press { return [] }
        // A new hold replaces a queued one that never got out.
        press = .holding(committed: false, started: false)
        backlog = []
        pressFrames = []
        tooShort = false
        lost = false
        var fx: [Effect] = [.startMic]
        if link == .down { fx.append(.connect) }
        return fx
    }

    private mutating func commit() -> [Effect] {
        guard case .holding(false, _) = press else { return [] }
        pressInterrupts = thinking || voice || playing || streamId != nil || live
        // The server's rule (coordinator `on_ptt_start`): a press during a call, with no turn
        // or media going, is a hang-up only.
        pressHangsUp = live && streamId == nil && !thinking && !voice
        press = .holding(committed: true, started: false)
        thinking = false
        var fx: [Effect] = [.haptic(.start)]
        if voice || playing || streamId != nil {
            // Barge in locally at once; the server interrupts when ptt_start arrives.
            voice = false
            playing = false
            fx.append(.clearPlayback)
        }
        fx += startIfReady()
        // The session is asleep (never woken, or its start failed): every press wakes it.
        if !canStart, link == .ready, sessionReady, server == .idle, !wokeSinceIdle {
            wokeSinceIdle = true
            fx.append(.send(.wakeWord))
        }
        return fx
    }

    private mutating func touchUp() -> [Effect] {
        switch press {
        case .holding(false, _):
            // Too short to be a press: nothing was sent, nothing will be.
            press = .none
            backlog = []
            tooShort = true
            // No buzz: a sleeve brushing the screen shouldn't tick the wrist. The hint says it.
            return [.stopMic(keepTail: false)]
        case .holding(true, let started):
            press = .releasing(started: started)
            return [.stopMic(keepTail: true), .haptic(.stop)]
        default:
            return []
        }
    }

    private mutating func micFrame(_ data: Data) -> [Effect] {
        switch press {
        case .holding(_, true), .releasing(true):
            keep(data)
            return [.send(.audio(data))]
        case .holding(_, false), .releasing(false):
            keep(data)
            if backlog.count < Self.maxBacklogFrames { backlog.append(data) }
            return []
        default:
            return []
        }
    }

    private mutating func keep(_ data: Data) {
        if pressFrames.count < Self.maxBacklogFrames { pressFrames.append(data) }
    }

    /// Ends the press for good (the person can't be served: signed out, out of time, wrong
    /// version): nothing will send it, so nothing waits for it either.
    private mutating func dropPress() -> [Effect] {
        var fx: [Effect] = []
        switch press {
        case .holding, .releasing: fx.append(.stopMic(keepTail: false))
        default: break
        }
        press = .none
        backlog = []
        pressFrames = []
        thinking = false
        unsentStop = false
        lost = false
        return fx
    }

    /// The failure buzz for the problem now showing, once per problem until things work.
    private mutating func buzzOnce() -> [Effect] {
        guard let problem, buzzed != problem.kind else { return [] }
        buzzed = problem.kind
        return [.haptic(.failure)]
    }

    private mutating func micEnded() -> [Effect] {
        switch press {
        case .releasing(true):
            press = .none
            // A hang-up gets no answer: nothing to wait for.
            thinking = !pressHangsUp
            unsentStop = true
            return [.send(.pttStop)]
        case .releasing(false):
            if backlog.isEmpty {
                press = .none
                return []
            }
            press = .queued
            thinking = true
            return startIfReady()
        default:
            return []
        }
    }

    /// Sends `ptt_start` and the backlog if the session takes it; for a queued press, also
    /// the `ptt_stop`.
    private mutating func startIfReady() -> [Effect] {
        guard canStart else { return [] }
        switch press {
        case .holding(true, false):
            press = .holding(committed: true, started: true)
            return start()
        case .releasing(false):
            press = .releasing(started: true)
            return start()
        case .queued:
            press = .none
            thinking = true
            unsentStop = true
            return start() + [.send(.pttStop)]
        default:
            return []
        }
    }

    private mutating func start() -> [Effect] {
        mayInterrupt = pressInterrupts
        pressInterrupts = false
        return [.send(.pttStart)] + drainBacklog()
    }

    private mutating func drainBacklog() -> [Effect] {
        let fx = backlog.map { Effect.send(.audio($0)) }
        backlog = []
        return fx
    }

    // MARK: Socket

    private mutating func closed(code: Int) -> [Effect] {
        let hadHello = link == .ready
        // Words already sent, the reply not yet heard: it won't come on a new socket.
        // (A release still in the outbox, or a mic tail still flushing, never reached the
        // server whole: those are resent below, not lost.)
        let awaitingReply = thinking && press == .none && !unsentStop
        // These end the person's access or the protocol: no retry, the problem says why.
        let terminal = code == 4401 || code == 4402 || code == 1002
        link = .down
        parked = false
        server = .idle
        sessionReady = false
        waking = false
        mayInterrupt = false
        streamId = nil
        streamLabel = nil
        live = false
        liveTitle = nil
        voice = false
        // A press that already started is abandoned by the server; keep holding locally, with
        // everything said so far back in the backlog, so the whole question goes once we're back.
        switch press {
        case .holding(let c, true):
            press = .holding(committed: c, started: false)
            backlog = pressFrames
        case .releasing(true):
            press = .releasing(started: false)
            backlog = pressFrames
        case .none where thinking && unsentStop:
            press = .queued
            backlog = pressFrames
        default: break
        }
        thinking = press == .queued
        unsentStop = false
        var fx: [Effect] = [.clearPlayback]
        if awaitingReply, !terminal {
            lost = true
            fx.append(.haptic(.failure))
        }
        switch code {
        case 4401:
            fx += dropPress()
            if !isSignedOut { problem = .signedOut("Signed out") }
            return fx + buzzOnce()
        case 4402:
            fx += dropPress()
            if case .overQuota = problem {} else { problem = .overQuota("Out of time today") }
            return fx + buzzOnce()
        case 4500:
            failures = 0
            if active { fx.append(.reconnect(after: 15)) }
            return fx
        case 1002:
            fx += dropPress()
            problem = .incompatible
            return fx + buzzOnce()
        case 1001 where press == .none:
            // Replaced by another client (the phone app), or a restart. Reconnecting now would
            // evict the phone, which would evict us: come back on the next press or wrist raise.
            parked = true
            return fx
        default:
            break
        }
        guard active || press != .none else { return fx }
        if hadHello {
            failures = 0
            fx.append(.reconnect(after: press == .none ? 2 : 0.5))
        } else {
            let steps: [Double] = [2, 4, 8, 16, 30]
            fx.append(.reconnect(after: steps[min(failures, steps.count - 1)]))
            failures += 1
        }
        return fx
    }

    private mutating func message(_ m: ServerMessage) -> [Effect] {
        switch m {
        case .hello(let h):
            guard h.protocolVersion == Wire.expectedProtocol else {
                problem = .incompatible
                return [.close(1002)]
            }
            link = .ready
            waking = false
            server = .idle
            sessionReady = h.sessionReady
            failures = 0
            buzzed = nil
            if problem == .incompatible { problem = nil }  // the version checked out this time
            if case .serverDown = problem { problem = nil }
            // `location`: this build answers `location.wanted`.
            return [.send(.clientEvent("device", ["shell": "watch_app", "audio": "pcm", "location": "1"]))]
        case .state(let s):
            server = s
            var fx: [Effect] = []
            if s != .conversing, thinking, press == .none {
                // The session ended (or failed) after the words went: no reply is coming.
                thinking = false
                lost = true
                fx.append(.haptic(.failure))
            }
            // Leaving IDLE answers any wake; back in IDLE (a session that ended or failed to
            // start), the next press wakes it again.
            if s != .idle { wokeSinceIdle = false }
            if s == .idle, link == .ready, sessionReady, !autoWoke {
                // Wake the model session now, so the first press doesn't wait for it. Once per
                // socket: a session that fails to start isn't retried in a loop.
                autoWoke = true
                wokeSinceIdle = true
                fx.append(.send(.wakeWord))
            }
            return fx + startIfReady()
        case .audio:
            return []  // played by the app; doesn't end "thinking" (the wait blips are audio)
        case .audioClear:
            // The server's "no answer is coming" (coordinator: too short, silent, refused) ends
            // the wait, unless it can't be about our release: the finger is still down, the
            // release hasn't left the watch, or it's the clear of the press's own interrupt.
            if case .holding = press {
            } else if unsentStop || mayInterrupt {
            } else {
                thinking = false
            }
            voice = false
            playing = false
            return [.clearPlayback]
        case .modelSpeaking(let on):
            modelSpeaking = on
            if on {
                let first = !voice
                voice = true
                thinking = false
                mayInterrupt = false
                return first ? [.haptic(.click)] : []
            }
            if !playing { voice = false }
            return []
        case .setVolume(let level):
            return [.setVolume(Double(max(0, min(100, level))) / 100)]
        case .inputMode(let continuous):
            live = continuous
            if !continuous { liveTitle = nil }
            return []
        case .claimStarted(let title):
            liveTitle = title
            return []
        case .claimEnded:
            liveTitle = nil
            return []
        case .streamStarted(let id, let label):
            streamId = id
            streamLabel = label
            return []
        case .streamEnded(let id):
            if streamId == id {
                streamId = nil
                streamLabel = nil
            }
            return []
        case .front(let f):
            return front(f)
        case .status:
            // The server's "listening" follows its interrupt clear: any clear from here on is
            // about the press itself.
            mayInterrupt = false
            return []
        case .serverEvent(let name, let data):
            // The server asks where the watch is (a ride being priced): the app answers.
            // Nothing here changes.
            guard name == LocationAnswer.wanted, let id = data["id"], !id.isEmpty else { return [] }
            return [.locate(id: id)]
        case .transcript, .pong, .other:
            return []
        }
    }

    private mutating func front(_ f: FrontMessage) -> [Effect] {
        switch f.state {
        case "waking":
            waking = true
            sessionReady = false
            return []
        case "no_session", "revoked":
            problem = .signedOut(f.message ?? "Signed out")
            return buzzOnce()
        case "over_quota":
            problem = .overQuota(f.message ?? "Out of time today")
            return buzzOnce()
        case "error":
            problem = .serverDown(f.message ?? "Huxley didn't start")
            return buzzOnce()
        default:
            return []
        }
    }
}

/// `{"type":"front", "state", "message"}`: what huxley-front says about the person's Huxley.
public struct FrontMessage: Equatable, Sendable {
    public var state: String
    public var message: String?

    public init(state: String, message: String? = nil) {
        self.state = state
        self.message = message
    }
}

extension ClientMessage: Equatable {
    public static func == (a: ClientMessage, b: ClientMessage) -> Bool { a.json == b.json }
}
