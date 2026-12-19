import Foundation
import Combine
import CryptoKit
import Security

// The QR carries no URL, path, or arbitrary request parameters. Keep only the
// endpoint and pin after the single-use code is exchanged.
struct Endpoint: Equatable, Codable {
    let host: String
    let port: Int
    let pin: String

    private struct QR: Decodable {
        let v, port: Int
        let host, pin, code: String
    }

    static func parse(_ text: String) throws -> (endpoint: Endpoint, code: String) {
        guard text.utf8.count <= 1024,
              let qr = try? JSONDecoder().decode(QR.self, from: Data(text.utf8)),
              qr.v == 1, validToken(qr.code)
        else { throw PhoneError("qr") }
        let endpoint = Endpoint(host: qr.host, port: qr.port, pin: qr.pin)
        guard endpoint.valid else { throw PhoneError("qr") }
        return (endpoint, qr.code)
    }

    var valid: Bool {
        (1...65535).contains(port) && Self.isTailnet(host) && pin.utf8.count == 64 &&
            pin.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    static func validToken(_ s: String) -> Bool {
        s.utf8.count == 43 && s.utf8.allSatisfy {
            (48...57).contains($0) || (65...90).contains($0) ||
            (97...122).contains($0) || $0 == 45 || $0 == 95
        }
    }

    private static func isTailnet(_ host: String) -> Bool {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        let octets = parts.compactMap { UInt8($0) }
        guard octets.count == 4, octets.map({ String($0) }).joined(separator: ".") == host else { return false }
        return octets[0] == 100 && (64...127).contains(octets[1])
    }

    func matches(_ der: Data) -> Bool {
        SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined() == pin
    }
}

typealias ProgressUpdate = @MainActor (Double) -> Void

// A transport has its own session, so a later pairing never reuses a TLS
// connection authenticated against a previous QR.
private final class PinnedDelegate: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    let endpoint: Endpoint
    private let progress: ProgressUpdate?
    private let limit: Int64
    private let progressLock = NSLock()
    private var lastPercent = 0
    private var observation: NSKeyValueObservation?

    init(_ endpoint: Endpoint, progress: ProgressUpdate? = nil, limit: Int = 0) {
        self.endpoint = endpoint
        self.progress = progress
        self.limit = Int64(limit)
        super.init()
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              space.host == endpoint.host, space.port == endpoint.port,
              let trust = space.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first, endpoint.matches(SecCertificateCopyData(leaf) as Data)
        else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        // The self-signed certificate is trusted only through the physical QR.
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    private func report(_ bytes: Int64, of total: Int64) {
        guard let progress, total > 0 else { return }
        let percent = min(99, Int(100 * Double(bytes) / Double(total)))
        // Coalesce callbacks from large transfers to one per percentage point.
        progressLock.lock()
        defer { progressLock.unlock() }
        guard percent > lastPercent else { return }
        lastPercent = percent
        Task { @MainActor in progress(Double(percent) / 100) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
                    totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        if task is URLSessionUploadTask { report(totalBytesSent, of: totalBytesExpectedToSend) }
    }

    // The async URLSession download owns the output file. Observe byte counts
    // without also installing a second file-producing download delegate.
    func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
        guard let download = task as? URLSessionDownloadTask else { return }
        let owner = (download.delegate as? PinnedDelegate) ?? self
        guard owner.progress != nil else { return }
        owner.observation = download.progress.observe(\.completedUnitCount, options: [.new]) {
            [weak owner, weak download] value, _ in
            guard let owner, let download else { return }
            let maximum = max(owner.limit, 4096)
            guard value.completedUnitCount <= maximum, value.totalUnitCount <= maximum else {
                download.cancel()
                return
            }
            owner.report(value.completedUnitCount, of: value.totalUnitCount)
        }
    }
}

private struct PairResponse: Decodable { let token: String; let session: SessionInfo }
private struct FileList: Decodable { let files: [DropFile] }
private struct Failure: Decodable { let error: String }

private final class Bridge {
    let endpoint: Endpoint
    let http: URLSession

    init(_ endpoint: Endpoint) {
        self.endpoint = endpoint
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.connectionProxyDictionary = [:]
        config.allowsCellularAccess = true
        config.waitsForConnectivity = false
        config.httpMaximumConnectionsPerHost = 4
        config.timeoutIntervalForResource = 1800
        http = URLSession(configuration: config, delegate: PinnedDelegate(endpoint), delegateQueue: nil)
    }

    deinit { http.invalidateAndCancel() }

    private func request(_ route: String, _ token: String, body: [String: Any]?) throws -> URLRequest {
        var address = URLComponents()
        address.scheme = "https"
        address.host = endpoint.host
        address.port = endpoint.port
        address.path = "/v1/" + route
        guard let url = address.url else { throw PhoneError("qr") }
        var request = URLRequest(url: url)
        request.timeoutInterval = route == "ask" ? 180 : (route == "disconnect" ? 5 : 30)
        if !token.isEmpty { request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization") }
        if let body {
            request.httpMethod = "POST"
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        } else {
            request.httpMethod = "PUT"
            request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        }
        return request
    }

    private func validate(_ response: URLResponse, data: Data) throws {
        guard let http = response as? HTTPURLResponse else { throw PhoneError("unavailable") }
        switch http.statusCode {
        case 200...299: return
        case 401: throw PhoneError("unauthorized")
        case 423: throw PhoneError("locked")
        default:
            let reason = try? JSONDecoder().decode(Failure.self, from: data)
            throw PhoneError(reason?.error ?? "unavailable")
        }
    }

    func post(_ route: String, _ token: String, _ body: [String: Any]) async throws -> Data {
        let request = try request(route, token, body: body)
        let (data, response) = try await http.data(for: request)
        try validate(response, data: data)
        return data
    }

    func json<T: Decodable>(_ route: String, _ token: String, _ body: [String: Any]) async throws -> T {
        let data = try await post(route, token, body)
        return try JSONDecoder().decode(T.self, from: data)
    }

    func upload(_ url: URL, token: String, limit: Int, progress: @escaping ProgressUpdate) async throws -> DropFile {
        guard url.isFileURL else { throw PhoneError("local_file") }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard values.isRegularFile == true, values.isSymbolicLink != true,
              let bytes = values.fileSize, bytes >= 0 else { throw PhoneError("local_file") }
        guard bytes <= limit else { throw PhoneError("too_large") }
        var request = try request("upload", token, body: nil)
        let name = Data(url.lastPathComponent.utf8).base64EncodedString()
        request.setValue(name, forHTTPHeaderField: "X-DM-Name")
        request.setValue(String(bytes), forHTTPHeaderField: "Content-Length")
        let delegate = PinnedDelegate(endpoint, progress: progress)
        let (data, response) = try await http.upload(for: request, fromFile: url, delegate: delegate)
        try validate(response, data: data)
        let file = try JSONDecoder().decode(DropFile.self, from: data)
        guard bytes == file.size else { throw PhoneError("incomplete") }
        return file
    }

    func download(_ file: DropFile, token: String, limit: Int, progress: @escaping ProgressUpdate) async throws -> Download {
        guard (0...limit).contains(file.size) else { throw PhoneError("too_large") }
        let request = try request("download", token, body: ["id": file.id])
        let delegate = PinnedDelegate(endpoint, progress: progress, limit: file.size)
        let (url, response) = try await http.download(for: request, delegate: delegate)
        let download = Download(url)
        let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize
        let errorBody = (size ?? Int.max) <= 4096 ? try Data(contentsOf: url) : Data()
        try validate(response, data: errorBody)
        guard size == file.size else { throw PhoneError("incomplete") }
        return download
    }
}

// Delete even if the session is revoked in between URLSession completing and
// the caller resuming. Only explicitly exported copies survive a disconnect.
final class Download {
    static let folder = FileManager.default.temporaryDirectory.appendingPathComponent("DeskMemoryTransfers", isDirectory: true)
    let url: URL
    init(_ url: URL) { self.url = url }
    deinit { try? FileManager.default.removeItem(at: url) }

    func stage(named name: String) throws -> URL {
        guard !name.isEmpty, name != ".", name != "..", name.utf8.count <= 255,
              name.rangeOfCharacter(from: CharacterSet(charactersIn: "/\\:").union(.controlCharacters)) == nil
        else { throw PhoneError("invalid") }
        let directory = Self.folder.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let target = directory.appendingPathComponent(name, isDirectory: false)
        let manager = FileManager.default
        do {
            try manager.createDirectory(at: directory, withIntermediateDirectories: true)
            try manager.moveItem(at: url, to: target)
            try manager.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: target.path)
            return target
        } catch {
            try? manager.removeItem(at: directory)
            throw PhoneError("storage")
        }
    }
}

private struct Pairing: Codable {
    let endpoint: Endpoint
    let token: String
    let session: SessionInfo
    var preferOffline: Bool? = nil

    static let item: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "com.mydeskmemory.companion.pairing.v1",
        kSecAttrAccount as String: "desktop",
        kSecAttrSynchronizable as String: false
    ]

    static var exists: Bool {
        SecItemCopyMatching(item as CFDictionary, nil) != errSecItemNotFound
    }

    static func read() throws -> Pairing? {
        var query = item
        query[kSecReturnData as String] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data else { throw PhoneError("keychain") }
        return try JSONDecoder().decode(Self.self, from: data)
    }

    func save() throws {
        var query = Self.item
        query[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        query[kSecValueData as String] = try JSONEncoder().encode(self)
        let status = SecItemAdd(query as CFDictionary, nil)
        if status == errSecDuplicateItem {
            let change = [kSecValueData as String: try JSONEncoder().encode(self)]
            guard SecItemUpdate(Self.item as CFDictionary, change as CFDictionary) == errSecSuccess
            else { throw PhoneError("keychain") }
        } else if status != errSecSuccess { throw PhoneError("keychain") }
    }

    static func remove() {
        SecItemDelete(item as CFDictionary)
    }

    var valid: Bool {
        endpoint.valid && Endpoint.validToken(token) && (0...536_870_912).contains(session.maxBytes) &&
            session.expires > Date().timeIntervalSince1970 &&
            session.expires <= Date().timeIntervalSince1970 + 7 * 86_400 + 600
    }

    func revoke() {
        Task.detached {
            let client = Bridge(endpoint)
            _ = try? await client.post("disconnect", token, [:])
        }
    }
}

@MainActor
final class Connection: ObservableObject {
    @Published private(set) var session: SessionInfo?
    @Published private(set) var snapshotRefreshing = false
    private var snapshot: Snapshot?
    private var pairing: Pairing?
    private var client: Bridge?
    private var expiry: Task<Void, Never>?
    private var cancelFolderTransfer: (() -> Void)?
    private var pending = false
    private(set) var modeID = UUID()

    var isDemo: Bool { session != nil && pairing == nil && snapshot == nil }
    var isSnapshot: Bool { snapshot != nil }
    var isCloud: Bool { snapshot?.isCloud ?? false }
    var isICloud: Bool { snapshot?.iCloud != nil }
    var cloudOnline: Bool { isCloud && DriveLogin.configured }
    var hasSnapshot: Bool { snapshot != nil || Snapshot.hasSavedSession }
    var hasLive: Bool { pairing != nil || Pairing.exists }
    var hasSavedSession: Bool { hasLive || hasSnapshot }
    var inboxCache: InboxCache? { snapshot?.inboxCache }
    var inboxHistory: InboxHistory? { snapshot?.inboxHistory }
    var snapshotDate: Date? { snapshot?.date }
    var snapshotProblem: String? { snapshot?.problem }
    var snapshotFolder: Bool { snapshot?.hasFolder ?? false }

    init() {
        // A previous process may have terminated while a share sheet was open.
        try? FileManager.default.removeItem(at: Download.folder)
    }

    private func show(_ info: SessionInfo) {
        session = info
        expiry?.cancel()
        let left = info.expires - Date().timeIntervalSince1970
        let current = modeID
        expiry = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(max(0, left))) }
            catch { return }
            guard !Task.isCancelled, self?.modeID == current else { return }
            self?.disconnect()
        }
    }

    // Called only after the app's local authentication gate. No saved record
    // contents are needed to resume a paired desktop.
    func resume() async {
        guard !pending, !isDemo else { return }
        if session == nil {
            pending = true
            let previous = modeID
            do {
                let saved = try Pairing.read()
                if let saved, saved.valid {
                    if saved.preferOffline == true, let local = try? await Snapshot.resume(), previous == modeID {
                        displaySnapshot(local)
                    } else if previous == modeID {
                        displayLive(saved)
                    }
                } else {
                    if saved != nil { Pairing.remove() }
                    if let local = try await Snapshot.resume(), previous == modeID {
                        displaySnapshot(local)
                    }
                }
            } catch {
                // Keep inaccessible protected items intact. A damaged snapshot
                // can be replaced from the import screen.
            }
            pending = false
        }
        if snapshot != nil {
            Task { await refreshSnapshot() }
            return
        }
        guard pairing != nil else { return }
        Task {
            do {
                let info: SessionInfo = try await perform { bridge, saved in
                    try await bridge.json("status", saved.token, [:])
                }
                if let pairing, info.expires <= pairing.session.expires {
                    show(info)
                }
            } catch {
                // perform() clears revoked sessions. Keep the pairing if offline.
            }
        }
    }

    func pair(_ qr: String) async throws {
        guard !pending, !isDemo else { throw PhoneError("busy") }
        let previous = modeID
        let (endpoint, code) = try Endpoint.parse(qr)
        let old = try Pairing.read()
        pending = true
        defer { pending = false }
        let bridge = Bridge(endpoint)
        do {
            let result: PairResponse = try await bridge.json("pair", "", ["code": code])
            let saved = Pairing(endpoint: endpoint, token: result.token, session: result.session)
            guard saved.valid else { throw PhoneError("unauthorized") }
            do {
                try Task.checkCancellation()
                guard previous == modeID else { throw CancellationError() }
                try saved.save()
            } catch {
                saved.revoke()
                throw error
            }
            // Keep the encrypted snapshot for use after this live session.
            if let old, old.valid, old.token != saved.token { old.revoke() }
            displayLive(saved, bridge: bridge)
        } catch {
            throw Self.friendly(error)
        }
    }

    func openSnapshot(_ url: URL, key: String) async throws {
        guard !pending, !isDemo else { throw PhoneError("busy") }
        pending = true
        let previous = modeID
        defer { pending = false }
        let opened = try await Snapshot.open(url, key: key)
        guard previous == modeID else { throw CancellationError() }
        pauseLive()
        displaySnapshot(opened)
    }

    func pairICloud(_ qr: String) async throws {
        try await replaceSnapshot { try await Snapshot.openICloud(qr) }
    }

    func pairCloud(_ qr: String) async throws {
        try await replaceSnapshot { try await Snapshot.openCloud(qr) }
    }

    private func replaceSnapshot(_ open: () async throws -> Snapshot) async throws {
        guard !pending, !isDemo else { throw PhoneError("busy") }
        pending = true
        let previous = modeID
        defer { pending = false }
        do {
            let opened = try await open()
            guard previous == modeID else { throw CancellationError() }
            pauseLive()
            displaySnapshot(opened)
        } catch is CryptoKitError { throw PhoneError("qr") }
    }

    private func displayLive(_ saved: Pairing, bridge: Bridge? = nil) {
        cancelFolderTransfer?()
        client?.http.invalidateAndCancel()
        snapshot = nil
        modeID = UUID()
        pairing = saved
        client = bridge ?? Bridge(saved.endpoint)
        show(saved.session)
    }

    // Switching while travelling keeps both pairings. Only the explicit
    // disconnect/remove controls (or expiration) revoke credentials.
    func useLive() async throws {
        guard !pending, snapshot != nil else { throw PhoneError("busy") }
        guard var saved = try Pairing.read(), saved.valid else {
            Pairing.remove()
            objectWillChange.send()
            throw PhoneError("unauthorized")
        }
        saved.preferOffline = false
        try saved.save()
        displayLive(saved)
        await resume()
    }

    func useOfflineCopy() async throws {
        guard !pending, pairing != nil else { throw PhoneError("busy") }
        pending = true
        let previous = modeID
        defer { pending = false }
        guard let local = try await Snapshot.resume() else { throw PhoneError("missing") }
        guard previous == modeID else { throw CancellationError() }
        pauseLive()
        displaySnapshot(local)
        Task { await refreshSnapshot() }
    }

    private func pauseLive() {
        guard var saved = pairing else { return }
        saved.preferOffline = true
        try? saved.save()
        endLive(revoke: false)
    }

    private func displaySnapshot(_ opened: Snapshot) {
        cancelFolderTransfer?()
        snapshot = opened
        modeID = UUID()
        session = opened.session
    }

    func refreshSnapshot() async {
        guard let opened = snapshot, !pending, !snapshotRefreshing, !Task.isCancelled else { return }
        snapshotRefreshing = true
        defer { snapshotRefreshing = false }
        let updated = await opened.refresh()
        guard opened === snapshot else { return }
        if updated { session = opened.session }
        else { objectWillChange.send() } // folder access and sync status can change independently
    }

    func demo() {
        guard !pending, session == nil else { return }
        modeID = UUID()
        session = Demo.session
    }

    private func endLive(revoke: Bool = true) {
        expiry?.cancel()
        client?.http.invalidateAndCancel()
        if revoke, let pairing {
            Pairing.remove()
            pairing.revoke()
        }
        pairing = nil
        client = nil
    }

    func disconnect() {
        cancelFolderTransfer?()
        let fallback = (pairing != nil && hasSnapshot) || (snapshot != nil && hasLive)
        endLive()
        if snapshot != nil { Snapshot.remove() }
        try? FileManager.default.removeItem(at: Download.folder)
        snapshot = nil
        modeID = UUID()
        session = nil
        if fallback { Task { await resume() } }
    }

    private static func friendly(_ error: Error) -> Error {
        if Task.isCancelled || error is CancellationError { return CancellationError() }
        if error is PhoneError { return error }
        if let url = error as? URLError {
            switch url.code {
            case .timedOut: return PhoneError("timeout")
            case .cancelled, .userCancelledAuthentication, .serverCertificateUntrusted,
                 .serverCertificateHasUnknownRoot, .secureConnectionFailed: return PhoneError("trust")
            case .cannotWriteToFile, .cannotCreateFile, .dataLengthExceedsMaximum: return PhoneError("storage")
            case .fileDoesNotExist, .noPermissionsToReadFile: return PhoneError("local_file")
            default: return PhoneError("offline")
            }
        }
        if error is CocoaError { return PhoneError("local_file") }
        return PhoneError("unavailable")
    }

    private func perform<T>(_ operation: (Bridge, Pairing) async throws -> T) async throws -> T {
        guard let bridge = client, let saved = pairing else { throw PhoneError("unauthorized") }
        do {
            try Task.checkCancellation()
            guard saved.valid else { throw PhoneError("unauthorized") }
            let result = try await operation(bridge, saved)
            try Task.checkCancellation()
            guard bridge === client else { throw CancellationError() }
            guard saved.valid else { throw PhoneError("unauthorized") }
            return result
        } catch {
            guard bridge === client else { throw CancellationError() }
            if let e = error as? PhoneError, ["unauthorized", "locked"].contains(e.code) {
                disconnect()
            }
            throw Self.friendly(error)
        }
    }

    func list(kind: String, q: String = "", day: String = "", cursor: String = "") async throws -> RecordPage {
        if isDemo { return Demo.list(kind: kind, q: q, day: day, cursor: cursor) }
        if let opened = snapshot {
            let version = opened.date
            let page = await opened.list(kind: kind, q: q, day: day, cursor: cursor)
            guard opened === snapshot, version == opened.date else { throw CancellationError() }
            return page
        }
        return try await perform { bridge, saved in
            try await bridge.json("list", saved.token, ["kind": kind, "q": q, "day": day, "cursor": cursor])
        }
    }

    func detail(_ record: Record) async throws -> Record {
        if isDemo { return Demo.detail(record) }
        if let snapshot { return try snapshot.detail(record) }
        return try await perform { bridge, saved in
            try await bridge.json("detail", saved.token, ["kind": record.kind, "id": record.id])
        }
    }

    func image(_ record: Record, thumb: Bool) async throws -> Data {
        if isDemo { return Demo.image(record, thumb: thumb) }
        if let snapshot { return try snapshot.image(record, thumb: thumb) }
        return try await perform { bridge, saved in
            try await bridge.post("image", saved.token, ["kind": record.kind, "id": record.id, "thumb": thumb])
        }
    }

    func ask(_ question: String, useOnDeviceModel: Bool = false) async throws -> Answer {
        if let opened = snapshot {
            let version = opened.date
            let rows = await opened.evidence(question)
            guard opened === snapshot, version == opened.date else { throw CancellationError() }
            let result = try await OnDeviceAnswer.answer(question, sources: rows, useModel: useOnDeviceModel)
            guard opened === snapshot, version == opened.date else { throw CancellationError() }
            return result
        }
        if isDemo { return Demo.ask(question) }
        guard session?.ai == true, !isSnapshot else { throw PhoneError("ai_disabled") }
        return try await perform { bridge, saved in
            try await bridge.json("ask", saved.token, ["question": question])
        }
    }

    func files() async throws -> [DropFile] {
        if isDemo { return [] }
        if let opened = snapshot {
            let files: [DropFile]
            if opened.isCloud {
                files = try await opened.withDrive { try await $0.files() }
            } else { files = try await opened.files() }
            guard opened === snapshot else { throw CancellationError() }
            return files
        }
        let response: FileList = try await perform { bridge, saved in
            try await bridge.json("files", saved.token, [:])
        }
        return response.files
    }

    // Selecting another computer, removing a profile or cancelling in the
    // transfer tab must also cancel a provider operation still awaiting access.
    private func folderTransfer<T>(_ operation: @escaping @MainActor () async throws -> T) async throws -> T {
        guard cancelFolderTransfer == nil else { throw PhoneError("busy") }
        let work = Task { @MainActor in
            try Task.checkCancellation()
            return try await operation()
        }
        cancelFolderTransfer = { work.cancel() }
        defer { cancelFolderTransfer = nil }
        return try await withTaskCancellationHandler(operation: {
            try await work.value
        }, onCancel: {
            work.cancel()
        })
    }

    func upload(_ url: URL, progress: @escaping ProgressUpdate) async throws -> DropFile {
        guard !isDemo else { throw PhoneError("demo") }
        if let opened = snapshot {
            let file = try await folderTransfer {
                if opened.isCloud {
                    return try await opened.withDrive { try await $0.upload(url, progress: progress) }
                }
                return try await opened.upload(url, progress: progress)
            }
            guard opened === snapshot else { throw CancellationError() }
            return file
        }
        let result: DropFile = try await perform { bridge, saved in
            try await bridge.upload(url, token: saved.token, limit: saved.session.maxBytes, progress: progress)
        }
        progress(1)
        return result
    }

    func download(_ file: DropFile, progress: @escaping ProgressUpdate) async throws -> URL {
        guard !isDemo else { throw PhoneError("demo") }
        if let opened = snapshot {
            let url = try await folderTransfer {
                if opened.isCloud {
                    return try await opened.withDrive { try await $0.download(file, progress: progress) }
                }
                return try await opened.download(file, progress: progress)
            }
            guard opened === snapshot else {
                try? FileManager.default.removeItem(at: url)
                throw CancellationError()
            }
            return url
        }
        let download: Download = try await perform { bridge, saved in
            try await bridge.download(file, token: saved.token, limit: saved.session.maxBytes, progress: progress)
        }
        let url = try download.stage(named: file.name)
        progress(1)
        return url
    }
}
