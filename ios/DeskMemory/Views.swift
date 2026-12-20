import SwiftUI

struct RootView: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    @StateObject private var inbox = TransferInbox()
    @StateObject private var chats = ChatStore()
    @StateObject private var cloud = Demo.makeAccount()
    @State private var chatLoadError = false
    @State private var selected = 0
    var body: some View {
        Group {
            if let session = connection.session {
                let watch = TransferInbox.Watch(connection, active: phase == .active && selected != 3,
                                                visible: selected == 0)
                TabView(selection: $selected) {
                    NavigationStack { Transfers(session: session, openSettings: { selected = 3 }) }
                        .tabItem { Label(wording("Transfer", "秒传"), systemImage: "arrow.up.arrow.down") }
                        .tag(0).badge(inbox.badge(for: watch))
                    NavigationStack { SearchAndAsk() }
                        .tabItem { Label(wording("Search & Ask", "搜索问答"), systemImage: "magnifyingglass") }
                        .tag(1)
                    NavigationStack { Library(today: session.today) }
                        .tabItem { Label(wording("Library", "记录库"), systemImage: "books.vertical") }
                        .tag(2)
                    SettingsPage(session: session)
                        .tabItem { Label(wording("Settings", "设置"), systemImage: "gearshape") }
                        .tag(3)
                }
                .id(connection.modeID)
                .environmentObject(inbox)
                .environmentObject(chats)
                .environmentObject(cloud)
                .task(id: ChatLoadKey(mode: connection.modeID, date: connection.snapshotDate,
                                      language: connection.isDemo ? AppLanguage.current.rawValue : "")) {
                    await loadChats()
                }
                .alert(wording("Couldn’t load chats", "无法载入聊天"), isPresented: $chatLoadError) {
                    Button(wording("Retry", "重试")) { Task { await loadChats() } }
                    Button(wording("Cancel", "取消"), role: .cancel) {}
                }
                .task(id: watch) { await inbox.watch(watch, connection: connection) }
                .privacySensitive()
                .onChange(of: connection.modeID) { _, _ in selected = 0 }
            } else {
                Welcome().environmentObject(cloud).onAppear { selected = 0; inbox.clear() }
            }
        }
        .tint(Paper.accent)
        .foregroundStyle(Paper.ink)
    }

    private struct ChatLoadKey: Hashable {
        let mode: UUID
        let date: Date?
        let language: String
    }
    private func loadChats() async {
        do { try await chats.load(connection) }
        catch is CancellationError {}
        catch { if !Task.isCancelled { chatLoadError = true } }
    }
}

private struct Welcome: View {
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    @AppStorage("DeskMemory.desktopIntro.v1") private var introSeen = false
    @State private var showIntro = false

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
                        Label(wording("Scan the pairing code, then connect the same Google Drive account.",
                                      "扫描配对码，再授权电脑端使用的 Google Drive 账号。"), systemImage: "qrcode")
                        PairControl(pairing: $pairing, onReplaced: { cloud.signOut() })
                    }
                    .font(.callout).padding(20).outlined(depth: 4)
                    Label(wording("Records sync automatically. You can search and transfer files without a DeskMemory login.",
                                  "记录会自动同步。查记录和传文件无需登录 DeskMemory 账号。"), systemImage: "lock")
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
        .onAppear { showIntro = !introSeen && !connection.hasSavedSession }
        .alert(wording("Get DeskMemory for your computer", "下载 DeskMemory 电脑版"), isPresented: $showIntro) {
            Button(wording("Copy download link", "复制下载链接")) {
                UIPasteboard.general.setItems([["public.utf8-plain-text": "https://mydeskmemory.com/#download"]],
                                              options: [.expirationDate: Date().addingTimeInterval(300)])
                introSeen = true
            }
            Button(wording("Got it", "知道了"), role: .cancel) { introSeen = true }
        } message: {
            Text(wording("Install DeskMemory on your Mac or Windows PC from mydeskmemory.com and pair it to use all features, including ultra-fast transfers and offline search.",
                         "在电脑上访问 mydeskmemory.com 下载并安装 DeskMemory，扫码连接后即可使用超快速文件传输、离线搜索等全部功能。"))
        }
    }
}

private struct PairProgress: View {
    @ObservedObject var login = DriveLogin.shared
    var body: some View {
        VStack(spacing: 8) {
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
    var onReplaced: () -> Void = {}
    @State private var scanning = false
    @State private var code: String?
    @State private var failure: String?
    @State private var attempt: Task<Void, Never>?
    @State private var retryCode: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let failure {
                Text(failure).foregroundStyle(Paper.error).font(.callout)
                    .accessibilityIdentifier("pair.error")
            }
            if pairing {
                PairProgress()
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
        retryCode = nil
        failure = nil
        pairing = true
        attempt = Task { @MainActor in
            defer { pairing = false; attempt = nil }
            do {
                try Task.checkCancellation()
                try await connection.pairCloud(value)
                onReplaced()
            } catch is CancellationError {
                // Closing the permission sheet or cancelling is not a pairing failure.
            } catch {
                guard !Task.isCancelled else { return }
                if (error as? PhoneError)?.code == "offline" {
                    failure = wording("Check your connection and try connecting Google Drive again.",
                                      "请检查网络后重新连接 Google Drive。")
                } else {
                    failure = error.localizedDescription
                }
                // Retain only in this foreground view so a transient issue or
                // wrong account never requires finding the computer again.
                if phase != .background,
                   let issue = error as? PhoneError,
                   !["qr", "drive_required", "drive_config", "invalid"].contains(issue.code) {
                    retryCode = value
                }
            }
        }
    }
}

private struct SettingsPage: View {
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    let session: SessionInfo
    private var showsAccount: Bool {
        connection.isSnapshot || (connection.isDemo && Demo.sampleAccount)
    }

    var body: some View {
        NavigationStack {
            List {
                if showsAccount {
                    AccountSection(cloud: cloud, disconnect: connection.disconnect)
                        .disabled(pairing)
                }
                Section {
                    LanguagePicker()
                    SecurityRow().disabled(pairing)
                    if showsAccount {
                        UsageRow(cloud: cloud).disabled(pairing)
                    }
                }
                Section {
                    ComputerNameRow(originalName: connection.isDemo ? Demo.session.name : session.name)
                        .disabled(pairing)
                    if connection.isSnapshot {
                        if let date = connection.snapshotDate {
                            LabeledContent(wording("Copy created", "副本生成于"),
                                           value: date.formatted(date: .abbreviated, time: .shortened))
                        }
                        SnapshotStatus()
                        if !connection.isCloud {
                            Text(wording("Scan your computer’s Google Drive code to resume sync.",
                                         "扫描电脑端的 Google Drive 二维码即可恢复同步。"))
                        }
                        if let problem = connection.snapshotProblem { Text(problem).foregroundStyle(Paper.error) }
                    }
                }
                if !connection.isDemo {
                    Section(wording("Pair a computer", "绑定电脑")) {
                        if connection.hasSnapshot {
                            Text(wording("Re-pairing replaces this copy, local chats and inbox. Save important items first.",
                                         "重新绑定会替换离线记录、手机聊天和收件缓存。请先另存重要内容。"))
                        }
                        PairControl(pairing: $pairing, onReplaced: { cloud.signOut() })
                    }.font(.callout)
                }
                MemorySharingRow()
                Section {
                    DisclosureGroup(wording("Transfer tips", "秒传说明")) {
                        TransferTips(limit: session.maxBytes)
                    }
                    if !connection.isDemo {
                        DisclosureGroup(wording("Google Drive sync", "Google Drive 同步")) {
                            Text(wording("DeskMemory syncs automatically while open. Saved records are read-only and searchable offline. Deletions sync with the next update.",
                                         "打开应用时自动同步。记录只读，支持离线搜索。电脑上删除的记录会在下次同步后消失。"))
                        }
                    }
                    DisclosureGroup(wording("Privacy", "隐私")) {
                        Text(wording("Chat edits stay on this iPhone. Sending a question shares the message, recent turns and selected attachments with cloud AI.",
                                     "聊天改动仅保存在本机。提问时，云端 AI 会收到本次问题、近期对话和所选附件。"))
                        Text(wording("Clipboard files are sent only when you tap Paste. Copies made here expire after five minutes.",
                                     "仅点「粘贴」时才会发送剪贴板中的文件。在这里复制的内容 5 分钟后过期。"))
                    }
                }.font(.callout)
                if connection.isDemo {
                    Section {
                        Button(wording("Exit demo", "退出演示")) { connection.disconnect() }
                            .accessibilityIdentifier("connection.disconnect")
                    }
                }
            }
            .scrollContentBackground(.hidden).deskPage()
            .navigationTitle(wording("Settings", "设置"))
        }
    }
}

private struct SnapshotStatus: View {
    @EnvironmentObject private var connection: Connection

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
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("sync.status")
        }
    }
}
