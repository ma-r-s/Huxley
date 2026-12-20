import CoreLocation
import HuxleyKit
import os

/// Where the watch is, found only when the server asks (`server_event location.wanted`: the
/// rides skill pricing a ride). When-in-use only, and no entitlement: the first ask shows the
/// system's prompt on the watch.
///
/// One fix at a time: an ask that arrives while one runs is answered by the same fix, so
/// every id the server sent gets its answer. A fix gets `timeout` seconds; then the last
/// known one answers (with its real age), or `no_fix`.
///
/// Coordinates go only into the answer, never into the log.
@MainActor
final class Locator: NSObject {
    static let timeout: Double = 8

    /// One call per id asked, with the answer's data (`LocationAnswer`).
    var onAnswer: (([String: String]) -> Void)?

    private let manager = CLLocationManager()
    /// Ids waiting for this fix, in the order asked.
    private var pending: [String] = []
    /// `requestLocation()` is out and hasn't answered.
    private var requesting = false
    private var clock: Task<Void, Never>?
    private let log = Logger(subsystem: "com.marioruiz.huxley", category: "talk")

    override init() {
        super.init()
        manager.delegate = self
        manager.desiredAccuracy = kCLLocationAccuracyBest
    }

    func locate(id: String) {
        guard !pending.contains(id) else { return }
        pending.append(id)
        guard pending.count == 1 else {
            log.notice("talk.location_joined pending=\(self.pending.count)")
            return
        }
        clock = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Self.timeout))
            guard let self, !Task.isCancelled else { return }
            self.log.notice("talk.location_timeout requesting=\(self.requesting)")
            self.fallBack()
        }
        proceed()
    }

    /// Whatever the authorization allows now: ask for it, ask for a fix, or say no.
    private func proceed() {
        guard !pending.isEmpty, !requesting else { return }
        switch manager.authorizationStatus {
        case .notDetermined:
            // The prompt shows on the watch; its answer comes back through the delegate.
            log.notice("talk.location_permission_asked")
            manager.requestWhenInUseAuthorization()
        case .denied, .restricted:
            finish(.denied)
        default:
            requesting = true
            manager.requestLocation()
        }
    }

    /// No fix in time, or the request failed: the last known fix, else none.
    private func fallBack() {
        if requesting {
            manager.stopUpdatingLocation()  // cancels the `requestLocation()` still out
            requesting = false
        }
        if let last = manager.location, last.horizontalAccuracy >= 0 {
            log.notice("talk.location_fallback cached=true")
            finish(last)
        } else {
            log.notice("talk.location_fallback cached=false")
            finish(.noFix)
        }
    }

    private func finish(_ fix: CLLocation) {
        let age = -fix.timestamp.timeIntervalSinceNow
        answerAll {
            LocationAnswer.fix(
                id: $0, latitude: fix.coordinate.latitude, longitude: fix.coordinate.longitude,
                accuracy: fix.horizontalAccuracy, age: age)
        }
    }

    private func finish(_ why: LocationAnswer.Failure) {
        answerAll { LocationAnswer.failure(id: $0, why) }
    }

    private func answerAll(_ answer: (String) -> [String: String]) {
        clock?.cancel()
        clock = nil
        let ids = pending
        pending = []
        for id in ids { onAnswer?(answer(id)) }
    }
}

// Core Location calls back on the thread that made the manager: the main one, here.
extension Locator: @preconcurrency CLLocationManagerDelegate {
    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        log.notice("talk.location_auth status=\(manager.authorizationStatus.rawValue) pending=\(self.pending.count)")
        proceed()
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        requesting = false
        guard !pending.isEmpty else { return }
        if let fix = locations.last(where: { $0.horizontalAccuracy >= 0 }) {
            finish(fix)
        } else {
            fallBack()
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: any Error) {
        // Core Location may follow a delivered fix with a stray `locationUnknown` (seen on the
        // simulator, within a millisecond): only a request still out can fail.
        guard requesting else { return }
        requesting = false
        let code = (error as? CLError)?.code
        log.notice("talk.location_failed code=\((error as NSError).code) pending=\(self.pending.count)")
        guard !pending.isEmpty else { return }
        // A failed `requestLocation()` is over: waiting out the clock gains nothing.
        if code == .denied { finish(.denied) } else { fallBack() }
    }
}
