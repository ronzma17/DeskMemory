import SwiftUI
import UniformTypeIdentifiers

private enum Category: String {
    case timeline, favorite, chat, todo, clip, screen, file, web
    var label: String {
        switch self {
        case .timeline: return wording("Timeline", "时间线")
        case .favorite: return wording("Favorites", "收藏")
        case .chat: return wording("Chats", "聊天记录")
        case .todo: return wording("To-dos", "待办")
        case .clip: return wording("Clipboard", "剪贴板")
        case .screen: return wording("Screenshots", "截图")
        case .file: return wording("Files", "文件")
        case .web: return wording("Browsing history", "浏览记录")
        }
    }
    var icon: String {
        switch self {
        case .timeline: return "clock"
        case .favorite: return "star"
        case .chat: return "bubble.left.and.bubble.right"
        case .todo: return "checklist"
        case .clip: return "doc.on.clipboard"
        case .screen: return "photo.on.rectangle"
        case .file: return "folder"
        case .web: return "globe"
        }
    }
}

struct Library: View {
    let today: String
    private static let groups: [[Category]] = [
        [.favorite, .todo],
        [.timeline, .web],
        [.file, .screen, .clip]
    ]

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                ForEach(Self.groups, id: \.self) { group in
                    VStack(spacing: 0) {
                        ForEach(group, id: \.self) { category in
                            if category != group.first { Divider().padding(.leading, 58) }
                            NavigationLink {
                                if category == .timeline {
                                    Timeline(today: today)
                                } else {
                                    CollectionView(category: category)
                                }
                            } label: {
                                HStack(spacing: 14) {
                                    Image(systemName: category.icon).frame(width: 28)
                                        .foregroundStyle(Paper.accent).accessibilityHidden(true)
                                    Text(category.label).font(.headline)
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                        .font(.footnote.bold()).foregroundStyle(Paper.muted)
                                        .accessibilityHidden(true)
                                }
                                .padding(16).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("library.\(category.rawValue)")
                        }
                    }.outlined()
                }
            }
            .padding(18)
        }.deskPage().navigationTitle(wording("Library", "记录库"))
    }
}

private struct CollectionView: View {
    let category: Category
    @State private var query = ""
    @State private var submitted = ""
    var body: some View {
        VStack(spacing: 0) {
            SearchField(text: $query) {
                submitted = query.trimmingCharacters(in: .whitespacesAndNewlines)
            }.padding(.horizontal, 18).padding(.vertical, 8)
            RecordFeed(kind: category.rawValue, query: submitted, day: "").id(submitted)
        }.deskPage().navigationTitle(category.label)
    }
}

struct Timeline: View {
    @State private var date: Date
    private static var dayFormat: DateFormatter {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }

    init(today: String) {
        _date = State(initialValue: Self.dayFormat.date(from: today) ?? Date())
    }
    var body: some View {
        let day = Self.dayFormat.string(from: date)
        VStack(spacing: 0) {
            HStack {
                shift(-1)
                Spacer()
                DatePicker(wording("Date", "日期"), selection: $date, displayedComponents: [.date])
                    .labelsHidden().datePickerStyle(.compact)
                Spacer()
                shift(1)
            }
            .padding(.horizontal, 8).padding(.vertical, 3)
            .outlined()
            .padding(.horizontal, 18).padding(.top, 10)
            RecordFeed(kind: "timeline", query: "", day: day).id(day)
        }.deskPage().navigationTitle(wording("Timeline", "时间线"))
    }
    private func shift(_ days: Int) -> some View {
        Button {
            date = Calendar.current.date(byAdding: .day, value: days, to: date) ?? date
        } label: {
            Image(systemName: days < 0 ? "chevron.left" : "chevron.right")
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(days < 0 ? wording("Previous day", "前一天") : wording("Next day", "后一天"))
    }
}

struct RecordFeed: View {
    @EnvironmentObject private var chats: ChatStore
    private var visibleRecords: [Record] {
        records.filter { $0.kind != "chat" || !chats.isDeleted($0) }
    }
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    let kind: String
    let query: String
    let day: String
    @State private var records: [Record] = []
    @State private var cursor = ""
    @State private var loading = false
    @State private var loadID = UUID()
    @State private var errorText: String?
    @State private var refreshID = UUID()
    @State private var visible = false
    @State private var failedPage = false
    @State private var hasMorePages = false
    @State private var todoDraft: TodoDraft?
    @State private var todoFailure: String?

    private var includesTodos: Bool { kind == "todo" || kind == "all" }

    private var heading: String {
        if !query.isEmpty { return wording("Results", "搜索结果") }
        if kind == "chat" { return wording("All chats", "全部聊天") }
        if kind == "favorite" { return wording("Saved on computer", "电脑端收藏") }
        if kind == "file" { return wording("File history", "文件记录") }
        if kind == "timeline" {
            return wording("iPhone local time", "按手机时间显示")
        }
        return wording("Recent", "最近记录")
    }
    private var emptyMessage: String {
        if !query.isEmpty { return wording("Try another keyword.", "换个关键词试试。") }
        if kind == "todo" && connection.canEditTodos {
            return wording("Tap + to add a to-do.", "点右上角的 + 添加待办。")
        }
        if kind == "favorite" { return wording("Star a record on your computer to see it here.", "在电脑上收藏记录，同步后即可在这里查看。") }
        if kind == "clip" {
            return wording("Check that clipboard history is enabled on your computer.",
                           "请检查电脑端是否已开启剪贴板记录。")
        }
        if kind == "timeline" { return wording("Try another date.", "选择其他日期试试。") }
        if connection.isCloud {
            return wording("New records will appear automatically after sync.", "下一次同步后会自动显示新记录。")
        }
        return wording("No saved records here.", "本机还没有这类记录。")
    }
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                if kind == "todo" {
                    TodoSyncStatus()
                } else {
                    feedHeading
                    if kind == "all" && connection.todoPendingCount > 0 { TodoSyncStatus() }
                }
                if let errorText {
                    DeskNotice(symbol: "exclamationmark.triangle", title: wording("Couldn’t load records", "无法加载记录"),
                               message: errorText) {
                        Task { await load(more: failedPage) }
                    }.outlined()
                } else if !loading && visibleRecords.isEmpty {
                    DeskNotice(symbol: "tray", title: wording("No records found", "没有找到记录"), message: emptyMessage)
                }
                ForEach(visibleRecords, id: \.rowID) { record in
                    if record.kind == "todo", connection.canEditTodos,
                       let current = connection.currentTodo(record), current.notes != nil {
                        TodoRow(record: current, edit: { todoDraft = TodoDraft(current) },
                                toggle: { toggleTodo(current) })
                    } else {
                        RecordLink(record: record, timeline: kind == "timeline",
                                   preview: ["screen", "timeline", "clip", "favorite"].contains(kind))
                    }
                }
                pagination
            }
            .padding(18)
        }
        .toolbar {
            if kind == "todo" && connection.canEditTodos {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { todoDraft = TodoDraft() } label: {
                        Label(wording("Add to-do", "添加待办"), systemImage: "plus")
                    }
                    .accessibilityIdentifier("todo.new")
                }
            }
        }
        // Keep the draft outside the row. A Drive refresh can replace or remove
        // the whole list while the user is typing.
        .sheet(item: $todoDraft) { item in
            TodoEditor(item: item)
        }
        .todoSaveError($todoFailure)
        .scrollDismissesKeyboard(.interactively)
        .refreshable {
            let previous = connection.snapshotDate
            let revision = connection.todoRevision
            if includesTodos { await connection.refreshTodos() }
            if connection.isSnapshot && (kind != "todo" || !connection.canEditTodos) {
                await connection.refreshSnapshot()
            }
            // Changes above already schedule a reload with the current search.
            if previous == connection.snapshotDate && (revision == connection.todoRevision || !includesTodos) {
                await load()
            }
        }
        .task(id: refreshID) {
            // Retain the current page when navigating back from a detail view.
            if !hasMorePages { await load() }
        }
        .onAppear {
            visible = true
            if kind == "todo" { connection.setTodosVisible(true) }
        }
        .onDisappear {
            visible = false
            if kind == "todo" { connection.setTodosVisible(false) }
        }
        .onChange(of: phase) { _, newPhase in
            if visible && newPhase == .active {
                hasMorePages = false
                refreshID = UUID()
            }
        }
        .onChange(of: connection.snapshotDate) { _, _ in
            clearRecords()
            if visible { refreshID = UUID() }
        }
        .onChange(of: connection.todoRevision) { _, _ in
            guard includesTodos else { return }
            hasMorePages = false
            if visible { refreshID = UUID() }
        }
    }

    @MainActor private func toggleTodo(_ item: Record) {
        var changed = TodoDraft(item)
        changed.done.toggle()
        do { try changed.save(in: connection) }
        catch { todoFailure = error.localizedDescription }
    }

    private var feedHeading: some View {
        HStack {
            Text(heading).font(.subheadline.bold())
            Spacer()
            if loading { ProgressView().controlSize(.small) }
            else if connection.snapshotRefreshing {
                SyncActivity(title: wording("Syncing", "正在同步")).font(.caption)
            }
        }
    }

    @ViewBuilder private var pagination: some View {
        if !cursor.isEmpty && errorText == nil {
            Button {
                Task { await load(more: true) }
            } label: {
                if loading { ProgressView() }
                else { Text(wording("Load more", "加载更多")) }
            }
            .buttonStyle(DeskButton()).disabled(loading)
            .accessibilityIdentifier("records.more")
            .task(id: cursor) {
                // Advance the chat list only when its footer is on screen.
                if kind == "chat" && !loading { await load(more: true) }
            }
        }
    }

    private func clearRecords() {
        loadID = UUID()
        loading = false
        records = []
        cursor = ""
        errorText = nil
        hasMorePages = false
    }

    @MainActor private func load(more: Bool = false) async {
        guard !loading || !more else { return }
        guard query.unicodeScalars.count <= 256 else {
            errorText = wording("Use up to 256 characters for a search.", "搜索词不能超过 256 个字符。")
            return
        }
        let id = UUID()
        loadID = id
        loading = true
        errorText = nil
        defer { if loadID == id { loading = false } }
        do {
            // A checkbox change on page two must not throw the user back to page one.
            let keepCount = includesTodos && !more ? records.count : 0
            var next = more ? cursor : ""
            var keys: Set<String> = more ? Set(records.map(\.rowID)) : []
            var rows: [Record] = []
            repeat {
                let page = try await connection.list(kind: kind, q: query, day: day, cursor: next)
                try Task.checkCancellation()
                guard loadID == id else { return }
                rows += page.items.filter { keys.insert($0.rowID).inserted }
                next = page.next
            } while rows.count < keepCount && !next.isEmpty
            records = more ? records + rows : rows
            hasMorePages = more
            cursor = next
        } catch is CancellationError {
            // A new snapshot or to-do revision has already invalidated this page.
        } catch {
            if loadID == id && !Task.isCancelled {
                if !more { records = []; cursor = "" }
                failedPage = more
                errorText = error.localizedDescription
            }
        }
    }
}

private struct TodoSyncStatus: View {
    @EnvironmentObject private var connection: Connection

    var body: some View {
        let pending = connection.todoPendingCount
        VStack(alignment: .leading, spacing: 6) {
            if connection.isDemo {
                Label(wording("Sample to-dos", "示例待办"), systemImage: "checklist")
            } else if pending > 0 {
                Label(wording("Saved on iPhone · \(pending) pending",
                              "已保存到 iPhone · \(pending) 项待同步"), systemImage: "arrow.up.circle")
            } else if connection.todoSyncing {
                SyncActivity(title: wording("Syncing to-dos", "正在同步待办"))
            } else if !connection.canEditTodos {
                Label(wording("Read-only · Open the latest DeskMemory on your computer with Google Drive connected.",
                              "当前只读。请在电脑打开最新版 DeskMemory，并连接 Google Drive。"),
                      systemImage: "info.circle")
            } else if connection.todoProblem == nil {
                Label(wording("Two-way sync via Google Drive", "通过 Google Drive 双向同步"),
                      systemImage: "arrow.triangle.2.circlepath")
            }
            if let problem = connection.todoProblem {
                HStack {
                    Text(problem).foregroundStyle(Paper.error)
                    Spacer()
                    Button(wording("Retry", "重试")) { Task { await connection.refreshTodos() } }
                        .frame(minHeight: 44).disabled(connection.todoSyncing)
                }
            }
        }
        .font(.footnote).foregroundStyle(Paper.muted)
        .accessibilityIdentifier("todo.sync")
    }
}

private struct TodoRow: View {
    let record: Record
    let edit: () -> Void
    let toggle: () -> Void

    var body: some View {
        let done = record.done == true
        HStack(alignment: .top, spacing: 6) {
            Button(action: toggle) {
                Image(systemName: done ? "checkmark.circle.fill" : "circle")
                    .font(.title2).foregroundStyle(done ? Paper.success : Paper.accent)
                    .frame(width: 44, height: 44).contentShape(Rectangle())
            }
            .accessibilityLabel(done ? wording("Mark incomplete", "标为未完成") : wording("Mark complete", "标为已完成"))
            .accessibilityValue(record.title)
            .accessibilityIdentifier("todo.toggle")
            Button(action: edit) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(record.title).font(.headline).lineLimit(2).strikethrough(done)
                        .foregroundStyle(done ? Paper.muted : Paper.ink)
                    if !record.text.isEmpty {
                        Text(record.text).font(.subheadline).lineLimit(2).foregroundStyle(Paper.muted)
                    }
                    if !record.app.isEmpty {
                        Label(record.app, systemImage: "list.bullet").lineLimit(1)
                            .font(.caption).foregroundStyle(Paper.accent)
                    }
                }
                .multilineTextAlignment(.leading)
                .padding(.vertical, 10).padding(.trailing, 10)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
            }
            .accessibilityHint(wording("Edit to-do", "编辑待办"))
            .accessibilityIdentifier("record.todo")
            .modifier(RecordActions(record: record))
        }
        .padding(6).buttonStyle(.plain).outlined()
    }
}

// Keep the desktop's formatted details separate from the actual notes field.
// An older read-only copy may contain dates, tags and subtasks in Record.text.
private struct TodoDraft: Identifiable {
    let id = UUID()
    let original: Record?
    var title: String
    var notes: String
    var done: Bool

    init(_ original: Record? = nil) {
        self.original = original
        title = original?.title ?? ""
        notes = original?.notes ?? ""
        done = original?.done ?? false
    }

    var dirty: Bool {
        title != (original?.title ?? "") || notes != (original?.notes ?? "") || done != (original?.done ?? false)
    }
    var valid: Bool {
        !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            title.unicodeScalars.count <= 300 && notes.unicodeScalars.count <= 2_000
    }

    // TodoState appends notes to the searchable text. Show the remaining
    // desktop details once, without duplicating the editable notes below.
    var details: String {
        guard let original else { return "" }
        guard let notes = original.notes, !notes.isEmpty else { return original.text }
        if original.text == notes { return "" }
        let suffix = "\n" + notes
        return original.text.hasSuffix(suffix) ? String(original.text.dropLast(suffix.count)) : original.text
    }

    @MainActor func save(in connection: Connection, asNew: Bool = false) throws {
        try connection.saveTodo(asNew ? nil : original, title: title, text: notes, done: done)
    }
}

private extension View {
    func todoSaveError(_ failure: Binding<String?>) -> some View {
        alert(wording("Couldn’t save to-do", "待办保存失败"), isPresented: Binding(
            get: { failure.wrappedValue != nil }, set: { if !$0 { failure.wrappedValue = nil } })) {
            Button(wording("OK", "知道了"), role: .cancel) {}
        } message: { Text(failure.wrappedValue ?? "") }
    }
}

private struct TodoEditor: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.dismiss) private var dismiss
    @State private var draft: TodoDraft
    @State private var failure: String?
    @State private var deleting = false
    @State private var discarding = false
    @FocusState private var titleFocused: Bool

    init(item: TodoDraft) {
        _draft = State(initialValue: item)
    }

    private var stale: Bool {
        guard let original = draft.original else { return false }
        return connection.currentTodo(original) != original
    }

    var body: some View {
        NavigationStack {
            Form {
                if stale {
                    Section {
                        Text(wording("Another device changed or removed this to-do. Close to see the latest list or save your edits as a new to-do.",
                                     "其他设备已更改或删除这条待办。关闭可查看最新列表，也可以把编辑内容另存为新待办。"))
                        Button(wording("Save as new to-do", "另存为新待办")) { save(asNew: true) }
                            .disabled(!draft.valid || !connection.canEditTodos)
                    }
                }
                fields
                if let record = draft.original {
                    if !record.app.isEmpty || !draft.details.isEmpty {
                        Section(wording("Computer details", "电脑端详情")) {
                            if !record.app.isEmpty { Label(record.app, systemImage: "list.bullet") }
                            if !draft.details.isEmpty { Text(draft.details).textSelection(.enabled) }
                        }
                        .font(.subheadline).foregroundStyle(Paper.muted)
                    }
                    Section {
                        Button(role: .destructive) { deleting = true } label: {
                            Label(wording("Delete to-do", "删除待办"), systemImage: "trash")
                        }
                        .disabled(stale || !connection.canEditTodos)
                        .accessibilityIdentifier("todo.delete")
                    }
                }
                TodoSyncStatus()
            }
            .scrollDismissesKeyboard(.interactively)
            .scrollContentBackground(.hidden).deskPage()
            .navigationTitle(draft.original == nil ? wording("New to-do", "新建待办") : wording("Edit to-do", "编辑待办"))
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(wording("Cancel", "取消")) {
                        if draft.dirty { discarding = true } else { dismiss() }
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(wording("Save", "保存")) { save() }
                        .disabled(!draft.valid || !draft.dirty || stale || !connection.canEditTodos)
                        .accessibilityIdentifier("todo.save")
                }
            }
            .refreshable { await connection.refreshTodos() }
            .interactiveDismissDisabled(draft.dirty)
            .onAppear {
                connection.setTodosVisible(true)
                if draft.original == nil { titleFocused = true }
            }
            .onDisappear { connection.setTodosVisible(false) }
            .onChange(of: connection.todoRevision) { _, _ in
                if !draft.dirty, let original = draft.original,
                   let latest = connection.currentTodo(original), latest.notes != nil {
                    draft = TodoDraft(latest)
                }
            }
            .todoSaveError($failure)
            .alert(wording("Discard changes?", "放弃本次编辑？"), isPresented: $discarding) {
                Button(wording("Discard", "放弃"), role: .destructive) { dismiss() }
                Button(wording("Keep editing", "继续编辑"), role: .cancel) {}
            }
            .alert(wording("Delete to-do?", "删除待办？"), isPresented: $deleting) {
                Button(wording("Delete", "删除"), role: .destructive) { remove() }
                Button(wording("Cancel", "取消"), role: .cancel) {}
            } message: {
                Text(wording("This also removes it from your computer after sync.", "同步后，电脑端也会删除这条待办。"))
            }
        }
        .privacySensitive()
    }

    private var fields: some View {
        Section {
            TextField(wording("Title", "标题"), text: $draft.title, axis: .vertical)
                .font(.headline).lineLimit(1...5).focused($titleFocused)
                .accessibilityIdentifier("todo.title")
            TextField(wording("Notes (optional)", "备注（可选）"), text: $draft.notes, axis: .vertical)
                .lineLimit(3...10).accessibilityIdentifier("todo.notes")
            Toggle(wording("Completed", "已完成"), isOn: $draft.done)
                .accessibilityIdentifier("todo.done")
        } footer: {
            if draft.title.unicodeScalars.count > 300 || draft.notes.unicodeScalars.count > 2_000 {
                Text(wording("Use up to 300 characters for the title and 2,000 for notes.",
                             "标题最多 300 个字符，备注最多 2,000 个字符。")).foregroundStyle(Paper.error)
            }
        }
    }

    private func save(asNew: Bool = false) {
        // The encrypted queue must be safely written before closing the editor.
        do {
            try draft.save(in: connection, asNew: asNew)
            dismiss()
        } catch { failure = error.localizedDescription }
    }

    private func remove() {
        guard let record = draft.original else { return }
        do {
            try connection.deleteTodo(record)
            dismiss()
        } catch { failure = error.localizedDescription }
    }
}

struct RecordLink: View {
    let record: Record
    var timeline = false
    var preview = false
    private var category: Category? { Category(rawValue: record.kind) }
    private var badge: String {
        if record.kind == "todo" {
            return record.done == true ? wording("Done", "已完成") : wording("Open", "未完成")
        }
        return category?.label ?? record.kind
    }
    private var source: String {
        guard record.kind == "file" else { return record.app == record.title ? "" : record.app }
        let actions = ["created": "创建", "modified": "修改", "moved": "移动", "downloaded": "下载",
                       "uploaded": "上传", "snapshot": "已有文件", "deleted": "删除"]
        return wording(record.app.capitalized, actions[record.app] ?? record.app)
    }
    private var icon: String {
        if record.kind == "todo" { return record.done == true ? "checkmark.circle.fill" : "circle" }
        if record.image { return "photo" }
        return category?.icon ?? "doc"
    }
    var body: some View {
        NavigationLink {
            if record.kind == "chat" {
                ChatDestination(id: record.rowID)
            } else {
                RecordDetail(summary: record)
            }
        } label: {
            HStack(alignment: .top, spacing: 12) {
                if timeline {
                    VStack(spacing: 5) {
                        Text(Date(timeIntervalSince1970: record.ts), style: .time)
                            .font(.caption.bold().monospacedDigit()).fixedSize()
                        Circle().fill(Paper.accent).frame(width: 8, height: 8)
                        Rectangle().fill(Paper.line).frame(width: 1.5, height: 28)
                    }
                }
                VStack(alignment: .leading, spacing: 7) {
                    HStack(spacing: 6) {
                        if record.favorite == true {
                            Image(systemName: "star.fill").foregroundStyle(Paper.accent)
                                .accessibilityLabel(Category.favorite.label)
                        }
                        Label(badge, systemImage: icon).foregroundStyle(Paper.accent)
                        if !source.isEmpty { Text(source).lineLimit(1) }
                        Spacer(minLength: 0)
                        if !timeline && record.ts > 0 {
                            Text(Date(timeIntervalSince1970: record.ts)
                                .formatted(date: .numeric, time: .shortened))
                                .monospacedDigit()
                        }
                    }
                    .font(.caption.weight(.medium)).foregroundStyle(Paper.muted)
                    Text(record.title.isEmpty ? badge : record.title)
                        .font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                    if preview && record.image {
                        RowPreview(record: record)
                    } else if !record.text.isEmpty && record.text != record.title {
                        Text(record.text).font(.subheadline).foregroundStyle(Paper.muted)
                            .lineLimit(2).multilineTextAlignment(.leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14).outlined()
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("record.\(record.kind)")
        .accessibilityHint(wording("Touch and hold for more actions", "长按可查看更多操作"))
        .modifier(RecordActions(record: record))
    }
}

// Build a transcript only for the menu, never for every row while scrolling.
private struct RecordActions: ViewModifier {
    @EnvironmentObject private var connection: Connection
    let record: Record
    @State private var copyID: UUID?
    @State private var failed = false

    private var text: String {
        guard let turns = record.turns, !turns.isEmpty else { return record.text }
        return turns.map { $0.q + "\n" + $0.answer }.joined(separator: "\n\n")
    }

    func body(content: Content) -> some View {
        content
            .contextMenu {
                let body = text
                if !record.title.isEmpty && record.title != body {
                    Button(wording("Copy title", "复制标题"), systemImage: "doc.on.doc") {
                        copy(record.title)
                    }
                }
                if !body.isEmpty {
                    Button(wording("Copy text", "复制文字"), systemImage: "text.alignleft") {
                        copy(body)
                    }
                }
                if record.image {
                    Button(wording("Copy image", "复制图片"), systemImage: "photo") {
                        Task { await copyImage() }
                    }
                }
                if !body.isEmpty || !record.title.isEmpty {
                    ShareLink(item: body.isEmpty ? record.title : body) {
                        Label(wording("Share", "分享"), systemImage: "square.and.arrow.up")
                    }
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if copyID != nil {
                    Label(wording("Copied", "已复制"), systemImage: "checkmark")
                        .font(.caption.bold()).padding(8).outlined().padding(8)
                        .allowsHitTesting(false)
                }
            }
            .task(id: copyID) {
                guard copyID != nil else { return }
                try? await Task.sleep(for: .seconds(1.5))
                if !Task.isCancelled { copyID = nil }
            }
            .alert(wording("Image unavailable", "图片不可用"), isPresented: $failed) {
                Button(wording("Close", "关闭"), role: .cancel) {}
            }
    }

    private func copy(_ value: String) {
        copyOnPhone(value, type: .utf8PlainText)
        copyID = UUID()
    }

    @MainActor private func copyImage() async {
        let mode = connection.modeID
        guard let data = try? await connection.image(record, thumb: false),
              let image = UIImage(data: data), mode == connection.modeID else {
            failed = true
            return
        }
        copyOnPhone(image, type: .image)
        copyID = UUID()
    }
}

// Lazy rows fetch only the small image. Keep the layout stable and release it
// on scroll so a long day never has to keep the whole gallery in memory.
private struct RowPreview: View {
    @EnvironmentObject private var connection: Connection
    let record: Record
    @State private var picture: UIImage?

    var body: some View {
        RoundedRectangle(cornerRadius: 6)
            .fill(Paper.background)
            .aspectRatio(2.05, contentMode: .fit)
            .overlay {
                if let picture {
                    Image(uiImage: picture).resizable().scaledToFit()
                } else {
                    Image(systemName: "photo").foregroundStyle(Paper.muted)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Paper.line, lineWidth: 0.5))
            .accessibilityHidden(true)
            .task(id: connection.snapshotDate) {
                picture = nil
                guard !Task.isCancelled, let data = try? await connection.image(record, thumb: true),
                      let decoded = UIImage(data: data) else { return }
                let ready = await decoded.byPreparingForDisplay() ?? decoded
                if !Task.isCancelled { picture = ready }
            }
            .onDisappear { picture = nil }
    }
}

private struct RecordDetail: View {
    @EnvironmentObject private var connection: Connection
    let summary: Record
    @State private var todoDraft: TodoDraft?

    var body: some View {
        if summary.kind == "todo" {
            // Links from chat evidence can point at an older copy. Only offer
            // editing for the matching full record in the current pairing.
            RecordDetailBody(summary: summary)
                .id(connection.todoRevision)
                .id(connection.snapshotDate)
                .toolbar {
                    if connection.canEditTodos, let current = connection.currentTodo(summary), current.notes != nil {
                        ToolbarItem(placement: .topBarTrailing) {
                            Button(wording("Edit", "编辑")) { todoDraft = TodoDraft(current) }
                        }
                    }
                }
                .sheet(item: $todoDraft) { TodoEditor(item: $0) }
                .onAppear { connection.setTodosVisible(true) }
                .onDisappear { connection.setTodosVisible(false) }
        } else {
            // Discard old detail state, including a zoomed image, on a new export.
            RecordDetailBody(summary: summary).id(connection.snapshotDate)
        }
    }
}

private struct RecordDetailBody: View {
    @EnvironmentObject private var connection: Connection
    let summary: Record
    @State private var detail: Record?
    @State private var failure: String?
    @State private var retry = 0
    @State private var copied = false

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 16) {
                if let failure {
                    DeskNotice(symbol: "exclamationmark.triangle", title: wording("Record unavailable", "记录不可用"),
                               message: failure) { retry += 1 }
                } else if let detail {
                    if !detail.title.isEmpty {
                        Text(detail.title).font(.title3.bold()).textSelection(.enabled)
                    }
                    HStack {
                        if !detail.app.isEmpty { Text(detail.app) }
                        if detail.ts > 0 {
                            Text(Date(timeIntervalSince1970: detail.ts).formatted(date: .abbreviated, time: .standard))
                        }
                    }.font(.caption).foregroundStyle(Paper.muted)
                    if let note = detail.favoriteNote, !note.isEmpty {
                        Label(note, systemImage: "star.fill").textSelection(.enabled)
                    }
                    if detail.chatTruncated == true {
                        Label(wording("Excerpt · Full chat on computer", "仅显示部分对话，完整内容请在电脑查看"),
                              systemImage: "text.append")
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                    if connection.isSnapshot && ["screen", "clip"].contains(detail.kind) {
                        Label(wording("Offline copy · Long records may be shortened. Images are previews.",
                                      "离线副本 · 长记录可能已截短。图片为预览图。"), systemImage: "internaldrive")
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                    if detail.image { RecordImage(record: detail).id(detail.rowID) }
                    if let turns = detail.turns, !turns.isEmpty {
                        ForEach(turns.indices, id: \.self) { index in
                            let turn = turns[index]
                            Text(turn.q).font(.headline)
                                .frame(maxWidth: .infinity, alignment: .trailing).textSelection(.enabled)
                            Text(turn.answer).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(14).outlined()
                        }
                    } else if !detail.text.isEmpty {
                        if detail.kind == "clip" && !detail.image {
                            Button {
                                copyOnPhone(detail.text, type: .utf8PlainText)
                                copied = true
                            } label: {
                                Label(copied ? wording("Copied", "已复制") : wording("Copy text", "复制文字"),
                                      systemImage: copied ? "checkmark" : "doc.on.doc")
                            }.buttonStyle(DeskButton())
                        }
                        Text(detail.text).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading).padding(14).outlined()
                    }
                    if detail.kind == "file" {
                        Label(wording("This is a file event. Share the file from your computer to download it in Transfer.",
                                      "此处仅展示文件记录。在电脑上共享该文件后，可在「秒传」里下载。"),
                              systemImage: "info.circle")
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }.padding(18)
        }
        .deskPage()
        .navigationTitle(Category(rawValue: summary.kind)?.label ?? "")
        .refreshable {
            if summary.kind == "todo" && connection.canEditTodos { await connection.refreshTodos() }
            else if connection.isSnapshot { await connection.refreshSnapshot() }
            detail = nil
            copied = false
            retry += 1
        }
        .task(id: retry) {
            guard detail == nil else { return }
            failure = nil
            do {
                let loaded = try await connection.detail(summary)
                try Task.checkCancellation()
                detail = loaded
            } catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
    }
}

func copyOnPhone(_ item: Any, type: UTType) {
    UIPasteboard.general.setItems([[type.identifier: item]],
                                  options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(300)])
}

private struct RecordImage: View {
    @EnvironmentObject private var connection: Connection
    let record: Record
    @State private var image: UIImage?
    @State private var failure: String?
    @State private var retry = 0
    @State private var zoom = false
    @State private var copied = false
    var body: some View {
        VStack(spacing: 14) {
            if let image {
                Button { zoom = true } label: {
                    Image(uiImage: image).resizable().scaledToFit()
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(alignment: .bottomTrailing) {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .padding(10).foregroundStyle(.white).background(.black.opacity(0.72), in: Circle()).padding(6)
                        }
                }
                .accessibilityLabel(wording("Zoom in", "放大查看"))
                .fullScreenCover(isPresented: $zoom) {
                    ZStack(alignment: .topTrailing) {
                        Color.black.ignoresSafeArea()
                        ZoomImage(image: image)
                        Button { zoom = false } label: {
                            Image(systemName: "xmark.circle.fill").font(.title)
                                .foregroundStyle(.white, .black.opacity(0.7)).frame(width: 48, height: 48)
                        }
                        .accessibilityLabel(wording("Close", "关闭")).padding(8)
                    }
                }
                if record.kind == "clip" {
                    Button {
                        copyOnPhone(image, type: .image)
                        copied = true
                    } label: {
                        Label(copied ? wording("Copied", "已复制") : wording("Copy image", "复制图片"),
                              systemImage: copied ? "checkmark" : "doc.on.doc")
                    }.buttonStyle(DeskButton())
                }
            } else if let failure {
                DeskNotice(symbol: "photo", title: wording("Image unavailable", "图片不可用"),
                           message: failure) { retry += 1 }
            } else {
                ProgressView().frame(maxWidth: .infinity, minHeight: 140)
            }
        }.task(id: retry) {
            guard image == nil else { return }
            failure = nil
            do {
                let data = try await connection.image(record, thumb: false)
                try Task.checkCancellation()
                guard let decoded = UIImage(data: data) else { throw PhoneError("missing") }
                image = await decoded.byPreparingForDisplay() ?? decoded
            } catch {
                if !Task.isCancelled { failure = error.localizedDescription }
            }
        }
    }
}

private struct ZoomImage: UIViewRepresentable {
    let image: UIImage
    func makeUIView(context: Context) -> PhotoScroll {
        let scroll = PhotoScroll()
        scroll.picture.image = image
        scroll.picture.contentMode = .scaleAspectFit
        scroll.addSubview(scroll.picture)
        scroll.delegate = scroll
        scroll.maximumZoomScale = 8
        let gesture = UITapGestureRecognizer(target: scroll, action: #selector(PhotoScroll.toggleZoom(_:)))
        gesture.numberOfTapsRequired = 2
        scroll.addGestureRecognizer(gesture)
        return scroll
    }
    func updateUIView(_ uiView: PhotoScroll, context: Context) {}

    final class PhotoScroll: UIScrollView, UIScrollViewDelegate {
        let picture = UIImageView()
        private var viewport = CGSize.zero
        override func layoutSubviews() {
            super.layoutSubviews()
            if viewport != bounds.size {
                viewport = bounds.size
                setZoomScale(1, animated: false)
                picture.frame = CGRect(origin: .zero, size: viewport)
                contentSize = viewport
            }
        }
        func viewForZooming(in scrollView: UIScrollView) -> UIView? { picture }
        @objc func toggleZoom(_ tap: UITapGestureRecognizer) {
            if zoomScale > 1 {
                setZoomScale(1, animated: true)
            } else {
                let point = tap.location(in: picture)
                let size = CGSize(width: bounds.width / 3, height: bounds.height / 3)
                zoom(to: CGRect(x: point.x - size.width / 2, y: point.y - size.height / 2,
                                width: size.width, height: size.height), animated: true)
            }
        }
    }
}
