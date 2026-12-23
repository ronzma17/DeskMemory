import CryptoKit
import EventKit
import XCTest
@testable import DeskMemory

/// Made-up reminders. Nothing here reads the device or asks for permission.
private final class FakeCalendars: ImportSource {
    var allowed = (reminders: true, events: true)
    var contents = ImportContents(lists: [.init(id: "L", name: "Home", items: [.init(id: "r1", title: "Buy milk")])], done: [],
                                  calendars: [], events: [], from: 0, to: 10)
    var problem: Error?
    var pause: (() async -> Void)?
    private(set) var asked = 0, reads = 0

    func ask() async { asked += 1 }

    func read(since: Date) async throws -> ImportContents {
        reads += 1
        await pause?()
        if let problem { throw problem }
        return contents
    }
}

private struct Sent: Decodable, Equatable {
    struct List: Decodable, Equatable { let items: [[String: String]] }
    let id: String
    let n: Int64
    let off: Bool?
    let lists: [List]?

    init(_ packed: Data) throws {
        self = try JSONDecoder().decode(Sent.self, from: (packed as NSData).decompressed(using: .zlib) as Data)
    }
}

final class PhoneImportTests: XCTestCase {
    private let key = "0123456789abcdef0123456789abcdef"

    // tests/test_phone_import.py reads the same line the way the computer does
    private let wire = ##"{"calendars":[{"color":"#34c759","id":"C1","name":"Home"}],"done":["r9"],"events":[{"cal":0,"end":1798110000,"id":"e1/1798106400","place":"Café","start":1798106400,"title":"Coffee ☕️","url":"https://example.com/a?b=1"},{"cal":0,"day":"2026-12-24","id":"e2","last":"2026-12-26","title":"Trip"}],"from":1766534400,"id":"0123456789abcdef0123456789abcdef","lists":[{"id":"L1","items":[{"due":"2026-12-24","id":"r1","notes":"2 l","priority":1,"repeat":{"days":[2,3,4,5,6],"every":1,"fancy":false,"kind":1},"time":"09:00","title":"Buy milk"},{"at":1798020000,"id":"r2","title":"Call Lee","url":"https://example.com/lee"}],"main":true,"name":"Reminders"}],"n":1,"to":1829606400,"v":1}"##

    func testWhatIsSentIsWhatTheComputerReads() throws {
        let contents = ImportContents(
            lists: [.init(id: "L1", name: "Reminders", main: true, items: [
                .init(id: "r1", title: "Buy milk", notes: "2 l", due: "2026-12-24", time: "09:00", priority: 1,
                      repeat: .init(kind: 1, every: 1, days: [2, 3, 4, 5, 6], fancy: false)),
                .init(id: "r2", title: "Call Lee", at: 1_798_020_000, url: "https://example.com/lee")
            ])],
            done: ["r9"], calendars: [.init(id: "C1", name: "Home", color: "#34c759")],
            events: [
                .init(id: "e1/1798106400", title: "Coffee ☕️", cal: 0, start: 1_798_106_400, end: 1_798_110_000,
                      place: "Café", url: "https://example.com/a?b=1"),
                .init(id: "e2", title: "Trip", cal: 0, day: "2026-12-24", last: "2026-12-26")
            ],
            from: 1_766_534_400, to: 1_829_606_400)
        let packed = try ImportFile(id: key, n: 1, contents: contents).packed()
        XCTAssertEqual(String(decoding: try (packed as NSData).decompressed(using: .zlib) as Data, as: UTF8.self), wire)
        let stopped = try ImportFile(id: key, n: 2).packed()
        XCTAssertEqual(String(decoding: try (stopped as NSData).decompressed(using: .zlib) as Data, as: UTF8.self),
                       #"{"id":"0123456789abcdef0123456789abcdef","n":2,"off":true,"v":1}"#)
        XCTAssertEqual(contents.reminderCount, 2)
        XCTAssertEqual(contents.eventCount, 2)
        XCTAssertNil(ImportContents().reminderCount)
        XCTAssertNil(ImportContents().eventCount)
    }

    func testTooManyEventsKeepsTheOnesClosestToNow() throws {
        let now = Date(timeIntervalSince1970: 1_800_000_000), today = 1_800_000_000, day = 86400
        var contents = ImportContents(events: [], from: today - 365 * day, to: today + 365 * day)
        for i in -300..<300 {
            contents.events?.append(.init(id: UUID().uuidString, title: "Event \(i)", cal: 0,
                                          start: today + i * day, end: today + i * day + 3600))
        }
        // Began long ago and still goes on: it belongs to every day that is left
        contents.events?.insert(.init(id: "long", title: "Term", cal: 0, start: today - 350 * day, end: today + 5 * day), at: 0)
        var fewer = contents
        fewer.keep(100, now: now)
        XCTAssertEqual(fewer.events?.count, 100)
        XCTAssertEqual(fewer.events?.first?.id, "long")
        let from = try XCTUnwrap(fewer.from), to = try XCTUnwrap(fewer.to)
        let inside = try XCTUnwrap(contents.events).filter { ($0.start ?? 0) < to && ($0.end ?? 0) > from }.map(\.id)
        XCTAssertTrue(Set(inside).isSubset(of: try XCTUnwrap(fewer.events).map(\.id)))
        XCTAssertGreaterThan(to - from, 90 * day)
        XCTAssertLessThan(to - from, 110 * day)

        let file = ImportFile(id: key, n: 1, contents: contents)
        let all = try file.packed(now: now).count
        XCTAssertLessThanOrEqual(try file.packed(limit: all / 2, now: now).count, all / 2)
        XCTAssertThrowsError(try file.packed(limit: 100, now: now))
        XCTAssertEqual(try contents.digest(), try { var moved = contents; moved.from = 5; return try moved.digest() }())
        XCTAssertNotEqual(try contents.digest(), try fewer.digest())
    }

    func testOnlyARequestFromTheComputerOpensThePageAgain() {
        var state = ImportState(id: "a", n: 7)
        state.settled = true
        state.hear(ImportAnswer(id: "", ask: "", on: false, n: 0, again: false))
        XCTAssertTrue(state.settled)
        XCTAssertEqual(state.id, "a")               // it just hasn't heard of this one
        state.hear(ImportAnswer(id: "a", ask: "x", on: true, n: 7, again: false), now: Date(timeIntervalSince1970: 50))
        XCTAssertFalse(state.settled)
        XCTAssertEqual(state.arrived, Date(timeIntervalSince1970: 50))
        state.settled = true
        state.hear(ImportAnswer(id: "a", ask: "x", on: true, n: 7, again: false))
        XCTAssertTrue(state.settled)
        XCTAssertEqual(state.arrived, Date(timeIntervalSince1970: 50))
        state.hear(ImportAnswer(id: "a", ask: "", on: false, n: 0, again: false))
        XCTAssertEqual(state, ImportState(over: "a", asked: "x", settled: true))
    }

    func testRemindersKeepTheirDateAndRule() throws {
        let item = EKReminder(eventStore: EKEventStore())
        item.title = "Water the plants"
        XCTAssertEqual(PhoneCalendars.reminder("a", item), .init(id: "a", title: "Water the plants"))
        item.priority = 5
        item.dueDateComponents = DateComponents(calendar: Calendar(identifier: .gregorian), year: 2026, month: 12, day: 24)
        item.addRecurrenceRule(EKRecurrenceRule(recurrenceWith: .weekly, interval: 2, end: nil))
        var found = PhoneCalendars.reminder("a", item)
        XCTAssertEqual(found.due, "2026-12-24")
        XCTAssertNil(found.time)
        XCTAssertNil(found.at)
        XCTAssertEqual(found.priority, 5)
        XCTAssertEqual(found.repeat, .init(kind: 1, every: 2, days: [], fancy: false))

        item.dueDateComponents = DateComponents(calendar: Calendar(identifier: .gregorian),
                                                year: 2026, month: 12, day: 24, hour: 9, minute: 5)
        found = PhoneCalendars.reminder("a", item)
        XCTAssertEqual(found.due, "2026-12-24")
        XCTAssertEqual(found.time, "09:05")
    }

    func testEventsKeepTheirDaysAndHours() throws {
        let calendar = Calendar(identifier: .gregorian)
        let start = try XCTUnwrap(calendar.date(from: DateComponents(year: 2026, month: 12, day: 24, hour: 15)))
        let item = EKEvent(eventStore: EKEventStore())
        item.title = "Coffee"
        item.location = "Café"
        item.startDate = start
        item.endDate = start.addingTimeInterval(3600)
        let timed = try XCTUnwrap(PhoneCalendars.event(item, 2))
        XCTAssertEqual(timed.cal, 2)
        XCTAssertEqual(timed.place, "Café")
        XCTAssertEqual(timed.start, Int(start.timeIntervalSince1970))
        XCTAssertEqual(timed.end, Int(start.timeIntervalSince1970) + 3600)
        XCTAssertNil(timed.day)
        item.isAllDay = true
        item.startDate = calendar.startOfDay(for: start)
        item.endDate = try XCTUnwrap(calendar.date(byAdding: .day, value: 2, to: calendar.startOfDay(for: start)))
        let days = try XCTUnwrap(PhoneCalendars.event(item, 0))
        XCTAssertEqual(days.day, "2026-12-24")
        XCTAssertNil(days.start)
        XCTAssertTrue(["2026-12-25", "2026-12-26"].contains(days.last), "\(days.last ?? "")")
        item.title = "  "
        XCTAssertNil(PhoneCalendars.event(item, 0))
    }
}

/// From the tap to the computer's answer, and what happens on the days after it.
@MainActor
final class PhoneImportFlowTests: XCTestCase {
    private var folder: URL!
    private var file: ImportStateFile!
    private var sent: [Sent] = []
    private var offline = false

    override func setUp() async throws {
        folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        file = ImportStateFile(pair: "pair", directory: folder)
        (sent, offline) = ([], false)
    }

    override func tearDown() async throws { try? FileManager.default.removeItem(at: folder) }

    private let hello = ImportAnswer(id: "", ask: "", on: false, n: 0, again: false)

    private func answer(_ importer: PhoneImport, on: Bool = true, again: Bool = false) -> ImportAnswer {
        ImportAnswer(id: importer.state.id ?? "", ask: "", on: on, n: importer.state.n, again: again)
    }

    /// Like a start of the app: what was heard last is there at once.
    private func opened(_ source: FakeCalendars, _ answer: ImportAnswer?) -> PhoneImport {
        let importer = PhoneImport(source: source)
        importer.open(file, answer: answer) { data in
            if self.offline { throw PhoneError("cloud_offline") }
            self.sent.append(try Sent(data))
        }
        return importer
    }

    private func finish(_ importer: PhoneImport, _ stage: PhoneImport.Stage? = nil) async throws {
        for _ in 0..<500 {
            if importer.work == nil, stage == nil || importer.stage == stage { return }
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTFail("Still at \(importer.stage)")
    }

    func testOneTapThenItFollowsOnItsOwn() async throws {
        let source = FakeCalendars()
        var importer = opened(source, nil)
        XCTAssertFalse(importer.available)          // the computer doesn't know about it yet
        XCTAssertFalse(importer.offered)
        importer.hear(hello)
        XCTAssertTrue(importer.offered)
        importer.setForeground(true)
        XCTAssertNil(importer.work)
        XCTAssertEqual(source.asked, 0)             // only a tap may ask

        importer.start()
        XCTAssertEqual(importer.stage, .reading)
        XCTAssertTrue(importer.hurry)
        try await finish(importer, .waiting)
        XCTAssertEqual(source.asked, 1)
        XCTAssertEqual(sent.map(\.id), [importer.state.id])
        XCTAssertEqual(sent.first?.lists, [.init(items: [["id": "r1", "title": "Buy milk"]])])
        importer.hear(answer(importer))
        XCTAssertEqual(importer.stage, .done)
        XCTAssertFalse(importer.hurry)
        XCTAssertEqual(importer.state.reminders, 1)
        importer.settle()

        // The next day nothing changed, the day after that something did
        let same = answer(importer)
        importer = opened(source, same)
        XCTAssertFalse(importer.offered)
        XCTAssertEqual(importer.stage, .done)
        importer.setForeground(true)
        try await reads(2, source, importer)
        XCTAssertEqual(sent.count, 1)
        source.contents.lists?[0].items = []
        source.contents.done = ["r1"]
        importer = opened(source, same)
        importer.setForeground(true)
        try await reads(3, source, importer)
        XCTAssertEqual(source.asked, 1)
        XCTAssertEqual(sent.map(\.id), [same.id, same.id])
        XCTAssertGreaterThan(sent[1].n, sent[0].n)
        XCTAssertEqual(importer.stage, .done)
    }

    private func reads(_ count: Int, _ source: FakeCalendars, _ importer: PhoneImport) async throws {
        for _ in 0..<500 where source.reads < count { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(source.reads, count)
        try await finish(importer)
    }

    func testTheComputerCanAskForASecondLookButNotForever() async throws {
        let source = FakeCalendars()
        var importer = opened(source, hello)
        importer.start()
        try await finish(importer, .waiting)
        for (look, count) in [(2, 2), (3, 2)] {
            importer = opened(source, answer(importer, again: true))
            importer.setForeground(true)
            try await reads(look, source, importer)
            XCTAssertEqual(sent.count, count)
        }
        XCTAssertGreaterThan(sent[1].n, sent[0].n)
        XCTAssertEqual(sent[1].lists, sent[0].lists)
    }

    func testStoppingOnEitherSideEndsIt() async throws {
        let source = FakeCalendars()
        var importer = opened(source, hello)
        importer.start()
        try await finish(importer, .waiting)
        importer.settle()
        importer.setForeground(true)
        importer.hear(answer(importer, on: false))
        XCTAssertEqual(importer.stage, .start)
        XCTAssertFalse(importer.offered)
        try await ended(importer)               // the file on Drive doesn't keep what was in it
        XCTAssertEqual(sent.map(\.id), [sent[0].id, sent[0].id])
        XCTAssertEqual(sent[1].off, true)
        XCTAssertEqual(source.reads, 1)

        importer.start()
        try await finish(importer, .waiting)
        let second = try XCTUnwrap(importer.state.id)
        XCTAssertNotEqual(second, sent[0].id)
        offline = true
        importer.stop()
        XCTAssertEqual(importer.stage, .start)
        try await finish(importer)
        XCTAssertEqual(importer.state.over, second)     // the computer hears it as soon as there is a connection
        offline = false
        importer = opened(source, hello)
        importer.setForeground(true)
        try await ended(importer)
        XCTAssertEqual(sent.last?.id, second)
        XCTAssertEqual(sent.last?.off, true)
        XCTAssertNil(sent.last?.lists)
        XCTAssertEqual(sent.map(\.n), sent.map(\.n).sorted())
        XCTAssertEqual(source.reads, 2)
    }

    private func ended(_ importer: PhoneImport) async throws {
        for _ in 0..<500 where importer.state.over != nil { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertNil(importer.state.over)
        try await finish(importer)
    }

    func testNothingIsSentWithoutPermission() async throws {
        let source = FakeCalendars()
        source.allowed = (false, false)
        var importer = opened(source, hello)
        importer.start()
        try await finish(importer, .denied)
        XCTAssertTrue(sent.isEmpty)
        // iOS ends the app when someone allows it in Settings. The page is there again and goes on by itself
        source.allowed = (true, false)
        source.contents.events = nil
        importer = opened(source, hello)
        XCTAssertTrue(importer.offered)
        importer.setForeground(true)
        try await reads(1, source, importer)
        XCTAssertEqual(importer.stage, .waiting)
        XCTAssertEqual(source.asked, 1)
        XCTAssertNil(importer.state.events)
        // Not allowed any more later on: nothing looks as if it had been deleted
        source.allowed = (false, false)
        importer.hear(answer(importer))
        importer = opened(source, answer(importer))
        importer.setForeground(true)
        try await finish(importer, .denied)
        XCTAssertEqual(sent.count, 1)
        importer.settle()
        XCTAssertNotNil(importer.state.id)
        XCTAssertFalse(importer.offered)
    }

    func testClosingThePageAfterNoMeansNo() async throws {
        let source = FakeCalendars()
        source.allowed = (false, false)
        let importer = opened(source, hello)
        importer.start()
        try await finish(importer, .denied)
        importer.settle()
        XCTAssertEqual(importer.stage, .start)
        source.allowed = (true, true)
        importer.setForeground(true)
        try await finish(importer)
        XCTAssertEqual(source.reads, 0)
    }

    func testAFailedImportCanBeTriedAgain() async throws {
        let source = FakeCalendars()
        offline = true
        let importer = opened(source, hello)
        importer.start()
        try await finish(importer, .failed(PhoneError("cloud_offline").localizedDescription))
        offline = false
        importer.start()
        try await finish(importer, .waiting)
        XCTAssertEqual(sent.count, 1)
        importer.hear(answer(importer))
        // Later on a failed look isn't worth a message
        source.problem = PhoneError("incomplete")
        let again = opened(source, answer(importer))
        again.setForeground(true)
        try await reads(3, source, again)
        XCTAssertEqual(again.stage, .done)
    }

    func testAnotherPairingNeverGetsWhatWasRead() async throws {
        let source = FakeCalendars()
        let importer = opened(source, hello)
        source.pause = { try? await Task.sleep(for: .milliseconds(100)) }
        importer.start()
        for _ in 0..<500 where source.reads == 0 { try await Task.sleep(for: .milliseconds(1)) }
        let work = importer.work
        importer.close()
        await work?.value
        XCTAssertTrue(sent.isEmpty)
        XCTAssertEqual(importer.stage, .start)
        XCTAssertFalse(importer.available)
        XCTAssertNil(ImportStateFile(pair: "other", directory: folder).load())
        XCTAssertNotNil(file.load()?.id)
        file.remove()
        XCTAssertNil(file.load())
    }

    func testDemoNeedsNoComputer() async throws {
        let importer = PhoneImport(source: FakeCalendars())
        importer.openDemo(DemoCalendars())
        XCTAssertTrue(importer.available)
        XCTAssertFalse(importer.offered)
        importer.start()
        try await finish(importer, .done)
        XCTAssertEqual(importer.state.reminders, 5)
        XCTAssertEqual(importer.state.events, 3)
        importer.stop()
        try await finish(importer)
        XCTAssertEqual(importer.stage, .start)
        importer.close()
        XCTAssertFalse(importer.available)
    }
}

// MARK: With a pairing

/// Keeps what would go to Google Drive.
private final class ImportFixtureProtocol: URLProtocol {
    static let name = "dm1-" + String(repeating: "a", count: 32) + "-iw"
    static var body = Data()

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let url = request.url!
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        var reply: [String: Any]?
        switch (request.httpMethod, url.path) {
        case ("GET", "/drive/v3/files") where items.contains(URLQueryItem(name: "q", value: "trashed = false and name = '\(Self.name)'")):
            reply = ["files": [["id": "mine", "name": Self.name, "version": "1", "size": "100"]]]
        case ("PATCH", "/upload/drive/v3/files/mine"):
            Self.body = request.httpBody ?? Data()
            if let stream = request.httpBodyStream {
                stream.open()
                var buffer = [UInt8](repeating: 0, count: 4096)
                while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 { Self.body.append(contentsOf: buffer[..<count]) }
                stream.close()
            }
            reply = ["id": "mine", "name": Self.name, "size": String(Self.body.count)]
        default: break
        }
        let response = HTTPURLResponse(url: url, statusCode: reply == nil ? 400 : 200, httpVersion: "HTTP/1.1", headerFields: [:])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: try! JSONSerialization.data(withJSONObject: reply ?? [:]))
        client?.urlProtocolDidFinishLoading(self)
    }
}

private func feed(_ revision: Int, _ outside: String = "") -> Data {
    Data(#"{"v":1,"rev":\#(revision),"acks":{},"items":[]\#(outside)}"#.utf8)
}

extension PhoneImportTests {
    func testFileIsSealedUnderItsOwnName() async throws {
        let http = DriveTransport.makeSession(protocols: [ImportFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let secret = Data((0..<32).map { UInt8($0) }), packed = try ImportFile(id: key, n: 1).packed()
        try await PhoneDrive(channel: String(repeating: "a", count: 32), key: secret, token: "sample", http: http).writeImport(packed)
        XCTAssertNil(ImportFixtureProtocol.body.range(of: packed))
        XCTAssertEqual(try AES.GCM.open(AES.GCM.SealedBox(combined: ImportFixtureProtocol.body), using: SymmetricKey(data: secret),
                                        authenticating: Data(ImportFixtureProtocol.name.utf8)), packed)
    }

    func testTheComputersAnswerComesWithItsToDos() throws {
        let old = try TodoState().receiving(feed(1), version: "1")
        XCTAssertNil(old.outside)
        let state = try old.receiving(feed(2, #","outside":{"id":"a","ask":"b","on":true,"n":1798000000000,"again":false}"#), version: "2")
        XCTAssertEqual(state.outside, ImportAnswer(id: "a", ask: "b", on: true, n: 1_798_000_000_000, again: false))
        XCTAssertEqual(try JSONDecoder().decode(TodoState.self, from: JSONEncoder().encode(state)).outside, state.outside)
        XCTAssertNil(try state.receiving(feed(3), version: "3").outside)
    }

    func testPhoneSaysWhatItNeedsThePermissionFor() {
        for key in ["NSRemindersFullAccessUsageDescription", "NSCalendarsFullAccessUsageDescription"] {
            XCTAssertNotNil(Bundle.main.object(forInfoDictionaryKey: key), key)
        }
    }
}

extension PhoneImportFlowTests {
    func testOnlyAPairedPhoneOrTheDemoHasIt() {
        let connection = Connection()
        XCTAssertFalse(connection.importer.available)
        connection.demo()
        XCTAssertTrue(connection.importer.available)
        connection.disconnect()
        XCTAssertFalse(connection.importer.available)
    }
}

extension OfflineTests {
    @MainActor
    func testImportGoesOnAfterSigningInAgainButNotWithAnotherComputer() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let pair = String(repeating: "7f", count: 16)
        let opened = try await Snapshot.installCloud(channel: pair, key: key, bytes: first, version: "a") { try $0() }
        try opened.commitTodos(opened.todos.receiving(feed(1), version: "1"))
        opened.importFile.save(ImportState(id: "mine", n: 3))
        let same = try await Snapshot.installCloud(channel: pair, key: key, bytes: replacement, version: "b") { try $0() }
        XCTAssertEqual(same.importFile.load(), ImportState(id: "mine", n: 3))
        XCTAssertNil(opened.importFile.load())
        let other = try await Snapshot.installCloud(channel: String(repeating: "9", count: 32), key: key,
                                                    bytes: first, version: "c") { try $0() }
        XCTAssertNil(other.importFile.load())
        XCTAssertNil(same.importFile.load())
    }
}

/// Through the real Reminders and Calendar, with made-up entries that are deleted again.
/// ios/test-simulator.sh allows both in its own simulator. Everywhere else this is skipped.
final class PhoneCalendarsTests: XCTestCase {
    private let gregorian = Calendar(identifier: .gregorian)

    /// Either the moment itself, or the day and time on this iPhone's clock.
    private func moment(_ item: ImportContents.Reminder?) throws -> Int {
        if let at = item?.at { return at }
        let day = try XCTUnwrap(item?.due).split(separator: "-").compactMap { Int($0) }
        let time = try XCTUnwrap(item?.time).split(separator: ":").compactMap { Int($0) }
        let parts = DateComponents(year: day[0], month: day[1], day: day[2], hour: time[0], minute: time[1])
        return Int(try XCTUnwrap(gregorian.date(from: parts)).timeIntervalSince1970)
    }

    func testReadsTheRealRemindersAndCalendar() async throws {
        let source = PhoneCalendars(), store = EKEventStore()
        try XCTSkipUnless(source.allowed.reminders && source.allowed.events, "Allow Reminders and Calendar first")
        func folder(_ type: EKEntityType, _ usual: EKCalendar?) throws -> EKCalendar {
            let made = EKCalendar(for: type, eventStore: store)
            made.title = "DeskMemory Test"
            made.cgColor = CGColor(red: 1, green: 0, blue: 0, alpha: 1)
            made.source = try XCTUnwrap(usual?.source ?? store.sources.first { $0.sourceType == .local }, "\(store.sources)")
            try store.saveCalendar(made, commit: true)
            addTeardownBlock { try? store.removeCalendar(made, commit: true) }
            return made
        }
        let list = try folder(.reminder, store.defaultCalendarForNewReminders())
        let calendar = try folder(.event, store.defaultCalendarForNewEvents)

        var real: [String: EKReminder] = [:]
        func remind(_ title: String, _ due: DateComponents? = nil, _ edit: (EKReminder) -> Void = { _ in }) throws {
            let item = EKReminder(eventStore: store)
            item.title = title
            item.calendar = list
            item.dueDateComponents = due
            edit(item)
            try store.save(item, commit: true)
            real[title] = item
        }
        let morning = DateComponents(calendar: gregorian, year: 2026, month: 12, day: 24, hour: 9, minute: 5)
        var theirs = morning
        theirs.timeZone = TimeZone(identifier: "Asia/Shanghai")
        try remind("Someday")
        try remind("That day", DateComponents(calendar: gregorian, year: 2026, month: 12, day: 24))
        try remind("That morning", morning)
        try remind("Their morning", theirs)
        try remind("Every Thursday", morning) {
            $0.notes = "Two\nlines"
            $0.priority = 1
            $0.addRecurrenceRule(EKRecurrenceRule(
                recurrenceWith: .weekly, interval: 1, daysOfTheWeek: [EKRecurrenceDayOfWeek(.thursday)], daysOfTheMonth: nil,
                monthsOfTheYear: nil, weeksOfTheYear: nil, daysOfTheYear: nil, setPositions: nil, end: nil))
        }
        try remind("Finished") { $0.isCompleted = true }

        let today = gregorian.startOfDay(for: .now)
        func at(_ day: Int, _ hour: Int) throws -> Date {
            try XCTUnwrap(gregorian.date(byAdding: DateComponents(day: day, hour: hour), to: today))
        }
        func plan(_ title: String, _ from: Date, _ to: Date, _ edit: (EKEvent) -> Void) throws {
            let item = EKEvent(eventStore: store)
            item.title = title
            item.calendar = calendar
            item.startDate = from
            item.endDate = to
            edit(item)
            try store.save(item, span: .futureEvents, commit: true)
        }
        try plan("Coffee", at(1, 15), at(1, 16)) {
            $0.location = "Café"
            $0.url = URL(string: "https://example.com/coffee")
        }
        try plan("Hike", at(2, 0), at(3, 12)) { $0.isAllDay = true }
        try plan("Standup", at(1, 9), at(1, 10)) {
            $0.addRecurrenceRule(EKRecurrenceRule(recurrenceWith: .daily, interval: 1, end: EKRecurrenceEnd(occurrenceCount: 3)))
        }

        await source.ask()                          // allowed already, so nothing is asked
        let lately = Date.now.addingTimeInterval(-86400), found = try await source.read(since: lately)
        print("IMPORT", String(decoding: try ImportFile.encoder.encode(ImportFile(id: "sample", n: 1, contents: found)), as: UTF8.self))
        func open(_ contents: ImportContents) throws -> [ImportContents.Reminder] {
            try XCTUnwrap(contents.lists?.first { $0.id == list.calendarIdentifier }).items
        }
        let items = Dictionary(try open(found).map { ($0.title, $0) }, uniquingKeysWith: { first, _ in first })
        func raw(_ title: String) -> String {
            let item = (real[title]?.calendarItemIdentifier).flatMap { EKEventStore().calendarItem(withIdentifier: $0) } as? EKReminder
            return "\(title): \(item?.dueDateComponents as Any), item in \(item?.timeZone as Any), read as \(items[title] as Any)"
        }
        XCTAssertEqual(try open(found).map(\.title).sorted(),
                       ["Every Thursday", "Someday", "That day", "That morning", "Their morning"])
        XCTAssertEqual(items["Someday"]?.id, real["Someday"]?.calendarItemExternalIdentifier)
        XCTAssertNil(items["Someday"]?.due, raw("Someday"))
        XCTAssertEqual(items["That day"]?.due, "2026-12-24", raw("That day"))
        XCTAssertNil(items["That day"]?.time, raw("That day"))
        XCTAssertNil(items["That day"]?.at, raw("That day"))
        let nine = Int(try XCTUnwrap(gregorian.date(from: morning)).timeIntervalSince1970)
        XCTAssertEqual(try moment(items["That morning"]), nine, raw("That morning"))
        XCTAssertEqual(try moment(items["Their morning"]), 1_798_074_300, raw("Their morning"))
        XCTAssertEqual(try moment(items["Every Thursday"]), nine, raw("Every Thursday"))
        XCTAssertEqual(items["Every Thursday"]?.repeat, .init(kind: 1, every: 1, days: [5], fancy: false))
        XCTAssertEqual(items["Every Thursday"]?.notes, "Two\nlines")
        XCTAssertEqual(items["Every Thursday"]?.priority, 1)
        XCTAssertEqual(found.done?.contains(real["Finished"]?.calendarItemExternalIdentifier ?? ""), true, "\(found.done ?? [])")

        let number = try XCTUnwrap(found.calendars?.firstIndex { $0.id == calendar.calendarIdentifier })
        XCTAssertEqual(found.calendars?[number].color, "#ff0000")
        let events = (found.events ?? []).filter { $0.cal == number }
        XCTAssertEqual(events.map(\.title).sorted(), ["Coffee", "Hike", "Standup", "Standup", "Standup"], "\(events)")
        XCTAssertEqual(Set(events.filter { $0.title == "Standup" }.map(\.id)).count, 1)
        let coffee = events.first { $0.title == "Coffee" }, hike = events.first { $0.title == "Hike" }
        XCTAssertEqual(coffee?.start, Int(try at(1, 15).timeIntervalSince1970))
        XCTAssertEqual(coffee?.end, Int(try at(1, 16).timeIntervalSince1970))
        XCTAssertEqual(coffee?.place, "Café")
        XCTAssertEqual(coffee?.url, "https://example.com/coffee")
        let days = try [at(2, 0), at(3, 0)].map { date -> String in
            let parts = gregorian.dateComponents([.year, .month, .day], from: date)
            return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
        }
        XCTAssertEqual([hike?.day, hike?.last], days, "\(hike as Any)")

        // Nothing changed: nothing to send. A new simulator may still be adding calendars of its own.
        var same = found, calm = false
        for _ in 0..<5 where !calm {
            let next = try await source.read(since: lately)
            calm = try next.digest() == same.digest()
            print("IMPORT", calm, String(decoding: try ImportFile.encoder.encode(next), as: UTF8.self))
            same = next
        }
        XCTAssertTrue(calm, "Every read is different")
        // Two are finished, and one of them comes back next week.
        for title in ["Someday", "Every Thursday"] {
            let item = try XCTUnwrap(real[title])
            item.isCompleted = true
            try store.save(item, commit: true)
        }
        let next = try await source.read(since: lately), left = try open(next)
        XCTAssertEqual(left.map(\.title).sorted(), ["Every Thursday", "That day", "That morning", "Their morning"], "\(next.done ?? [])")
        XCTAssertEqual(next.done?.contains(items["Someday"]?.id ?? ""), true, "\(next.done ?? [])")
        let week = left.first { $0.title == "Every Thursday" }
        XCTAssertEqual(try moment(week), nine + 7 * 86400, "\(week as Any), before \(items["Every Thursday"]?.id ?? "")")
    }
}
