/// What the watch shows: one of these at a time (the ring's mood and the one word under it).
public enum TalkPhase: String, Equatable, Sendable, CaseIterable {
    /// No socket yet, or getting one back.
    case connecting
    /// Connected, nothing happening: hold to talk.
    case idle
    /// The user is holding: the mic is live.
    case listening
    /// Released; waiting for Huxley's first sound.
    case thinking
    /// Huxley's voice is playing.
    case speaking
    /// A long-form stream (audiobook, radio) is playing.
    case playing
    /// A skill owns the mic (a call): both voices flow.
    case live
    /// Something stops us: signed out, no access, out of allowance, no mic. Shown until it clears.
    case problem
}
