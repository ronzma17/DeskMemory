import XCTest
import UIKit
@testable import DeskMemory

final class DemoTests: XCTestCase {
    func testFavoritesReuseSearchAndTimelineRecords() {
        let favorites = Demo.list(kind: "favorite", q: "", day: "", cursor: "").items
        XCTAssertEqual(favorites.map(\.id), ["outline", "pdf"])
        XCTAssertEqual(favorites.map(\.kind), ["screen", "file"])
        XCTAssertEqual(Demo.list(kind: "timeline", q: "", day: Demo.session.today, cursor: "").items.first,
                       favorites.first)
        let query = wording("before Friday", "周五前")
        XCTAssertEqual(Demo.list(kind: "favorite", q: query, day: "", cursor: "").items.map(\.id), ["outline"])
    }

    func testPagingAndAllCategories() throws {
        let first = Demo.list(kind: "all", q: "", day: "", cursor: "")
        XCTAssertFalse(first.next.isEmpty)
        let last = Demo.list(kind: "all", q: "", day: "", cursor: first.next)
        XCTAssertTrue(last.next.isEmpty)
        let rows = first.items + last.items
        XCTAssertEqual(rows.count, Set(rows.map(\.rowID)).count)
        XCTAssertEqual(Set(rows.map(\.kind)), ["screen", "chat", "clip", "file", "web", "todo"])
        XCTAssertEqual(rows.map(\.ts), rows.map(\.ts).sorted(by: >))
        let chat = try XCTUnwrap(rows.first { $0.kind == "chat" })
        XCTAssertEqual(Demo.detail(chat).turns?.count, 2)
        let todos = rows.filter { $0.kind == "todo" }
        XCTAssertEqual(Set(todos.compactMap(\.done)), [true, false])
        let clips = rows.filter { $0.kind == "clip" }
        XCTAssertEqual(Set(clips.map(\.image)), [true, false])
    }

    func testSearchAndSampleAnswers() throws {
        let pdf = Demo.list(kind: "file", q: "résumé", day: "", cursor: "")
        XCTAssertEqual(pdf.items.first?.title, "Résumé.pdf")
        let today = Demo.list(kind: "timeline", q: "", day: Demo.session.today, cursor: "")
        let result = Demo.ask("What did I work on today?")
        XCTAssertFalse(result.model.isEmpty)
        XCTAssertFalse(result.sources.isEmpty)
        XCTAssertEqual(today.items.count, 3)
        XCTAssertEqual(result.sources.first, today.items.first)
        let bills = Demo.list(kind: "all", q: "87.40", day: "", cursor: "")
        XCTAssertEqual(bills.items.map(\.id), ["bill"])
        let yesterday = Demo.ask("昨天打开了哪些文件？")
        XCTAssertEqual(yesterday.sources.first?.title, "Résumé.pdf")
        XCTAssertNotEqual(yesterday.sources, today.items)
    }

    @MainActor
    func testDemoImagesAreBundled() throws {
        for kind in ["screen", "clip"] {
            let page = Demo.list(kind: kind, q: "", day: "", cursor: "")
            let images = page.items.filter(\.image)
            XCTAssertFalse(images.isEmpty)
            for item in images {
                let large = try XCTUnwrap(UIImage(data: Demo.image(item, thumb: false)))
                let small = try XCTUnwrap(UIImage(data: Demo.image(item, thumb: true)))
                XCTAssertLessThanOrEqual(small.size.width, large.size.width)
                XCTAssertGreaterThan(large.size.width, 0)
            }
        }
    }
}
