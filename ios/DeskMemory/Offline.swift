import Foundation
import Compression
import CryptoKit
import Security
import Darwin

// Only the bounded, filtered export is readable here. This key has no access to
// SQLCipher, the desktop screenshots, relay credentials, or Drive backups.
struct Archive: Decodable {
    let created: Double
    let name: String
    let tzOffset: Int
    let items: [Record]
    let images: [String: Data]
    // Older encrypted exports have no preference. Never a token or endpoint.
    var askModel: String? = nil

    static let magic = Data("DMSNAP1\n".utf8)
    static let maxFile = 17 * 1024 * 1024

    static func decode(_ bytes: Data, key: Data) throws -> Archive {
        guard key.count == 32, (41...maxFile).contains(bytes.count), bytes.starts(with: magic) else {
            throw PhoneError("invalid")
        }
        let header = bytes.prefix(12)
        let length = header.suffix(4).reduce(0) { $0 * 256 + Int($1) }
        guard (1...16 * 1024 * 1024).contains(length) else { throw PhoneError("too_large") }
        let encrypted = try AES.GCM.SealedBox(combined: bytes.dropFirst(12))
        let compressed = try AES.GCM.open(encrypted, using: SymmetricKey(data: key), authenticating: header)
        guard !compressed.isEmpty else { throw PhoneError("invalid") }
        // An extra byte distinguishes a full, valid decode from truncation.
        var raw = Data(count: length + 1)
        let size = raw.withUnsafeMutableBytes { (output: UnsafeMutableRawBufferPointer) in
            compressed.withUnsafeBytes { (input: UnsafeRawBufferPointer) in
                compression_decode_buffer(output.bindMemory(to: UInt8.self).baseAddress!, output.count,
                                          input.bindMemory(to: UInt8.self).baseAddress!, input.count,
                                          nil, COMPRESSION_ZLIB)
            }
        }
        guard size == length else { throw PhoneError("invalid") }
        raw.removeLast()
        let result = try JSONDecoder().decode(Archive.self, from: raw)
        guard result.items.count <= 3000, result.images.count <= 48,
              Set(result.items.map(\.rowID)).count == result.items.count,
              (0...32_503_680_000).contains(result.created) else { throw PhoneError("invalid") }
        return result
    }
}

// Build a folded search string once on a worker. Short Chinese queries, pasted
// identifiers and substrings inside a chat work without any online service.
struct OfflineIndex {
    let archive: Archive
    let text: [Data]
    private let byID: [String: Int]
    private let sections: [String: [Int]]

    init(_ archive: Archive) {
        self.archive = archive
        byID = Dictionary(uniqueKeysWithValues: archive.items.enumerated().map { ($1.rowID, $0) })
        // Favorites and pinned chats follow the desktop's custom order. Keep
        // the general search, files and timeline in chronological order.
        var ordered: [String: [Int]] = [:]
        for kind in ["favorite", "chat"] {
            let rows = archive.items.indices.filter { archive.items[$0].matches(kind) }
            ordered[kind] = rows.sorted { left, right in
                let a = archive.items[left].sectionOrder ?? Int.max
                let b = archive.items[right].sectionOrder ?? Int.max
                return a == b ? left < right : a < b
            }
        }
        sections = ordered
        text = archive.items.map { record in
            var fields = [record.title, record.app, record.text]
            if let note = record.favoriteNote { fields.append(note) }
            for turn in record.turns ?? [] { fields.append(turn.q); fields.append(turn.answer) }
            return Data(Self.fold(fields.joined(separator: "\n")).utf8)
        }
    }

    static func fold(_ string: String) -> String {
        string.folding(options: [.caseInsensitive, .widthInsensitive, .diacriticInsensitive],
                       locale: Locale(identifier: "en_US_POSIX"))
    }

    func record(_ id: String) -> Record? { byID[id].map { archive.items[$0] } }

    func page(kind: String, q: String, day: String, cursor: String) -> RecordPage {
        var range: DateInterval?
        if !day.isEmpty {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.dateFormat = "yyyy-MM-dd"
            guard let value = formatter.date(from: day) else { return RecordPage(items: [], next: "") }
            range = Calendar(identifier: .gregorian).dateInterval(of: .day, for: value)
        }
        let word = Data(Self.fold(q.trimmingCharacters(in: .whitespacesAndNewlines)).utf8)
        let section = sections[kind]
        let count = section?.count ?? archive.items.count
        let first = max(0, min(count, Int(cursor) ?? 0))
        var result: [Record] = []
        for offset in first..<count {
            let i = section?[offset] ?? offset
            let record = archive.items[i]
            if !record.matches(kind) { continue }
            if let range, record.ts < range.start.timeIntervalSince1970 || record.ts >= range.end.timeIntervalSince1970 { continue }
            if !word.isEmpty && text[i].range(of: word) == nil { continue }
            if result.count == 24 { return RecordPage(items: result, next: String(offset)) }
            result.append(record)
        }
        return RecordPage(items: result, next: "")
    }
}

// Older offline copies also had a provider bookmark or a native container
// reference. Decode their encrypted bytes and key ID only. A missing Drive
// channel deliberately leaves these records and their inbox local-only.
private struct LocalCopy: Codable {
    let keyID: String
    let bytes: Data
    let channel: String?
    let driveVersion: String?

    static let url = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("DeskMemoryOffline", isDirectory: true).appendingPathComponent("records.plist")

    static func read() throws -> LocalCopy {
        try PropertyListDecoder().decode(LocalCopy.self, from: Data(contentsOf: url))
    }

    func stage() throws -> StagedArchive {
        var dir = Self.url.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        var properties = URLResourceValues()
        properties.isExcludedFromBackup = true
        try dir.setResourceValues(properties)
        let writer = PropertyListEncoder()
        writer.outputFormat = .binary
        let staged = StagedArchive(in: dir)
        try writer.encode(self).write(to: staged.url, options: [.atomic, .completeFileProtection])
        return staged
    }

    private var item: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "com.mydeskmemory.companion.offline.v1",
         kSecAttrAccount as String: keyID,
         kSecAttrSynchronizable as String: false]
    }

    func storeKey(_ key: Data) throws {
        var add = item
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        add[kSecValueData as String] = key
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw PhoneError("keychain") }
    }

    func key() throws -> Data {
        var query = item
        query[kSecReturnData as String] = true
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let key = result as? Data, key.count == 32 else { throw PhoneError("keychain") }
        return key
    }

    func clearKey() {
        SecItemDelete(item as CFDictionary)
        InboxCache.remove(pair: keyID)
        ChatScope.remove(pair: keyID)
        try? ComputerAlias(pair: keyID).write(nil)
    }
}

// Prepare all multi-megabyte writes off the UI thread. Only the final
// same-directory rename can publish a verified copy. Cancellation, removal,
// an out-of-order download, or a changed profile discards the staged data.
private final class StagedArchive: @unchecked Sendable {
    let url: URL
    init(in directory: URL) { url = directory.appendingPathComponent(UUID().uuidString + ".partial") }

    @MainActor func publish() throws {
        guard Darwin.rename(url.path, LocalCopy.url.path) == 0 else { throw PhoneError("storage") }
    }

    deinit { try? FileManager.default.removeItem(at: url) }
}

// Remember just the fingerprints visible on the last visit to Transfer.
// The random per-pair ID changes on a new pairing, even on the same phone.
// Do not store the original filename, Drive ID, or a copy of the payload.
struct InboxHistory {
    let pair: String
    let url: URL

    init(pair: String, url: URL? = nil) {
        self.pair = pair
        self.url = url ?? Self.file
    }

    static var file: URL {
        LocalCopy.url.deletingLastPathComponent().appendingPathComponent("viewed.plist")
    }

    private func fingerprint(_ id: String) -> Data {
        Data(SHA256.hash(data: Data((pair + ":" + id).utf8)))
    }

    func remember(_ files: [DropFile]) {
        let viewed = files.prefix(500).map { fingerprint($0.id) }
        guard let bytes = try? PropertyListEncoder().encode(viewed) else { return }
        try? bytes.write(to: url, options: [.atomic, .completeFileProtection])
    }

    private var fingerprints: [Data] {
        guard let bytes = try? Data(contentsOf: url), bytes.count < 65536,
              let viewed = try? PropertyListDecoder().decode([Data].self, from: bytes) else { return [] }
        return viewed
    }

    var hasViewedFiles: Bool { fingerprints.contains { $0.count == 32 } }

    func viewed(in files: [DropFile]) -> Set<String> {
        guard !files.isEmpty else { return [] }
        let known = Set(fingerprints)
        return Set(files.compactMap { known.contains(fingerprint($0.id)) ? $0.id : nil })
    }
}

@MainActor
final class Snapshot {
    private static var generation = UUID()
    private var local: LocalCopy
    private var index: OfflineIndex
    private var refreshing = false
    private(set) var problem: String?
    var date: Date { Date(timeIntervalSince1970: index.archive.created) }
    var desktopAskModel: String? { index.archive.askModel }
    var isCloud: Bool { local.channel != nil }
    var inboxHistory: InboxHistory { InboxHistory(pair: local.keyID) }
    var chatContext: (scope: ChatScope?, records: [Record]) {
        let copy = local
        let scope = ChatScope(pair: copy.keyID) {
            HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: try copy.key()),
                                   salt: Data(copy.keyID.utf8),
                                   info: Data("DeskMemory iPhone local chats v1".utf8), outputByteCount: 32)
        }
        return (scope, index.archive.items)
    }
    var session: SessionInfo {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return SessionInfo(name: index.archive.name, today: f.string(from: date),
                           maxBytes: 512 * 1024 * 1024)
    }
    let inboxCache: InboxCache
    private init(_ copy: LocalCopy, _ contents: OfflineIndex) {
        local = copy
        index = contents
        inboxCache = InboxCache(pair: copy.keyID)
    }

    static var hasSavedSession: Bool { FileManager.default.fileExists(atPath: LocalCopy.url.path) }

    static func cloudPair(_ qr: String) throws -> (String, Data) {
        guard qr.utf8.count <= 1024 else { throw PhoneError("qr") }
        // Retired folder, native cloud and desktop invitations cannot start authorization.
        if qr.hasPrefix("dmicloud1:") || qr.hasPrefix("dmsnap1:") || qr.hasPrefix("{") {
            throw PhoneError("drive_required")
        }
        let parts = qr.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0] == "dmcloud1", DriveEnvelope.hexID(String(parts[1])),
              parts[2].utf8.count == 44, let key = Data(base64Encoded: String(parts[2])),
              key.count == 32, key.base64EncodedString() == parts[2] else { throw PhoneError("qr") }
        return (String(parts[1]), key)
    }

    static func openCloud(_ qr: String) async throws -> Snapshot {
        let (channel, key) = try cloudPair(qr)
        let expected = generation
        let auth = DriveLogin.shared
        let token = try await auth.authorize()
        defer { auth.discard(accessToken: token) }
        let remote = PhoneDrive(channel: channel, key: key, token: token)
        let result = try await auth.fetchFirstSnapshot(remote)
        guard expected == generation else { throw CancellationError() }
        let opened = try await installCloud(channel: channel, key: key, bytes: result.bytes, version: result.version) { save in
            try auth.accept(accessToken: token, publish: save)
        }
        Task { try? await remote.acknowledgeImport() }
        return opened
    }

    static func installCloud(channel: String, key: Data, bytes: Data, version: String,
                             commit: (() throws -> Void) throws -> Void) async throws -> Snapshot {
        guard DriveEnvelope.hexID(channel) else { throw PhoneError("qr") }
        let copy = LocalCopy(keyID: UUID().uuidString, bytes: bytes, channel: channel, driveVersion: version)
        let expected = generation
        let (index, staged, old) = try await Task.detached(priority: .userInitiated) {
            let archive = try Archive.decode(copy.bytes, key: key)
            let previous = try? LocalCopy.read()
            if let previous, previous.channel == channel,
               let saved = try? Archive.decode(previous.bytes, key: key), saved.created > archive.created {
                throw PhoneError("invalid")
            }
            return (OfflineIndex(archive), try copy.stage(), previous)
        }.value
        try Task.checkCancellation()
        guard generation == expected else { throw CancellationError() }
        try copy.storeKey(key)
        do { try commit { try staged.publish() } }
        catch { copy.clearKey(); throw error }
        generation = UUID()
        old?.clearKey()
        try? FileManager.default.removeItem(at: InboxHistory.file)
        return Snapshot(copy, index)
    }

    func withDrive<T>(_ operation: (PhoneDrive) async throws -> T) async throws -> T {
        guard let channel = local.channel, DriveEnvelope.hexID(channel) else { throw PhoneError("drive_required") }
        let id = local.keyID
        let auth = DriveLogin.shared
        let token = try await auth.token()
        guard id == local.keyID else { throw CancellationError() }
        let key = try local.key()
        do {
            return try await operation(PhoneDrive(channel: channel, key: key, token: token))
        } catch let issue as PhoneError where issue.code == "drive_auth" {
            auth.invalidateAccessToken()
            throw issue
        }
    }

    static func resume() async throws -> Snapshot? {
        guard hasSavedSession else { return nil }
        let (copy, content) = try await Task.detached(priority: .userInitiated) {
            let copy = try LocalCopy.read()
            return (copy, OfflineIndex(try Archive.decode(copy.bytes, key: copy.key())))
        }.value
        return Snapshot(copy, content)
    }

    static func remove() {
        generation = UUID()
        let saved = try? LocalCopy.read()
        saved?.clearKey()
        if saved?.channel != nil { DriveLogin.shared.forget() }
        try? FileManager.default.removeItem(at: InboxHistory.file)
        try? FileManager.default.removeItem(at: LocalCopy.url)
    }

    func refresh() async -> Bool {
        await refresh { version in
            try await self.withDrive { try await $0.snapshot(ifChanged: version) }
        }
    }

    func refresh(fetch: (String?) async throws -> (bytes: Data, version: String)?) async -> Bool {
        guard let channel = local.channel, !refreshing else { return false }
        refreshing = true
        defer { refreshing = false }
        let existing = local
        let expected = Self.generation
        do {
            let remote = try await fetch(existing.driveVersion)
            guard let remote else { problem = nil; return false }
            let new = LocalCopy(keyID: existing.keyID, bytes: remote.bytes,
                                channel: channel, driveVersion: remote.version)
            let replacement = try await Task.detached(priority: .utility) { () throws -> (LocalCopy, OfflineIndex, StagedArchive)? in
                guard new.bytes != existing.bytes else { return nil }
                let data = try Archive.decode(new.bytes, key: existing.key())
                guard (try LocalCopy.read()).keyID == new.keyID else { throw CancellationError() }
                return (new, OfflineIndex(data), try new.stage())
            }.value
            problem = nil
            guard let (copy, content, staged) = replacement else { return false }
            // Never roll back the cache or resurrect a disconnected profile.
            guard content.archive.created > index.archive.created,
                  Self.generation == expected else { throw PhoneError("invalid") }
            try Task.checkCancellation()
            try staged.publish()
            Self.generation = UUID()
            local = copy
            index = content
            return true
        } catch is CancellationError { return false }
        catch let issue as PhoneError where ["drive_auth", "drive_config", "drive_quota"].contains(issue.code) {
            problem = issue.localizedDescription
            return false
        } catch {
            problem = wording("Sync will retry automatically. Saved records are still available.", "将自动重试同步，仍可搜索上次保存的记录。")
            return false
        }
    }

    func list(kind: String, q: String, day: String, cursor: String) async -> RecordPage {
        let current = index
        return await Task.detached(priority: .userInitiated) {
            current.page(kind: kind, q: q, day: day, cursor: cursor)
        }.value
    }

    func evidence(_ question: String) async -> [Record] {
        let current = index
        let job = Task.detached(priority: .userInitiated) {
            current.evidence(for: question)
        }
        return await withTaskCancellationHandler(operation: { await job.value }, onCancel: { job.cancel() })
    }

    func detail(_ record: Record) throws -> Record {
        guard let found = index.record(record.rowID) else { throw PhoneError("missing") }
        return found
    }

    func image(_ record: Record, thumb: Bool) throws -> Data {
        guard let data = index.archive.images[record.rowID] else { throw PhoneError("missing") }
        return data
    }
}
