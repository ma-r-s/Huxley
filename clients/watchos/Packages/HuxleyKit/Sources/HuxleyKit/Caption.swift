import Foundation

/// What Huxley is saying, revealed at the pace you hear it.
///
/// The model's transcript arrives seconds before its voice finishes; showing it whole would
/// give the sentence away. So the caption shows only as many words as the audio played so far
/// could have said, and the view keeps just its last two lines.
public struct Caption: Equatable, Sendable {
    /// About how fast the voices speak (characters per second of audio), measured on
    /// gpt-realtime replies in English and Spanish.
    public static let charsPerSecond = 15.0

    public private(set) var text = ""

    public init() {}

    /// A new reply's transcript (replaces the last one; the server sends whole lines).
    public mutating func set(_ text: String) {
        self.text = text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public mutating func clear() { text = "" }

    /// The words heard after `played` seconds of this reply's audio, whole words only.
    /// `done` (the voice finished) reveals everything.
    public func revealed(played: Double, done: Bool) -> String {
        guard !text.isEmpty else { return "" }
        if done { return text }
        let budget = Int(played * Self.charsPerSecond)
        guard budget < text.count else { return text }
        guard budget > 0 else { return "" }
        let end = text.index(text.startIndex, offsetBy: budget)
        let prefix = text[..<end]
        if text[end].isWhitespace { return prefix.trimmingCharacters(in: .whitespaces) }
        // Mid-word: back up to the end of the last whole word.
        guard let space = prefix.lastIndex(where: \.isWhitespace) else { return "" }
        return prefix[..<space].trimmingCharacters(in: .whitespaces)
    }
}

/// Captions as subtitles: wrapped into lines that fit, and only the newest two on screen.
/// They roll up like Live Captions: when a third line starts, the top one slides away. No
/// ellipsis, and never a lone word on a page of its own.
public enum Subtitles {
    /// Greedy word wrap. `width` measures a string as it will be drawn; a single word wider
    /// than `maxWidth` gets a line of its own (the view shrinks it slightly).
    public static func lines(_ text: String, maxWidth: Double, width: (String) -> Double) -> [String] {
        var lines: [String] = []
        var line = ""
        for word in text.split(whereSeparator: \.isWhitespace) {
            let candidate = line.isEmpty ? String(word) : line + " " + word
            if line.isEmpty || width(candidate) <= maxWidth {
                line = candidate
            } else {
                lines.append(line)
                line = String(word)
            }
        }
        if !line.isEmpty { lines.append(line) }
        return lines
    }

    /// Like `lines`, but two lines are balanced (the split that makes the longer line
    /// shortest), so a status or a closing sentence never ends on a lone word. Not for
    /// rolling captions: their earlier lines must not move as words arrive.
    public static func balanced(_ text: String, maxWidth: Double, width: (String) -> Double) -> [String] {
        let greedy = lines(text, maxWidth: maxWidth, width: width)
        guard greedy.count == 2 else { return greedy }
        let words = text.split(whereSeparator: \.isWhitespace).map(String.init)
        var best = greedy
        var bestWidth = max(width(greedy[0]), width(greedy[1]))
        for cut in 1..<words.count {
            let a = words[..<cut].joined(separator: " ")
            let b = words[cut...].joined(separator: " ")
            let w = max(width(a), width(b))
            if w <= maxWidth, w < bestWidth {
                best = [a, b]
                bestWidth = w
            }
        }
        return best
    }

    /// What stays up once the voice has finished: the most whole sentences from the end
    /// that fit in `maxLines`, or nil when even the last sentence doesn't (the view then tries
    /// a slightly smaller size, then keeps the rolling lines).
    public static func closing(
        _ text: String, maxWidth: Double, maxLines: Int = 2, width: (String) -> Double
    ) -> [String]? {
        var sentences: [String] = []
        var current = ""
        for word in text.split(whereSeparator: \.isWhitespace) {
            current += current.isEmpty ? String(word) : " " + word
            if let last = word.last, ".?!".contains(last) {
                sentences.append(current)
                current = ""
            }
        }
        if !current.isEmpty { sentences.append(current) }
        var best: [String] = []
        var tail = ""
        for sentence in sentences.reversed() {
            tail = tail.isEmpty ? sentence : sentence + " " + tail
            let wrapped = balanced(tail, maxWidth: maxWidth, width: width)
            guard wrapped.count <= maxLines else { break }
            best = wrapped
        }
        return best.isEmpty ? nil : best
    }

    /// The lines on screen now, with their index in the whole reply (the view keys on it, so
    /// a line keeps its identity as it rolls up): the newest `count`.
    public static func rolling(_ lines: [String], count: Int = 2) -> [(index: Int, text: String)] {
        let start = max(0, lines.count - count)
        return lines.indices.dropFirst(start).map { ($0, lines[$0]) }
    }
}
