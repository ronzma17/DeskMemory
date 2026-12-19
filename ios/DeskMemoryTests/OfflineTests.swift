import XCTest
@testable import DeskMemory

final class OfflineTests: XCTestCase {
    // Synthetic fixtures emitted by deskmemory.phone_sync.seal with bytes(0...31).
    // Keep the wire format cross-platform. No desktop credentials or user history.
    let key = Data((0..<32).map { UInt8($0) })
    let first = Data(base64Encoded: "RE1TTkFQMQoAAAMRoSLNikVcWiQ+j/0tH4t5inlF4RND1QZTE5kQZe7pKgNpM6aHzw8dE3mzq2jZeDdDr3GzlLo+uh2dUJIA6JJhUgntENN5VEpf7xKAT0pyvrPkzEBhAXlJ9yLYSdG8WRyh5LntRVlMU9lyDPCj3WSLLrJnpCfH9IsEpnoMmn2Ag5zgh0cCpjFmO/D1rAX4e/qLNAIga4mbq/wTqjVmKdl4n29Il6Y9QnoHk8znNroRwoL/rMS5vZTaE2e8WrgFsConyyh7hMLt1XPbmx5oo+3q0Yp7yGFiA48s8E5HzExYT68YVpmn5NziKokDewa6L8l1vxA0uNk6mKLW8ZjsY3ERxB5xPydh77eGUIIFEq+qv8TFgVRbQI4o9Anpn1U8D9rpdGLoaUeHuptXX1QlbNzUPpmn3YHF80orpUYrvbz9YLMkrWi47V19Y6X9W45WReNknYBMYQ04jcOUsMI=")!
    let replacement = Data(base64Encoded: "RE1TTkFQMQoAAAKr4kdiJ14cHLERFxS16xMCtSbKVor9+UkP5rP6pEDPap25NkZD+fvK0I8D9BPJ21LO5xBJk111zdymphRGzoNhtyCH5Go3NzBKvHPizLQBniuxpq8dwQHFP/AS1qkSnlaYC+HfA9lopeBOxkFyIDL2r5LOFNS2R7chKdQadrDcSqIprsagodMR6O7l3yndT11b3nFD3IP1UtjBsq4ssvj9b0BCKeBS5WjszffWitqmyW5riITQH732IoKKYBHS4pWCsBso1EuvulWyyMsjIs/jRXcaZob8iTSzNjf+t/N6Bc6jh5H4fP7pNwEieJAs0+7hgSG6gl/zMYzfmHuMU0kqnsGlXxIciu7I60QtD+zCoesE6LiACTLQ5Gtqcyc5KAyxSOaZaSCT0tPfV9r0KpgL1kAftlBlyl1bTV1zF63RwdtKgsnwKcEkfHnx5qw=")!

    func testReadDesktopFormatAndRejectDamage() throws {
        let snapshot = try Archive.decode(first, key: key)
        XCTAssertEqual(snapshot.items.count, 6)
        XCTAssertEqual(snapshot.images["screen/1"], Data("preview".utf8))
        var damaged = first
        damaged[33] ^= 1
        XCTAssertThrowsError(try Archive.decode(damaged, key: key))
        XCTAssertThrowsError(try Archive.decode(first, key: Data(repeating: 0, count: 32)))
        XCTAssertThrowsError(try Archive.decode(Data(first.prefix(20)), key: key))
        let index = OfflineIndex(snapshot)
        XCTAssertEqual(index.page(kind: "all", q: "苹果", day: "", cursor: "").items.count, 3)
        XCTAssertEqual(index.page(kind: "all", q: "０１２３", day: "", cursor: "").items.count, 1)
        XCTAssertTrue(index.page(kind: "all", q: "missing", day: "", cursor: "").items.isEmpty)
        XCTAssertEqual(index.page(kind: "chat", q: "meeting", day: "", cursor: "").items.first?.title, "Notes")
        XCTAssertEqual(index.page(kind: "timeline", q: "0123", day: "", cursor: "").items.first?.id, "1")
        XCTAssertEqual(index.page(kind: "todo", q: "", day: "", cursor: "").items.first?.done, false)
        XCTAssertTrue(index.page(kind: "all", q: "", day: "2012-01-01", cursor: "").items.isEmpty)
    }

    @MainActor
    func testColdStartWithoutComputerOrDrive() async throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent("DeskMemory.dmsnap")
        try first.write(to: file)
        // Do not replace local records if a developer runs this on their everyday phone.
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove(); try? fm.removeItem(at: folder) }
        let opened = try await Snapshot.open(folder, key: "dmsnap1:" + key.base64EncodedString())
        XCTAssertEqual(opened.session.name, "Test Mac")
        XCTAssertTrue(Snapshot.hasSavedSession)
        try fm.removeItem(at: folder)
        let resumed = try await Snapshot.resume()
        let local = try XCTUnwrap(resumed)
        let changed = await local.refresh()
        XCTAssertFalse(changed)
        let results = await local.list(kind: "all", q: "苹果", day: "", cursor: "")
        XCTAssertEqual(results.items.count, 3)
        let chat = try XCTUnwrap(results.items.first { $0.kind == "chat" })
        XCTAssertEqual(try local.detail(chat).turns?.first?.answer, "Meeting 苹果")
        Snapshot.remove()
        let cleared = try await Snapshot.resume()
        XCTAssertNil(cleared)
    }

    @MainActor
    func testUpdateRemovesDeletedRowsAndRejectsRollback() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: dir) }
        let file = dir.appendingPathComponent("DeskMemory.dmsnap")
        try first.write(to: file)
        let opened = try await Snapshot.open(dir, key: "dmsnap1:" + key.base64EncodedString())
        let oldRows = await opened.list(kind: "clip", q: "", day: "", cursor: "")
        let deleted = try XCTUnwrap(oldRows.items.first)
        try replacement.write(to: file, options: .atomic)
        let changed = await opened.refresh()
        XCTAssertTrue(changed)
        XCTAssertThrowsError(try opened.detail(deleted))
        try first.write(to: file, options: .atomic)
        let rolledBack = await opened.refresh()
        XCTAssertFalse(rolledBack)
        let restored = try await Snapshot.resume()
        let after = await restored?.list(kind: "clip", q: "", day: "", cursor: "")
        XCTAssertEqual(after?.items.count, 0)
    }

    @MainActor
    func testSavedFolderTransfersAfterReopening() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let inbox = dir.appendingPathComponent("To iPhone", isDirectory: true)
        let outbox = dir.appendingPathComponent("From iPhone", isDirectory: true)
        try fm.createDirectory(at: inbox, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: dir) }
        try fm.createDirectory(at: outbox, withIntermediateDirectories: true)
        try first.write(to: dir.appendingPathComponent("DeskMemory.dmsnap"))
        let data = Data(repeating: 42, count: 4 * 1024 * 1024 + 1)
        try data.write(to: inbox.appendingPathComponent("样本.bin"))
        _ = try await Snapshot.open(dir, key: "dmsnap1:" + key.base64EncodedString())
        let saved = try await Snapshot.resume()
        let local = try XCTUnwrap(saved)
        let list = try await local.files()
        XCTAssertEqual(list.count, 1)
        let item = try XCTUnwrap(list.first)
        let downloaded = try await local.download(item) { _ in }
        defer { try? fm.removeItem(at: downloaded.deletingLastPathComponent()) }
        XCTAssertEqual(try Data(contentsOf: downloaded), data)
        let sent = try await local.upload(downloaded) { _ in }
        XCTAssertEqual(sent.name, "样本.bin")
        XCTAssertEqual(try Data(contentsOf: outbox.appendingPathComponent(sent.name)), data)
    }
}
