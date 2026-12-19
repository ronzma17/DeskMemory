import XCTest
import UniformTypeIdentifiers
@testable import DeskMemory

final class TransferInboxTests: XCTestCase {
    private func file(_ id: String) -> DropFile {
        DropFile(id: id, name: "报价.txt", size: 3, ts: 1)
    }

    func testUnreadMetadataAndEdits() {
        var state = InboxState()
        state.replace([file("prior")], visible: false)
        XCTAssertTrue(state.unread.isEmpty)
        state.replace([file("prior"), file("first")], visible: false)
        state.replace([file("second"), file("prior"), file("first")], visible: false)
        XCTAssertEqual(state.unread, ["first", "second"])
        state.replace([file("second"), file("prior")], visible: false)
        XCTAssertEqual(state.unread, ["second"])
        state.read()
        state.replace([file("third"), file("second")], visible: true)
        XCTAssertTrue(state.unread.isEmpty)
        state.replace([], visible: false)
        state.replace([file("prior")], visible: false)
        XCTAssertEqual(state.unread, ["prior"])
    }

    func testUnreadFilesSurviveRestartWithoutSavingNamesOrIDs() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: url) }
        let old = file("previous-file-id")
        let files = [old, file("new-file-id")]
        let first = InboxHistory(pair: "first", url: url)
        XCTAssertTrue(first.viewed(in: files).isEmpty)
        first.remember([old])
        let stored = try Data(contentsOf: url)
        XCTAssertNil(stored.range(of: Data(old.id.utf8)))
        XCTAssertNil(stored.range(of: Data(old.name.utf8)))
        let resumed = InboxHistory(pair: "first", url: url)
        var state = InboxState()
        state.replace(files, visible: false, viewed: resumed.viewed(in: files))
        XCTAssertEqual(state.unread, ["new-file-id"])
        XCTAssertTrue(InboxHistory(pair: "other", url: url).viewed(in: files).isEmpty)
        state.replace(files, visible: true)
        resumed.remember(files)
        XCTAssertTrue(state.unread.isEmpty)
        XCTAssertEqual(first.viewed(in: files), Set(files.map(\.id)))
    }

    func testLowerPowerAndFailedRequestsSlowPolling() {
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: false, errors: 0), 3)
        XCTAssertEqual(InboxState.interval(visible: false, lowPower: false, errors: 0), 15)
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: true, errors: 0), 9)
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: false, errors: 2), 12)
        XCTAssertEqual(InboxState.interval(visible: false, lowPower: true, errors: 99), 120)
    }

    @MainActor
    func testSampleSessionNeedsNoPollingOrClipboardAccess() async {
        let connection = Connection()
        connection.demo()
        let inbox = TransferInbox()
        let watch = TransferInbox.Watch(connection, active: true, visible: true)
        XCTAssertFalse(watch.connected)
        await inbox.watch(watch, connection: connection)
        XCTAssertFalse(inbox.state.known)
        XCTAssertFalse(inbox.loading)
        XCTAssertNil(inbox.problem)
    }

    func testTypedFileRepresentationAndSafeTemporaryCleanup() async throws {
        let fm = FileManager.default
        let path = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try Data("abc".utf8).write(to: path)
        defer { try? fm.removeItem(at: path) }
        let source = TransferFile(file("first"), at: path)
        let text = try await source.plainText()
        XCTAssertEqual(text, "abc")
        let staged = try Download(path).stage(named: "报价.txt")
        let local = TransferFile(file("first"), at: staged)
        let item = local.provider()
        XCTAssertEqual(item.suggestedName, "报价.txt")
        XCTAssertTrue(item.hasItemConformingToTypeIdentifier(UTType.plainText.identifier))
        XCTAssertFalse(item.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier))
        let oversized = DropFile(id: "large", name: "报价.txt", size: 1024 * 1024 + 1, ts: 1)
        let big = TransferFile(oversized, at: staged)
        do {
            _ = try await big.plainText()
            XCTFail("Large files must stay file-backed")
        } catch let issue as PhoneError {
            XCTAssertEqual(issue.code, "too_large")
        }
    }

    func testOnlyExplicitFileOrMediaDrops() {
        XCTAssertEqual(TransferDrop.acceptedType([UTType.fileURL.identifier, UTType.pdf.identifier]), .pdf)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.jpeg.identifier]), .jpeg)
        XCTAssertNil(TransferDrop.acceptedType([UTType.url.identifier, UTType.jpeg.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.fileURL.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.plainText.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.data.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([]))
    }
}
