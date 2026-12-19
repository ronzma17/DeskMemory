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

    init(_ archive: Archive) {
        self.archive = archive
        byID = Dictionary(uniqueKeysWithValues: archive.items.enumerated().map { ($1.rowID, $0) })
        text = archive.items.map { record in
            var fields = [record.title, record.app, record.text]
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
        let category = kind == "timeline" ? "screen" : kind
        let first = max(0, min(archive.items.count, Int(cursor) ?? 0))
        var result: [Record] = []
        for i in first..<archive.items.count {
            let record = archive.items[i]
            if category != "all" && category != record.kind { continue }
            if let range, record.ts < range.start.timeIntervalSince1970 || record.ts >= range.end.timeIntervalSince1970 { continue }
            if !word.isEmpty && text[i].range(of: word) == nil { continue }
            if result.count == 24 { return RecordPage(items: result, next: String(i)) }
            result.append(record)
        }
        return RecordPage(items: result, next: "")
    }
}

private struct LocalCopy: Codable {
    let keyID: String
    let bytes: Data
    let bookmark: Data?
    let folder: Bool
    var channel: String? = nil
    var driveVersion: String? = nil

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
    }

    static func fromProvider(_ picked: URL, id: String) throws -> LocalCopy {
        let scoped = picked.startAccessingSecurityScopedResource()
        defer { if scoped { picked.stopAccessingSecurityScopedResource() } }
        let facts = try picked.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard facts.isSymbolicLink != true else { throw PhoneError("invalid") }
        let folder = facts.isDirectory == true
        let file = folder ? picked.appendingPathComponent("DeskMemory.dmsnap") : picked
        let bookmark = try? picked.bookmarkData(options: .minimalBookmark, includingResourceValuesForKeys: nil,
                                                relativeTo: nil)
        var issue: NSError?
        var result: Result<Data, Error>?
        NSFileCoordinator().coordinate(readingItemAt: file, options: [], error: &issue) { input in
            result = Result {
                let v = try input.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
                guard v.isRegularFile == true, v.isSymbolicLink != true,
                      (v.fileSize ?? 0) <= Archive.maxFile else { throw PhoneError("invalid") }
                let handle = try FileHandle(forReadingFrom: input)
                defer { try? handle.close() }
                return try handle.read(upToCount: Archive.maxFile + 1) ?? Data()
            }
        }
        if let issue { throw issue }
        guard let result else { throw PhoneError("local_file") }
        return LocalCopy(keyID: id, bytes: try result.get(), bookmark: bookmark, folder: folder)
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

    func viewed(in files: [DropFile]) -> Set<String> {
        guard let bytes = try? Data(contentsOf: url), bytes.count < 65536,
              let viewed = try? PropertyListDecoder().decode([Data].self, from: bytes) else { return [] }
        let known = Set(viewed)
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
    var bookmark: Data? { local.bookmark }
    var isCloud: Bool { local.channel != nil }
    var inboxHistory: InboxHistory { InboxHistory(pair: local.keyID) }
    var hasFolder: Bool { isCloud || (local.folder && bookmark != nil) }
    var session: SessionInfo {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return SessionInfo(name: index.archive.name, ai: false, today: f.string(from: date),
                           maxBytes: 512 * 1024 * 1024, expires: 0, tzOffset: index.archive.tzOffset)
    }
    let inboxCache: InboxCache
    private init(_ copy: LocalCopy, _ contents: OfflineIndex) {
        local = copy
        index = contents
        inboxCache = InboxCache(pair: copy.keyID)
    }

    static var hasSavedSession: Bool { FileManager.default.fileExists(atPath: LocalCopy.url.path) }

    static func open(_ url: URL, key qr: String) async throws -> Snapshot {
        guard qr.hasPrefix("dmsnap1:"), let key = Data(base64Encoded: String(qr.dropFirst(8))),
              key.count == 32 else { throw PhoneError("qr") }
        do {
            let expected = generation
            let (copy, content, staged, old) = try await Task.detached(priority: .userInitiated) {
                let copy = try LocalCopy.fromProvider(url, id: UUID().uuidString)
                let data = try Archive.decode(copy.bytes, key: key)
                return (copy, OfflineIndex(data), try copy.stage(), try? LocalCopy.read())
            }.value
            try Task.checkCancellation()
            guard expected == generation else { throw CancellationError() }
            try copy.storeKey(key)
            do { try staged.publish() } catch { copy.clearKey(); throw error }
            generation = UUID()
            old?.clearKey()
            try? FileManager.default.removeItem(at: InboxHistory.file)
            if old?.channel != nil { DriveLogin.shared.forget() }
            return Snapshot(copy, content)
        } catch is CryptoKitError { throw PhoneError("qr") }
        catch is CocoaError { throw PhoneError("local_file") }
    }

    static func cloudPair(_ qr: String) throws -> (String, Data) {
        let parts = qr.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0] == "dmcloud1", DriveEnvelope.hexID(String(parts[1])),
              let key = Data(base64Encoded: String(parts[2])), key.count == 32 else { throw PhoneError("qr") }
        return (String(parts[1]), key)
    }

    static func openCloud(_ qr: String) async throws -> Snapshot {
        let (channel, key) = try cloudPair(qr)
        let expected = generation
        let auth = DriveLogin.shared
        let token = try await auth.authorize()
        defer { auth.discard(accessToken: token) }
        let remote = PhoneDrive(channel: channel, key: key, token: token)
        guard let result = try await remote.snapshot(ifChanged: nil) else { throw PhoneError("drive_missing") }
        guard expected == generation else { throw CancellationError() }
        return try await installCloud(channel: channel, key: key, bytes: result.bytes, version: result.version) { save in
            try auth.accept(accessToken: token, publish: save)
        }
    }

    static func installCloud(channel: String, key: Data, bytes: Data, version: String,
                             commit: (() throws -> Void) throws -> Void) async throws -> Snapshot {
        let expected = generation
        let copy = LocalCopy(keyID: UUID().uuidString, bytes: bytes, bookmark: nil, folder: false,
                             channel: channel, driveVersion: version)
        let (index, staged, old) = try await Task.detached(priority: .userInitiated) {
            let archive = try Archive.decode(bytes, key: key)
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
        guard let channel = local.channel else { throw PhoneError("drive_missing") }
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
        guard !refreshing, bookmark != nil || isCloud else { return false }
        refreshing = true
        defer { refreshing = false }
        let existing = local
        let expected = Self.generation
        do {
            var fetched: LocalCopy?
            if let channel = existing.channel {
                let remote = try await withDrive { try await $0.snapshot(ifChanged: existing.driveVersion) }
                guard let remote else { problem = nil; return false }
                fetched = LocalCopy(keyID: existing.keyID, bytes: remote.bytes, bookmark: nil,
                                    folder: false, channel: channel, driveVersion: remote.version)
            }
            let replacement = try await Task.detached(priority: .utility) { [fetched] () throws -> (LocalCopy, OfflineIndex, StagedArchive)? in
                let new: LocalCopy
                if let fetched { new = fetched }
                else if let bookmark = existing.bookmark {
                    var stale = false
                    let url = try URL(resolvingBookmarkData: bookmark, options: [.withoutUI],
                                      relativeTo: nil, bookmarkDataIsStale: &stale)
                    new = try LocalCopy.fromProvider(url, id: existing.keyID)
                } else { throw PhoneError("folder_access") }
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
        } catch {
            problem = wording("Couldn’t update. Searching the saved copy.", "同步暂未完成，仍可搜索上次保存的记录。")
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
