import SwiftUI
import os

@main
struct HuxleyApp: App {
    @State private var model = TalkModel()
    @Environment(\.scenePhase) private var scenePhase

    @ViewBuilder private var root: some View {
        #if DEBUG
            if UserDefaults.standard.string(forKey: "demo") == "widgets" {
                MarkGallery()
            } else {
                TalkView()
            }
        #else
            TalkView()
        #endif
    }

    var body: some Scene {
        WindowGroup {
            root
                .environment(model)
                #if DEBUG
                    .modifier(DebugDim())
                #endif
                .task {
                    #if DEBUG
                        let d = UserDefaults.standard
                        if d.bool(forKey: "probe") {
                            let local = URL(string: d.string(forKey: "local") ?? "ws://127.0.0.1:8766/")!
                            let hold = d.double(forKey: "hold")
                            await Probe(
                                local: local, reactivate: d.bool(forKey: "reactivate"),
                                holdSeconds: hold > 0 ? hold : 70
                            ).run()
                            return
                        }
                    #endif
                    model.appeared()
                }
                .onReceive(NotificationCenter.default.publisher(for: .huxleyTalkRequested)) { _ in
                    model.consumeTalkRequest()
                }
                // huxley://talk (the Smart Stack widget): open listening.
                .onOpenURL { url in
                    guard url.scheme == "huxley", url.host == "talk" else { return }
                    UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: TalkIntent.requestedAtKey)
                    model.consumeTalkRequest()
                }
        }
        .onChange(of: scenePhase) { _, phase in
            #if DEBUG
                if UserDefaults.standard.bool(forKey: "probe") { return }
            #endif
            Logger(subsystem: "com.marioruiz.huxley", category: "talk")
                .notice("talk.scene_phase \(String(describing: phase), privacy: .public)")
            // Inactive (wrist down, Always On) keeps the reply going (Awake keeps the app
            // running meanwhile); only leaving the app (background) lets go of the socket
            // and the mic.
            if phase == .active { model.scene(active: true) }
            if phase == .background { model.scene(active: false) }
        }
    }
}

#if DEBUG
    /// `-dim 1`: the Always On look, for screenshots. Without the flag the system's value stands.
    private struct DebugDim: ViewModifier {
        func body(content: Content) -> some View {
            if UserDefaults.standard.bool(forKey: "dim") {
                content.environment(\.isLuminanceReduced, true)
            } else {
                content
            }
        }
    }
#endif
