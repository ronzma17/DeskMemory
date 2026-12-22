import SwiftUI
import UniformTypeIdentifiers

// This transcript is scoped to one encrypted Drive pairing. It has no AI
// session, chat history, usage meter, clipboard observer or automatic sharing.
struct DeviceMessagesView<FileActions: View>: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var inbox: TransferInbox
    let session: SessionInfo
    let reading: Bool
    let canAttach: Bool
    let openSettings: () -> Void
    let selectFiles: () -> Void
    let selectPhotos: () -> Void
    let previewFile: (DropFile) -> Void
    let fileActions: (DropFile) -> FileActions

    private enum Focus: Hashable { case compose, search }
    @FocusState private var focus: Focus?
    @State private var draft = ""
    @State private var searching = false
    @State private var query = ""
    @State private var saveError: String?
    @State private var nearEnd = true
    @State private var sent = 0
    @State private var copied: String?
    private let endID = "device-messages-bottom"

    private var name: String {
        connection.computerAlias ?? (connection.isDemo ? Demo.session.name : session.name)
    }

    private var term: String {
        searching ? query.trimmingCharacters(in: .whitespacesAndNewlines) : ""
    }

    private var canSend: Bool {
        reading && connection.canMessage && draft.utf8.count <= DeviceMessage.textLimit &&
            !draft.utf8.contains(0) && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var canMarkRead: Bool {
        reading && nearEnd && !searching && connection.messageUnreadCount > 0
    }

    private var hasQueuedText: Bool {
        !connection.isDemo && connection.deviceMessages.contains { $0.outgoing && $0.delivery == .queued }
    }

    var body: some View {
        VStack(spacing: 0) {
            if searching { searchBar }
            transcript
            if !searching {
                syncStatus
                if connection.canMessage { composer }
            }
        }
        .deskPage()
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button {
                    searching.toggle()
                    if !searching { query = "" }
                    focus = searching ? .search : nil
                } label: { Image(systemName: searching ? "xmark" : "magnifyingglass") }
                .accessibilityLabel(searching ? wording("Close search", "关闭搜索")
                                              : wording("Search messages", "搜索消息"))
                .accessibilityIdentifier("messages.search")
            }
            ToolbarItem(placement: .principal) {
                VStack(spacing: 1) {
                    Text(name).font(.headline).lineLimit(1).truncationMode(.middle)
                    if connection.isDemo {
                        Text(wording("Demo · Only on this iPhone", "演示 · 仅保存在本机"))
                            .font(.caption).foregroundStyle(Paper.muted).lineLimit(1)
                    } else {
                        ComputerIndicator(signal: inbox.desktop)
                    }
                }
            }
            ToolbarItem(placement: .topBarTrailing) { DeviceSettingsButton() }
        }
        .onAppear { if reading { connection.setMessagesVisible(true) } }
        .onDisappear { if reading { connection.setMessagesVisible(false) } }
        .onChange(of: reading) { _, active in connection.setMessagesVisible(active) }
        .task(id: canMarkRead) {
            // A foreground return also re-enables Drive on the enclosing
            // privacy gate. Let that scene update finish before persisting.
            if canMarkRead && !Task.isCancelled { connection.markMessagesRead() }
        }
        .task(id: copied) {
            guard copied != nil else { return }
            do { try await Task.sleep(for: .seconds(2)) } catch { return }
            copied = nil
        }
    }

    private var searchBar: some View {
        HStack(spacing: 9) {
            Image(systemName: "magnifyingglass").foregroundStyle(Paper.muted)
            TextField(wording("Search text or filenames", "搜索消息或文件名"), text: $query)
                .focused($focus, equals: .search)
                .textInputAutocapitalization(.never).autocorrectionDisabled()
                .submitLabel(.search).accessibilityIdentifier("messages.query")
            if !query.isEmpty {
                Button { query = ""; focus = .search } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(Paper.muted)
                        .frame(width: 44, height: 44)
                }
                .accessibilityLabel(wording("Clear", "清空")).accessibilityIdentifier("messages.clear")
            }
        }
        .padding(.leading, 13).frame(minHeight: 44)
        .outlined(radius: 12).padding(.horizontal, 16).padding(.vertical, 9)
    }

    private var transcript: some View {
        // Sample file names and even text-file byte counts change with the
        // selected language. Resolve once for search, preview and all actions.
        let samples = connection.isDemo ? DemoInbox.entries.map { $0.0 } : []
        let lines = MessageLine.lines(connection.deviceMessages, term: term, samples: samples)
        return ScrollViewReader { scroll in
            ScrollView {
                LazyVStack(spacing: 0) {
                    if lines.isEmpty {
                        emptyState
                    }
                    ForEach(lines) { line in
                        message(line)
                    }
                    Color.clear.frame(height: 8).id(endID)
                        .onAppear { nearEnd = true }
                        .onDisappear { nearEnd = false }
                }
                .padding(.horizontal, 16)
            }
            .scrollDismissesKeyboard(.interactively)
            .defaultScrollAnchor(.bottom)
            .overlay(alignment: .bottomTrailing) {
                if !nearEnd && !searching {
                    Button { scroll.scrollTo(endID, anchor: .bottom) } label: {
                        Image(systemName: "arrow.down").font(.headline)
                            .frame(width: 44, height: 44).outlined(radius: 22)
                    }
                    .accessibilityLabel(wording("Latest messages", "回到最新消息"))
                    .accessibilityIdentifier("messages.latest").padding(12)
                }
            }
            .onChange(of: lines.last?.id) { _, _ in
                if nearEnd && !searching { scroll.scrollTo(endID, anchor: .bottom) }
            }
            .onChange(of: sent) { _, _ in scroll.scrollTo(endID, anchor: .bottom) }
            .onChange(of: searching) { _, shown in
                if !shown { scroll.scrollTo(endID, anchor: .bottom) }
            }
        }
    }

    @ViewBuilder private var emptyState: some View {
        if !term.isEmpty {
            DeskNotice(symbol: "magnifyingglass", title: wording("No matching messages", "没有匹配的消息"))
                .padding(.vertical, 36)
        } else if connection.canMessage {
            DeskNotice(symbol: "bubble.left.and.bubble.right",
                       title: wording("Messages with your computer", "与电脑互发消息"),
                       message: wording("Send text here or tap + to send a file. Use the latest DeskMemory on both devices.",
                                        "输入文字，或点「＋」发送文件。请在两台设备上使用最新版 DeskMemory。"))
                .padding(.vertical, 36)
        }
    }

    private func message(_ line: MessageLine) -> some View {
        let item = line.item
        return VStack(spacing: 0) {
            if line.newDay {
                HStack(spacing: 7) {
                    if Calendar.current.isDateInToday(line.date) { Text(wording("Today", "今天")) }
                    else { Text(line.date, format: .dateTime.year().month().day()) }
                    if !connection.isDemo {
                        Text("·")
                        Label(wording("Encrypted", "已加密"), systemImage: "lock")
                    }
                }
                .font(.caption).foregroundStyle(Paper.muted).padding(.top, 15)
            }
            VStack(alignment: item.outgoing ? .trailing : .leading, spacing: 6) {
                if line.header {
                    MessageCaption(item: item, peer: name, demo: connection.isDemo, copied: copied == item.id)
                }
                if let file = line.file {
                    fileCard(file, outgoing: item.outgoing)
                } else {
                    Text(verbatim: item.text)
                        .font(.body).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .modifier(MessageBackground(outgoing: item.outgoing))
                        .contextMenu {
                            Button {
                                copyOnPhone(item.text, type: .utf8PlainText)
                                copied = item.id
                            } label: {
                                Label(wording("Copy", "复制"), systemImage: "doc.on.doc")
                            }
                            ShareLink(item: item.text) {
                                Label(wording("Share", "分享"), systemImage: "square.and.arrow.up")
                            }
                        }
                }
                if !line.header && copied == item.id {
                    Text(wording("Copied", "已复制")).font(.caption).foregroundStyle(Paper.success)
                }
            }
            .padding(.top, line.header ? 15 : 6)
            .padding(item.outgoing ? .leading : .trailing, 28)
            .frame(maxWidth: .infinity, alignment: item.outgoing ? .trailing : .leading)
        }
    }

    @ViewBuilder private func fileCard(_ file: DropFile, outgoing: Bool) -> some View {
        if outgoing {
            // Upload success doesn't leave a second unencrypted file on this device.
            MessageFileLabel(file: file, incoming: false, state: "")
                .modifier(MessageBackground(outgoing: true))
                .contextMenu {
                    Button { copyOnPhone(file.name, type: .utf8PlainText) } label: {
                        Label(wording("Copy filename", "复制文件名"), systemImage: "doc.on.doc")
                    }
                }
        } else {
            let local = inbox.local.contains(file) || connection.isDemo
            let expired = !local && inbox.state.known && !inbox.state.items.contains(file)
            let label = expired ? wording("No longer available", "文件已失效")
                : local ? "" : wording("Download", "下载")
            Button { previewFile(file) } label: {
                MessageFileLabel(file: file, incoming: !expired, state: label)
                    .modifier(MessageBackground(outgoing: false))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("messages.open")
            .contextMenu { if !expired { fileActions(file) } }
            .disabled(expired || inbox.manual || (!local && inbox.receiving != nil))
        }
    }

    @ViewBuilder private var syncStatus: some View {
        if !connection.canMessage {
            Button(action: openSettings) {
                Label(wording("Connect Google Drive to exchange messages", "连接 Google Drive 即可互发消息"),
                      systemImage: "qrcode.viewfinder")
            }
            .buttonStyle(DeskButton(primary: true)).padding(16)
        } else if !connection.isDemo && !connection.cloudOnline {
            Label(PhoneError("drive_config").localizedDescription, systemImage: "exclamationmark.circle")
                .font(.footnote).foregroundStyle(Paper.error).padding(.horizontal, 16)
        } else if let issue = connection.messageProblem {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 3) {
                    Label(issue, systemImage: "exclamationmark.circle")
                        .foregroundStyle(Paper.error)
                    if hasQueuedText { queuedHint }
                }
                .font(.footnote).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Button(wording("Retry", "重试")) { Task { await connection.refreshMessages() } }
                    .disabled(connection.messageSyncing).frame(minHeight: 44)
                    .accessibilityIdentifier("messages.retry")
            }.padding(.horizontal, 16)
        } else if hasQueuedText && !connection.messageSyncing {
            queuedHint.font(.footnote).padding(.vertical, 5)
        }
    }

    private var queuedHint: some View {
        Label(wording("Saved on this iPhone. Will send when connected.", "已保存在本机，联网后自动发送"),
              systemImage: "icloud.slash")
            .foregroundStyle(Paper.muted)
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 7) {
            if draft.utf8.count > DeviceMessage.textLimit || draft.utf8.contains(0) {
                Text(DeviceMessageIssue.invalidText.localizedDescription)
                    .font(.footnote).foregroundStyle(Paper.error)
            } else if let saveError {
                Text(saveError).font(.footnote).foregroundStyle(Paper.error)
                    .accessibilityIdentifier("messages.error")
            }
            HStack(alignment: .bottom, spacing: 3) {
                Menu {
                    Button(action: selectFiles) { Label(wording("Files", "文件"), systemImage: "folder") }
                    Button(action: selectPhotos) {
                        Label(wording("Photos and videos", "照片和视频"), systemImage: "photo.on.rectangle")
                    }
                } label: {
                    Image(systemName: "plus").font(.title3.weight(.medium))
                        .frame(width: 44, height: 44).contentShape(Rectangle())
                }
                .disabled(!canAttach)
                .accessibilityLabel(wording("Send a file", "发送文件"))
                .accessibilityIdentifier("messages.attach")
                TextField(wording("Message ", "发消息到 ") + name, text: $draft, axis: .vertical)
                    .lineLimit(1...5).textFieldStyle(.plain)
                    .focused($focus, equals: .compose).autocorrectionDisabled()
                    .padding(.vertical, 10)
                    .onChange(of: draft) { _, _ in saveError = nil }
                    .accessibilityIdentifier("messages.input")
                Button(action: send) {
                    Image(systemName: "arrow.up").font(.body.bold())
                        .foregroundStyle(Paper.panel)
                        .frame(width: 34, height: 34).background(Paper.accent, in: Circle())
                        .opacity(canSend ? 1 : 0.5).frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .disabled(!canSend)
                .accessibilityLabel(wording("Send", "发送")).accessibilityIdentifier("messages.send")
            }
            .buttonStyle(.plain)
            .padding(4).outlined(radius: 16)
        }
        .padding(.horizontal, 15).padding(.top, 5).padding(.bottom, 10)
    }

    private func send() {
        guard canSend else { return }
        do {
            // The local encrypted write is synchronous. Don't clear a draft on
            // a storage failure, a full outbox or a changed pairing.
            try connection.sendMessage(draft)
            draft = ""
            saveError = nil
            focus = nil
            sent += 1
        } catch { saveError = error.localizedDescription }
    }
}

private struct MessageLine: Identifiable {
    let item: DeviceMessage
    let file: DropFile?
    var id: String { item.id }
    let date: Date
    let newDay: Bool
    let header: Bool

    static func lines(_ all: [DeviceMessage], term: String, samples: [DropFile]) -> [Self] {
        let calendar = Calendar.current
        var result: [Self] = []
        for item in all {
            let file = item.file.map { source in samples.first { $0.id == source.id } ?? source }
            if !term.isEmpty && !(file?.name ?? item.text).localizedStandardContains(term) { continue }
            let date = Date(timeIntervalSince1970: item.ts)
            let day = result.last.map { !calendar.isDate(date, inSameDayAs: $0.date) } ?? true
            let header = result.last.map { previous in
                let separateUpload = item.outgoing && (item.file != nil || previous.item.file != nil)
                return day || item.outgoing != previous.item.outgoing || separateUpload ||
                    item.delivery != previous.item.delivery ||
                    !calendar.isDate(date, equalTo: previous.date, toGranularity: .minute)
            } ?? true
            result.append(Self(item: item, file: file, date: date, newDay: day, header: header))
        }
        return result
    }
}

private struct MessageCaption: View {
    let item: DeviceMessage
    let peer: String
    let demo: Bool
    let copied: Bool

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: item.outgoing ? "iphone" : "desktopcomputer").accessibilityHidden(true)
            Text(item.outgoing ? wording("This iPhone", "这部 iPhone") : peer)
                .lineLimit(1).truncationMode(.middle)
            Text(Date(timeIntervalSince1970: item.ts), format: .dateTime.hour().minute())
                .monospacedDigit().layoutPriority(1)
            if copied { Text(wording("Copied", "已复制")).foregroundStyle(Paper.success) }
            else if item.outgoing && !demo { delivery }
        }
        .font(.caption).foregroundStyle(Paper.muted)
    }

    @ViewBuilder private var delivery: some View {
        switch item.delivery {
        case .queued:
            Label(wording("Queued", "待发送"), systemImage: "clock")
                .foregroundStyle(Paper.muted).accessibilityIdentifier("messages.queued")
        case .sent:
            Label(item.file == nil ? wording("Sent", "已发送") : wording("Uploaded", "已上传"),
                  systemImage: "checkmark")
                .foregroundStyle(Paper.accent).accessibilityIdentifier("messages.sent")
        case .delivered:
            Label(wording("Delivered", "已送达"), systemImage: "checkmark.circle")
                .foregroundStyle(Paper.accent).accessibilityIdentifier("messages.delivered")
        }
    }
}

private struct MessageBackground: ViewModifier {
    let outgoing: Bool

    func body(content: Content) -> some View {
        let small: CGFloat = 5
        let corner: CGFloat = 16
        let shape = UnevenRoundedRectangle(topLeadingRadius: outgoing ? corner : small,
                                           bottomLeadingRadius: corner, bottomTrailingRadius: corner,
                                           topTrailingRadius: outgoing ? small : corner)
        content
            .background(Paper.accent.opacity(outgoing ? 0.12 : 0), in: shape)
            .background(Paper.panel, in: shape)
            .background { shape.fill(Paper.shadow.opacity(0.05)).offset(y: 1.5) }
            .overlay { shape.strokeBorder(outgoing ? Paper.accent.opacity(0.24) : Paper.line, lineWidth: 1)
                    .allowsHitTesting(false) }
    }
}

private struct MessageFileLabel: View {
    let file: DropFile
    let incoming: Bool
    let state: String

    private var type: UTType { UTType(filenameExtension: (file.name as NSString).pathExtension) ?? .data }
    private var color: Color {
        if type.conforms(to: .pdf) { return Color(red: 0.78, green: 0.2, blue: 0.19) }
        return type.conforms(to: .image) ? Paper.accent : Color(red: 0.38, green: 0.41, blue: 0.48)
    }

    var body: some View {
        HStack(spacing: 11) {
            Image(systemName: type.conforms(to: .image) ? "photo" : "doc.text.fill")
                .font(.title3).foregroundStyle(Color.white)
                .frame(width: 34, height: 40).background(color, in: RoundedRectangle(cornerRadius: 5))
            VStack(alignment: .leading, spacing: 4) {
                Text(verbatim: file.name).font(.subheadline.weight(.semibold))
                    .multilineTextAlignment(.leading).lineLimit(2).truncationMode(.middle)
                let size = ByteCountFormatter.string(fromByteCount: Int64(file.size), countStyle: .file)
                Text(state.isEmpty ? size : size + " · " + state)
                    .font(.caption).foregroundStyle(Paper.muted)
            }
            if incoming {
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(Paper.muted)
            }
        }
        .padding(.horizontal, 13).padding(.vertical, 12)
    }
}
