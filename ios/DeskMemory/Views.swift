import SwiftUI

struct RootView: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    @StateObject private var inbox = TransferInbox()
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
                .task(id: watch) { await inbox.watch(watch, connection: connection) }
                .privacySensitive()
                .onChange(of: connection.modeID) { _, _ in selected = 0 }
            } else {
                Welcome().onAppear { selected = 0; inbox.clear() }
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
            } catch is CancellationError {
                // Closing the permission sheet or cancelling is not a pairing failure.
            } catch {
                guard !Task.isCancelled else { return }
                if (error as? PhoneError)?.code == "offline" {
                    failure = wording("Check your connection and try Google sign-in again.",
                                      "请检查网络后重新登录 Google。")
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
    @EnvironmentObject private var connection: Connection
    @State private var pairing = false
    @State private var removing = false
    let session: SessionInfo
    private var disconnectLabel: String {
        connection.isDemo ? wording("Exit demo", "退出演示") : wording("Remove offline copy", "移除离线副本")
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
                        SnapshotStatus()
                        if !connection.isCloud {
                            Text(wording("Scan your computer’s Google Drive code to resume sync.",
                                         "扫描电脑端的 Google Drive 二维码即可恢复同步。"))
                        }
                        if let problem = connection.snapshotProblem { Text(problem).foregroundStyle(Paper.error) }
                        LabeledContent(wording("On-device AI", "本机 AI"), value: OnDeviceAnswer.available
                                       ? wording("Available", "可用") : wording("Search only", "仅检索"))
                    }
                }
                if !connection.isDemo {
                    Section(wording("Pair a computer", "绑定电脑")) {
                        if connection.hasSnapshot {
                            Text(wording("Re-pairing replaces the offline copy and inbox. Save important files first.",
                                         "重新绑定会替换离线副本和收件缓存。请先另存重要文件。"))
                        }
                        PairControl(pairing: $pairing)
                    }.font(.callout)
                }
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
                        Text(wording("Clipboard files are sent only when you tap Paste. Copies made here expire after five minutes.",
                                     "仅点「粘贴」时才会发送剪贴板中的文件。在这里复制的内容 5 分钟后过期。"))
                    }
                }.font(.callout)
                Section {
                    Button(role: .destructive) {
                        if connection.isSnapshot { removing = true } else { connection.disconnect() }
                    } label: {
                        Text(disconnectLabel)
                    }
                    .disabled(pairing)
                    .accessibilityIdentifier("connection.disconnect")
                }
            }
            .scrollContentBackground(.hidden).deskPage()
            .navigationTitle(wording("Settings", "设置"))
            .alert(wording("Remove this offline copy?", "移除此离线副本？"), isPresented: $removing) {
                Button(wording("Cancel", "取消"), role: .cancel) {}
                Button(wording("Remove", "移除"), role: .destructive) { connection.disconnect() }
            } message: {
                Text(wording("This removes the copy from this app. Files in your cloud drive and on the computer remain.",
                             "仅从此应用移除副本。云盘和电脑上的文件将保留。"))
            }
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

private struct SearchAndAsk: View {
    private enum Mode: String { case search, ask, chat }

    @EnvironmentObject private var connection: Connection
    @State private var mode = Mode.search
    @State private var localAI = false
    @Environment(\.scenePhase) private var phase
    private var askTitle: String {
        if !connection.isSnapshot { return wording("Ask AI", "问 AI") }
        return localAI ? wording("Ask on iPhone", "本机问答") : wording("Find related", "相关记录")
    }
    @State private var search = ""
    @State private var submitted = ""
    @State private var chatSearch = ""
    @State private var submittedChat = ""
    @State private var question = ""
    @State private var confirmedQuestion = ""
    @State private var answer: Answer?
    @State private var failure: String?
    @State private var request: Task<Void, Never>?
    @State private var transaction = UUID()

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 10) {
                HStack(spacing: 4) {
                    segment(.search, wording("Search", "搜索"), "magnifyingglass")
                    segment(.ask, connection.isSnapshot && !localAI ? wording("Ask", "提问") : wording("Ask AI", "问 AI"),
                            connection.isSnapshot && !localAI ? "text.magnifyingglass" : "sparkles")
                    segment(.chat, wording("Chats", "聊天"), "bubble.left.and.bubble.right")
                }
                switch mode {
                case .search:
                    SearchField(text: $search) {
                        submitted = search.trimmingCharacters(in: .whitespacesAndNewlines)
                    }
                case .ask:
                    SearchField(text: $question, ai: true, actionLabel: askTitle) {
                        let query = question.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !query.isEmpty, request == nil else { return }
                        if query.unicodeScalars.count > 2_000 {
                            failure = wording("Use up to 2,000 characters per question.", "问题不能超过 2,000 字。")
                            return
                        }
                        ask(query)
                    }
                    .disabled(request != nil)
                case .chat:
                    SearchField(text: $chatSearch) {
                        submittedChat = chatSearch.trimmingCharacters(in: .whitespacesAndNewlines)
                    }
                }
            }
            .padding(.horizontal, 18).padding(.top, 6).padding(.bottom, 8)
            switch mode {
            case .search:
                RecordFeed(kind: "all", query: submitted, day: "").id(submitted)
            case .ask:
                askPanel
            case .chat:
                RecordFeed(kind: "chat", query: submittedChat, day: "").id(submittedChat)
            }
        }
        .deskPage()
        .toolbar {
            ToolbarItem(placement: .principal) {
                HStack(spacing: 7) {
                    PixelBrain(side: 32)
                    Text("DeskMemory").font(.headline.weight(.heavy))
                    if connection.isDemo {
                        Text(wording("Demo", "演示")).font(.caption).foregroundStyle(Paper.muted)
                    }
                }
                .accessibilityAddTraits(.isHeader)
            }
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

    private func segment(_ value: Mode, _ label: String, _ icon: String) -> some View {
        Button { mode = value } label: {
            ViewThatFits(in: .horizontal) {
                Label(label, systemImage: icon).fixedSize()
                Text(label)
            }
            .font(.subheadline.weight(.semibold)).frame(maxWidth: .infinity, minHeight: 44)
            .foregroundStyle(mode == value ? Paper.ink : Paper.muted)
            .background {
                if mode == value {
                    RoundedRectangle(cornerRadius: 8).fill(Paper.panel)
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Paper.edge, lineWidth: 1.5))
                }
            }
            .contentShape(Rectangle())
        }
        .accessibilityLabel(label)
        .accessibilityIdentifier("mode.\(value.rawValue)")
        .accessibilityAddTraits(mode == value ? .isSelected : [])
    }

    private var askPanel: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if request != nil {
                    ProgressView(wording("Searching memories…", "正在翻找记忆…")).frame(maxWidth: .infinity)
                    Button(wording("Stop waiting", "停止等待")) { stopWaiting() }
                        .buttonStyle(DeskButton())
                } else if let failure {
                    DeskNotice(symbol: "exclamationmark.bubble", title: wording("Couldn’t answer", "暂时无法回答"),
                               message: failure)
                } else if let answer {
                    Text(confirmedQuestion).font(.headline)
                    Text(answer.answer).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding().outlined()
                    Text(answer.model).font(.footnote).foregroundStyle(Paper.muted)
                    if !answer.sources.isEmpty {
                        Text(wording("Sources", "来源")).font(.headline)
                        ForEach(answer.sources, id: \.rowID) { RecordLink(record: $0) }
                    }
                } else {
                    if connection.isSnapshot {
                        DeskNotice(symbol: "iphone", title: askTitle, message: localAI
                            ? wording("Answers use only records on this iPhone.",
                                      "仅使用本机模型和已同步的记录。")
                            : wording("On-device AI is unavailable. Ask a question to find related records.",
                                      "本机 AI 暂不可用，输入问题可查找相关记录。"))
                    } else {
                        DeskNotice(symbol: "sparkles", title: wording("Try a question", "试着提问"))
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
