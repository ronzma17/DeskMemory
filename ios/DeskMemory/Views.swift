import SwiftUI
import UniformTypeIdentifiers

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
                    NavigationStack { Transfers(session: session) }
                        .tabItem { Label(wording("Transfer", "秒传"), systemImage: "arrow.up.arrow.down") }.tag(3)
                        .badge(inbox.badge(for: watch))
                }
                .id(connection.modeID)
                .environmentObject(inbox)
                .task(id: watch) { await inbox.watch(watch, connection: connection) }
                .privacySensitive()
                .sheet(isPresented: $settings) { ConnectionSheet(session: session) }
                .onChange(of: connection.modeID) { _, _ in settings = false; selected = 0 }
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
                VStack(spacing: 20) {
                    VStack(spacing: 8) {
                        PixelBrain(side: 80)
                        Text("DeskMemory").font(.largeTitle.weight(.heavy))
                        Text(wording("Search your computer’s memories, even offline.",
                                     "电脑不在线，也能搜索同步过的记忆。"))
                            .font(.subheadline).foregroundStyle(Paper.muted)
                    }.multilineTextAlignment(.center)
                    VStack(alignment: .leading, spacing: 16) {
                        Text(wording("Sync your iPhone", "同步到 iPhone")).font(.title3.bold())
                        Label(wording("On your computer, open DeskMemory → Settings → General → iPhone.",
                                      "在电脑端 DeskMemory 打开「设置 → 通用 → iPhone」。"), systemImage: "desktopcomputer")
                        if DriveLogin.configured {
                            Label(wording("Choose Google Drive and scan your computer’s QR code below.",
                                          "选择内置 Google Drive，然后在下方扫描电脑二维码。"), systemImage: "qrcode")
                            Label(wording("Sign in to the same Google account. No Drive app is needed.",
                                          "登录同一个 Google 账号。无需安装云盘客户端。"), systemImage: "lock.icloud")
                        } else {
                        Label(wording("Save the encrypted copy to a folder in iCloud Drive or another synced drive.",
                                      "将加密副本存入 iCloud 云盘或其他同步文件夹。"), systemImage: "icloud")
                        Label(wording("Scan the code, then choose that folder in Files.",
                                      "扫描电脑上的二维码，在「文件」中选择该文件夹。"), systemImage: "folder")
                        }
                        PairControl(pairing: $pairing)
                    }
                    .font(.callout).padding(20).outlined(depth: 4)
                    Button(wording("Explore with sample data", "体验演示数据")) { connection.demo() }
                        .font(.headline).frame(minHeight: 44)
                        .disabled(pairing).accessibilityIdentifier("welcome.demo")
                    Label(wording("Records are read-only. A live QR code also works for direct access with Tailscale.",
                                  "电脑记录只读。也可用 Tailscale 扫描实时连接码，直接访问电脑。"),
                          systemImage: "lock")
                        .font(.footnote).foregroundStyle(Paper.muted)
                }
                .padding(24)
                .frame(maxWidth: 475, minHeight: proxy.size.height)
                .frame(maxWidth: .infinity)
            }
        }.background(DeskPaper())
    }
}

private struct PairControl: View {
    @EnvironmentObject private var connection: Connection
    @Binding var pairing: Bool
    @State private var scanning = false
    @State private var code: String?
    @State private var chooseSource = false
    @State private var openFiles = false
    @State private var folder = true
    @State private var failure: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let failure {
                Text(failure).foregroundStyle(Paper.error).font(.callout)
            }
            if pairing {
                ProgressView(wording("Connecting…", "正在连接…")).frame(maxWidth: .infinity, minHeight: 48)
            } else {
                Button {
                    code = nil
                    failure = nil
                    scanning = true
                } label: {
                    Label(wording("Scan QR code", "扫描二维码"), systemImage: "qrcode.viewfinder")
                }
                .buttonStyle(DeskButton(primary: true)).accessibilityIdentifier("welcome.scan")
            }
        }
        .fullScreenCover(isPresented: $scanning, onDismiss: scanned) {
            QRScanner { value in code = value }
        }
        .confirmationDialog(wording("Open encrypted records", "打开加密记录"), isPresented: $chooseSource,
                            titleVisibility: .visible) {
            Button(wording("Choose sync folder", "选择同步文件夹")) {
                folder = true
                openFiles = true
            }
            Button(wording("Import one file", "仅导入单个文件")) {
                folder = false
                openFiles = true
            }
            Button(wording("Cancel", "取消"), role: .cancel) { code = nil }
        } message: {
            Text(wording("Choose “DeskMemory Sync” containing DeskMemory.dmsnap for updates and file transfers. A single file works for offline browsing only.",
                         "选择包含 DeskMemory.dmsnap 的「DeskMemory Sync」文件夹以接收更新和收发文件。导入单个文件仅支持离线查阅。"))
        }
        .fileImporter(isPresented: $openFiles, allowedContentTypes: folder ? [.folder] : [.data]) { result in
            guard let key = code else { return }
            code = nil
            switch result {
            case .failure(let error): failure = error.localizedDescription
            case .success(let url):
                pairing = true
                Task { @MainActor in
                    defer { pairing = false }
                    do { try await connection.openSnapshot(url, key: key) }
                    catch { failure = error.localizedDescription }
                }
            }
        }
    }

    private func scanned() {
        guard let value = code else { return }
        if value.hasPrefix("dmsnap1:") {
            chooseSource = true
            return
        }
        code = nil
        pairing = true
        Task { @MainActor in
            defer { pairing = false }
            do {
                if value.hasPrefix("dmcloud1:") { try await connection.pairCloud(value) }
                else { try await connection.pair(value) }
            }
            catch { failure = error.localizedDescription }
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
                        if connection.isCloud {
                            Label(wording("Google Drive · Encrypted", "内置 Google Drive · 已加密"), systemImage: "lock.icloud")
                            Text(wording("Pull down for updates. Files appear in Transfer while DeskMemory is open.",
                                         "下拉可检查记录更新。打开应用时，接收的文件会出现在「秒传」。"))
                        } else {
                        Text(connection.snapshotFolder
                             ? wording("Pull down to check the folder for updates. Recent records remain available offline.",
                                       "下拉检查文件夹更新。已同步的近期记录可以离线查看。")
                             : wording("A single file may stop updating. Scan again to select a sync folder.",
                                       "单个文件可能无法持续更新。再次扫码可选择同步文件夹。"))
                        }
                        Text(wording("Deleted records may remain in an older copy. Remove it here to clear this phone.",
                                     "旧副本可能保留电脑已删除的记录。可在此移除手机上的副本。"))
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
                        Text(connection.isSnapshot
                             ? wording("For desktop AI and full history, enable Tailscale on both devices and scan the live code. Keep the computer awake.",
                                       "需要电脑端 AI 和完整历史时，请在两端开启 Tailscale 并扫描实时连接码，保持电脑唤醒。")
                             : wording("Keep the computer awake and Tailscale connected. To use records offline, scan the encrypted copy’s QR code.",
                                       "请保持电脑唤醒，两端开启 Tailscale。如需离线查看，请扫描加密副本二维码。"))
                        PairControl(pairing: $pairing)
                    }.font(.callout)
                }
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
                        Label(wording("Offline copy", "离线副本"), systemImage: "internaldrive")
                        if let date = connection.snapshotDate {
                            Text(date.formatted(date: .numeric, time: .shortened)).lineLimit(1)
                        }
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
                    if let problem = connection.snapshotProblem {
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
