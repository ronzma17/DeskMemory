import CryptoKit
import Darwin
import Foundation

/// appDataFolder belongs to the user's Google account and DeskMemory project.
/// The desktop and phone each obtain their own OAuth tokens. Neither token, nor
/// any name, query or endpoint supplied in an untrusted QR, is copied to Drive.
struct PhoneDrive {
    private let channel: String
    private let key: Data
    private let token: String
    private let http: URLSession

    init(channel: String, key: Data, token: String, http: URLSession = DriveTransport.shared) {
        self.channel = channel
        self.key = key
        self.token = token
        self.http = http
    }

    private var prefix: String { "dm1-" + channel + "-" }
    private static let api = "https://www.googleapis.com/drive/v3/files"
    private static let uploadURL = "https://www.googleapis.com/upload/drive/v3/files"
    private static let fields = "id,name,description,size,version,modifiedTime"

    private struct Entry: Decodable {
        let id, name: String
        // Drive can omit the size of a metadata-only marker.
        let size, description, version, modifiedTime, mimeType: String?
    }
    private struct Listing: Decodable {
        let files: [Entry]
        let nextPageToken: String?
    }

    private func request(_ address: String, _ query: [String: String]) throws -> URLRequest {
        guard DriveEnvelope.hexID(channel), key.count == 32 else { throw PhoneError("qr") }
        guard !token.isEmpty, token.utf8.allSatisfy({ (33...126).contains($0) })
        else { throw PhoneError("drive_auth") }
        guard var components = URLComponents(string: address) else { throw PhoneError("invalid") }
        if !query.isEmpty { components.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
        guard let url = components.url else { throw PhoneError("invalid") }
        var req = URLRequest(url: url)
        req.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        req.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        return req
    }

    // The resumable session URL is a capability. Only send data to the original
    // Google API origin and path, with default TLS validation and no redirects.
    static func uploadLocation(_ value: String) -> Bool {
        guard let url = URLComponents(string: value), url.scheme == "https",
              url.host == "www.googleapis.com" || url.host == "upload.googleapis.com",
              url.port == nil || url.port == 443,
              url.user == nil, url.password == nil, url.fragment == nil,
              url.percentEncodedPath == "/upload/drive/v3/files",
              url.queryItems?.contains(where: { $0.name == "upload_id" && $0.value?.isEmpty == false }) == true
        else { return false }
        return true
    }

    private func list(_ predicate: String, limit: Int) async throws -> [Entry] {
        let req = try request(Self.api, [
            "spaces": "appDataFolder", "q": "trashed = false and " + predicate,
            "fields": "files(" + Self.fields + ")", "orderBy": "modifiedTime desc", "pageSize": String(limit)
        ])
        let reply = try await DriveTransport.send(req, session: http, maxBytes: 512 * 1024)
        guard let listing = try? JSONDecoder().decode(Listing.self, from: reply.data),
              listing.files.count <= limit else { throw PhoneError("invalid") }
        return listing.files
    }

    // Best-effort acknowledgement, sent after the keychain and archive commit.
    // Use the existing desktop inbox query, with no extra polling or user data.
    func acknowledgeImport() async throws {
        var req = try request(Self.api, ["fields": "id"])
        req.httpMethod = "POST"
        req.timeoutInterval = 12
        req.setValue("application/json; charset=UTF-8", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "parents": ["appDataFolder"],
            "name": prefix + "d-" + ImportReceipt.tag(channel: channel, key: key),
            "description": "dm-import-v1",
            "mimeType": "application/octet-stream"
        ])
        _ = try await DriveTransport.send(req, session: http, maxBytes: 4096)
    }

    /// Scoped to one foreground session. No device ID, name or account leaves
    /// the app. Retain only the Drive ID of our own zero-byte foreground marker.
    struct PresenceMarker {
        fileprivate let label, id: String
    }

    func publishPresence(_ cached: PresenceMarker?) async throws -> PresenceMarker {
        try Task.checkCancellation()
        let label = prefix + "d-" + ImportReceipt.presence(channel: channel, key: key)
        var existing: String?
        if let cached, cached.label == label {
            existing = cached.id
        } else {
            // First launch (or a lost reply) reuses the marker from the last
            // session. Reject an unexpected response before touching any file.
            struct Candidate: Decodable {
                let id, name: String
                let size, description: String?
            }
            struct Matches: Decodable { let files: [Candidate] }
            var query = try request(Self.api, [
                "spaces": "appDataFolder", "q": "trashed = false and name = '" + label + "'",
                "fields": "files(id,name,description,size)", "pageSize": "1", "orderBy": "modifiedTime desc"
            ])
            query.timeoutInterval = 8
            let reply = try await DriveTransport.send(query, session: http, maxBytes: 4096)
            let rows = try JSONDecoder().decode(Matches.self, from: reply.data).files
            if let row = rows.first {
                guard rows.count == 1, row.name == label, DriveEnvelope.validID(row.id),
                      (row.size ?? "0") == "0", let proof = row.description,
                      let stamp = Int64(proof.prefix(while: { $0 != ":" })),
                      proof == ImportReceipt.presence(channel: channel, key: key, at: stamp)
                else { throw PhoneError("invalid") }
                existing = row.id
            }
        }
        let stamp = Int64(Date().timeIntervalSince1970)
        var body: [String: Any] = ["description": ImportReceipt.presence(channel: channel, key: key, at: stamp)]
        if existing == nil {
            body["parents"] = ["appDataFolder"]
            body["name"] = label
            body["mimeType"] = "application/octet-stream"
        }
        var req = try request(Self.api + (existing.map { "/" + $0 } ?? ""), ["fields": "id"])
        req.httpMethod = existing == nil ? "POST" : "PATCH"
        req.timeoutInterval = 8
        req.setValue("application/json; charset=UTF-8", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let reply = try await DriveTransport.send(req, session: http, maxBytes: 4096)
        struct Ack: Decodable { let id: String }
        let identifier = try JSONDecoder().decode(Ack.self, from: reply.data).id
        guard DriveEnvelope.validID(identifier), existing == nil || existing == identifier
        else { throw PhoneError("invalid") }
        return PresenceMarker(label: label, id: identifier)
    }

    func snapshot() async throws -> Data {
        guard let result = try await snapshot(ifChanged: nil) else { throw PhoneError("drive_missing") }
        return result.bytes
    }

    /// Versions change even when the desktop updates the same Drive ID in place.
    /// The caller stores this opaque marker only after authenticating the archive.
    func snapshot(ifChanged previous: String?) async throws -> (bytes: Data, version: String)? {
        let label = prefix + "s"
        let matches = try await list("name = '" + label + "'", limit: 1)
        guard let item = matches.first, item.name == label, DriveEnvelope.validID(item.id)
        else { throw PhoneError("drive_missing") }
        guard let rawSize = item.size, let size = Int(rawSize), (41...Archive.maxFile).contains(size),
              let marker = item.version ?? item.modifiedTime, !marker.isEmpty
        else { throw PhoneError("invalid") }
        let version = item.id + ":" + marker
        guard version != previous else { return nil }
        let req = try request(Self.api + "/" + item.id, ["alt": "media"])
        let reply = try await DriveTransport.send(req, session: http, maxBytes: size)
        guard reply.data.count == size else { throw PhoneError("incomplete") }
        return (reply.data, version)
    }

    // Each small journal fits in one AES.GCM combined box. Neither the
    // unencrypted JSON nor a temporary upload file needs to touch disk.
    private static let journalLimit = 2 * 1024 * 1024
    private static let journalOverhead = 12 + 16

    private func journalEntry(_ label: String) async throws -> (id: String, size: Int, version: String?)? {
        var req = try request(Self.api, [
            "spaces": "appDataFolder", "q": "trashed = false and name = '" + label + "'",
            "fields": "nextPageToken,files(id,name,size,version,mimeType)",
            "orderBy": "modifiedTime desc", "pageSize": "1"
        ])
        req.timeoutInterval = 12
        let reply = try await DriveTransport.send(req, session: http, maxBytes: 16384)
        guard let page = try? JSONDecoder().decode(Listing.self, from: reply.data)
        else { throw PhoneError("invalid") }
        if page.files.isEmpty && page.nextPageToken == nil { return nil }
        guard page.files.count == 1, let item = page.files.first,
              item.name == label, DriveEnvelope.validID(item.id),
              item.mimeType == nil || item.mimeType == "application/octet-stream",
              let raw = item.size, let size = Int(raw), String(size) == raw,
              size > Self.journalOverhead, size <= Self.journalLimit + Self.journalOverhead
        else { throw PhoneError("invalid") }
        return (item.id, size, item.version)
    }

    /// Advance the marker only once the caller has committed the merged list.
    func readTodos(ifChanged previous: String?) async throws -> (bytes: Data, version: String)? {
        try await readJournal(prefix + "ts", ifChanged: previous)
    }

    func readMessages(ifChanged previous: String?) async throws -> (bytes: Data, version: String)? {
        try await readJournal(prefix + "md", ifChanged: previous)
    }

    private func readJournal(_ label: String, ifChanged previous: String?) async throws -> (bytes: Data, version: String)? {
        guard let item = try await journalEntry(label) else { return nil }
        guard let revision = item.version, (1...20).contains(revision.utf8.count),
              revision.utf8.allSatisfy({ (48...57).contains($0) }) else { throw PhoneError("invalid") }
        let version = item.id + ":" + revision
        guard version != previous else { return nil }
        var req = try request(Self.api + "/" + item.id, ["alt": "media"])
        req.timeoutInterval = 15
        let reply = try await DriveTransport.send(req, session: http, maxBytes: item.size)
        guard reply.response.statusCode == 200, reply.data.count == item.size
        else { throw PhoneError("incomplete") }
        guard let box = try? AES.GCM.SealedBox(combined: reply.data),
              let plain = try? AES.GCM.open(box, using: SymmetricKey(data: key),
                                            authenticating: Data(label.utf8))
        else { throw PhoneError("invalid") }
        try Task.checkCancellation()
        return (plain, version)
    }

    /// The phone only replaces its own file. A single multipart create keeps
    /// an empty or partially uploaded object from becoming visible on Drive.
    func writeTodos(_ data: Data) async throws {
        try await writeJournal(prefix + "tw", data)
    }

    func writeMessages(_ data: Data) async throws {
        try await writeJournal(prefix + "mp", data)
    }

    /// A full calendar can come close to the limit, so a slow network gets more time.
    func writeImport(_ data: Data) async throws {
        try await writeJournal(prefix + "iw", data, timeout: 60)
    }

    private func writeJournal(_ label: String, _ data: Data, timeout: TimeInterval = 15) async throws {
        guard !data.isEmpty, data.count <= Self.journalLimit else { throw PhoneError("too_large") }
        let item = try await journalEntry(label)
        let box = try AES.GCM.seal(data, using: SymmetricKey(data: key), authenticating: Data(label.utf8))
        guard let sealed = box.combined else { throw PhoneError("invalid") }
        var req = try request(Self.uploadURL + (item.map { "/" + $0.id } ?? ""), [
            "uploadType": item == nil ? "multipart" : "media", "fields": "id,name,size"
        ])
        req.timeoutInterval = timeout
        if item != nil {
            req.httpMethod = "PATCH"
            req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
            req.httpBody = sealed
        } else {
            let boundary = UUID().uuidString
            let metadata = try JSONSerialization.data(withJSONObject: [
                "name": label, "parents": ["appDataFolder"], "mimeType": "application/octet-stream"
            ])
            var body = Data(("--" + boundary + "\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n").utf8)
            body.append(metadata)
            body.append(Data(("\r\n--" + boundary + "\r\nContent-Type: application/octet-stream\r\n\r\n").utf8))
            body.append(sealed)
            body.append(Data(("\r\n--" + boundary + "--\r\n").utf8))
            req.httpMethod = "POST"
            req.setValue("multipart/related; boundary=" + boundary, forHTTPHeaderField: "Content-Type")
            req.httpBody = body
        }
        let reply = try await DriveTransport.send(req, session: http, maxBytes: 16384)
        guard let ack = try? JSONDecoder().decode(Entry.self, from: reply.data),
              DriveEnvelope.validID(ack.id), ack.name == label, ack.size == String(sealed.count),
              item == nil || item?.id == ack.id else { throw PhoneError("incomplete") }
    }

    private func incoming(_ row: Entry) throws -> DropFile {
        let incoming = prefix + "p-"
        guard DriveEnvelope.validID(row.id), row.name.hasPrefix(incoming),
              DriveEnvelope.hexID(String(row.name.dropFirst(incoming.count))),
              let sealed = row.description else { throw PhoneError("invalid") }
        let metadata = try DriveEnvelope.openMetadata(sealed, label: row.name, key: key)
        guard row.size == String(DriveEnvelope.wireBytes(metadata.size)) else { throw PhoneError("invalid") }
        // A same-name, same-size replacement must invalidate the preview cache.
        // Keep the remote ID separate from the opaque local revision marker.
        let marker = [row.name, row.version ?? row.modifiedTime ?? "", sealed].joined(separator: "\u{0}")
        let digest = Data(SHA256.hash(data: Data(marker.utf8))).base64EncodedString()
        return DropFile(id: row.id + ":" + digest, name: metadata.name, size: metadata.size, ts: metadata.ts)
    }

    func inbox(now: Date = Date()) async throws -> (files: [DropFile], desktopStamp: Int64?) {
        // Reserve one result for the reply without adding a second HTTP poll.
        // A marker must never enter the cache, unread count or download queue.
        let rows = try await list("name contains '" + prefix + "p-'", limit: 101)
        let marker = prefix + "p-" + ImportReceipt.desktop(channel: channel, key: key)
        var latest: Int64?
        var files = [DropFile]()
        for row in rows {
            if row.name == marker {
                guard DriveEnvelope.validID(row.id), (row.size ?? "0") == "0",
                      let proof = row.description,
                      let stamp = ImportReceipt.desktopStamp(proof, channel: channel, key: key, now: now)
                else { continue }
                latest = max(latest ?? 0, stamp)
            } else if files.count < 100, let file = try? incoming(row) {
                files.append(file)
            }
        }
        return (files.sorted { $0.ts > $1.ts }, latest)
    }

    func files() async throws -> [DropFile] {
        let result = try await inbox()
        return result.files
    }

    func download(_ file: DropFile, progress: @escaping ProgressUpdate) async throws -> URL {
        let components = file.id.split(separator: ":", maxSplits: 1)
        guard components.count == 2, DriveEnvelope.validID(String(components[0]))
        else { throw PhoneError("invalid") }
        let url = Self.api + "/" + String(components[0])
        let meter = TransferProgress(progress)
        defer { meter.close() }
        let meta = try request(url, ["fields": Self.fields])
        let response = try await DriveTransport.send(meta, session: http, maxBytes: 16384)
        guard let item = try? JSONDecoder().decode(Entry.self, from: response.data),
              let verified = try? incoming(item), verified == file else { throw PhoneError("missing") }
        let req = try request(url, ["alt": "media"])
        let encrypted = try DriveEnvelope.temp()
        defer { withExtendedLifetime(encrypted) {} }
        let bytes = DriveEnvelope.wireBytes(file.size)
        _ = try await DriveTransport.send(req, session: http, maxBytes: bytes, output: encrypted.url,
                                          progress: meter)
        try Task.checkCancellation()
        let decoded = try DriveEnvelope.transform(encrypted.url, size: file.size, label: item.name,
                                                  key: key, encrypt: false, progress: meter)
        try Task.checkCancellation()
        let result = try decoded.stage(named: file.name)
        await meter.complete()
        return result
    }

    func upload(_ url: URL, progress: @escaping ProgressUpdate) async throws -> DropFile {
        guard url.isFileURL else { throw PhoneError("local_file") }
        let identifier = UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")
        let label = prefix + "d-" + identifier
        var start = try request(Self.uploadURL, ["uploadType": "resumable", "fields": "id,size"])
        try Task.checkCancellation()
        let meter = TransferProgress(progress)
        defer { meter.close() }
        let (metadata, encrypted) = try await prepare(url, label: label, progress: meter)
        defer { withExtendedLifetime(encrypted) {} }
        let description = try DriveEnvelope.sealMetadata(metadata, label: label, key: key)
        let bytes = DriveEnvelope.wireBytes(metadata.size)
        start.httpMethod = "POST"
        let attributes: [String: Any] = [
            "name": label, "description": description, "parents": ["appDataFolder"],
            "mimeType": "application/octet-stream"
        ]
        start.httpBody = try JSONSerialization.data(withJSONObject: attributes)
        start.setValue("application/json; charset=UTF-8", forHTTPHeaderField: "Content-Type")
        start.setValue(String(bytes), forHTTPHeaderField: "X-Upload-Content-Length")
        start.setValue("application/octet-stream", forHTTPHeaderField: "X-Upload-Content-Type")
        let session = try await DriveTransport.send(start, session: http, maxBytes: 8192)
        guard let location = session.response.value(forHTTPHeaderField: "Location"),
              Self.uploadLocation(location) else { throw PhoneError("trust") }
        var put = try request(location, [:])
        put.httpMethod = "PUT"
        put.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        put.setValue(String(bytes), forHTTPHeaderField: "Content-Length")
        let finished = try await DriveTransport.send(put, session: http, maxBytes: 16384,
                                                     upload: encrypted.url, progress: meter)
        struct Receipt: Decodable { let id, size: String }
        guard let result = try? JSONDecoder().decode(Receipt.self, from: finished.data),
              DriveEnvelope.validID(result.id), result.size == String(bytes)
        else { throw PhoneError("incomplete") }
        await meter.complete()
        return DropFile(id: result.id, name: metadata.name, size: metadata.size, ts: metadata.ts)
    }

    private final class ReadOperation: @unchecked Sendable {
        let coordinator = NSFileCoordinator(filePresenter: nil)
    }

    private func prepare(_ url: URL, label: String, progress: TransferProgress)
        async throws -> (DriveEnvelope.Metadata, Download) {
        // Providers may block while fetching the original. Hold file access only
        // during staging and stream the encrypted result to Drive afterwards.
        let op = ReadOperation()
        let job = Task.detached(priority: .userInitiated) { () throws -> (DriveEnvelope.Metadata, Download) in
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            try Task.checkCancellation()
            return try FolderTransfer.read(url, via: op.coordinator, options: .withoutChanges) { source in
                var current = source
                current.removeAllCachedResourceValues()
                let entry = try FolderTransfer.entry(current)
                let name = entry.name.precomposedStringWithCanonicalMapping
                let info = DriveEnvelope.Metadata(name: name, size: entry.size, ts: Date().timeIntervalSince1970)
                guard info.valid else { throw PhoneError("invalid") }
                let sealed = try DriveEnvelope.transform(current, size: entry.size, label: label,
                                                         key: key, encrypt: true, progress: progress)
                return (info, sealed)
            }
        }
        return try await withTaskCancellationHandler(operation: { try await job.value }, onCancel: {
            job.cancel()
            op.coordinator.cancel()
        })
    }
}

/// Shared with the desktop. Each chunk has a fresh GCM nonce and authenticates
/// the direction, transfer identity, order and original file size.
enum DriveEnvelope {
    static let chunk = 1_048_576
    static func wireBytes(_ n: Int) -> Int { n + max(1, (n + chunk - 1) / chunk) * 28 }

    struct Metadata: Codable {
        let name: String
        let size: Int
        let ts: Double

        var valid: Bool {
            guard FolderTransfer.validName(name), name.utf8.count <= 225,
                  (0...FolderTransfer.limit).contains(size), (0...32_503_680_000).contains(ts),
                  !name.unicodeScalars.contains(where: {
                      (0x202a...0x202e).contains($0.value) || (0x2066...0x2069).contains($0.value)
                  }) else { return false }
            let base = name.split(separator: ".").first.map(String.init) ?? ""
            return base.trimmingCharacters(in: .whitespaces) == base
        }
    }

    static func validID(_ text: String) -> Bool {
        (1...256).contains(text.utf8.count) && text.utf8.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 95
        }
    }
    static func hexID(_ text: String) -> Bool {
        text.utf8.count == 32 && text.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }
    static func openMetadata(_ text: String, label: String, key: Data) throws -> Metadata {
        guard key.count == 32, text.utf8.count <= 2048, let data = Data(base64Encoded: text),
              let box = try? AES.GCM.SealedBox(combined: data),
              let raw = try? AES.GCM.open(box, using: SymmetricKey(data: key),
                                          authenticating: Data((label + ":meta").utf8)),
              let metadata = try? JSONDecoder().decode(Metadata.self, from: raw), metadata.valid
        else { throw PhoneError("invalid") }
        return metadata
    }
    static func sealMetadata(_ metadata: Metadata, label: String, key: Data) throws -> String {
        guard metadata.valid, key.count == 32 else { throw PhoneError("invalid") }
        let raw = try JSONEncoder().encode(metadata)
        let box = try AES.GCM.seal(raw, using: SymmetricKey(data: key),
                                   authenticating: Data((label + ":meta").utf8))
        guard let data = box.combined else { throw PhoneError("invalid") }
        return data.base64EncodedString()
    }

    static func temp() throws -> Download {
        let folder = Download.folder
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let url = folder.appendingPathComponent(UUID().uuidString + ".partial")
        try Data().write(to: url, options: [.withoutOverwriting, .completeFileProtection])
        return Download(url)
    }

    static func transform(_ input: URL, size: Int, label: String, key: Data, encrypt: Bool,
                          progress: TransferProgress? = nil) throws -> Download {
        guard (0...FolderTransfer.limit).contains(size), key.count == 32 else { throw PhoneError("invalid") }
        let sourceFD = open(input.path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW)
        guard sourceFD >= 0 else { throw PhoneError("local_file") }
        let source = FileHandle(fileDescriptor: sourceFD, closeOnDealloc: true)
        defer { try? source.close() }
        var facts = stat()
        guard fstat(sourceFD, &facts) == 0, (facts.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              facts.st_nlink == 1, facts.st_size == (encrypt ? size : wireBytes(size))
        else { throw PhoneError("incomplete") }
        let result = try temp()
        let out = try FileHandle(forWritingTo: result.url)
        defer { try? out.close() }
        let secret = SymmetricKey(data: key)
        var offset = 0
        repeat {
            try Task.checkCancellation()
            let count = min(chunk, size - offset)
            let expected = encrypt ? count : count + 28
            try autoreleasepool {
                let block = expected == 0 ? Data() : (try source.read(upToCount: expected) ?? Data())
                guard block.count == expected else { throw PhoneError("incomplete") }
                let aad = Data("\(label):\(offset / chunk):\(size)".utf8)
                if encrypt {
                    let box = try AES.GCM.seal(block, using: secret, authenticating: aad)
                    guard let sealed = box.combined else { throw PhoneError("invalid") }
                    try out.write(contentsOf: sealed)
                } else {
                    guard let box = try? AES.GCM.SealedBox(combined: block),
                          let plain = try? AES.GCM.open(box, using: secret, authenticating: aad)
                    else { throw PhoneError("invalid") }
                    try out.write(contentsOf: plain)
                }
            }
            offset += count
            // The local encryption or verification pass accounts for 10%.
            progress?.report(Int64(max(1, offset)), of: Int64(max(1, size)), range: encrypt ? 0...10 : 90...99)
        } while offset < size
        guard (try source.read(upToCount: 1))?.isEmpty ?? true else { throw PhoneError("incomplete") }
        try FolderTransfer.verifyUnchanged(sourceFD, from: facts)
        try out.synchronize()
        try out.close()
        return result
    }
}

/// Reuse one ephemeral connection pool for foreground polling and transfers.
/// A serial delegate receives chunks and stops oversized responses even when
/// Content-Length is missing. No cookie jar, cache or automatic redirection.
final class DriveTransport: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    static let shared = makeSession()

    static func makeSession(protocols: [AnyClass]? = nil) -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        if let protocols { config.protocolClasses = protocols }
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.waitsForConnectivity = false
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 1800
        config.httpMaximumConnectionsPerHost = 4
        return URLSession(configuration: config, delegate: DriveTransport(), delegateQueue: nil)
    }

    struct Reply {
        let data: Data
        let response: HTTPURLResponse
    }

    private final class Sink {
        let maximum: Int
        let output: FileHandle?
        let progress: TransferProgress?
        let result = AsyncThrowingStream<Reply, Error>.makeStream()
        var data = Data()
        var count = 0
        var failure: PhoneError?

        init(maximum: Int, output: URL?, progress: TransferProgress?) throws {
            self.maximum = maximum
            self.progress = progress
            self.output = try output.map { try FileHandle(forWritingTo: $0) }
        }
    }

    private let lock = NSLock()
    private var pending: [Int: Sink] = [:]

    private func attach(_ sink: Sink, to task: URLSessionTask) {
        lock.lock()
        defer { lock.unlock() }
        pending[task.taskIdentifier] = sink
    }

    private func sink(for task: URLSessionTask, remove: Bool = false) -> Sink? {
        lock.lock()
        defer { lock.unlock() }
        if remove { return pending.removeValue(forKey: task.taskIdentifier) }
        return pending[task.taskIdentifier]
    }

    static func send(_ request: URLRequest, session: URLSession, maxBytes: Int, output: URL? = nil,
                     upload: URL? = nil, progress: TransferProgress? = nil) async throws -> Reply {
        try Task.checkCancellation()
        guard let delegate = session.delegate as? DriveTransport else { throw PhoneError("invalid") }
        let task: URLSessionTask
        let sink = try Sink(maximum: maxBytes, output: output, progress: progress)
        if let upload { task = session.uploadTask(with: request, fromFile: upload) }
        else { task = session.dataTask(with: request) }
        delegate.attach(sink, to: task)
        return try await withTaskCancellationHandler(operation: {
            task.resume()
            for try await reply in sink.result.stream {
                try Task.checkCancellation()
                return reply
            }
            throw CancellationError()
        }, onCancel: { task.cancel() })
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                    completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
        guard let sink = sink(for: dataTask), let http = response as? HTTPURLResponse
        else { completionHandler(.cancel); return }
        switch http.statusCode {
        case 200, 201:
            if response.expectedContentLength > sink.maximum { sink.failure = PhoneError("too_large") }
        case 401: sink.failure = PhoneError("drive_auth")
        case 403: break // Inspect a bounded error body to distinguish missing scope and quota.
        case 404: sink.failure = PhoneError("missing")
        case 429, 507: sink.failure = PhoneError("drive_quota")
        case 300...399: sink.failure = PhoneError("trust")
        default: sink.failure = PhoneError("cloud_offline")
        }
        completionHandler(sink.failure == nil ? .allow : .cancel)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard let sink = sink(for: dataTask), sink.failure == nil else { return }
        let forbidden = (dataTask.response as? HTTPURLResponse)?.statusCode == 403
        let maximum = forbidden ? 16384 : sink.maximum
        guard data.count <= maximum - sink.count else {
            sink.failure = PhoneError("too_large")
            dataTask.cancel()
            return
        }
        sink.count += data.count
        if let out = sink.output, !forbidden {
            do { try out.write(contentsOf: data) }
            catch { sink.failure = PhoneError("storage"); dataTask.cancel(); return }
            sink.progress?.report(Int64(sink.count), of: Int64(sink.maximum), range: 0...90)
        } else {
            sink.data.append(data)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64,
                    totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        guard let meter = sink(for: task)?.progress else { return }
        let length = task.originalRequest?.value(forHTTPHeaderField: "Content-Length")
        let total = length.flatMap { Int64($0) } ?? totalBytesExpectedToSend
        meter.report(totalBytesSent, of: total, range: 10...99)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let sink = sink(for: task, remove: true) else { return }
        do {
            try sink.output?.close()
            if let failure = sink.failure { throw failure }
            guard error == nil, let response = task.response as? HTTPURLResponse
            else { throw PhoneError("cloud_offline") }
            if response.statusCode == 403 {
                let body = String(decoding: sink.data, as: UTF8.self).lowercased()
                let quota = body.contains("quota") || body.contains("limit")
                throw PhoneError(quota ? "drive_quota" : "drive_auth")
            }
            guard [200, 201].contains(response.statusCode) else { throw PhoneError("invalid") }
            if sink.output != nil && sink.count != sink.maximum { throw PhoneError("incomplete") }
            sink.result.continuation.yield(Reply(data: sink.data, response: response))
            sink.result.continuation.finish()
        } catch {
            sink.result.continuation.finish(throwing: error)
        }
    }
}
