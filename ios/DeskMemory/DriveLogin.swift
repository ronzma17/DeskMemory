import AuthenticationServices
import CryptoKit
import Combine
import Security
import UIKit

// Only a public *iOS* client ID belongs in the app. Use the desktop app's
// Google Cloud project, but create a separate iOS client for this bundle ID.
struct DriveOAuth {
    static let scope = "https://www.googleapis.com/auth/drive.appdata"
    let client: String
    let scheme: String
    var redirect: String { scheme + ":/oauth2redirect" }

    init?(identifier: String?) {
        guard let id = identifier, id.utf8.count <= 128,
              id.range(of: #"^[0-9]+(-[a-z0-9]+)?\z"#, options: .regularExpression) != nil
        else { return nil }
        client = id + ".apps.googleusercontent.com"
        scheme = "com.googleusercontent.apps." + id
    }

    private static func encode(_ data: Data) -> String {
        data.base64EncodedString().replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }

    struct Attempt {
        let state = SymmetricKey(size: .bits256).withUnsafeBytes { DriveOAuth.encode(Data($0)) }
        let verifier = SymmetricKey(size: .bits256).withUnsafeBytes { DriveOAuth.encode(Data($0)) }
    }

    enum Purpose { case drive, account }

    func start(_ attempt: Attempt, purpose: Purpose = .drive) throws -> URL {
        var url = URLComponents()
        url.scheme = "https"
        url.host = "accounts.google.com"
        url.path = "/o/oauth2/v2/auth"
        let challenge = Self.encode(Data(SHA256.hash(data: Data(attempt.verifier.utf8))))
        url.queryItems = [
            URLQueryItem(name: "client_id", value: client),
            URLQueryItem(name: "redirect_uri", value: redirect),
            URLQueryItem(name: "response_type", value: "code"),
            URLQueryItem(name: "scope", value: purpose == .drive ? Self.scope : "openid email"),
            URLQueryItem(name: "code_challenge_method", value: "S256"),
            URLQueryItem(name: "code_challenge", value: challenge),
            URLQueryItem(name: "state", value: attempt.state),
            URLQueryItem(name: "access_type", value: purpose == .drive ? "offline" : "online"),
            URLQueryItem(name: "prompt", value: purpose == .drive ? "select_account consent" : "select_account")
        ]
        guard let result = url.url else { throw PhoneError("drive_config") }
        return result
    }

    func exchange(_ callback: URL, for attempt: Attempt) throws -> [String: String] {
        guard callback.absoluteString.hasPrefix(redirect + "?"),
              let parts = URLComponents(url: callback, resolvingAgainstBaseURL: false),
              parts.fragment == nil, let items = parts.queryItems,
              !items.contains(where: { $0.name == "error" }),
              items.filter({ $0.name == "state" }).map(\.value) == [attempt.state],
              items.filter({ $0.name == "code" }).count == 1,
              let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty
        else { throw PhoneError("drive_auth") }
        return ["code": code, "client_id": client, "redirect_uri": redirect,
                "grant_type": "authorization_code", "code_verifier": attempt.verifier]
    }

    static func tokenRequest(_ fields: [String: String]) throws -> URLRequest {
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        let pairs = try fields.map { key, value -> String in
            guard let escaped = value.addingPercentEncoding(withAllowedCharacters: allowed) else {
                throw PhoneError("drive_auth")
            }
            return key + "=" + escaped
        }
        var request = URLRequest(url: URL(string: "https://oauth2.googleapis.com/token")!)
        request.httpMethod = "POST"
        request.timeoutInterval = 30
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(pairs.joined(separator: "&").utf8)
        return request
    }

    struct Grant: Decodable {
        let access_token: String
        let expires_in: Int
        let refresh_token: String?
        let scope: String?
        let token_type: String
    }

    static func grant(_ data: Data, status: Int) throws -> Grant {
        if status == 429 || status >= 500 { throw PhoneError("offline") }
        guard status == 200, let grant = try? JSONDecoder().decode(Grant.self, from: data),
              grant.token_type.lowercased() == "bearer", grant.expires_in > 0,
              !grant.access_token.isEmpty, grant.refresh_token?.isEmpty != true,
              grant.scope?.split(separator: " ").contains(Substring(scope)) != false
        else { throw PhoneError("drive_auth") }
        return grant
    }

    // Check only the wire format here. The relay authenticates the signature,
    // issuer, audience and expiry before it creates a DeskMemory session.
    static func validIDToken(_ value: String) -> Bool {
        value.utf8.count <= 16_384 &&
            value.range(of: #"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\z"#,
                        options: .regularExpression) != nil
    }

    static func identity(_ data: Data, status: Int) throws -> String {
        struct Identity: Decodable { let id_token: String }
        if status == 429 || status >= 500 { throw PhoneError("cloud_offline") }
        guard status == 200,
              let identity = try? JSONDecoder().decode(Identity.self, from: data),
              validIDToken(identity.id_token)
        else { throw PhoneError("google_auth") }
        return identity.id_token
    }
}

private final class DriveTokenDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    static func fetch(_ fields: [String: String]) async throws -> DriveOAuth.Grant {
        let (data, status) = try await response(fields)
        return try DriveOAuth.grant(data, status: status)
    }

    static func response(_ fields: [String: String]) async throws -> (Data, Int) {
        let request = try DriveOAuth.tokenRequest(fields)
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        let session = URLSession(configuration: config, delegate: DriveTokenDelegate(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse, http.url == request.url else {
                throw PhoneError("drive_auth")
            }
            return (data, http.statusCode)
        } catch let error as PhoneError { throw error }
        catch {
            try Task.checkCancellation()
            throw PhoneError("offline")
        }
    }
}

@MainActor
private final class DriveBrowser: NSObject, ASWebAuthenticationPresentationContextProviding {
    private var session: ASWebAuthenticationSession?
    private var continuation: CheckedContinuation<URL, Error>?
    private let anchor: UIWindow

    init(anchor: UIWindow) {
        self.anchor = anchor
        super.init()
    }

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor { anchor }

    func show(_ url: URL, scheme: String) async throws -> URL {
        return try await withTaskCancellationHandler(operation: {
            try Task.checkCancellation()
            return try await withCheckedThrowingContinuation { continuation in
                self.continuation = continuation
                let handler: ASWebAuthenticationSession.CompletionHandler = { [weak self] callback, error in
                    Task { @MainActor in
                        if let callback, error == nil {
                            self?.finish(.success(callback))
                        } else if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin {
                            self?.finish(.failure(CancellationError()))
                        } else {
                            self?.finish(.failure(PhoneError("drive_auth")))
                        }
                    }
                }
                let web: ASWebAuthenticationSession
                if #available(iOS 17.4, *) {
                    web = ASWebAuthenticationSession(url: url, callback: .customScheme(scheme), completionHandler: handler)
                } else {
                    web = ASWebAuthenticationSession(url: url, callbackURLScheme: scheme, completionHandler: handler)
                }
                web.presentationContextProvider = self
                self.session = web
                if !web.start() { finish(.failure(PhoneError("drive_auth"))) }
            }
        }, onCancel: {
            Task { @MainActor in self.cancel() }
        })
    }

    private func finish(_ result: Result<URL, Error>) {
        let waiting = continuation
        continuation = nil
        session = nil
        waiting?.resume(with: result)
    }

    func cancel() {
        session?.cancel()
        finish(.failure(CancellationError()))
    }
}

@MainActor
final class DriveLogin: ObservableObject {
    enum FirstSyncStep { case signIn, download, waiting }
    @Published private(set) var firstSyncStep = FirstSyncStep.signIn

    private static let client = DriveOAuth(identifier: Bundle.main.object(forInfoDictionaryKey: "DMGoogleIOSID") as? String)
    static var configured: Bool { client != nil }
    static let shared = DriveLogin(client: client, fetch: DriveTokenDelegate.fetch)

    private let oauth: DriveOAuth?
    private let fetch: ([String: String]) async throws -> DriveOAuth.Grant
    private var browser: DriveBrowser?
    private var candidate: DriveOAuth.Grant?
    private var cached: (token: String, expiry: Date)?
    private var refreshing: Task<String, Error>?
    private var generation = UUID()

    init(client: DriveOAuth?, fetch: @escaping ([String: String]) async throws -> DriveOAuth.Grant) {
        self.oauth = client
        self.fetch = fetch
    }

    // Isolate the refresh token by client. No Apple cloud or backup sync.
    private var item: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "com.mydeskmemory.companion.drive.v1",
         kSecAttrAccount as String: oauth?.client ?? "disabled",
         kSecAttrSynchronizable as String: false]
    }

    private func read() throws -> String {
        var query = item
        query[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { throw PhoneError("drive_auth") }
        guard status == errSecSuccess, let bytes = result as? Data,
              let token = String(data: bytes, encoding: .utf8), !token.isEmpty
        else { throw PhoneError("keychain") }
        return token
    }

    private func save(_ token: String) throws {
        var query = item
        query[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        query[kSecValueData as String] = Data(token.utf8)
        let status = SecItemAdd(query as CFDictionary, nil)
        if status == errSecDuplicateItem {
            let update = [kSecValueData as String: Data(token.utf8)]
            guard SecItemUpdate(item as CFDictionary, update as CFDictionary) == errSecSuccess
            else { throw PhoneError("keychain") }
        } else if status != errSecSuccess { throw PhoneError("keychain") }
    }

    // Both Google flows have the same callback scheme. Reserve it through
    // code exchange, and keep pairing exclusive until validation completes.
    private func beginOAuth() throws -> (DriveOAuth, DriveBrowser) {
        try Task.checkCancellation()
        guard let oauth else { throw PhoneError("drive_config") }
        guard browser == nil, candidate == nil else { throw PhoneError("busy") }
        guard let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive })?.keyWindow
        else { throw PhoneError("drive_auth") }
        let flow = DriveBrowser(anchor: window)
        browser = flow
        return (oauth, flow)
    }

    // Account login never reads the Drive keychain or stages a Drive grant.
    // Pass the ID token directly to the relay without caching it.
    func googleIDToken() async throws -> String {
        do {
            let (client, flow) = try beginOAuth()
            defer { if browser === flow { browser = nil } }
            let attempt = DriveOAuth.Attempt()
            let callback = try await flow.show(client.start(attempt, purpose: .account), scheme: client.scheme)
            try Task.checkCancellation()
            guard browser === flow else { throw CancellationError() }
            let fields = try client.exchange(callback, for: attempt)
            let (data, status) = try await DriveTokenDelegate.response(fields)
            try Task.checkCancellation()
            guard browser === flow else { throw CancellationError() }
            return try DriveOAuth.identity(data, status: status)
        } catch let error as PhoneError {
            try Task.checkCancellation()
            switch error.code {
            case "drive_auth": throw PhoneError("google_auth")
            case "offline": throw PhoneError("cloud_offline")
            default: throw error
            }
        }
    }

    // A failed or wrong-account scan must not replace an existing pairing.
    // Only accept after validating the QR's encrypted snapshot on that Drive.
    func authorize() async throws -> String {
        let (oauth, flow) = try beginOAuth()
        defer { if browser === flow { browser = nil } }
        firstSyncStep = .signIn
        let attempt = DriveOAuth.Attempt()
        let callback = try await flow.show(oauth.start(attempt), scheme: oauth.scheme)
        try Task.checkCancellation()
        guard browser === flow else { throw CancellationError() }
        firstSyncStep = .download
        let grant = try await fetch(oauth.exchange(callback, for: attempt))
        try Task.checkCancellation()
        guard browser === flow else { throw CancellationError() }
        return try stage(grant)
    }

    // Drive listings can lag behind a finished upload. Keep the single OAuth
    // grant in memory while retrying. A new account is only saved after the
    // encrypted snapshot validates in Snapshot.openCloud.
    typealias FirstSnapshot = (bytes: Data, version: String)
    func fetchFirstSnapshot(_ remote: PhoneDrive) async throws -> FirstSnapshot {
        try await waitForSnapshot { try await remote.snapshot(ifChanged: nil) }
    }

    func waitForSnapshot(delays: [Duration] = [.seconds(1), .seconds(2), .seconds(4)],
                         read: () async throws -> FirstSnapshot?) async throws -> FirstSnapshot {
        var remaining = delays[...]
        while true {
            try Task.checkCancellation()
            firstSyncStep = .download
            do {
                guard let snapshot = try await read() else { throw PhoneError("drive_missing") }
                try Task.checkCancellation()
                return snapshot
            } catch let error as PhoneError {
                try Task.checkCancellation()
                guard ["drive_missing", "missing", "cloud_offline", "incomplete"].contains(error.code),
                      let delay = remaining.popFirst() else {
                    if error.code == "missing" { throw PhoneError("drive_missing") }
                    throw error
                }
                firstSyncStep = .waiting
                try await Task.sleep(for: delay)
            }
        }
    }

    func stage(_ grant: DriveOAuth.Grant) throws -> String {
        guard oauth != nil, let refresh = grant.refresh_token, !refresh.isEmpty else {
            throw PhoneError("drive_auth")
        }
        candidate = grant
        return grant.access_token
    }

    func accept(accessToken: String, publish: () throws -> Void = {}) throws {
        guard let grant = candidate, grant.access_token == accessToken, let refresh = grant.refresh_token
        else { throw PhoneError("drive_auth") }
        // A protected or unreadable entry is not the same as a new pairing.
        let previous: String?
        do { previous = try read() }
        catch let issue as PhoneError where issue.code == "drive_auth" { previous = nil }
        try save(refresh)
        do { try publish() }
        catch {
            if let previous { try save(previous) }
            else { forget() }
            throw error
        }
        generation = UUID()
        refreshing?.cancel()
        refreshing = nil
        cached = (accessToken, Date().addingTimeInterval(Double(grant.expires_in) - 60))
        candidate = nil
    }

    func discard(accessToken: String) {
        if candidate?.access_token == accessToken { candidate = nil }
    }

    func token() async throws -> String {
        try Task.checkCancellation()
        guard let oauth else { throw PhoneError("drive_config") }
        if let cached, cached.expiry > Date() { return cached.token }
        let version = generation
        let task: Task<String, Error>
        if let existing = refreshing { task = existing }
        else {
            let refresh = try read()
            task = Task { @MainActor in
                defer { if generation == version { refreshing = nil } }
                let grant = try await fetch(["client_id": oauth.client, "grant_type": "refresh_token",
                                             "refresh_token": refresh])
                try Task.checkCancellation()
                guard generation == version else { throw CancellationError() }
                if let rotated = grant.refresh_token { try save(rotated) }
                cached = (grant.access_token, Date().addingTimeInterval(Double(grant.expires_in) - 60))
                return grant.access_token
            }
            refreshing = task
        }
        let result = try await task.value
        try Task.checkCancellation()
        guard generation == version else { throw CancellationError() }
        return result
    }

    func invalidateAccessToken() { cached = nil }

    func forget() {
        generation = UUID()
        browser?.cancel()
        browser = nil
        candidate = nil
        refreshing?.cancel()
        refreshing = nil
        cached = nil
        SecItemDelete(item as CFDictionary)
    }
}
