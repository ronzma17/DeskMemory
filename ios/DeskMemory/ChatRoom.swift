import SwiftUI

struct ChatRoom: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var store: ChatStore
    @EnvironmentObject private var cloud: ChatCloud
    @Environment(\.scenePhase) private var phase
    @ObservedObject var session: ChatSession
    let showHistory: () -> Void
    @StateObject private var voice = ChatVoice()
    @State private var deleting: ChatThread?
    @State private var finding = false
    @State private var showConsent = false
    @State private var showAccount = false
    @State private var preparing = false

    private var thread: ChatThread? { session.current(in: store) }
    private var active: Bool { preparing || !session.canSwitch }
    private var sample: Bool { connection.isDemo && !Demo.sampleAccount }
    private var mode: AskMode {
        session.pickedMode ?? cloud.startingMode(desktop: connection.desktopAskModel)
    }
    private var modelLabel: String {
        if sample { return wording("Demo", "演示") }
        return cloud.signedIn ? mode.title : "DeskMemory AI"
    }

    private func resolvedModel() -> ChatCloud.Selection? {
        cloud.selectModel(mode: mode, question: session.draft, attachments: session.attachments,
                          preferences: .shared)
    }

    @State private var proposed: MemorySharing?
    @State private var namedConfirmation = false
    private var confirmLabel: String {
        guard namedConfirmation else { return wording("Allow and Send", "同意并发送") }
        let name = cloud.modelName(session.model)
        return wording("Send with " + name, "使用 " + name + " 发送")
    }

    private func submit() {
        voice.stop()
        if connection.isDemo {
            session.send(connection, store: store, cloud: cloud)
            return
        }
        guard cloud.signedIn else { showAccount = true; return }
        guard session.canSwitch else { return }
        guard let route = resolvedModel() else {
            if case .fixed(let level) = mode, !level.available(in: cloud.models).isEmpty {
                session.problem = wording("Choose a model for this level in Settings → Usage.",
                                          "请在「设置 → 用量」中为这一档指定模型。")
            } else {
                session.problem = cloud.issue ?? (cloud.loading
                    ? wording("Loading models…", "正在加载模型…") : CloudProblem.restricted.localizedDescription)
            }
            return
        }
        session.prepareModel(route.id)
        if session.needsConsent || route.explicitConfirmation {
            namedConfirmation = route.explicitConfirmation
            proposed = session.proposal(for: cloud.email)
            showConsent = true
        } else {
            session.send(connection, store: store, cloud: cloud)
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            controls.zIndex(1)
            Divider()
            ChatTranscript(thread: thread, session: session, voice: voice, finding: $finding)
                .id(session.selected ?? "new")
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            VStack(spacing: 5) {
                if let message = voice.problem ?? session.problem { warning(message) }
                if let step = session.pausedStep, session.sending == nil {
                    CreditPauseBar(session: session, step: step)
                        .id(step.id)
                } else {
                    ChatComposer(session: session, voice: voice, preparing: $preparing, submit: submit)
                        .id(session.selected ?? "new")
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(Paper.background)
        }
        .sheet(isPresented: $showAccount) {
            NavigationStack { ChatCloudSettings(cloud: cloud) }
        }
        .alert(wording("Allow AI sharing for this chat?", "允许在本次对话中与云端 AI 共享数据？"), isPresented: $showConsent) {
            Button(confirmLabel) {
                guard !connection.isDemo, let proposed else { return }
                guard let route = resolvedModel(), route.id == proposed.model,
                      route.explicitConfirmation == namedConfirmation,
                      proposed == session.proposal(for: cloud.email) else {
                    session.problem = wording("The message or model changed. Send again to confirm.",
                                              "消息、模型或附件已更改，请重新发送并确认。")
                    return
                }
                session.send(connection, store: store, cloud: cloud, approved: proposed)
            }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: {
            Text(MemorySharing.confirmation(model: session.model, name: cloud.modelName(session.model),
                                            attachments: session.attachments))
        }
        .confirmChatDeletion($deleting) { item in
            Task { @MainActor in
                do {
                    try await store.delete(item)
                    session.removed(item.id)
                } catch { session.problem = error.localizedDescription }
            }
        }
        .task(id: phase == .active) {
            if phase == .active && (!connection.isDemo || Demo.sampleAccount) {
                await cloud.refreshPlanIfNeeded()
            }
        }
        .onChange(of: cloud.email) { _, _ in
            session.resetAccount()
            showConsent = false
        }
        .onChange(of: session.selected) { _, _ in
            voice.stop()
            finding = false
            showConsent = false
        }
        .onChange(of: store.threads.map(\.id)) { _, ids in
            if let selected = session.selected, !ids.contains(selected), !session.waitingToSave {
                session.removed(selected)
            }
        }
        .onChange(of: phase) { _, phase in
            if phase == .background {
                voice.stop()
                session.stop()
                showConsent = false
            }
        }
        .onDisappear { voice.stop() }
    }

    private var controls: some View {
        HStack(spacing: 6) {
            modelPicker.disabled(active)
            Spacer(minLength: 2)
            if let item = thread {
                Button { showHistory() } label: {
                    HStack(spacing: 5) {
                        if item.pinned { Image(systemName: "pin.fill").font(.caption2).foregroundStyle(Paper.accent) }
                        Text(item.title).lineLimit(1).font(.subheadline.weight(.medium))
                    }.frame(minHeight: 44).contentShape(Rectangle())
                }
                .buttonStyle(.plain).accessibilityIdentifier("chat.title").disabled(!session.canSwitch)
            } else if !connection.isDemo && !cloud.signedIn {
                Button(wording("Sign in", "登录")) { showAccount = true }
                    .font(.subheadline.weight(.medium)).frame(minHeight: 44)
                    .accessibilityIdentifier("chat.signin")
            }
            AskPlanBadge(demo: connection.isDemo && !Demo.sampleAccount)
            if let item = thread { more(item) }
        }
        .padding(.leading, 16).padding(.trailing, 12)
        .background(Paper.background)
    }

    @ViewBuilder private var modelPicker: some View {
        if sample || !cloud.signedIn {
            modelTitle
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(modelLabel)
                .accessibilityIdentifier("chat.model")
        } else {
            Menu {
                if AskLevel.initial(fallback: nil, models: cloud.models) == nil {
                    Button(wording("Refresh models", "刷新模型"), systemImage: "arrow.clockwise") {
                        Task { await cloud.refresh(); session.problem = cloud.issue }
                    }
                } else {
                    modelChoice(.automatic, enabled: true, id: "auto")
                    ForEach(AskLevel.allCases, id: \.rawValue) { item in
                        modelChoice(.fixed(item), enabled: !item.available(in: cloud.models).isEmpty, id: item.rawValue)
                    }
                }
            } label: { modelTitle }
            .menuOrder(.fixed)
            .accessibilityLabel(modelLabel)
            .accessibilityIdentifier("chat.model")
        }
    }

    private var modelTitle: some View {
        HStack(spacing: 5) {
            Image(systemName: sample ? "play.circle" : "cloud")
            Text(modelLabel)
                .lineLimit(1).minimumScaleFactor(0.8)
            if !sample && cloud.signedIn { Image(systemName: "chevron.down").font(.caption2.weight(.bold)) }
        }
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(Paper.accent)
        .frame(minHeight: 44)
    }

    private func modelChoice(_ item: AskMode, enabled: Bool, id: String) -> some View {
        Button {
            session.selectMode(item)
            session.problem = nil
        } label: {
            if !enabled { Label(item.title, systemImage: "lock") }
            else if mode == item { Label(item.title, systemImage: "checkmark") }
            else { Text(item.title) }
        }
        .disabled(!enabled)
        .accessibilityIdentifier("chat.level." + id)
    }

    private func more(_ chat: ChatThread) -> some View {
        Menu {
            Button(wording("Find in chat", "在聊天中查找"), systemImage: "magnifyingglass") { finding = true }
            Button(chat.pinned ? wording("Unpin", "取消置顶") : wording("Pin", "置顶"),
                   systemImage: chat.pinned ? "pin.slash" : "pin") {
                Task {
                    do { try await store.togglePin(chat) }
                    catch { session.problem = error.localizedDescription }
                }
            }.disabled(active)
            ShareLink(item: chat.transcript) { Label(wording("Share chat", "分享聊天"), systemImage: "square.and.arrow.up") }
            Divider()
            Button(role: .destructive) { deleting = chat } label: {
                Label(wording("Delete", "删除"), systemImage: "trash")
            }.disabled(active)
        } label: {
            Label(wording("Chat actions", "聊天操作"), systemImage: "ellipsis")
                .labelStyle(.iconOnly).font(.headline).foregroundStyle(Paper.ink)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityIdentifier("chat.actions")
    }

    private func warning(_ text: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.circle").foregroundStyle(Paper.error)
            Text(text).font(.footnote).frame(maxWidth: .infinity, alignment: .leading)
            if session.waitingToSave {
                Button(wording("Save", "保存")) { Task { await session.saveAgain(store) } }
                    .font(.subheadline.bold()).frame(minHeight: 44)
            } else {
                Button { session.problem = nil; voice.problem = nil } label: {
                    Image(systemName: "xmark").frame(width: 44, height: 44)
                }.accessibilityLabel(wording("Close", "关闭"))
            }
        }
    }
}

private struct CreditPauseBar: View {
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var store: ChatStore
    @Environment(\.scenePhase) private var phase
    @ObservedObject var session: ChatSession
    let step: ChatCloud.PausedStep
    @State private var checked = false
    @State private var details = false

    private var ready: Bool { checked && phase == .active && cloud.canResume(step) }
    private var balance: MembershipStatus? { MembershipStatus(cloud.me) }
    private var title: String {
        if ready { return wording("Ready to continue", "点数已足够，可以继续") }
        let needed = step.required == 1 ? "1 credit" : "\(step.required) credits"
        return wording("Paused · \(needed) needed", "已暂停 · 需要 \(step.required) 点")
    }
    private var action: String {
        #if DEBUG || DM_DIRECT_BILLING
        return wording("Add credits", "加购点数")
        #else
        return wording("Usage", "查看用量")
        #endif
    }
    private var summary: String {
        guard let balance, cloud.issue == nil else {
            return wording("Couldn’t verify your balance.", "暂时无法核实余额。")
        }
        var text = wording("Available credits · \(balance.total)", "可用 \(balance.total) 点")
        if let reset = balance.nextCreditReset {
            let date = reset.formatted(date: .abbreviated, time: .shortened)
            text += AppLanguage.current.text("\nPlan credits reset \(date).", "\n套餐点数于 \(date) 重置。",
                                             traditional: "\n方案點數於 \(date) 重設。")
        }
        #if DEBUG || DM_DIRECT_BILLING
        if balance.paid && balance.total < step.required {
            text += AppLanguage.current.text("\nYou can add a one-time credit pack on your computer.", "\n可在电脑端一次性加购点数。",
                                             traditional: "\n可在電腦版一次加購點數。")
        }
        #endif
        return text
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label(title, systemImage: ready ? "checkmark.circle" : "pause.circle")
                .font(.subheadline.bold())
            Text(summary).font(.footnote).foregroundStyle(Paper.muted)
            HStack {
                if ready {
                    Button(wording("Back to draft", "返回草稿")) { session.cancelPause() }
                        .frame(minHeight: 44)
                    Spacer()
                    Button(wording("Continue", "继续")) {
                        guard ready else { return }
                        session.resume(connection, store: store, cloud: cloud)
                    }
                    .buttonStyle(.borderedProminent)
                    .accessibilityIdentifier("chat.continue")
                } else {
                    Button(action) { details = true }
                        .frame(minHeight: 44)
                        .accessibilityIdentifier("chat.credits")
                }
            }
        }
        .padding(.horizontal, 6)
        .alert(action, isPresented: $details) {
            Button(wording("Refresh", "刷新")) { Task { await cloud.refresh() } }
            Button(wording("Back to draft", "返回草稿")) { session.cancelPause() }
            Button(wording("Close", "关闭"), role: .cancel) {}
        } message: {
            Text(summary + AppLanguage.current.text(
                "\nWhen you have enough credits, tap Continue. Leaving this chat or closing the app clears your progress.",
                "\n确认点数足够后，点「继续」即可恢复。离开本次聊天或退出应用会清除暂停进度。",
                traditional: "\n確認點數足夠後，點選「繼續」即可恢復。離開這個對話或關閉 App 會清除暫停進度。"))
        }
        .task(id: phase == .active) {
            checked = false
            guard phase == .active else { return }
            // Refresh only while this card is visible. Never auto-resend.
            while !Task.isCancelled && session.pausedStep?.id == step.id && cloud.signedIn {
                await cloud.refresh()
                if Task.isCancelled { return }
                checked = true
                let untilReset = balance?.resets?.timeIntervalSinceNow ?? 30
                let delay = untilReset > 0 ? min(30, untilReset + 1) : 30
                do { try await Task.sleep(for: .seconds(delay)) } catch { return }
            }
        }
    }
}

private struct ChatComposer: View {
    @ObservedObject var session: ChatSession
    @ObservedObject var voice: ChatVoice
    @Binding var preparing: Bool
    let submit: () -> Void
    @State private var picker: ChatMediaPicker?
    @State private var pickingFor: String?
    @FocusState private var editing: Bool

    private var listening: Bool { voice.isListening || voice.isRequesting }
    private var active: Bool { preparing || session.sending != nil || session.waitingToSave }
    private var full: Bool { session.attachments.count >= ChatAttachment.maxCount }

    var body: some View {
        VStack(spacing: 3) {
            if !session.attachments.isEmpty { pickedFiles }
            HStack(alignment: .bottom, spacing: 0) {
                Menu {
                    Button(wording("Photos", "相册"), systemImage: "photo") { pick(.photo) }
                    Button(wording("Files", "文件"), systemImage: "folder") { pick(.file) }
                    Button(wording("Camera", "相机"), systemImage: "camera") { pick(.camera) }
                } label: { glyph("plus") }
                .disabled(active || full)
                .accessibilityLabel(wording("Attach", "添加附件"))
                .accessibilityIdentifier("chat.attach")

                TextField(listening ? wording("Listening…", "正在听…") : wording("Message", "输入消息"),
                          text: $session.draft, axis: .vertical)
                    .lineLimit(1...6).focused($editing).padding(.vertical, 11)
                    .disabled(listening || active)
                    .accessibilityIdentifier("chat.input")
                if session.draft.isEmpty && session.attachments.isEmpty && !listening && !active {
                    Button { pick(.camera) } label: { glyph("camera") }
                        .accessibilityLabel(wording("Camera", "相机"))
                        .accessibilityIdentifier("chat.camera")
                }
                if session.sending != nil {
                    Button { session.stop() } label: { glyph("stop.circle.fill") }
                        .accessibilityLabel(wording("Stop", "停止")).accessibilityIdentifier("chat.stop")
                } else {
                    Button {
                        editing = false
                        let prefix = session.draft
                        voice.toggleListening { text in
                            session.draft = prefix + (prefix.isEmpty ? "" : " ") + text
                        }
                    } label: {
                        glyph(listening ? "stop.fill" : "mic").foregroundStyle(listening ? Paper.error : Paper.ink)
                    }
                    .disabled(active)
                    .accessibilityLabel(listening ? wording("Stop dictation", "停止语音输入") : wording("Dictate", "语音输入"))
                    .accessibilityIdentifier("chat.mic")
                    if session.canSend && !listening {
                        Button {
                            editing = false
                            submit()
                        } label: {
                            Image(systemName: "arrow.up.circle.fill")
                                .font(.system(size: 31, weight: .semibold)).foregroundStyle(Paper.accent)
                                .frame(width: 44, height: 44)
                        }
                        .disabled(active)
                        .accessibilityLabel(wording("Send", "发送")).accessibilityIdentifier("search.submit")
                    }
                }
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 4).padding(.vertical, 3)
        .outlined(depth: 2, radius: 16)
        .chatMediaPicker($picker, existing: session.attachments, busy: $preparing) { result in
            guard pickingFor == session.selected else { return }
            switch result {
            case .success(let files): session.attachments.append(contentsOf: files)
            case .failure(let error): session.problem = error.localizedDescription
            }
        }
    }

    private func pick(_ type: ChatMediaPicker) {
        voice.stop()
        editing = false
        session.problem = nil
        pickingFor = session.selected
        picker = type
    }

    private func glyph(_ name: String) -> some View {
        Image(systemName: name).font(.system(size: 20, weight: .medium))
            .frame(width: 44, height: 44).contentShape(Rectangle())
    }

    private var pickedFiles: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(session.attachments) { file in
                    HStack(spacing: 4) {
                        ChatAttachmentLabel(file: file)
                        Button { session.attachments.removeAll { $0.id == file.id } } label: {
                            Image(systemName: "xmark.circle.fill").frame(width: 39, height: 44)
                        }
                        .accessibilityLabel(wording("Remove attachment", "移除附件"))
                    }
                    .padding(.leading, 8)
                    .background(Paper.line.opacity(0.38), in: RoundedRectangle(cornerRadius: 9))
                }
            }.padding(.horizontal, 6).padding(.top, 5)
        }
    }
}

struct ChatAttachmentLabel: View {
    let file: ChatAttachment
    var body: some View {
        HStack(spacing: 6) {
            if let image = file.preview {
                Image(uiImage: image).resizable().scaledToFill().frame(width: 38, height: 38)
                    .clipShape(RoundedRectangle(cornerRadius: 7))
            } else { Image(systemName: "doc.text").foregroundStyle(Paper.accent) }
            Text(file.name).font(.caption.weight(.medium)).lineLimit(1)
                .truncationMode(.middle).frame(maxWidth: 130)
        }
    }
}
