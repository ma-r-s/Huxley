import Foundation
import Testing

@testable import HuxleyKit

@Suite struct WireTests {
    @Test func decodesTheFrontsHello() {
        let text =
            #"{"type":"hello","protocol":2,"language":"en","conn_id":"ab","current_persona":"chief","available_personas":[],"install_in_progress":null,"session_ready":true,"session_error":null}"#
        #expect(
            ServerMessage.decode(text)
                == .hello(.init(protocolVersion: 2, currentPersona: "chief", sessionReady: true)))
    }

    @Test func decodesAudioAsBytes() {
        let pcm = Data([0, 1, 255, 127])
        #expect(ServerMessage.decode(#"{"type":"audio","data":""# + pcm.base64EncodedString() + #""}"#) == .audio(pcm))
    }

    @Test func decodesFrontMessages() {
        #expect(
            ServerMessage.decode(#"{"type":"front","state":"waking","message":"Waking up your Huxley..."}"#)
                == .front(.init(state: "waking", message: "Waking up your Huxley...")))
    }

    @Test func decodesTheRest() {
        #expect(ServerMessage.decode(#"{"type":"state","value":"CONVERSING"}"#) == .state(.conversing))
        #expect(ServerMessage.decode(#"{"type":"model_speaking","value":true}"#) == .modelSpeaking(true))
        #expect(ServerMessage.decode(#"{"type":"set_volume","level":55}"#) == .setVolume(55))
        #expect(
            ServerMessage.decode(#"{"type":"input_mode","mode":"skill_continuous","reason":"claim_started","claim_id":"c"}"#)
                == .inputMode(skillContinuous: true))
        #expect(
            ServerMessage.decode(#"{"type":"stream_started","stream_id":"s","label":"Radio","preroll_ms":0}"#)
                == .streamStarted(id: "s", label: "Radio"))
        #expect(
            ServerMessage.decode(#"{"type":"transcript","role":"assistant","text":"Hi."}"#)
                == .transcript(role: .assistant, text: "Hi."))
        #expect(ServerMessage.decode(#"{"type":"pong","ts":12,"server_ts":13}"#) == .pong(ts: 12))
        #expect(ServerMessage.decode(#"{"type":"skills_state"}"#) == .other("skills_state"))
        #expect(ServerMessage.decode("not json") == .other("unreadable"))
    }

    @Test func decodesServerEventsWithTheirData() {
        let text =
            #"{"type":"server_event","event":"location.wanted","data":{"id":"q-7","n":12,"f":1.5,"neg":-73.6339,"b":true,"o":{"x":1},"l":[1],"z":null}}"#
        #expect(
            ServerMessage.decode(text)
                == .serverEvent("location.wanted", ["id": "q-7", "n": "12", "f": "1.5", "neg": "-73.6339"]))
        // No data, or data that isn't an object: the event alone.
        #expect(ServerMessage.decode(#"{"type":"server_event","event":"ota.accept"}"#) == .serverEvent("ota.accept", [:]))
        #expect(
            ServerMessage.decode(#"{"type":"server_event","event":"x","data":[1,2]}"#) == .serverEvent("x", [:]))
    }

    @Test func encodesWhatTheFrontForwards() {
        #expect(ClientMessage.pttStart.json == #"{"type":"ptt_start"}"#)
        #expect(ClientMessage.audio(Data([1, 2])).json == #"{"type":"audio","data":"AQI="}"#)
        #expect(ClientMessage.ping(ts: 1234.9).json == #"{"type":"ping","ts":1234}"#)
        let ev = ClientMessage.clientEvent("front.watch", ["a": "1"]).json
        let obj = try? JSONSerialization.jsonObject(with: Data(ev.utf8)) as? [String: Any]
        #expect(obj?["type"] as? String == "client_event")
        #expect(obj?["event"] as? String == "front.watch")
    }

    @Test func reportsTheVolumeAsTheSystemSkillReadsIt() throws {
        let data = try #require(
            try JSONSerialization.jsonObject(with: Data(ClientMessage.volume(40).json.utf8)) as? [String: Any])
        #expect(data["event"] as? String == "system.volume")
        // An integer level, 0-100: the skill refuses anything else.
        #expect((data["data"] as? [String: Any])?["level"] as? Int == 40)
        #expect(ClientMessage.volume(140).json.hasSuffix(#""level":100}}"#))
    }
}

@Suite struct ConversationTests {
    @Test func theirWordsGoBeforeTheReplyTheyArrivedAfter() {
        var c = Conversation()
        c.pressed()
        c.add(.assistant, "It's 21 degrees.")
        c.add(.user, " What's the weather? ")
        c.pressed()
        c.add(.user, "And tomorrow?")
        c.add(.assistant, "Rain.")
        #expect(c.lines.map(\.text) == ["What's the weather?", "It's 21 degrees.", "And tomorrow?", "Rain."])
        #expect(c.lines.map(\.role) == [.user, .assistant, .user, .assistant])
    }

    @Test func whatArrivesWhileTheNextPressIsHeldBelongsToTheOneBefore() {
        var c = Conversation()
        c.pressed()
        c.released()
        c.add(.assistant, "A1")
        c.pressed()  // pressed again before their first words came back
        c.add(.user, "U1")
        c.released()
        c.add(.user, "U2")
        c.add(.assistant, "A2")
        #expect(c.lines.map(\.text) == ["U1", "A1", "U2", "A2"])
        // A reply still being written when they pressed again, then their words.
        var d = Conversation()
        d.pressed()
        d.released()
        d.add(.user, "U1")
        d.pressed()
        d.add(.assistant, "A1")
        d.released()
        d.add(.user, "U2")
        d.add(.assistant, "A2")
        #expect(d.lines.map(\.text) == ["U1", "A1", "U2", "A2"])
    }

    @Test func keepsTheLastLinesAndSkipsEmptyOnes() {
        var c = Conversation(limit: 3)
        c.add(.assistant, "   ")
        for i in 1...5 { c.add(.assistant, "line \(i)") }
        #expect(c.lines.map(\.text) == ["line 3", "line 4", "line 5"])
        #expect(Set(c.lines.map(\.id)).count == 3)
    }
}

@Suite struct PCMTests {
    @Test func roundTripsThroughInt16() {
        let floats: [Float] = [0, 0.5, -0.5, 1, -1, 2]
        let data = floats.withUnsafeBufferPointer { PCM.int16Data(from: $0) }
        #expect(data.count == 12)
        let back = PCM.floats(from: data)
        #expect(abs(back[1] - 0.5) < 0.001)
        #expect(abs(back[2] + 0.5) < 0.001)
        #expect(back[5] > 0.99)  // clamped
    }

    @Test func levelIsZeroForSilenceAndHighForSpeech() {
        #expect(PCM.level(of: [Float](repeating: 0, count: 100)) == 0)
        let loud = (0..<960).map { Float(sin(Double($0) * 0.2) * 0.3) }
        #expect(PCM.level(of: loud) > 0.6)
    }

    @Test func framerCutsWholeFramesAndPadsTheTail() {
        var f = Framer(size: 4)
        #expect(f.push([1, 2, 3]).isEmpty)
        #expect(f.push([4, 5]) == [[1, 2, 3, 4]])
        #expect(f.flush() == [5, 0, 0, 0])
        #expect(f.flush() == nil)
    }
}

@Suite struct SubtitleTests {
    let mono: (String) -> Double = { Double($0.count) }

    @Test func wrapsWordsToTheWidth() {
        let lines = Subtitles.lines("It is twenty one degrees and sunny", maxWidth: 12, width: mono)
        #expect(lines == ["It is twenty", "one degrees", "and sunny"])
    }

    @Test func aLongWordGetsItsOwnLine() {
        #expect(Subtitles.lines("a supercalifragilistic b", maxWidth: 6, width: mono) == ["a", "supercalifragilistic", "b"])
    }

    @Test func endsOnWholeSentences() {
        let joke = "Okay, here's a quick one: Why did the scarecrow win an award? Because he was outstanding in his field."
        #expect(
            Subtitles.closing(joke, maxWidth: 26, width: mono) == ["Because he was", "outstanding in his field."])
        // Short replies keep every sentence.
        #expect(Subtitles.closing("It's 5:59. Sunny.", maxWidth: 26, width: mono) == ["It's 5:59. Sunny."])
        // One sentence longer than two lines: its last two lines.
        #expect(Subtitles.closing("one two three four five six", maxWidth: 9, width: mono) == nil)
    }

    @Test func rollsUpTheNewestTwoLines() {
        #expect(Subtitles.rolling([]).isEmpty)
        #expect(Subtitles.rolling(["one"]).map(\.text) == ["one"])
        #expect(Subtitles.rolling(["one", "two"]).map(\.text) == ["one", "two"])
        // A third line pushes the first off the top; indices stay the line's own.
        let three = Subtitles.rolling(["one", "two", "three"])
        #expect(three.map(\.text) == ["two", "three"])
        #expect(three.map(\.index) == [1, 2])
    }

    @Test func balancesTwoLinesSoNoWordIsLeftAlone() {
        #expect(
            Subtitles.balanced("Signed out. Needs a new link", maxWidth: 23, width: mono)
                == ["Signed out.", "Needs a new link"])
        #expect(Subtitles.balanced("Out of time today", maxWidth: 23, width: mono) == ["Out of time today"])
    }

    @Test func closingIsNilWhenNoSentenceFits() {
        #expect(Subtitles.closing("one two three four five six", maxWidth: 9, width: mono) == nil)
    }
}

@Suite struct CaptionTests {
    @Test func revealsWholeWordsAtSpeakingPace() {
        var c = Caption()
        c.set("It is twenty one degrees and sunny in the city today.")
        #expect(c.revealed(played: 0, done: false) == "")
        // 0.5 s = 7 characters: "It is t" -> "It is"
        #expect(c.revealed(played: 0.5, done: false) == "It is")
        #expect(c.revealed(played: 10, done: false) == c.text)
        #expect(c.revealed(played: 1, done: true) == c.text)
    }
}

@Suite struct RingTests {
    @Test func noiseIsDeterministicAndBounded() {
        let n = RingNoise(seed: 7)
        #expect(n(0.3, 1.7) == RingNoise(seed: 7)(0.3, 1.7))
        for i in 0..<200 {
            let v = n(Double(i) * 0.37, Double(i) * 0.11)
            #expect(abs(v) <= 1)
        }
    }

    @Test func idleRingStaysNearItsRadius() {
        let pts = ringPoints(motion: .target(for: .idle), t: 3.2, level: 0, radius: 50)
        #expect(pts.count == 73)
        for p in pts {
            let r = (p.x * p.x + p.y * p.y).squareRoot()
            #expect(r > 45 && r < 55)
        }
    }

    @Test func playingFlattensTheRing() {
        var m = RingMotion.target(for: .idle)
        for _ in 0..<40 { m.approach(.target(for: .playing), dt: 0.05) }
        #expect(m.flatten == 1)
        let pts = ringPoints(motion: m, t: 1, level: 0.5, radius: 50)
        #expect(pts.allSatisfy { abs($0.y) < 0.0001 })
    }

    @Test func everyPhaseHasAMotion() {
        for phase in TalkPhase.allCases {
            let m = RingMotion.target(for: phase)
            #expect(m.stroke > 0)
        }
    }
}

@Suite struct PacerTests {
    @Test func aBurstGoesAtOnceThenItWaitsAtThePacedRate() {
        var p = AudioPacer()
        // 9.5 s of 40 ms frames go at once.
        for _ in 0..<237 { #expect(p.wait(for: 0.04, now: 0) == 0) }
        let wait = p.wait(for: 0.04, now: 0)
        #expect(wait > 0 && wait <= 0.04 / AudioPacer.rate)
        // After the wait, it goes.
        #expect(p.wait(for: 0.04, now: wait) == 0)
    }

    @Test func liveSpeechNeverWaits() {
        var p = AudioPacer()
        for i in 0..<2000 { #expect(p.wait(for: 0.04, now: Double(i) * 0.04) == 0) }
    }
}
