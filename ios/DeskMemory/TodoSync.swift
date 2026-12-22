import CryptoKit
import Foundation

enum TodoIssue: LocalizedError {
    case changed, changePair, queueFull

    var errorDescription: String? {
        switch self {
        case .changed:
            return wording("This to-do has changed. Open it again to edit the latest version.",
                           "这条待办已更改，请重新打开后再编辑。")
        case .changePair:
            return wording("Sync pending to-do edits with your current computer before switching.",
                           "还有待办更改未同步，请先与当前电脑同步，再切换电脑。")
        case .queueFull:
            return wording("Sync pending to-do edits before saving more changes.",
                           "待同步的更改已满，请先同步，再继续编辑。")
        }
    }
}

// The desktop owns the authoritative feed. The phone uploads just its ordered,
// cumulative suffix of edits. A successful Drive write is NOT an acknowledgment.
struct TodoState: Codable {
    private struct Feed: Decodable {
        let v: Int
        let rev: Int64
        let acks: [String: Int64]
        let items: [Record]
    }

    struct Operation: Codable {
        let seq: Int64
        let id: String
        let action: String
        var title: String?
        var notes: String?
        var done: Bool?
        var ts: Double?
    }

    private struct Outbox: Encodable {
        let v = 1
        let client: String
        let ops: [Operation]
    }

    static let wireLimit = 2 * 1024 * 1024
    private(set) var client = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    private(set) var revision: Int64?
    private(set) var version: String?
    private(set) var sequence: Int64 = 0
    private(set) var pending: [Operation] = []
    private var base: [Record] = []
    private(set) var needsCleanup = false

    init() {}

    func cleaned() -> TodoState {
        var next = self
        next.needsCleanup = false
        return next
    }

    var ready: Bool { revision != nil }

    // nil means an older desktop or a first sync still in progress. An empty
    // array means the desktop explicitly removed all items, including old ones.
    var records: [Record]? {
        guard ready else { return nil }
        var byID = Dictionary(uniqueKeysWithValues: base.map { ($0.id, $0) })
        for op in pending {
            if op.action == "delete" {
                byID.removeValue(forKey: op.id)
                continue
            }
            let previous = byID[op.id]
            // Don't recreate a deleted row from a delayed edit or completion.
            guard previous != nil || op.action == "add" else { continue }
            byID[op.id] = Record(id: op.id, kind: "todo", title: op.title ?? previous?.title ?? "",
                                 text: previous?.text ?? "", ts: op.ts ?? previous?.ts ?? 0,
                                 app: previous?.app ?? "", image: false, done: op.done ?? previous?.done ?? false,
                                 notes: op.notes ?? previous?.notes ?? "")
        }
        // Include notes in search, local evidence and sharing without treating
        // any non-editable summary text (subtasks, due date...) as user input.
        return byID.values.map { row in
            let text = [row.text, row.notes ?? ""].filter { !$0.isEmpty }.joined(separator: "\n")
            return Record(id: row.id, kind: "todo", title: row.title, text: text, ts: row.ts,
                          app: row.app, image: false, done: row.done, notes: row.notes ?? "")
        }.sorted { $0.ts == $1.ts ? $0.id > $1.id : $0.ts > $1.ts }
    }

    func upload() throws -> Data {
        guard pending.count <= 1000 else { throw TodoIssue.queueFull }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        let bytes = try encoder.encode(Outbox(client: client, ops: pending))
        guard bytes.count <= Self.wireLimit else { throw TodoIssue.queueFull }
        return bytes
    }

    // Merge against the *current* queue after the network await, so an edit
    // saved during a read cannot disappear with an earlier acknowledgment.
    func receiving(_ bytes: Data, version: String) throws -> TodoState {
        let day = Self.dayFormatter()
        day.timeZone = TimeZone(secondsFromGMT: 0)
        guard bytes.count <= Self.wireLimit, !version.isEmpty,
              let feed = try? JSONDecoder().decode(Feed.self, from: bytes),
              feed.v == 1, feed.rev >= 0, feed.items.count <= 100,
              feed.acks.allSatisfy({ DriveEnvelope.hexID($0.key) && $0.value >= 0 }),
              Set(feed.items.map(\.id)).count == feed.items.count,
              feed.items.allSatisfy({ item in
                  item.kind == "todo" && !item.image && item.done != nil &&
                  item.id.range(of: #"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9A-Za-z_-]{1,16}\z"#,
                                options: .regularExpression) != nil &&
                  day.date(from: String(item.id.prefix(10))) != nil &&
                  !item.title.isEmpty && item.title.unicodeScalars.count <= 300 &&
                  (item.notes?.unicodeScalars.count ?? 0) <= 2000 &&
                  item.ts > 0 && item.ts < 253_402_300_800
              }) else { throw PhoneError("invalid") }
        var next = self
        next.version = version
        // A duplicated or rolled-back Drive object cannot change local state
        // (including the acknowledgment cursor), even if its file ID changed.
        if let revision, feed.rev <= revision { return next }
        if let confirmed = feed.acks[client] {
            guard confirmed <= sequence else { throw PhoneError("invalid") }
            next.pending.removeAll { $0.seq <= confirmed }
            if !pending.isEmpty && next.pending.isEmpty { next.needsCleanup = true }
        }
        next.revision = feed.rev
        next.base = feed.items
        return next
    }

    private static func dayFormatter() -> DateFormatter {
        let day = DateFormatter()
        day.locale = Locale(identifier: "en_US_POSIX")
        day.calendar = Calendar(identifier: .gregorian)
        day.dateFormat = "yyyy-MM-dd"
        day.isLenient = false
        return day
    }

    func saving(_ original: Record?, title: String, notes: String, done: Bool, now: Date = Date()) throws -> TodoState {
        // Python str.strip also considers the four ASCII separators whitespace.
        let spaces = CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: "\u{1c}\u{1d}\u{1e}\u{1f}"))
        let title = title.trimmingCharacters(in: spaces)
        let notes = notes.trimmingCharacters(in: spaces)
        guard ready, !title.isEmpty, title.unicodeScalars.count <= 300, notes.unicodeScalars.count <= 2000,
              !title.utf8.contains(0), !notes.utf8.contains(0)
        else { throw PhoneError("invalid") }
        var next = self
        if let original {
            guard original.kind == "todo", records?.contains(original) == true else { throw TodoIssue.changed }
            let newTitle = original.title == title ? nil : title
            let newNotes = original.notes == notes ? nil : notes
            if newTitle != nil || newNotes != nil {
                next.append(original.id, "edit", title: newTitle, notes: newNotes)
            }
            if original.done != done {
                next.append(original.id, "done", done: done)
            }
        } else {
            guard now.timeIntervalSince1970 > 0, now.timeIntervalSince1970 < 253_402_300_800
            else { throw PhoneError("invalid") }
            let day = Self.dayFormatter()
            let suffix = String(format: "%016llx", UInt64.random(in: UInt64.min...UInt64.max))
            let stamp = day.string(from: now)
            guard stamp.utf8.count == 10 else { throw PhoneError("invalid") }
            let id = stamp + "." + suffix
            next.append(id, "add", title: title, notes: notes, done: done, ts: now.timeIntervalSince1970)
        }
        _ = try next.upload()
        return next
    }

    func deleting(_ original: Record) throws -> TodoState {
        guard original.kind == "todo", records?.contains(original) == true else { throw TodoIssue.changed }
        var next = self
        next.append(original.id, "delete")
        _ = try next.upload()
        return next
    }

    private mutating func append(_ id: String, _ action: String, title: String? = nil,
                                 notes: String? = nil, done: Bool? = nil, ts: Double? = nil) {
        needsCleanup = false
        sequence += 1
        pending.append(Operation(seq: sequence, id: id, action: action,
                                 title: title, notes: notes, done: done, ts: ts))
    }

    #if DEBUG && targetEnvironment(simulator)
    static func sample(_ records: [Record]) -> Self {
        var state = Self()
        state.revision = 0
        state.base = records.filter { $0.kind == "todo" }.map {
            Record(id: $0.id, kind: "todo", title: $0.title, text: "", ts: $0.ts,
                   app: $0.app, image: false, done: $0.done, notes: $0.text)
        }
        return state
    }
    #endif
}

// One protected atomic file holds both the authenticated base and its pending
// suffix, so killing the app between save, upload and desktop ack is recoverable.
// This file lives in the existing backup-excluded offline directory.
struct TodoFile {
    let directory: URL
    let pair: String
    let channel: String
    let readKey: () throws -> Data

    private var context: Data { Data("DeskMemory iPhone local to-dos v1:\(pair):\(channel)".utf8) }
    private var url: URL {
        let digest = SHA256.hash(data: context).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("todos-" + digest + ".enc")
    }

    private func key() throws -> SymmetricKey {
        let source = try readKey()
        guard source.count == 32 else { throw PhoneError("keychain") }
        return HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: source),
                                      salt: Data(pair.utf8), info: context, outputByteCount: 32)
    }

    func load() throws -> TodoState? {
        let data: Data
        do { data = try Data(contentsOf: url) }
        catch let error as CocoaError where error.code == .fileReadNoSuchFile { return nil }
        let box = try AES.GCM.SealedBox(combined: data)
        let bytes = try AES.GCM.open(box, using: key(), authenticating: context)
        return try JSONDecoder().decode(TodoState.self, from: bytes)
    }

    func save(_ state: TodoState) throws {
        let raw = try JSONEncoder().encode(state)
        let box = try AES.GCM.seal(raw, using: key(), authenticating: context)
        guard let data = box.combined else { throw PhoneError("storage") }
        do { try data.write(to: url, options: [.atomic, .completeFileProtection]) }
        catch { throw PhoneError("storage") }
    }

    func remove() { try? FileManager.default.removeItem(at: url) }
}
