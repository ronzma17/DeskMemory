import SwiftUI

private struct ShowDeviceSettings: EnvironmentKey {
    static let defaultValue: () -> Void = {}
}

private extension EnvironmentValues {
    var showDeviceSettings: () -> Void {
        get { self[ShowDeviceSettings.self] }
        set { self[ShowDeviceSettings.self] = newValue }
    }
}

// One presentation for all entry points. Dismiss back to the same tab and
// navigation destination, including the current search or unsent message.
struct DeviceSettingsButton: View {
    @Environment(\.showDeviceSettings) private var showSettings

    var body: some View {
        Button(action: showSettings) { Image(systemName: "gearshape") }
            .accessibilityLabel(wording("Settings", "设置"))
            .accessibilityIdentifier("settings.open")
    }
}

struct RootView: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    @StateObject private var inbox = TransferInbox()
    @StateObject private var chats = ChatStore()
    @StateObject private var cloud = Demo.makeAccount()
    @State private var chatLoadError = false
    @State private var selected = 0
    @State private var settings = false

    private func openSettings() { settings = true }

    var body: some View {
        let session = connection.session
        let active = session != nil && phase == .active && !settings
        let watch = TransferInbox.Watch(connection, active: active, visible: selected == 0 || selected == 1)
        TabView(selection: $selected) {
            NavigationStack {
                if let session {
                    Transfers(session: session, openSettings: openSettings)
                } else {
                    Welcome(openSettings: openSettings)
                }
            }
            .tabItem { Label(wording("Transfer", "秒传"), systemImage: "arrow.up.arrow.down") }
            .tag(0).badge(inbox.badge(for: watch))
            NavigationStack {
                if let session {
                    Transfers(session: session, openSettings: openSettings, messages: true,
                              readingMessages: active && selected == 1)
                } else {
                    ConnectForRecords(title: wording("Messages", "消息"), symbol: "message",
                                      message: wording("Pair your computer to exchange messages and files.",
                                                       "配对电脑后，即可互发消息和文件。"), openSettings: openSettings)
                }
            }
            .tabItem { Label(wording("Messages", "消息"), systemImage: "message") }
            .tag(1).badge(connection.messageUnreadCount)
            NavigationStack {
                if session != nil {
                    SearchAndAsk()
                } else {
                    ConnectForRecords(title: wording("Search & Ask", "搜索问答"), symbol: "magnifyingglass",
                                      message: wording("Connect to search your computer’s records offline.",
                                                       "连接电脑后，即可离线搜索记录。"), openSettings: openSettings)
                }
            }
            .tabItem { Label(wording("Search & Ask", "搜索问答"), systemImage: "magnifyingglass") }
            .tag(2)
            NavigationStack {
                if let session {
                    Library(today: session.today)
                } else {
                    ConnectForRecords(title: wording("Library", "记录库"), symbol: "books.vertical",
                                      message: wording("Connect to see your timeline, files and screenshots.",
                                                       "连接电脑后，即可查看时间线、文件和截图。"), openSettings: openSettings)
                }
            }
            .tabItem { Label(wording("Library", "记录库"), systemImage: "books.vertical") }
            .tag(3)
        }
        .id(connection.modeID)
        .environment(\.showDeviceSettings, openSettings)
        .sheet(isPresented: $settings) {
            SettingsPage(session: connection.session)
        }
        .modifier(ImportOffer(importer: connection.importer, ready: active))
        .environmentObject(inbox)
        .environmentObject(chats)
        .environmentObject(cloud)
        .task(id: ChatLoadKey(mode: connection.modeID, date: connection.snapshotDate,
                              language: connection.isDemo ? AppLanguage.current.rawValue : "")) {
            if session != nil { await loadChats() }
        }
        .alert(wording("Couldn’t load chats", "无法载入聊天"), isPresented: $chatLoadError) {
            Button(wording("Retry", "重试")) { Task { await loadChats() } }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        }
        .task(id: watch) {
            guard session != nil else { return }
            await inbox.watch(watch, connection: connection)
        }
        .privacySensitive()
        .onChange(of: connection.modeID) { _, _ in
            selected = 0
            settings = false
            chatLoadError = false
            if connection.session == nil { inbox.clear() }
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

private struct ConnectForRecords: View {
    let title: String
    let symbol: String
    let message: String
    let openSettings: () -> Void

    var body: some View {
        ScrollView {
            VStack(spacing: 0) {
                DeskNotice(symbol: symbol, title: wording("No computer connected", "尚未连接电脑"),
                           message: message)
                Button(wording("Open Settings", "前往设置"), action: openSettings)
                    .font(.headline).frame(minHeight: 44)
            }
            .padding(.top, 60)
        }
        .deskPage().navigationTitle(title)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { DeviceSettingsButton() } }
    }
}

@MainActor private func copyDesktopLink() {
    UIPasteboard.general.setItems([["public.utf8-plain-text": "https://mydeskmemory.com/#download"]],
                                  options: [.expirationDate: Date().addingTimeInterval(300)])
}

private struct PrivacyPolicyLink: View {
    var body: some View {
        Link(wording("Privacy Policy", "隐私政策"), destination: URL(string: "https://mydeskmemory.com/privacy.html")!)
            .accessibilityIdentifier("privacy.policy")
    }
}

private struct Welcome: View {
    let openSettings: () -> Void
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    @AppStorage("DeskMemory.desktopIntro.v1") private var introSeen = false
    @AppStorage(TransferExperience.key) private var usedTransfer = false
    @State private var showIntro = false

    var body: some View {
        let firstTransfer = !usedTransfer && !connection.hasSavedSession
        GeometryReader { proxy in
            ScrollView {
                VStack(spacing: 18) {
                    PixelBrain(side: 72)
                    VStack(spacing: 8) {
                        Text(wording("No files yet", "暂无文件"))
                            .font(.title3.bold())
                            .accessibilityIdentifier("transfer.empty")
                        if firstTransfer {
                            Text(wording("Open iPhone in the DeskMemory sidebar on your computer. Scan the code here or in Settings to start transferring files.",
                                         "在电脑版侧栏打开「iPhone」。\n在这里或「设置」扫码连接，即可秒传。"))
                                .font(.subheadline).foregroundStyle(Paper.muted)
                                .multilineTextAlignment(.center).lineSpacing(3)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("welcome.autoSync")
                        }
                    }
                    if firstTransfer {
                        PairControl(pairing: $pairing, onReplaced: { cloud.signOut() })
                        Button(wording("Explore with sample data", "体验演示数据")) { connection.demo() }
                            .font(.subheadline.weight(.medium)).foregroundStyle(Paper.accent)
                            .frame(minHeight: 44).disabled(pairing)
                            .accessibilityIdentifier("welcome.demo")
                        PrivacyPolicyLink().font(.footnote).disabled(pairing)
                    }
                }
                .padding(.horizontal, 24).padding(.vertical, 30)
                .frame(maxWidth: 420, minHeight: proxy.size.height)
                .frame(maxWidth: .infinity)
            }
        }
        .deskPage().navigationTitle(wording("Transfer", "秒传"))
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) { DeviceSettingsButton().disabled(pairing) }
            if !firstTransfer {
                ToolbarItem(placement: .topBarLeading) {
                    Button(wording("Not connected", "未连接"), action: openSettings)
                        .font(.subheadline).foregroundStyle(Paper.muted)
                        .accessibilityHint(wording("Open Settings", "前往设置"))
                }
            }
        }
        .onAppear { showIntro = !introSeen && firstTransfer }
        .alert(wording("Get DeskMemory for your computer", "下载 DeskMemory 电脑版"), isPresented: $showIntro) {
            Button(wording("Copy download link", "复制下载链接")) {
                copyDesktopLink()
                introSeen = true
            }
            Button(wording("Got it", "知道了"), role: .cancel) { introSeen = true }
        } message: {
            Text(wording("Install DeskMemory on your Mac or Windows PC from mydeskmemory.com. Scan the code under iPhone for ultra-fast transfers and offline search.",
                         "在电脑上访问 mydeskmemory.com，下载 Mac 或 Windows 版。扫码连接后，即可使用超快速文件传输和离线搜索。"))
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
    var scanIdentifier = "welcome.scan"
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
                .buttonStyle(DeskButton(primary: retryCode == nil)).accessibilityIdentifier(scanIdentifier)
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
                let replacing = connection.hasSavedSession
                try await connection.pairCloud(value)
                if replacing { onReplaced() }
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
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    @State private var linkCopied = false
    let session: SessionInfo?
    private var showsAccount: Bool {
        !connection.isDemo || Demo.sampleAccount
    }

    var body: some View {
        NavigationStack {
            List {
                if session == nil {
                    Section(wording("Connect your computer", "连接电脑")) {
                        if connection.hasSavedSession {
                            Text(wording("Your saved copy couldn’t be opened. Pairing again may replace your offline records, messages, local chats and inbox.",
                                         "无法打开已保存的副本。重新绑定可能替换离线记录、设备消息、手机聊天和收件缓存。"))
                        } else {
                            Text(wording("Open iPhone in the DeskMemory sidebar on your computer. Scan the code and choose the same Google Drive account.",
                                         "在电脑版侧栏打开「iPhone」，扫码后选择与电脑端相同的 Google 账号。"))
                        }
                        PairControl(pairing: $pairing, scanIdentifier: "settings.scan",
                                    onReplaced: { cloud.signOut() })
                        Button {
                            copyDesktopLink()
                            linkCopied = true
                        } label: {
                            Label(linkCopied ? wording("Download link copied", "已复制下载链接")
                                             : wording("Copy desktop download link", "复制电脑版下载链接"),
                                  systemImage: linkCopied ? "checkmark" : "link")
                        }.disabled(pairing)
                    }.font(.callout)
                    .task(id: linkCopied) {
                        guard linkCopied else { return }
                        do { try await Task.sleep(for: .seconds(3)) } catch { return }
                        linkCopied = false
                    }
                }
                if showsAccount {
                    AccountSection(cloud: cloud, disconnect: session == nil ? nil : connection.disconnect)
                        .disabled(pairing)
                }
                Section {
                    LanguagePicker()
                    SecurityRow().disabled(pairing)
                    if showsAccount && (session != nil || cloud.signedIn) {
                        UsageRow(cloud: cloud).disabled(pairing)
                    }
                }
                if let session {
                    Section {
                        ComputerNameRow(originalName: connection.isDemo ? Demo.session.name : session.name)
                            .disabled(pairing)
                        ImportRow().disabled(pairing)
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
                }
                if session != nil && !connection.isDemo {
                    Section(wording("Pair a computer", "绑定电脑")) {
                        if connection.messagePendingCount > 0 {
                            Text(wording("Some messages are waiting for delivery. Reconnect to the same computer to finish sending them.",
                                         "有消息等待送达。请重新连接同一台电脑，完成发送。"))
                                .foregroundStyle(Paper.muted)
                        }
                        if connection.todoPendingCount > 0 {
                            Text(wording("To-do edits are pending. Scan the same computer’s code to reconnect. Finish syncing before switching computers.",
                                         "还有待办尚未同步。可扫描原电脑的二维码重新连接，完成同步后再切换电脑。"))
                                .foregroundStyle(Paper.muted)
                        }
                        if connection.hasSnapshot {
                            Text(wording("Pairing a different computer replaces this copy, messages, local chats and inbox. Save important items first.",
                                         "换绑其他电脑会替换离线记录、设备消息、手机聊天和收件缓存。请先另存重要内容。"))
                        }
                        PairControl(pairing: $pairing, scanIdentifier: "settings.scan",
                                    onReplaced: { cloud.signOut() })
                    }.font(.callout)
                }
                Section {
                    DisclosureGroup(wording("Transfer tips", "秒传说明")) {
                        TransferTips(limit: session?.maxBytes ?? 0)
                    }
                    if !connection.isDemo {
                        DisclosureGroup(wording("Google Drive sync", "Google Drive 同步")) {
                            Text(wording("To-dos sync both ways through Google Drive with a compatible computer. Tap Save to keep edits on your iPhone, even offline. Reopen DeskMemory on both devices to finish syncing.",
                                         "使用支持双向同步的电脑版时，待办会通过 Google Drive 同步。离线时，点「保存」即可把改动保存在 iPhone。重新在两台设备上打开 DeskMemory 即可继续同步。"))
                            Text(wording("Messages are saved on this device before sending. Open DeskMemory on both devices to finish delivery. Sent means uploaded to Drive. Delivered means the other device saved the text.",
                                         "文字消息先在本机保存。请在两台设备上打开 DeskMemory 完成收发。「已发送」表示已上传到 Drive，「已送达」表示对方设备已保存文字。"))
                            Text(wording("Other computer records are read-only and searchable offline. Changes appear on the next sync.",
                                         "其他电脑记录只读，支持离线搜索。电脑上的改动会在下次同步后显示。"))
                        }
                    }
                    DisclosureGroup(wording("Privacy", "隐私")) {
                        Text(wording("Device messages use encrypted Google Drive sync and are not sent to AI. Ask AI conversations are separate. Asking a question shares that question, recent turns and selected attachments with cloud AI.",
                                     "设备消息通过 Google Drive 加密同步，不发送给 AI。问 AI 使用独立的对话，提问时云端 AI 会收到本次问题、近期对话和所选附件。"))
                        Text(MemorySharing.disclosure)
                        Text(wording("Clipboard files are sent only when you tap Paste. Copies made here expire after five minutes.",
                                     "仅点「粘贴」时才会发送剪贴板中的文件。在这里复制的内容 5 分钟后过期。"))
                    }
                    PrivacyPolicyLink()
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
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(wording("Done", "完成")) { dismiss() }
                        .disabled(pairing).accessibilityIdentifier("settings.close")
                }
            }
        }
        .interactiveDismissDisabled(pairing)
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
