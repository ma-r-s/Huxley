import Foundation

/// The person's time zone, filled in from the watch the way the phone app does it
/// (`ensureTimezone` in clients/pwa): only while the front has none. Then it is theirs,
/// and only `huxley-users set` changes it (each change restarts their Huxley and starts a
/// fresh "today" for the daily allowance).
public enum TimeZoneSync {
    /// The device's zone to send, or nil: the front has one already, or the device reports
    /// none ("GMT" is what a device with no zone set says, not a place).
    public static func toSend(front: String?, device: String) -> String? {
        if let front, !front.isEmpty { return nil }
        let zone = device.trimmingCharacters(in: .whitespacesAndNewlines)
        return zone.isEmpty || zone == "GMT" ? nil : zone
    }
}
