import XCTest
@testable import DeskMemory

final class ComputerAliasTests: XCTestCase {
    func testNicknameIsSingleLineAndPreservesUnicode() throws {
        XCTAssertEqual(try ComputerAlias.normalized("  Studio 👩‍💻 台式机 \n"), "Studio 👩‍💻 台式机")
        let atLimit = String(repeating: "👩‍💻", count: ComputerAlias.limit)
        XCTAssertEqual(try ComputerAlias.normalized(atLimit), atLimit)
        for invalid in ["", "   ", "A\nB", "\u{200B}", "Name\u{202E}x", atLimit + "x"] {
            XCTAssertThrowsError(try ComputerAlias.normalized(invalid))
        }
    }

    func testAliasesAreLocalToEachPairAndCanBeReset() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let home = ComputerAlias(pair: "home", directory: folder)
        let work = ComputerAlias(pair: "desk", directory: folder)
        try home.write("  My Mac  ")
        XCTAssertEqual(ComputerAlias(pair: "home", directory: folder).read(), "My Mac")
        XCTAssertNil(work.read())
        try work.write("PC")
        XCTAssertThrowsError(try work.write("   "))
        XCTAssertEqual(work.read(), "PC")
        try home.write(nil)
        try home.write(nil)
        XCTAssertNil(home.read())
        XCTAssertEqual(work.read(), "PC")
    }

    @MainActor
    func testDemoUsesMemoryAndRejectsAnEditFromAnotherSession() throws {
        let connection = Connection()
        connection.demo()
        let original = connection.session?.name
        let mode = connection.modeID
        try connection.renameComputer("  Mac  ", for: mode)
        XCTAssertEqual(connection.computerAlias, "Mac")
        XCTAssertEqual(connection.session?.name, original)
        try connection.renameComputer(nil, for: mode)
        XCTAssertNil(connection.computerAlias)
        try connection.renameComputer("Home", for: mode)
        connection.disconnect()
        connection.demo()
        XCTAssertNil(connection.computerAlias)
        XCTAssertThrowsError(try connection.renameComputer("Someone else", for: mode))
        XCTAssertNil(connection.computerAlias)
    }
}

extension OfflineTests {
    @MainActor
    func testRefreshKeepsNameButReplacingOrRemovingCopyClearsIt() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let channel = String(repeating: "ab", count: 16)
        let opened = try await Snapshot.installCloud(channel: channel, key: key, bytes: first,
                                                     version: "a") { try $0() }
        let home = ComputerAlias(pair: opened.inboxHistory.pair)
        try home.write("My Mac")
        let refreshed = await opened.refresh { _ in (self.replacement, "b") }
        XCTAssertTrue(refreshed)
        let resumed = try await Snapshot.resume()
        let pair = try XCTUnwrap(resumed?.inboxHistory.pair)
        XCTAssertEqual(ComputerAlias(pair: pair).read(), "My Mac")

        let other = try await Snapshot.installCloud(channel: String(repeating: "cd", count: 16),
                                                     key: key, bytes: first, version: "a") { try $0() }
        let work = ComputerAlias(pair: other.inboxHistory.pair)
        XCTAssertNil(home.read())
        XCTAssertNil(work.read())
        try work.write("Work")
        Snapshot.remove()
        XCTAssertNil(work.read())
    }
}
