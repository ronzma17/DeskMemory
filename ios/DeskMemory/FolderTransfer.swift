import Foundation
import CryptoKit
import Darwin

/// One producer operation may run across a provider queue and URLSession's
/// delegate queue. Keep one pending UI callback, drop stale progress after an
/// error or cancellation, and reserve 100% for the verified final result.
final class TransferProgress: @unchecked Sendable {
    private let callback: ProgressUpdate
    private let lock = NSLock()
    private var latest = 0
    private var scheduled = false
    private var closed = false
    private var lastUpdate: ContinuousClock.Instant?

    init(_ callback: @escaping ProgressUpdate) { self.callback = callback }

    func report(_ bytes: Int64, of total: Int64, range: ClosedRange<Int> = 0...99) {
        guard bytes > 0, total > 0 else { return }
        let fraction = Double(min(bytes, total)) / Double(total)
        let value = min(99, range.lowerBound + Int(fraction * Double(range.upperBound - range.lowerBound)))
        lock.lock()
        defer { lock.unlock() }
        guard !closed, value > latest else { return }
        latest = value
        guard !scheduled else { return }
        let now = ContinuousClock.now
        if let lastUpdate, value < 99, lastUpdate.duration(to: now) < .milliseconds(80) { return }
        lastUpdate = now
        scheduled = true
        Task { @MainActor [weak self] in self?.publish() }
    }

    @MainActor private func publish() {
        lock.lock()
        let value = closed ? nil : latest
        scheduled = false
        lock.unlock()
        if let value { callback(Double(value) / 100) }
    }

    @discardableResult func close() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        let active = !closed
        closed = true
        return active
    }

    @MainActor func complete() {
        if close() && !Task.isCancelled { callback(1) }
    }
}

// Local file validation for Google Drive uploads and the offline inbox.
// No persistent bookmarks or provider folders are opened here.
enum FolderTransfer {
    static let limit = 512 * 1024 * 1024
    private static let keys: Set<URLResourceKey> = [
        .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey, .contentModificationDateKey
    ]

    static func read<T>(_ url: URL, via coordinator: NSFileCoordinator, options: NSFileCoordinator.ReadingOptions,
                        body: (URL) throws -> T) throws -> T {
        var result: Result<T, Error>?
        var error: NSError?
        coordinator.coordinate(readingItemAt: url, options: options, error: &error) { actual in
            result = Result { try body(actual) }
        }
        guard let result else { throw PhoneError("local_file") }
        return try result.get()
    }

    static func validName(_ name: String) -> Bool {
        guard !name.isEmpty, name.utf8.count <= 240, !name.hasPrefix("."),
              name == name.trimmingCharacters(in: .whitespacesAndNewlines), !name.hasSuffix("."),
              name.rangeOfCharacter(from: CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)) == nil
        else { return false }
        let base = name.split(separator: ".").first.map(String.init) ?? ""
        return base.uppercased().range(of: "^(CON|AUX|NUL|PRN|COM[0-9]|LPT[0-9])$", options: .regularExpression) == nil
    }

    static func entry(_ url: URL) throws -> DropFile {
        let name = url.lastPathComponent
        let values = try url.resourceValues(forKeys: keys)
        guard validName(name), values.isRegularFile == true, values.isSymbolicLink != true,
              let bytes = values.fileSize, bytes >= 0 else { throw PhoneError("local_file") }
        guard bytes <= limit else { throw PhoneError("too_large") }
        let stamp = values.contentModificationDate?.timeIntervalSince1970 ?? 0
        let identity = [name, String(bytes), String(stamp.bitPattern)].joined(separator: "\u{0}")
        let id = Data(SHA256.hash(data: Data(identity.utf8))).base64EncodedString()
        return DropFile(id: id, name: name, size: bytes, ts: stamp)
    }

    static func verifyUnchanged(_ fd: Int32, from start: stat) throws {
        var end = stat()
        guard fstat(fd, &end) == 0, end.st_size == start.st_size, end.st_nlink == 1,
              end.st_mtimespec.tv_sec == start.st_mtimespec.tv_sec,
              end.st_mtimespec.tv_nsec == start.st_mtimespec.tv_nsec else { throw PhoneError("incomplete") }
    }
}
