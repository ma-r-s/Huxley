import Foundation
import Security
import os

/// Where the watch talks to, from Info.plist (set by Config/*.xcconfig) or, in debug builds,
/// the `-server` launch argument.
///
/// - `try.ma-r-s.com`: huxley-front. Sign-in cookie + the front's Origin, `wss://host/ws`.
/// - `dev:192.168.1.5:8765`: a Huxley server directly (`ws://`), no sign-in (dev only).
struct ServerConfig: Equatable {
    var host: String
    var direct: Bool
    var invite: String?

    var origin: String { "https://\(host)" }

    static func load() -> ServerConfig {
        var raw = Bundle.main.object(forInfoDictionaryKey: "HuxleyServer") as? String ?? ""
        var invite = Bundle.main.object(forInfoDictionaryKey: "HuxleyInvite") as? String
        #if DEBUG
            if let arg = UserDefaults.standard.string(forKey: "server") { raw = arg }
            if let arg = UserDefaults.standard.string(forKey: "invite") { invite = arg }
        #endif
        if raw.isEmpty { raw = "try.ma-r-s.com" }
        if invite?.isEmpty == true { invite = nil }
        if raw.hasPrefix("dev:") {
            return ServerConfig(host: String(raw.dropFirst(4)), direct: true, invite: nil)
        }
        return ServerConfig(host: raw, direct: false, invite: invite)
    }

    /// No persona: the front picks the person's own, the same on all their devices.
    func socketURL() -> URL {
        var c = URLComponents()
        c.scheme = direct ? "ws" : "wss"
        let parts = host.split(separator: ":")
        c.host = String(parts[0])
        if parts.count > 1 { c.port = Int(parts[1]) }
        c.path = direct ? "/" : "/ws"
        return c.url!
    }
}

/// The person as the front knows them (`GET /api/me`).
struct Me: Equatable, Sendable {
    struct Persona: Equatable, Sendable, Identifiable {
        var name: String
        var label: String
        var id: String { name }
    }

    var name: String
    var personas: [Persona]
    /// Theirs, chosen on the phone.
    var persona: String?
    /// Their time zone, nil until a device sends one (TimeZoneSync).
    var timezone: String? = nil
}

/// huxley-front's HTTP side: spend an invite once, then keep the sign-in fresh.
/// The cookie is managed by hand (never the shared cookie store) and kept in the Keychain.
struct Front: Sendable {
    enum Failure: Error, Equatable {
        case signedOut(String)
        case unreachable
    }

    let config: ServerConfig
    private let log = Logger(subsystem: "com.marioruiz.huxley", category: "front")

    init(config: ServerConfig) { self.config = config }

    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpCookieStorage = nil
        c.httpShouldSetCookies = false
        c.timeoutIntervalForRequest = 8
        c.waitsForConnectivity = false
        return URLSession(configuration: c, delegate: NoRedirects(), delegateQueue: nil)
    }()

    /// The sign-in, from the Keychain or by spending the build's invite.
    func session() async throws -> String {
        if let saved = Keychain.read() { return saved }
        guard let invite = config.invite else { throw Failure.signedOut("No sign-in") }
        return try await join(invite: invite)
    }

    /// `POST /join/{token}`: answers 303 with the `hx_session` cookie (one use of the link).
    func join(invite: String) async throws -> String {
        var req = URLRequest(url: URL(string: "\(config.origin)/join/\(invite)")!)
        req.httpMethod = "POST"
        req.setValue(config.origin, forHTTPHeaderField: "Origin")
        req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        let tz = TimeZone.current.identifier.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
        req.httpBody = Data("tz=\(tz)".utf8)
        let (_, resp) = try await call(req)
        guard let token = Self.cookie(in: resp) else {
            // 400: the link is for someone who hasn't joined yet (the front wants a name; join
            // on the phone first). Otherwise used up, expired or revoked.
            let why = resp.statusCode == 400 ? "join on the phone first" : "link used up"
            log.error("front.join.refused status=\(resp.statusCode) why=\(why, privacy: .public)")
            throw Failure.signedOut(why)
        }
        Keychain.save(token)
        log.notice("front.join.ok")
        return token
    }

    /// `GET /api/me`: who we are, and the only call that slides the 180-day sign-in.
    func me(session: String) async throws -> Me {
        var req = URLRequest(url: URL(string: "\(config.origin)/api/me")!)
        req.setValue("hx_session=\(session)", forHTTPHeaderField: "Cookie")
        let (data, resp) = try await call(req)
        if resp.statusCode == 401 {
            Keychain.delete()
            log.notice("front.me.signed_out")
            throw Failure.signedOut("Signed out")
        }
        guard resp.statusCode == 200,
            let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { throw Failure.unreachable }
        if let fresh = Self.cookie(in: resp), fresh != session { Keychain.save(fresh) }
        let person = obj["person"] as? [String: Any]
        let personas = (obj["personas"] as? [[String: Any]] ?? []).compactMap { p -> Me.Persona? in
            guard let name = p["name"] as? String else { return nil }
            return Me.Persona(name: name, label: p["label"] as? String ?? name.capitalized)
        }
        return Me(
            name: person?["name"] as? String ?? "",
            personas: personas,
            persona: obj["persona"] as? String ?? obj["default_persona"] as? String,
            timezone: obj["timezone"] as? String)
    }

    /// `POST /api/me/timezone`: the watch's zone, while the front has none. Their Huxley
    /// restarts with it (the socket reconnects on its own). Never throws.
    func setTimezone(_ zone: String, session: String) async -> Bool {
        var req = URLRequest(url: URL(string: "\(config.origin)/api/me/timezone")!)
        req.httpMethod = "POST"
        req.setValue("hx_session=\(session)", forHTTPHeaderField: "Cookie")
        req.setValue(config.origin, forHTTPHeaderField: "Origin")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["timezone": zone])
        do {
            let (_, resp) = try await call(req)
            log.notice("front.timezone status=\(resp.statusCode)")
            return resp.statusCode == 200
        } catch {
            log.notice("front.timezone.unreachable")
            return false
        }
    }

    private func call(_ req: URLRequest) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, resp) = try await Self.session.data(for: req)
            guard let http = resp as? HTTPURLResponse else { throw Failure.unreachable }
            return (data, http)
        } catch let f as Failure {
            throw f
        } catch {
            log.notice("front.http_failed \(error.localizedDescription, privacy: .public)")
            throw Failure.unreachable
        }
    }

    private static func cookie(in resp: HTTPURLResponse) -> String? {
        guard let url = resp.url else { return nil }
        let fields = resp.allHeaderFields.reduce(into: [String: String]()) { out, kv in
            if let k = kv.key as? String, let v = kv.value as? String { out[k] = v }
        }
        return HTTPCookie.cookies(withResponseHeaderFields: fields, for: url)
            .first { $0.name == "hx_session" }?.value
    }
}

private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest
    ) async -> URLRequest? { nil }
}

/// The sign-in cookie, in the Keychain (this device only).
enum Keychain {
    private static var query: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "com.marioruiz.huxley",
            kSecAttrAccount as String: "hx_session",
        ]
    }

    static func read() -> String? {
        var q = query
        q[kSecReturnData as String] = true
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else {
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    static func save(_ value: String) {
        delete()
        var q = query
        q[kSecValueData as String] = Data(value.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(q as CFDictionary, nil)
    }

    static func delete() { SecItemDelete(query as CFDictionary) }
}
