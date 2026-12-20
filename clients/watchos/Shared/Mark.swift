import SwiftUI
import WidgetKit

/// The complication: Huxley's "h", on coral in full colour, tinted on tinted faces. Light:
/// the "h" in coral with nothing behind it (the face draws its own well, if any).
struct Mark: View {
    var light = false
    @Environment(\.widgetFamily) private var family
    @Environment(\.widgetRenderingMode) private var mode

    var body: some View {
        switch family {
        case .accessoryInline:
            Text("Huxley")
        case .accessoryRectangular:
            // The Smart Stack and the big slot on Modular faces: one tap and it's listening.
            MarkRow(light: light)
            .widgetURL(URL(string: "huxley://talk"))
            .containerBackground(for: .widget) {
                if light {
                    // The Smart Stack's own grey card, as other apps' widgets have.
                    Rectangle().fill(.fill.tertiary)
                } else {
                    LinearGradient(colors: [Theme.coral, Theme.coralEdge], startPoint: .top, endPoint: .bottom)
                }
            }
        case .accessoryCorner:
            MarkLetter(size: 30)
                .widgetLabel("Huxley")
                .containerBackground(for: .widget) { Color.clear }
        default:
            Group {
                if light {
                    MarkLetter(size: 38, coral: mode == .fullColor)
                } else {
                    MarkCircle(fullColor: mode == .fullColor)
                }
            }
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
    /// Coral rather than cream: for no coral behind it. Tinted faces recolour it either way.
    var coral = false

    var body: some View {
        InkCentredLetter(letter: "h", size: size)
            .foregroundStyle(coral ? Theme.coralLight : Theme.cream)
            .widgetAccentable()
            .accessibilityLabel("Huxley")
    }
}

/// The rectangular complication's row. The "h" alone: a coral disc on the coral card would
/// barely show. Light: on the grey card, the "h" carries the coral.
struct MarkRow: View {
    var light = false
    @Environment(\.widgetRenderingMode) private var mode

    var body: some View {
        HStack(spacing: 12) {
            MarkLetter(size: 40, coral: light && mode == .fullColor).frame(width: 34)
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
