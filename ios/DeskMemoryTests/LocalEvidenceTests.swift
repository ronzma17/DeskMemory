import XCTest
@testable import DeskMemory

final class LocalEvidenceTests: XCTestCase {
    private let calendar = Calendar(identifier: .gregorian)
    private var now: Date { calendar.date(from: DateComponents(year: 2026, month: 3, day: 9, hour: 12))! }

    private func record(_ id: String, _ kind: String, _ title: String, text: String = "",
                        days: Int = 0, seconds: Double = 0, done: Bool? = nil, turns: [Turn]? = nil) -> Record {
        let date = calendar.date(byAdding: .day, value: days, to: now)!
        return Record(id: id, kind: kind, title: title, text: text,
                      ts: date.timeIntervalSince1970 + seconds, app: "Desk", image: false, done: done, turns: turns)
    }

    private func index(_ items: [Record]) -> OfflineIndex {
        OfflineIndex(Archive(created: now.timeIntervalSince1970, name: "Mac", tzOffset: 0,
                             items: items, images: [:]))
    }

    func testCalendarAndIntentGates() {
        let store = index([
            record("1", "clip", "Copy", text: "报价 1200", days: -1),
            record("2", "clip", "Copy", text: "报价 1900"),
            record("3", "file", "报价.pdf", days: -1),
            record("4", "todo", "Review", done: false),
            record("5", "todo", "Send", done: true)
        ])
        XCTAssertEqual(store.evidence(for: "我昨天复制了什么？", now: now).map(\.id), ["1"])
        XCTAssertEqual(store.evidence(for: "What did I copy today?", now: now).map(\.id), ["2"])
        XCTAssertEqual(store.evidence(for: "帮我找昨天下载的报价文件", now: now).map(\.id), ["3"])
        XCTAssertEqual(store.evidence(for: "今天有哪些未完成的待办事项？", now: now).map(\.id), ["4"])
        XCTAssertEqual(store.evidence(for: "Completed tasks", now: now).map(\.id), ["5"])
        XCTAssertTrue(store.evidence(for: "Yesterday's to-do list", now: now).isEmpty)
        for question in ["What did I work on today?", "我今天做了什么？"] {
            XCTAssertEqual(Set(store.evidence(for: question, now: now).map(\.id)), ["2", "4", "5"], question)
        }
        for question in ["Which documents did I open yesterday?", "我昨天打开了哪些文件？"] {
            XCTAssertEqual(store.evidence(for: question, now: now).map(\.id), ["3"], question)
        }
        XCTAssertTrue(store.evidence(for: "work").isEmpty)
        XCTAssertTrue(store.evidence(for: "open").isEmpty)
    }

    func testLookInsideOCRAndChatAndRejectUnrelatedResults() {
        let store = index([
            record("1", "chat", "Notes", turns: [Turn(q: "Review", answer: "Meeting at Café", ts: 0)]),
            record("2", "screen", "Editor", text: "CMAU0123456 Profile design"),
            record("3", "screen", "Editor", text: "CMAU5555555")
        ])
        XCTAssertEqual(store.evidence(for: "What was in my chat about CAFE?").map(\.id), ["1"])
        XCTAssertEqual(store.evidence(for: "帮我找ＣＭＡＵ０１２３４５６").map(\.id), ["2"])
        XCTAssertEqual(store.evidence(for: "Profile").map(\.id), ["2"])
        for miss in ["", "?", "what was my", "unknownword", "昨天的飞机票", "chat about Paris"] {
            XCTAssertTrue(store.evidence(for: miss, now: now).isEmpty, miss)
        }
    }

    func testBoundedDiverseAndDeduplicated() {
        var rows = (0..<12).map { record(String($0), "screen", "Zoom", text: "report \($0)", seconds: Double($0)) }
        rows += [record("old", "screen", "Zoom", text: "report 11", days: -1),
                 record("chat", "chat", "Report", days: -2), record("todo", "todo", "Read report")]
        let hits = index(rows).evidence(for: "report", now: now)
        XCTAssertEqual(hits.count, 5)
        XCTAssertEqual(Set(hits.prefix(3).map(\.kind)), ["chat", "todo", "screen"])
        XCTAssertTrue(hits.contains { $0.id == "11" })
        XCTAssertFalse(hits.contains { $0.id == "old" })
    }

    func testQuestionExcerptsIncludeDeepMatches() throws {
        let body = String(repeating: "这里是很长的识别文字", count: 200) + " REF012345 deadline Friday"
        let chat = [Turn(q: "Confirmation", answer: "Ref012345 is paid", ts: 0)] +
            (1...5).map { Turn(q: "Later", answer: String(repeating: "z", count: 500), ts: Double($0)) }
        let prompt = try OnDeviceAnswer.prompt("REF012345", sources: [
            record("1", "screen", "Bill", text: body), record("2", "chat", "Notes", turns: chat)
        ])
        XCTAssertTrue(prompt.contains("deadline Friday"))
        XCTAssertTrue(prompt.contains("is paid"))
        XCTAssertLessThan(prompt.utf8.count, 1400)
    }
}
