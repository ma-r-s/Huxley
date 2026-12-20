import AVFoundation
import HuxleyKit
import Observation
import WatchKit
import os

/// Glue between the pure talk logic (HuxleyKit's `Talk`), the socket, the audio and time.
/// Everything the app does goes through `dispatch(_:)`; the reducer decides, this class acts.
@MainActor
@Observable
final class TalkModel {
    private(set) var talk = Talk()
    /// Huxley's words heard so far (the view shows the last two lines).
    private(set) var caption = ""
    /// "Connecting" appears only if it takes a while; a quick connect shows just a dim ring.
    private(set) var slowConnect = false
    private(set) var me: Me?
    /// Theirs, the same on every device (chosen on the phone; the front picks it).
    private(set) var persona: String?
    /// What was said since the app opened, for reading back.
    private(set) var conversation = Conversation()
    /// A Double Tap started this hold; it ends with the next Double Tap or after `latchLimit`.
    private(set) var latchedUntil: Date?
    /// Huxley's voice, 0.1...1: the Digital Crown, or Huxley itself ("speak louder"). Never
    /// silent: a brushed Crown would make every reply mute with nothing on screen to say why.
    static let minVolume = 0.1
    var volume: Double = max(minVolume, UserDefaults.standard.object(forKey: "volume") as? Double ?? 1) {
        didSet {
            let v = max(Self.minVolume, min(1, volume))
            if v != volume { volume = v; return }
            UserDefaults.standard.set(v, forKey: "volume")
            applyVolume()
            reportVolumeSoon()
        }
    }
    /// Once the user has had a reply, the idle screen stops saying "Hold to talk".
    private(set) var hasTalked = UserDefaults.standard.bool(forKey: "hasTalked")

    /// A hands-free listen (Double Tap, the control) sends by itself after this long.
    static let latchLimit: Double = 30

    @ObservationIgnored let feed = RingFeed()
    @ObservationIgnored private let audio: AudioIO
    /// Keeps the app running with the screen off while a press or a reply is under way.
    @ObservationIgnored private let awake = Awake()
    @ObservationIgnored private let config = ServerConfig.load()
    @ObservationIgnored private lazy var front = Front(config: config)
    /// Made at the first `location.wanted`: nothing touches Core Location before.
    @ObservationIgnored private lazy var locator: Locator = {
        let locator = Locator()
        locator.onAnswer = { [weak self] data in self?.answerLocation(data) }
        return locator
    }()
    @ObservationIgnored private var socket: Socket?
    @ObservationIgnored private var connecting = false
    @ObservationIgnored private var sessionToken: String?
    @ObservationIgnored private var captionText = Caption()
    @ObservationIgnored private var tasks: [String: Task<Void, Never>] = [:]
    @ObservationIgnored private var pingSent: [Double] = []
    @ObservationIgnored private var pingMisses = 0
    /// What goes to the socket, in order: audio waits for the front's budget (AudioPacer),
    /// and what follows it (a ptt_stop) waits behind it.
    @ObservationIgnored private var outbox: [ClientMessage] = []
    @ObservationIgnored private var pacer = AudioPacer()
    @ObservationIgnored private var openedAt: Date?
    @ObservationIgnored private var releasedAt: Date?
    @ObservationIgnored private var demo = false
    /// The level the server last heard from us (or sent us): "louder" steps from it.
    @ObservationIgnored private var reportedVolume: Int?
    @ObservationIgnored private let log = Logger(subsystem: "com.marioruiz.huxley", category: "talk")

    init() {
        audio = AudioIO(feed: feed)
        // The watch's own persona choice, from before the person's was the front's.
        UserDefaults.standard.removeObject(forKey: "persona")
        audio.onMicFrame = { data in Self.onMain { $0.dispatch(.micFrame(data)) } }
        audio.onMicEnded = { Self.onMain { $0.dispatch(.micEnded) } }
        audio.onMicFailed = { why in
            Self.onMain { model in
                model.log.notice("talk.mic_failed reason=\(why, privacy: .public)")
                model.latchedUntil = nil
                // Only a real denial sticks ("Allow the mic"); anything else drops this press.
                model.dispatch(why == "permission" ? .micDenied : .micFailed)
            }
        }
        audio.onPlayingChanged = { on in Self.onMain { $0.dispatch(.playback(on)) } }
        Self.shared = self
        applyVolume()
    }

    /// The Crown settles before the level goes out (one message, not one per detent).
    private func reportVolumeSoon() {
        guard !demo, socket != nil else { return }
        tasks["volume"]?.cancel()
        tasks["volume"] = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(600))
            guard let self, !Task.isCancelled else { return }
            self.tasks["volume"] = nil
            self.reportVolume()
        }
    }

    private func reportVolume() {
        let level = Int((volume * 100).rounded())
        guard !demo, level != reportedVolume, talk.link == .ready else { return }
        reportedVolume = level
        log.notice("talk.volume_reported level=\(level)")
        outbox.append(.volume(level))
        flushOutbox()
    }

    private func applyVolume() {
        #if DEBUG
            if UserDefaults.standard.bool(forKey: "mute") {
                audio.setVolume(0)
                return
            }
        #endif
        audio.setVolume(volume)
    }

    /// The one model (callbacks from audio threads reach it through here, in order).
    nonisolated(unsafe) private static weak var shared: TalkModel?

    private nonisolated static func onMain(_ body: @escaping @MainActor (TalkModel) -> Void) {
        // DispatchQueue.main keeps callbacks in the order the audio queue issued them
        // (frames, then the end of the mic): Task hops don't promise that.
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                if let model = shared { body(model) }
            }
        }
    }

    // MARK: Lifecycle

    func appeared() {
        #if DEBUG
            if let phase = UserDefaults.standard.string(forKey: "demo") {
                runDemo(phase)
                return
            }
            if let clip = UserDefaults.standard.string(forKey: "inject") { audio.injected = Self.loadClip(clip) }
        #endif
        if AVAudioApplication.shared.recordPermission == .undetermined {
            AVAudioApplication.requestRecordPermission { granted in
                Self.onMain { $0.log.notice("talk.mic_permission granted=\(granted)") }
            }
        }
        #if DEBUG
            let autopress = UserDefaults.standard.double(forKey: "autopress")
            if autopress > 0 { scheduleAutopress(after: autopress) }
            // -handsfree <s>: the Talk control twice (start, then send `s` seconds later),
            // through the same request path the control, the widget and Siri use.
            let handsfree = UserDefaults.standard.double(forKey: "handsfree")
            if handsfree > 0 {
                Task { [weak self] in
                    for delay in [3.0, handsfree] {
                        try? await Task.sleep(for: .seconds(delay))
                        UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: TalkIntent.requestedAtKey)
                        self?.consumeTalkRequest()
                    }
                }
            }
        #endif
    }

    func scene(active: Bool) {
        guard !demo else { return }
        log.notice("talk.scene active=\(active)")
        if active {
            tasks["leave"]?.cancel()
            dispatch(.becameActive)
            awake.appBecameActive()
            replaceSocketIfCut()
            connect()
            consumeTalkRequest()
        } else {
            dispatch(.resignedActive)
            latchedUntil = nil
            tasks.removeValue(forKey: "reconnect")?.cancel()
            // Let a reply finish (or arrive), then let go of the socket and the audio session.
            tasks["leave"] = Task { [weak self] in
                for _ in 0..<120 {
                    try? await Task.sleep(for: .milliseconds(500))
                    guard let self, !Task.isCancelled else { return }
                    let t = self.talk
                    if !t.voice && !t.playing && !t.thinking && t.press == .none { break }
                }
                guard let self, !Task.isCancelled else { return }
                self.log.notice("talk.left closing")
                self.socket?.close(code: 1000)
                self.audio.deactivateSession()
            }
        }
    }

    // MARK: Input

    func touchDown() {
        log.notice("talk.touch down phase=\(String(describing: self.talk.phase), privacy: .public)")
        dispatch(.touchDown)
        tasks["commit"] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Talk.commitDelay))
            guard !Task.isCancelled else { return }
            self?.dispatch(.commitElapsed)
        }
    }

    func touchUp() {
        log.notice("talk.touch up press=\(String(describing: self.talk.press), privacy: .public)")
        tasks["commit"]?.cancel()
        latchedUntil = nil
        dispatch(.touchUp)
    }

    /// Double Tap: start talking (and talk over Huxley), or send what's been said.
    func toggle() {
        // By the press itself, not the screen: a press made while a problem shows (Huxley
        // restarting) is still a press, and the next Double Tap must still send it.
        if case .holding(true, _) = talk.press {
            touchUp()
            return
        }
        if latchedUntil != nil {
            touchUp()
            return
        }
        dispatch(.touchDown)
        dispatch(.commitElapsed)
        guard case .holding(true, _) = talk.press else { return }  // refused: no latch
        let until = Date().addingTimeInterval(Self.latchLimit)
        latchedUntil = until
        tasks["latch"] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Self.latchLimit))
            guard let self, !Task.isCancelled, self.latchedUntil == until else { return }
            self.touchUp()
        }
    }

    /// The "Talk to Huxley" control, shortcut or Action button asked for a hands-free listen.
    func consumeTalkRequest() {
        let defaults = UserDefaults.standard
        let at = defaults.double(forKey: TalkIntent.requestedAtKey)
        guard at > 0, !demo else { return }
        defaults.removeObject(forKey: TalkIntent.requestedAtKey)
        let age = Date().timeIntervalSince1970 - at
        log.notice("talk.requested age_s=\(age)")
        guard age < 10 else { return }
        // Press to start, press again to send: the Action button as a walkie-talkie.
        toggle()
    }

    // MARK: Reducer plumbing

    func dispatch(_ event: Talk.Event) {
        let before = talk.phase
        let effects = talk.handle(event)
        // A hands-free listen lasts as long as its press: one dropped (signed out, the mic
        // failed, the app left) takes the latch and its countdown with it.
        if latchedUntil != nil {
            if case .holding = talk.press {} else {
                latchedUntil = nil
                tasks["latch"]?.cancel()
                tasks["latch"] = nil
            }
        }
        // A press that counts gets a fresh ~36 s of network path (watchOS 26), so a long one
        // isn't cut off by a session already 20 s old. Not on a mere touch: a sleeve brushing
        // the screen during a reply mustn't re-activate the audio under it.
        if event == .commitElapsed, case .holding(true, _) = talk.press {
            renewSessionIfStale(after: 6)
        }
        if talk.phase != before {
            log.notice("talk.phase \(before.rawValue, privacy: .public) -> \(self.talk.phase.rawValue, privacy: .public)")
            phaseChanged(from: before, to: talk.phase)
        }
        if talk.press == .queued {
            if tasks["queued"] == nil { armQueuedTimeout() }
        } else if let queued = tasks.removeValue(forKey: "queued") {
            queued.cancel()
        }
        // The reply can be late only once the release is on the wire (paced audio may still
        // be ahead of it).
        if talk.thinking, talk.press == .none, !talk.unsentStop {
            if tasks["reply"] == nil { armReplyTimeout() }
        } else if let reply = tasks.removeValue(forKey: "reply") {
            reply.cancel()
        }
        if talk.lost {
            if tasks["lost"] == nil {
                tasks["lost"] = Task { [weak self] in
                    // Long enough to raise the wrist after the buzz and read it; a touch clears it.
                    try? await Task.sleep(for: .seconds(8))
                    guard !Task.isCancelled else { return }
                    self?.tasks["lost"] = nil
                    self?.dispatch(.dismissLost)
                }
            }
        } else if let lost = tasks.removeValue(forKey: "lost") {
            lost.cancel()
        }
        if talk.tooShort {
            if tasks["hint"] == nil {
                tasks["hint"] = Task { [weak self] in
                    try? await Task.sleep(for: .seconds(4))
                    guard !Task.isCancelled else { return }
                    self?.tasks["hint"] = nil
                    self?.dispatch(.hintExpired)
                }
            }
        } else if let hint = tasks.removeValue(forKey: "hint") {
            hint.cancel()
        }
        guard !demo else { return }
        awake.update(why: busy)
        for effect in effects { run(effect) }
    }

    /// What is under way that dimming the screen must not cut (empty: nothing): a press that
    /// counts (not a sleeve brushing the screen), a question waiting for its reply, a reply,
    /// a stream or a live call. Named, so the log says which one held the app awake.
    private var busy: [String] {
        var why: [String] = []
        switch talk.press {
        case .none, .holding(false, _): break
        case .holding(true, _), .releasing, .queued: why.append("press")
        }
        if talk.thinking { why.append("thinking") }
        if talk.voice { why.append("voice") }
        if talk.playing { why.append("playing") }
        if talk.streamId != nil { why.append("stream") }
        if talk.live { why.append("live") }
        return why
    }

    private func run(_ effect: Talk.Effect) {
        switch effect {
        case .send(let message):
            if case .pttStart = message { conversation.pressed() }
            if case .pttStop = message { conversation.released() }
            outbox.append(message)
            flushOutbox()
        case .startMic:
            audio.startMic()
        case .stopMic(let keepTail):
            audio.stopMic(keepTail: keepTail)
        case .clearPlayback:
            audio.clear()
        case .haptic(let h):
            let kind: WKHapticType =
                switch h {
                case .start: .start
                case .stop: .stop
                case .click: .click
                case .failure: .failure
                case .success: .success
                }
            WKInterfaceDevice.current().play(kind)
        case .connect:
            connect()
        case .close(let code):
            socket?.close(code: code)
        case .reconnect(let after):
            tasks["reconnect"]?.cancel()
            log.notice("talk.reconnect_in s=\(after)")
            tasks["reconnect"] = Task { [weak self] in
                try? await Task.sleep(for: .seconds(after))
                guard !Task.isCancelled else { return }
                self?.connect()
            }
        case .setVolume(let v):
            log.notice("talk.volume_from_server v=\(v)")
            reportedVolume = Int((v * 100).rounded())
            volume = v
        case .locate(let id):
            log.notice("talk.location_wanted id=\(id, privacy: .public)")
            locator.locate(id: id)
        }
    }

    /// The answer to `location.wanted`, through the outbox like every other message. Never
    /// logs where the watch is: only how good and how old the fix is, or why there is none.
    private func answerLocation(_ data: [String: String]) {
        let id = data["id"] ?? "-"
        let accuracy = data["accuracy_m"] ?? "-"
        let age = data["age_ms"] ?? "-"
        let error = data["error"] ?? "-"
        log.notice(
            "talk.location_answered id=\(id, privacy: .public) accuracy_m=\(accuracy, privacy: .public) age_ms=\(age, privacy: .public) error=\(error, privacy: .public) socket=\(self.socket != nil)"
        )
        guard !demo else { return }
        outbox.append(.clientEvent(LocationAnswer.event, data))
        flushOutbox()
    }

    private func phaseChanged(from old: TalkPhase, to new: TalkPhase) {
        if old == .speaking, new != .speaking {
            // The voice is done: all of it at once (the caption clock may be a tick behind),
            // so the closing sentence is measured on the whole reply.
            tasks["caption"]?.cancel()
            let full = captionText.revealed(played: audio.playedSeconds, done: true)
            if !full.isEmpty { caption = full }
        }
        switch new {
        case .speaking:
            if old != .speaking {
                audio.markReply()
                startCaptionClock()
            }
        case .listening:
            caption = ""
            captionText.clear()
        case .connecting:
            tasks["slow"] = Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(900))
                guard let self, !Task.isCancelled, self.talk.phase == .connecting else { return }
                self.slowConnect = true
            }
        default:
            break
        }
        if new != .connecting {
            tasks["slow"]?.cancel()
            slowConnect = false
        }
        if old == .speaking, new == .idle {
            if !hasTalked {
                hasTalked = true
                UserDefaults.standard.set(true, forKey: "hasTalked")
            }
            // Leave the last words up a moment, then clear them.
            tasks["captionFade"] = Task { [weak self] in
                try? await Task.sleep(for: .seconds(6))
                guard let self, !Task.isCancelled, self.talk.phase == .idle else { return }
                self.caption = ""
            }
        }
    }

    /// Words sent, nothing back (not even the wait sounds, which are audio) for this long:
    /// the reply isn't coming. Any audio restarts the clock.
    private func armReplyTimeout() {
        tasks["reply"]?.cancel()
        tasks["reply"] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(25))
            guard !Task.isCancelled else { return }
            self?.log.notice("talk.reply_timeout")
            self?.tasks["reply"] = nil
            self?.dispatch(.replyTimedOut)
        }
    }

    private func armQueuedTimeout() {
        tasks["queued"]?.cancel()
        tasks["queued"] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Talk.queuedTimeout))
            guard !Task.isCancelled else { return }
            self?.tasks["queued"] = nil
            self?.dispatch(.queuedTimedOut)
        }
    }

    /// While Huxley speaks, the caption catches up with the voice four times a second.
    private func startCaptionClock() {
        tasks["caption"]?.cancel()
        tasks["captionFade"]?.cancel()
        tasks["caption"] = Task { [weak self] in
            while let self, !Task.isCancelled {
                let speaking = self.talk.phase == .speaking
                let text = self.captionText.revealed(played: self.audio.playedSeconds, done: !speaking)
                if text != self.caption, !text.isEmpty { self.caption = text }
                if !speaking { return }
                try? await Task.sleep(for: .milliseconds(250))
            }
        }
    }

    // MARK: Socket

    private func connect() {
        guard !demo, socket == nil, !connecting else { return }
        if case .signedOut = talk.problem { return }
        connecting = true
        tasks["reconnect"]?.cancel()
        Task { [weak self] in
            guard let self else { return }
            defer { self.connecting = false }
            var headers: [(String, String)] = []
            if !self.config.direct {
                do {
                    let token = try await self.front.session()
                    self.sessionToken = token
                    headers = [("Origin", self.config.origin), ("Cookie", "hx_session=\(token)")]
                } catch Front.Failure.signedOut(let why) {
                    self.dispatch(.signInFailed(why))
                    return
                } catch {
                    self.dispatch(.socketClosed(code: 1006))
                    return
                }
            }
            // The app may have left while signing in: no socket in the background.
            guard self.talk.active else { return }
            // watchOS opens a socket only inside an active audio session (TN3135).
            _ = await self.audio.activateSession()
            guard self.talk.active, self.socket == nil else { return }
            let socket = Socket()
            socket.onEvent = { [weak self, weak socket] event in
                guard let self, let socket, socket === self.socket else { return }
                self.socketEvent(event)
            }
            self.socket = socket
            self.openedAt = Date()
            socket.connect(url: self.config.socketURL(), headers: headers)
            // Bounded: no hello within 12 s (a socket stuck opening) closes it and retries.
            self.armHelloWatchdog(seconds: 12)
            if !self.config.direct, let token = self.sessionToken { self.refreshMe(token) }
        }
    }

    /// `/api/me` in the background: the name, the personas, and the sliding sign-in.
    private func refreshMe(_ token: String) {
        guard tasks["me"] == nil else { return }
        tasks["me"] = Task { [weak self] in
            guard let self else { return }
            do {
                let me = try await self.front.me(session: token)
                self.me = me
                if self.persona == nil { self.persona = me.persona }
            } catch {
                self.log.notice("talk.me_failed")
                self.tasks["me"] = nil
            }
        }
    }

    private func socketEvent(_ event: Socket.Event) {
        switch event {
        case .open:
            pingMisses = 0
            pingSent.removeAll()
            pacer = AudioPacer()  // the front's budget is per socket
            dispatch(.socketOpened)
            armHelloWatchdog(seconds: 3)
            startPinging()
            startKeepAlive()
        case .text(let text):
            let message = ServerMessage.decode(text)
            handle(message)
        case .closed(let code, let reason):
            log.notice("talk.closed code=\(code) reason=\(reason, privacy: .public)")
            socketGone(code: code)
        }
    }

    private func socketGone(code: Int) {
        socket = nil
        for key in ["hello", "ping", "keepalive", "outbox"] {
            tasks[key]?.cancel()
            tasks[key] = nil
        }
        // Unsent words die with the socket; the talk state puts a press back in its backlog.
        outbox.removeAll()
        pingSent.removeAll()
        conversation.released()
        dispatch(.socketClosed(code: code))
    }

    private func handle(_ message: ServerMessage) {
        switch message {
        case .audio(let pcm):
            // While the user holds, nothing plays (the reply they're talking over is cut). A
            // touch not yet a press (a palm, a sleeve) doesn't cut it.
            if case .holding(true, _) = talk.press { return }
            if tasks["reply"] != nil { armReplyTimeout() }
            audio.play(pcm: pcm)
            if let released = releasedAt {
                releasedAt = nil
                let ms = Int(Date().timeIntervalSince(released) * 1000)
                log.notice("talk.first_audio ms=\(ms)")
            }
        case .hello(let h):
            tasks["hello"]?.cancel()
            let ms = openedAt.map { Int(Date().timeIntervalSince($0) * 1000) } ?? -1
            log.notice("talk.hello persona=\(h.currentPersona ?? "-", privacy: .public) ready=\(h.sessionReady) ms=\(ms)")
            if let p = h.currentPersona { persona = p }
        case .transcript(let role, let text):
            conversation.add(role, text)
            if role == .assistant {
                captionText.set(text)
                if talk.phase == .speaking { startCaptionClock() } else { caption = captionText.text }
            }
        case .pong:
            pingMisses = 0
            pingSent.removeAll()
        case .front:
            if tasks["hello"] != nil { armHelloWatchdog(seconds: 15) }
        default:
            break
        }
        dispatch(.message(message))
        if case .hello = message {
            // A new socket, ready now: tell this Huxley the Crown's level.
            reportedVolume = nil
            reportVolume()
        }
    }

    private func flushOutbox() {
        guard tasks["outbox"] == nil else { return }
        while let next = outbox.first {
            if case .audio(let pcm) = next {
                let seconds = Double(pcm.count) / Double(PCM.sampleRate * 2)
                let wait = pacer.wait(for: seconds, now: ProcessInfo.processInfo.systemUptime)
                if wait > 0 {
                    log.debug("talk.outbox_paced wait_ms=\(Int(wait * 1000)) queued=\(self.outbox.count)")
                    tasks["outbox"] = Task { [weak self] in
                        try? await Task.sleep(for: .seconds(wait))
                        guard let self, !Task.isCancelled else { return }
                        self.tasks["outbox"] = nil
                        self.flushOutbox()
                    }
                    return
                }
            }
            outbox.removeFirst()
            socket?.send(next.json)
            if case .pttStop = next {
                releasedAt = Date()
                renewSessionIfStale(after: 10)
                dispatch(.stopSent)
            }
        }
    }

    private func armHelloWatchdog(seconds: Double) {
        tasks["hello"]?.cancel()
        tasks["hello"] = Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard let self, !Task.isCancelled, self.talk.link != .ready else { return }
            self.log.notice("talk.hello_watchdog")
            self.socket?.close(code: 4002)
        }
    }

    /// The phone app's heartbeat: a ping every 30 s, three missed pongs end the socket.
    private func startPinging() {
        tasks["ping"]?.cancel()
        tasks["ping"] = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(30))
                guard let self, !Task.isCancelled, let socket = self.socket else { return }
                guard self.talk.link == .ready else { continue }
                if !self.pingSent.isEmpty {
                    self.pingMisses += 1
                    if self.pingMisses >= 3 {
                        self.log.notice("talk.ping_watchdog")
                        socket.close(code: 4003)
                        return
                    }
                }
                let ts = Date().timeIntervalSince1970 * 1000
                self.pingSent.append(ts)
                socket.send(ClientMessage.ping(ts: ts).json)
            }
        }
    }

    /// watchOS 26 revokes the socket's network path ~36 s after each audio-session
    /// activation; a fresh activation renews it (Apple forums 841590). Checked every 2 s, so
    /// a press or a reply that covered the 20 s mark is followed by a renewal at once; never
    /// during one (not while recording or playing). Real watch only.
    private func startKeepAlive() {
        #if !targetEnvironment(simulator)
            tasks["keepalive"]?.cancel()
            tasks["keepalive"] = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(2))
                    guard let self, !Task.isCancelled, self.socket != nil else { return }
                    if self.talk.press == .none, !self.talk.playing {
                        self.renewSessionIfStale(after: 20)
                    }
                }
            }
        #endif
    }

    /// Back after watchOS's cut (~36 s past the last session activation, while the app sat in
    /// Always On and couldn't renew): the socket is dead but hasn't said so. Its first read
    /// would fail ~0.7 s from now, the screen flipping from ready to Connecting, then 2 s more
    /// before a retry. At rest only: a press, a reply or a stream keeps its socket.
    private func replaceSocketIfCut() {
        #if !targetEnvironment(simulator)
            guard let old = socket, talk.phase == .idle, talk.press == .none,
                let at = audio.activatedAt, Date().timeIntervalSince(at) > 36
            else { return }
            log.notice("talk.socket_cut age_s=\(Int(Date().timeIntervalSince(at)))")
            socketGone(code: 1006)  // its events are ignored from here (not `self.socket`)
            old.close(code: 1000)
        #endif
    }

    private func renewSessionIfStale(after seconds: Double) {
        #if !targetEnvironment(simulator)
            guard socket != nil, tasks["renew"] == nil else { return }
            let age = audio.activatedAt.map { Date().timeIntervalSince($0) } ?? .infinity
            guard age > seconds else { return }
            tasks["renew"] = Task { [weak self] in
                let ok = await self?.audio.activateSession() ?? false
                self?.log.notice("talk.session_renewed ok=\(ok) age_s=\(Int(age))")
                self?.tasks["renew"] = nil
            }
        #endif
    }

    // MARK: Debug

    #if DEBUG
        /// Holds the screen for the injected clip's length, `after` seconds from launch.
        private func scheduleAutopress(after: Double) {
            Task { [weak self] in
                try? await Task.sleep(for: .seconds(after))
                guard let self else { return }
                let clipSeconds = Double(self.audio.injected?.count ?? 48_000) / Double(PCM.sampleRate)
                self.log.notice("talk.autopress hold=\(clipSeconds)")
                self.touchDown()
                try? await Task.sleep(for: .seconds(clipSeconds + 0.2))
                self.touchUp()
            }
        }

        private static func loadClip(_ name: String) -> [Float]? {
            // `-inject silence`: a 1.5 s press with nothing said (the server's "no answer" path).
            if name == "silence" { return Array(repeating: 0, count: PCM.sampleRate * 3 / 2) }
            guard let url = Bundle.main.url(forResource: name, withExtension: "pcm"),
                let data = try? Data(contentsOf: url)
            else { return nil }
            return PCM.floats(from: data)
        }

        /// Puts the screen in one state with sample content, for screenshots (`-demo <phase>`).
        private func runDemo(_ name: String) {
            demo = true
            let hello = ServerMessage.hello(.init(protocolVersion: 2, sessionReady: true))
            func go(_ events: [Talk.Event]) { for e in events { dispatch(e) } }
            let ready: [Talk.Event] = [.socketOpened, .message(hello), .message(.state(.conversing))]
            let personas: [Me.Persona] = [
                .init(name: "chief", label: "Chief"), .init(name: "librarian", label: "Librarian"),
                .init(name: "buddy", label: "Buddy"),
            ]
            persona = "chief"
            me = Me(name: "Mario", personas: personas, persona: "chief")
            // What the conversation sheet shows (`-sheet 1`). Nothing said yet: none
            // (`-quiet 1` too, for the screen without its corner button).
            let quiet = ["connecting", "hint"].contains(name) || UserDefaults.standard.bool(forKey: "quiet")
            for (asked, answer) in quiet ? [] : [
                ("What's it like this afternoon?", "Twenty one degrees and sunny until about five, then clouds. No rain."),
                ("Set a timer for twelve minutes", "Done. Twelve minutes, so it ends at 4:42."),
                ("Where's the bakery on Prince Street?", "It's at 214 Bowery, on the corner of Prince. It closes at eight tonight."),
                ("Tell me a joke", "Okay, here's a quick one: Why did the scarecrow win an award? Because he was outstanding in his field."),
            ] {
                conversation.pressed()
                conversation.released()
                conversation.add(.user, asked)
                conversation.add(.assistant, answer)
            }
            let level = Task { [feed] in
                var t = 0.0
                while !Task.isCancelled {
                    t += 0.05
                    feed.push(level: 0.45 + 0.35 * sin(t * 7) * sin(t * 2.3))
                    try? await Task.sleep(for: .milliseconds(50))
                }
            }
            tasks["demoLevel"] = level
            switch name {
            case "connecting":
                slowConnect = true
            case "idle":
                hasTalked = true
                go(ready)
            case "hint":
                hasTalked = false
                go(ready)
            case "listening":
                go(ready + [.touchDown, .commitElapsed])
            case "thinking":
                go(ready + [.touchDown, .commitElapsed, .touchUp, .micFrame(Data([0, 0])), .micEnded])
            case "speaking":
                go(ready + [.message(.modelSpeaking(true)), .playback(true)])
                caption = "It's twenty one degrees and sunny, with a light breeze from the east"
            case "ended":
                hasTalked = true
                go(ready)
                caption =
                    "Okay, here's a quick one: Why did the scarecrow win an award? Because he was outstanding in his field."
            case "playing":
                go(ready + [.message(.streamStarted(id: "s", label: "Radio Clásica"))])
            case "live":
                go(ready + [.message(.inputMode(skillContinuous: true)), .message(.claimStarted(title: "Ana"))])
            case "signedout":
                go(ready + [.message(.front(.init(state: "no_session", message: "Signed out")))])
            case "quota":
                go(ready + [.message(.front(.init(state: "over_quota", message: "That's today's time")))])
            case "mic":
                go(ready + [.micDenied])
            default:
                go(ready)
            }
        }
    #endif
}
