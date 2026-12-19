import XCTest
@testable import DeskMemory

final class InboxCacheTests: XCTestCase {
    private func folder() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString,
                                                                                isDirectory: true)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return root
    }

    func testAutomaticReceiptSurvivesRestartAndRetiresWithThePair() async throws {
        let parent = try folder()
        let source = parent.appendingPathComponent("sent")
        try Data("abc".utf8).write(to: source)
        let file = DropFile(id: "a1", name: "报表.txt", size: 3, ts: 7)
        let first = InboxCache(pair: "one", parent: parent)
        try await first.store(file, from: source)
        try FileManager.default.removeItem(at: source)
        let saved = InboxCache(pair: "one", parent: parent)
        let stored = await saved.list()
        XCTAssertEqual(stored, [file])
        XCTAssertFalse(InboxCache(pair: "two", parent: parent).available(file))
        let result = try await saved.retrieve(file)
        let copy = try XCTUnwrap(result)
        XCTAssertEqual(copy.lastPathComponent, file.name)
        XCTAssertEqual(try Data(contentsOf: copy), Data("abc".utf8))
        try FileManager.default.removeItem(at: copy.deletingLastPathComponent())
        XCTAssertTrue(saved.available(file))
        XCTAssertFalse(saved.available(DropFile(id: "a2", name: file.name, size: 3, ts: 7)))
        InboxCache.remove(pair: "one", parent: parent)
        XCTAssertFalse(saved.available(file))
        try Data("abc".utf8).write(to: source)
        do {
            try await saved.store(file, from: source)
            XCTFail("A revoked inbox must not be recreated by a late operation")
        } catch { XCTAssertFalse(saved.available(file)) }
    }

    func testRejectShortOrUnsafeFilesAndBoundLocalCopies() async throws {
        let parent = try folder()
        let cache = InboxCache(pair: "one", parent: parent, maxBytes: 5, maxCount: 2)
        let source = parent.appendingPathComponent("source")
        try Data("abc".utf8).write(to: source)
        for invalid in [DropFile(id: "1", name: "report.pdf", size: 4, ts: 1),
                        DropFile(id: "2", name: "../report.pdf", size: 3, ts: 2)] {
            do {
                try await cache.store(invalid, from: source)
                XCTFail("Invalid input saved")
            } catch { XCTAssertFalse(cache.available(invalid)) }
        }
        let first = DropFile(id: "3", name: "report.pdf", size: 3, ts: 3)
        let second = DropFile(id: "4", name: "report.pdf", size: 3, ts: 4)
        try await cache.store(first, from: source)
        try await cache.store(second, from: source)
        let items = await cache.list()
        XCTAssertEqual(items, [second])
        XCTAssertFalse(cache.available(first))
    }
}
