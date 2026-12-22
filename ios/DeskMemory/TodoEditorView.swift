import SwiftUI

struct TodoEditor: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var draft: TodoDraft
    @State private var expanded: Bool
    private let didSave: () -> Void
    private var quick: Bool { !expanded && connection.richTodos }
    @State private var failure: String?
    @State private var deleting = false
    @State private var discarding = false
    @FocusState private var titleFocused: Bool

    init(item: TodoDraft, didSave: @escaping () -> Void = {}) {
        _draft = State(initialValue: item)
        _expanded = State(initialValue: item.original != nil)
        self.didSave = didSave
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
                if connection.richTodos {
                    if quick {
                        TodoShortcuts(data: $draft.metadata, lists: connection.todoLists) {
                            titleFocused = false
                            expanded = true
                        }.listRowBackground(Color.clear).listRowInsets(EdgeInsets())
                    } else {
                        TodoSchedule(data: $draft.metadata, lists: connection.todoLists)
                        TodoSteps(items: $draft.metadata.subtasks)
                    }
                }
                if let record = draft.original {
                    if (!connection.richTodos && !record.app.isEmpty) || !draft.details.isEmpty {
                        Section(wording("Computer details", "电脑端详情")) {
                            if !connection.richTodos && !record.app.isEmpty { Label(record.app, systemImage: "list.bullet") }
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
                if !quick && (connection.todoPendingCount > 0 || connection.todoProblem != nil) {
                    TodoSyncStatus()
                }
            }
            .scrollDismissesKeyboard(.interactively)
            .scrollContentBackground(.hidden).deskPage()
            .navigationTitle(draft.original == nil ? wording("New to-do", "新建待办") : wording("To-do details", "待办详情"))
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
        .presentationDetents(quick && !typeSize.isAccessibilitySize ? [.height(350)] : [.large])
        .presentationDragIndicator(.visible)
        .privacySensitive()
    }

    private var fields: some View {
        Section {
            HStack(spacing: 9) {
                if !quick {
                    Button { draft.done.toggle() } label: {
                        Image(systemName: draft.done ? "checkmark.circle.fill" : "circle")
                            .font(.title2).foregroundStyle(draft.done ? Paper.accent : Paper.muted)
                            .frame(width: 38, height: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(draft.done ? wording("Mark incomplete", "标为未完成") :
                                            wording("Mark complete", "标为完成"))
                    .accessibilityIdentifier("todo.done")
                }
                TextField(wording("Title", "标题"), text: $draft.title, axis: .vertical)
                    .font(.headline).lineLimit(1...5).focused($titleFocused)
                    .accessibilityIdentifier("todo.title")
            }
            TextField(wording("Notes (optional)", "备注（可选）"), text: $draft.notes, axis: .vertical)
                .lineLimit(1...10).accessibilityIdentifier("todo.notes")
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
            didSave()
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

private struct TodoShortcuts: View {
    @Binding var data: TodoMetadata
    @Environment(\.dynamicTypeSize) private var typeSize
    let lists: [TodoList]
    let expand: () -> Void

    var body: some View {
        VStack(spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { dates; options; flag }
                VStack(spacing: 6) {
                    HStack { dates }
                    HStack { options; flag }
                }
            }
            .buttonStyle(.bordered)
            .font(.subheadline)
            // Reserve a separate row for the list name. A bordered Menu
            // can otherwise compress even the default “List” down to “Li…”.
            let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 4))
                                                      : AnyLayout(HStackLayout(spacing: 12))
            layout {
                listMenu
                Button(action: expand) {
                    HStack(spacing: 5) {
                        Text(wording("More details", "更多详情"))
                        Image(systemName: "chevron.right").font(.caption.bold())
                    }
                    .frame(minHeight: 44).contentShape(Rectangle())
                }.fixedSize(horizontal: !typeSize.isAccessibilitySize, vertical: true)
            }
            .font(.subheadline).foregroundStyle(Paper.accent).buttonStyle(.plain)
        }
        .frame(maxWidth: .infinity)
    }

    private var listMenu: some View {
        Menu {
            Picker(wording("List", "清单"), selection: $data.list) {
                Text(wording("No list", "不指定清单")).tag("")
                ForEach(lists) { list in Text(list.name).tag(list.id) }
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "list.bullet")
                Text(lists.first { $0.id == data.list }?.name ?? wording("List", "清单"))
                    .lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.caption2.bold())
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }.accessibilityIdentifier("todo.quick.list")
    }

    @ViewBuilder private var dates: some View {
        shortcut(0, title: wording("Today", "今天"), id: "todo.today")
        shortcut(1, title: wording("Tomorrow", "明天"), id: "todo.tomorrow")
    }

    private func shortcut(_ offset: Int, title: String, id: String) -> some View {
        let day = TodoCalendar.offset(offset, from: Date())
        let selected = data.due == day
        return Button(title) { data.due = selected ? "" : day }
            .tint(selected ? Paper.accent : Paper.ink)
            .accessibilityAddTraits(selected ? .isSelected : [])
            .accessibilityIdentifier(id)
    }

    private var options: some View {
        Button(action: expand) { Image(systemName: "calendar") }
            .accessibilityLabel(wording("Choose date and time", "选择日期和时间"))
            .accessibilityIdentifier("todo.options")
    }

    private var flag: some View {
        Button { data.flag.toggle() } label: {
            Image(systemName: data.flag ? "flag.fill" : "flag")
        }
        .tint(data.flag ? Color.orange : Paper.ink)
        .accessibilityLabel(wording("Flag", "旗标"))
        .accessibilityAddTraits(data.flag ? .isSelected : [])
        .accessibilityIdentifier("todo.flag")
    }
}

private struct TodoSchedule: View {
    @Binding var data: TodoMetadata
    let lists: [TodoList]
    @State private var clearing = false
    @State private var editing: Field?
    private enum Field { case day, time }

    var body: some View {
        Section {
            dayButton
            if editing == .day { dayPicker }
            timeButton
            if editing == .time { timePicker }
            Picker(selection: $data.list) {
                Text(wording("No list", "不指定清单")).tag("")
                ForEach(lists) { list in Text(list.name).tag(list.id) }
            } label: {
                label("list.bullet", .teal, wording("List", "清单"))
            }
            .pickerStyle(.menu).accessibilityIdentifier("todo.list")
            Toggle(isOn: $data.flag) {
                label("flag.fill", .orange, wording("Flag", "旗标"))
            }.tint(Paper.success).accessibilityIdentifier("todo.flag")
        }
        .alert(wording("Remove date?", "移除日期？"), isPresented: $clearing) {
            Button(wording("Remove", "移除"), role: .destructive) {
                data.due = ""
                data.time = ""
                editing = nil
            }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: {
            Text(wording("This will also remove the time and any scheduled repeats.",
                         "时间和已设置的重复计划也将一并移除。"))
        }
    }

    private func label(_ icon: String, _ color: Color, _ title: String) -> some View {
        Label {
            Text(title)
        } icon: {
            Image(systemName: icon).font(.body.weight(.medium))
                .foregroundStyle(.white).frame(width: 28, height: 28)
                .background(color, in: RoundedRectangle(cornerRadius: 7))
        }
    }

    private var dayButton: some View {
        Button {
            if editing == .day { editing = nil }
            else {
                if data.due.isEmpty { data.due = TodoCalendar.day(Date()) }
                editing = .day
            }
        } label: {
            HStack {
                label("calendar", Paper.accent, wording("Date", "日期"))
                Spacer()
                Text(data.due.isEmpty ? wording("None", "未设置") : TodoCalendar.label(data.due, now: Date()))
                    .foregroundStyle(Paper.muted)
                Image(systemName: editing == .day ? "chevron.down" : "chevron.right")
                    .font(.caption).foregroundStyle(Paper.muted)
            }.contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("todo.date")
    }

    @ViewBuilder private var dayPicker: some View {
        let selection = Binding(get: { TodoCalendar.date(data.due) ?? Date() },
                                set: { data.due = TodoCalendar.day($0) })
        let start = TodoCalendar.date("1000-01-01") ?? Date.distantPast
        let end = TodoCalendar.date("9999-12-31") ?? Date.distantFuture
        DatePicker(wording("Date", "日期"), selection: selection, in: start...end, displayedComponents: .date)
            .datePickerStyle(.graphical).labelsHidden()
            .environment(\.calendar, TodoCalendar.calendar)
        Button(wording("Remove date", "移除日期"), role: .destructive) { clearing = true }
    }

    private var timeButton: some View {
        Button {
            if editing == .time { editing = nil }
            else {
                let now = Date()
                if data.due.isEmpty { data.due = TodoCalendar.day(now) }
                if data.time.isEmpty { data.time = TodoCalendar.time(now) }
                editing = .time
            }
        } label: {
            HStack {
                label("clock", .purple, wording("Time", "时间"))
                Spacer()
                Text(data.time.isEmpty ? wording("None", "未设置") : data.time)
                    .monospacedDigit().foregroundStyle(Paper.muted)
                Image(systemName: editing == .time ? "chevron.down" : "chevron.right")
                    .font(.caption).foregroundStyle(Paper.muted)
            }.contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityIdentifier("todo.time")
    }

    @ViewBuilder private var timePicker: some View {
        let selection = Binding<Date>(get: {
            let parts = data.time.split(separator: ":").compactMap { Int($0) }
            guard parts.count == 2 else { return Date() }
            return TodoCalendar.calendar.date(from: DateComponents(year: 2001, month: 1, day: 1,
                                                                    hour: parts[0], minute: parts[1])) ?? Date()
        }, set: { data.time = TodoCalendar.time($0) })
        DatePicker(wording("Time", "时间"), selection: selection, displayedComponents: .hourAndMinute)
            .datePickerStyle(.wheel).labelsHidden()
        Button(wording("Remove time", "移除时间")) { data.time = ""; editing = nil }
    }
}

private struct TodoSteps: View {
    @Binding var items: [TodoSubtask]
    @FocusState private var focus: String?

    var body: some View {
        Section {
            ForEach($items) { $step in
                HStack(spacing: 8) {
                    Button { step.done.toggle() } label: {
                        Image(systemName: step.done ? "checkmark.circle.fill" : "circle")
                            .font(.title3).foregroundStyle(step.done ? Paper.accent : Paper.muted)
                            .frame(width: 36, height: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(step.done ? wording("Mark incomplete", "标为未完成") :
                                            wording("Mark complete", "标为完成"))
                    .accessibilityValue(step.text)
                    TextField(wording("Subtask", "子任务"), text: $step.text, axis: .vertical)
                        .focused($focus, equals: step.id).lineLimit(1...4)
                        .foregroundStyle(step.done ? Paper.muted : Paper.ink)
                        .strikethrough(step.done)
                        .accessibilityIdentifier("todo.step.title")
                    Button(role: .destructive) {
                        let id = step.id
                        if focus == id { focus = nil }
                        items.removeAll { $0.id == id }
                    } label: {
                        Image(systemName: "minus.circle").frame(width: 36, height: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(wording("Remove subtask", "移除子任务"))
                    .accessibilityValue(step.text)
                }
                .listRowInsets(EdgeInsets(top: 2, leading: 8, bottom: 2, trailing: 8))
            }
            if items.count < 30 {
                Button {
                    let step = TodoSubtask(text: "")
                    items.append(step)
                    focus = step.id
                } label: {
                    Label(wording("Add subtask", "添加子任务"), systemImage: "plus")
                }
                .accessibilityIdentifier("todo.step.add")
            }
        } header: {
            let completed = items.filter { $0.done }.count
            HStack {
                Text(wording("Subtasks", "子任务")).font(.headline).foregroundStyle(Paper.ink)
                Spacer()
                if !items.isEmpty {
                    ProgressView(value: Double(completed), total: Double(items.count))
                        .frame(width: 70).tint(Paper.accent)
                    Text("\(completed) / \(items.count)").monospacedDigit()
                }
            }.textCase(nil)
        } footer: {
            if items.contains(where: { $0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                $0.text.unicodeScalars.count > 200 }) {
                Text(wording("Each subtask needs 1 to 200 characters.", "每个子任务需填写 1 至 200 个字符。"))
                    .foregroundStyle(Paper.error)
            }
        }
    }
}
