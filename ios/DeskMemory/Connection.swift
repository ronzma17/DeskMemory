import Foundation
import Combine
import CryptoKit
import Security
import UIKit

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

    @Published private(set) var todoRevision = 0
    @Published private(set) var todoSyncing = false
    @Published private(set) var todoProblem: String?
    private var todoTimer: Task<Void, Never>?
    private var todoWork: Task<Void, Never>?
    private var todoAgain = false
    private var todoReading = false
    private var todoReaders = 0
    private var todoForeground = false
    private var todoBackoff = 0
    private var sentTodos: (sequence: Int64, retry: ContinuousClock.Instant)?
    private var todoBackground: UIBackgroundTaskIdentifier = .invalid
    #if DEBUG && targetEnvironment(simulator)
    private var sampleTodos: TodoState?
    private var sampleIndex: OfflineIndex?
    #endif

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
        #if DEBUG && targetEnvironment(simulator)
        if let sampleIndex { return (nil, sampleIndex.archive.items) }
        #endif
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
        stopTodos()
        if opened.todoStorageUnavailable { todoProblem = PhoneError("storage").localizedDescription }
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
        #if DEBUG && targetEnvironment(simulator)
        if ProcessInfo.processInfo.environment["DM_UI_SAMPLE_TODOS"] == "1" {
            let items = chatContext.records
            let sample = TodoState.sample(items)
            sampleTodos = sample
            let archive = Archive(created: Date().timeIntervalSince1970, name: Demo.session.name,
                                  tzOffset: 0, items: items, images: [:])
            sampleIndex = OfflineIndex(archive).replacingTodos(with: sample.records ?? [])
        }
        #endif
    }

    func disconnect() {
        cancelDriveTransfer?()
        stopTodos()
        #if DEBUG && targetEnvironment(simulator)
        sampleTodos = nil
        sampleIndex = nil
        #endif
        if snapshot != nil { Snapshot.remove() }
        try? FileManager.default.removeItem(at: Download.folder)
        snapshot = nil
        computerAlias = nil
        modeID = UUID()
        session = nil
    }

    func list(kind: String, q: String = "", day: String = "", cursor: String = "") async throws -> RecordPage {
        #if DEBUG && targetEnvironment(simulator)
        if let sampleIndex { return sampleIndex.page(kind: kind, q: q, day: day, cursor: cursor) }
        #endif
        if isDemo { return Demo.list(kind: kind, q: q, day: day, cursor: cursor) }
        guard let opened = snapshot else { throw PhoneError("unauthorized") }
        let version = opened.date
        let fresh = todoRevision
        let page = await opened.list(kind: kind, q: q, day: day, cursor: cursor)
        guard opened === snapshot, version == opened.date else { throw CancellationError() }
        guard fresh == todoRevision || (kind != "todo" && kind != "all") else { throw CancellationError() }
        return page
    }

    func detail(_ record: Record) async throws -> Record {
        #if DEBUG && targetEnvironment(simulator)
        if let sampleIndex {
            guard let item = sampleIndex.record(record.rowID) else { throw PhoneError("missing") }
            return item
        }
        #endif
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
        let fresh = todoRevision
        let rows = await opened.evidence(question)
        guard opened === snapshot, version == opened.date, fresh == todoRevision else { throw CancellationError() }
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

extension Connection {
    private var todoState: TodoState? {
        #if DEBUG && targetEnvironment(simulator)
        if let sampleTodos { return sampleTodos }
        #endif
        return snapshot?.todos
    }

    var canEditTodos: Bool { todoState?.ready == true }
    var todoPendingCount: Int { snapshot?.todos.pending.count ?? 0 }

    func currentTodo(_ original: Record) -> Record? {
        guard original.kind == "todo" else { return nil }
        #if DEBUG && targetEnvironment(simulator)
        if let sampleIndex { return sampleIndex.record(original.rowID) }
        #endif
        if isDemo { return Demo.detail(original) }
        return snapshot?.currentTodo(original)
    }

    func saveTodo(_ original: Record?, title: String, text: String, done: Bool) throws {
        guard let state = todoState, !pending else { throw PhoneError("busy") }
        let next = try state.saving(original, title: title, notes: text, done: done)
        if next.sequence != state.sequence { try saveTodos(next) }
    }

    func deleteTodo(_ original: Record) throws {
        guard let state = todoState, !pending else { throw PhoneError("busy") }
        try saveTodos(state.deleting(original))
    }

    private func saveTodos(_ next: TodoState) throws {
        #if DEBUG && targetEnvironment(simulator)
        if sampleTodos != nil {
            sampleTodos = next
            sampleIndex = sampleIndex?.replacingTodos(with: next.records ?? [])
            todoRevision += 1
            return
        }
        #endif
        guard let snapshot else { throw PhoneError("unauthorized") }
        // Synchronous, protected atomic commit before SwiftUI dismisses the
        // editor. No Drive request on this path can block Save or mark it saved.
        try snapshot.commitTodos(next)
        todoRevision += 1
        // Don't make an immediate close wait for a slow periodic download.
        if todoReading { todoWork?.cancel() }
        requestTodos(showProgress: true)
    }

    func setTodosVisible(_ visible: Bool) {
        todoReaders = max(0, todoReaders + (visible ? 1 : -1))
        if visible { requestTodos(showProgress: !canEditTodos) }
    }

    func refreshTodos() async {
        requestTodos(showProgress: true)
        await todoWork?.value
    }

    // Called by the privacy gate. Resume only after local unlock. Background
    // time is best effort for an existing outbox, never a polling entitlement.
    func setTodoForeground(_ active: Bool) {
        todoForeground = active
        if active {
            endTodoBackground()
            requestTodos(showProgress: !canEditTodos)
        } else {
            todoTimer?.cancel()
            if todoPendingCount > 0, todoBackground == .invalid {
                todoBackground = UIApplication.shared.beginBackgroundTask(withName: "Save to-dos") { [weak self] in
                    Task { @MainActor in
                        self?.todoWork?.cancel()
                        self?.endTodoBackground()
                    }
                }
                requestTodos()
                if todoWork == nil { endTodoBackground() }
            } else if todoPendingCount == 0 {
                todoWork?.cancel()
            }
        }
    }

    private func endTodoBackground() {
        guard todoBackground != .invalid else { return }
        UIApplication.shared.endBackgroundTask(todoBackground)
        todoBackground = .invalid
    }

    private func stopTodos() {
        todoTimer?.cancel()
        todoWork?.cancel()
        todoWork = nil
        todoAgain = false
        todoReading = false
        todoForeground = false
        sentTodos = nil
        todoBackoff = 0
        todoProblem = nil
        todoSyncing = false
        endTodoBackground()
    }

    // Serialize writes to the cumulative Drive outbox. A save during an await
    // asks the same worker for another pass instead of starting a racing PATCH.
    private func requestTodos(showProgress: Bool = false) {
        guard let opened = snapshot, cloudOnline, todoForeground || todoBackground != .invalid else { return }
        if opened.todoStorageUnavailable {
            do {
                try opened.recoverTodos()
                todoRevision += 1
            } catch { return }
        }
        todoTimer?.cancel()
        if showProgress && !todoSyncing { todoSyncing = true }
        if todoWork != nil {
            todoAgain = true
            return
        }
        todoWork = Task { [weak self] in
            guard let self else { return }
            repeat {
                self.todoAgain = false
                guard !Task.isCancelled, self.snapshot === opened else { break }
                do {
                    try await self.exchangeTodos(opened)
                    guard !Task.isCancelled, self.snapshot === opened else { break }
                    self.todoBackoff = 0
                    if self.todoProblem != nil { self.todoProblem = nil }
                } catch is CancellationError { break }
                catch {
                    guard !Task.isCancelled, self.snapshot === opened else { break }
                    self.todoBackoff = min(45, max(3, self.todoBackoff * 2))
                    let issue = error as? PhoneError ?? PhoneError("offline")
                    if self.todoProblem != issue.localizedDescription { self.todoProblem = issue.localizedDescription }
                }
            } while self.todoAgain && (self.todoForeground || self.todoBackground != .invalid)
            guard self.snapshot === opened else { return }
            self.todoWork = nil
            if Task.isCancelled && (self.todoForeground || self.todoBackground != .invalid) {
                self.requestTodos()
                return
            }
            if self.todoSyncing { self.todoSyncing = false }
            self.endTodoBackground()
            guard self.todoForeground else { return }
            let fast = self.todoReaders > 0 || self.todoPendingCount > 0
            let seconds = self.todoBackoff > 0 ? self.todoBackoff : (fast ? 3 : 60)
            self.todoTimer = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
                guard !Task.isCancelled, self?.snapshot === opened else { return }
                self?.requestTodos()
            }
        }
    }

    private func exchangeTodos(_ opened: Snapshot) async throws {
        try await opened.withDrive { drive in
            try Task.checkCancellation()
            let state = opened.todos
            let retry = sentTodos?.retry ?? ContinuousClock.Instant.now
            let upload = !state.pending.isEmpty && (sentTodos?.sequence != state.sequence || retry <= .now)
            if state.needsCleanup || upload {
                do {
                    try await drive.writeTodos(state.upload())
                    try Task.checkCancellation()
                    guard snapshot === opened else { throw CancellationError() }
                    if state.needsCleanup {
                        // A save during the empty write supersedes this cleanup.
                        if opened.todos.sequence == state.sequence { try opened.commitTodos(state.cleaned()) }
                    } else {
                        // Keep retrying the same sequences until the desktop acks.
                        sentTodos = (state.sequence, .now.advanced(by: .seconds(60)))
                    }
                } catch let issue as PhoneError where issue.code == "drive_quota" && todoForeground {
                    // A failed write must not prevent incoming changes or acks.
                    try await readTodos(opened, drive: drive)
                    throw issue
                }
            }
            try await readTodos(opened, drive: drive)
        }
    }

    private func readTodos(_ opened: Snapshot, drive: PhoneDrive) async throws {
        try Task.checkCancellation()
        guard snapshot === opened else { throw CancellationError() }
        guard todoForeground, !todoAgain else { return }
        todoReading = true
        defer { if snapshot === opened { todoReading = false } }
        guard let reply = try await drive.readTodos(ifChanged: opened.todos.version) else { return }
        try Task.checkCancellation()
        guard snapshot === opened, todoForeground else { throw CancellationError() }
        let previous = opened.todos
        let updated = try previous.receiving(reply.bytes, version: reply.version)
        try opened.commitTodos(updated)
        if previous.revision != updated.revision { todoRevision += 1 }
        // Replace delivered contents with an empty journal on the same
        // serialized worker. The flag survives crashes until that succeeds.
        if updated.needsCleanup { todoAgain = true }
    }
}
