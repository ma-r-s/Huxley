import Foundation

/// Where the watch is, asked by the server only while a ride is priced (the rides skill,
/// docs/rides.md): `server_event location.wanted {id}`, answered with
/// `client_event location {id, lat, lng, accuracy_m, age_ms}` or `{id, error}`.
/// Values are strings, like every client event's data.
public enum LocationAnswer {
    /// The server's ask; its data carries an opaque `id` to answer with.
    public static let wanted = "location.wanted"
    /// The answer's event name.
    public static let event = "location"

    public enum Failure: String, Sendable {
        /// The person said no, or the watch may not ask.
        case denied
        /// No fix in time and none cached.
        case noFix = "no_fix"
    }

    /// A fix: latitude and longitude to 6 decimals, the horizontal accuracy in whole metres,
    /// and its age in milliseconds (an age, never a timestamp, so no two clocks need agree).
    /// A fix with no valid position (negative accuracy, out of range, not a number) is no fix.
    public static func fix(
        id: String, latitude: Double, longitude: Double, accuracy: Double, age: Double
    ) -> [String: String] {
        guard latitude.isFinite, longitude.isFinite, abs(latitude) <= 90, abs(longitude) <= 180,
            accuracy.isFinite, accuracy >= 0, !age.isNaN
        else { return failure(id: id, .noFix) }
        // Bounded before the Int conversions, which trap past Int's range.
        let metres = min(accuracy, 1e9).rounded()
        let ms = (min(max(0, age), 1e9) * 1000).rounded()  // a fix stamped a hair ahead is 0
        return [
            "id": id,
            "lat": String(format: "%.6f", latitude),
            "lng": String(format: "%.6f", longitude),
            "accuracy_m": String(Int(metres)),
            "age_ms": String(Int(ms)),
        ]
    }

    public static func failure(id: String, _ why: Failure) -> [String: String] {
        ["id": id, "error": why.rawValue]
    }
}
