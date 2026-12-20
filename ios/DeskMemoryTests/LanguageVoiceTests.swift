import XCTest
import Observation
import Speech
@testable import DeskMemory

final class LanguageVoiceTests: XCTestCase {
    func testPhonePreferencesResolveScriptBeforeRegion() {
        XCTAssertEqual(AppLanguage.preferred(["en-US", "zh-Hant"]), .english)
        XCTAssertEqual(AppLanguage.preferred(["zh-CN"]), .simplified)
        XCTAssertEqual(AppLanguage.preferred(["zh-Hans-HK"]), .simplified)
        XCTAssertEqual(AppLanguage.preferred(["zh_Hant_CN"]), .traditional)
        XCTAssertEqual(AppLanguage.preferred(["zh-TW"]), .traditional)
        XCTAssertEqual(AppLanguage.preferred(["zh-HK"]), .traditional)
        XCTAssertEqual(AppLanguage.preferred(["fr-FR", "zh-Hans"]), .simplified)
        XCTAssertEqual(AppLanguage.preferred([]), .english)
        XCTAssertEqual(AppLanguage.preferred(["fr-FR"]), .english)
    }

    func testChoiceFollowsPhoneUntilExplicitChangeAndSurvivesRelaunch() throws {
        let suite = "test.language." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let preferences = LanguagePreference(defaults: defaults)
        XCTAssertEqual(preferences.selection, .system)
        let refreshed = expectation(description: "Localized controls are invalidated")
        withObservationTracking {
            _ = preferences.selection
        } onChange: {
            refreshed.fulfill()
        }
        preferences.selection = .traditional
        wait(for: [refreshed], timeout: 1)
        XCTAssertEqual(LanguagePreference(defaults: defaults).selection, .traditional)
        preferences.selection = .system
        XCTAssertEqual(LanguagePreference(defaults: defaults).selection, .system)
        defaults.set("retired-language", forKey: AppLanguage.defaultsKey)
        XCTAssertEqual(LanguagePreference(defaults: defaults).selection, .system)
    }

    func testAppCopyAndSpeechUseMatchingLanguages() {
        XCTAssertEqual(AppLanguage.english.text("Language", "语言"), "Language")
        XCTAssertEqual(AppLanguage.simplified.text("Language", "语言"), "语言")
        XCTAssertEqual(AppLanguage.traditional.text("Language", "语言"), "語言")
        XCTAssertEqual(AppLanguage.english.speechIdentifier, "en-US")
        XCTAssertEqual(AppLanguage.simplified.speechIdentifier, "zh-CN")
        XCTAssertEqual(AppLanguage.traditional.speechIdentifier, "zh-TW")
        XCTAssertEqual(AppLanguage.traditional.locale.language.script?.identifier, "Hant")
    }

    @MainActor
    func testOpeningAndClosingChatNeverRequestsAudioOrStartsPlayback() {
        let before = SFSpeechRecognizer.authorizationStatus()
        let voice = ChatVoice()
        voice.toggleSpeech(id: "empty", text: "   \n")
        voice.stop()
        voice.stop()
        XCTAssertFalse(voice.isListening)
        XCTAssertFalse(voice.isRequesting)
        XCTAssertNil(voice.speakingID)
        XCTAssertNil(voice.problem)
        XCTAssertEqual(SFSpeechRecognizer.authorizationStatus(), before)
    }

    func testPermissionPromptsAreIncludedInTheBuiltApp() {
        for key in ["NSCameraUsageDescription", "NSMicrophoneUsageDescription",
                    "NSSpeechRecognitionUsageDescription", "NSFaceIDUsageDescription"] {
            let text = Bundle.main.object(forInfoDictionaryKey: key) as? String
            XCTAssertFalse((text ?? "").isEmpty, key)
        }
    }
}
