import HuxleyKit
import SwiftUI

/// The one screen: the ring, one line or Huxley's words under it, and the whole screen to hold.
struct TalkView: View {
    @Environment(TalkModel.self) private var model
    @Environment(\.isLuminanceReduced) private var dimmed
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @GestureState private var pressing = false
    @State private var showConversation = false
    @State private var crown: Double = 1
    @State private var crownShown = false
    @State private var crownHide: Task<Void, Never>?
    /// The Crown goes to what has focus, and nothing had it until the first touch.
    @FocusState private var crownFocus: Bool

    private var phase: TalkPhase { model.talk.phase }

    var body: some View {
        NavigationStack {
            GeometryReader { geo in
                let side = min(geo.size.width, geo.size.height + 30)
                let text = line
                // One shrink when talk starts, one grow when it's over: listening, thinking and
                // speaking share the small ring, as does anything written under it.
                let compact = text != nil || [.listening, .thinking, .speaking].contains(phase)
                let small = geo.size.width < 180
                // Smaller still on a small watch: at 0.62 the 40 mm's two lines of words ran
                // into its rounded bottom corners (3.5 pt from the glass, measured).
                let ringSide = side * (compact ? (small ? 0.55 : 0.62) : 0.8)
                VStack(spacing: 0) {
                    Spacer(minLength: 0)
                    ring(side: side)
                        .frame(width: ringSide, height: ringSide)
                    Spacer(minLength: 2)
                    // The words' room stays while the ring is small, written in or not, so the
                    // ring doesn't bob between listening, thinking and the first caption.
                    Color.clear
                        .frame(width: geo.size.width * 0.86, height: compact ? 50 : 0)
                        .overlay(alignment: .top) {
                            words(text, small: small)
                                // Always On hides Huxley's words but keeps their room.
                                .opacity(dimmed && isCaption ? 0 : 1)
                        }
                    // The screen's corners round off the bottom: keep the words clear of them.
                    Spacer(minLength: compact ? geo.size.height * 0.07 : 0)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .animation(.spring(duration: 0.45, bounce: 0.15), value: compact)
            }
            .background { CoralField(dimmed: dimmed) }
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0)
                    .updating($pressing) { _, state, _ in state = true }
            )
            .onChange(of: pressing) { _, down in
                down ? model.touchDown() : model.touchUp()
            }
            .overlay(alignment: .bottom) { doubleTapTarget }
            .overlay {
                // By the Crown, under the clock: lower down it would touch the words.
                GeometryReader { area in
                    volumeBar(height: (area.size.height * 0.36).rounded())
                        .frame(maxWidth: .infinity, alignment: .trailing)
                }
                .allowsHitTesting(false)
            }
            // The Digital Crown sets Huxley's voice volume.
            .focusable()
            .focused($crownFocus)
            .focusEffectDisabled()
            .digitalCrownRotation(
                $crown, from: TalkModel.minVolume, through: 1, by: 0.05, sensitivity: .low, isContinuous: false,
                isHapticFeedbackEnabled: true
            )
            // watchOS draws its own green mark by the Crown, a scroll position: it goes down as
            // the volume goes up, against volumeBar. This hides it; digitalCrownAccessory(.hidden)
            // doesn't (it's for a custom accessory).
            .scrollIndicators(.hidden)
            .onAppear {
                crown = model.volume
                crownFocus = true
                #if DEBUG
                    if UserDefaults.standard.bool(forKey: "sheet") { showConversation = true }
                #endif
            }
            .onChange(of: crown) { _, value in
                guard abs(value - model.volume) > 0.001 else { return }
                model.volume = value
                showVolume()
            }
            .onChange(of: model.volume) { _, value in
                if abs(value - crown) > 0.001 {
                    crown = value
                    showVolume()
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Talk to Huxley")
            .accessibilityValue(text ?? phaseLabel)
            .accessibilityHint("Touch and hold, speak, then let go. Or double tap to start, and again to send.")
            .accessibilityAddTraits(.allowsDirectInteraction)
            .accessibilityAction { model.toggle() }
            .accessibilityAction(.magicTap) { model.toggle() }
            // What was said, once something has been: nothing to read, no button. Its place
            // is kept from the start (a toolbar appearing would push the ring down), and it
            // fades in with the first words.
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    let said = !model.conversation.lines.isEmpty
                    ZStack {
                    if said {
                        Button {
                            showConversation = true
                        } label: {
                            Image(systemName: "text.bubble")
                                .font(.system(size: 17, weight: .medium))
                                .foregroundStyle(Theme.cream)
                        }
                        .tint(.clear)
                        .accessibilityLabel("What was said")
                        .transition(.opacity)
                    } else {
                        // Holds the toolbar (and so the ring) where it will be, with no glass.
                        Color.clear.frame(width: 1, height: 1).accessibilityHidden(true)
                    }
                    }
                    .animation(.easeOut(duration: 0.35), value: said)
                }
            }
            .sheet(isPresented: $showConversation) {
                ConversationView()
            }
        }
    }

    // `line` read once per body pass.
    private var text: String? { line }

    private func ring(side: CGFloat) -> some View {
        ZStack {
            RingView(
                phase: phase, feed: model.feed, still: dimmed, reduceMotion: reduceMotion,
                latchedUntil: model.latchedUntil, latchLimit: TalkModel.latchLimit
            )
            .opacity(dimmed ? 0.55 : 1)
            if phase == .problem, let symbol = problemSymbol {
                Image(systemName: symbol)
                    .font(.system(size: side * 0.12, weight: .medium))
                    .foregroundStyle(Theme.cream.opacity(dimmed ? 0.5 : 0.9))
                    .transition(.opacity.combined(with: .scale(scale: 0.8)))
            }
        }
        .animation(.easeOut(duration: 0.25), value: phase)
    }

    /// The volume beside the Crown while it turns: fills upward as it gets louder, with a
    /// speaker so it can't be taken for anything else.
    private func volumeBar(height: CGFloat) -> some View {
        VStack(spacing: 5) {
            Capsule()
                .fill(Theme.cream.opacity(0.28))
                .frame(width: 6, height: height)
                .overlay(alignment: .bottom) {
                    Capsule().fill(Theme.cream).frame(width: 6, height: max(6, height * crown))
                        .animation(.easeOut(duration: 0.12), value: crown)
                }
            Image(systemName: "speaker.wave.3.fill", variableValue: crown)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(Theme.cream)
        }
        .padding(.trailing, 5)
        .opacity(crownShown ? 1 : 0)
        .animation(.easeOut(duration: 0.2), value: crownShown)
        .accessibilityHidden(true)
    }

    private func showVolume() {
        crownShown = true
        crownHide?.cancel()
        crownHide = Task {
            try? await Task.sleep(for: .seconds(1.2))
            if !Task.isCancelled { crownShown = false }
        }
    }

    /// Double Tap (Apple Watch Series 9, Ultra 2 and later) starts and sends a hold.
    private var doubleTapTarget: some View {
        Button("Talk") { model.toggle() }
            .handGestureShortcut(.primaryAction)
            .buttonStyle(.plain)
            .frame(width: 1, height: 1)
            .opacity(0.01)
            .accessibilityHidden(true)
    }

    /// Huxley's words (as opposed to a status line).
    private var isCaption: Bool {
        (phase == .speaking || phase == .idle) && !model.caption.isEmpty && line == model.caption
    }

    @ViewBuilder private func words(_ text: String?, small: Bool) -> some View {
        if let text, !text.isEmpty {
            let caption = isCaption
            // Instrument Serif runs small for its size: 20 pt reads like the system's 17.
            SubtitleView(
                text: text, size: (small ? 18 : 20) + (caption ? 0 : 1), ending: caption && phase == .idle,
                status: !caption)
                .foregroundStyle(Theme.cream)
                .id(caption ? "caption" : text)
                .transition(.opacity.combined(with: .offset(y: 4)))
                .privacySensitive(caption)
                .shadow(color: .black.opacity(0.18), radius: 6, y: 1)
        }
    }

    /// The one line under the ring, or nil for none.
    private var line: String? {
        switch phase {
        case .connecting:
            if model.talk.lost { return "Didn't go through" }
            if model.talk.waking { return "Waking up" }
            return model.slowConnect ? "Connecting" : nil
        case .idle:
            if model.talk.lost { return "Didn't go through" }
            if model.talk.tooShort { return "Hold to talk" }
            if !model.caption.isEmpty { return model.caption }
            return model.hasTalked ? nil : "Hold to talk"
        case .listening: return model.latchedUntil != nil ? "Tap to send" : "Listening"
        case .thinking: return nil
        case .speaking: return model.caption.isEmpty ? nil : model.caption
        case .playing: return model.talk.streamLabel ?? "Playing"
        case .live: return model.talk.liveTitle.map { "Call with \($0)" } ?? "On a call"
        case .problem: return problemLine
        }
    }

    private var phaseLabel: String {
        switch phase {
        case .connecting: "Connecting"
        case .idle: "Ready"
        case .listening: "Listening"
        case .thinking: "Thinking"
        case .speaking: "Huxley is speaking"
        case .playing: "Playing"
        case .live: "On a call"
        case .problem: problemLine
        }
    }

    private var problemLine: String {
        switch model.talk.problem {
        case .signedOut: "Signed out. Needs a new link"
        case .overQuota: "Out of time today"
        case .serverDown: "Huxley didn't start"
        case .micDenied: "Allow the mic in Settings"
        case .incompatible: "Update Huxley"
        case nil: ""
        }
    }

    private var problemSymbol: String? {
        switch model.talk.problem {
        case .signedOut: "person.fill.xmark"
        case .overQuota: "hourglass"
        case .serverDown: "exclamationmark.triangle"
        case .micDenied: "mic.slash"
        case .incompatible: "arrow.down.app"
        case nil: nil
        }
    }

}

/// What was said since the app opened: the one place for more than two lines, because it's
/// for reading what you missed (noise, the volume down, a number). Newest at the bottom.
struct ConversationView: View {
    @Environment(TalkModel.self) private var model

    var body: some View {
        NavigationStack {
            ScrollViewReader { reader in
            ScrollView {
                VStack(spacing: 12) {
                    ForEach(model.conversation.lines) { line in
                        if line.role == .user {
                            Text(verbatim: line.text)
                                .font(.callout.weight(.medium))
                                .foregroundStyle(Theme.cream)
                                .multilineTextAlignment(.trailing)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(Theme.cream.opacity(0.16), in: .rect(cornerRadius: 14, style: .continuous))
                                .frame(maxWidth: .infinity, alignment: .trailing)
                                .padding(.leading, 18)
                                .accessibilityLabel("You: \(line.text)")
                        } else {
                            Text(verbatim: line.text)
                                .font(Theme.serif(20))
                                .foregroundStyle(Theme.cream)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .accessibilityLabel("\(personaLabel): \(line.text)")
                        }
                    }
                }
                .padding(.horizontal, 2)
                .padding(.bottom, 8)
                .privacySensitive()
            }
            // Opens on the last exchange from its start: the question, then the reply. The
            // Crown scrolls back through the rest.
            .onAppear { if let start = lastExchangeStart { reader.scrollTo(start, anchor: .top) } }
            }
            .navigationTitle {
                Text(verbatim: personaLabel)
                    .font(Theme.serif(20))
                    .foregroundStyle(Theme.cream)
            }
            .containerBackground(for: .navigation) { CoralField() }
        }
        .foregroundStyle(Theme.cream)
    }

    /// The last thing they asked (what came after it is its reply).
    private var lastExchangeStart: Int? {
        let lines = model.conversation.lines
        return (lines.last { $0.role == .user } ?? lines.last)?.id
    }

    private var personaLabel: String {
        model.me?.personas.first { $0.name == model.persona }?.label ?? model.persona?.capitalized ?? "Huxley"
    }
}

/// Subtitles under the ring: the newest two lines of `text`, rolling up as Huxley speaks, and
/// once it's done, its closing sentence. Lines are wrapped with the real font's widths, so the
/// lines on screen are exactly the lines measured (Subtitles in HuxleyKit).
struct SubtitleView: View {
    var text: String
    var size: CGFloat
    /// The voice has finished: show the closing sentence(s), not the newest lines.
    var ending = false
    /// A status line, not Huxley's words: wrapped balanced.
    var status = false
    @ScaledMetric(relativeTo: .body) private var scale: CGFloat = 1

    private struct Shown {
        var lines: [(index: Int, text: String)]
        var points: CGFloat
        /// Lines roll within one block; a new block (the closing sentence re-wrapped)
        /// crossfades in whole instead.
        var block: String
    }

    var body: some View {
        GeometryReader { geo in
            let base = min(size * scale, size * 1.25)
            let shown = layout(width: geo.size.width, base: base)
            VStack(spacing: -2) {
                ForEach(shown.lines, id: \.index) { line in
                    Text(verbatim: line.text)
                        .font(.custom("InstrumentSerif-Italic", fixedSize: shown.points))
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                        .transition(.asymmetric(insertion: .opacity, removal: .opacity.combined(with: .offset(y: -10))))
                }
            }
            .frame(maxWidth: .infinity)
            .animation(.easeOut(duration: 0.2), value: shown.lines.last?.index)
            .id(shown.block)
            .transition(.opacity)
            .animation(.easeInOut(duration: 0.3), value: shown.block)
        }
    }

    private func layout(width: Double, base: CGFloat) -> Shown {
        func measure(_ points: CGFloat) -> (String) -> Double {
            let font = UIFont(name: "InstrumentSerif-Italic", size: points) ?? .systemFont(ofSize: points)
            return { Double(($0 as NSString).size(withAttributes: [.font: font]).width) }
        }
        if status {
            let lines = Subtitles.balanced(text, maxWidth: width, width: measure(base))
            return Shown(lines: lines.enumerated().map { ($0.offset, $0.element) }, points: base, block: "status")
        }
        let rolling = Subtitles.rolling(Subtitles.lines(text, maxWidth: width, width: measure(base)))
        guard ending else { return Shown(lines: rolling, points: base, block: "roll") }
        // The closing sentence whole, a touch smaller if that's what it takes, but never under
        // 15.5 pt (nothing tiny): past that, the reply's last two lines stay.
        let sizes = [base, base * 0.92, max(15.5, base * 0.86)].filter { $0 >= 15.5 }
        for points in sizes {
            guard let lines = Subtitles.closing(text, maxWidth: width, width: measure(points)) else { continue }
            // Already what's on screen: keep it, no re-wrap.
            if points == base, lines == rolling.map(\.text) { return Shown(lines: rolling, points: base, block: "roll") }
            return Shown(lines: lines.enumerated().map { ($0.offset, $0.element) }, points: points, block: "end")
        }
        return Shown(lines: rolling, points: base, block: "roll")
    }
}
