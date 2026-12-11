import AppIntents
import SwiftUI
import WidgetKit

@main
struct HuxleyWidgets: WidgetBundle {
    var body: some Widget {
        HuxleyComplication()
        TalkControl()
    }
}

/// The watch face: Huxley's "h", one tap from the app.
struct HuxleyComplication: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: "com.marioruiz.huxley.complication", provider: Always()) { _ in
            Mark()
        }
        .configurationDisplayName("Huxley")
        .description("Opens Huxley; the large one opens it listening.")
        .supportedFamilies([.accessoryCircular, .accessoryCorner, .accessoryInline, .accessoryRectangular])
    }
}

/// Control Center, the Smart Stack and the Action button: opens Huxley listening.
struct TalkControl: ControlWidget {
    var body: some ControlWidgetConfiguration {
        StaticControlConfiguration(kind: "com.marioruiz.huxley.talk") {
            ControlWidgetButton(action: TalkIntent()) {
                Label("Talk to Huxley", systemImage: "waveform")
            }
        }
        .displayName("Talk to Huxley")
        .description("Opens Huxley, listening.")
    }
}

struct Always: TimelineProvider {
    struct Entry: TimelineEntry { var date = Date.now }
    func placeholder(in context: Context) -> Entry { Entry() }
    func getSnapshot(in context: Context, completion: @escaping (Entry) -> Void) { completion(Entry()) }
    func getTimeline(in context: Context, completion: @escaping (Timeline<Entry>) -> Void) {
        completion(Timeline(entries: [Entry()], policy: .never))
    }
}
