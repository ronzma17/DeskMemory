import SwiftUI
import UniformTypeIdentifiers

struct ChatTranscript: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var cloud: ChatCloud
    let thread: ChatThread?
    @ObservedObject var session: ChatSession
    @ObservedObject var voice: ChatVoice
    @Binding var finding: Bool
    let showAccount: () -> Void
    @State private var query = ""
    @State private var hits = [String]()
    @State private var match = 0
    @State private var nearBottom = true
    @FocusState private var searching: Bool
    private let bottom = "chat-end"
    private struct FindKey: Equatable {
        let text: String
        let ids: [String]
    }
    private var term: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var selectedHit: String? {
        finding && hits.indices.contains(match) ? hits[match] : nil
    }

    var body: some View {
        ScrollViewReader { proxy in
            VStack(spacing: 0) {
                if finding { findBar }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 20) {
                        if let thread {
                            if thread.truncated {
                                Label(wording("Only the synced portion is available.", "仅显示已同步的对话内容。"),
                                      systemImage: "text.append")
                                    .font(.footnote).foregroundStyle(Paper.muted)
                            }
                            ForEach(thread.turns) { turn in
                                ChatMessage(turn: turn, voice: voice,
                                            highlight: turn.id == selectedHit ? term : "")
                                    .id(turn.id)
                            }
                        } else if session.sending == nil {
                            welcome
                        }
                        if let pending = session.sending {
                            SentMessage(turn: pending, highlight: "")
                            HStack(spacing: 9) {
                                PixelBrain(side: 24)
                                SyncActivity(title: session.onPhone ? wording("Looking through your records", "正在翻找记忆")
                                                                  : wording("Waiting for a reply", "正在等候回答"))
                                    .font(.subheadline)
                            }
                        }
                        Color.clear.frame(height: 1).id(bottom)
                            .onAppear { nearBottom = true }
                            .onDisappear { nearBottom = false }
                    }
                    .padding(.horizontal, 16).padding(.top, 16)
                }
                .contentShape(Rectangle())
                .scrollDismissesKeyboard(.interactively)
                .overlay(alignment: .bottomTrailing) {
                    if !nearBottom && thread != nil {
                        Button {
                            withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(bottom, anchor: .bottom) }
                        } label: {
                            Image(systemName: "arrow.down").font(.headline)
                                .frame(width: 44, height: 44).outlined(radius: 22)
                        }
                        .accessibilityIdentifier("chat.latest")
                        .accessibilityLabel(wording("Scroll to latest", "回到最新消息"))
                        .padding(12)
                    }
                }
                .onAppear {
                    if thread != nil { proxy.scrollTo(bottom, anchor: .bottom) }
                }
                .onChange(of: session.position) { _, _ in
                    // Anchor on the top of a long new reply rather than skipping it.
                    if session.sending == nil, let id = thread?.turns.last?.id {
                        proxy.scrollTo(id, anchor: .top)
                    } else { proxy.scrollTo(bottom, anchor: .bottom) }
                }
                .onChange(of: selectedHit) { _, target in
                    if let target { proxy.scrollTo(target, anchor: .top) }
                }
            }
        }
        .onChange(of: finding) { _, enabled in
            searching = enabled
            if !enabled { query = ""; hits = []; match = 0 }
        }
        .task(id: FindKey(text: term, ids: finding ? (thread?.turns.map(\.id) ?? []) : [])) {
            let text = term
            guard !text.isEmpty else { hits = []; match = 0; return }
            try? await Task.sleep(for: .milliseconds(150))
            guard !Task.isCancelled else { return }
            let turns = thread?.turns ?? []
            let identifiers = await Task.detached(priority: .userInitiated) {
                turns.filter { $0.matches(text) }.map(\.id)
            }.value
            if !Task.isCancelled { hits = identifiers; match = 0 }
        }
    }

    private var findBar: some View {
        HStack(spacing: 2) {
            TextField(wording("Find in chat", "在聊天中查找"), text: $query)
                .focused($searching).autocorrectionDisabled().submitLabel(.search)
                .accessibilityIdentifier("chat.find")
                .onSubmit { advance(1) }
            if !query.isEmpty {
                Text(hits.isEmpty ? "0" : "\(match + 1)/\(hits.count)")
                    .font(.caption.monospacedDigit()).foregroundStyle(Paper.muted)
            }
            Button { advance(-1) } label: { Image(systemName: "chevron.up").frame(width: 42, height: 44) }
                .disabled(hits.isEmpty).accessibilityLabel(wording("Previous match", "上一个匹配"))
            Button { advance(1) } label: { Image(systemName: "chevron.down").frame(width: 42, height: 44) }
                .disabled(hits.isEmpty).accessibilityLabel(wording("Next match", "下一个匹配"))
            Button { finding = false } label: { Image(systemName: "xmark").frame(width: 42, height: 44) }
                .accessibilityLabel(wording("Close search", "关闭查找"))
        }
        .padding(.leading, 16).padding(.trailing, 5)
        .background(Paper.panel)
    }

    private func advance(_ delta: Int) {
        if !hits.isEmpty { match = (match + hits.count + delta) % hits.count }
    }

    private var welcome: some View {
        VStack(spacing: 14) {
            PixelBrain(side: 54).padding(.top, 16)
            Text(wording("What’s on your mind?", "想聊点什么？")).font(.title3.bold())
            if connection.isDemo {
                Text(wording("Sample answers", "演示回答")).font(.caption).foregroundStyle(Paper.muted)
            } else if session.onPhone && !OnDeviceAnswer.available {
                if cloud.signedIn && !cloud.models.isEmpty {
                    Button(wording("Use cloud AI", "切换至云端 AI")) { session.model = "auto" }
                        .font(.subheadline.bold()).frame(minHeight: 44)
                } else if cloud.signedIn {
                    if cloud.loading {
                        ProgressView()
                    } else if cloud.me.isEmpty || cloud.issue != nil {
                        Button(wording("Refresh models", "刷新模型")) {
                            Task { await cloud.refresh(); session.problem = cloud.issue }
                        }.frame(minHeight: 44)
                    } else {
                        Text(wording("No cloud models on this plan", "当前套餐暂无云端模型"))
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                } else {
                    Button(wording("Offline search · Sign in for AI", "当前为离线检索，登录使用 AI"), action: showAccount)
                        .font(.footnote.weight(.medium)).frame(minHeight: 44)
                }
            }
            VStack(spacing: 10) {
                ForEach([wording("What did I work on today?", "我今天做了什么？"),
                         wording("Which documents did I open yesterday?", "我昨天打开了哪些文件？")], id: \.self) { sample in
                    Button { session.draft = sample } label: {
                        HStack(spacing: 10) {
                            Image(systemName: "clock.arrow.circlepath").foregroundStyle(Paper.accent)
                            Text(sample).font(.subheadline.weight(.medium)).multilineTextAlignment(.leading)
                            Spacer(minLength: 0)
                            Image(systemName: "arrow.up.left").font(.footnote).foregroundStyle(Paper.muted)
                        }
                        .padding(.horizontal, 14).padding(.vertical, 12).frame(minHeight: 48)
                        .outlined(depth: 1.5)
                    }
                    .buttonStyle(.plain).accessibilityLabel(sample)
                }
            }
            .padding(.top, 6)
            if !connection.isDemo && !session.onPhone && !session.includeRecords {
                Button(wording("Include matching records", "附带相关记录"), systemImage: "books.vertical") {
                    session.includeRecords = true
                }.font(.subheadline).frame(minHeight: 44)
            }
        }.frame(maxWidth: .infinity)
    }
}

private struct ChatMessage: View {
    let turn: ChatTurn
    @ObservedObject var voice: ChatVoice
    let highlight: String
    @State private var copied = false
    private var speaking: Bool { voice.speakingID == turn.id }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            SentMessage(turn: turn, highlight: highlight)
            if !turn.answer.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 6) {
                        PixelBrain(side: 20)
                        Text(turn.model.isEmpty ? "DeskMemory" : turn.model)
                            .font(.caption.weight(.semibold)).foregroundStyle(Paper.muted)
                    }
                    ChatText(value: turn.answer, highlight: highlight)
                        .lineSpacing(3).frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                    HStack(spacing: 0) {
                        copyButton
                        speakButton
                        ShareLink(item: turn.answer) {
                            Image(systemName: "square.and.arrow.up").frame(width: 44, height: 44).contentShape(Rectangle())
                        }
                        .accessibilityLabel(wording("Share answer", "分享回答"))
                    }
                    .font(.subheadline).foregroundStyle(Paper.muted).buttonStyle(.plain).padding(.leading, -10)
                }
                .contextMenu {
                    Button(wording("Copy", "复制"), systemImage: "doc.on.doc", action: copy)
                    Button(speaking ? wording("Stop", "停止") : wording("Read aloud", "朗读"),
                           systemImage: "speaker.wave.2", action: speak)
                    ShareLink(item: turn.answer) { Label(wording("Share", "分享"), systemImage: "square.and.arrow.up") }
                }
            }
            if !turn.sources.isEmpty {
                Text(wording("Sources", "来源")).font(.subheadline.bold())
                ForEach(turn.sources, id: \.rowID) { RecordLink(record: $0) }
            }
        }
        .task(id: copied) {
            if copied {
                try? await Task.sleep(for: .seconds(2))
                if !Task.isCancelled { copied = false }
            }
        }
    }

    private var copyButton: some View {
        Button(action: copy) {
            Image(systemName: copied ? "checkmark" : "doc.on.doc").frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(copied ? wording("Copied", "已复制") : wording("Copy answer", "复制回答"))
        .accessibilityIdentifier("chat.copy")
    }

    private func copy() {
        copyOnPhone(turn.answer, type: .utf8PlainText)
        copied = true
    }

    private var speakButton: some View {
        Button(action: speak) {
            Image(systemName: speaking ? "stop.circle.fill" : "speaker.wave.2")
                .foregroundStyle(speaking ? Paper.accent : Paper.muted)
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(speaking ? wording("Stop reading", "停止朗读") : wording("Read aloud", "朗读"))
        .accessibilityIdentifier("chat.play")
    }

    private func speak() { voice.toggleSpeech(id: turn.id, text: turn.answer) }
}

private struct SentMessage: View {
    let turn: ChatTurn
    let highlight: String
    var body: some View {
        VStack(alignment: .trailing, spacing: 6) {
            ForEach(turn.attachments) { file in
                ChatAttachmentLabel(file: file).padding(7).outlined(depth: 1)
            }
            if !turn.q.isEmpty {
                ChatText(value: turn.q, highlight: highlight).textSelection(.enabled)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .background(Paper.accent.opacity(0.12), in: RoundedRectangle(cornerRadius: 15))
                    .contextMenu {
                        Button(wording("Copy", "复制"), systemImage: "doc.on.doc") {
                            copyOnPhone(turn.q, type: .utf8PlainText)
                        }
                        ShareLink(item: turn.q) { Label(wording("Share", "分享"), systemImage: "square.and.arrow.up") }
                    }
            }
        }
        .padding(.leading, 34)
        .frame(maxWidth: .infinity, alignment: .trailing)
    }
}

private struct ChatText: View {
    let value: String
    let highlight: String
    var body: some View {
        if !highlight.isEmpty,
           let hit = value.range(of: highlight, options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive]) {
            let first = Text(verbatim: String(value[..<hit.lowerBound]))
            let mark = Text(verbatim: String(value[hit])).bold().foregroundColor(Paper.accent)
            let last = Text(verbatim: String(value[hit.upperBound...]))
            first + mark + last
        } else {
            Text(verbatim: value)
        }
    }
}
