import XCTest
@testable import DeskMemory

final class ChatSuggestionsTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)

    private func row(_ kind: String, _ title: String, app: String = "", text: String = "",
                     days: Int = 0, done: Bool? = nil) -> Record {
        Record(id: UUID().uuidString, kind: kind, title: title, text: text,
               ts: now.timeIntervalSince1970 - Double(days * 86_400), app: app, image: false, done: done)
    }

    private func suggestions(_ rows: [Record], _ prompts: [String] = [], _ language: AppLanguage = .english) -> [String] {
        var chat = ChatThread()
        chat.turns = prompts.map { ChatTurn(q: $0, answer: "invoice", ts: now.timeIntervalSince1970) }
        return ChatSuggestions.questions(records: rows, threads: [chat], language: language, now: now)
    }

    func testNoFabricatedOrPrivateSuggestions() {
        let rows = [
            row("clip", "Payroll budget", text: "project meeting"),
            row("screen", "Notes", text: "private OCR about a report"),
            row("chat", "Photo of receipt"),
            row("file", "Confidential presentation.pdf"),
            row("file", "Luna.pdf"),
            row("screen", "My API_KEY in Python", app: "Xcode"),
            row("file", "Bank account 123456789.pdf"),
            row("web", "https://example.org/meeting"),
            row("screen", "Invoice for owner@example.org", app: "Excel"),
            row("todo", "Review proposal", done: true),
            row("file", "Expired contract.pdf", days: 31)
        ]
        XCTAssertEqual(suggestions([]), ["What did I work on today?"])
        XCTAssertEqual(suggestions(rows, ["Where is my meeting?", "Find the invoice"]), suggestions([]))
    }

    func testRepeatedQuestionsChangeRankingWithoutCopyingQuestionsOrFilenames() {
        let rows = [row("screen", "Prototype"), row("todo", "Send proposal", done: false),
                    row("file", "Luna invoice.pdf", days: 9)]
        let prompts = ["Where is the invoice for Luna?", "Find Luna’s invoice"]
        let result = suggestions(rows, prompts)
        XCTAssertEqual(result.count, 3)
        XCTAssertEqual(result.first, "What did I work on today?")
        XCTAssertEqual(result.dropFirst().first, "Where is my latest “invoice” file?")
        XCTAssertFalse(result.joined().contains("Luna"))
        XCTAssertFalse(suggestions(rows).joined().contains("invoice"))
        XCTAssertEqual(result, suggestions(rows, prompts))
    }

    func testAdjacentPublicTermsDoNotLeakFilenameOrAppendedWindowText() {
        let result = suggestions([row("file", "Luna quarterly report.pdf"),
                                  row("screen", "期末复习提纲", app: "Zoom")])
        XCTAssertTrue(result.joined().contains("quarterly report"))
        XCTAssertTrue(result.joined().contains("期末复习提纲"))
        XCTAssertFalse(result.joined().contains("Luna"))
        XCTAssertFalse(result.joined().contains("Zoom"))
    }

    func testDuplicateCapturesDoNotFillAllTheSlots() {
        let rows = (0..<500).map { _ in row("screen", "Editor", app: "Xcode") }
        XCTAssertEqual(suggestions(rows).count, 2)
        let more = rows + [row("file", "Code design.pdf"), row("web", "Design gallery")]
        let result = suggestions(more)
        XCTAssertEqual(result.count, 3)
        XCTAssertEqual(result.filter { $0.contains("design") }.count, 1)
        XCTAssertTrue(result.joined().contains("Xcode"))
    }

    func testPersonalizedPromptsResolveInTheActualOfflineIndexInEveryLanguage() {
        let items = [row("todo", "准备报价", done: false), row("screen", "Review", app: "Zoom"),
                     row("web", "航班時刻"), row("file", "Project contract.pdf")]
        let history = OfflineIndex(Archive(created: now.timeIntervalSince1970, name: "Mac", tzOffset: 0,
                                           items: items, images: [:]))
        for language in [AppLanguage.english, .simplified, .traditional] {
            for record in items {
                let questions = suggestions([record], [], language)
                XCTAssertEqual(questions.count, 2)
                guard let query = questions.dropFirst().first else { continue }
                XCTAssertEqual(history.evidence(for: query, now: now).map(\.rowID), [record.rowID], query)
            }
        }
    }
}
