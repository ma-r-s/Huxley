import Foundation
import Network
import os

/// One WebSocket to the server, on the Network framework (Apple's recommended WebSocket on
/// watchOS; URLSessionWebSocketTask is not). The connection runs on the main queue, so events
/// reach the main actor in the order they happened (open before hello, audio in sequence).
@MainActor
final class Socket {
    enum Event {
        case open
        case text(String)
        /// The socket is gone. `code` is the close frame's code, or 1006 when none came.
        case closed(code: Int, reason: String)
    }

    private let log = Logger(subsystem: "com.marioruiz.huxley", category: "socket")
    private var conn: NWConnection?
    private var closedReported = false
    let id: Int
    var onEvent: ((Event) -> Void)?

    private static var nextId = 1

    init() {
        id = Socket.nextId
        Socket.nextId += 1
    }

    func connect(url: URL, headers: [(String, String)]) {
        let options = NWProtocolWebSocket.Options()
        options.autoReplyPing = true
        options.maximumMessageSize = 1 << 20
        if !headers.isEmpty { options.setAdditionalHeaders(headers) }
        // A blackholed network fails in 8 s instead of the system's TCP timeout.
        let tcp = NWProtocolTCP.Options()
        tcp.connectionTimeout = 8
        let params = NWParameters(tls: url.scheme == "wss" ? NWProtocolTLS.Options() : nil, tcp: tcp)
        params.defaultProtocolStack.applicationProtocols.insert(options, at: 0)
        let conn = NWConnection(to: .url(url), using: params)
        self.conn = conn
        let id = self.id
        let started = Date()
        let log = self.log
        log.notice("socket.connect id=\(id) host=\(url.host ?? "-", privacy: .public)")
        conn.stateUpdateHandler = { [weak self] state in
            let ms = Int(Date().timeIntervalSince(started) * 1000)
            switch state {
            case .ready:
                log.notice("socket.ready id=\(id) ms=\(ms)")
                MainActor.assumeIsolated { self?.onEvent?(.open) }
            case .waiting(let error):
                // No path yet (no network, or watchOS hasn't granted one): fail fast and let the
                // caller retry, rather than hang in "waiting".
                log.notice("socket.waiting id=\(id) ms=\(ms) error=\(String(describing: error), privacy: .public)")
                MainActor.assumeIsolated { self?.finish(code: 1006, reason: "waiting: \(error)") }
            case .failed(let error):
                log.notice("socket.failed id=\(id) ms=\(ms) error=\(String(describing: error), privacy: .public)")
                MainActor.assumeIsolated { self?.finish(code: 1006, reason: "failed: \(error)") }
            case .cancelled:
                MainActor.assumeIsolated { self?.finish(code: 1000, reason: "cancelled") }
            default:
                break
            }
        }
        conn.pathUpdateHandler = { path in
            log.notice("socket.path id=\(id) status=\(String(describing: path.status), privacy: .public)")
        }
        conn.start(queue: .main)
        receive(on: conn)
    }

    func send(_ text: String) {
        guard let conn else { return }
        let meta = NWProtocolWebSocket.Metadata(opcode: .text)
        let ctx = NWConnection.ContentContext(identifier: "text", metadata: [meta])
        let id = self.id
        let log = self.log
        conn.send(
            content: Data(text.utf8), contentContext: ctx, isComplete: true,
            completion: .contentProcessed { error in
                if let error {
                    log.notice("socket.send_failed id=\(id) error=\(String(describing: error), privacy: .public)")
                }
            })
    }

    func close(code: UInt16 = 1000) {
        guard let conn else { return }
        let meta = NWProtocolWebSocket.Metadata(opcode: .close)
        meta.closeCode = code == 1000 ? .protocolCode(.normalClosure) : .privateCode(code)
        let ctx = NWConnection.ContentContext(identifier: "close", metadata: [meta])
        conn.send(content: nil, contentContext: ctx, isComplete: true, completion: .contentProcessed { _ in })
        conn.cancel()
        finish(code: Int(code), reason: "client")
    }

    private func finish(code: Int, reason: String) {
        guard !closedReported else { return }
        closedReported = true
        conn?.stateUpdateHandler = nil
        conn?.cancel()
        conn = nil
        onEvent?(.closed(code: code, reason: reason))
    }

    private nonisolated func receive(on conn: NWConnection) {
        conn.receiveMessage { [weak self] content, context, _, error in
            if let error {
                MainActor.assumeIsolated { self?.finish(code: 1006, reason: "rx: \(error)") }
                return
            }
            if let meta = context?.protocolMetadata(definition: NWProtocolWebSocket.definition)
                as? NWProtocolWebSocket.Metadata
            {
                if meta.opcode == .close {
                    let code: Int
                    switch meta.closeCode {
                    case .protocolCode(let c): code = Int(c.rawValue)
                    case .applicationCode(let c): code = Int(c)
                    case .privateCode(let c): code = Int(c)
                    @unknown default: code = 1005
                    }
                    let reason = content.flatMap { String(data: $0, encoding: .utf8) } ?? ""
                    MainActor.assumeIsolated { self?.finish(code: code, reason: reason) }
                    return
                }
                if meta.opcode == .text, let content, let text = String(data: content, encoding: .utf8) {
                    MainActor.assumeIsolated { self?.onEvent?(.text(text)) }
                }
            }
            self?.receive(on: conn)
        }
    }
}
