import AppIntents

/// Siri, the Shortcuts app and the Action button (Settings > Action Button > Shortcut).
struct HuxleyShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: TalkIntent(),
            phrases: ["Talk to \(.applicationName)", "Ask \(.applicationName)"],
            shortTitle: "Talk",
            systemImageName: "waveform"
        )
    }
}
