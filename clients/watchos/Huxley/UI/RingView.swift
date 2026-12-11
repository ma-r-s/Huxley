import HuxleyKit
import SwiftUI

/// Live values the ring reads every frame without invalidating SwiftUI (audio callbacks
/// write them dozens of times a second; observing them would rebuild the view tree).
final class RingFeed: @unchecked Sendable {
    private let lock = NSLock()
    private var _level: Double = 0
    private var _bands: [Double] = Array(repeating: 0, count: 14)

    var level: Double {
        get { lock.withLock { _level } }
        set { lock.withLock { _level = newValue } }
    }

    /// Stream bars (a stream playing): recent levels, newest last.
    var bands: [Double] { lock.withLock { _bands } }

    func push(level: Double) {
        lock.withLock {
            _level = level
            _bands.removeFirst()
            _bands.append(level)
        }
    }
}

/// The organic white ring from the phone app, drawn with Canvas.
/// Full frame rate only while you talk or Huxley does; slower for what lasts (a call, a
/// stream, idle); frozen in Always On. Reduce Motion keeps the ring's answer to sound and
/// drops only its wobble.
struct RingView: View {
    var phase: TalkPhase
    var feed: RingFeed
    /// Always On: draw one still frame.
    var still: Bool
    var reduceMotion = false
    /// A hands-free listen: when it sends by itself. The ring is its timer: the time spent
    /// fades out clockwise from 12 o'clock.
    var latchedUntil: Date?
    var latchLimit: Double = 30

    @State private var animator = RingAnimator()
    /// A problem's shiver runs at full rate; the problem itself then holds at a low one.
    @State private var shivering = false

    private var interval: Double {
        if reduceMotion { return 1.0 / 15 }
        if shivering { return 1.0 / 60 }
        switch phase {
        case .listening, .speaking: return 1.0 / 60
        case .thinking, .live: return 1.0 / 30
        case .idle, .connecting, .problem: return 1.0 / 20
        case .playing: return 1.0 / 15  // a stream can play for an hour
        }
    }

    var body: some View {
        TimelineView(.animation(minimumInterval: interval, paused: still)) { context in
            Canvas { ctx, size in
                let t = context.date.timeIntervalSinceReferenceDate
                let frame = animator.frame(
                    phase: phase, feed: feed, now: t, still: still, reduceMotion: reduceMotion)
                let spent = latchedUntil.map {
                    max(0, min(1, 1 - $0.timeIntervalSince(context.date) / latchLimit))
                }
                draw(frame, in: &ctx, size: size, t: reduceMotion ? 0 : t, spent: spent)
            }
        }
        .accessibilityHidden(true)
        .allowsHitTesting(false)
        .task(id: phase == .problem) {
            guard phase == .problem, !still, !reduceMotion else { return }
            shivering = true
            try? await Task.sleep(for: .seconds(1.2))
            shivering = false
        }
    }

    private func draw(
        _ f: RingAnimator.Frame, in ctx: inout GraphicsContext, size: CGSize, t: Double, spent: Double?
    ) {
        // A problem shivers once as it appears (the phone's stutter), then holds still.
        let cx = size.width / 2 + f.stutter.x
        let cy = size.height / 2 + f.stutter.y
        let radius = min(size.width, size.height) * 0.36
        let m = f.motion

        // Glow: a soft cream bloom behind the ring.
        if m.glow > 0.01 {
            let gr = radius * (1.55 + m.glow * 0.4)
            let rect = CGRect(x: cx - gr, y: cy - gr, width: gr * 2, height: gr * 2)
            ctx.fill(
                Path(ellipseIn: rect),
                with: .radialGradient(
                    Gradient(stops: [
                        .init(color: Theme.cream.opacity(0.16 * m.glow * m.opacity), location: 0.35),
                        .init(color: Theme.cream.opacity(0.06 * m.glow * m.opacity), location: 0.65),
                        .init(color: Theme.cream.opacity(0), location: 1),
                    ]),
                    center: CGPoint(x: cx, y: cy), startRadius: 0, endRadius: gr))
        }

        // 48 points through a quadratic-midpoint curve read as smooth as the phone's 72.
        let count = 48
        // ringPoints repeats its first point last; drop it, and start the loop at 12 o'clock
        // (the spin turns the points, so find the one nearest the top now) for the timer.
        var pts = Array(
            ringPoints(motion: m, t: t, level: f.level, radius: radius, count: count, spinAngle: f.spin)
                .prefix(count))
        // The path starts at the midpoint before point `start`, half a step before it: put
        // that midpoint at 12 o'clock.
        let top = (1.5 * .pi - f.spin).truncatingRemainder(dividingBy: 2 * .pi)
        let start = Int(((top < 0 ? top + 2 * .pi : top) / (2 * .pi) * Double(count) + 0.5).rounded()) % count
        pts = Array(pts[start...] + pts[..<start])
        var path = Path()
        // Smooth closed curve through midpoints (the web app's quadratic-mids trick).
        func pt(_ i: Int) -> CGPoint { CGPoint(x: cx + pts[i % count].x, y: cy + pts[i % count].y) }
        func mid(_ a: CGPoint, _ b: CGPoint) -> CGPoint { CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2) }
        path.move(to: mid(pt(count - 1), pt(0)))
        for i in 0..<count {
            path.addQuadCurve(to: mid(pt(i), pt(i + 1)), control: pt(i))
        }
        let stroke = m.stroke * Double(radius) / 70
        let style = StrokeStyle(lineWidth: stroke, lineCap: .round, lineJoin: .round)
        // A hands-free listen: the spent part of the ring fades, the rest stays lit.
        var lit = path
        if let spent, spent > 0 {
            ctx.stroke(path.trimmedPath(from: 0, to: spent), with: .color(Theme.cream.opacity(0.3 * m.opacity)), style: style)
            lit = path.trimmedPath(from: spent, to: 1)
        }
        // Two wide faint strokes under the line fake a blur's falloff (no offscreen pass).
        for (widen, alpha) in [(4.2, 0.05), (2.2, 0.12)] {
            ctx.stroke(
                lit, with: .color(Theme.cream.opacity(alpha * (1 + m.glow) * m.opacity)),
                style: StrokeStyle(lineWidth: stroke * (widen + m.glow), lineCap: .round, lineJoin: .round))
        }
        ctx.stroke(lit, with: .color(Theme.cream.opacity(m.opacity)), style: style)

        // A stream playing: the flat line grows level bars.
        if m.flatten > 0.98 {
            let bands = f.bands
            let total = radius * 2 * 0.88
            let slot = total / Double(bands.count)
            let barW = max(2, slot * 0.5)
            let maxH = radius * 0.7
            for (i, b) in bands.enumerated() {
                let h = max(3, (0.12 + b * 0.88) * maxH)
                let x = cx - total / 2 + Double(i) * slot + (slot - barW) / 2
                let rect = CGRect(x: x, y: cy - h, width: barW, height: h * 2)
                ctx.fill(Path(roundedRect: rect, cornerRadius: barW / 2), with: .color(Theme.cream))
            }
        }

        // Thinking: a pulsing core, sized to the ring.
        if phase == .thinking {
            let pr = radius * (0.1 + 0.03 * sin(t * 3))
            ctx.fill(
                Path(ellipseIn: CGRect(x: cx - pr, y: cy - pr, width: pr * 2, height: pr * 2)),
                with: .color(Theme.cream.opacity(0.65)))
        }

        // Listening: a faint inner ring, the phone's "pressed" mark (only while a finger is down).
        if phase == .listening, spent == nil {
            let ir = radius * 0.78
            ctx.stroke(
                Path(ellipseIn: CGRect(x: cx - ir, y: cy - ir, width: ir * 2, height: ir * 2)),
                with: .color(Theme.cream.opacity(0.22)), lineWidth: 1.5)
        }
    }
}

/// Holds the ring's smoothed motion between frames.
@MainActor
final class RingAnimator {
    struct Frame {
        var motion: RingMotion
        var level: Double
        var bands: [Double]
        var stutter: CGPoint = .zero
        /// The ring's rotation, accumulated from its spin.
        var spin: Double = 0
    }

    private var motion = RingMotion.target(for: .connecting)
    private var level = 0.0
    private var last: Double?
    private var lastPhase: TalkPhase?
    private var problemSince: Double?
    private var spin = 0.0

    func frame(phase: TalkPhase, feed: RingFeed, now: Double, still: Bool, reduceMotion: Bool = false) -> Frame {
        let dt = last.map { now - $0 } ?? 0
        last = now
        if phase == .problem, lastPhase != .problem { problemSince = now }
        if phase != .problem { problemSince = nil }
        lastPhase = phase
        var target = RingMotion.target(for: phase)
        if reduceMotion {
            target.noiseAmp = 0
            target.spin = 0
            target.lobeAmp = 0
            target.breathDepth = 0
        }
        if still {
            motion = target
            motion.noiseAmp *= 0.5
            level = 0
        } else {
            motion.approach(target, dt: dt)
            let live = (phase == .listening || phase == .speaking || phase == .live) ? feed.level : 0
            // Fast attack, slower release: the ring jumps with a syllable and settles.
            let k = live > level ? 0.45 : 0.12
            level += (live - level) * k
            spin = (spin + motion.spin * min(dt, 0.1)).truncatingRemainder(dividingBy: 2 * .pi)
        }
        let bands = phase == .playing ? feed.bands : []
        var stutter = CGPoint.zero
        if let since = problemSince, !still, !reduceMotion {
            let s = now - since
            // The phone's stutter, scaled to a ring a third its size.
            let decay = exp(-s * 3)
            if decay > 0.02 {
                stutter = CGPoint(x: sin(s * 38) * 2 * decay, y: cos(s * 31) * 1.5 * decay)
            }
        }
        return Frame(motion: motion, level: level, bands: bands, stutter: stutter, spin: spin)
    }
}
