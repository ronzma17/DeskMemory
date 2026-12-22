import XCTest
@testable import DeskMemory

private func desktopFeed(_ revision: Int64, _ rows: [Record] = [], acks: [String: Int64] = [:]) throws -> Data {
    struct Desktop: Encodable {
        let v = 1
        let rev: Int64
        let acks: [String: Int64]
        let items: [Record]
    }
    return try JSONEncoder().encode(Desktop(rev: revision, acks: acks, items: rows))
}

final class TodoSyncTests: XCTestCase {
    private func row(title: String = "Desk", notes: String = "First") -> Record {
        Record(id: "2026-12-20.ai0-2026-12-20", kind: "todo", title: title,
               text: "#Team", ts: 40, app: "Work", image: false, done: false, notes: notes)
    }

    func testSavedBeforeAnyNetworkActivityAndRestartReplaysTheSameSequence() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = TodoFile(directory: directory, pair: "pair", channel: "channel",
                            readKey: { Data(repeating: 3, count: 32) })
        XCTAssertNil(try file.load())
        let initial = try TodoState().receiving(desktopFeed(1), version: "a")
        let saved = try initial.saving(nil, title: "Private change", notes: "临时测试", done: false)
        try file.save(saved)
        let path = try XCTUnwrap(FileManager.default.contentsOfDirectory(at: directory,
                                                                         includingPropertiesForKeys: nil).first)
        let disk = try Data(contentsOf: path)
        XCTAssertNil(disk.range(of: Data("Private change".utf8)))
        let other = TodoFile(directory: directory, pair: "pair", channel: "other", readKey: file.readKey)
        XCTAssertNil(try other.load())
        let wrongKey = TodoFile(directory: directory, pair: file.pair, channel: file.channel,
                                readKey: { Data(repeating: 0, count: 32) })
        XCTAssertThrowsError(try wrongKey.load())
        let rebooted = try XCTUnwrap(file.load())
        XCTAssertEqual(rebooted.client, saved.client)
        XCTAssertEqual(rebooted.version, "a")
        XCTAssertEqual(rebooted.records, saved.records)
        XCTAssertEqual(rebooted.pending.map(\.seq), [1])
        let first = try XCTUnwrap(rebooted.records?.first)
        XCTAssertNotNil(first.id.range(of: #"^\d{4}-\d{2}-\d{2}\.[0-9a-f]{16}$"#, options: .regularExpression))
        let changed = try rebooted.saving(first, title: first.title, notes: "", done: true)
        XCTAssertEqual(changed.pending.map(\.seq), [1, 2, 3])
        XCTAssertEqual(changed.pending.map(\.action), ["add", "edit", "done"])
        let raw = try XCTUnwrap(JSONSerialization.jsonObject(with: changed.upload()) as? [String: Any])
        XCTAssertEqual(raw["v"] as? Int, 1)
        XCTAssertEqual(raw["client"] as? String, saved.client)
        let ops = try XCTUnwrap(raw["ops"] as? [[String: Any]])
        XCTAssertEqual(Set(ops[0].keys), Set(["id", "seq", "action", "title", "done", "notes", "ts"]))
        XCTAssertEqual(Set(ops[1].keys), Set(["id", "seq", "action", "notes"]))
        XCTAssertEqual(ops[1]["notes"] as? String, "")
        XCTAssertEqual(Set(ops[2].keys), Set(["id", "seq", "action", "done"]))
        // A Drive response or a different client's ack must not empty our outbox.
        _ = try changed.upload()
        let otherAck = try changed.receiving(desktopFeed(2, acks: [String(repeating: "f", count: 32): 9]), version: "b")
        XCTAssertEqual(otherAck.pending.count, 3)
        // A reply to the earlier add may arrive after editing it. Replay only the suffix.
        let added = Record(id: first.id, kind: "todo", title: first.title, text: "",
                           ts: first.ts, app: "", image: false, done: false, notes: first.notes)
        let partial = try otherAck.receiving(desktopFeed(3, [added], acks: [saved.client: 1]), version: "c")
        XCTAssertEqual(partial.pending.map(\.seq), [2, 3])
        XCTAssertEqual(partial.records?.first?.done, true)
        XCTAssertEqual(partial.records?.first?.notes, "")
        let deleted = try partial.deleting(XCTUnwrap(partial.records?.first))
        XCTAssertEqual(deleted.pending.last?.action, "delete")
        XCTAssertEqual(deleted.records, [])
        let acknowledged = try deleted.receiving(desktopFeed(4, acks: [saved.client: 4]), version: "d")
        try file.save(acknowledged)
        let fresh = try XCTUnwrap(file.load())
        XCTAssertTrue(fresh.pending.isEmpty)
        XCTAssertTrue(fresh.needsCleanup)
        XCTAssertFalse(fresh.cleaned().needsCleanup)
        let next = try fresh.saving(nil, title: "Next", notes: "", done: false)
        XCTAssertFalse(next.needsCleanup)
        XCTAssertEqual(next.pending.first?.seq, 5)
        file.remove()
        XCTAssertNil(try file.load())
    }

    func testUnrelatedDesktopEditMergesButDeletedItemsStayDeleted() throws {
        let state = try TodoState().receiving(desktopFeed(1, [row()]), version: "a")
        let before = try XCTUnwrap(state.records?.first)
        XCTAssertEqual(before.text, "#Team\nFirst")
        let phone = try state.saving(before, title: before.title, notes: "Client notes", done: false)
        let remote = row(title: "Desktop changed the title")
        let merged = try phone.receiving(desktopFeed(2, [remote]), version: "b")
        XCTAssertEqual(merged.records?.first?.title, remote.title)
        XCTAssertEqual(merged.records?.first?.text, "#Team\nClient notes")
        XCTAssertThrowsError(try merged.saving(before, title: "stale", notes: "", done: false))
        XCTAssertThrowsError(try merged.deleting(before))
        let deleted = try merged.receiving(desktopFeed(3), version: "c")
        XCTAssertEqual(deleted.records, [])
        XCTAssertEqual(deleted.pending.count, 1)
        let replay = try deleted.receiving(desktopFeed(2, [remote], acks: [deleted.client: 1]), version: "d")
        XCTAssertEqual(replay.records, [])
        XCTAssertEqual(replay.pending.count, 1)
        XCTAssertThrowsError(try replay.receiving(desktopFeed(4, acks: [deleted.client: 9]), version: "e"))
    }

    func testReadOnlyLegacyAndMalformedFeedsDoNotReplaceSavedRecords() throws {
        XCTAssertNil(TodoState().records)
        XCTAssertThrowsError(try TodoState().saving(nil, title: "No desktop", notes: "", done: false))
        let state = try TodoState().receiving(desktopFeed(1), version: "a")
        XCTAssertThrowsError(try state.receiving(desktopFeed(2, [row(), row()]), version: "b"))
        XCTAssertThrowsError(try state.receiving(Data("bad".utf8), version: "b"))
        XCTAssertThrowsError(try state.saving(nil, title: "  ", notes: "", done: false))
        XCTAssertThrowsError(try state.saving(nil, title: "Bad\0", notes: "", done: false))
        XCTAssertThrowsError(try state.saving(nil, title: "OK", notes: "no\0", done: false))
        XCTAssertThrowsError(try state.saving(nil, title: "Old", notes: "", done: false,
                                               now: Date(timeIntervalSince1970: 0)))
        let long = String(repeating: "e\u{301}", count: 151)
        XCTAssertThrowsError(try state.saving(nil, title: long, notes: "", done: false))
        XCTAssertThrowsError(try state.saving(nil, title: "Valid", notes: String(repeating: "x", count: 2001), done: false))
        let missing = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let file = TodoFile(directory: missing, pair: "pair", channel: "channel",
                            readKey: { Data(repeating: 3, count: 32) })
        XCTAssertThrowsError(try file.save(state))
    }
}

extension OfflineTests {
    @MainActor
    func testFullRefreshAndReauthorizationPreserveNewerLocalTodosUntilAcknowledged() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let channel = String(repeating: "7f", count: 16)
        let opened = try await Snapshot.installCloud(channel: channel, key: key, bytes: first,
                                                      version: "a") { try $0() }
        XCTAssertNil(opened.todos.records)
        let feed = try opened.todos.receiving(desktopFeed(1), version: "live")
        try opened.commitTodos(feed)
        let refreshed = await opened.refresh { _ in
            // The desktop snapshot was already in flight when the phone saved.
            try opened.commitTodos(feed.saving(nil, title: "Buy tea", notes: "茉莉花茶", done: false))
            return (bytes: self.replacement, version: "b")
        }
        XCTAssertTrue(refreshed)
        let restarted = try await Snapshot.resume()
        let local = try XCTUnwrap(restarted)
        let page = await local.list(kind: "all", q: "茉莉", day: "", cursor: "")
        let found = try XCTUnwrap(page.items.first)
        XCTAssertEqual(found.title, "Buy tea")
        XCTAssertEqual(try local.detail(found), found)
        XCTAssertEqual(local.todos.pending.count, 1)
        let rows = await local.evidence("茉莉花茶")
        XCTAssertEqual(rows.first, found)
        do {
            _ = try await Snapshot.installCloud(channel: String(repeating: "9", count: 32), key: key,
                                                bytes: replacement, version: "c") { try $0() }
            XCTFail("Unsent operations lost while changing computer")
        } catch let error as TodoIssue {
            guard case .changePair = error else { return XCTFail("Wrong error") }
        }
        let paired = try await Snapshot.installCloud(channel: channel, key: key, bytes: replacement,
                                                      version: "d") { try $0() }
        XCTAssertEqual(paired.todos.client, local.todos.client)
        XCTAssertEqual(paired.todos.records, [found])
        XCTAssertEqual(paired.todos.pending.count, 1)
        XCTAssertThrowsError(try local.commitTodos(local.todos))
        Snapshot.remove()
        XCTAssertThrowsError(try paired.commitTodos(paired.todos))
    }
}

extension TodoSyncTests {
    private func richFeed(_ revision: Int, task: String = "Call", due: String = "2028-02-29") -> Data {
        Data("""
        {"v":1,"rev":\(revision),"acks":{},"lists":[{"id":"work","name":"Work"}],"more":true,
         "items":[{"id":"2026-12-21.1234567890abcdef","kind":"todo","title":"Plan","app":"Work",
         "text":"Legacy summary","notes":"Morning","done":false,"ts":1234,"image":false,
         "todo":{"list":"work","due":"\(due)","time":"08:15","flag":true,"details":"#team",
         "subtasks":[{"id":"a","text":"\(task)","done":false},{"id":"b","text":"File","done":false}]}}]}
        """.utf8)
    }

    func testOfflineSubtaskToggleDoesNotRevertDesktopChangesOrAcceptOldAcknowledgments() throws {
        let initial = try TodoState().receiving(richFeed(1), version: "1")
        XCTAssertEqual(initial.lists?.first?.name, "Work")
        XCTAssertEqual(initial.more, true)
        let record = try XCTUnwrap(initial.records?.first)
        XCTAssertEqual(record.text, "#team\n2028-02-29 08:15\n○ Call\n○ File\nMorning")
        var draft = try XCTUnwrap(record.todo)
        draft.subtasks[0].done = true
        let queued = try initial.saving(record, title: "Plan", notes: "Morning", done: false, metadata: draft)
        // Simulate a restart immediately after saving and before the first upload.
        let state = try JSONDecoder().decode(TodoState.self, from: JSONEncoder().encode(queued))
        let outbox = try XCTUnwrap(JSONSerialization.jsonObject(with: state.upload()) as? [String: Any])
        let ops = try XCTUnwrap(outbox["ops"] as? [[String: Any]])
        XCTAssertEqual(ops.count, 1)
        let patch = try XCTUnwrap(ops.first?["metadata"] as? [String: Any])
        XCTAssertEqual(Set(patch.keys), Set(["steps"]))
        let steps = try XCTUnwrap(patch["steps"] as? [[String: Any]])
        XCTAssertEqual(steps.count, 1)
        XCTAssertEqual(steps.first?["id"] as? String, "a")
        XCTAssertEqual(steps.first?["action"] as? String, "edit")
        XCTAssertEqual(steps.first?["done"] as? Bool, true)
        XCTAssertNil(steps.first?["text"])
        XCTAssertThrowsError(try state.receiving(desktopFeed(2, acks: [state.client: 1]), version: "2"))
        let updated = richFeed(3, task: "Call doctor", due: "2030-01-01")
        let merged = try state.receiving(updated, version: "3")
        let result = try XCTUnwrap(merged.records?.first)
        XCTAssertEqual(result.todo?.due, "2030-01-01")
        XCTAssertEqual(result.todo?.subtasks.first?.text, "Call doctor")
        XCTAssertTrue(result.text.contains("✓ Call doctor"))
        XCTAssertEqual(merged.pending.count, 1)
    }

    func testNewRichTaskClearingScheduleAndLegacyCompatibility() throws {
        let old = try TodoState().receiving(desktopFeed(1), version: "1")
        let step = TodoSubtask(text: "Read")
        var draft = TodoMetadata(due: "2027-01-01", time: "09:30", list: "work", flag: true, subtasks: [step])
        XCTAssertThrowsError(try old.saving(nil, title: "Book", notes: "", done: false, metadata: draft))
        XCTAssertThrowsError(try old.receiving(richFeed(2, due: "2027-02-29"), version: "2"))
        let connected = try old.receiving(richFeed(3), version: "3")
        let created = try connected.saving(nil, title: "Book", notes: "", done: false, metadata: draft)
        let row = try XCTUnwrap(created.records?.first)
        XCTAssertEqual(row.todo, draft)
        XCTAssertEqual(row.app, "Work")
        XCTAssertEqual(created.pending.first?.metadata?.steps?.first?.action, "add")
        draft.due = ""
        XCTAssertThrowsError(try created.saving(row, title: "Book", notes: "", done: false, metadata: draft))
        draft.time = ""
        draft.list = ""
        draft.flag = false
        draft.subtasks = []
        let updated = try created.saving(row, title: "Book", notes: "", done: true, metadata: draft)
        XCTAssertEqual(updated.pending.map(\.action), ["add", "edit", "done"])
        let patch = try XCTUnwrap(updated.pending.dropFirst().first?.metadata)
        XCTAssertEqual(patch.time, "")
        XCTAssertEqual(patch.due, "")
        XCTAssertEqual(patch.flag, false)
        XCTAssertEqual(patch.steps?.first?.action, "delete")
        let after = try XCTUnwrap(updated.records?.first)
        XCTAssertEqual(after.todo, TodoMetadata())
        XCTAssertEqual(after.app, "")
        XCTAssertEqual(after.done, true)
        let undone = try updated.saving(after, title: "Book", notes: "", done: false)
        XCTAssertEqual(undone.records?.first?.done, false)
        XCTAssertEqual(undone.pending.last?.action, "done")
        XCTAssertNil(undone.pending.last?.metadata)
    }
}

extension TodoSyncTests {
    func testListFiltersSeparateTimeSensitiveTodayTasksFromYesterdayAndUndatedTasks() throws {
        let noon = DateComponents(year: 2026, month: 12, day: 21, hour: 12)
        let now = try XCTUnwrap(TodoCalendar.calendar.date(from: noon))
        func task(_ name: String, due: String = "", time: String = "",
                  flag: Bool = false, done: Bool = false) -> Record {
            let meta = TodoMetadata(due: due, time: time, flag: flag)
            return Record(id: name, kind: "todo", title: name, text: "", ts: 1234,
                          app: "", image: false, done: done, notes: "", todo: meta)
        }
        let today = "2026-12-21"
        let rows = [
            task("Morning", due: today, time: "09:00", flag: true),
            task("All day", due: today),
            task("Unscheduled"),
            task("Last night", due: "2026-12-20"),
            task("Evening", due: today, time: "18:00"),
            task("Finished", due: today, flag: true, done: true)
        ]
        func sections(_ filter: TodoFilter, _ query: String = "", keep: String? = nil) -> [TodoSection] {
            TodoSection.sections(rows, filter: filter, query: query, now: now, keep: keep)
        }
        XCTAssertEqual(sections(.all).map(\.id), [.overdue, .day(today), .undated])
        XCTAssertEqual(sections(.all).first?.rows.map(\.id), ["Last night", "Morning"])
        XCTAssertEqual(sections(.today).flatMap(\.rows).map(\.id), ["Morning", "All day", "Evening"])
        XCTAssertEqual(sections(.flagged).flatMap(\.rows).map(\.id), ["Morning"])
        XCTAssertEqual(sections(.completed).flatMap(\.rows).map(\.id), ["Finished"])
        XCTAssertEqual(sections(.today, "  MORn ").flatMap(\.rows).map(\.id), ["Morning"])
        XCTAssertTrue(sections(.today, "Finished").isEmpty)
        XCTAssertEqual(sections(.today, "Finished", keep: "Finished").first?.rows.first?.id, "Finished")
    }
}
