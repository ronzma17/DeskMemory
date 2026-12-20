import Foundation
import Combine
import CryptoKit
import Security

typealias ProgressUpdate = @MainActor (Double) -> Void

// Keep temporary file data only until the share or copy operation ends.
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

@MainActor
final class Connection: ObservableObject {
    @Published private(set) var session: SessionInfo?
    @Published private(set) var snapshotRefreshing = false
    private(set) var computerAlias: String?
    private var snapshot: Snapshot?
    private var cancelDriveTransfer: (() -> Void)?
    private var pending = false
    private(set) var modeID = UUID()

    var isDemo: Bool { session != nil && snapshot == nil }
    var isSnapshot: Bool { snapshot != nil }
    var isCloud: Bool { snapshot?.isCloud ?? false }
    var presenceSnapshot: Snapshot? { isCloud ? snapshot : nil }
    var cloudOnline: Bool { isCloud && DriveLogin.configured }
    var hasSnapshot: Bool { snapshot != nil || Snapshot.hasSavedSession }
    var hasSavedSession: Bool { hasSnapshot }
    var inboxCache: InboxCache? { snapshot?.inboxCache }
    var inboxHistory: InboxHistory? { snapshot?.inboxHistory }
    var snapshotDate: Date? { snapshot?.date }
    var desktopAskModel: String? {
        #if DEBUG && targetEnvironment(simulator)
        if isDemo && Demo.sampleAccount { return "claude-haiku-5-5" }
        #endif
        return snapshot?.desktopAskModel
    }
    var snapshotProblem: String? { snapshot?.problem }
    var chatContext: (scope: ChatScope?, records: [Record]) {
        if let snapshot { return snapshot.chatContext }
        guard isDemo else { return (nil, []) }
        var records = [Record]()
        var cursor = ""
        repeat {
            let page = Demo.list(kind: "all", q: "", day: "", cursor: cursor)
            records.append(contentsOf: page.items)
            cursor = page.next
        } while !cursor.isEmpty
        return (nil, records)
    }

    init() {
        // A previous process may have terminated while a share sheet was open.
        try? FileManager.default.removeItem(at: Download.folder)
    }

    // A previous installation may have a desktop session in addition to
    // its local copy. Discard that credential without reading it or contacting
    // its issuer. Drive tokens and snapshot keys have separate service names.
    private static func removeRetiredCredential() async {
        await Task.detached(priority: .utility) {
            let item: [String: Any] = [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: "com.mydeskmemory.companion.pairing.v1",
                kSecAttrAccount as String: "desktop",
                kSecAttrSynchronizable as String: false
            ]
            _ = SecItemDelete(item as CFDictionary)
        }.value
    }

    // The local, authenticated copy is ready for searches before any Drive refresh.
    func resume() async {
        guard !pending, !isDemo else { return }
        if session == nil {
            pending = true
            let previous = modeID
            await Self.removeRetiredCredential()
            // Leave protected or damaged copies intact for a later retry or re-pair.
            if let local = try? await Snapshot.resume(), previous == modeID {
                displaySnapshot(local)
            }
            pending = false
        }
        if isCloud { Task { await refreshSnapshot() } }
    }

    func pairCloud(_ qr: String) async throws {
        guard !pending, !isDemo else { throw PhoneError("busy") }
        pending = true
        let previous = modeID
        defer { pending = false }
        do {
            let opened = try await Snapshot.openCloud(qr)
            guard previous == modeID else { throw CancellationError() }
            displaySnapshot(opened)
        } catch is CryptoKitError { throw PhoneError("qr") }
    }

    private func displaySnapshot(_ opened: Snapshot) {
        cancelDriveTransfer?()
        snapshot = opened
        computerAlias = ComputerAlias(pair: opened.inboxHistory.pair).read()
        modeID = UUID()
        session = opened.session
    }

    // A name belongs to this installation of the copy, never to the remote
    // archive. A delayed edit cannot retitle a different computer.
    func renameComputer(_ name: String?, for mode: UUID) throws {
        guard session != nil, mode == modeID else { throw CancellationError() }
        let value = try name.map(ComputerAlias.normalized)
        guard value != computerAlias else { return }
        if let pair = snapshot?.inboxHistory.pair {
            try ComputerAlias(pair: pair).write(value)
        }
        objectWillChange.send()
        computerAlias = value
    }

    func refreshSnapshot() async {
        guard let opened = snapshot, opened.isCloud, !pending, !snapshotRefreshing, !Task.isCancelled else { return }
        snapshotRefreshing = true
        defer { snapshotRefreshing = false }
        let updated = await opened.refresh()
        guard opened === snapshot else { return }
        if updated { session = opened.session }
        else { objectWillChange.send() } // The latest Drive request may have changed the sync status.
    }

    func demo() {
        guard !pending, session == nil else { return }
        modeID = UUID()
        session = Demo.session
    }

    func disconnect() {
        cancelDriveTransfer?()
        if snapshot != nil { Snapshot.remove() }
        try? FileManager.default.removeItem(at: Download.folder)
        snapshot = nil
        computerAlias = nil
        modeID = UUID()
        session = nil
    }

    func list(kind: String, q: String = "", day: String = "", cursor: String = "") async throws -> RecordPage {
        if isDemo { return Demo.list(kind: kind, q: q, day: day, cursor: cursor) }
        guard let opened = snapshot else { throw PhoneError("unauthorized") }
        let version = opened.date
        let page = await opened.list(kind: kind, q: q, day: day, cursor: cursor)
        guard opened === snapshot, version == opened.date else { throw CancellationError() }
        return page
    }

    func detail(_ record: Record) async throws -> Record {
        if isDemo { return Demo.detail(record) }
        guard let snapshot else { throw PhoneError("unauthorized") }
        return try snapshot.detail(record)
    }

    func image(_ record: Record, thumb: Bool) async throws -> Data {
        if isDemo { return Demo.image(record, thumb: thumb) }
        guard let snapshot else { throw PhoneError("unauthorized") }
        return try snapshot.image(record, thumb: thumb)
    }

    func chatEvidence(_ question: String) async throws -> [Record] {
        guard let opened = snapshot else {
            if isDemo { return Demo.ask(question).sources }
            throw PhoneError("unauthorized")
        }
        let version = opened.date
        let rows = await opened.evidence(question)
        guard opened === snapshot, version == opened.date else { throw CancellationError() }
        return rows
    }

    private func transferSnapshot() throws -> Snapshot {
        guard !isDemo else { throw PhoneError("demo") }
        guard let snapshot, snapshot.isCloud else { throw PhoneError("drive_required") }
        return snapshot
    }

    func files() async throws -> [DropFile] {
        let result = try await transferInbox()
        return result.files
    }

    func transferInbox() async throws -> (files: [DropFile], desktopStamp: Int64?) {
        if isDemo { return ([], nil) }
        let opened = try transferSnapshot()
        let result = try await opened.withDrive { try await $0.inbox() }
        guard opened === snapshot else { throw CancellationError() }
        TransferExperience.observeInbox(result.files)
        return result
    }

    // Selecting another computer, removing a profile or cancelling in the
    // transfer tab must also cancel a provider operation still awaiting access.
    private func driveTransfer<T>(_ operation: @escaping @MainActor () async throws -> T) async throws -> T {
        guard cancelDriveTransfer == nil else { throw PhoneError("busy") }
        let work = Task { @MainActor in
            try Task.checkCancellation()
            return try await operation()
        }
        cancelDriveTransfer = { work.cancel() }
        defer { cancelDriveTransfer = nil }
        return try await withTaskCancellationHandler(operation: {
            try await work.value
        }, onCancel: {
            work.cancel()
        })
    }

    func upload(_ url: URL, progress: @escaping ProgressUpdate) async throws -> DropFile {
        let opened = try transferSnapshot()
        let file = try await driveTransfer {
            try await opened.withDrive { try await $0.upload(url, progress: progress) }
        }
        guard opened === snapshot else { throw CancellationError() }
        TransferExperience.markUsed()
        return file
    }

    func download(_ file: DropFile, progress: @escaping ProgressUpdate) async throws -> URL {
        let opened = try transferSnapshot()
        let url = try await driveTransfer {
            try await opened.withDrive { try await $0.download(file, progress: progress) }
        }
        guard opened === snapshot else {
            try? FileManager.default.removeItem(at: url)
            throw CancellationError()
        }
        TransferExperience.markUsed()
        return url
    }
}
