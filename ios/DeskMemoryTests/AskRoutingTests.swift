import XCTest
@testable import DeskMemory

final class AskRoutingTests: XCTestCase {
    private let haiku = "claude-haiku-5-5", lite = "gemini-3.5-flash-lite"
    private let flash = "gemini-3.8-flash", sonnet = "claude-sonnet-5-5"
    private let carbon = "gemini-4-carbon", opus = "claude-opus-5-5"
    private var models: [String] { [haiku, lite, flash, sonnet, carbon, opus] }

    func testStartingLevelUsesTheComputersGroupOnlyWhenAvailable() {
        XCTAssertEqual(AskMode.starting(desktop: sonnet, models: models), .fixed(.medium))
        XCTAssertEqual(AskMode.starting(desktop: "auto", models: models), .automatic)
        XCTAssertEqual(AskMode.starting(desktop: opus, models: [haiku, flash]), .automatic)
        XCTAssertEqual(AskMode.starting(desktop: nil, models: models), .automatic)
        XCTAssertNil(AskLevel.initial(fallback: flash, models: ["auto", "unknown"]))
    }

    func testGlobalAutoCanVaryLevelsButExplicitLevelsAreNeverReassigned() {
        func pick(_ q: String) -> AskLevel? {
            AskMode.automatic.levels(question: q, fileCount: 0, fallback: flash, models: models).first
        }
        XCTAssertEqual(pick("发票在哪"), .light)
        XCTAssertEqual(pick("Summarize the meeting"), .medium)
        XCTAssertEqual(pick("分析所有的合同"), .complex)
        XCTAssertEqual(pick("Hi"), .medium)
        XCTAssertEqual(AskMode.fixed(.light).levels(question: "分析", fileCount: 3, fallback: carbon, models: models),
                       [.light])
        XCTAssertEqual(AskMode.automatic.levels(question: "分析", fileCount: 0, fallback: carbon, models: [lite]),
                       [.light])
    }

    func testAutoRespondsToQuestionAndAttachmentButStaysInLevel() {
        let photo = ChatAttachment(name: "photo.jpg", mimeType: "image/jpeg", data: Data(), text: "receipt")
        func pick(_ level: AskLevel, _ question: String, files: [ChatAttachment] = []) -> String? {
            level.resolve(models: models, manual: [], choice: "auto", question: question, attachments: files)
        }
        XCTAssertEqual(pick(.light, "发票在哪？"), haiku)
        XCTAssertEqual(pick(.light, "总结所有发票"), lite)
        XCTAssertEqual(pick(.light, "Receipt?", files: [photo]), lite)
        XCTAssertEqual(pick(.medium, "Weekly recap"), flash)
        XCTAssertEqual(pick(.medium, "Draft an email"), sonnet)
        XCTAssertEqual(pick(.complex, "逐步推理"), opus)
        XCTAssertEqual(pick(.complex, "逐步推理", files: [photo]), carbon)
        for level in AskLevel.allCases {
            for q in ["", "debug", "Find all my files", "撰寫週報", "总结所有记录"] {
                let id = pick(level, q) ?? ""
                XCTAssertEqual(AskLevel.containing(id), level)
                XCTAssertNotEqual(id, "auto")
            }
        }
    }

    func testManualOnlyFlagsAndAccountChangesCannotTriggerACrossLevelFallback() {
        func pick(_ level: AskLevel, _ choice: String, _ allowed: [String]) -> String? {
            level.resolve(models: allowed, manual: [sonnet, opus], choice: choice,
                          question: "draft and debug", attachments: [])
        }
        XCTAssertEqual(pick(.light, lite, models), lite)
        XCTAssertEqual(pick(.medium, "auto", models), flash)
        XCTAssertEqual(pick(.complex, "auto", models), carbon)
        XCTAssertEqual(pick(.complex, opus, models), opus)
        XCTAssertNil(pick(.complex, opus, [carbon]))
        XCTAssertNil(pick(.light, carbon, models))
        XCTAssertNil(pick(.medium, "auto", [sonnet]))
        XCTAssertNil(pick(.complex, "auto", [haiku, lite]))
        XCTAssertNil(pick(.light, "auto", []))
    }
}
