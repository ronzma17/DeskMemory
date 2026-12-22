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
