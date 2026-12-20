import Foundation

/// The Huxley WebSocket protocol as the watch speaks it (docs/protocol.md).
/// Only what a talk-only client needs; unknown types decode to `.other`.
public enum Wire {
    public static let expectedProtocol = 2
}

/// A message from the server. Text frames are JSON with a `type`.
public enum ServerMessage: Equatable, Sendable {
    case hello(Hello)
    /// Base64 PCM16 24 kHz mono (a PCM connection only; an Opus one gets binary frames).
    case audio(Data)
    case audioClear
    case state(SessionState)
    case status(String)
    case transcript(role: Role, text: String)
    case modelSpeaking(Bool)
    case setVolume(Int)
    case inputMode(skillContinuous: Bool)
    case claimStarted(title: String?)
    case claimEnded
    case streamStarted(id: String, label: String?)
    case streamEnded(id: String)
    case pong(ts: Double)
    /// A skill's event (`ctx.emit_server_event`) and its data: string values as they are,
    /// numbers as strings, anything else (booleans, objects, lists, null) dropped.
    case serverEvent(String, [String: String])
    /// huxley-front's own word about the person's Huxley (waking, signed out, over quota).
    case front(FrontMessage)
    case other(String)

    public enum Role: String, Sendable { case user, assistant }

    public struct Hello: Equatable, Sendable {
        public var protocolVersion: Int
        public var currentPersona: String?
        public var sessionReady: Bool
        public var sessionError: String?
        /// Set when the server agreed to Opus (`?audio=opus`).
        public var opus: OpusParams?

        public init(
            protocolVersion: Int, currentPersona: String? = nil, sessionReady: Bool = true,
            sessionError: String? = nil, opus: OpusParams? = nil
        ) {
            self.protocolVersion = protocolVersion
            self.currentPersona = currentPersona
            self.sessionReady = sessionReady
            self.sessionError = sessionError
            self.opus = opus
        }
    }

    public struct OpusParams: Equatable, Sendable {
        public var sampleRate: Int
        public var channels: Int
        public var frameDurationMs: Int
    }

    public enum SessionState: String, Sendable {
        case idle = "IDLE"
        case connecting = "CONNECTING"
        case conversing = "CONVERSING"
    }

    /// Decodes one text frame. Never throws: anything unreadable is `.other`.
    public static func decode(_ text: String) -> ServerMessage {
        guard let data = text.data(using: .utf8),
            let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
            let type = obj["type"] as? String
        else { return .other("unreadable") }
        switch type {
        case "hello":
            var opus: OpusParams?
            if let p = obj["audio_params"] as? [String: Any], p["format"] as? String == "opus" {
                opus = OpusParams(
                    sampleRate: p["sample_rate"] as? Int ?? 24000,
                    channels: p["channels"] as? Int ?? 1,
                    frameDurationMs: p["frame_duration"] as? Int ?? 60)
            }
            return .hello(
                Hello(
                    protocolVersion: obj["protocol"] as? Int ?? 0,
                    currentPersona: obj["current_persona"] as? String,
                    sessionReady: obj["session_ready"] as? Bool ?? true,
                    sessionError: obj["session_error"] as? String,
                    opus: opus))
        case "audio":
            guard let b64 = obj["data"] as? String, let pcm = Data(base64Encoded: b64) else {
                return .other("audio_bad")
            }
            return .audio(pcm)
        case "audio_clear":
            return .audioClear
        case "state":
            guard let raw = obj["value"] as? String, let s = SessionState(rawValue: raw) else {
                return .other("state_bad")
            }
            return .state(s)
        case "status":
            return .status(obj["message"] as? String ?? "")
        case "transcript":
            let role = Role(rawValue: obj["role"] as? String ?? "") ?? .assistant
            return .transcript(role: role, text: obj["text"] as? String ?? "")
        case "model_speaking":
            return .modelSpeaking(obj["value"] as? Bool ?? false)
        case "set_volume":
            return .setVolume((obj["level"] as? NSNumber)?.intValue ?? 100)
        case "input_mode":
            return .inputMode(skillContinuous: obj["mode"] as? String == "skill_continuous")
        case "claim_started":
            return .claimStarted(title: obj["title"] as? String)
        case "claim_ended":
            return .claimEnded
        case "stream_started":
            return .streamStarted(
                id: obj["stream_id"] as? String ?? "", label: obj["label"] as? String)
        case "stream_ended":
            return .streamEnded(id: obj["stream_id"] as? String ?? "")
        case "pong":
            return .pong(ts: (obj["ts"] as? NSNumber)?.doubleValue ?? 0)
        case "front":
            return .front(FrontMessage(state: obj["state"] as? String ?? "", message: obj["message"] as? String))
        case "server_event":
            return .serverEvent(obj["event"] as? String ?? "", strings(obj["data"]))
        default:
            return .other(type)
        }
    }

    /// An event's data as strings: strings kept, numbers written out, the rest dropped.
    static func strings(_ raw: Any?) -> [String: String] {
        guard let dict = raw as? [String: Any] else { return [:] }
        var out: [String: String] = [:]
        for (key, value) in dict {
            if let text = value as? String {
                out[key] = text
            } else if let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() {
                // JSON true/false also arrive as NSNumber: they are not numbers here.
                out[key] = number.stringValue
            }
        }
        return out
    }
}

/// A message to the server.
public enum ClientMessage: Sendable {
    case pttStart
    case pttStop
    case wakeWord
    /// PCM16 LE 24 kHz mono, sent as base64 JSON (the PCM form every server accepts).
    case audio(Data)
    case ping(ts: Double)
    case clientEvent(String, [String: String])
    /// The device's volume, 0-100: the system skill steps "louder" from it.
    case volume(Int)

    public var json: String {
        switch self {
        case .pttStart: return #"{"type":"ptt_start"}"#
        case .pttStop: return #"{"type":"ptt_stop"}"#
        case .wakeWord: return #"{"type":"wake_word"}"#
        case .audio(let pcm):
            return #"{"type":"audio","data":""# + pcm.base64EncodedString() + #""}"#
        case .ping(let ts):
            return #"{"type":"ping","ts":"# + String(Int64(ts)) + "}"
        case .volume(let level):
            let clamped = max(0, min(100, level))
            return #"{"type":"client_event","event":"system.volume","data":{"level":"# + String(clamped) + "}}"
        case .clientEvent(let name, let data):
            let payload: [String: Any] = ["type": "client_event", "event": name, "data": data]
            let bytes = (try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])) ?? Data()
            return String(decoding: bytes, as: UTF8.self)
        }
    }
}
