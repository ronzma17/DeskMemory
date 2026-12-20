import Foundation
import CryptoKit

/// A bounded, device-only inbox. A pair owns one directory, removed with the
/// offline copy. Keep the original name only inside a protected metadata file.
/// Large copies and eviction run on this actor, never on the UI executor.
actor InboxCache {
    private struct Entry: Codable {
        let file: DropFile
        let saved: Date
    }

    private let root: URL
    private let maxBytes: Int
    private let maxCount: Int
    private static let lifetime: TimeInterval = 7 * 86400

    private static func digest(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func directory(_ pair: String, _ parent: URL?) -> URL {
        let base = parent ?? InboxHistory.file.deletingLastPathComponent()
        return base.appendingPathComponent("inbox-" + digest(pair), isDirectory: true)
    }

    init(pair: String, parent: URL? = nil, maxBytes: Int = 1024 * 1024 * 1024, maxCount: Int = 100) {
        var path = Self.directory(pair, parent)
        try? FileManager.default.createDirectory(at: path, withIntermediateDirectories: true,
                                                attributes: [.protectionKey: FileProtectionType.complete])
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try? path.setResourceValues(flags)
        self.root = path
        self.maxBytes = maxBytes
        self.maxCount = maxCount
    }

    static func remove(pair: String, parent: URL? = nil) {
        try? FileManager.default.removeItem(at: directory(pair, parent))
    }

    private nonisolated func location(_ file: DropFile) -> URL {
        let key = Self.digest("\(file.id.utf8.count):\(file.id):\(file.size):\(file.ts.bitPattern):\(file.name)")
        return root.appendingPathComponent(key, isDirectory: true)
    }

    private nonisolated func valid(_ file: DropFile) -> Bool {
        !file.id.isEmpty && file.id.utf8.count <= 512 && file.ts.isFinite &&
        (0...FolderTransfer.limit).contains(file.size) && FolderTransfer.validName(file.name)
    }

    private nonisolated func regular(_ url: URL, _ size: Int) -> Bool {
        guard let facts = try? url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .isSymbolicLinkKey])
        else { return false }
        return facts.isRegularFile == true && facts.isSymbolicLink == false && facts.fileSize == size
    }

    private nonisolated func read(_ folder: URL) -> Entry? {
        guard let info = try? folder.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
              info.isDirectory == true, info.isSymbolicLink == false,
              let data = try? Data(contentsOf: folder.appendingPathComponent("info")),
              let entry = try? PropertyListDecoder().decode(Entry.self, from: data),
              valid(entry.file), location(entry.file).lastPathComponent == folder.lastPathComponent,
              Date().timeIntervalSince(entry.saved) < Self.lifetime,
              regular(folder.appendingPathComponent("data"), entry.file.size)
        else { return nil }
        return entry
    }

    nonisolated func available(_ file: DropFile) -> Bool {
        read(location(file))?.file == file
    }

    func list() -> [DropFile] {
        let fm = FileManager.default
        guard let paths = try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        else { return [] }
        var entries = [Entry]()
        for path in paths {
            if let entry = read(path) { entries.append(entry) }
            else { try? fm.removeItem(at: path) }
        }
        var bytes = 0
        var keep = [DropFile]()
        for entry in entries.sorted(by: { $0.saved > $1.saved }) {
            let file = entry.file
            guard keep.count < maxCount, bytes + file.size <= maxBytes else {
                try? fm.removeItem(at: location(file))
                continue
            }
            bytes += file.size
            keep.append(file)
        }
        return keep.sorted { $0.ts > $1.ts }
    }

    func store(_ file: DropFile, from url: URL) throws {
        try Task.checkCancellation()
        guard valid(file), url.isFileURL, file.size <= maxBytes, regular(url, file.size)
        else { throw PhoneError("invalid") }
        if available(file) { return }
        let fm = FileManager.default
        let staged = root.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let target = location(file)
        do {
            // Never re-create a revoked pair during an in-flight download.
            try fm.createDirectory(at: staged, withIntermediateDirectories: false,
                                   attributes: [.protectionKey: FileProtectionType.complete])
            defer { try? fm.removeItem(at: staged) }
            let data = staged.appendingPathComponent("data")
            try fm.copyItem(at: url, to: data)
            try fm.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: data.path)
            guard regular(data, file.size) else { throw PhoneError("incomplete") }
            let info = try PropertyListEncoder().encode(Entry(file: file, saved: Date()))
            try info.write(to: staged.appendingPathComponent("info"), options: [.atomic, .completeFileProtection])
            try Task.checkCancellation()
            if fm.fileExists(atPath: target.path) { try fm.removeItem(at: target) }
            try fm.moveItem(at: staged, to: target)
            _ = list()
            guard available(file) else { throw PhoneError("storage") }
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            throw PhoneError("storage")
        }
    }

    func retrieve(_ file: DropFile) throws -> URL? {
        try Task.checkCancellation()
        guard available(file) else { return nil }
        let fm = FileManager.default
        let copy = Download(Download.folder.appendingPathComponent(UUID().uuidString))
        try fm.createDirectory(at: Download.folder, withIntermediateDirectories: true)
        try fm.copyItem(at: location(file).appendingPathComponent("data"), to: copy.url)
        try Task.checkCancellation()
        guard regular(copy.url, file.size), available(file) else { return nil }
        return try copy.stage(named: file.name)
    }
}
