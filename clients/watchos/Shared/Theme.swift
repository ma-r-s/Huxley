import SwiftUI

/// The brand, as the site and the phone app paint it (web/app/global.css,
/// clients/pwa/src/styles/index.css): coral field, cream type, Instrument Serif italic.
enum Theme {
    /// The site's `--hux-coral`, oklch(0.62 0.19 23), #E24A4E: the field's middle. Cream on
    /// it is about 3.7:1; the phone's lighter #EF6050 is only the lit centre here.
    static let coral = Color(red: 0.886, green: 0.290, blue: 0.306)
    /// The field's lit centre (5% cream into coral), and its edge (12% black), so the
    /// screen melts into the black bezel.
    static let coralLight = Color(red: 0.937, green: 0.376, blue: 0.314)
    static let coralEdge = Color(red: 0.42, green: 0.11, blue: 0.12)
    /// `--hux-fg`, oklch(0.985 0.005 50).
    static let cream = Color(red: 0.992, green: 0.977, blue: 0.969)
    static let creamDim = cream.opacity(0.72)

    static func serif(_ size: CGFloat, relativeTo style: Font.TextStyle = .body) -> Font {
        .custom("InstrumentSerif-Italic", size: size, relativeTo: style)
    }
}

/// The coral field behind everything: a radial glow from above, dark at the rim.
struct CoralField: View {
    var dimmed = false

    var body: some View {
        RadialGradient(
            stops: [
                .init(color: Theme.coralLight, location: 0),
                .init(color: Theme.coral, location: 0.5),
                .init(color: Theme.coralEdge, location: 1),
            ],
            center: UnitPoint(x: 0.5, y: 0.36),
            startRadius: 0,
            endRadius: 240
        )
        // Always On: nearly black (a stream can run for an hour), the ring carries the brand.
        .overlay(Color.black.opacity(dimmed ? 0.8 : 0))
        .ignoresSafeArea()
    }
}
