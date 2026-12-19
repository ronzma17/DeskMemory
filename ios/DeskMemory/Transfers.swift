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

// Only compare file metadata while the app is open. Download bytes strictly on
// demand. A missing provider or a device asleep should not wake the phone.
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
        let base = visible ? 3 : 15
        let scale = 1 << min(max(errors, 0), 6)
        return min(120, base * scale * (lowPower ? 3 : 1))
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
    private var owner: Watch?
    private var request: UUID?
    private var errors = 0

    func clear() {
        state = InboxState()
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
        mode == owner?.mode ? state.items : []
    }

    func watch(_ watch: Watch, connection: Connection) async {
        guard !Task.isCancelled, watch.mode == connection.modeID else { return }
        if owner?.mode != watch.mode || !watch.connected { clear() }
        owner = watch
        request = nil
        loading = false
        guard watch.active && watch.connected else { return }
        if watch.visible && !state.unread.isEmpty {
            state.read()
            connection.inboxHistory?.remember(state.items)
        }
        while !Task.isCancelled, watch == owner, connection.modeID == watch.mode {
            await refresh(connection)
            let delay = InboxState.interval(visible: watch.visible,
                                            lowPower: ProcessInfo.processInfo.isLowPowerModeEnabled,
                                            errors: errors)
            do { try await Task.sleep(for: .seconds(delay)) } catch { return }
        }
    }

    func refresh(_ connection: Connection, manual: Bool = false) async {
        guard let watch = owner, watch.active, watch.connected, watch.mode == connection.modeID,
              !Task.isCancelled, request == nil else { return }
        let id = UUID()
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
            guard request == id, !Task.isCancelled, connection.modeID == watch.mode else { return }
            if !state.known || state.items != next {
                let history = connection.inboxHistory
                let viewed = !state.known && !watch.visible ? history?.viewed(in: next) : nil
                state.replace(next, visible: watch.visible, viewed: viewed)
                if watch.visible { history?.remember(next) }
            }
            if problem != nil { problem = nil }
            errors = 0
        } catch {
            guard request == id, !Task.isCancelled, !(error is CancellationError),
                  connection.modeID == watch.mode else { return }
            errors += 1
            if (manual || !state.known || errors >= 2) && problem != error.localizedDescription {
                problem = error.localizedDescription
            }
        }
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

private enum FileAction { case preview, share, save, copyFile, copyText }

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
                if !enabled && !connection.isDemo {
                    DeskNotice(symbol: "arrow.up.arrow.down", title: wording("Connect to transfer", "连接后即可秒传"),
                               message: wording("Set up transfers in connection settings. Your saved records stay available offline.",
                                                "请在连接设置中配置秒传。已保存的记录仍可离线查阅。"))
                } else {
                    if connection.isDemo {
                        Label(wording("Sample files · Connect your computer to send files.",
                                      "演示文件 · 连接电脑后即可发送文件。"), systemImage: "sparkles")
                            .font(.subheadline).foregroundStyle(Paper.muted)
                    } else {
                        sendPanel
                    }
                    incomingPanel
                }
            }.padding(18)
        }
        .deskPage().navigationTitle(wording("Transfer", "秒传"))
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if task != nil || !notice.isEmpty { status }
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
            if connection.isCloud {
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
        guard enabled, task == nil else { return false }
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
            if !demo {
                if inbox.loading { ProgressView() }
                else {
                    Button { Task { await inbox.refresh(connection, manual: true) } } label: {
                        Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
                    }.accessibilityLabel(wording("Refresh", "刷新"))
                }
            }
        }
        if let issue = inbox.problem, !demo {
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
        let icon = type.conforms(to: .image) ? "photo" : type.conforms(to: .movie) ? "film"
            : type.conforms(to: .text) ? "doc.text" : "doc"
        return HStack(spacing: 0) {
            Button { receive(file, action: .preview) } label: {
                HStack(spacing: 12) {
                    Image(systemName: icon).font(.title2).foregroundStyle(Paper.accent).frame(width: 32)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(file.name).font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                        Text("\(size(file.size)) · \(Date(timeIntervalSince1970: file.ts).formatted(date: .numeric, time: .shortened))")
                            .font(.caption).foregroundStyle(Paper.muted)
                    }
                    Spacer(minLength: 0)
                }.padding(.leading, 14).padding(.vertical, 16).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("transfer.open")
            .accessibilityHint(wording("Touch and hold for more actions", "长按可查看更多操作"))
            Menu { actions(file, type: type) } label: {
                Image(systemName: "ellipsis.circle").font(.title2).frame(width: 48, height: 48)
            }.accessibilityLabel(wording("File actions", "文件操作"))
        }
        .outlined()
        .contextMenu { actions(file, type: type) }
        .disabled(task != nil)
    }

    @ViewBuilder private func actions(_ file: DropFile, type: UTType) -> some View {
        Button { receive(file, action: .preview) } label: {
            Label(wording("Open", "打开"), systemImage: "eye")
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
        task = Task { @MainActor in
            defer { task = nil }
            do {
                guard mode == connection.modeID else { throw CancellationError() }
                let staged: TransferFile
                if let cached, cached.record == file, FileManager.default.fileExists(atPath: cached.url.path) {
                    staged = cached
                } else {
                    cached = nil
                    let url: URL
                    if connection.isDemo {
                        url = try DemoInbox.prepare(file)
                    } else {
                        url = try await connection.download(file) { progress = $0 }
                    }
                    staged = TransferFile(file, at: url)
                }
                let content = action == .copyText ? try await staged.plainText() : nil
                try Task.checkCancellation()
                guard mode == connection.modeID, UIApplication.shared.applicationState == .active
                else { throw CancellationError() }
                cached = staged
                failed = false
                switch action {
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
        task = Task { @MainActor in
            defer { task = nil }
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
