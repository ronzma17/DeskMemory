import XCTest
@testable import DeskMemory

final class TransferExperienceTests: XCTestCase {
    private let suite = "DeskMemory.TransferExperienceTests." + UUID().uuidString
    private let file = DropFile(id: "private-id", name: "photo.jpg", size: 123, ts: 1)

    override func tearDown() {
        UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        super.tearDown()
    }

    @MainActor
    func testFirstFilePermanentlyDismissesHintEvenAfterInboxEmpties() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        TransferExperience.observeInbox([], in: defaults)
        XCTAssertNil(defaults.object(forKey: TransferExperience.key))
        TransferExperience.observeInbox([file], in: defaults)
        let reopened = try XCTUnwrap(UserDefaults(suiteName: suite))
        TransferExperience.observeInbox([], in: reopened)
        XCTAssertTrue(reopened.bool(forKey: TransferExperience.key))
        XCTAssertEqual(reopened.persistentDomain(forName: suite)?.count, 1)
    }

    @MainActor
    func testOnlyCompletedTransferCountsWhenInboxIsEmpty() async throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let cancelled = Task { @MainActor in TransferExperience.markUsed(in: defaults) }
        cancelled.cancel()
        await cancelled.value
        XCTAssertNil(defaults.object(forKey: TransferExperience.key))
        TransferExperience.markUsed(in: defaults)
        TransferExperience.observeInbox([], in: defaults)
        XCTAssertTrue(defaults.bool(forKey: TransferExperience.key))
    }

    @MainActor
    func testUpgradeCountsOnlyValidNonemptyHistoryBeforeRefreshReplacesIt() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: url) }
        let history = InboxHistory(pair: "old-pair", url: url)
        history.remember([])
        TransferExperience.observeInbox([], history: history, in: defaults)
        try PropertyListEncoder().encode([Data()]).write(to: url)
        TransferExperience.observeInbox([], history: history, in: defaults)
        XCTAssertNil(defaults.object(forKey: TransferExperience.key))
        history.remember([file])
        TransferExperience.observeInbox([], history: history, in: defaults)
        history.remember([])
        TransferExperience.observeInbox([], history: InboxHistory(pair: "new-pair", url: url), in: defaults)
        XCTAssertTrue(defaults.bool(forKey: TransferExperience.key))
    }
}
