import Foundation
import Combine

/// View lifetime holds drafts and explicit cloud choices. Neither consent nor
/// an attachment is carried from one conversation to another.
@MainActor
final class ChatSession: ObservableObject {
    @Published private(set) var selected: String?
    @Published var draft = "" {
        // A late dictation result must invalidate an open confirmation, without
        // carrying message content in the proposal or revoking prior chat consent.
        didSet { if oldValue != draft { context = UUID() } }
    }
    @Published var attachments = [ChatAttachment]()
    @Published private(set) var pickedMode: AskMode?
    @Published private(set) var model = "" {
        didSet { if oldValue != model { resetConsent() } }
    }
    @Published var problem: String?
    @Published private(set) var sending: ChatTurn?
    @Published private(set) var unsaved: ChatThread?
    @Published private(set) var position = UUID()
    // One approved, in-memory turn. Avoid persisting attachments, excerpts
    // or a claim ticket alongside saved chats or recent questions.
    private struct Pause {
        let input: ChatTurn
        let step: ChatCloud.PausedStep
        let mode: UUID
        let owner: String
        let history: [Turn]
        let sources: [Record]
    }
    @Published private var paused: Pause?
    var pausedStep: ChatCloud.PausedStep? { paused?.step }
    var pausedInput: ChatTurn? { paused?.input }
    private var request: Task<Void, Never>?
    private var ticket = UUID()
    private var consent: (model: String, owner: String)?
    private var context = UUID()
    // Drafts and prepared media are bounded and in memory only.
    private struct Draft {
        var text: String
        var files: [ChatAttachment]
        let date = Date()
    }
    private var drafts = [String: Draft]()
    private var draftKey: String { selected ?? "new" }
    var canSwitch: Bool { sending == nil && unsaved == nil && paused == nil }

    init(id: String? = nil) {
        self.selected = id
    }

    func proposal(for owner: String) -> MemorySharing {
        MemorySharing(context: context, owner: owner, model: model, attachmentIDs: attachments.map(\.id))
    }

    private func resetConsent() {
        context = UUID()
        consent = nil
    }

    var canSend: Bool {
        canSwitch &&
        (!draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !attachments.isEmpty)
    }
    var needsConsent: Bool {
        !model.isEmpty && (consent?.model != model || !attachments.isEmpty)
    }
    var waitingToSave: Bool { unsaved != nil }

    var pickedLevel: AskLevel? {
        if case .fixed(let level)? = pickedMode { return level }
        return nil
    }

    func selectMode(_ mode: AskMode) {
        guard canSwitch, pickedMode != mode else { return }
        pickedMode = mode
        model = ""
    }

    // Pin a concrete model before disclosure, never while a billable send is in flight.
    func prepareModel(_ id: String) {
        guard canSwitch else { return }
        if model != id { model = id }
    }

    private func resetChoice() {
        pickedMode = nil
        model = ""
        resetConsent()
    }

    func resetAccount() {
        stop()
        paused = nil
        resetChoice()
    }

    func current(in store: ChatStore) -> ChatThread? {
        if let unsaved { return unsaved }
        guard let selected else { return nil }
        return store.thread(id: selected)
    }

    func open(_ id: String?) {
        guard paused == nil else { return }
        guard selected != id else {
            if id == nil && canSwitch { resetChoice() }
            return
        }
        if unsaved != nil {
            problem = wording("Save the last answer before switching chats.", "请先保存上次回答，再切换聊天。")
            return
        }
        guard sending == nil else {
            problem = wording("Stop the reply before switching chats.", "请先停止回答再切换聊天。")
            return
        }
        if !draft.isEmpty || !attachments.isEmpty {
            drafts[draftKey] = Draft(text: draft, files: attachments)
        }
        selected = id
        let restored = drafts.removeValue(forKey: draftKey)
        draft = restored?.text ?? ""
        attachments = restored?.files ?? []
        if drafts.count > 8, let oldest = drafts.min(by: { $0.value.date < $1.value.date }) {
            drafts.removeValue(forKey: oldest.key)
        }
        resetChoice()
        problem = nil
        position = UUID()
    }

    func removed(_ id: String) {
        drafts.removeValue(forKey: id)
        if selected == id {
            stop()
            paused = nil
            unsaved = nil
            draft = ""
            attachments = []
            open(nil)
        }
    }

    func reset() {
        resetAccount()
        drafts.removeAll()
        unsaved = nil
        selected = nil
        attachments = []
        draft = ""
        problem = nil
        position = UUID()
    }

    func stop() {
        request?.cancel()
        request = nil
        ticket = UUID()
        if let pending = sending, paused == nil {
            draft = pending.q
            attachments = pending.attachments
            if !model.isEmpty { problem = CloudProblem.incomplete.localizedDescription }
        }
        sending = nil
    }

    func cancelPause() {
        guard let pending = paused, sending == nil else { return }
        paused = nil
        draft = pending.input.q
        attachments = pending.input.attachments
        resetConsent()
        problem = nil
    }

    func saveAgain(_ store: ChatStore) async {
        guard let pending = unsaved else { return }
        do {
            try await store.save(pending)
            if unsaved?.id == pending.id {
                selected = pending.id
                unsaved = nil
                problem = nil
            }
        } catch { problem = error.localizedDescription }
    }

    func send(_ connection: Connection, store: ChatStore, cloud: ChatCloud, approved: MemorySharing? = nil) {
        guard canSend else { return }
        let demo = connection.isDemo
        if !demo {
            guard cloud.signedIn else {
                problem = wording("Sign in to use DeskMemory AI.", "请先登录 DeskMemory 再提问。")
                return
            }
            guard let level = AskLevel.containing(model), cloud.models.contains(model),
                  pickedLevel == nil || pickedLevel == level else {
                problem = CloudProblem.restricted.localizedDescription
                return
            }
            if consent?.owner != cloud.email { consent = nil }
            guard approved == proposal(for: cloud.email) || (approved == nil && !needsConsent) else { return }
        }
        var question = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        if question.isEmpty { question = wording("Summarize the attachments.", "请总结附件内容。") }
        guard question.unicodeScalars.count <= 4000 else {
            problem = wording("Keep questions under 4,000 characters.", "提问请控制在 4,000 个字符以内。")
            return
        }
        guard selected == nil || current(in: store) != nil else {
            problem = wording("This chat is unavailable.", "此聊天已不可用。")
            return
        }
        if approved != nil && !demo { consent = (model, cloud.email) }
        let input = ChatTurn(q: question, answer: "", attachments: attachments)
        start(input, connection: connection, store: store, cloud: cloud, resume: nil)
    }

    func resume(_ connection: Connection, store: ChatStore, cloud: ChatCloud) {
        guard let paused, sending == nil, unsaved == nil, !connection.isDemo,
              paused.owner == cloud.email, paused.mode == connection.modeID,
              model == paused.step.model, cloud.canResume(paused.step) else { return }
        start(paused.input, connection: connection, store: store, cloud: cloud, resume: paused)
    }

    private func start(_ input: ChatTurn, connection: Connection, store: ChatStore,
                       cloud: ChatCloud, resume: Pause?) {
        let demo = connection.isDemo
        let thread = current(in: store) ?? store.new()
        let previous = thread.turns.suffix(12).map { Turn(q: $0.q, answer: $0.answer, ts: $0.ts) }
        if let resume {
            guard (selected == nil || selected == thread.id), resume.history == previous,
                  resume.sources.allSatisfy({ !store.isDeleted($0) && connection.chatContext.records.contains($0) })
            else {
                cancelPause()
                problem = wording("Records changed. Review the draft before sending.", "记录已更改，请检查草稿后再发送。")
                return
            }
        }
        let key = UUID(), mode = connection.modeID, strategy = model
        let owner = cloud.email
        ticket = key
        sending = input
        draft = ""
        attachments = []
        problem = nil
        position = UUID()
        request = Task { @MainActor [weak self] in
            guard let self else { return }
            defer {
                if ticket == key { sending = nil; request = nil; position = UUID() }
            }
            do {
                var sources = resume?.sources ?? []
                if !demo && resume == nil {
                    let matches = try await connection.chatEvidence(input.q)
                    sources = matches.filter {
                        $0.rowID != thread.id && !store.isDeleted($0) &&
                        $0.kind != "clip" && $0.kind != "chat"
                    }
                }
                try Task.checkCancellation()
                guard ticket == key, connection.modeID == mode else { throw CancellationError() }
                let result: Answer
                if demo {
                    result = Demo.ask(input.q)
                } else {
                    guard owner == cloud.email else { throw CloudProblem.expired }
                    let approvedSources = sources
                    let date = connection.snapshotDate
                    result = try await cloud.ask(question: input.q, history: previous, attachments: input.attachments,
                                                 sources: sources, model: strategy,
                                                 resuming: resume?.step,
                                                 onPause: { [weak self] step in
                                                     guard let self, self.ticket == key else { return }
                                                     self.paused = Pause(input: input, step: step, mode: mode, owner: owner,
                                                                         history: previous, sources: approvedSources)
                                                 },
                                                 stillApproved: {
                                                     self.ticket == key && connection.modeID == mode &&
                                                     connection.snapshotDate == date &&
                                                     self.model == strategy && cloud.email == owner
                                                 })
                }
                try Task.checkCancellation()
                guard ticket == key, connection.modeID == mode else { throw CancellationError() }
                var updated = store.thread(id: thread.id) ?? thread
                if updated.title.isEmpty {
                    updated.title = String((input.attachments.first?.name ?? input.q)
                        .replacingOccurrences(of: "\n", with: " ").prefix(64))
                }
                updated.turns.append(ChatTurn(q: input.q, answer: result.answer, model: result.model,
                                              attachments: input.attachments, sources: result.sources, ts: input.ts))
                updated.updated = input.ts
                problem = nil
                paused = nil
                // Retain the completed result on a disk error. Retry saving,
                // never automatically repeat a billable model request.
                sending = nil
                unsaved = updated
                await saveAgain(store)
            } catch {
                guard ticket == key else { return }
                let uncertain = paused?.step.ticketed == false && (error as? CloudProblem) == .incomplete
                if paused != nil, (error as? CloudProblem) != .resumeExpired, !uncertain {
                    if !(error is CancellationError), (error as? CloudProblem) != .quota {
                        problem = error.localizedDescription
                    }
                    return
                }
                if paused != nil { paused = nil; resetConsent() }
                draft = input.q
                attachments = input.attachments
                if !(error is CancellationError) { problem = error.localizedDescription }
            }
        }
    }
}
