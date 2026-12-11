import Foundation

/// Audio as the wire carries it: PCM16, little-endian, 24 kHz, mono.
public enum PCM {
    public static let sampleRate = 24_000
    /// Mic audio goes out in 40 ms frames (960 samples): small enough that the first word
    /// leaves quickly, large enough to stay far under the front's message rate limit.
    public static let frameSamples = 960

    /// Float samples (-1...1) to PCM16 LE bytes, clamped.
    public static func int16Data(from floats: UnsafeBufferPointer<Float>) -> Data {
        var data = Data(count: floats.count * 2)
        data.withUnsafeMutableBytes { raw in
            let out = raw.bindMemory(to: Int16.self)
            for i in 0..<floats.count {
                let v = max(-1, min(1, floats[i]))
                out[i] = Int16(v * 32767).littleEndian
            }
        }
        return data
    }

    /// PCM16 LE bytes to float samples. A trailing odd byte is ignored.
    public static func floats(from data: Data) -> [Float] {
        let n = data.count / 2
        var out = [Float](repeating: 0, count: n)
        data.withUnsafeBytes { raw in
            for i in 0..<n {
                let lo = UInt16(raw[2 * i])
                let hi = UInt16(raw[2 * i + 1])
                out[i] = Float(Int16(bitPattern: lo | hi << 8)) / 32768
            }
        }
        return out
    }

    /// Root mean square of float samples, mapped to a 0...1 level that reads well on the ring
    /// (speech sits around 0.3 to 0.8).
    public static func level<C: Collection>(of samples: C) -> Double where C.Element == Float {
        guard !samples.isEmpty else { return 0 }
        var sum: Float = 0
        for s in samples { sum += s * s }
        let rms = sqrt(Double(sum) / Double(samples.count))
        guard rms > 0 else { return 0 }
        // -50 dBFS -> 0, -10 dBFS -> 1.
        let db = 20 * log10(rms)
        return max(0, min(1, (db + 50) / 40))
    }
}

/// Cuts a stream of samples into fixed-size frames, keeping the remainder for the next push.
public struct Framer: Sendable {
    public let size: Int
    private var pending: [Float] = []

    public init(size: Int = PCM.frameSamples) { self.size = size }

    public mutating func push(_ samples: [Float]) -> [[Float]] {
        pending.append(contentsOf: samples)
        var frames: [[Float]] = []
        while pending.count >= size {
            frames.append(Array(pending.prefix(size)))
            pending.removeFirst(size)
        }
        return frames
    }

    /// What's left, zero-padded to a whole frame (the press ended). Empty if nothing is left.
    public mutating func flush() -> [Float]? {
        guard !pending.isEmpty else { return nil }
        let out = pending + [Float](repeating: 0, count: size - pending.count)
        pending.removeAll()
        return out
    }

    public mutating func reset() { pending.removeAll() }
}

/// huxley-front meters each socket's audio (2 s of speech a second, 10 s at once) and drops
/// what goes past it. A long backlog sent in one go would lose its middle, so the app spends
/// from the same bucket and waits when it is empty.
public struct AudioPacer: Sendable {
    /// Below the front's 2 s a second, so its bucket builds a reserve while a backlog drains
    /// and a network stall that delivers frames in a clump doesn't overrun it.
    public static let rate = 1.6
    /// Half a second under the front's 10: frames can arrive closer together than they left.
    public static let burst = 9.5
    private var tokens = burst
    private var at: Double?

    public init() {}

    /// 0 if `seconds` of audio may go now (and spends it), else how long to wait first.
    public mutating func wait(for seconds: Double, now: Double) -> Double {
        if let at { tokens = min(Self.burst, tokens + (now - at) * Self.rate) }
        at = now
        guard tokens < seconds else {
            tokens -= seconds
            return 0
        }
        return (seconds - tokens) / Self.rate
    }
}
