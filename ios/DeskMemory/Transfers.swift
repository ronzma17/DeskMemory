import SwiftUI
import QuickLook
import CoreTransferable
import PhotosUI
import UniformTypeIdentifiers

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

// Metadata polling only runs in the foreground. Automatic downloads require the Transfer tab.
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
            connected = !connection.isDemo && (connection.isCloud ? connection.cloudOnline
                : (!connection.isSnapshot || connection.snapshotFolder))
        }
    }

    @Published private(set) var state = InboxState()
    @Published private(set) var loading = false
    @Published private(set) var problem: String?
    @Published private(set) var receiving: DropFile?
    @Published private(set) var fraction = 0.0
    @Published private(set) var received: DropFile?
    @Published private(set) var retries: [DropFile: String] = [:]
    @Published private(set) var local: Set<DropFile> = []
    private var owner: Watch?
    private var generation = UUID()
    private var request: UUID?
    private var errors = 0
    private var plan = ReceiptPlan()
    private var worker: Task<Void, Never>?
    private var workerID = UUID()
    private var manual = false
    private var cachedLoaded = false
    private var live: [TransferFile] = []

    func clear() {
        workerID = UUID()
        worker?.cancel()
        worker = nil
        plan = ReceiptPlan()
        local = []
        live.removeAll()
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
            let next = try await connection.files()
            guard request == id, generation == instance, !Task.isCancelled, connection.modeID == watch.mode else { return }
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
            if (manual || !state.known || errors >= 2) && problem != error.localizedDescription {
                problem = error.localizedDescription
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
    func beginManual() { manual = true; received = nil }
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
                self.retries[file] = error.localizedDescription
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
        let cache = connection.inboxCache
        if let saved = live.first(where: { $0.record == file && FileManager.default.fileExists(atPath: $0.url.path) }) {
            ready(file, connection: connection)
            return saved
        }
        if let cache, let url = try await cache.retrieve(file) {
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
        if let cache {
            try await cache.store(file, from: url)
            let saved = await cache.list()
            guard owner?.mode == mode, mode == connection.modeID else { throw CancellationError() }
            local = Set(saved)
        } else {
            live.insert(staged, at: 0)
            while live.count > 12 || live.reduce(0, { $0 + $1.record.size }) > 1024 * 1024 * 1024 {
                live.removeLast()
            }
            local = Set(live.map(\.record))
        }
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
private enum DemoInbox {
    static let entries: [(DropFile, Data)] = {
        let ts = Date().timeIntervalSince1970
        let bill = UIImage(named: "Bill")?.jpegData(compressionQuality: 0.92) ?? Data()
        let notes = Data(wording("Review chapters 3 and 5. Meet at the library at 4 pm.",
                                 "重点复习第 3 章和第 5 章。下午四点在图书馆见。").utf8)
        return [
            (DropFile(id: "example-bill", name: wording("Power bill.jpg", "电费账单.jpg"),
                      size: bill.count, ts: ts), bill),
            (DropFile(id: "example-notes", name: wording("Study notes.txt", "复习笔记.txt"),
                      size: notes.count, ts: ts - 240), notes)
        ]
    }()

    static func prepare(_ file: DropFile) throws -> URL {
        guard let entry = entries.first(where: { $0.0 == file }), !entry.1.isEmpty else { throw PhoneError("missing") }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let staged = Download(url)
        try entry.1.write(to: url, options: [.atomic, .completeFileProtection])
        return try staged.stage(named: file.name)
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

struct Transfers: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var inbox: TransferInbox
    let session: SessionInfo
    @State private var isTargeted = false
    @State private var filePicker = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var task: Task<Void, Never>?
    @State private var progress = 0.0
    @State private var current = ""
    @State private var notice = ""
    @State private var failed = false
    @State private var presented: ExportedFile?
    @State private var preview: URL?
    @State private var cached: TransferFile?

    private var enabled: Bool {
        !connection.isDemo && (connection.isCloud ? connection.cloudOnline
            : (!connection.isSnapshot || connection.snapshotFolder))
    }
    private func size(_ count: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(count), countStyle: .binary)
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                if !enabled && !connection.isDemo && inbox.rows(for: connection.modeID).isEmpty {
                    DeskNotice(symbol: "arrow.up.arrow.down", title: wording("Connect to transfer", "连接后即可秒传"),
                               message: wording("Set up transfers in connection settings. Your saved records stay available offline.",
                                                "请在连接设置中配置秒传。已保存的记录仍可离线查阅。"))
                } else {
                    if connection.isDemo {
                        Label(wording("Sample files · Connect your computer to send files.",
                                      "演示文件 · 连接电脑后即可发送文件。"), systemImage: "sparkles")
                            .font(.subheadline).foregroundStyle(Paper.muted)
                    } else if enabled {
                        sendPanel.disabled(inbox.receiving != nil)
                    } else {
                        Label(wording("Saved on this iPhone", "已保存在这台 iPhone 上"), systemImage: "internaldrive")
                    }
                    incomingPanel
                }
            }.padding(18)
        }
        .deskPage().navigationTitle(wording("Transfer", "秒传"))
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if task != nil { status }
            else if let file = inbox.receiving { receivingStatus(file) }
            else if !notice.isEmpty { status }
            else if let file = inbox.received {
                Label(wording("Received · \(file.name)", "接收完成 · \(file.name)"), systemImage: "checkmark.circle.fill")
                    .font(.callout.weight(.medium)).foregroundStyle(Paper.success).lineLimit(2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding().background(.regularMaterial)
                    .accessibilityIdentifier("transfer.received")
            }
        }
        .task(id: inbox.received) {
            guard let file = inbox.received else { return }
            do { try await Task.sleep(for: .seconds(4)) } catch { return }
            if file == inbox.received { inbox.dismissReceipt() }
        }
        .refreshable { await inbox.refresh(connection, manual: true) }
        .onChange(of: connection.modeID) { _, _ in task?.cancel(); cached = nil }
        .fileImporter(isPresented: $filePicker, allowedContentTypes: [.data], allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls): send(files: urls)
            case .failure(let error): report(error)
            }
        }
        .onChange(of: photos) { _, selection in
            guard !selection.isEmpty else { return }
            photos = []
            send(media: selection)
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
            Text(wording("Send to computer", "发到电脑")).font(.headline)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 10) { sendButtons.fixedSize(horizontal: true, vertical: false) }
                VStack(spacing: 10) { sendButtons }
            }
            if connection.isCloud || connection.isICloud {
                Label(wording("Your computer receives files when it’s online and DeskMemory is running.",
                              "电脑联网并运行 DeskMemory 后自动接收文件。"),
                      systemImage: "icloud").foregroundStyle(Paper.muted).font(.footnote)
            } else if connection.isSnapshot {
                Label(wording("Your drive syncs when online. Anyone with folder access can read these files.",
                              "联网后由云盘同步。有文件夹权限的人可直接读取文件。"),
                      systemImage: "icloud").foregroundStyle(Paper.muted).font(.footnote)
            }
            Text(wording("Up to \(size(session.maxBytes)) per file. Keep the app open while sending.",
                         "每个文件最多 \(size(session.maxBytes))。传输时请保持应用打开。"))
                .font(.footnote).foregroundStyle(Paper.muted)
        }.padding(16).outlined()
        .overlay {
            if isTargeted && task == nil {
                Label(wording("Drop one file to send", "松开发送一个文件"), systemImage: "arrow.up.doc")
                    .font(.headline).foregroundStyle(Paper.accent)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Paper.panel, in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Paper.accent, lineWidth: 2))
                    .allowsHitTesting(false)
            }
        }
        .onDrop(of: [UTType.data], isTargeted: $isTargeted) { providers in accept(providers) }
    }

    private func accept(_ providers: [NSItemProvider]) -> Bool {
        guard enabled, task == nil, inbox.receiving == nil else { return false }
        guard providers.count == 1, let provider = providers.first,
              let type = TransferDrop.acceptedType(provider.registeredTypeIdentifiers) else {
            failed = true
            notice = wording("Drop one file or use Files to choose several.", "请拖入单个文件，或点「选文件」一次发送多个。")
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
        send(drop: stream)
        return true
    }

    @ViewBuilder private var sendButtons: some View {
        Button { filePicker = true } label: {
            Label(wording("Files", "选文件"), systemImage: "folder")
        }.buttonStyle(DeskButton(primary: true)).disabled(task != nil)
        PhotosPicker(selection: $photos, maxSelectionCount: 20, matching: .any(of: [.images, .videos]),
                     preferredItemEncoding: .current) {
            Label(wording("Photos & videos", "照片与视频"), systemImage: "photo.on.rectangle")
        }.buttonStyle(DeskButton()).disabled(task != nil)
    }

    private func receivingStatus(_ file: DropFile) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(wording("Receiving · \(file.name)", "正在接收 · \(file.name)"))
                    .lineLimit(1).truncationMode(.middle).font(.callout.weight(.medium))
                ProgressView(value: inbox.fraction)
            }
            Text(inbox.fraction, format: .percent.precision(.fractionLength(0)))
                .font(.caption.monospacedDigit())
            Button(wording("Cancel", "取消"), role: .cancel) { inbox.cancel(connection) }
                .frame(minHeight: 44)
        }
        .padding(.horizontal, 18).padding(.vertical, 8).background(.regularMaterial)
        .accessibilityIdentifier("transfer.receiving")
    }

    @ViewBuilder private var status: some View {
        VStack(alignment: .leading, spacing: 4) {
            if task != nil {
                Text(current).lineLimit(2).font(.callout.weight(.medium))
                HStack {
                    ProgressView(value: progress)
                    Text(progress, format: .percent.precision(.fractionLength(0))).font(.caption.monospacedDigit())
                    Button(wording("Cancel", "取消"), role: .cancel) { task?.cancel() }
                        .frame(minHeight: 44)
                }
            } else {
                HStack {
                    Label(notice, systemImage: failed ? "exclamationmark.circle" : "checkmark.circle")
                        .font(.callout).foregroundStyle(failed ? Paper.error : Paper.success)
                    Spacer()
                    Button { notice = "" } label: { Image(systemName: "xmark").frame(width: 44, height: 44) }
                        .accessibilityLabel(wording("Close", "关闭"))
                }
            }
        }.padding(.horizontal, 18).padding(.vertical, 8).background(.regularMaterial)
    }

    @ViewBuilder private var incomingPanel: some View {
        let demo = connection.isDemo
        let incoming = demo ? DemoInbox.entries.map { $0.0 } : inbox.rows(for: connection.modeID)
        HStack {
            Text(demo ? wording("Try these files", "试试这些文件")
                      : wording("From computer", "电脑发来的文件")).font(.headline)
            Spacer()
            if !demo && enabled {
                if inbox.loading { ProgressView() }
                else {
                    Button { Task { await inbox.refresh(connection, manual: true) } } label: {
                        Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
                    }.accessibilityLabel(wording("Refresh", "刷新"))
                }
            }
        }
        if inbox.problem != nil && !inbox.local.isEmpty && !demo {
            Label(wording("Couldn’t refresh. Saved files are still available.",
                          "暂时无法刷新，仍可打开已接收的文件。"), systemImage: "icloud.slash")
                .font(.footnote).foregroundStyle(Paper.muted)
        } else if let issue = inbox.problem, !demo {
            DeskNotice(symbol: "wifi.exclamationmark", title: wording("Can’t update files", "暂时无法更新文件"),
                       message: issue) { Task { await inbox.refresh(connection, manual: true) } }
            if task == nil { SavedCopyButton() }
        } else if incoming.isEmpty && inbox.state.known {
            DeskNotice(symbol: "tray", title: wording("No files yet", "暂无文件"),
                       message: wording("Drag a file into DeskMemory on your computer. It will appear here.",
                                        "将文件拖进电脑端 DeskMemory，发给 iPhone 后会自动出现在这里。"))
        }
        if !incoming.isEmpty {
            Text(wording("Tap to open. Touch and hold to copy, share or save.",
                         "轻点打开，长按复制、分享或保存。"))
                .font(.footnote).foregroundStyle(Paper.muted)
            ForEach(incoming) { file in fileRow(file) }
        }
    }

    private func fileRow(_ file: DropFile) -> some View {
        let ext = (file.name as NSString).pathExtension
        let type = UTType(filenameExtension: ext) ?? .data
        let ready = inbox.local.contains(file) || connection.isDemo
        let icon = type.conforms(to: .image) ? "photo" : type.conforms(to: .movie) ? "film"
            : type.conforms(to: .text) ? "doc.text" : "doc"
        return HStack(spacing: 0) {
            Button { receive(file, action: .preview) } label: {
                HStack(spacing: 12) {
                    Image(systemName: icon).font(.title2).foregroundStyle(Paper.accent).frame(width: 32)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(file.name).font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                        HStack(spacing: 4) {
                            if ready && !connection.isDemo {
                                Image(systemName: "checkmark.circle.fill").foregroundStyle(Paper.success)
                                    .accessibilityLabel(wording("Received", "已接收"))
                            }
                            Text("\(size(file.size)) · \(Date(timeIntervalSince1970: file.ts).formatted(date: .numeric, time: .shortened))")
                        }.font(.caption).foregroundStyle(Paper.muted)
                        if let issue = inbox.retries[file], !ready {
                            Text(issue).font(.caption).lineLimit(2).foregroundStyle(Paper.error)
                        }
                    }
                    Spacer(minLength: 0)
                }.padding(.leading, 14).padding(.vertical, 16).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("transfer.open")
            .accessibilityHint(wording("Touch and hold for more actions", "长按可查看更多操作"))
            if inbox.retries[file] != nil && !ready {
                Button(wording("Retry", "重试")) { receive(file, action: .download) }
                    .font(.callout.weight(.medium)).frame(minWidth: 44, minHeight: 44)
                    .foregroundStyle(Paper.accent)
            }
            Menu { actions(file, type: type) } label: {
                Image(systemName: "ellipsis.circle").font(.title2).frame(width: 48, height: 48)
            }.accessibilityLabel(wording("File actions", "文件操作"))
        }
        .outlined()
        .contextMenu { actions(file, type: type) }
        .disabled(task != nil || (!ready && inbox.receiving != nil))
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

    private func report(_ error: Error) {
        failed = true
        notice = error is CancellationError || Task.isCancelled
            ? wording("Transfer canceled.", "已取消传输。") : error.localizedDescription
    }

    @MainActor private func receive(_ file: DropFile, action: FileAction) {
        guard task == nil else { return }
        let mode = connection.modeID
        current = file.name
        progress = 0
        notice = ""
        inbox.beginManual()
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
                    notice = wording("Received · \(file.name)", "接收完成 · \(file.name)")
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
                    notice = wording("Copied to this iPhone for 5 minutes.", "已复制到此 iPhone，5 分钟内可粘贴。")
                }
            } catch { report(error) }
        }
    }
    // Process one file at a time. A large video must never block a search or
    // cause an entire selection to be materialized at once.
    private func send(files: [URL] = [], media: [PhotosPickerItem] = [], drop: DraggedFile? = nil) {
        let count = drop == nil ? files.count + media.count : 1
        guard task == nil, count > 0 else { return }
        let mode = connection.modeID
        progress = 0
        notice = ""
        current = wording("Preparing…", "正在准备…")
        inbox.beginManual()
        task = Task { @MainActor in
            defer {
                task = nil
                inbox.endManual(connection, mode: mode)
            }
            var completed = 0
            do {
                for index in 0..<count {
                    try Task.checkCancellation()
                    guard mode == connection.modeID else { throw CancellationError() }
                    let prefix = "\(index + 1)/\(count) · "
                    current = prefix + wording("Preparing…", "正在准备…")
                    progress = 0
                    let picked: PickedMedia?
                    let url: URL
                    if let drop {
                        var iterator = drop.makeAsyncIterator()
                        picked = try await iterator.next()
                        try Task.checkCancellation()
                        guard let source = picked?.url else { throw PhoneError("local_file") }
                        url = source
                    } else if index < files.count {
                        picked = nil
                        url = files[index]
                    } else {
                        picked = try await media[index - files.count].loadTransferable(type: PickedMedia.self)
                        guard let source = picked?.url else { throw PhoneError("local_file") }
                        url = source
                    }
                    defer { withExtendedLifetime(picked) {} }
                    try Task.checkCancellation()
                    guard mode == connection.modeID else { throw CancellationError() }
                    current = prefix + url.lastPathComponent
                    _ = try await connection.upload(url) { progress = $0 }
                    completed += 1
                }
                failed = false
                if connection.isCloud {
                    notice = wording("Uploaded \(count). Waiting for your computer to collect them.",
                                     "已上传 \(count) 项，等待电脑接收。")
                } else if connection.isICloud {
                    notice = wording("Queued \(count) for iCloud sync.", "已将 \(count) 项交给 iCloud 同步。")
                } else if connection.isSnapshot {
                    notice = wording("Saved \(count) to the sync folder.", "已将 \(count) 项存入同步文件夹。")
                } else {
                    notice = wording("Sent \(count) to \(session.name).", "已向 \(session.name) 发送 \(count) 项。")
                }
            } catch {
                report(error)
                notice = "\(completed)/\(count) · \(notice)"
            }
        }
    }
}
