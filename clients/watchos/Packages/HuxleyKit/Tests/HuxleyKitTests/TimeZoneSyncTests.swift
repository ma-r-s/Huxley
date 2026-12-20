import Testing

@testable import HuxleyKit

/// The watch fills in the person's time zone like the phone app: only while the front has
/// none. A person who began on the watch stayed in the persona's own zone (New York for
/// Chief) until 2026-12-20.
struct TimeZoneSyncTests {
    @Test func sendsTheDevicesZoneWhileTheFrontHasNone() {
        #expect(TimeZoneSync.toSend(front: nil, device: "America/Bogota") == "America/Bogota")
        #expect(TimeZoneSync.toSend(front: "", device: "Europe/Madrid") == "Europe/Madrid")
    }

    @Test func neverChangesOneTheFrontHas() {
        #expect(TimeZoneSync.toSend(front: "America/Bogota", device: "Europe/Madrid") == nil)
    }

    @Test func sendsNothingForADeviceWithoutAZone() {
        #expect(TimeZoneSync.toSend(front: nil, device: "") == nil)
        #expect(TimeZoneSync.toSend(front: nil, device: "GMT") == nil)
    }
}
