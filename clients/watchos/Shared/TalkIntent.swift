import AppIntents
import Foundation

extension Notification.Name {
    static let huxleyTalkRequested = Notification.Name("huxleyTalkRequested")
}

/// "Talk to Huxley": opens the app already listening (the control, the Action button through
/// Shortcuts, Siri). A tap on the screen, or a Double Tap, sends.
struct TalkIntent: AppIntent {
    static let title: LocalizedStringResource = "Talk to Huxley"
    static let description = IntentDescription("Opens Huxley, listening.")
    static let supportedModes: IntentModes = .foreground(.immediate)

    /// Read by the app when it comes up; a request older than a few seconds is stale.
    static let requestedAtKey = "talkRequestedAt"

    @MainActor
    func perform() async throws -> some IntentResult {
        UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: Self.requestedAtKey)
        NotificationCenter.default.post(name: .huxleyTalkRequested, object: nil)
        return .result()
    }
}
