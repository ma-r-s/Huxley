#if DEBUG
    import AVFoundation
    import Foundation
    import Network
    import os

    /// A one-shot measurement of what this watch allows (`-probe 1`): plain HTTPS,
    /// a WebSocket with and without an active audio session (TN3135), how long the
    /// socket's path survives, and Apple's Opus codec. Results go to the log.
    @MainActor
    final class Probe {
        private let log = Logger(subsystem: "com.marioruiz.huxley", category: "probe")
        private let start = Date()
        private let local: URL
        private let reactivate: Bool
        private let holdSeconds: Double

        init(local: URL, reactivate: Bool, holdSeconds: Double) {
            self.local = local
            self.reactivate = reactivate
            self.holdSeconds = holdSeconds
        }

        private func say(_ s: String) { Probe.sayNow(start, s) }

        nonisolated static func sayNow(_ start: Date, _ s: String) {
            let t = String(format: "%6.2f", Date().timeIntervalSince(start))
            Logger(subsystem: "com.marioruiz.huxley", category: "probe")
                .notice("[probe \(t, privacy: .public)] \(s, privacy: .public)")
        }

        func run() async {
            say("begin local=\(local.absoluteString) reactivate=\(reactivate) hold=\(holdSeconds)")
            await http()
            await ws(label: "ws-noaudio", url: local, seconds: 8)
            await activate(label: "activate-1")
            await ws(label: "ws-audio", url: local, seconds: holdSeconds)
            await urlSessionWS()
            opus()
            var front = URLComponents(string: "wss://try.ma-r-s.com/ws")!
            front.queryItems = [URLQueryItem(name: "persona", value: "chief")]
            await ws(
                label: "ws-front-nocookie", url: front.url!, seconds: 6,
                headers: [("Origin", "https://try.ma-r-s.com")])
            say("end")
        }

        private func http() async {
            let url = URL(string: "https://try.ma-r-s.com/api/health")!
            let t0 = Date()
            do {
                let (data, resp) = try await URLSession.shared.data(from: url)
                let code = (resp as? HTTPURLResponse)?.statusCode ?? -1
                say(
                    "http status=\(code) bytes=\(data.count) ms=\(Int(Date().timeIntervalSince(t0) * 1000))"
                )
            } catch {
                say("http error=\(error.localizedDescription)")
            }
        }

        private func activate(label: String) async {
            let session = AVAudioSession.sharedInstance()
            do {
                try session.setCategory(.playAndRecord, mode: .default, policy: .default, options: [])
            } catch {
                say("\(label) setCategory error=\(error.localizedDescription)")
            }
            let t0 = Date()
            let ok: Bool = await withCheckedContinuation { cont in
                session.activate(options: []) { ok, error in
                    if let error { self.log.notice("[probe] activate error \(error.localizedDescription, privacy: .public)") }
                    cont.resume(returning: ok)
                }
            }
            say(
                "\(label) ok=\(ok) ms=\(Int(Date().timeIntervalSince(t0) * 1000)) route=\(session.currentRoute.outputs.map { $0.portType.rawValue }.joined(separator: ","))"
            )
        }

        private func ws(
            label: String, url: URL, seconds: Double, headers: [(String, String)] = []
        ) async {
            let options = NWProtocolWebSocket.Options()
            options.autoReplyPing = true
            if !headers.isEmpty { options.setAdditionalHeaders(headers) }
            let params: NWParameters = url.scheme == "wss" ? .tls : .tcp
            params.defaultProtocolStack.applicationProtocols.insert(options, at: 0)
            let conn = NWConnection(to: .url(url), using: params)
            let queue = DispatchQueue(label: "probe.ws")
            let t0 = Date()
            let start = self.start
            let say: @Sendable (String) -> Void = { s in Probe.sayNow(start, s) }
            let ms: @Sendable () -> Int = { Int(Date().timeIntervalSince(t0) * 1000) }
            conn.stateUpdateHandler = { state in say("\(label) state=\(String(describing: state)) ms=\(ms())") }
            conn.pathUpdateHandler = { path in say("\(label) path=\(String(describing: path.status)) ms=\(ms())") }
            conn.viabilityUpdateHandler = { viable in say("\(label) viable=\(viable) ms=\(ms())") }
            @Sendable func receive() {
                conn.receiveMessage { content, context, _, error in
                    if let error {
                        say("\(label) rx error=\(error) ms=\(ms())")
                        return
                    }
                    var kind = "?"
                    if let meta = context?.protocolMetadata(definition: NWProtocolWebSocket.definition)
                        as? NWProtocolWebSocket.Metadata
                    {
                        kind = "\(meta.opcode)"
                        if meta.opcode == .close {
                            say("\(label) close code=\(String(describing: meta.closeCode)) ms=\(ms())")
                            return
                        }
                    }
                    let text = content.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                    let type = text.split(separator: "\"").dropFirst(3).first.map(String.init) ?? ""
                    say("\(label) rx \(kind) type=\(type) bytes=\(content?.count ?? 0) ms=\(ms())")
                    receive()
                }
            }
            conn.start(queue: queue)
            receive()
            var next = 5.0
            var nextActivate = 25.0
            while Date().timeIntervalSince(t0) < seconds {
                try? await Task.sleep(for: .milliseconds(500))
                let el = Date().timeIntervalSince(t0)
                if el >= next {
                    next += 5
                    let ping = ClientPing.json(ts: Date().timeIntervalSince1970 * 1000)
                    let meta = NWProtocolWebSocket.Metadata(opcode: .text)
                    let ctx = NWConnection.ContentContext(identifier: "t", metadata: [meta])
                    conn.send(
                        content: ping.data(using: .utf8), contentContext: ctx, isComplete: true,
                        completion: .contentProcessed { error in
                            if let error {
                                say("\(label) tx error=\(error) ms=\(ms())")
                            }
                        })
                }
                if reactivate && el >= nextActivate {
                    nextActivate += 25
                    await activate(label: "\(label) re-activate")
                }
            }
            say("\(label) done after \(ms()) ms, cancelling")
            conn.cancel()
        }

        private func urlSessionWS() async {
            let task = URLSession.shared.webSocketTask(with: local)
            task.resume()
            let t0 = Date()
            do {
                let msg = try await task.receive()
                switch msg {
                case .string(let s): say("urlsession-ws rx text \(s.prefix(40)) ms=\(Int(Date().timeIntervalSince(t0) * 1000))")
                case .data(let d): say("urlsession-ws rx data \(d.count)")
                @unknown default: say("urlsession-ws rx unknown")
                }
            } catch {
                say("urlsession-ws error=\(error.localizedDescription)")
            }
            task.cancel(with: .normalClosure, reason: nil)
        }

        private func opus() {
            let pcmFormat = AVAudioFormat(
                commonFormat: .pcmFormatInt16, sampleRate: 24000, channels: 1, interleaved: true)!
            var desc = AudioStreamBasicDescription(
                mSampleRate: 24000, mFormatID: kAudioFormatOpus, mFormatFlags: 0, mBytesPerPacket: 0,
                mFramesPerPacket: 1440, mBytesPerFrame: 0, mChannelsPerFrame: 1, mBitsPerChannel: 0,
                mReserved: 0)
            guard let opusFormat = AVAudioFormat(streamDescription: &desc) else {
                say("opus format nil")
                return
            }
            guard let enc = AVAudioConverter(from: pcmFormat, to: opusFormat) else {
                say("opus encoder nil")
                return
            }
            enc.bitRate = 32000
            let frames: AVAudioFrameCount = 24000
            let buf = AVAudioPCMBuffer(pcmFormat: pcmFormat, frameCapacity: frames)!
            buf.frameLength = frames
            let p = buf.int16ChannelData![0]
            for i in 0..<Int(frames) { p[i] = Int16(sin(Double(i) * 2 * .pi * 440 / 24000) * 8000) }
            var fed = false
            var packets: [Data] = []
            while true {
                let out = AVAudioCompressedBuffer(format: opusFormat, packetCapacity: 8, maximumPacketSize: 1500)
                var err: NSError?
                let status = enc.convert(to: out, error: &err) { _, outStatus in
                    if fed {
                        outStatus.pointee = .endOfStream
                        return nil
                    }
                    fed = true
                    outStatus.pointee = .haveData
                    return buf
                }
                if let descs = out.packetDescriptions {
                    for i in 0..<Int(out.packetCount) {
                        let d = descs[i]
                        packets.append(Data(bytes: out.data + Int(d.mStartOffset), count: Int(d.mDataByteSize)))
                    }
                }
                if status != .haveData { if let err { say("opus encode err=\(err)") }; break }
            }
            say("opus encoded packets=\(packets.count) bytes=\(packets.reduce(0) { $0 + $1.count })")
            // Decode them back.
            guard let dec = AVAudioConverter(from: opusFormat, to: pcmFormat) else {
                say("opus decoder nil")
                return
            }
            var decoded = 0
            for pkt in packets {
                let inBuf = AVAudioCompressedBuffer(format: opusFormat, packetCapacity: 1, maximumPacketSize: pkt.count)
                pkt.withUnsafeBytes { raw in inBuf.data.copyMemory(from: raw.baseAddress!, byteCount: pkt.count) }
                inBuf.byteLength = UInt32(pkt.count)
                inBuf.packetCount = 1
                inBuf.packetDescriptions![0] = AudioStreamPacketDescription(
                    mStartOffset: 0, mVariableFramesInPacket: 0, mDataByteSize: UInt32(pkt.count))
                let outBuf = AVAudioPCMBuffer(pcmFormat: pcmFormat, frameCapacity: 2880)!
                var given = false
                var err: NSError?
                _ = dec.convert(to: outBuf, error: &err) { _, st in
                    if given {
                        st.pointee = .noDataNow
                        return nil
                    }
                    given = true
                    st.pointee = .haveData
                    return inBuf
                }
                if let err { say("opus decode err=\(err)"); break }
                decoded += Int(outBuf.frameLength)
            }
            say("opus decoded frames=\(decoded)")
        }
    }

    private enum ClientPing {
        static func json(ts: Double) -> String { #"{"type":"ping","ts":"# + String(Int64(ts)) + "}" }
    }
#endif

#if DEBUG
    import SwiftUI
    import WidgetKit

    /// `-demo widgets`: the complication marks at real sizes, for a screenshot.
    struct MarkGallery: View {
        var body: some View {
            VStack(spacing: 14) {
                HStack(spacing: 14) {
                    MarkCircle(fullColor: true).frame(width: 50, height: 50)
                    MarkCircle(fullColor: false).frame(width: 50, height: 50)
                    // Light: the face's own dark well behind it.
                    MarkLetter(size: 38, coral: true).frame(width: 50, height: 50)
                        .background(Color(white: 0.11), in: Circle())
                }
                MarkLetter(size: 30)
                MarkRow()
                    .padding(10)
                    .frame(maxWidth: 176)
                    .frame(height: 66)
                    .background(
                        LinearGradient(colors: [Theme.coral, Theme.coralEdge], startPoint: .top, endPoint: .bottom),
                        in: RoundedRectangle(cornerRadius: 16))
            }
            .padding(.horizontal, 4)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.black)
        }
    }
#endif
