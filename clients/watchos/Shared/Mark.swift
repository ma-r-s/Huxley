import SwiftUI
import WidgetKit

/// The complication: Huxley's "h", on coral in full colour, tinted on tinted faces.
struct Mark: View {
    @Environment(\.widgetFamily) private var family
    @Environment(\.widgetRenderingMode) private var mode

    var body: some View {
        switch family {
        case .accessoryInline:
            Text("Huxley")
        case .accessoryRectangular:
            // The Smart Stack and the big slot on Modular faces: one tap and it's listening.
            MarkRow()
            .widgetURL(URL(string: "huxley://talk"))
            .containerBackground(for: .widget) {
                LinearGradient(colors: [Theme.coral, Theme.coralEdge], startPoint: .top, endPoint: .bottom)
            }
        case .accessoryCorner:
            MarkLetter(size: 30)
                .widgetLabel("Huxley")
                .containerBackground(for: .widget) { Color.clear }
        default:
            MarkCircle(fullColor: mode == .fullColor)
                .containerBackground(for: .widget) { Color.clear }
        }
    }
}

struct MarkCircle: View {
    var fullColor: Bool

    var body: some View {
        ZStack {
            if fullColor {
                Circle().fill(
                    LinearGradient(colors: [Theme.coralLight, Theme.coral], startPoint: .top, endPoint: .bottom))
            } else {
                AccessoryWidgetBackground()
            }
            MarkLetter(size: 34)
        }
    }
}

struct MarkLetter: View {
    var size: CGFloat

    var body: some View {
        Text(verbatim: "h")
            .font(.custom("InstrumentSerif-Italic", fixedSize: size))
            .foregroundStyle(Theme.cream)
            .offset(x: -1, y: -1)
            .widgetAccentable()
            .accessibilityLabel("Huxley")
    }
}

/// The rectangular complication's row. The "h" alone: a coral disc on the coral card would
/// barely show.
struct MarkRow: View {
    var body: some View {
        HStack(spacing: 12) {
            MarkLetter(size: 40).frame(width: 34)
            VStack(alignment: .leading, spacing: 0) {
                Text(verbatim: "Huxley")
                    .font(.custom("InstrumentSerif-Italic", fixedSize: 24))
                    .widgetAccentable()
                Text("Tap to talk")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
    }
}
