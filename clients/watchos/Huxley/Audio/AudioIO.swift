@preconcurrency import AVFoundation
import HuxleyKit
import os

/// The watch's microphone and speaker, at the wire's format (PCM16 24 kHz mono).
///
/// Two engines on purpose: the speaker engine runs while the app is in front; the mic engine
/// runs only while the user holds, so the mic is never open otherwise (and the system's mic
/// indicator says so).
final class AudioIO: @unchecked Sendable {
    private let log = Logger(subsystem: "com.marioruiz.huxley", category: "audio")
    private let queue = DispatchQueue(label: "huxley.audio")
    private let wireFormat = AVAudioFormat(
        commonFormat: .pcmFormatFloat32, sampleRate: Double(PCM.sampleRate), channels: 1,
        interleaved: false)!

    // Speaker
    private var outEngine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var scheduled = 0  // buffers queued and not yet played
    private var generation = 0  // bumped by clear(): late completions of cleared audio are ignored
    private var volume: Float = 0.9

    // Mic
    private var inEngine: AVAudioEngine?
    private var converter: AVAudioConverter?
    private var framer = Framer()
    private var micFirstBuffer = false

    let feed: RingFeed
    /// Called on `queue` with each 40 ms mic frame (PCM16 LE).
    var onMicFrame: (@Sendable (Data) -> Void)?
    /// Called on `queue` once, when the mic delivers its first audio (the user can speak).
    var onMicLive: (@Sendable () -> Void)?
    /// Called on `queue` after `stopMic`, once its last frame went to `onMicFrame`.
    var onMicEnded: (@Sendable () -> Void)?
    /// Called on `queue` when the mic can't open (no permission, no input).
    var onMicFailed: (@Sendable (String) -> Void)?

    /// Seconds of the current reply heard so far (captions follow it). Reset by `markReply()`.
    var playedSeconds: Double { lock.withLock { _played } }
    private let lock = NSLock()
    private var _played: Double = 0
    /// When the audio session was last activated (nil: not active). watchOS revokes the
    /// socket's path some 36 s after an activation; the model renews it from this.
    var activatedAt: Date? { lock.withLock { _activatedAt } }
    private var _activatedAt: Date?
    /// Bumped by every start and stop of the mic: a start still waiting for the session is
    /// dropped if a stop came after it.
    private var micGeneration = 0

    #if DEBUG
        /// Debug builds can speak a recorded clip instead of the mic (`-inject`), so a test
        /// never needs a voice in the room.
        var injected: [Float]?
        private var injectTimer: DispatchSourceTimer?
    #endif
    /// Called on `queue` when everything scheduled has played (true) or audio starts (false).
    var onPlayingChanged: (@Sendable (Bool) -> Void)?

    init(feed: RingFeed) {
        self.feed = feed
        // What can stop the speaker under a reply, for the log: the system taking the audio
        // session away, or an engine stopped by a route or configuration change.
        let center = NotificationCenter.default
        center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: nil) {
            [weak self] note in
            let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            let began = raw.flatMap(AVAudioSession.InterruptionType.init(rawValue:)) == .began
            let type = raw == nil ? "unknown" : began ? "began" : "ended"
            let reason = note.userInfo?[AVAudioSessionInterruptionReasonKey] as? UInt ?? 0
            self?.queue.async { [weak self] in
                guard let self else { return }
                self.log.notice(
                    "audio.session.interrupted type=\(type, privacy: .public) reason=\(reason) scheduled=\(self.scheduled) out_running=\(self.outEngine?.isRunning ?? false)"
                )
                // The engines stop with it: what the speaker had queued is gone.
                if began { self.dropQueued("interrupted") }
            }
        }
        center.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: nil) {
            [weak self] note in
            let engine = note.object.map { ObjectIdentifier($0 as AnyObject) }
            self?.queue.async { [weak self] in
                guard let self else { return }
                let which =
                    engine == self.outEngine.map { ObjectIdentifier($0) } ? "out"
                    : engine == self.inEngine.map { ObjectIdentifier($0) } ? "in" : "other"
                self.log.notice(
                    "audio.engine.config_changed engine=\(which, privacy: .public) scheduled=\(self.scheduled) out_running=\(self.outEngine?.isRunning ?? false)"
                )
                // An engine stops itself before posting this: the speaker's queue is gone.
                if which == "out" { self.dropQueued("config_changed") }
            }
        }
    }

    // MARK: Session

    /// `.playAndRecord`, activated asynchronously: on watchOS that is what lets the app open
    /// a socket at all (TN3135), and the async form is the one that grants it.
    func activateSession() async -> Bool {
        let session = AVAudioSession.sharedInstance()
        do {
            try session.setCategory(.playAndRecord, mode: .default, policy: .default, options: [])
        } catch {
            log.error("audio.session.category_failed \(error.localizedDescription, privacy: .public)")
        }
        let started = Date()
        // Bounded: if the system never answers, the caller still gets on with it in 5 s.
        let once = Once()
        let ok: Bool = await withCheckedContinuation { cont in
            session.activate(options: []) { ok, error in
                if let error {
                    Logger(subsystem: "com.marioruiz.huxley", category: "audio")
                        .error("audio.session.activate_failed \(error.localizedDescription, privacy: .public)")
                }
                if once.claim() { cont.resume(returning: ok) }
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + 5) {
                if once.claim() {
                    Logger(subsystem: "com.marioruiz.huxley", category: "audio").error("audio.session.activate_timeout")
                    cont.resume(returning: false)
                }
            }
        }
        if ok { lock.withLock { _activatedAt = Date() } }
        let route = session.currentRoute.outputs.map(\.portType.rawValue).joined(separator: ",")
        log.notice(
            "audio.session.activated ok=\(ok) ms=\(Int(Date().timeIntervalSince(started) * 1000)) route=\(route, privacy: .public)"
        )
        return ok
    }

    func deactivateSession() {
        lock.withLock {
            _activatedAt = nil
            micGeneration += 1
        }
        // After the engines stop, on their queue: a session with a running engine is busy.
        queue.async { [self] in
            stopMicLocked()
            outEngine?.stop()
            outEngine = nil
            player = nil
            dropQueued("deactivated")
            do {
                try AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
                log.notice("audio.session.deactivated")
            } catch {
                log.notice("audio.session.deactivate_failed \(error.localizedDescription, privacy: .public)")
            }
        }
    }

    // MARK: Speaker

    func setVolume(_ v: Double) {
        queue.async { [self] in
            volume = Float(max(0, min(1, v)))
            outEngine?.mainMixerNode.outputVolume = volume
        }
    }

    /// Queues one chunk of PCM16 for playback.
    func play(pcm: Data) {
        queue.async { [self] in
            guard ensureOutput(), let player else { return }
            let samples = PCM.floats(from: pcm)
            guard !samples.isEmpty,
                let buf = AVAudioPCMBuffer(pcmFormat: wireFormat, frameCapacity: AVAudioFrameCount(samples.count))
            else { return }
            buf.frameLength = AVAudioFrameCount(samples.count)
            samples.withUnsafeBufferPointer { src in
                buf.floatChannelData![0].update(from: src.baseAddress!, count: samples.count)
            }
            let level = PCM.level(of: samples)
            let gen = generation
            if scheduled == 0 { onPlayingChanged?(true) }
            scheduled += 1
            player.scheduleBuffer(buf, completionCallbackType: .dataPlayedBack) { [weak self] _ in
                guard let self else { return }
                self.queue.async {
                    guard gen == self.generation else { return }
                    self.lock.withLock { self._played += Double(samples.count) / Double(PCM.sampleRate) }
                    self.feed.push(level: level)
                    self.scheduled -= 1
                    if self.scheduled == 0 {
                        self.feed.level = 0
                        self.onPlayingChanged?(false)
                    }
                }
            }
            if !player.isPlaying { player.play() }
        }
    }

    /// A new reply starts: captions count its audio from zero.
    func markReply() {
        lock.withLock { _played = 0 }
    }

    /// Drops everything queued (`audio_clear`, or the user pressed to talk over it).
    func clear() {
        queue.async { [self] in
            generation += 1
            player?.stop()
            let wasPlaying = scheduled > 0
            scheduled = 0
            feed.level = 0
            if wasPlaying { onPlayingChanged?(false) }
        }
    }

    /// The speaker lost what it had queued (its engine stopped or went away): those buffers'
    /// completions may never come, or come late from a dead engine, so `scheduled` would
    /// never get back to 0 and the app would think it's still playing (holding `Awake` and
    /// skipping the session renewals). Starts the count over; on `queue`.
    private func dropQueued(_ why: String) {
        generation += 1
        let had = scheduled
        scheduled = 0
        feed.level = 0
        guard had > 0 else { return }
        log.notice("audio.out.cut why=\(why, privacy: .public) queued=\(had)")
        onPlayingChanged?(false)
    }

    private func ensureOutput() -> Bool {
        if let outEngine, outEngine.isRunning { return true }
        if outEngine != nil { dropQueued("engine_stopped") }
        let engine = AVAudioEngine()
        let node = AVAudioPlayerNode()
        engine.attach(node)
        engine.connect(node, to: engine.mainMixerNode, format: wireFormat)
        engine.mainMixerNode.outputVolume = volume
        engine.prepare()
        do {
            try engine.start()
        } catch {
            log.error("audio.out.start_failed \(error.localizedDescription, privacy: .public)")
            return false
        }
        outEngine = engine
        player = node
        log.notice("audio.out.started")
        return true
    }

    // MARK: Mic

    /// Opens the mic. Frames arrive through `onMicFrame` until `stopMic()`. Recording needs an
    /// active session (a press can come before the socket's activation): it waits for one.
    func startMic() {
        let gen = lock.withLock {
            micGeneration += 1
            return micGeneration
        }
        if activatedAt != nil {
            queue.async { [self] in openMic(gen) }
        } else {
            Task { [self] in
                _ = await activateSession()
                queue.async { [self] in openMic(gen) }
            }
        }
    }

    private func openMic(_ gen: Int, attempt: Int = 1) {
        guard lock.withLock({ gen == micGeneration }) else {
            log.notice("audio.mic.start_skipped (stopped before the session was up)")
            return
        }
        stopMicLocked()
        #if DEBUG
            if let clip = injected {
                startInjecting(clip)
                return
            }
        #endif
        switch AVAudioApplication.shared.recordPermission {
        case .granted: break
        case .undetermined:
            // Not asked yet (a cold launch straight into listening): ask now; this press
            // is lost, the next one works.
            AVAudioApplication.requestRecordPermission { _ in }
            onMicFailed?("undetermined")
            return
        default:
            onMicFailed?("permission")
            return
        }
        let engine = AVAudioEngine()
        let input = engine.inputNode
        let hw = input.outputFormat(forBus: 0)
        guard hw.sampleRate > 0, let conv = AVAudioConverter(from: hw, to: wireFormat) else {
            log.error("audio.mic.no_input rate=\(hw.sampleRate)")
            onMicFailed?("no_input")
            return
        }
        converter = conv
        framer.reset()
        micFirstBuffer = false
        input.installTap(onBus: 0, bufferSize: 1024, format: hw) { [weak self] buffer, _ in
            guard let self else { return }
            self.queue.async { self.handleMic(buffer) }
        }
        engine.prepare()
        do {
            try engine.start()
            inEngine = engine
            log.notice("audio.mic.started rate=\(hw.sampleRate) channels=\(hw.channelCount)")
        } catch {
            input.removeTap(onBus: 0)
            let code = (error as NSError).code
            log.error(
                "audio.mic.start_failed attempt=\(attempt) code=\(code) \(self.sessionState(), privacy: .public)"
            )
            guard attempt == 1 else {
                onMicFailed?("start_failed")
                return
            }
            // Once more, on a session asserted again: the hardware can refuse the first start
            // (seen on the watch as 'what' right after a launch) and take the next.
            queue.asyncAfter(deadline: .now() + 0.25) { [self] in
                guard lock.withLock({ gen == micGeneration }) else { return }
                let session = AVAudioSession.sharedInstance()
                do {
                    try session.setCategory(.playAndRecord, mode: .default, policy: .default, options: [])
                    try session.setActive(true)
                } catch {
                    log.error("audio.mic.reactivate_failed \(error.localizedDescription, privacy: .public)")
                }
                openMic(gen, attempt: 2)
            }
        }
    }

    /// Everything that decides whether recording can start, for the failure's log line.
    private func sessionState() -> String {
        let session = AVAudioSession.sharedInstance()
        let route = session.currentRoute
        let inputs = route.inputs.map(\.portType.rawValue).joined(separator: ",")
        let outputs = route.outputs.map(\.portType.rawValue).joined(separator: ",")
        return "category=\(session.category.rawValue) mode=\(session.mode.rawValue) "
            + "input_available=\(session.isInputAvailable) in=[\(inputs)] out=[\(outputs)] "
            + "rate=\(session.sampleRate) other_audio=\(session.isOtherAudioPlaying) "
            + "activated=\(activatedAt != nil) out_running=\(outEngine?.isRunning ?? false)"
    }

    /// Closes the mic. `keepTail` sends what's left of the last frame, zero-padded; then
    /// `onMicEnded` fires (after every frame, on the same queue, so the order holds).
    func stopMic(keepTail: Bool) {
        lock.withLock { micGeneration += 1 }
        queue.async { [self] in
            if keepTail, let tail = framer.flush() {
                tail.withUnsafeBufferPointer { onMicFrame?(PCM.int16Data(from: $0)) }
            }
            framer.reset()
            stopMicLocked()
            onMicEnded?()
        }
    }

    private func stopMicLocked() {
        #if DEBUG
            injectTimer?.cancel()
            injectTimer = nil
        #endif
        guard let engine = inEngine else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        inEngine = nil
        converter = nil
        feed.level = 0
        log.notice("audio.mic.stopped")
    }

    #if DEBUG
        private func startInjecting(_ clip: [Float]) {
            framer.reset()
            var offset = 0
            let timer = DispatchSource.makeTimerSource(queue: queue)
            timer.schedule(deadline: .now() + 0.05, repeating: 0.04)
            timer.setEventHandler { [weak self] in
                guard let self else { return }
                let n = PCM.frameSamples
                let chunk: [Float] =
                    offset < clip.count
                    ? Array(clip[offset..<min(offset + n, clip.count)]) : [Float](repeating: 0, count: n)
                offset += n
                if offset == n { self.onMicLive?() }
                self.feed.level = PCM.level(of: chunk)
                for frame in self.framer.push(chunk) {
                    frame.withUnsafeBufferPointer { self.onMicFrame?(PCM.int16Data(from: $0)) }
                }
            }
            injectTimer = timer
            timer.resume()
            log.notice("audio.mic.injecting samples=\(clip.count)")
        }
    #endif

    private func handleMic(_ buffer: AVAudioPCMBuffer) {
        guard inEngine != nil, let converter else { return }
        let ratio = wireFormat.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio + 32)
        guard let out = AVAudioPCMBuffer(pcmFormat: wireFormat, frameCapacity: capacity) else { return }
        var given = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if given {
                status.pointee = .noDataNow
                return nil
            }
            given = true
            status.pointee = .haveData
            return buffer
        }
        if let error {
            log.error("audio.mic.convert_failed \(error.localizedDescription, privacy: .public)")
            return
        }
        let n = Int(out.frameLength)
        guard n > 0, let ch = out.floatChannelData?[0] else { return }
        let samples = Array(UnsafeBufferPointer(start: ch, count: n))
        if !micFirstBuffer {
            micFirstBuffer = true
            onMicLive?()
        }
        feed.level = PCM.level(of: samples)
        for frame in framer.push(samples) {
            frame.withUnsafeBufferPointer { onMicFrame?(PCM.int16Data(from: $0)) }
        }
    }
}

/// True for the first caller only (a continuation resumed by whichever of two paths is first).
private final class Once: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false

    func claim() -> Bool {
        lock.withLock {
            if done { return false }
            done = true
            return true
        }
    }
}
