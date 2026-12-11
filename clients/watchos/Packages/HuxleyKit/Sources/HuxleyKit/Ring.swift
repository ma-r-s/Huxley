import Foundation

/// The ring's look, ported from the web app's orb (clients/pwa/src/components/Orb.tsx
/// and lib/noise.ts) so the watch and the phone move the same way.

/// 2D gradient value noise with a seeded permutation table (lib/noise.ts), about [-0.7, 0.7].
public struct RingNoise: Sendable {
    private let p: [Int]

    public init(seed: Int) {
        var s = seed * 9301 + 49297
        func rand() -> Double {
            s = (s * 9301 + 49297) % 233280
            return Double(s) / 233280
        }
        var perm = Array(0..<256)
        for i in stride(from: 255, to: 0, by: -1) {
            let j = Int(floor(rand() * Double(i + 1)))
            perm.swapAt(i, j)
        }
        p = (0..<512).map { perm[$0 & 255] }
    }

    public func callAsFunction(_ x: Double, _ y: Double) -> Double {
        let xi = Int(floor(x)) & 255
        let yi = Int(floor(y)) & 255
        let xf = x - floor(x)
        let yf = y - floor(y)
        let u = Self.fade(xf)
        let v = Self.fade(yf)
        let aa = p[p[xi] + yi]
        let ab = p[p[xi] + yi + 1]
        let ba = p[p[xi + 1] + yi]
        let bb = p[p[xi + 1] + yi + 1]
        let x1 = Self.lerp(Self.grad(aa, xf), Self.grad(ba, xf - 1), u)
        let x2 = Self.lerp(Self.grad(ab, xf), Self.grad(bb, xf - 1), u)
        return Self.lerp(x1, x2, v)
    }

    static func fade(_ t: Double) -> Double { t * t * t * (t * (t * 6 - 15) + 10) }
    static func lerp(_ a: Double, _ b: Double, _ t: Double) -> Double { a + t * (b - a) }
    static func grad(_ h: Int, _ x: Double) -> Double { h & 1 == 0 ? x : -x }

    public static let a = RingNoise(seed: 7)
    public static let b = RingNoise(seed: 31)
    public static let c = RingNoise(seed: 53)
}

/// How the ring moves in one phase. Interpolated toward the next phase's values every frame,
/// so a change of state never jumps.
public struct RingMotion: Equatable, Sendable {
    public var breath: Double = 0
    public var breathRate: Double = 1.2
    public var breathDepth: Double = 0
    public var noiseAmp: Double = 0.018
    public var noiseFreq: Double = 0.9
    public var noiseSpeed: Double = 0.3
    /// How much the live level (mic or voice) swells and deforms the ring.
    public var levelGain: Double = 0
    public var lobes: Double = 0
    public var lobeAmp: Double = 0
    public var spin: Double = 0
    public var stroke: Double = 4.0
    public var glow: Double = 0.15
    /// 0 = full ring, 1 = flat line (a stream playing).
    public var flatten: Double = 0
    public var opacity: Double = 1
    public var scale: Double = 1

    public init() {}

    /// The web app's per-state parameters (Orb.tsx `switch (cur)`), scaled for a ~130 pt ring.
    public static func target(for phase: TalkPhase) -> RingMotion {
        var m = RingMotion()
        switch phase {
        case .idle:
            m.breathDepth = 0.012
            m.breathRate = 1.2
            m.noiseAmp = 0.018
            m.noiseFreq = 0.9
            m.noiseSpeed = 0.3
            m.stroke = 4.0
            m.glow = 0.18
        case .listening:
            m.breath = 0.06
            m.breathDepth = 0.015
            m.breathRate = 2.4
            m.noiseAmp = 0.035
            m.noiseFreq = 1.6
            m.noiseSpeed = 0.9
            m.levelGain = 0.3
            m.stroke = 4.6
            m.glow = 0.45
            m.scale = 1.04
        case .thinking:
            m.breathDepth = 0.025
            m.breathRate = 0.7
            m.noiseAmp = 0.025
            m.noiseFreq = 0.7
            m.noiseSpeed = 0.25
            m.lobes = 3
            m.lobeAmp = 0.045
            m.spin = 0.2
            m.stroke = 4.2
            m.glow = 0.25
        case .speaking:
            m.breath = 0.02
            m.breathDepth = 0.01
            m.breathRate = 3.1
            m.noiseAmp = 0.045
            m.noiseFreq = 1.3
            m.noiseSpeed = 1.1
            m.levelGain = 0.4
            m.stroke = 4.6
            m.glow = 0.45
        case .live:
            m.breathDepth = 0.02
            m.breathRate = 0.8
            m.noiseAmp = 0.035
            m.noiseFreq = 1.3
            m.noiseSpeed = 0.9
            m.levelGain = 0.55
            m.stroke = 4.2
            m.glow = 0.3
        case .playing:
            m.noiseAmp = 0
            m.stroke = 4.0
            m.glow = 0.2
            m.flatten = 1
        case .connecting:
            m.breathDepth = 0.02
            m.breathRate = 0.9
            m.noiseAmp = 0.012
            m.noiseSpeed = 0.2
            m.stroke = 3.2
            m.glow = 0.05
            m.opacity = 0.55
            m.scale = 0.92
        case .problem:
            m.breath = -0.02
            m.noiseAmp = 0.05
            m.noiseFreq = 2.2
            m.noiseSpeed = 0.6
            m.stroke = 3.4
            m.glow = 0.05
            m.opacity = 0.7
            m.scale = 0.9
        }
        return m
    }

    /// Moves `self` toward `target` (exponential smoothing; `rate` per second).
    public mutating func approach(_ target: RingMotion, dt: Double, rate: Double = 6) {
        let k = 1 - exp(-rate * max(0, min(dt, 0.1)))
        func mix(_ a: inout Double, _ b: Double) { a += (b - a) * k }
        mix(&breath, target.breath)
        mix(&breathRate, target.breathRate)
        mix(&breathDepth, target.breathDepth)
        mix(&noiseAmp, target.noiseAmp)
        mix(&noiseFreq, target.noiseFreq)
        mix(&noiseSpeed, target.noiseSpeed)
        mix(&levelGain, target.levelGain)
        mix(&lobeAmp, target.lobeAmp)
        mix(&spin, target.spin)
        mix(&stroke, target.stroke)
        mix(&glow, target.glow)
        mix(&opacity, target.opacity)
        mix(&scale, target.scale)
        // The flatten morph runs at a fixed speed (Orb.tsx: 0 to 1 in ~360 ms).
        let step = 2.8 * max(0, min(dt, 0.1))
        if flatten < target.flatten { flatten = min(target.flatten, flatten + step) }
        if flatten > target.flatten { flatten = max(target.flatten, flatten - step) }
        lobes = target.lobes
    }
}

/// The ring's outline at time `t` (seconds), centred on (0, 0) with base radius `radius`.
/// `level` is the live sound level 0...1 (the mic while listening, the voice while speaking).
/// `spinAngle`: the ring's rotation, accumulated by the caller from `spin` over time; nil
/// uses `spin * t`, which jumps when `spin` changes (t is seconds since 2001).
public func ringPoints(
    motion m: RingMotion, t: Double, level: Double, radius: Double, count: Int = 72,
    spinAngle: Double? = nil
) -> [(x: Double, y: Double)] {
    let rotation = spinAngle ?? m.spin * t
    let breath = m.breath + sin(t * m.breathRate) * m.breathDepth
    let r = radius * (1 + breath + level * m.levelGain * 0.25) * m.scale
    let amp = m.noiseAmp + level * m.levelGain * 0.4
    let speed = m.noiseSpeed + level * m.levelGain * 3
    var pts: [(x: Double, y: Double)] = []
    pts.reserveCapacity(count + 1)
    for i in 0...count {
        let ang = Double(i) / Double(count) * 2 * .pi + rotation
        let c = cos(ang)
        let s = sin(ang)
        var n = RingNoise.a(c * m.noiseFreq, t * speed)
        n += RingNoise.b(c * m.noiseFreq * 2.1, s * m.noiseFreq * 2.1 + t * speed * 1.3) * 0.5
        n += RingNoise.c(s * m.noiseFreq * 0.7, t * speed * 0.8) * 0.4
        n /= 1.9
        var audio = 0.0
        if level > 0, m.levelGain > 0 {
            audio = sin(ang * 3 + t * 2) * level * m.levelGain * 0.12
        }
        let lobe = m.lobes > 0 ? sin(ang * m.lobes + t * 1.4) * m.lobeAmp : 0
        let rr = r * (1 + n * amp + audio + lobe)
        pts.append((c * rr, s * rr * (1 - m.flatten)))
    }
    return pts
}
