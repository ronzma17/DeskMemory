import SwiftUI
import UIKit

// Desktop dates are floating Gregorian days and local wall times. A creation
// timestamp says nothing about the due date. Undated items must stay undated.
enum TodoCalendar {
    static var calendar: Calendar { Calendar(identifier: .gregorian) }

    static func day(_ date: Date) -> String {
        let d = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", d.year ?? 0, d.month ?? 0, d.day ?? 0)
    }

    static func time(_ date: Date) -> String {
        let c = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", c.hour ?? 0, c.minute ?? 0)
    }

    static func date(_ key: String) -> Date? {
        let parts = key.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    }

    static func offset(_ days: Int, from now: Date) -> String {
        day(calendar.date(byAdding: .day, value: days, to: now) ?? now)
    }

    static func label(_ key: String, now: Date) -> String {
        guard let date = date(key) else { return key }
        if !calendar.isDate(date, equalTo: now, toGranularity: .year) {
            return date.formatted(.dateTime.year().month(.abbreviated).day().locale(AppLanguage.current.locale))
        }
        return date.formatted(.dateTime.month(.abbreviated).day().weekday(.abbreviated)
            .locale(AppLanguage.current.locale))
    }
}

enum TodoFilter: CaseIterable {
    case all, today, flagged, completed

    var label: String {
        switch self {
        case .all: return wording("All", "全部")
        case .today: return wording("Today", "今天")
        case .flagged: return wording("Flagged", "旗标")
        case .completed: return wording("Completed", "已完成")
        }
    }
}

struct TodoSection: Identifiable {
    enum Key: Hashable, Comparable {
        case overdue, day(String), undated, recent, completed
    }
    let id: Key
    let rows: [Record]

    func heading(_ now: Date) -> String {
        switch id {
        case .overdue: return wording("Overdue", "已逾期")
        case .day(let key):
            if key == TodoCalendar.day(now) { return wording("Today", "今天") }
            if key == TodoCalendar.offset(1, from: now) { return wording("Tomorrow", "明天") }
            return TodoCalendar.label(key, now: now)
        case .undated: return wording("No date", "未安排日期")
        case .recent: return wording("Open", "未完成")
        case .completed: return wording("Completed", "已完成")
        }
    }

    static func sections(_ rows: [Record], filter: TodoFilter, query: String, now: Date,
                         keep: String? = nil) -> [TodoSection] {
        let today = TodoCalendar.day(now)
        let time = TodoCalendar.time(now)
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        var buckets: [Key: [Record]] = [:]
        for row in rows {
            if !term.isEmpty {
                // Older cached rows can store their schedule separately.
                let fields = [row.title, row.app, row.text, row.notes ?? "", row.todo?.summary ?? ""]
                guard fields.contains(where: { $0.localizedCaseInsensitiveContains(term) }) else { continue }
            }
            let done = row.done == true
            // Keep the just-toggled row in place until Undo expires. The change
            // itself has already been saved even if the phone is closed now.
            if row.id != keep && done != (filter == .completed) { continue }
            let due = row.todo?.due ?? ""
            if filter == .today && due != today { continue }
            if filter == .flagged && row.todo?.flag != true { continue }
            let key: Key
            if filter == .completed { key = .completed }
            else if row.todo == nil { key = .recent }
            else if due.isEmpty { key = .undated }
            else if due < today || (due == today && !(row.todo?.time ?? "").isEmpty && (row.todo?.time ?? "") < time) {
                key = .overdue
            } else { key = .day(due) }
            buckets[key, default: []].append(row)
        }
        return buckets.keys.sorted().map { key in
            var items = buckets[key] ?? []
            if case .day = key { items.sort(by: earlier) }
            if key == .overdue { items.sort(by: earlier) }
            return TodoSection(id: key, rows: items)
        }
    }

    private static func earlier(_ a: Record, _ b: Record) -> Bool {
        (a.todo?.due ?? "", a.todo?.time ?? "") < (b.todo?.due ?? "", b.todo?.time ?? "")
    }
}

struct TodoListView: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var filter = TodoFilter.all
    @State private var query = ""
    @State private var searching = false
    @FocusState private var searchFocus: Bool
    @State private var collapsed = Set<TodoSection.Key>()
    @State private var draft: TodoDraft?
    @State private var failure: String?
    @State private var undo: Change?

    private struct Change: Identifiable {
        let id = UUID()
        let row: Record
        let done: Bool
    }

    var body: some View {
        VStack(spacing: 0) {
            if searching { searchField }
            TimelineView(.everyMinute) { clock in
                list(connection.todoRecords ?? [], now: clock.date)
            }
            footer
        }
        .deskPage().privacySensitive()
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    searching.toggle()
                    searchFocus = searching
                    if !searching { query = "" }
                } label: {
                    Label(searching ? wording("Close search", "关闭搜索") : wording("Search to-dos", "搜索待办"),
                          systemImage: searching ? "xmark" : "magnifyingglass")
                }
                .accessibilityIdentifier("todo.search")
            }
            ToolbarItem(placement: .topBarTrailing) { DeviceSettingsButton() }
        }
        .sheet(item: $draft) { item in
            TodoEditor(item: item) {
                if item.original == nil {
                    filter = .all
                    searching = false
                    query = ""
                    collapsed.removeAll()
                }
            }
            .id(item.id)
        }
        .onAppear { connection.setTodosVisible(true) }
        .onDisappear { connection.setTodosVisible(false) }
        .onChange(of: filter) { _, _ in collapsed.removeAll(); undo = nil }
        .onChange(of: query) { _, _ in collapsed.removeAll() }
        .onChange(of: connection.richTodos) { _, rich in if !rich { filter = .all } }
        .task(id: undo?.id) {
            guard let change = undo else { return }
            let seconds: Int = UIAccessibility.isVoiceOverRunning ? 18 : 6
            try? await Task.sleep(for: .seconds(seconds))
            if !Task.isCancelled && undo?.id == change.id { undo = nil }
        }
        .todoSaveError($failure)
    }

    @ViewBuilder private func list(_ records: [Record], now: Date) -> some View {
        let groups = TodoSection.sections(records, filter: filter, query: query, now: now, keep: undo?.row.id)
        let count = records.filter { $0.done != true }.count
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 13) {
                if !searching {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 12) {
                            heading(count).fixedSize(horizontal: true, vertical: false)
                            Spacer()
                            Text(TodoCalendar.label(TodoCalendar.day(now), now: now))
                                .font(.subheadline).foregroundStyle(Paper.muted)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        heading(count)
                    }
                }
                filters
                if connection.todoHasMore {
                    Text(wording("Only synced to-dos are shown. See the full list on your computer.",
                                 "这里只显示已同步的待办，完整列表请在电脑上查看。"))
                        .font(.footnote).foregroundStyle(Paper.muted)
                }
                if connection.todoProblem != nil { TodoSyncStatus() }
                if groups.isEmpty {
                    DeskNotice(symbol: "checklist",
                               title: query.isEmpty ? wording("No to-dos here", "这里还没有待办") :
                                   wording("No matching to-dos", "没有匹配的待办"),
                               message: query.isEmpty ? "" : wording("Try another keyword or filter.", "试试其他关键词或筛选条件。"))
                }
                ForEach(groups) { group in
                    section(group, now: now)
                }
            }.padding(.horizontal, 18).padding(.vertical, 10)
        }
        .scrollDismissesKeyboard(.interactively)
        .refreshable { await connection.refreshTodos() }
    }

    private func heading(_ count: Int) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(wording("To-dos", "待办")).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            Text(wording("\(count) open", "\(count) 项未完成")).font(.subheadline).foregroundStyle(Paper.muted)
        }
    }

    @ViewBuilder private var filters: some View {
        let options: [TodoFilter] = connection.richTodos ? TodoFilter.allCases : [.all, .completed]
        let picker = Picker(wording("Filter", "筛选"), selection: $filter) {
            ForEach(options, id: \.self) { option in Text(option.label).tag(option) }
        }
        if typeSize.isAccessibilitySize { picker.pickerStyle(.menu) }
        else { picker.pickerStyle(.segmented) }
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(Paper.muted).accessibilityHidden(true)
            TextField(wording("Search to-dos", "搜索待办"), text: $query)
                .focused($searchFocus).submitLabel(.search).autocorrectionDisabled()
                .onAppear { searchFocus = true }.accessibilityIdentifier("todo.query")
            if !query.isEmpty {
                Button { query = ""; searchFocus = true } label: {
                    Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44)
                }.accessibilityLabel(wording("Clear", "清空"))
            }
        }
        .padding(.leading, 12).frame(minHeight: 45)
        .background(Paper.panel, in: RoundedRectangle(cornerRadius: 13))
        .padding(.horizontal, 18).padding(.vertical, 6)
    }

    private func section(_ group: TodoSection, now: Date) -> some View {
        let closed = collapsed.contains(group.id)
        let count = group.rows.filter { ($0.done == true) == (filter == .completed) }.count
        return VStack(alignment: .leading, spacing: 4) {
            Button {
                if closed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
            } label: {
                HStack(spacing: 8) {
                    Text(group.heading(now)).font(.headline)
                        .foregroundStyle(group.id == .overdue ? Paper.error : Paper.ink)
                    Text("\(count)").font(.subheadline).foregroundStyle(Paper.muted)
                    Image(systemName: closed ? "chevron.right" : "chevron.down")
                        .font(.caption.bold()).foregroundStyle(Paper.muted)
                }
                .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                .contentShape(Rectangle())
            }
            .accessibilityValue(closed ? wording("Collapsed", "已折叠") : wording("Expanded", "已展开"))
            .accessibilityAddTraits(.isHeader)
            if !closed {
                LazyVStack(spacing: 0) {
                    ForEach(group.rows) { record in
                        if record.id != group.rows.first?.id { Divider().padding(.leading, 50) }
                        if record.notes != nil {
                            TaskListRow(record: record, group: group.id, now: now,
                                        edit: { draft = TodoDraft(record) },
                                        toggle: { toggle(record) })
                        } else { RecordLink(record: record) }
                    }
                }
                .background(Paper.panel, in: RoundedRectangle(cornerRadius: 15))
                .overlay(RoundedRectangle(cornerRadius: 15).strokeBorder(Paper.line, lineWidth: 0.75)
                    .allowsHitTesting(false))
            }
        }.buttonStyle(.plain)
    }

    @ViewBuilder private var footer: some View {
        if let undo, let current = connection.currentTodo(undo.row), current.done == undo.done {
            HStack(spacing: 8) {
                Image(systemName: "checkmark.circle").accessibilityHidden(true)
                Text(undo.done ? wording("Completed “\(current.title)”", "已完成「\(current.title)」") :
                     wording("Reopened “\(current.title)”", "已恢复「\(current.title)」")).lineLimit(2)
                Spacer()
                Button(wording("Undo", "撤销")) { toggle(current, restoring: true) }
                    .fontWeight(.bold).frame(minHeight: 44).accessibilityIdentifier("todo.undo")
            }
            .font(.subheadline).buttonStyle(.plain).foregroundStyle(Paper.background)
            .padding(.horizontal, 15).padding(.vertical, 3)
            .background(Paper.ink, in: RoundedRectangle(cornerRadius: 16))
            .padding(.horizontal, 18)
        } else {
            HStack {
                Button {
                    searchFocus = false
                    draft = TodoDraft()
                } label: {
                    Label(wording("New to-do", "新建待办"), systemImage: "plus.circle.fill")
                        .font(.headline).frame(minHeight: 48)
                }
                .foregroundStyle(Paper.accent).accessibilityIdentifier("todo.new")
                Spacer()
                if connection.todoProblem == nil {
                    if connection.isDemo || connection.todoPendingCount > 0 || connection.todoSyncing {
                        TodoSyncStatus()
                    } else {
                        Label(wording("Synced", "已同步"), systemImage: "checkmark.icloud")
                            .font(.caption).foregroundStyle(Paper.muted)
                    }
                }
            }.padding(.horizontal, 19)
        }
    }

    private func toggle(_ record: Record, restoring: Bool = false) {
        var item = TodoDraft(record)
        item.done.toggle()
        do {
            try item.save(in: connection)
            undo = restoring ? nil : Change(row: record, done: item.done)
        } catch { failure = error.localizedDescription }
    }
}

private struct TaskListRow: View {
    let record: Record
    let group: TodoSection.Key
    let now: Date
    let edit: () -> Void
    let toggle: () -> Void

    private var stamp: String {
        guard let data = record.todo, !data.due.isEmpty else { return "" }
        var parts: [String] = []
        if group == .completed || (group == .overdue && data.due != TodoCalendar.day(now)) {
            parts.append(data.due == TodoCalendar.offset(-1, from: now)
                         ? wording("Yesterday", "昨天") : TodoCalendar.label(data.due, now: now))
        }
        if !data.time.isEmpty { parts.append(data.time) }
        return parts.joined(separator: " ")
    }

    var body: some View {
        let done = record.done == true
        let name = record.app
        let tasks = record.todo?.subtasks ?? []
        let checked = tasks.filter { $0.done }.count
        HStack(spacing: 0) {
            Button(action: toggle) {
                Image(systemName: done ? "checkmark.circle.fill" : "circle")
                    .font(.title2)
                    .foregroundStyle(done ? Paper.accent : (group == .overdue ? Paper.error : Paper.muted))
                    .frame(width: 50, height: 48).contentShape(Rectangle())
            }
            .accessibilityLabel(done ? wording("Mark incomplete", "标为未完成") : wording("Mark complete", "标为完成"))
            .accessibilityValue(record.title)
            .accessibilityIdentifier("todo.toggle")
            Button(action: edit) {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(record.title).font(.body.weight(.medium)).lineLimit(3).strikethrough(done)
                            .foregroundStyle(done ? Paper.muted : Paper.ink)
                        HStack(spacing: 6) {
                            if !stamp.isEmpty {
                                Text(stamp).monospacedDigit()
                                    .foregroundStyle(group == .overdue ? Paper.error : Paper.muted)
                            }
                            if !name.isEmpty {
                                if !stamp.isEmpty { Text("·") }
                                Text(name).lineLimit(1)
                            }
                            if !tasks.isEmpty {
                                Label("\(checked)/\(tasks.count)", systemImage: "checklist")
                                    .foregroundStyle(Paper.accent)
                                    .accessibilityLabel(wording("\(checked) of \(tasks.count) subtasks completed",
                                                                "已完成 \(checked) 个子任务，共 \(tasks.count) 个"))
                            }
                        }.font(.footnote).foregroundStyle(Paper.muted)
                        if record.todo == nil && !record.text.isEmpty {
                            Text(record.text).font(.subheadline).foregroundStyle(Paper.muted).lineLimit(2)
                        }
                    }
                    Spacer(minLength: 4)
                    if record.todo?.flag == true {
                        Image(systemName: "flag.fill").foregroundStyle(.orange)
                            .accessibilityLabel(wording("Flagged", "有旗标"))
                    } else {
                        Image(systemName: "chevron.right").font(.footnote).foregroundStyle(Paper.muted)
                            .accessibilityHidden(true)
                    }
                }
                .multilineTextAlignment(.leading)
                .padding(.trailing, 14).padding(.vertical, 8)
                .frame(maxWidth: .infinity, minHeight: 60, alignment: .leading).contentShape(Rectangle())
            }
            .accessibilityHint(wording("Edit to-do", "编辑待办"))
            .accessibilityIdentifier("record.todo")
            .modifier(RecordActions(record: record))
        }
    }
}
