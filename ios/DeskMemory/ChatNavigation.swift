import SwiftUI
import UniformTypeIdentifiers

// Conversations are independent of the desktop's read-only archive. This screen
// only holds a selection and drafts. Persisted turns are resolved by ChatStore.
struct SearchAndAsk: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var cloud: ChatCloud
    @EnvironmentObject private var store: ChatStore
    @StateObject private var session = ChatSession()
    @State private var asking = false
    @State private var history = false
    @State private var query = ""
    @State private var submitted = ""

    var body: some View {
        Group {
            if asking {
                ChatRoom(session: session, showHistory: { history = true })
            } else {
                VStack(spacing: 0) {
                    SearchField(text: $query) {
                        submitted = query.trimmingCharacters(in: .whitespacesAndNewlines)
                    }.padding(.horizontal, 18).padding(.top, 10).padding(.bottom, 4)
                    RecordFeed(kind: "all", query: submitted, day: "").id(submitted)
                }
            }
        }
        .deskPage()
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                Button { history = true } label: {
                    Image(systemName: "bubble.left.and.bubble.right")
                }
                .accessibilityLabel(wording("Chat history", "聊天记录"))
                .accessibilityIdentifier("chat.history")
                .disabled(!session.canSwitch)
            }
            ToolbarItem(placement: .principal) {
                HStack(spacing: 2) {
                    segment(false, wording("Search", "搜索"))
                    segment(true, wording("Ask AI", "问 AI"))
                }
                .padding(3)
                .background(Paper.line.opacity(0.52), in: RoundedRectangle(cornerRadius: 10))
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    session.open(nil)
                    asking = true
                } label: { Image(systemName: "square.and.pencil") }
                    .accessibilityLabel(wording("New chat", "新建聊天"))
                    .accessibilityIdentifier("chat.new")
                    .disabled(!session.canSwitch)
            }
        }
        .sheet(isPresented: $history) {
            ChatPicker { id in
                session.open(id)
                asking = true
                history = false
            }
        }
        .onChange(of: cloud.email) { _, _ in
            if !session.onPhone { session.stop(); session.model = "local" }
        }
        .onChange(of: store.threads.map(\.id)) { _, ids in
            if let selected = session.selected, !ids.contains(selected), !session.waitingToSave {
                session.removed(selected)
            }
        }
        .onChange(of: connection.modeID) { _, _ in session.reset() }
    }

    private func segment(_ ask: Bool, _ label: String) -> some View {
        Button { asking = ask } label: {
            Text(label)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(asking == ask ? Paper.ink : Paper.muted)
                .lineLimit(1).minimumScaleFactor(0.78)
                .frame(minWidth: 72, minHeight: 34)
                .background {
                    if asking == ask {
                        RoundedRectangle(cornerRadius: 8).fill(Paper.panel)
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Paper.edge, lineWidth: 1.3))
                    }
                }
                .contentShape(Rectangle().inset(by: -4))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(ask ? "mode.ask" : "mode.search")
        .accessibilityAddTraits(asking == ask ? .isSelected : [])
    }
}

struct ChatDestination: View {
    @StateObject private var session: ChatSession
    @State private var history = false

    init(id: String) { _session = StateObject(wrappedValue: ChatSession(id: id)) }

    var body: some View {
        ChatRoom(session: session, showHistory: { history = true })
            .deskPage()
            .toolbar {
                ToolbarItem(placement: .principal) { Text(wording("Ask AI", "问 AI")).font(.headline) }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { session.open(nil) } label: { Image(systemName: "square.and.pencil") }
                        .accessibilityLabel(wording("New chat", "新建聊天"))
                        .accessibilityIdentifier("chat.new")
                        .disabled(!session.canSwitch)
                }
            }
            .sheet(isPresented: $history) {
                ChatPicker { id in session.open(id); history = false }
            }
    }
}

private struct ChatPicker: View {
    @Environment(\.dismiss) private var dismiss
    let choose: (String?) -> Void
    var body: some View {
        NavigationStack {
            ChatList(choose: choose)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button(wording("Close", "关闭")) { dismiss() }
                    }
                    ToolbarItem(placement: .primaryAction) {
                        Button { choose(nil) } label: { Image(systemName: "square.and.pencil") }
                            .accessibilityLabel(wording("New chat", "新建聊天"))
                            .accessibilityIdentifier("history.new")
                    }
                }
        }
        .presentationDragIndicator(.visible)
    }
}

struct ChatList: View {
    @EnvironmentObject private var store: ChatStore
    @State private var search = ""
    @State private var removing: ChatThread?
    @State private var failure: String?
    var choose: ((String?) -> Void)? = nil

    @State private var filtered: Set<String>?
    private struct FilterKey: Equatable {
        let query: String
        let dates: [TimeInterval]
    }

    var body: some View {
        List {
            let rows = filtered.map { ids in store.threads.filter { ids.contains($0.id) } } ?? store.threads
            if rows.isEmpty {
                DeskNotice(symbol: "bubble.left.and.bubble.right",
                           title: search.isEmpty ? wording("No chats yet", "还没有聊天") : wording("No matches", "没有匹配结果"))
                    .listRowSeparator(.hidden).listRowBackground(Color.clear)
            } else {
                group(rows.filter(\.pinned), title: wording("Pinned", "置顶"))
                group(rows.filter { !$0.pinned }, title: wording("Chats", "聊天"))
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always),
                    prompt: wording("Search chats", "搜索聊天"))
        .scrollDismissesKeyboard(.interactively)
        .task(id: FilterKey(query: search, dates: store.threads.map(\.updated))) {
            if search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                filtered = nil
                return
            }
            do { try await Task.sleep(for: .milliseconds(130)) } catch { return }
            let results = await store.search(search)
            if !Task.isCancelled { filtered = Set(results.map(\.id)) }
        }
        .deskPage()
        .navigationTitle(wording("Chat history", "聊天记录"))
        .confirmChatDeletion($removing) { item in
            perform { try await store.delete(item) }
        }
        .alert(wording("Couldn’t save", "保存失败"), isPresented: Binding(
            get: { failure != nil }, set: { if !$0 { failure = nil } })) {
            Button(wording("OK", "知道了")) { failure = nil }
        } message: { Text(failure ?? "") }
    }

    @ViewBuilder private func group(_ items: [ChatThread], title: String) -> some View {
        if !items.isEmpty {
            Section(title) {
                ForEach(items) { chat in
                    row(chat)
                        .listRowBackground(Paper.panel)
                        .accessibilityIdentifier("record.chat")
                        .swipeActions(edge: .leading, allowsFullSwipe: false) { pin(chat).tint(Paper.accent) }
                        .swipeActions(edge: .trailing, allowsFullSwipe: false) { remove(chat) }
                        .contextMenu {
                            pin(chat)
                            Button(wording("Copy title", "复制标题"), systemImage: "doc.on.doc") {
                                copyOnPhone(chat.title, type: .utf8PlainText)
                            }
                            ShareLink(item: chat.transcript) {
                                Label(wording("Share", "分享"), systemImage: "square.and.arrow.up")
                            }
                            Divider()
                            remove(chat)
                        }
                }
            }
        }
    }

    @ViewBuilder private func row(_ chat: ChatThread) -> some View {
        if let choose {
            Button { choose(chat.id) } label: { label(chat) }.buttonStyle(.plain)
        } else {
            NavigationLink { ChatDestination(id: chat.id) } label: { label(chat) }
        }
    }

    private func label(_ chat: ChatThread) -> some View {
        HStack(spacing: 12) {
            Image(systemName: chat.pinned ? "pin.fill" : "bubble.left")
                .foregroundStyle(Paper.accent).frame(width: 21)
            VStack(alignment: .leading, spacing: 5) {
                Text(chat.title).font(.headline).lineLimit(1)
                HStack(spacing: 5) {
                    if chat.desktop { Image(systemName: "desktopcomputer").accessibilityLabel(wording("Computer", "电脑")) }
                    Text(String((chat.turns.last?.answer ?? "").prefix(140))).lineLimit(1)
                    Spacer(minLength: 3)
                    Text(Date(timeIntervalSince1970: chat.updated), format: .dateTime.month().day())
                }
                .font(.caption).foregroundStyle(Paper.muted)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .multilineTextAlignment(.leading)
        .padding(.vertical, 6).contentShape(Rectangle())
    }
    private func pin(_ chat: ChatThread) -> some View {
        Button(chat.pinned ? wording("Unpin", "取消置顶") : wording("Pin", "置顶"),
               systemImage: chat.pinned ? "pin.slash" : "pin") {
            perform { try await store.togglePin(chat) }
        }
    }
    private func remove(_ chat: ChatThread) -> some View {
        Button(role: .destructive) { removing = chat } label: {
            Label(wording("Delete", "删除"), systemImage: "trash")
        }
    }
    private func perform(_ action: @escaping @MainActor () async throws -> Void) {
        Task { @MainActor in
            do { try await action() }
            catch { failure = error.localizedDescription }
        }
    }
}

extension View {
    func confirmChatDeletion(_ selection: Binding<ChatThread?>, action: @escaping (ChatThread) -> Void) -> some View {
        alert(wording("Delete from iPhone?", "从 iPhone 删除？"),
              isPresented: Binding(get: { selection.wrappedValue != nil },
                                   set: { if !$0 { selection.wrappedValue = nil } }),
              presenting: selection.wrappedValue) { item in
            Button(wording("Delete", "删除"), role: .destructive) { action(item) }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: { item in
            Text(item.desktop
                 ? wording("Hide this chat on your phone and delete your local replies. The computer keeps the original.",
                           "手机将隐藏此聊天并删除本机续聊内容，电脑原记录保留。")
                 : wording("This chat will be permanently removed from this phone.", "将永久删除手机上的这段聊天。"))
        }
    }
}
