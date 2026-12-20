import XCTest
import UniformTypeIdentifiers
@testable import DeskMemory

final class TransferInboxTests: XCTestCase {
    func testComputerStatusNeedsAReplyAndExpiresEvenWhileARequestIsStuck() {
        let start = ContinuousClock().now
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        var signal = DesktopPresence(start: start)
        XCTAssertEqual(signal.status(at: start), .checking)
        XCTAssertEqual(signal.status(at: start.advanced(by: .seconds(12))), .unavailable)
        signal.observe(nil, now: now, tick: start)
        XCTAssertEqual(signal.status(at: start.advanced(by: .seconds(11))), .checking)
        XCTAssertEqual(signal.status(at: start.advanced(by: .seconds(12))), .offline)
        let reply = start.advanced(by: .seconds(14))
        signal.observe(1_700_000_010, now: now.addingTimeInterval(14), tick: reply)
        XCTAssertEqual(signal.status(at: reply), .online)
        let expiry = start.advanced(by: .seconds(45))
        XCTAssertEqual(signal.deadline, expiry)
        signal.observe(1_700_000_010, now: now, tick: reply.advanced(by: .seconds(2)))
        signal.observe(1_700_000_009, now: now, tick: reply.advanced(by: .seconds(3)))
        XCTAssertEqual(signal.deadline, expiry)
        XCTAssertEqual(signal.status(at: expiry), .offline)
        signal.observe(1_700_000_045, now: now.addingTimeInterval(45), tick: expiry)
        XCTAssertEqual(signal.status(at: expiry), .online)
        signal.failed()
        XCTAssertEqual(signal.status(at: expiry), .unavailable)
        signal.observe(1_700_000_045, now: now.addingTimeInterval(47), tick: expiry.advanced(by: .seconds(2)))
        XCTAssertEqual(signal.status(at: expiry.advanced(by: .seconds(2))), .online)
        XCTAssertEqual(signal.status(at: expiry.advanced(by: .seconds(35))), .offline)
    }

    func testStaleOrFutureComputerSignalDoesNotChangeTheStatus() {
        let instant = ContinuousClock().now
        let now = Date(timeIntervalSince1970: 1_700_000_000)
        var signal = DesktopPresence(start: instant)
        signal.observe(1_699_999_965, now: now, tick: instant)
        signal.observe(1_700_000_006, now: now, tick: instant)
        XCTAssertNil(signal.lastStamp)
        XCTAssertEqual(signal.status(at: instant), .checking)
        XCTAssertEqual(signal.status(at: instant.advanced(by: .seconds(12))), .offline)
    }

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
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: false, errors: 0), 1)
        XCTAssertEqual(InboxState.interval(visible: false, lowPower: false, errors: 0), 15)
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: true, errors: 0), 1)
        XCTAssertEqual(InboxState.interval(visible: true, lowPower: false, errors: 2), 4)
        XCTAssertEqual(InboxState.interval(visible: false, lowPower: true, errors: 99), 120)
    }

    func testTransferFailuresOfferTheRightNextAction() {
        for code in ["cloud_offline", "offline", "busy", "incomplete", "storage", "drive_quota"] {
            let issue = TransferIssue(PhoneError(code))
            XCTAssertEqual(issue.action, .retry)
            XCTAssertFalse(issue.text.isEmpty)
        }
        XCTAssertEqual(TransferIssue(URLError(.timedOut)).action, .retry)
        for code in ["drive_auth", "drive_required", "unauthorized"] {
            XCTAssertEqual(TransferIssue(PhoneError(code)).action, .settings)
        }
        for code in ["too_large", "missing", "invalid", "local_file"] {
            XCTAssertEqual(TransferIssue(PhoneError(code)).action, .none)
        }
    }

    func testColdStartLimitsAndExplicitOldFiles() {
        let now = Date(timeIntervalSince1970: 2_000_000)
        let recent = (0..<12).map { index in
            DropFile(id: String(index), name: "Same.jpg", size: 41, ts: now.timeIntervalSince1970)
        }
        let old = file("old")
        var first = ReceiptPlan()
        first.observe([old] + recent, viewed: [], established: false, local: [], now: now)
        XCTAssertEqual(first.pending, Array(recent.prefix(5)))
        XCTAssertTrue(first.acknowledged([old] + recent).contains(old))
        // Skipped backlog stays manual even after a metadata change.
        first.finish(recent[0])
        first.observe(recent, viewed: [], established: true, local: [], now: now)
        XCTAssertEqual(first.pending, Array(recent[1...4]))

        var resumed = ReceiptPlan()
        resumed.observe(recent, viewed: [recent[0].id], established: true, local: [recent[1]], now: now)
        XCTAssertEqual(resumed.pending, Array(recent[2...]))
        XCTAssertEqual(resumed.acknowledged(recent), Array(recent.prefix(2)))
    }

    func testFullSizeFirstArrivalAndBoundedSessionQueue() {
        let now = Date()
        let movie = DropFile(id: "movie", name: "demo.mov", size: 512 * 1024 * 1024, ts: now.timeIntervalSince1970)
        var plan = ReceiptPlan()
        plan.observe([movie], viewed: [], established: false, local: [], now: now)
        XCTAssertEqual(plan.pending, [movie])
        let large = DropFile(id: "large", name: "x", size: movie.size + 1, ts: movie.ts)
        let invalid = DropFile(id: "invalid", name: "x", size: -1, ts: movie.ts)
        let lots = (0..<120).map { file(String($0)) }
        plan.observe([movie, large, invalid] + lots, viewed: [], established: true, local: [])
        XCTAssertEqual(plan.pending.count, 20)
        XCTAssertEqual(plan.pending.first, movie)
        XCTAssertFalse(plan.pending.contains(large))
        XCTAssertFalse(plan.pending.contains(invalid))
    }

    func testLeavingTheTabAndRestartingWhileReceiving() {
        let saved = file("old"), finished = file("v1"), inProgress = file("v2"), canceled = file("v3")
        let batch = [saved, finished, inProgress, canceled]
        var plan = ReceiptPlan()
        plan.observe([saved], viewed: [saved.id], established: true, local: [saved])
        plan.observe(batch, viewed: [], established: true, local: [saved])
        XCTAssertEqual(plan.pending, [finished, inProgress, canceled])
        plan.finish(finished)
        plan.finish(canceled)
        for _ in 0..<20 {
            plan.observe(batch, viewed: [], established: true, local: [saved, finished])
        }
        XCTAssertEqual(plan.pending, [inProgress])
        let seen = Set(plan.acknowledged(batch).map(\.id))
        var restart = ReceiptPlan()
        restart.observe(batch, viewed: seen, established: true, local: [saved, finished])
        XCTAssertEqual(restart.pending, [inProgress])
        restart.observe([saved, canceled], viewed: seen, established: true, local: [saved, finished])
        XCTAssertTrue(restart.pending.isEmpty)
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

    func testOnlyExplicitFilesOrMediaCanBePastedOrDropped() {
        XCTAssertEqual(TransferDrop.acceptedType([UTType.fileURL.identifier, UTType.pdf.identifier]), .pdf)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.jpeg.identifier]), .jpeg)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.png.identifier]), .png)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.mpeg4Movie.identifier]), .mpeg4Movie)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.zip.identifier]), .zip)
        XCTAssertEqual(TransferDrop.acceptedType([UTType.fileURL.identifier, UTType.plainText.identifier]), .plainText)
        XCTAssertNil(TransferDrop.acceptedType([UTType.url.identifier, UTType.jpeg.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.fileURL.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.plainText.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([UTType.data.identifier]))
        XCTAssertNil(TransferDrop.acceptedType([]))
    }
}
