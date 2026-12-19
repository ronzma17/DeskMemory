import SwiftUI
import CoreTransferable
import PhotosUI
import UniformTypeIdentifiers

// File representations let Photos vend large videos without loading them into Data.
// The provider's URL can go away once the import closure returns.
private final class PickedMedia: Transferable, @unchecked Sendable {
    let url: URL
    private let staging: URL

    private init(source: URL) throws {
        let fileManager = FileManager.default
        let attributes = try source.resourceValues(forKeys: [.fileSizeKey, .isRegularFileKey, .isSymbolicLinkKey])
        guard attributes.isRegularFile == true, attributes.isSymbolicLink != true,
              let size = attributes.fileSize, size >= 0 else { throw PhoneError("local_file") }
        guard size <= 512 * 1024 * 1024 else { throw PhoneError("too_large") }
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

private struct SharedFile: Identifiable {
    let id = UUID()
    let url: URL
}

private struct SharePanel: UIViewControllerRepresentable {
    let file: URL
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [file], applicationActivities: nil)
    }
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

struct Transfers: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    let session: SessionInfo
    @State private var incoming: [DropFile] = []
    @State private var filePicker = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var loading = false
    @State private var listError: String?
    @State private var task: Task<Void, Never>?
    @State private var progress = 0.0
    @State private var current = ""
    @State private var notice = ""
    @State private var failed = false
    @State private var shared: SharedFile?
    @State private var stagedURL: URL?
    @State private var visible = false
    @State private var refreshID = UUID()

    private var enabled: Bool { !connection.isDemo && (!connection.isSnapshot || connection.snapshotFolder) }
    private func size(_ count: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(count), countStyle: .binary)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if !enabled {
                    DeskNotice(symbol: "arrow.up.arrow.down", title: wording("Connect to transfer", "连接后即可秒传"),
                               message: wording("Choose the sync folder instead of a single snapshot, or connect live.",
                                                "请选择同步文件夹或实时连接。单个离线文件只提供记录查询。"))
                } else {
                    sendPanel
                    if task != nil {
                        status
                    } else if !notice.isEmpty {
                        Label(notice, systemImage: failed ? "exclamationmark.circle" : "checkmark.circle")
                            .font(.callout).foregroundStyle(failed ? Paper.error : Paper.success)
                    }
                    incomingPanel
                }
            }.padding(18)
        }
        .deskPage().navigationTitle(wording("Transfer", "秒传"))
        .task(id: refreshID) { await refresh() }
        .refreshable { await refresh() }
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .onChange(of: phase) { _, value in
            if value == .active && visible && task == nil { refreshID = UUID() }
        }
        .onChange(of: connection.modeID) { _, _ in task?.cancel() }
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
        .sheet(item: $shared, onDismiss: {
            if let stagedURL { cleanStagedFile(stagedURL) }
            stagedURL = nil
        }) { file in
            SharePanel(file: file.url)
        }
    }

    private var sendPanel: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(wording("Send to computer", "发到电脑")).font(.title3.bold())
            if connection.isSnapshot {
                Label(wording("Files go to “From iPhone” in your cloud folder. Anyone with folder access can read them. Your drive syncs when online.",
                              "文件存入云盘的「From iPhone」文件夹，有权限的人可直接读取。联网后由云盘同步。"),
                      systemImage: "icloud").foregroundStyle(Paper.muted).font(.footnote)
            }
            Button { filePicker = true } label: {
                Label(wording("Choose files", "选择文件"), systemImage: "folder")
            }.buttonStyle(DeskButton(primary: true)).disabled(task != nil)
            PhotosPicker(selection: $photos, maxSelectionCount: 20, matching: .any(of: [.images, .videos]),
                         preferredItemEncoding: .current) {
                Label(wording("Photos and videos", "照片与视频"), systemImage: "photo.on.rectangle")
            }.buttonStyle(DeskButton()).disabled(task != nil)
            Text(wording("Up to \(size(session.maxBytes)) per file. Keep the app open while sending.",
                         "单个文件上限 \(size(session.maxBytes))。传输期间请保持应用打开。"))
                .font(.footnote).foregroundStyle(Paper.muted)
        }.padding(16).outlined()
    }

    private var status: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(current).lineLimit(2).font(.callout.weight(.medium))
            HStack {
                ProgressView(value: progress)
                Text(progress, format: .percent.precision(.fractionLength(0))).font(.caption.monospacedDigit())
                Button(wording("Cancel", "取消"), role: .cancel) { task?.cancel() }
                    .frame(minHeight: 44)
            }
        }
    }

    @ViewBuilder private var incomingPanel: some View {
        HStack {
            Text(wording("From computer", "电脑发来的文件")).font(.headline)
            Spacer()
            if loading { ProgressView() }
            else {
                Button { refreshID = UUID() } label: {
                    Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
                }.accessibilityLabel(wording("Refresh", "刷新"))
            }
        }
        if let listError {
            DeskNotice(symbol: "wifi.exclamationmark", title: wording("Can’t load files", "暂时无法加载"),
                       message: listError) { refreshID = UUID() }
            if task == nil { SavedCopyButton() }
        } else if incoming.isEmpty && !loading {
            DeskNotice(symbol: "tray", title: wording("No files yet", "暂无文件"),
                       message: connection.isSnapshot
                            ? wording("On your computer, place files in “To iPhone”, then pull down to refresh.",
                                      "在电脑上把文件放入「To iPhone」文件夹后，下拉刷新。")
                            : wording("Share a file on your computer, then pull down to refresh.",
                                      "在电脑端共享文件后，下拉刷新。"))
        }
        ForEach(incoming) { file in
            Button { receive(file) } label: {
                HStack(spacing: 12) {
                    Image(systemName: "doc").foregroundStyle(Paper.accent)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(file.name).font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                        Text("\(size(file.size)) · \(Date(timeIntervalSince1970: file.ts).formatted(date: .numeric, time: .shortened))")
                            .font(.caption).foregroundStyle(Paper.muted)
                    }
                    Spacer()
                    Image(systemName: "arrow.down.circle").font(.title2).foregroundStyle(Paper.accent)
                }.padding(14).outlined()
            }.buttonStyle(.plain).disabled(task != nil)
                .accessibilityHint(wording("Download and share", "下载并分享"))
        }
    }

    @MainActor private func refresh() async {
        guard enabled && !loading else { return }
        loading = true
        defer { loading = false }
        do {
            let files = try await connection.files()
            try Task.checkCancellation()
            incoming = files
            listError = nil
        } catch { if !Task.isCancelled { listError = error.localizedDescription } }
    }

    private func report(_ error: Error) {
        failed = true
        notice = error is CancellationError || Task.isCancelled
            ? wording("Transfer canceled.", "已取消传输。") : error.localizedDescription
    }

    private func cleanStagedFile(_ url: URL) {
        let directory = url.deletingLastPathComponent()
        guard directory.deletingLastPathComponent().standardizedFileURL == Download.folder.standardizedFileURL,
              UUID(uuidString: directory.lastPathComponent) != nil else { return }
        try? FileManager.default.removeItem(at: directory)
    }

    private func receive(_ file: DropFile) {
        guard task == nil else { return }
        let mode = connection.modeID
        current = file.name
        progress = 0
        notice = ""
        task = Task { @MainActor in
            defer { task = nil }
            do {
                guard mode == connection.modeID else { throw CancellationError() }
                let url = try await connection.download(file) { progress = $0 }
                if Task.isCancelled || mode != connection.modeID {
                    cleanStagedFile(url)
                    throw CancellationError()
                }
                stagedURL = url
                shared = SharedFile(url: url)
            } catch { report(error) }
        }
    }

    // Process one file at a time. A large video must never block a search or
    // cause an entire selection to be materialized at once.
    private func send(files: [URL] = [], media: [PhotosPickerItem] = []) {
        let count = files.count + media.count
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
                    if index < files.count {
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
                notice = connection.isSnapshot
                    ? wording("Saved \(count) to the sync folder.", "已将 \(count) 项存入同步文件夹。")
                    : wording("Sent \(count) to \(session.name).", "已向 \(session.name) 发送 \(count) 项。")
            } catch {
                report(error)
                notice = "\(completed)/\(count) · \(notice)"
            }
        }
    }
}
