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
    private var active: Bool { preparing || session.sending != nil || session.waitingToSave }
    // Re-evaluate on an imported copy, a profile change, or a new chat. Do
    // not move a billable request to a different model while it is in flight.
    private struct ModelState: Equatable {
        let preferred: String
        let active: String
        let follows: Bool
        let canSwitch: Bool
        let permitted: Bool
    }
    private var sample: Bool { connection.isDemo && !Demo.sampleAccount }
    private var modelState: ModelState {
        ModelState(preferred: sample ? "" : cloud.desktopDefault(connection.desktopAskModel),
                   active: session.model, follows: session.followsDesktop, canSwitch: session.canSwitch,
                   permitted: !cloud.models.isEmpty && (session.model == "auto" || cloud.models.contains(session.model)))
    }
    private var modelLabel: String {
        if sample { return wording("Demo", "演示") }
        return session.model.isEmpty ? "DeskMemory AI" : cloud.modelName(session.model)
    }

    private func resolveModel(_ state: ModelState) {
        guard state.canSwitch, state.follows || !state.permitted else { return }
        if session.model != state.preferred { showConsent = false }
        session.followDesktop(state.preferred)
    }

    @State private var proposedModel = ""
    @State private var proposedAccount = ""

    private func submit() {
        voice.stop()
        if connection.isDemo {
            session.send(connection, store: store, cloud: cloud, approved: false)
            return
        }
        guard cloud.signedIn else { showAccount = true; return }
        resolveModel(modelState)
        guard !session.model.isEmpty else {
            session.problem = cloud.issue ?? (cloud.loading
                ? wording("Loading models…", "正在加载模型…") : CloudProblem.restricted.localizedDescription)
            return
        }
        if session.needsConsent {
            proposedModel = session.model
            proposedAccount = cloud.email
            showConsent = true
        } else {
            session.send(connection, store: store, cloud: cloud, approved: false)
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
                ChatComposer(session: session, voice: voice, preparing: $preparing, submit: submit)
                    .id(session.selected ?? "new")
            }
            .padding(.horizontal, 12).padding(.vertical, 6)
            .background(Paper.background)
        }
        .sheet(isPresented: $showAccount) {
            NavigationStack { ChatCloudSettings(cloud: cloud) }
        }
        .alert(wording("Send to cloud AI?", "发送给云端 AI？"), isPresented: $showConsent) {
            Button(wording("Send", "发送")) {
                guard !connection.isDemo, proposedAccount == cloud.email, proposedModel == session.model,
                      !session.followsDesktop || modelState.preferred == proposedModel else { return }
                session.send(connection, store: store, cloud: cloud, approved: true)
            }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: { Text(disclosure) }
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
        .onChange(of: modelState, initial: true) { _, state in resolveModel(state) }
        .onChange(of: cloud.email) { _, _ in
            session.resetAccount()
            resolveModel(modelState)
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
            } else if !connection.isDemo && cloud.signedIn && !cloud.me.isEmpty {
                Text("\(cloud.remaining.formatted()) " + wording("credits", "点"))
                    .font(.caption.monospacedDigit()).foregroundStyle(Paper.muted)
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

    private var modelPicker: some View {
        Menu {
            if sample {
                Text(wording("Sample answers", "演示回答"))
            } else {
                if !modelState.preferred.isEmpty {
                    let label = wording("Follow computer", "跟随电脑") + " · " + cloud.modelName(modelState.preferred)
                    Button {
                        session.followDesktop(modelState.preferred)
                        session.problem = nil
                    } label: {
                        if session.followsDesktop { Label(label, systemImage: "checkmark") }
                        else { Text(label) }
                    }
                    .accessibilityIdentifier("chat.model.desktop")
                    Section(wording("This chat · Uses credits", "本次聊天 · 消耗点数")) {
                        modelChoice("auto")
                        ForEach(cloud.models.filter { $0 != "auto" }, id: \.self) { id in modelChoice(id) }
                    }
                    Toggle(isOn: $session.includeRecords) {
                        Label(wording("Include matching records", "附带相关记录"), systemImage: "books.vertical")
                    }
                } else if cloud.signedIn {
                    Button(wording("Refresh models", "刷新模型"), systemImage: "arrow.clockwise") {
                        Task { await cloud.refresh(); session.problem = cloud.issue }
                    }
                }
                Button(cloud.signedIn ? wording("Account", "账号") : wording("Sign in", "登录"),
                       systemImage: "person.crop.circle") { showAccount = true }
            }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: sample ? "play.circle" : (session.includeRecords ? "books.vertical.fill" : "cloud"))
                Text(modelLabel)
                    .lineLimit(1).minimumScaleFactor(0.8)
                Image(systemName: "chevron.down").font(.caption2.weight(.bold))
            }
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Paper.accent)
            .frame(minHeight: 44)
        }
        .accessibilityLabel(modelLabel)
        .accessibilityIdentifier("chat.model")
    }

    private func modelChoice(_ id: String) -> some View {
        Button {
            session.selectModel(id)
            session.problem = nil
        } label: {
            if !session.followsDesktop && session.model == id { Label(cloud.modelName(id), systemImage: "checkmark") }
            else { Text(cloud.modelName(id)) }
        }
        .accessibilityIdentifier("chat.model." + id)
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

    private var disclosure: String {
        var lines = [modelLabel + " · " + wording("Each send uses credits and shares your message and recent turns with DeskMemory and the model provider.",
                                            "每次发送会消耗点数，并将消息和近期对话提交给 DeskMemory 和模型服务商。")]
        if session.includeRecords {
            lines.append(wording("Includes up to five matching text excerpts. Clipboard and other chats are excluded.",
                                 "包含最多五条相关文字节选，不含剪贴板和其他聊天。"))
        }
        if session.attachments.contains(where: { $0.mimeType.hasPrefix("image/") }) {
            lines.append(session.model.hasPrefix("claude-")
                ? wording("Claude will receive only the text recognized in images.", "Claude 只会收到图片中识别出的文字。")
                : wording("Your selected photos go to Gemini with their visible contents.", "所选图片及可见内容将发送给 Gemini。"))
        }
        if session.attachments.contains(where: { !$0.mimeType.hasPrefix("image/") }) {
            lines.append(wording("Includes text extracted from the selected files.", "将发送从所选文件中提取的文字。"))
        }
        return lines.joined(separator: "\n")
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
