import Foundation

struct TodoList: Codable, Identifiable, Hashable {
    let id: String
    let name: String
}

struct TodoSubtask: Codable, Identifiable, Hashable {
    var id = String(format: "%016llx", UInt64.random(in: UInt64.min...UInt64.max))
    var text: String
    var done = false
}

struct TodoMetadata: Codable, Hashable {
    // Dates and times are calendar values, not creation timestamps. Keep
    // the same clock reading as the desktop, including all-day reminders.
    var due = ""
    var time = ""
    var list = ""
    var flag = false
    var subtasks: [TodoSubtask] = []
    var details = "" // Read-only excerpt of person, tags and link.

    static func validID(_ id: String) -> Bool {
        id.range(of: #"^[a-zA-Z0-9_-]{1,16}\z"#, options: .regularExpression) != nil
    }

    func valid(_ day: DateFormatter, lists: Set<String>) -> Bool {
        guard list.isEmpty || lists.contains(list), details.unicodeScalars.count <= 1200,
              subtasks.count <= 30, Set(subtasks.map(\.id)).count == subtasks.count else { return false }
        if !due.isEmpty {
            guard due.range(of: #"^[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}\z"#, options: .regularExpression) != nil,
                  let date = day.date(from: due), day.string(from: date) == due else { return false }
        }
        if !time.isEmpty {
            guard !due.isEmpty, time.range(of: #"^([01][0-9]|2[0-3]):[0-5][0-9]\z"#,
                                          options: .regularExpression) != nil else { return false }
        }
        return subtasks.allSatisfy { step in
            Self.validID(step.id) && !step.text.utf8.contains(0) &&
            !step.text.trimmingCharacters(in: TodoState.spaces).isEmpty &&
            step.text.unicodeScalars.count <= 200
        }
    }

    var summary: String {
        let schedule = [due, time].filter { !$0.isEmpty }.joined(separator: " ")
        let steps = subtasks.map { ($0.done ? "✓ " : "○ ") + $0.text }
        return ([details, schedule] + steps).filter { !$0.isEmpty }.joined(separator: "\n")
    }
}

// Never send the whole local copy to the computer. A toggle made offline
// must not revert a desktop rename or remove another newly added step.
struct TodoPatch: Codable {
    struct Step: Codable {
        let id: String
        let action: String
        var text: String?
        var done: Bool?
    }

    var due: String?
    var time: String?
    var list: String?
    var flag: Bool?
    var steps: [Step]?

    init?(from old: TodoMetadata, to new: TodoMetadata) {
        if old.due != new.due || old.time != new.time {
            // A new schedule is atomic, including clearing the date and time.
            due = new.due
            time = new.time
        }
        if old.list != new.list { list = new.list }
        if old.flag != new.flag { flag = new.flag }
        var changes: [Step] = []
        for step in old.subtasks where !new.subtasks.contains(where: { $0.id == step.id }) {
            changes.append(Step(id: step.id, action: "delete"))
        }
        for step in new.subtasks {
            if let before = old.subtasks.first(where: { $0.id == step.id }) {
                if before != step {
                    changes.append(Step(id: step.id, action: "edit",
                                        text: before.text == step.text ? nil : step.text,
                                        done: before.done == step.done ? nil : step.done))
                }
            } else {
                changes.append(Step(id: step.id, action: "add", text: step.text, done: step.done))
            }
        }
        if !changes.isEmpty { steps = changes }
        if due == nil && list == nil && flag == nil && steps == nil { return nil }
    }

    func apply(to row: inout TodoMetadata) {
        if let due, let time { row.due = due; row.time = time }
        if let list { row.list = list }
        if let flag { row.flag = flag }
        for change in steps ?? [] {
            if let i = row.subtasks.firstIndex(where: { $0.id == change.id }) {
                if change.action == "delete" {
                    row.subtasks.remove(at: i)
                } else if change.action == "edit" {
                    if let text = change.text { row.subtasks[i].text = text }
                    if let done = change.done { row.subtasks[i].done = done }
                }
            } else if change.action == "add", let text = change.text, let done = change.done {
                row.subtasks.append(TodoSubtask(id: change.id, text: text, done: done))
            }
        }
    }
}
