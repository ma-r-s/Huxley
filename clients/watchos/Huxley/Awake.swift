import WatchKit
import os

/// Keeps the app running with the screen off while Huxley is busy: a press, a reply on its
/// way, a reply or a stream playing. Without it watchOS suspends the app soon after the
/// screen dims (no touch for a while, or the wrist down), and a reply already on the watch
/// stops mid-word (2026-12-20: the server had sent all 27 s of it; the watch went quiet when
/// the screen dimmed).
///
/// A frontmost extended runtime session, of the mindfulness kind for its hour (self care
/// gives 10 minutes; a stream can outlast that). Frontmost: the app stays in front, so a
/// wrist raise comes back to it. Apple's rules: it starts only while the app is active, and
/// ends when the person leaves the app (Digital Crown, another app), at its time limit, or
/// here, `grace` seconds after the last busy moment.
///
/// One try per busy stretch: a session the system refuses or ends while still busy is not
/// started again until the next stretch (or the next time the app comes to the front), so
/// a refusal can't turn into a start on every mic frame. The one exception is the race with
/// a session ended here a moment ago (`sessionInProgress`): one more try, a second later.
@MainActor
final class Awake: NSObject {
    static let grace: Double = 10

    private var session: WKExtendedRuntimeSession?
    private var startedAt: Date?
    /// Sessions ended here, kept until their invalidation arrives: alive, their identity
    /// can't be reused by a newer session that the late callback would then end.
    private var retiring: [ObjectIdentifier: WKExtendedRuntimeSession] = [:]
    private var ending: Task<Void, Never>?
    private var retry: Task<Void, Never>?
    /// What is under way, as named by the caller; empty when idle.
    private var why: [String] = []
    /// This busy stretch already had its try (started, refused or skipped).
    private var tried = false
    private var retried = false
    private let log = Logger(subsystem: "com.marioruiz.huxley", category: "talk")

    /// After every change of state, with what is under way (empty: idle). Busy keeps the
    /// session, or starts it once per stretch; idle ends it after `grace` seconds.
    func update(why: [String]) {
        self.why = why
        if why.isEmpty {
            tried = false
            retried = false
            retry?.cancel()
            retry = nil
            guard session != nil, ending == nil else { return }
            ending = Task { [weak self] in
                try? await Task.sleep(for: .seconds(Self.grace))
                guard let self, !Task.isCancelled else { return }
                self.ending = nil
                self.end()
            }
        } else {
            ending?.cancel()
            ending = nil
            if session == nil, !tried { start() }
        }
    }

    /// Back in front (wrist raised, app reopened): a busy stretch that couldn't start a
    /// session gets its try now.
    func appBecameActive() {
        guard session == nil, !why.isEmpty else { return }
        tried = false
        start()
    }

    private func start() {
        tried = true
        let state = WKApplication.shared().applicationState
        guard state == .active else {
            log.notice("awake.start_skipped app_state=\(state.rawValue) why=\(self.why.joined(separator: ","), privacy: .public)")
            return
        }
        let s = WKExtendedRuntimeSession()
        s.delegate = self
        session = s
        startedAt = Date()
        s.start()
        log.notice("awake.start why=\(self.why.joined(separator: ","), privacy: .public)")
    }

    private func end() {
        guard let s = session else { return }
        session = nil
        retiring[ObjectIdentifier(s)] = s
        s.invalidate()
        log.notice("awake.end reason=idle held_s=\(self.heldSeconds)")
        startedAt = nil
    }

    private var heldSeconds: Int {
        startedAt.map { Int(Date().timeIntervalSince($0)) } ?? 0
    }

    private func started(_ id: ObjectIdentifier, expiresIn: Int?) {
        guard let s = session, ObjectIdentifier(s) == id else { return }
        log.notice("awake.started expires_s=\(expiresIn ?? -1)")
    }

    private func willExpire(_ id: ObjectIdentifier) {
        guard let s = session, ObjectIdentifier(s) == id else { return }
        log.notice("awake.will_expire held_s=\(self.heldSeconds) why=\(self.why.joined(separator: ","), privacy: .public)")
    }

    private func invalidated(_ id: ObjectIdentifier, reason: String, error: String) {
        if retiring.removeValue(forKey: id) != nil { return }  // ended here: logged as awake.end
        guard let s = session, ObjectIdentifier(s) == id else { return }
        let state = WKApplication.shared().applicationState
        log.notice(
            "awake.ended reason=\(reason, privacy: .public) \(error, privacy: .public) held_s=\(self.heldSeconds) app_state=\(state.rawValue) why=\(self.why.joined(separator: ","), privacy: .public)"
        )
        session = nil
        startedAt = nil
        ending?.cancel()
        ending = nil
        // The previous session, ended here a moment ago, was still on its way out.
        if reason == "session_in_progress", !retried, !why.isEmpty {
            retried = true
            retry = Task { [weak self] in
                try? await Task.sleep(for: .seconds(1))
                guard let self, !Task.isCancelled, self.session == nil, !self.why.isEmpty else { return }
                self.retry = nil
                self.start()
            }
        }
    }

    nonisolated private static func name(_ reason: WKExtendedRuntimeSessionInvalidationReason) -> String {
        switch reason {
        case .none: "none"
        case .sessionInProgress: "session_in_progress"
        case .expired: "expired"
        case .resignedFrontmost: "resigned_frontmost"
        case .suppressedBySystem: "suppressed_by_system"
        case .error: "error"
        @unknown default: "unknown_\(reason.rawValue)"
        }
    }
}

extension Awake: WKExtendedRuntimeSessionDelegate {
    nonisolated func extendedRuntimeSessionDidStart(_ extendedRuntimeSession: WKExtendedRuntimeSession) {
        let id = ObjectIdentifier(extendedRuntimeSession)
        // Mindfulness gives an hour; self care would show 600.
        let expiresIn = extendedRuntimeSession.expirationDate.map { Int($0.timeIntervalSinceNow) }
        Task { @MainActor in self.started(id, expiresIn: expiresIn) }
    }

    nonisolated func extendedRuntimeSessionWillExpire(_ extendedRuntimeSession: WKExtendedRuntimeSession) {
        let id = ObjectIdentifier(extendedRuntimeSession)
        Task { @MainActor in self.willExpire(id) }
    }

    nonisolated func extendedRuntimeSession(
        _ extendedRuntimeSession: WKExtendedRuntimeSession,
        didInvalidateWith reason: WKExtendedRuntimeSessionInvalidationReason, error: (any Error)?
    ) {
        let id = ObjectIdentifier(extendedRuntimeSession)
        let why = Self.name(reason)
        // Domain and code: the description is often generic (code 6, Background App Refresh
        // off; 7, not approved: the Info.plist mode missing).
        let detail = error.map { e -> String in
            let ns = e as NSError
            return "error=\(ns.domain):\(ns.code)"
        } ?? ""
        Task { @MainActor in self.invalidated(id, reason: why, error: detail) }
    }
}
