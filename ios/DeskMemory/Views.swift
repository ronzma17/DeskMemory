import SwiftUI

struct RootView: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    @StateObject private var inbox = TransferInbox()
    @State private var selected = 0
    @State private var settings = false
    var body: some View {
        Group {
            if let session = connection.session {
                let watch = TransferInbox.Watch(connection, active: phase == .active && !settings,
                                                visible: selected == 3)
                TabView(selection: $selected) {
                    NavigationStack {
                        Home(session: session)
                            .toolbar {
                                ToolbarItem(placement: .principal) {
                                    HStack(spacing: 7) {
                                        PixelBrain(side: 32)
                                        Text("DeskMemory").font(.headline.weight(.heavy))
                                    }
                                    .accessibilityAddTraits(.isHeader)
                                }
                                ToolbarItem(placement: .topBarTrailing) {
                                    Button { settings = true } label: {
                                        Image(systemName: "gearshape")
                                    }
                                    .accessibilityLabel(wording("Connection", "连接设置"))
                                    .accessibilityIdentifier("connection.settings")
                                }
                            }
                    }
                    .tabItem { Label(wording("Search", "搜索"), systemImage: "magnifyingglass") }.tag(0)
                    NavigationStack { Timeline(today: session.today, offset: connection.isSnapshot ? nil : session.tzOffset) }
                        .tabItem { Label(wording("Timeline", "时间线"), systemImage: "clock") }.tag(1)
                    NavigationStack { Library() }
                        .tabItem { Label(wording("Library", "记录库"), systemImage: "books.vertical") }.tag(2)
                    NavigationStack { Transfers(session: session, openSettings: { settings = true }) }
                        .tabItem { Label(wording("Transfer", "秒传"), systemImage: "arrow.up.arrow.down") }.tag(3)
                        .badge(inbox.badge(for: watch))
                }
                .id(connection.modeID)
                .environmentObject(inbox)
                .task(id: watch) { await inbox.watch(watch, connection: connection) }
                .privacySensitive()
                .sheet(isPresented: $settings) { ConnectionSheet(session: session) }
                .onChange(of: connection.modeID) { _, _ in
                    settings = false
                    if selected != 3 || !connection.isSnapshot { selected = 0 }
                }
            } else {
                Welcome().onAppear { settings = false; selected = 0; inbox.clear() }
            }
        }
        .tint(Paper.accent)
        .foregroundStyle(Paper.ink)
    }
}

private struct Welcome: View {
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    var body: some View {
        GeometryReader { proxy in
            ScrollView {
                VStack(spacing: 22) {
                    VStack(spacing: 8) {
                        PixelBrain(side: 80)
                        Text("DeskMemory").font(.largeTitle.weight(.heavy))
                        Text(wording("Search offline. Send files both ways.",
                                     "离线查记录，随时互传文件。"))
                            .font(.subheadline).foregroundStyle(Paper.muted)
                    }.multilineTextAlignment(.center)
                    VStack(alignment: .leading, spacing: 16) {
                        Text(wording("Connect your computer", "连接电脑")).font(.title3.bold())
                        Label(wording("Open iPhone in the DeskMemory sidebar on your computer.",
                                      "打开电脑端 DeskMemory 侧栏的「iPhone」。"), systemImage: "desktopcomputer")
                        Label(wording("Scan the code and use the same Google account.",
                                      "扫码后选择与电脑相同的 Google 账号。"), systemImage: "qrcode")
                        PairControl(pairing: $pairing)
                    }
                    .font(.callout).padding(20).outlined(depth: 4)
                    Label(wording("Google Drive syncs a read-only copy automatically.",
                                  "Google Drive 自动同步只读副本。"), systemImage: "lock")
                        .font(.footnote).foregroundStyle(Paper.muted)
                        .accessibilityIdentifier("welcome.autoSync")
                    Button(wording("Explore with sample data", "体验演示数据")) { connection.demo() }
                        .font(.headline).frame(minHeight: 44)
                        .disabled(pairing).accessibilityIdentifier("welcome.demo")
                }
                .padding(24)
                .frame(maxWidth: 475, minHeight: proxy.size.height)
                .frame(maxWidth: .infinity)
            }
        }.background(DeskPaper())
    }
}

enum PairSource: Equatable {
    case google, live

    init(_ qr: String) throws {
        // Retired codes must not reopen Files or fall through to a live request.
        if qr.hasPrefix("dmicloud1:") || qr.hasPrefix("dmsnap1:") {
            throw PhoneError("drive_required")
        }
        self = qr.hasPrefix("dmcloud1:") ? .google : .live
    }
}

private struct PairProgress: View {
    @ObservedObject var login = DriveLogin.shared
    let source: PairSource
    var body: some View {
        VStack(spacing: 8) {
            switch source {
            case .google:
                switch login.firstSyncStep {
                case .signIn:
                    SyncActivity(title: wording("Connecting Google Drive", "正在连接 Google Drive"))
                    Text(wording("Choose the Google account you used on your computer.",
                                 "请选择电脑端使用的 Google 账号。"))
                case .download:
                    SyncActivity(title: wording("Syncing from Google Drive", "正在同步 Google Drive 记录"))
                case .waiting:
                    SyncActivity(title: wording("Waiting for Google Drive", "正在等待 Google Drive"))
                    Text(wording("We’ll keep checking for your records.", "正在自动重试，无需再次扫码。"))
                }
            case .live:
                SyncActivity(title: wording("Connecting to your computer", "正在连接电脑"))
            }
        }
        .font(.subheadline)
        .foregroundStyle(Paper.muted)
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity, minHeight: 48)
        .accessibilityIdentifier("pair.progress")
    }
}

private struct PairControl: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    @Binding var pairing: Bool
    @State private var scanning = false
    @State private var code: String?
    @State private var failure: String?
    @State private var source = PairSource.live
    @State private var attempt: Task<Void, Never>?
    @State private var retryCode: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let failure {
                Text(failure).foregroundStyle(Paper.error).font(.callout)
                    .accessibilityIdentifier("pair.error")
            }
            if pairing {
                PairProgress(source: source)
                Button(wording("Cancel", "取消")) { attempt?.cancel() }
                    .buttonStyle(.borderless).frame(maxWidth: .infinity, minHeight: 44)
            } else {
                if let retryCode {
                    Button(wording("Try again", "重试")) { start(retryCode) }
                        .buttonStyle(DeskButton(primary: true))
                        .accessibilityIdentifier("pair.retry")
                }
                Button {
                    code = nil
                    retryCode = nil
                    failure = nil
                    scanning = true
                } label: {
                    Label(wording("Scan QR code", "扫码连接电脑"), systemImage: "qrcode.viewfinder")
                }
                .buttonStyle(DeskButton(primary: retryCode == nil)).accessibilityIdentifier("welcome.scan")
            }
        }
        .onChange(of: phase) { _, next in
            if next == .background { retryCode = nil }
        }
        .onDisappear { attempt?.cancel(); retryCode = nil }
        .fullScreenCover(isPresented: $scanning, onDismiss: scanned) {
            QRScanner { value in code = value }
        }
    }

    private func scanned() {
        guard let value = code else { return }
        code = nil
        start(value)
    }

    private func start(_ value: String) {
        guard !pairing, value.utf8.count <= 1024 else {
            failure = PhoneError("qr").localizedDescription
            return
        }
        do { source = try PairSource(value) }
        catch { failure = error.localizedDescription; return }
        retryCode = nil
        failure = nil
        pairing = true
        attempt = Task { @MainActor in
            defer { pairing = false; attempt = nil }
            do {
                try Task.checkCancellation()
                switch source {
                case .google: try await connection.pairCloud(value)
                case .live: try await connection.pair(value)
                }
            } catch is CancellationError {
                // Closing the permission sheet or cancelling is not a pairing failure.
            } catch {
                guard !Task.isCancelled else { return }
                if source == .google, (error as? PhoneError)?.code == "offline" {
                    failure = wording("Check your connection and try Google sign-in again.",
                                      "请检查网络后重新登录 Google。")
                } else {
                    failure = error.localizedDescription
                }
                // Retain only in this foreground view so a transient issue or
                // wrong account never requires finding the computer again.
                if source == .google, phase != .background,
                   let issue = error as? PhoneError,
                   !["qr", "drive_config", "invalid"].contains(issue.code) {
                    retryCode = value
                }
            }
        }
    }
}

// Switching modes keeps the pairing so a traveler can return to live access
// without needing a second QR scan at home.
struct SavedCopyButton: View {
    @EnvironmentObject private var connection: Connection
    @State private var switching = false
    @State private var failure: String?
    var allowLive = false
    var forTransfer = false

    private var available: Bool {
        if connection.isDemo { return false }
        if connection.isSnapshot { return allowLive && connection.hasLive }
        return connection.hasSnapshot
    }

    var body: some View {
        if available {
            VStack(spacing: 10) {
                if switching { ProgressView() }
                else {
                    Button {
                        let toLive = connection.isSnapshot
                        switching = true
                        failure = nil
                        Task { @MainActor in
                            defer { switching = false }
                            do {
                                if toLive { try await connection.useLive() }
                                else { try await connection.useOfflineCopy() }
                            } catch { failure = error.localizedDescription }
                        }
                    } label: {
                        if connection.isSnapshot {
                            Label(wording("Switch to live", "切换到实时连接"), systemImage: "desktopcomputer")
                        } else if forTransfer {
                            Label(wording("Open saved inbox", "打开已保存的收件箱"), systemImage: "tray")
                        } else {
                            Label(wording("Use offline copy", "使用离线副本"), systemImage: "internaldrive")
                        }
                    }
                    .buttonStyle(DeskButton())
                }
                if let failure { Text(failure).font(.footnote).foregroundStyle(Paper.error) }
            }
        }
    }
}

private struct ConnectionSheet: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.dismiss) private var dismiss
    @State private var pairing = false
    @State private var removing = false
    let session: SessionInfo
    private var disconnectLabel: String {
        if connection.isDemo { return wording("Exit demo", "退出演示") }
        if connection.isSnapshot { return wording("Remove offline copy", "移除离线副本") }
        return connection.hasSnapshot ? wording("Disconnect and use offline copy", "断开实时连接并使用离线副本")
                                      : wording("Disconnect", "断开连接")
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Label(session.name, systemImage: "desktopcomputer")
                    if connection.isSnapshot {
                        if let date = connection.snapshotDate {
                            LabeledContent(wording("Copy created", "副本生成于"),
                                           value: date.formatted(date: .abbreviated, time: .shortened))
                        }
                        SnapshotStatus(showDate: false)
                        if !connection.isCloud {
                            Text(wording("This copy is offline only. To resume sync, scan the Google Drive code in iPhone on your computer.",
                                         "当前副本仅供离线查看。请扫描电脑端「iPhone」里的 Google Drive 二维码以恢复同步。"))
                        }
                        if let problem = connection.snapshotProblem { Text(problem).foregroundStyle(Paper.error) }
                    } else if !connection.isDemo {
                        LabeledContent(wording("Live until", "实时连接到期"),
                                       value: Date(timeIntervalSince1970: session.expires)
                                        .formatted(date: .abbreviated, time: .shortened))
                    }
                    if connection.isSnapshot {
                        LabeledContent(wording("On-device AI", "本机 AI"), value: OnDeviceAnswer.available
                                       ? wording("Available", "可用") : wording("Search only", "仅检索"))
                    } else {
                        LabeledContent(wording("Ask AI", "问 AI"), value: session.ai
                                       ? wording("Enabled", "已开启") : wording("Off", "已关闭"))
                    }
                }
                if !connection.isDemo {
                    Section(wording("Connection options", "连接选项")) {
                        SavedCopyButton(allowLive: true).disabled(pairing)
                        if connection.hasSnapshot {
                            Text(wording("Pairing a new Google Drive code replaces this copy and inbox. Save important files first.",
                                         "重新绑定 Google Drive 会替换离线副本和收件缓存。请先另存重要文件。"))
                        }
                        PairControl(pairing: $pairing)
                    }.font(.callout)
                }
                Section {
                    DisclosureGroup(wording("Transfer tips", "秒传说明")) {
                        TransferTips(limit: session.maxBytes)
                    }
                    if !connection.isDemo {
                        DisclosureGroup(wording("Sync and live access", "同步与实时连接")) {
                            Text(wording("Google Drive syncs while DeskMemory is open. You can search saved records offline. Deleted records disappear after the next successful sync.",
                                         "打开应用时通过 Google Drive 自动同步。已保存的记录支持离线搜索。电脑删除的记录会在下次同步成功后消失。"))
                            Text(wording("For desktop AI and the full history, use Tailscale on both devices and scan the live code. Keep your computer awake. File transfers use Google Drive.",
                                         "使用电脑端 AI 和完整历史时，需在两端开启 Tailscale、扫描实时连接码并保持电脑唤醒。秒传使用 Google Drive。"))
                        }
                    }
                }.font(.callout)
                Section(wording("Privacy", "隐私")) {
                    Text(wording("Records stay read-only. The app never reads your iPhone clipboard. Copies made with Copy expire after five minutes.",
                                 "记录仅供查看。应用不会读取手机剪贴板。通过「复制」按钮复制的内容将在五分钟后过期。"))
                }.font(.callout)
                Section {
                    Button(role: .destructive) {
                        if connection.isSnapshot { removing = true } else { disconnect() }
                    } label: {
                        Text(disconnectLabel)
                    }
                    .disabled(pairing)
                    .accessibilityIdentifier("connection.disconnect")
                }
            }
            .scrollContentBackground(.hidden).deskPage()
            .navigationTitle(wording("Connection", "连接设置"))
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(wording("Done", "完成")) { dismiss() }.disabled(pairing)
                }
            }
            .interactiveDismissDisabled(pairing)
            .alert(wording("Remove this offline copy?", "移除此离线副本？"), isPresented: $removing) {
                Button(wording("Cancel", "取消"), role: .cancel) {}
                Button(wording("Remove", "移除"), role: .destructive) { disconnect() }
            } message: {
                Text(wording("This removes the copy from this app. Files in your cloud drive and on the computer remain.",
                             "仅从此应用移除副本。云盘和电脑上的文件将保留。"))
            }
        }
    }

    private func disconnect() {
        dismiss()
        connection.disconnect()
    }
}

private struct SnapshotStatus: View {
    @EnvironmentObject private var connection: Connection
    var showDate = true

    var body: some View {
        if connection.snapshotRefreshing {
            SyncActivity(title: wording("Syncing records", "正在同步记录"))
        } else {
            HStack(spacing: 5) {
                if connection.snapshotProblem != nil || !connection.isCloud {
                    Label(wording("Offline copy", "离线副本"), systemImage: "internaldrive")
                } else {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(Paper.success)
                        .accessibilityLabel(wording("Saved offline", "已保存到本机"))
                    Text("Google Drive")
                }
                if showDate, let date = connection.snapshotDate {
                    Text(date.formatted(date: .numeric, time: .shortened)).lineLimit(1)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("sync.status")
        }
    }
}

private struct Home: View {
    @EnvironmentObject private var connection: Connection
    let session: SessionInfo
    @State private var ai = false
    @State private var localAI = false
    @Environment(\.scenePhase) private var phase
    private var canAsk: Bool { session.ai || connection.isSnapshot }
    private var askTitle: String {
        if !connection.isSnapshot { return wording("Ask AI", "问 AI") }
        return localAI ? wording("Ask on iPhone", "本机问答") : wording("Find related", "相关记录")
    }
    @State private var search = ""
    @State private var submitted = ""
    @State private var question = ""
    @State private var confirmedQuestion = ""
    @State private var confirm = false
    @State private var answer: Answer?
    @State private var failure: String?
    @State private var request: Task<Void, Never>?
    @State private var transaction = UUID()

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 10) {
                HStack {
                    if connection.isSnapshot {
                        SnapshotStatus()
                    } else {
                        Label(connection.isDemo ? wording("Demo", "演示模式") : session.name,
                              systemImage: connection.isDemo ? "sparkles.rectangle.stack" : "desktopcomputer")
                            .lineLimit(1)
                    }
                    Spacer()
                    Label(wording("Read only", "只读"), systemImage: "lock.fill").layoutPriority(1)
                }
                .font(.caption.weight(.medium)).foregroundStyle(Paper.muted)
                if connection.isSnapshot {
                    if !connection.snapshotRefreshing, let problem = connection.snapshotProblem {
                        Label(problem, systemImage: "exclamationmark.triangle")
                            .font(.footnote).foregroundStyle(Paper.error)
                    }
                }
                HStack(spacing: 4) {
                    mode(false, wording("Search", "搜索"), "magnifyingglass")
                    mode(true, askTitle, connection.isSnapshot && !localAI ? "text.magnifyingglass" : "sparkles")
                }
                if !ai || canAsk {
                    SearchField(text: ai ? $question : $search, ai: ai, actionLabel: askTitle) {
                        if ai {
                            let query = question.trimmingCharacters(in: .whitespacesAndNewlines)
                            guard !query.isEmpty, request == nil else { return }
                            if query.unicodeScalars.count > 2_000 {
                                failure = wording("Use up to 2,000 characters per question.", "问题不能超过 2,000 字。")
                                return
                            }
                            if connection.isDemo || connection.isSnapshot { ask(query) } else { confirm = true }
                        } else {
                            submitted = search.trimmingCharacters(in: .whitespacesAndNewlines)
                        }
                    }
                    .disabled(request != nil && ai)
                }
            }
            .padding(.horizontal, 18).padding(.top, 6).padding(.bottom, 8)
            if ai {
                askPanel
            } else {
                RecordFeed(kind: "all", query: submitted, day: "")
                    .id(submitted)
            }
        }
        .deskPage()
        .alert(wording("Ask using your computer’s AI?", "使用电脑上的 AI 提问？"), isPresented: $confirm) {
            Button(wording("Cancel", "取消"), role: .cancel) {}
            Button(wording("Send", "发送")) {
                ask(question.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        } message: {
            Text(wording("Your question and relevant excerpts will be sent to the configured AI provider after redaction. This may use credits. No chat will be saved on your computer.",
                         "问题和相关记录会经脱敏后发送给电脑设置的 AI 服务商，可能消耗点数。对话不会保存到电脑。"))
        }
        .task(id: phase) {
            if phase == .active && connection.isSnapshot { localAI = OnDeviceAnswer.available }
            if phase == .background && connection.isSnapshot { stopWaiting() }
        }
        .onChange(of: connection.snapshotDate) { _, _ in
            if request != nil { question = confirmedQuestion }
            stopWaiting()
            answer = nil
            confirmedQuestion = ""
            failure = nil
        }
        .onChange(of: connection.session == nil) { _, disconnected in
            if disconnected { stopWaiting() }
        }
    }

    private func mode(_ value: Bool, _ label: String, _ icon: String) -> some View {
        Button { ai = value } label: {
            Label(label, systemImage: icon)
                .font(.subheadline.weight(.semibold)).frame(maxWidth: .infinity, minHeight: 44)
                .foregroundStyle(ai == value ? Paper.ink : Paper.muted)
                .background {
                    if ai == value {
                        RoundedRectangle(cornerRadius: 8).fill(Paper.panel)
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Paper.edge, lineWidth: 1.5))
                    }
                }
                .contentShape(Rectangle())
        }
        .accessibilityAddTraits(ai == value ? .isSelected : [])
    }

    private var askPanel: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if !canAsk {
                    DeskNotice(symbol: "lock", title: wording("Ask AI is off", "问 AI 已关闭"),
                               message: wording("Enable it on your computer and pair again.", "在电脑上开启后重新配对。"))
                } else if request != nil {
                    ProgressView(wording("Searching memories…", "正在翻找记忆…")).frame(maxWidth: .infinity)
                    Button(wording("Stop waiting", "停止等待")) { stopWaiting() }
                        .buttonStyle(DeskButton())
                    if !connection.isSnapshot {
                        Text(wording("Your computer may still finish this request and use credits.",
                                     "电脑可能仍会完成本次请求并消耗点数。")).font(.footnote).foregroundStyle(Paper.muted)
                    }
                } else if let failure {
                    DeskNotice(symbol: "exclamationmark.bubble", title: wording("Couldn’t answer", "暂时无法回答"),
                               message: failure)
                    SavedCopyButton()
                } else if let answer {
                    Text(confirmedQuestion).font(.headline)
                    Text(answer.answer).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding().outlined()
                    HStack {
                        Text(answer.model)
                        Spacer()
                        if let points = answer.points {
                            Text(wording("\(points) credits", "\(points) 点"))
                        }
                    }.font(.footnote).foregroundStyle(Paper.muted)
                    if !answer.sources.isEmpty {
                        Text(wording("Sources", "来源")).font(.headline)
                        ForEach(answer.sources, id: \.rowID) { RecordLink(record: $0) }
                    }
                } else {
                    if connection.isSnapshot {
                        DeskNotice(symbol: "iphone", title: askTitle, message: localAI
                            ? wording("Your iPhone answers using matching records on this device. No upload or credits.",
                                      "使用 iPhone 本机模型和已同步的相关记录回答。无需上传或消耗点数。")
                            : wording("Search the saved copy in everyday language. On-device AI is unavailable, so you’ll see matching records.",
                                      "用一句话查找已同步的内容。本机 AI 暂不可用，将直接列出相关记录。"))
                    } else {
                        DeskNotice(symbol: "sparkles", title: wording("Ask about your memories", "问问你的记忆"),
                                   message: wording("Each question stands alone. Your desktop chats won’t change.",
                                                    "每次独立提问，不会更改电脑上的聊天记录。"))
                    }
                    ForEach([wording("What did I work on today?", "我今天做了什么？"),
                             wording("Which documents did I open yesterday?", "我昨天打开了哪些文件？")], id: \.self) { sample in
                        Button(sample) { question = sample }.buttonStyle(DeskButton())
                    }
                }
            }
            .padding(18)
        }.scrollDismissesKeyboard(.interactively)
    }

    private func stopWaiting() {
        transaction = UUID()
        request?.cancel()
        request = nil
    }
    private func ask(_ query: String) {
        guard request == nil, !query.isEmpty else { return }
        failure = nil
        answer = nil
        confirmedQuestion = query
        question = ""
        let id = UUID()
        let mode = connection.modeID
        transaction = id
        request = Task { @MainActor in
            defer { if transaction == id { request = nil } }
            do {
                guard mode == connection.modeID else { throw CancellationError() }
                let response = try await connection.ask(query, useOnDeviceModel: localAI)
                guard transaction == id else { return }
                answer = response
            } catch {
                guard transaction == id else { return }
                question = query
                failure = error.localizedDescription
            }
        }
    }
}
