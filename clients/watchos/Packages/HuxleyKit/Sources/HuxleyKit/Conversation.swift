import Foundation

/// What was said since the app opened, for reading back what you missed: oldest first,
/// the last `limit` lines, in memory only.
public struct Conversation: Equatable, Sendable {
    public struct Line: Equatable, Sendable, Identifiable {
        public let id: Int
        public let role: ServerMessage.Role
        public let text: String
        let press: Int
    }

    public private(set) var lines: [Line] = []
    public let limit: Int
    private var nextId = 0
    private var press = 0
    /// A press not yet sent: nothing said can be about it yet.
    private var holding = false

    public init(limit: Int = 24) { self.limit = limit }

    /// A new press (its `ptt_start`): what's said once it's sent belongs to it.
    public mutating func pressed() {
        press += 1
        holding = true
    }

    /// The press was sent (`ptt_stop`), or dropped with its socket.
    public mutating func released() { holding = false }

    /// One whole transcript line. The person's words come from transcription, often after
    /// the reply has begun: they go before that press's replies. Anything heard while the
    /// next press is still held belongs to the one before it (its words, or its reply, can
    /// arrive late; the held press's can't have arrived yet).
    public mutating func add(_ role: ServerMessage.Role, _ text: String) {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        let owner = holding ? press - 1 : press
        let line = Line(id: nextId, role: role, text: text, press: owner)
        nextId += 1
        if role == .user, let i = lines.firstIndex(where: { $0.press == owner && $0.role == .assistant }) {
            lines.insert(line, at: i)
        } else {
            lines.append(line)
        }
        if lines.count > limit { lines.removeFirst(lines.count - limit) }
    }
}
