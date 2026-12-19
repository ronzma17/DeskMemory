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

// Only cancel() crosses executor boundaries. A fresh coordinator handles a
// single operation on one worker, with cancellation from its parent task.
final class FileOperation: @unchecked Sendable {
    let coordinator = NSFileCoordinator(filePresenter: nil)
    func cancel() { coordinator.cancel() }
}

// Native iCloud derives its folder from the verified QR channel. Only legacy
// Files-provider pairings need to resolve and acquire a security-scoped bookmark.
extension Snapshot {
    private func inFolder<T>(downloading: String? = nil,
                             _ body: @escaping (URL, NSFileCoordinator) throws -> T) async throws -> T {
        let native = iCloud
        let saved = bookmark
        guard hasFolder, native != nil || saved != nil else { throw PhoneError("folder_access") }
        let operation = FileOperation()
        let job = Task.detached(priority: .userInitiated) { () throws -> T in
            try Task.checkCancellation()
            let root: URL
            if let native {
                root = try native.folder()
                if let downloading {
                    let folder = try FolderTransfer.subfolder("To iPhone", under: root)
                    let source = folder.appendingPathComponent(downloading, isDirectory: false)
                    try await native.waitForFile(source, until: ContinuousClock.now.advanced(by: .seconds(600)))
                }
            } else {
                var stale = false
                guard let saved, let url = try? URL(resolvingBookmarkData: saved, options: [.withoutUI],
                                                    relativeTo: nil, bookmarkDataIsStale: &stale), url.isFileURL
                else { throw PhoneError("folder_access") }
                root = url
            }
            let scoped = native == nil && root.startAccessingSecurityScopedResource()
            defer { if scoped { root.stopAccessingSecurityScopedResource() } }
            do {
                try native?.verify()
                let result = try body(root, operation.coordinator)
                try native?.verify()
                return result
            } catch {
                try Task.checkCancellation()
                if native != nil, let e = error as? PhoneError, ["folder_access", "folder_missing"].contains(e.code) {
                    throw PhoneError("icloud_wait")
                }
                if error is PhoneError || error is CancellationError { throw error }
                throw PhoneError(native == nil ? "folder_access" : "icloud_wait")
            }
        }
        return try await withTaskCancellationHandler(operation: {
            try await job.value
        }, onCancel: {
            job.cancel()
            operation.cancel()
        })
    }

    func files() async throws -> [DropFile] {
        let native = iCloud != nil
        return try await inFolder { root, coordinator in
            if native && !FileManager.default.fileExists(atPath: root.appendingPathComponent("To iPhone").path) {
                return []  // an empty iCloud subfolder need not have arrived yet
            }
            let folder = try FolderTransfer.subfolder("To iPhone", under: root)
            return try FolderTransfer.read(folder, via: coordinator, options: .immediatelyAvailableMetadataOnly) { url in
                try FolderTransfer.check(url, expected: folder)
                return try FolderTransfer.list(url, native: native)
            }
        }
    }

    func upload(_ url: URL, progress: @escaping ProgressUpdate) async throws -> DropFile {
        guard url.isFileURL else { throw PhoneError("local_file") }
        let native = iCloud
        let file = try await inFolder { root, coordinator in
            if let native {
                let target = root.appendingPathComponent("From iPhone", isDirectory: true)
                if !FileManager.default.fileExists(atPath: target.path) {
                    try native.verify()
                    try FileManager.default.createDirectory(at: target, withIntermediateDirectories: false)
                }
            }
            let folder = try FolderTransfer.subfolder("From iPhone", under: root)
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            var result: Result<DropFile, Error>?
            var error: NSError?
            coordinator.coordinate(readingItemAt: url, options: .withoutChanges,
                                   writingItemAt: folder, options: [], error: &error) { source, target in
                result = Result {
                    try FolderTransfer.check(target, expected: folder)
                    return try FolderTransfer.send(source, to: target, native: native, progress: progress)
                }
            }
            guard let result else { throw PhoneError("folder_access") }
            return try result.get()
        }
        if !Task.isCancelled { progress(1) }
        return file
    }

    func download(_ file: DropFile, progress: @escaping ProgressUpdate) async throws -> URL {
        guard FolderTransfer.validName(file.name) else { throw PhoneError("invalid") }
        let temp = try await inFolder(downloading: file.name) { root, coordinator in
            let folder = try FolderTransfer.subfolder("To iPhone", under: root)
            let source = folder.appendingPathComponent(file.name, isDirectory: false)
            return try FolderTransfer.read(source, via: coordinator, options: .withoutChanges) { url -> Download in
                try FolderTransfer.check(url.deletingLastPathComponent(), expected: folder)
                var fresh = url
                fresh.removeAllCachedResourceValues()
                guard fresh.lastPathComponent == file.name, try FolderTransfer.entry(fresh) == file
                else { throw PhoneError("missing") }
                let local = Download.folder
                try FileManager.default.createDirectory(at: local, withIntermediateDirectories: true)
                return try FolderTransfer.copy(url, size: file.size, to: local, progress: progress)
            }
        }
        try Task.checkCancellation()
        let url = try temp.stage(named: file.name)
        if !Task.isCancelled { progress(1) }
        return url
    }
}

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
        guard let result else { throw PhoneError("folder_access") }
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

    static func subfolder(_ name: String, under root: URL) throws -> URL {
        guard name == "To iPhone" || name == "From iPhone" else { throw PhoneError("invalid") }
        let child = root.appendingPathComponent(name, isDirectory: true)
        try check(child, expected: child)
        return child
    }

    static func check(_ actual: URL, expected: URL) throws {
        guard let values = try? actual.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
              values.isDirectory == true, values.isSymbolicLink == false,
              actual.resolvingSymlinksInPath().standardizedFileURL.path ==
                expected.deletingLastPathComponent().resolvingSymlinksInPath()
                    .appendingPathComponent(expected.lastPathComponent, isDirectory: true).standardizedFileURL.path
        else { throw PhoneError("folder_missing") }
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

    static func list(_ directory: URL, native: Bool = false) throws -> [DropFile] {
        let items = try FileManager.default.contentsOfDirectory(at: directory,
            includingPropertiesForKeys: Array(keys), options: native ? [] : .skipsHiddenFiles)
        var files = [String: DropFile]()
        for item in items {
            try Task.checkCancellation()
            let name = item.lastPathComponent
            let url: URL
            if native && name.hasPrefix(".") && name.hasSuffix(".icloud") {
                // Never expose the stub or use its size as the file size.
                let original = String(name.dropFirst().dropLast(7))
                guard validName(original) else { continue }
                url = directory.appendingPathComponent(original, isDirectory: false)
            } else { url = item }
            if let file = try? entry(url) { files[file.id] = file }
        }
        return Array(files.values.sorted { $0.ts == $1.ts ? $0.name < $1.name : $0.ts > $1.ts }.prefix(250))
    }

    static func send(_ source: URL, to folder: URL, native: ICloudAccess? = nil,
                     progress: @escaping ProgressUpdate) throws -> DropFile {
        // The picker can reuse a URL after the file has changed. Read its
        // current length before validating it against the open file descriptor.
        var fresh = source
        fresh.removeAllCachedResourceValues()
        let original = try entry(fresh)
        let staged = try copy(source, size: original.size, to: folder, progress: progress)
        try Task.checkCancellation()
        let stem = source.deletingPathExtension().lastPathComponent
        let suffix = source.pathExtension.isEmpty ? "" : "." + source.pathExtension
        for i in 0..<1000 {
            try Task.checkCancellation()
            let name = i == 0 ? original.name : stem + " (" + String(i) + ")" + suffix
            let target = folder.appendingPathComponent(name, isDirectory: false)
            if FileManager.default.fileExists(atPath: target.path) { continue }
            do {
                // moveItem within this folder publishes only a complete file,
                // and fails on a name collision. Never remove the existing file.
                if let native {
                    let stub = folder.appendingPathComponent("." + name + ".icloud")
                    if FileManager.default.fileExists(atPath: stub.path) { continue }
                    try native.verify()
                }
                try FileManager.default.moveItem(at: staged.url, to: target)
                return DropFile(id: UUID().uuidString, name: name, size: original.size,
                                ts: Date().timeIntervalSince1970)
            } catch let e as CocoaError where e.code == .fileWriteFileExists { continue }
        }
        throw PhoneError("storage")
    }

    static func verifyUnchanged(_ fd: Int32, from start: stat) throws {
        var end = stat()
        guard fstat(fd, &end) == 0, end.st_size == start.st_size, end.st_nlink == 1,
              end.st_mtimespec.tv_sec == start.st_mtimespec.tv_sec,
              end.st_mtimespec.tv_nsec == start.st_mtimespec.tv_nsec else { throw PhoneError("incomplete") }
    }

    static func copy(_ source: URL, size: Int, to folder: URL,
                     progress: @escaping ProgressUpdate) throws -> Download {
        guard (0...limit).contains(size) else { throw PhoneError("too_large") }
        try Task.checkCancellation()
        let fd = open(source.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard fd >= 0 else { throw PhoneError("local_file") }
        let input = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? input.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              info.st_nlink == 1, info.st_size == size else { throw PhoneError("local_file") }
        let temp = folder.appendingPathComponent(".dm-" + UUID().uuidString + ".partial")
        let out = open(temp.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard out >= 0 else { throw PhoneError("storage") }
        let staged = Download(temp)
        let output = FileHandle(fileDescriptor: out, closeOnDealloc: true)
        do {
            var copied = 0
            let meter = TransferProgress(progress)
            defer { meter.close() }
            while copied < size {
                try Task.checkCancellation()
                guard let chunk = try input.read(upToCount: min(256 * 1024, size - copied)), !chunk.isEmpty
                else { throw PhoneError("incomplete") }
                try output.write(contentsOf: chunk)
                copied += chunk.count
                meter.report(Int64(copied), of: Int64(size))
            }
            guard (try input.read(upToCount: 1))?.isEmpty ?? true else { throw PhoneError("incomplete") }
            try verifyUnchanged(fd, from: info)
            try output.synchronize()
            try output.close()
            try Task.checkCancellation()
            return staged
        } catch {
            try? output.close()
            throw error
        }
    }
}
