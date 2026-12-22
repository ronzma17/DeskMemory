import SwiftUI
import QuickLook
import CoreTransferable
import PhotosUI
import UniformTypeIdentifiers

// Only offer a repeatable action. Missing files, size errors and revoked
// permissions need a new selection or a visit to Settings instead of a retry loop.
struct TransferIssue: Equatable {
    enum Action: Equatable { case retry, settings, none }
    let text: String
    let action: Action
    init(_ error: Error) {
        switch (error as? PhoneError)?.code {
        case "cloud_offline", "offline":
            text = wording("Can’t reach Google Drive", "暂时连不上 Google Drive")
            action = .retry
        case "drive_auth", "unauthorized", "drive_required":
            text = wording("Reconnect Google Drive", "请重新连接 Google Drive")
            action = .settings
        case "drive_quota":
            text = wording("Check your Drive storage", "请检查云端空间")
            action = .retry
        case "incomplete", "busy", "storage":
            text = error.localizedDescription
            action = .retry
        default:
            text = error.localizedDescription
            action = error is URLError ? .retry : .none
        }
    }
}

// File representations let Photos vend large videos without loading them into Data.
// The provider's URL can go away once the import closure returns.
private final class PickedMedia: Transferable, @unchecked Sendable {
    let url: URL
    private let staging: URL

    fileprivate init(source: URL, limit: Int = 512 * 1024 * 1024) throws {
        let fileManager = FileManager.default
        let attributes = try source.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard attributes.isRegularFile == true, attributes.isSymbolicLink != true,
              let size = attributes.fileSize, size >= 0 else { throw PhoneError("local_file") }
        guard size <= min(limit, 512 * 1024 * 1024) else { throw PhoneError("too_large") }
        staging = Download.folder.appendingPathComponent(UUID().uuidString, isDirectory: true)
        url = staging.appendingPathComponent(source.lastPathComponent)
        do {
            try fileManager.createDirectory(at: staging, withIntermediateDirectories: true,
                                            attributes: [.protectionKey: FileProtectionType.complete])
            try fileManager.copyItem(at: source, to: url)
            try fileManager.setAttributes([.protectionKey: FileProtectionType.complete], ofItemAtPath: url.path)
        } catch {
            try? fileManager.removeItem(at: staging)
            throw PhoneError("local_file")
        }
    }

    deinit { try? FileManager.default.removeItem(at: staging) }

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(importedContentType: .image) { file in
            try PickedMedia(source: file.file)
        }
        FileRepresentation(importedContentType: .movie) { file in
            try PickedMedia(source: file.file)
        }
    }
}

// Metadata polling only runs in the foreground. Transfer and Messages share a single download queue.
struct InboxState {
    private(set) var items: [DropFile] = []
    private(set) var unread = Set<String>()
    private(set) var known = false

    mutating func replace(_ files: [DropFile], visible: Bool, viewed: Set<String>? = nil) {
        let ids = Set(files.map(\.id))
        if visible {
            read()
        } else if known {
            unread.formIntersection(ids)
            unread.formUnion(ids.subtracting(items.map(\.id)))
        } else if let viewed {
            unread = ids.subtracting(viewed)
        }
        items = files
        known = true
    }

    mutating func read() { unread.removeAll() }

    static func interval(visible: Bool, lowPower: Bool, errors: Int) -> Int {
        let base = visible ? 1 : (lowPower ? 45 : 15)
        let scale = 1 << min(max(errors, 0), 6)
        return min(120, base * scale)
    }
}

// One receipt queue per pairing. Entries are compared by immutable file identity,
// including the revision, rather than filename. Keep older history available
// for explicit downloads instead of silently fetching an entire old folder.
struct ReceiptPlan {
    private(set) var pending: [DropFile] = []
    private var previous: Set<DropFile>?
    private static let maximumSize = 512 * 1024 * 1024

    mutating func observe(_ files: [DropFile], viewed: Set<String>, established: Bool,
                          local: Set<DropFile>, now: Date = Date()) {
        let next = Set(files)
        pending.removeAll { !next.contains($0) || local.contains($0) }
        let first = previous == nil
        let limit = !first ? 20 : (established ? 10 : 5)
        var remaining = first ? Self.maximumSize : Self.maximumSize * 2
        remaining -= pending.reduce(0) { $0 + $1.size }
        for file in files {
            guard pending.count < limit else { break }
            guard !local.contains(file), (0...Self.maximumSize).contains(file.size),
                  file.size <= remaining, !pending.contains(file) else { continue }
            if let previous {
                if previous.contains(file) { continue }
            } else {
                guard !viewed.contains(file.id) else { continue }
                if !established && file.ts < now.timeIntervalSince1970 - 900 { continue }
            }
            pending.append(file)
            remaining -= file.size
        }
        previous = next
    }

    mutating func finish(_ file: DropFile) { pending.removeAll { $0 == file } }

    // If the process is suspended while receiving, the pending file must be
    // eligible again on restart. A completed or explicitly cancelled one isn't.
    func acknowledged(_ files: [DropFile]) -> [DropFile] {
        let skipped = Set(pending)
        return files.filter { !skipped.contains($0) }
    }
}

// The desktop echoes a signed phone timestamp. Polling the same marker must
// never extend its life. A successful file listing alone says nothing about
// whether the computer is awake.
struct DesktopPresence: Equatable {
    enum Status: String {
        case checking, online, offline, unavailable
    }
    typealias Tick = ContinuousClock.Instant
    private(set) var lastStamp: Int64?
    private var reachable: Bool?
    private(set) var deadline: Tick

    init(start: Tick = .now) {
        // The desktop may be between its six-second idle inbox checks.
        deadline = start.advanced(by: .seconds(12))
    }

    mutating func observe(_ stamp: Int64?, now: Date = .now, tick: Tick = .now) {
        reachable = true
        guard let stamp, lastStamp.map({ stamp > $0 }) ?? true else { return }
        let age = now.timeIntervalSince1970 - Double(stamp)
        guard age >= -5, age < ImportReceipt.desktopLifetime else { return }
        lastStamp = stamp
        deadline = tick.advanced(by: .seconds(ImportReceipt.desktopLifetime - max(0, age)))
    }

    mutating func failed() { reachable = false }

    func status(at tick: Tick = .now) -> Status {
        if reachable == false { return .unavailable }
        if tick >= deadline { return reachable == true ? .offline : .unavailable }
        return lastStamp == nil ? .checking : .online
    }
}

@MainActor
final class TransferInbox: ObservableObject {
    struct Watch: Equatable {
        let mode: UUID
        let visible: Bool
        let active: Bool
        let connected: Bool

        @MainActor init(_ connection: Connection, active: Bool, visible: Bool) {
            mode = connection.modeID
            self.visible = visible
            self.active = active
            connected = connection.cloudOnline
        }
    }

    @Published private(set) var state = InboxState()
    @Published private(set) var loading = false
    @Published private(set) var problem: TransferIssue?
    @Published private(set) var receiving: DropFile?
    @Published private(set) var fraction = 0.0
    @Published private(set) var received: DropFile?
    @Published private(set) var retries: [DropFile: String] = [:]
    @Published private(set) var local: Set<DropFile> = []
    @Published private(set) var desktop = DesktopPresence()
    private var owner: Watch?
    private var generation = UUID()
    private var request: UUID?
    private var errors = 0
    private var plan = ReceiptPlan()
    private var worker: Task<Void, Never>?
    private var workerID = UUID()
    @Published private(set) var manual = false
    private var cachedLoaded = false

    func clear() {
        desktop = DesktopPresence()
        workerID = UUID()
        worker?.cancel()
        worker = nil
        plan = ReceiptPlan()
        local = []
        cachedLoaded = false
        retries = [:]
        receiving = nil
        received = nil
        manual = false
        state = InboxState()
        generation = UUID()
        request = nil
        loading = false
        owner = nil
        errors = 0
        problem = nil
    }

    func badge(for watch: Watch) -> Int {
        guard watch.connected, !watch.visible, watch.mode == owner?.mode else { return 0 }
        return state.unread.count
    }

    func rows(for mode: UUID) -> [DropFile] {
        guard mode == owner?.mode else { return [] }
        let remoteIDs = Set(state.items.map(\.id))
        let saved = local.filter { !remoteIDs.contains($0.id) }.sorted { $0.ts > $1.ts }
        return state.items + saved
    }

    func watch(_ watch: Watch, connection: Connection) async {
        guard !Task.isCancelled, watch.mode == connection.modeID else { return }
        if owner?.mode != watch.mode { clear() }
        if !watch.active || !watch.connected || owner?.active != true || owner?.connected != true {
            desktop = DesktopPresence()
        }
        let instance = UUID()
        generation = instance
        owner = watch
        if !watch.visible || !watch.active || !watch.connected {
            worker?.cancel()
            received = nil
        }
        guard watch.active else { return }
        if !cachedLoaded, let cache = connection.inboxCache {
            let files = await cache.list()
            guard !Task.isCancelled, generation == instance, connection.modeID == watch.mode else { return }
            TransferExperience.observeInbox(files, history: connection.inboxHistory)
            local = Set(files)
            cachedLoaded = true
        }
        guard watch.connected else { return }
        if watch.visible && state.known {
            if !state.unread.isEmpty { state.read() }
            remember(connection)
        }
        defer {
            if generation == instance && Task.isCancelled { worker?.cancel() }
        }
        while !Task.isCancelled, generation == instance, connection.modeID == watch.mode {
            // The previous tab's list may still be unwinding. Never start two
            // listings, including manual refresh and rapid app/tab changes.
            if request != nil {
                do { try await Task.sleep(for: .milliseconds(100)) } catch { return }
                continue
            }
            let clock = ContinuousClock()
            let start = clock.now
            await refresh(connection)
            let delay = InboxState.interval(visible: watch.visible,
                                            lowPower: ProcessInfo.processInfo.isLowPowerModeEnabled,
                                            errors: errors)
            do { try await clock.sleep(until: start.advanced(by: .seconds(delay))) } catch { return }
        }
    }

    func refresh(_ connection: Connection, manual: Bool = false) async {
        guard let watch = owner, watch.active, watch.connected, watch.mode == connection.modeID,
              !Task.isCancelled, request == nil else { return }
        let id = UUID()
        let instance = generation
        request = id
        if watch.visible && (!state.known || manual) { loading = true }
        defer {
            if id == request {
                request = nil
                if loading { loading = false }
            }
        }
        do {
            let (next, stamp) = try await connection.transferInbox()
            guard request == id, generation == instance, !Task.isCancelled, connection.modeID == watch.mode else { return }
            var signal = desktop
            signal.observe(stamp)
            if signal != desktop { desktop = signal }
            if !state.known || state.items != next {
                let history = connection.inboxHistory
                let viewed = !state.known ? history?.viewed(in: next) : nil
                let established = history.map { FileManager.default.fileExists(atPath: $0.url.path) } ?? false
                plan.observe(next, viewed: viewed ?? [], established: established, local: local)
                state.replace(next, visible: watch.visible, viewed: viewed)
                if watch.visible { remember(connection) }
                if !retries.isEmpty { retries = retries.filter { next.contains($0.key) } }
                if let receiving, !next.contains(receiving) { worker?.cancel() }
            }
            if problem != nil { problem = nil }
            errors = 0
            startNext(connection)
        } catch {
            guard request == id, generation == instance, !Task.isCancelled, !(error is CancellationError),
                  connection.modeID == watch.mode else { return }
            errors += 1
            if desktop.status() != .unavailable { desktop.failed() }
            let issue = TransferIssue(error)
            if (watch.visible || manual || !state.known || errors >= 2) && problem != issue {
                problem = issue
            }
        }
    }

    private func remember(_ connection: Connection) {
        guard owner?.mode == connection.modeID, state.known else { return }
        connection.inboxHistory?.remember(plan.acknowledged(state.items))
    }

    func cancel(_ connection: Connection) {
        guard let file = receiving else { return }
        plan.finish(file)
        worker?.cancel()
        retries[file] = wording("Canceled", "已取消")
        remember(connection)
    }

    func dismissReceipt() { received = nil }

    // A user-requested send, preview or save has priority over the next queued
    // download. Already stored files are usable even as a new item arrives.
    // A tab change can leave the original view alive until the transfer
    // finishes. Both entry points share the same manual transfer slot.
    func beginManual() -> Bool {
        guard !manual else { return false }
        manual = true
        received = nil
        return true
    }
    func endManual(_ connection: Connection, mode: UUID) {
        guard owner?.mode == mode, connection.modeID == mode else { return }
        manual = false
        startNext(connection)
    }

    private func startNext(_ connection: Connection) {
        guard let watch = owner, watch.visible, watch.active, watch.connected,
              connection.modeID == watch.mode, !manual, worker == nil, problem == nil,
              let file = plan.pending.first else { return }
        let ticket = UUID()
        workerID = ticket
        received = nil
        receiving = file
        fraction = 0
        worker = Task { @MainActor [weak self] in
            guard let self else { return }
            defer {
                if self.workerID == ticket {
                    self.worker = nil
                    self.receiving = nil
                    if !Task.isCancelled { self.startNext(connection) }
                }
            }
            do {
                try Task.checkCancellation()
                _ = try await self.prepare(file, connection: connection, automatic: true) { [weak self] value in
                    guard let self, self.workerID == ticket, self.receiving == file else { return }
                    self.fraction = max(self.fraction, min(0.99, value))
                }
                guard self.workerID == ticket, watch == self.owner, !Task.isCancelled else { return }
                self.fraction = 1
                self.received = file
            } catch {
                guard self.workerID == ticket, watch == self.owner, !Task.isCancelled,
                      watch.mode == connection.modeID else { return }
                self.plan.finish(file)
                self.retries[file] = TransferIssue(error).text
                self.remember(connection)
            }
        }
    }

    private func ready(_ file: DropFile, connection: Connection) {
        plan.finish(file)
        retries[file] = nil
        remember(connection)
    }

    func prepare(_ file: DropFile, connection: Connection, automatic: Bool = false,
                 progress: @escaping ProgressUpdate) async throws -> TransferFile {
        let mode = connection.modeID
        guard let cache = connection.inboxCache else { throw PhoneError("drive_required") }
        if let url = try await cache.retrieve(file) {
            let staged = TransferFile(file, at: url)
            guard owner?.mode == mode, mode == connection.modeID else { throw CancellationError() }
            local.insert(file)
            ready(file, connection: connection)
            return staged
        }
        guard automatic || receiving == nil else { throw PhoneError("busy") }
        try Task.checkCancellation()
        guard owner?.mode == mode, mode == connection.modeID else { throw CancellationError() }
        let url = try await connection.download(file, progress: progress)
        let staged = TransferFile(file, at: url)
        try Task.checkCancellation()
        guard owner?.mode == mode, mode == connection.modeID else { throw CancellationError() }
        try await cache.store(file, from: url)
        let saved = await cache.list()
        guard owner?.mode == mode, mode == connection.modeID else { throw CancellationError() }
        local = Set(saved)
        ready(file, connection: connection)
        return staged
    }
}

// Keep just the latest user-requested file ready for a second action. Each
// presentation and the local-only pasteboard can keep a short independent lease.
final class TransferFile: @unchecked Sendable {
    let record: DropFile
    let url: URL
    init(_ record: DropFile, at url: URL) {
        self.record = record
        self.url = url
    }
    deinit {
        let directory = url.deletingLastPathComponent()
        guard directory.deletingLastPathComponent().standardizedFileURL == Download.folder.standardizedFileURL,
              UUID(uuidString: directory.lastPathComponent) != nil else { return }
        try? FileManager.default.removeItem(at: directory)
    }

    var type: UTType {
        let type = UTType(filenameExtension: url.pathExtension) ?? .data
        return type.conforms(to: .data) ? type : .data
    }

    func provider() -> NSItemProvider {
        let provider = NSItemProvider()
        provider.suggestedName = record.name
        // Transport a file representation, never a path into this app's sandbox.
        provider.registerFileRepresentation(for: type, visibility: .all, openInPlace: false) { [self] finish in
            finish(url, false, nil)
            return nil
        }
        return provider
    }

    func plainText() async throws -> String {
        guard record.size <= 1024 * 1024 else { throw PhoneError("too_large") }
        let source = url
        return try await Task.detached(priority: .userInitiated) {
            let data = try Data(contentsOf: source, options: .mappedIfSafe)
            guard let text = String(data: data, encoding: .utf8) else { throw PhoneError("invalid") }
            return text
        }.value
    }
}

private enum FileAction { case preview, share, save, copyFile, copyText, download }

private struct ExportedFile: Identifiable {
    let id = UUID()
    let file: TransferFile
    let saving: Bool
}

private struct ExportPanel: UIViewControllerRepresentable {
    let item: ExportedFile
    func makeUIViewController(context: Context) -> UIViewController {
        if item.saving {
            return UIDocumentPickerViewController(forExporting: [item.file.url], asCopy: true)
        }
        return UIActivityViewController(activityItems: [item.file.url], applicationActivities: nil)
    }
    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}

// The demo uses the real preview, save, share and copy controls without
// pretending to deliver to a remote machine or asking for a cloud login.
enum DemoInbox {
    private static let ts = Date().timeIntervalSince1970
    private static let bill = UIImage(named: "Bill")?.jpegData(compressionQuality: 0.92) ?? Data()
    static var entries: [(DropFile, Data)] {
        let notes = Data(wording("Review chapters 3 and 5. Meet at the library at 4 pm.",
                                 "重点复习第 3 章和第 5 章。下午四点在图书馆见。").utf8)
        return [
            (DropFile(id: "example-bill", name: wording("Power bill.jpg", "电费账单.jpg"),
                      size: bill.count, ts: ts), bill),
            (DropFile(id: "example-notes", name: wording("Study notes.txt", "复习笔记.txt"),
                      size: notes.count, ts: ts - 240), notes)
        ]
    }

    static func prepare(_ file: DropFile) throws -> URL {
        // A menu can survive a language change. Only accept a built-in ID
        // and always take the name and bytes from that same localized entry.
        guard let entry = entries.first(where: { $0.0.id == file.id }), !entry.1.isEmpty else { throw PhoneError("missing") }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let staged = Download(url)
        try entry.1.write(to: url, options: [.atomic, .completeFileProtection])
        return try staged.stage(named: entry.0.name)
    }
}

// Do not turn a dragged link, file URL, or selected text into a file upload.
enum TransferDrop {
    static func acceptedType(_ ids: [String]) -> UTType? {
        let types = ids.compactMap { UTType($0) }
        guard !types.contains(where: { $0.conforms(to: .url) && $0 != .fileURL }) else { return nil }
        return types.first { type in
            guard type.conforms(to: .data), !type.conforms(to: .url), type != .data, !type.isDynamic
            else { return false }
            return type.conforms(to: .image) || type.conforms(to: .audiovisualContent)
                || type.conforms(to: .pdf) || type.conforms(to: .archive)
                || (types.contains(.fileURL) && type.preferredFilenameExtension != nil)
        }
    }
}

private typealias DraggedFile = AsyncThrowingStream<PickedMedia, Error>

private enum UploadSource {
    case file(URL)
    case photo(PhotosPickerItem)
    case drop(DraggedFile)
    case staged(PickedMedia)
}

private enum RetryAction {
    case send([UploadSource])
    case receive(DropFile, FileAction)
    case settings
}

// Keep instructions in Settings, out of the file list.
struct TransferTips: View {
    let limit: Int

    var body: some View {
        let maximum = ByteCountFormatter.string(fromByteCount: Int64(limit > 0 ? limit : 512 * 1024 * 1024),
                                                countStyle: .binary)
        VStack(alignment: .leading, spacing: 12) {
            Label(wording("Pick files, photos or videos up to \(maximum) each. Keep DeskMemory open while sending.",
                          "可选文件、照片或视频，每个不超过 \(maximum)。发送时请保持应用打开。"),
                  systemImage: "arrow.up.doc")
            Label(wording("Drop a file anywhere in Transfer, or tap Paste to send one copied file or photo.",
                          "拖入秒传页面，或点「粘贴」发送一个已复制的文件或图片。"),
                  systemImage: "doc.on.clipboard")
            Label(wording("Your computer collects uploads from Google Drive when DeskMemory is running and online.",
                          "电脑联网并运行 DeskMemory 后，会自动从 Google Drive 收取文件。"),
                  systemImage: "desktopcomputer")
            Label(wording("Transfer and Messages download new files automatically, including over cellular data.",
                          "打开秒传或消息会自动接收新文件，也会使用蜂窝数据。"),
                  systemImage: "arrow.down.doc")
            Label(wording("Tap to open. Hold to copy, share or save. Keep important files in Files. The cache lasts up to 7 days.",
                          "轻点打开，长按复制、分享或保存。缓存最多保留 7 天，重要文件请另存到「文件」。"),
                  systemImage: "folder")
        }
        .font(.subheadline)
        .foregroundStyle(Paper.muted)
        .padding(.vertical, 8)
        .accessibilityIdentifier("transfer.tips")
    }
}

struct ComputerIndicator: View {
    let signal: DesktopPresence
    // Only wake once at expiry, even if a slow Drive request is still in flight.
    @State private var elapsed: DesktopPresence.Tick = .now

    private var status: DesktopPresence.Status {
        #if DEBUG && targetEnvironment(simulator)
        if let sample = ProcessInfo.processInfo.environment["DM_UI_DESKTOP_SIGNAL"],
           let value = DesktopPresence.Status(rawValue: sample) { return value }
        #endif
        return signal.status(at: max(elapsed, .now))
    }

    private var label: String {
        switch status {
        case .online: return wording("Computer online", "电脑在线")
        case .offline: return wording("Computer offline", "电脑离线")
        case .checking: return wording("Checking…", "正在检测电脑…")
        case .unavailable: return wording("Status unknown", "状态未知")
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Circle().fill(status == .online ? Paper.success : Color.secondary)
                .frame(width: 8, height: 8).accessibilityHidden(true)
            Text(label).font(.caption.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
        }
        .foregroundStyle(status == .online ? Paper.success : Paper.muted)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label)
        .accessibilityIdentifier("transfer.computerStatus")
        .task(id: signal.deadline) {
            do { try await ContinuousClock().sleep(until: signal.deadline) } catch { return }
            if !Task.isCancelled { elapsed = .now }
        }
    }
}

struct Transfers: View {
    @AppStorage(TransferExperience.key) private var usedTransfer = false
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var inbox: TransferInbox
    @Environment(\.dynamicTypeSize) private var typeSize
    let session: SessionInfo
    let openSettings: () -> Void
    var messages = false
    var readingMessages = false
    @State private var photoPicker = false
    @State private var isTargeted = false
    @State private var filePicker = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var task: Task<Void, Never>?
    @State private var progress = 0.0
    @State private var current = ""
    @State private var notice = ""
    @State private var failed = false
    @State private var retry: RetryAction?
    @State private var listingDelayed = false
    @State private var presented: ExportedFile?
    @State private var preview: URL?
    @State private var cached: TransferFile?

    private var enabled: Bool { connection.cloudOnline }
    private var showComputerStatus: Bool {
        #if DEBUG && targetEnvironment(simulator)
        if connection.isDemo && ProcessInfo.processInfo.environment["DM_UI_DESKTOP_SIGNAL"] != nil { return true }
        #endif
        return enabled
    }
    private var canSend: Bool { enabled && inbox.receiving == nil && !inbox.manual && task == nil }
    private func size(_ count: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(count), countStyle: .binary)
    }

    private var transferList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                if enabled || connection.isDemo {
                    sendPanel.disabled(!canSend)
                } else {
                    Button(action: openSettings) {
                        Label(wording("Connect Google Drive", "连接 Google Drive"), systemImage: "qrcode.viewfinder")
                    }
                    .buttonStyle(DeskButton(primary: true))
                    .accessibilityIdentifier("transfer.connect")
                }
                incomingPanel
            }.padding(18)
        }
        .deskPage().navigationTitle(wording("Transfer", "秒传"))
        .toolbar {
            if showComputerStatus {
                ToolbarItem(placement: .topBarLeading) { ComputerIndicator(signal: inbox.desktop) }
            }
            ToolbarItem(placement: .topBarTrailing) { DeviceSettingsButton() }
        }
    }

    @ViewBuilder private var content: some View {
        if messages {
            DeviceMessagesView(
                session: session, reading: readingMessages && preview == nil && presented == nil
                    && !filePicker && !photoPicker,
                canAttach: canSend, openSettings: openSettings,
                selectFiles: { filePicker = true }, selectPhotos: { photoPicker = true },
                previewFile: { receive($0, action: .preview) },
                fileActions: { file in
                    actions(file, type: UTType(filenameExtension: (file.name as NSString).pathExtension) ?? .data)
                }
            )
        } else {
            transferList
        }
    }

    var body: some View {
        content
        .overlay {
            if isTargeted && canSend {
                Label(wording("Drop to send", "松开发送"), systemImage: "arrow.up.doc")
                    .font(.headline).foregroundStyle(Paper.accent)
                    .padding(18)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Paper.panel.opacity(0.95), in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Paper.accent, lineWidth: 2))
                    .padding(12)
                    .allowsHitTesting(false)
            }
        }
        .onDrop(of: [UTType.data], isTargeted: $isTargeted) { providers in accept(providers) }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if task != nil {
                ProgressStrip(title: current, amount: progress) { task?.cancel() }
                    .accessibilityIdentifier("transfer.progress")
            } else if let file = inbox.receiving {
                ProgressStrip(title: wording("Receiving", "正在接收") + " · " + file.name,
                              amount: inbox.fraction) { inbox.cancel(connection) }
                    .accessibilityIdentifier("transfer.receiving")
            } else if !notice.isEmpty { status }
            else if let file = inbox.received {
                Button { receive(file, action: .preview) } label: {
                    HStack {
                        Label(wording("Received", "已接收") + " · " + file.name, systemImage: "checkmark.circle.fill")
                            .font(.callout.weight(.medium)).foregroundStyle(Paper.success)
                            .lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Image(systemName: "chevron.right").font(.footnote).foregroundStyle(Paper.muted)
                    }
                    .padding(.horizontal, 18).frame(minHeight: 50)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain).background(.regularMaterial)
                .accessibilityHint(wording("Open file", "打开文件"))
                .accessibilityIdentifier("transfer.received")
            }
        }
        .task(id: inbox.received) {
            guard let file = inbox.received else { return }
            do { try await Task.sleep(for: .seconds(4)) } catch { return }
            if file == inbox.received { inbox.dismissReceipt() }
        }
        .refreshable {
            if messages { await connection.refreshMessages() }
            await inbox.refresh(connection, manual: true)
        }
        .task(id: inbox.loading) {
            listingDelayed = false
            guard inbox.loading else { return }
            do { try await Task.sleep(for: .seconds(5)) } catch { return }
            listingDelayed = true
        }
        .onChange(of: connection.modeID) { _, _ in
            task?.cancel()
            cached = nil
            retry = nil
            notice = ""
        }
        .fileImporter(isPresented: $filePicker, allowedContentTypes: [.data], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls): send(urls.map(UploadSource.file))
            case .failure(let error): report(error)
            }
        }
        .photosPicker(isPresented: $photoPicker, selection: $photos, maxSelectionCount: 20,
                      matching: .any(of: [.images, .videos]), preferredItemEncoding: .current)
        .onChange(of: photos) { _, selection in
            guard !selection.isEmpty else { return }
            photos = []
            send(selection.map(UploadSource.photo))
        }
        .quickLookPreview($preview)
        .sheet(item: $presented) { item in ExportPanel(item: item) }
        .task(id: notice) {
            guard !notice.isEmpty && !failed else { return }
            do { try await Task.sleep(for: .seconds(4)) } catch { return }
            notice = ""
        }
    }

    private var sendPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(connection.computerAlias.map { wording("Send to ", "发到 ") + $0 }
                     ?? wording("Send to computer", "发到电脑"))
                    .font(.headline).lineLimit(2).truncationMode(.middle)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("transfer.destination")
                Spacer(minLength: 4)
                if connection.isDemo {
                    Text(wording("Demo", "演示")).font(.caption.weight(.medium)).foregroundStyle(Paper.muted)
                        .padding(.horizontal, 9).padding(.vertical, 4).background(Paper.line.opacity(0.5), in: Capsule())
                } else {
                    // Only the system control can supply items, and only on an explicit tap.
                    PasteButton(supportedContentTypes: [.image, .audiovisualContent, .pdf, .archive, .fileURL]) { providers in
                        _ = accept(providers)
                    }
                    .frame(minWidth: 44, minHeight: 44).layoutPriority(1)
                    .accessibilityHint(wording("Send a copied file", "发送已复制的文件"))
                    .accessibilityIdentifier("transfer.paste")
                }
            }
            if typeSize.isAccessibilitySize {
                VStack(spacing: 12) { sendButtons }
            } else {
                HStack(spacing: 12) { sendButtons }
            }
        }
    }

    private func accept(_ providers: [NSItemProvider]) -> Bool {
        guard canSend else { return false }
        guard providers.count == 1, let provider = providers.first,
              let type = TransferDrop.acceptedType(provider.registeredTypeIdentifiers) else {
            failed = true
            retry = nil
            notice = wording("Choose a file with Files or Photos.", "请点「文件」或「相册」选择。")
            return false
        }
        let limit = session.maxBytes
        // iOS requires requesting the file before this drop action returns.
        // Stage the file before the provider releases its temporary URL.
        let (stream, continuation) = DraggedFile.makeStream()
        let load = provider.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, error in
            do {
                guard error == nil, let url, url.isFileURL else { throw PhoneError("local_file") }
                let item = try PickedMedia(source: url, limit: limit)
                continuation.yield(item)
                continuation.finish()
            } catch { continuation.finish(throwing: error) }
        }
        continuation.onTermination = { state in
            if case .cancelled = state { load.cancel() }
        }
        send([.drop(stream)])
        return true
    }

    @ViewBuilder private var sendButtons: some View {
        Button { filePicker = true } label: {
            Label(wording("Files", "文件"), systemImage: "folder")
        }
        .buttonStyle(DeskButton(primary: true))
        .accessibilityIdentifier("transfer.files")
        PhotosPicker(selection: $photos, maxSelectionCount: 20, matching: .any(of: [.images, .videos]),
                     preferredItemEncoding: .current) {
            Label(wording("Photos", "相册"), systemImage: "photo.on.rectangle")
        }
        .buttonStyle(DeskButton())
        .accessibilityLabel(wording("Photos and videos", "照片和视频"))
        .accessibilityIdentifier("transfer.photos")
    }

    private struct ProgressStrip: View {
        let title: String
        let amount: Double
        let cancel: () -> Void
        @State private var delayed = false

        var body: some View {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(title).font(.callout.weight(.medium)).lineLimit(2).truncationMode(.middle)
                        Spacer(minLength: 0)
                        if amount > 0 {
                            Text(amount, format: .percent.precision(.fractionLength(0)))
                                .font(.caption.monospacedDigit()).layoutPriority(1)
                        } else { ProgressView().controlSize(.small) }
                    }
                    ProgressView(value: amount)
                    if delayed {
                        Label(wording("Waiting for Google Drive…", "正在等待 Google Drive 响应…"),
                              systemImage: "clock")
                            .font(.caption).foregroundStyle(Paper.muted)
                            .accessibilityIdentifier("transfer.waiting")
                    }
                }
                Button(role: .cancel, action: cancel) {
                    Image(systemName: "xmark.circle").font(.title3).frame(width: 44, height: 44)
                }
                .accessibilityLabel(wording("Cancel", "取消"))
            }
            .padding(.leading, 18).padding(.trailing, 8).padding(.vertical, 8).background(.regularMaterial)
            // No repeating timer. Restart only when a new transfer or a real progress update arrives.
            .task(id: "\(title)/\(amount)") {
                delayed = false
                guard amount < 1 else { return }
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                delayed = true
            }
        }
    }

    private var status: some View {
        HStack {
            Label(notice, systemImage: failed ? "exclamationmark.circle" : "checkmark.circle.fill")
                .font(.callout).foregroundStyle(failed ? Paper.error : Paper.success)
            Spacer(minLength: 2)
            if let retry {
                Button {
                    switch retry {
                    case .send(let items): send(items)
                    case .receive(let file, let action): receive(file, action: action)
                    case .settings: openSettings()
                    }
                } label: {
                    Group {
                        if case .settings = retry { Text(wording("Settings", "设置")) }
                        else { Text(wording("Retry", "重试")) }
                    }
                    .font(.callout.bold()).frame(minWidth: 44, minHeight: 44)
                }
                .accessibilityIdentifier("transfer.retry")
            }
            Button { retry = nil; notice = "" } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }
                .accessibilityLabel(wording("Close", "关闭"))
        }.padding(.leading, 18).padding(.trailing, 8).padding(.vertical, 4).background(.regularMaterial)
    }

    @ViewBuilder private var incomingPanel: some View {
        let demo = connection.isDemo
        let incoming = demo ? DemoInbox.entries.map { $0.0 } : inbox.rows(for: connection.modeID)
        if enabled || !incoming.isEmpty {
            HStack(spacing: 8) {
                let from = connection.computerAlias.map { wording("From ", "来自 ") + $0 }
                    ?? wording("From computer", "来自电脑")
                Text(enabled || demo ? from : wording("On this iPhone", "本机文件"))
                    .font(.headline).lineLimit(2).truncationMode(.middle)
                    .accessibilityAddTraits(.isHeader).accessibilityIdentifier("transfer.source")
                if !incoming.isEmpty {
                    Text(incoming.count, format: .number).font(.subheadline.monospacedDigit()).foregroundStyle(Paper.muted)
                        .layoutPriority(1)
                }
                Spacer()
                if inbox.loading && enabled { ProgressView().controlSize(.small) }
            }.padding(.top, 14)
        }
        if let issue = inbox.problem, !demo {
            HStack {
                Label(issue.text, systemImage: "exclamationmark.circle")
                    .font(.footnote).foregroundStyle(Paper.muted)
                Spacer(minLength: 4)
                if issue.action == .settings {
                    Button(wording("Settings", "设置"), action: openSettings).frame(minHeight: 44)
                } else {
                    Button(wording("Retry", "重试")) { Task { await inbox.refresh(connection, manual: true) } }
                        .frame(minHeight: 44).disabled(inbox.loading)
                        .accessibilityIdentifier("transfer.refresh")
                }
            }
        } else if listingDelayed && inbox.loading {
            Label(wording("Waiting for Google Drive…", "正在等待 Google Drive 响应…"), systemImage: "clock")
                .font(.footnote).foregroundStyle(Paper.muted)
        } else if incoming.isEmpty && enabled && inbox.state.known {
            DeskNotice(symbol: "tray", title: wording("No files yet", "暂无文件"),
                       message: usedTransfer || task != nil ? "" :
                        wording("Drop a file in the iPhone tab on your computer to receive it here.",
                                "在电脑端的「iPhone」页面拖入文件，就能在这里接收。"))
        }
        ForEach(incoming) { file in fileRow(file) }
    }

    private func fileRow(_ file: DropFile) -> some View {
        let ext = (file.name as NSString).pathExtension
        let type = UTType(filenameExtension: ext) ?? .data
        let ready = inbox.local.contains(file) || connection.isDemo
        let icon = type.conforms(to: .image) ? "photo" : type.conforms(to: .movie) ? "film"
            : type.conforms(to: .audio) ? "waveform" : type.conforms(to: .archive) ? "doc.zipper"
            : type.conforms(to: .text) ? "doc.text" : "doc"
        let date = Date(timeIntervalSince1970: file.ts)
        return HStack(spacing: 0) {
            Button { receive(file, action: .preview) } label: {
                HStack(spacing: 10) {
                    if !typeSize.isAccessibilitySize {
                        Image(systemName: icon).font(.title3).foregroundStyle(Paper.accent)
                            .frame(width: 36, height: 40)
                            .background(Paper.accent.opacity(0.09), in: RoundedRectangle(cornerRadius: 7))
                            .accessibilityHidden(true)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        Text(file.name).font(.subheadline.weight(.semibold))
                            .lineLimit(2).truncationMode(.middle).multilineTextAlignment(.leading)
                        HStack(spacing: 4) {
                            if ready && !connection.isDemo {
                                Image(systemName: "checkmark.circle.fill").foregroundStyle(Paper.success)
                                    .accessibilityLabel(wording("Received", "已接收"))
                            }
                            Text("\(size(file.size)) · \(date.formatted(date: Calendar.current.isDateInToday(date) ? .omitted : .numeric, time: .shortened))")
                                .multilineTextAlignment(.leading)
                        }.font(.caption).foregroundStyle(Paper.muted)
                        if let issue = inbox.retries[file], !ready {
                            Text(issue).font(.caption).lineLimit(2).foregroundStyle(Paper.error)
                        }
                    }
                    Spacer(minLength: 0)
                }.padding(.leading, 12).padding(.vertical, 12).frame(minHeight: 68).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("transfer.open")
            .accessibilityHint(wording("Touch and hold for more actions", "长按可查看更多操作"))
            if !ready {
                let retry = inbox.retries[file] != nil
                Button { receive(file, action: .download) } label: {
                    Image(systemName: retry ? "arrow.clockwise" : "arrow.down.circle")
                        .font(.title3).frame(width: 44, height: 44)
                }
                .accessibilityLabel(retry ? wording("Retry", "重试") : wording("Download", "下载"))
            } else if !typeSize.isAccessibilitySize {
                Button { receive(file, action: .share) } label: {
                    Image(systemName: "square.and.arrow.up").font(.title3).frame(width: 44, height: 44)
                }
                .accessibilityLabel(wording("Share", "分享"))
                .accessibilityIdentifier("transfer.share")
            }
            Menu { actions(file, type: type) } label: {
                Image(systemName: "ellipsis").font(.title3).frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }.accessibilityLabel(wording("File actions", "文件操作"))
                .accessibilityIdentifier("transfer.more")
        }
        .padding(.trailing, 4).outlined()
        .contextMenu { actions(file, type: type) }
        .disabled(task != nil || inbox.manual || (!ready && inbox.receiving != nil))
    }

    @ViewBuilder private func actions(_ file: DropFile, type: UTType) -> some View {
        Button { receive(file, action: .preview) } label: {
            Label(wording("Open", "打开"), systemImage: "eye")
        }
        if !connection.isDemo && !inbox.local.contains(file) {
            Button { receive(file, action: .download) } label: {
                Label(wording("Download", "下载"), systemImage: "arrow.down.circle")
            }
        }
        if type.conforms(to: .plainText) && file.size <= 1024 * 1024 {
            Button { receive(file, action: .copyText) } label: {
                Label(wording("Copy text", "复制文字"), systemImage: "text.alignleft")
            }
        }
        Button { receive(file, action: .copyFile) } label: {
            Label(type.conforms(to: .image) ? wording("Copy image", "复制图片") : wording("Copy file", "复制文件"),
                  systemImage: "doc.on.doc")
        }
        Button { receive(file, action: .share) } label: {
            Label(wording("Share", "分享"), systemImage: "square.and.arrow.up")
        }
        Button { receive(file, action: .save) } label: {
            Label(wording("Save to Files", "存储到文件"), systemImage: "folder")
        }
    }

    private func report(_ error: Error, repeating action: RetryAction? = nil) {
        failed = true
        retry = nil
        guard !(error is CancellationError), !Task.isCancelled else {
            notice = wording("Transfer canceled", "已取消传输")
            return
        }
        let issue = TransferIssue(error)
        notice = issue.text
        switch issue.action {
        case .settings: retry = .settings
        case .retry: retry = action
        case .none: break
        }
    }

    @MainActor private func receive(_ file: DropFile, action: FileAction) {
        guard task == nil, inbox.beginManual() else { return }
        let mode = connection.modeID
        current = file.name
        progress = 0
        notice = ""
        retry = nil
        task = Task { @MainActor in
            defer {
                task = nil
                inbox.endManual(connection, mode: mode)
            }
            do {
                guard mode == connection.modeID else { throw CancellationError() }
                let staged: TransferFile
                if let cached, cached.record == file, FileManager.default.fileExists(atPath: cached.url.path) {
                    staged = cached
                } else {
                    cached = nil
                    if connection.isDemo {
                        staged = TransferFile(file, at: try DemoInbox.prepare(file))
                    } else {
                        staged = try await inbox.prepare(file, connection: connection) { progress = $0 }
                    }
                }
                let content = action == .copyText ? try await staged.plainText() : nil
                try Task.checkCancellation()
                guard mode == connection.modeID, UIApplication.shared.applicationState == .active
                else { throw CancellationError() }
                cached = staged
                failed = false
                switch action {
                case .download:
                    notice = wording("Received", "接收完成") + " · " + file.name
                case .preview:
                    if QLPreviewController.canPreview(staged.url as NSURL) {
                        preview = staged.url
                    } else {
                        presented = ExportedFile(file: staged, saving: false)
                    }
                case .share, .save:
                    presented = ExportedFile(file: staged, saving: action == .save)
                case .copyText, .copyFile:
                    let provider: NSItemProvider
                    if let content { provider = NSItemProvider(object: content as NSString) }
                    else { provider = staged.provider() }
                    UIPasteboard.general.setItemProviders([provider], localOnly: true,
                                                          expirationDate: Date().addingTimeInterval(300))
                    notice = wording("Copied · 5 min", "已复制 · 5 分钟内可粘贴")
                }
            } catch {
                guard connection.modeID == mode else { return }
                report(error, repeating: .receive(file, action))
            }
        }
    }
    // Process one file at a time. A large video must never block a search or
    // cause an entire selection to be materialized at once.
    private func send(_ selection: [UploadSource]) {
        guard enabled, task == nil, !selection.isEmpty else { return }
        guard inbox.beginManual() else {
            report(PhoneError("busy"), repeating: .send(selection))
            return
        }
        let count = selection.count
        let mode = connection.modeID
        progress = 0
        notice = ""
        retry = nil
        current = wording("Preparing…", "正在准备…")
        task = Task { @MainActor in
            defer {
                task = nil
                inbox.endManual(connection, mode: mode)
            }
            var pending = selection[...]
            do {
                while let item = pending.first {
                    try Task.checkCancellation()
                    guard mode == connection.modeID else { throw CancellationError() }
                    let prefix = count > 1 ? "\(count - pending.count + 1)/\(count) · " : ""
                    current = prefix + wording("Preparing…", "正在准备…")
                    progress = 0
                    let picked: PickedMedia?
                    let url: URL
                    switch item {
                    case .drop(let drop):
                        var iterator = drop.makeAsyncIterator()
                        guard let staged = try await iterator.next() else { throw PhoneError("local_file") }
                        try Task.checkCancellation()
                        // A provider stream is single use. Keep the protected file until the
                        // upload succeeds or the user dismisses the retry.
                        pending[pending.startIndex] = .staged(staged)
                        picked = staged
                        url = staged.url
                    case .staged(let staged):
                        picked = staged
                        url = staged.url
                    case .file(let file):
                        picked = nil
                        url = file
                    case .photo(let photo):
                        picked = try await photo.loadTransferable(type: PickedMedia.self)
                        guard let source = picked?.url else { throw PhoneError("local_file") }
                        url = source
                    }
                    defer { withExtendedLifetime(picked) {} }
                    try Task.checkCancellation()
                    guard mode == connection.modeID else { throw CancellationError() }
                    current = prefix + wording("Uploading · ", "正在上传 · ") + url.lastPathComponent
                    _ = try await connection.upload(url) { progress = $0 }
                    pending.removeFirst()
                }
                failed = false
                notice = wording(count == 1 ? "Uploaded" : "Uploaded \(count) files", "已上传 \(count) 项")
            } catch {
                guard connection.modeID == mode else { return }
                let completed = count - pending.count
                report(error, repeating: .send(Array(pending)))
                if count > 1 { notice = "\(completed)/\(count) · \(notice)" }
            }
        }
    }
}
