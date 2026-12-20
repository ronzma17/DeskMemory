import Observation
import XCTest
@testable import DeskMemory

final class AskPreferencesTests: XCTestCase {
    private let suite = "DeskMemory.AskPreferencesTests." + UUID().uuidString
    private let user = "reader@example.test"
    private let haiku = "claude-haiku-5-5"
    private let sonnet = "claude-sonnet-5-5"
    private let opus = "claude-opus-5-5"
    private let lite = "gemini-3.5-flash-lite"
    private let flash = "gemini-3.8-flash"
    private let carbon = "gemini-4-carbon"
    private let argon = "gemini-4-argon"

    override func tearDown() {
        UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        super.tearDown()
    }

    func testDesktopGroupsRespectAccountOrderAndPreferCarbonOverItsAlias() {
        let models = ["auto", "", argon, lite, sonnet, "unknown", lite, carbon, haiku, flash, opus, carbon]
        XCTAssertEqual(AskLevel.allCases, [.light, .medium, .complex])
        XCTAssertEqual(AskLevel.light.available(in: models), [lite, haiku])
        XCTAssertEqual(AskLevel.medium.available(in: models), [sonnet, flash])
        XCTAssertEqual(AskLevel.complex.available(in: models), [carbon, opus])
        XCTAssertEqual(AskLevel.complex.available(in: [opus, argon, argon]), [opus, argon])
        XCTAssertEqual(AskLevel.containing(argon), .complex)
        XCTAssertNil(AskLevel.containing("auto"))
        XCTAssertNil(AskLevel.containing("unknown"))
    }

    @MainActor
    func testChoicesSurviveRelaunchPerAccountAndLevelWithoutStoringEmail() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let preferences = AskPreferences(defaults: defaults)
        let models = [haiku, lite, sonnet, carbon]
        let other = "other@example.test"
        let refreshed = expectation(description: "The menu observes the preference change")
        withObservationTracking {
            XCTAssertEqual(preferences.choice(for: .light, account: user, models: models), "auto")
        } onChange: {
            refreshed.fulfill()
        }
        preferences.set(haiku, for: .light, account: "  READER@Example.test\n", models: models)
        wait(for: [refreshed], timeout: 1)
        preferences.set(sonnet, for: .medium, account: user, models: models)
        XCTAssertEqual(preferences.choice(for: .light, account: other, models: models), "auto")
        preferences.set(lite, for: .light, account: other, models: models)
        let reopened = AskPreferences(defaults: defaults)
        XCTAssertEqual(reopened.choice(for: .light, account: user, models: models), haiku)
        XCTAssertEqual(reopened.choice(for: .light, account: other, models: models), lite)
        XCTAssertEqual(reopened.choice(for: .medium, account: user, models: models), sonnet)
        let domain = try XCTUnwrap(defaults.persistentDomain(forName: suite))
        let stored = try JSONSerialization.data(withJSONObject: domain)
        XCTAssertFalse(String(decoding: stored, as: UTF8.self).contains("@"))
        reopened.set("auto", for: .light, account: user, models: models)
        let reset = AskPreferences(defaults: defaults)
        XCTAssertEqual(reset.choice(for: .light, account: user, models: models), "auto")
        XCTAssertEqual(reset.choice(for: .light, account: other, models: models), lite)
        XCTAssertEqual(reset.choice(for: .medium, account: user, models: models), sonnet)
    }

    @MainActor
    func testInvalidAndUnavailableModelsNeverOverrideAnEligibleChoice() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let preferences = AskPreferences(defaults: defaults)
        let models = [haiku, sonnet, argon, carbon, opus, "unknown"]
        preferences.set(haiku, for: .light, account: " ", models: models)
        XCTAssertEqual(preferences.choice(for: .light, account: "", models: models), "auto")
        preferences.set(haiku, for: .light, account: user, models: models)
        for id in [lite, sonnet, "unknown", ""] {
            preferences.set(id, for: .light, account: user, models: models)
        }
        XCTAssertEqual(preferences.choice(for: .light, account: user, models: [lite]), "auto")
        XCTAssertEqual(preferences.choice(for: .light, account: user, models: []), "auto")
        XCTAssertEqual(preferences.choice(for: .light, account: user, models: models + [lite]), haiku)
        preferences.set(argon, for: .complex, account: user, models: [argon])
        XCTAssertEqual(preferences.choice(for: .complex, account: user, models: [argon]), argon)
        XCTAssertEqual(preferences.choice(for: .complex, account: user, models: models), "auto")
    }
}
