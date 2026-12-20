import XCTest
@testable import DeskMemory

final class AppLockTests: XCTestCase {
    @MainActor
    func testGracePeriodDoesNotExposeSavedRecordsOnColdLaunch() throws {
        let name = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let lock = AppLock(defaults: defaults)
        XCTAssertFalse(lock.requiresUnlock(privateRecords: false, away: nil))
        XCTAssertTrue(lock.requiresUnlock(privateRecords: true, away: nil))
        XCTAssertFalse(lock.requiresUnlock(privateRecords: true, away: .seconds(59)))
        XCTAssertTrue(lock.requiresUnlock(privateRecords: true, away: .seconds(60)))
    }

    @MainActor
    func testEveryOpenRequiresAuthenticationToEnableAndDisable() async throws {
        let name = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let lock = AppLock(defaults: defaults)
        for outcome in [AppLock.Result.failed, .cancelled, .needsPasscode] {
            let result = await lock.setImmediate(true) { outcome }
            XCTAssertEqual(result, outcome)
            XCTAssertFalse(lock.immediate)
        }
        _ = await lock.setImmediate(true) { .verified }
        let next = AppLock(defaults: defaults)
        XCTAssertTrue(next.requiresUnlock(privateRecords: false, away: nil))
        XCTAssertTrue(next.requiresUnlock(privateRecords: true, away: .zero))
        XCTAssertTrue(next.requiresUnlock(privateRecords: false, away: .seconds(1)))
        _ = await next.setImmediate(false) { .cancelled }
        XCTAssertTrue(next.immediate)
        let interrupted = await next.setImmediate(false) {
            next.wentToBackground()
            return .verified
        }
        XCTAssertEqual(interrupted, .cancelled)
        XCTAssertTrue(AppLock(defaults: defaults).immediate)
        _ = await next.setImmediate(false) { .verified }
        XCTAssertFalse(AppLock(defaults: defaults).immediate)
        XCTAssertTrue(next.requiresUnlock(privateRecords: true, away: nil))
    }
}
