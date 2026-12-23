import Combine
import CryptoKit
import EventKit
import Foundation
import os

// One tap sends the open reminders and the calendar of this iPhone to the paired computer. After that,
// whatever changed goes along whenever DeskMemory is opened. Nothing is ever written to Reminders or Calendar.
// The computer's side is deskmemory/phone_import.py.

/// What the computer knows about it. Comes with its to-dos (TodoState).
struct ImportAnswer: Codable, Equatable {
    let id: String          // the connection it heard of last
    let ask: String         // new when someone clicked Import on the computer
    let on: Bool            // it goes on. false: stopped or taken back on the computer
    let n: Int64            // the newest update it has
    let again: Bool         // something is gone. One more look tells whether it was deleted or still loading
}

/// Where this pairing stands. Only counts and a digest, none of the contents.
struct ImportState: Codable, Equatable {
    var id: String?         // this connection, new with every tap on Import. nil = none
    var n: Int64 = 0        // the update that was sent last
    var digest: Data?       // of what was in it. nil = nothing was sent yet
    var twice = false       // the same contents were sent a second time
    var reminders: Int?     // how many were in it. nil = not allowed
    var events: Int?
    var confirmed: Int64 = 0
    var arrived: Date?      // when we heard that the computer has it
    var over: String?       // a connection that ended. Its file still has to be replaced by one that only says so
    var asked = ""          // the last time the computer asked
    var settled = false     // someone has seen the page, so it doesn't open by itself any more

    mutating func hear(_ answer: ImportAnswer, now: Date = .now) {
        if !answer.ask.isEmpty, answer.ask != asked {
            asked = answer.ask
            settled = false
        }
        guard let id, id == answer.id else { return }
        guard answer.on else { return end() }
        if answer.n > confirmed {
            confirmed = answer.n
            arrived = now
        }
    }

    /// Stopped, here or on the computer.
    mutating func end() { self = ImportState(over: id ?? over, asked: asked, settled: settled) }

    /// Whether these contents have to be sent.
    func sends(_ found: Data, _ answer: ImportAnswer?) -> Bool {
        if found != digest { return true }
        guard let answer, answer.id == id, answer.on, answer.again, answer.n >= n else { return false }
        return !twice       // a third time wouldn't tell the computer anything new
    }
}

/// Next to the offline copy it belongs to, and deleted with it (LocalCopy.clearKey).
struct ImportStateFile {
    private let url: URL

    init(pair: String, directory: URL = InboxHistory.file.deletingLastPathComponent()) {
        let id = SHA256.hash(data: Data(pair.utf8)).map { String(format: "%02x", $0) }.joined()
        url = directory.appendingPathComponent("import-" + id)
    }

    func load() -> ImportState? {
        (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(ImportState.self, from: $0) }
    }

    func save(_ state: ImportState) {
        try? JSONEncoder().encode(state).write(to: url, options: [.atomic, .completeFileProtection])
    }

    func remove() { try? FileManager.default.removeItem(at: url) }
}

/// What is on this iPhone. nil = not allowed, which isn't the same as empty.
struct ImportContents: Encodable, Equatable {
    struct Rule: Encodable, Equatable {
        let kind, every: Int            // EKRecurrenceFrequency
        let days: [Int]                 // 1 = Sunday
        let fancy: Bool                 // there is more to it than this
    }
    struct Reminder: Encodable, Equatable {
        let id, title: String
        var notes: String?
        var due: String?                // 2026-12-24, and 09:00 if it has a time
        var time: String?
        var at: Int?                    // instead of both when it belongs to a time zone
        var priority: Int?
        var `repeat`: Rule?
        var url: String?
    }
    struct ReminderList: Encodable, Equatable {
        let id, name: String
        var main: Bool?
        var items: [Reminder] = []
    }
    struct EventCalendar: Encodable, Equatable {
        let id, name, color: String
    }
    struct Event: Encodable, Equatable {
        let id, title: String
        let cal: Int                    // which one of calendars
        var start: Int?
        var end: Int?
        var day: String?                // all day: the first and the last one instead of hours
        var last: String?
        var place: String?
        var url: String?
    }

    var lists: [ReminderList]?
    var done: [String]?                 // finished lately
    var calendars: [EventCalendar]?
    var events: [Event]?
    var from: Int?                      // the days the events are from
    var to: Int?

    var reminderCount: Int? { lists?.reduce(0) { $0 + $1.items.count } }
    /// One that repeats counts once, like on the computer.
    var eventCount: Int? { events.map { Set($0.map { "\($0.id)/\($0.cal)" }).count } }

    /// The same as long as nothing changed. The days move on by themselves, that is no news.
    func digest() throws -> Data {
        var same = self
        (same.from, same.to) = (nil, nil)
        return Data(SHA256.hash(data: try ImportFile.encoder.encode(same)))
    }

    /// Only the events closest to now, and only the days that are still complete.
    mutating func keep(_ count: Int, now: Date = .now) {
        guard let events, events.count > count, let from, let to else { return }
        let calendar = Calendar(identifier: .gregorian), now = Int(now.timeIntervalSince1970)
        func moment(_ day: String?) -> Int? {
            let parts = (day ?? "").split(separator: "-").compactMap { Int($0) }
            guard parts.count == 3 else { return nil }
            return calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
                .map { Int($0.timeIntervalSince1970) }
        }
        let away = events.map { event in
            let start = event.start ?? moment(event.day) ?? now
            let end = event.end ?? moment(event.last).map { $0 + 86400 } ?? start
            return max(0, start - now, now - end)
        }
        let near = events.indices.sorted { (away[$0], $0) < (away[$1], $1) }
        let reach = away[near[count]]
        self.events = near[..<count].sorted().map { events[$0] }
        (self.from, self.to) = (max(from, now - reach), min(to, now + reach))
    }
}

/// One update. Compressed here, and sealed like the to-dos on its way out (PhoneDrive.writeImport).
struct ImportFile: Encodable {
    static let limit = 2 * 1024 * 1024
    static var encoder: JSONEncoder {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return encoder
    }

    let id: String
    let n: Int64
    var contents: ImportContents?       // nil = stopped

    private enum Keys: String, CodingKey { case v, id, n, off }

    func encode(to encoder: Encoder) throws {
        try contents?.encode(to: encoder)
        var top = encoder.container(keyedBy: Keys.self)
        try top.encode(1, forKey: .v)
        try top.encode(id, forKey: .id)
        try top.encode(n, forKey: .n)
        if contents == nil { try top.encode(true, forKey: .off) }
    }

    func packed(limit: Int = Self.limit, now: Date = .now) throws -> Data {
        var file = self
        while true {
            let data = try (Self.encoder.encode(file) as NSData).compressed(using: .zlib) as Data
            if data.count <= limit { return data }
            guard let events = file.contents?.events, events.count > 100 else { throw PhoneError("too_large") }
            file.contents?.keep(events.count / 2, now: now)
        }
    }
}

/// Where the reminders and events come from. The demo and the tests have their own.
protocol ImportSource: AnyObject {
    var allowed: (reminders: Bool, events: Bool) { get }
    func ask() async
    /// since = how far back to look for finished reminders
    func read(since: Date) async throws -> ImportContents
}

/// Reads this iPhone by the same rules as deskmemory/mac_eventkit.py reads a Mac.
final class PhoneCalendars: ImportSource {
    private lazy var store = EKEventStore()

    var allowed: (reminders: Bool, events: Bool) {
        (EKEventStore.authorizationStatus(for: .reminder) == .fullAccess,
         EKEventStore.authorizationStatus(for: .event) == .fullAccess)
    }

    /// iOS asks once for each. Later on both return at once.
    func ask() async {
        _ = try? await store.requestFullAccessToReminders()
        _ = try? await store.requestFullAccessToEvents()
        store = EKEventStore()                          // one made before the answer keeps seeing nothing
    }

    func read(since: Date) async throws -> ImportContents {
        var out = ImportContents()
        let may = allowed
        if may.reminders { try await readReminders(&out, since) }
        if may.events { readEvents(&out) }
        return out
    }

    private func readReminders(_ out: inout ImportContents, _ since: Date) async throws {
        let lists = store.calendars(for: .reminder)
        (out.lists, out.done) = ([], [])
        guard !lists.isEmpty else { return }            // no lists would mean every calendar
        let main = store.defaultCalendarForNewReminders()?.calendarIdentifier
        let open = store.predicateForIncompleteReminders(withDueDateStarting: nil, ending: nil, calendars: lists)
        let items = Dictionary(grouping: try await fetch(open) {
            Self.unique($0).map { (list: $1.calendar?.calendarIdentifier, item: Self.reminder($0, $1)) }
        }, by: \.list)
        out.lists = lists.map {
            let id = $0.calendarIdentifier
            return ImportContents.ReminderList(id: id, name: $0.title, main: id == main ? true : nil,
                                               items: (items[id] ?? []).prefix(10_000).map(\.item))
        }.sorted { ($0.name, $0.id) < ($1.name, $1.id) }
        let finished = store.predicateForCompletedReminders(withCompletionDateStarting: since, ending: nil, calendars: lists)
        out.done = try await fetch(finished) { Array(Set($0.map(Self.key)).sorted().prefix(50_000)) }
    }

    /// The reminders are only good for reading while EventKit hands them over.
    private func fetch<T>(_ predicate: NSPredicate, _ read: @escaping ([EKReminder]) -> T) async throws -> T {
        let answered = OSAllocatedUnfairLock(initialState: false), store = store
        return try await withCheckedThrowingContinuation { next in
            @Sendable func finish(_ result: Result<T, Error>) {
                let late = answered.withLock { done in
                    defer { done = true }
                    return done
                }
                if !late { next.resume(with: result) }
            }
            let request = store.fetchReminders(matching: predicate) { found in
                finish(found.map { .success(read($0)) } ?? .failure(PhoneError("incomplete")))
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + 60) {
                store.cancelFetchRequest(request)
                finish(.failure(PhoneError("incomplete")))
            }
        }
    }

    private func readEvents(_ out: inout ImportContents) {
        let calendar = Calendar(identifier: .gregorian), today = calendar.startOfDay(for: .now)
        let calendars = store.calendars(for: .event)
        guard !calendars.isEmpty,                       // none at all: still loading
              let from = calendar.date(byAdding: .day, value: -365, to: today),
              let to = calendar.date(byAdding: .day, value: 366, to: today) else { return }
        let sources = calendars.sorted { $0.calendarIdentifier < $1.calendarIdentifier }.prefix(500)
        let index = Dictionary(sources.enumerated().map { ($1.calendarIdentifier, $0) }, uniquingKeysWith: { first, _ in first })
        out.calendars = sources.map { .init(id: $0.calendarIdentifier, name: $0.title, color: Self.color($0.cgColor)) }
        out.events = store.events(matching: store.predicateForEvents(withStart: from, end: to, calendars: calendars))
            .compactMap { event in (event.calendar?.calendarIdentifier).flatMap { index[$0] }.flatMap { Self.event(event, $0) } }
            .sorted { ($0.start ?? 0, $0.day ?? "", $0.id, $0.cal) < ($1.start ?? 0, $1.day ?? "", $1.id, $1.cal) }
        (out.from, out.to) = (Int(from.timeIntervalSince1970), Int(to.timeIntervalSince1970))
        out.keep(20_000)
    }

    /// The calendar server's own id. It is the same on a Mac, and after iOS loaded everything again.
    private static func key(_ item: EKCalendarItem) -> String {
        let shared: String? = item.calendarItemExternalIdentifier
        return shared.flatMap { $0.isEmpty ? nil : $0 } ?? item.calendarItemIdentifier
    }

    /// Copies that share one get the local id behind it.
    static func unique(_ found: [EKReminder]) -> [(String, EKReminder)] {
        var seen = Set<String>()
        return found.sorted { $0.calendarItemIdentifier < $1.calendarItemIdentifier }.map {
            let key = key($0)
            return (seen.insert(key).inserted ? key : key + "/" + $0.calendarItemIdentifier, $0)
        }
    }

    private static func text(_ value: String?, _ limit: Int = 1000) -> String? {
        value.flatMap { $0.isEmpty ? nil : String($0.prefix(limit)) }
    }

    static func reminder(_ id: String, _ item: EKReminder) -> ImportContents.Reminder {
        var out = ImportContents.Reminder(id: id, title: text(item.title, 5000) ?? "", notes: text(item.notes, 10_000),
                                          priority: item.priority == 0 ? nil : item.priority, url: text(item.url?.absoluteString))
        guard let due = item.dueDateComponents, let year = due.year, let month = due.month, let day = due.day else { return out }
        if due.hour != nil, due.timeZone != nil, let moment = Calendar(identifier: .gregorian).date(from: due) {
            out.at = Int(moment.timeIntervalSince1970)
        } else {
            out.due = String(format: "%04d-%02d-%02d", year, month, day)
            out.time = due.hour.map { String(format: "%02d:%02d", $0, due.minute ?? 0) }
        }
        if let rules = item.recurrenceRules, let rule = rules.first {
            let fancy = rules.count > 1 || rule.recurrenceEnd != nil || rule.setPositions?.isEmpty == false ||
                rule.daysOfTheYear?.isEmpty == false || rule.weeksOfTheYear?.isEmpty == false ||
                (rule.daysOfTheMonth ?? []).count > 1 || (rule.monthsOfTheYear ?? []).count > 1
            out.repeat = .init(kind: rule.frequency.rawValue, every: rule.interval,
                               days: (rule.daysOfTheWeek ?? []).map(\.dayOfTheWeek.rawValue).sorted(), fancy: fancy)
        }
        return out
    }

    /// nil = canceled, declined or without a name
    static func event(_ item: EKEvent, _ calendar: Int) -> ImportContents.Event? {
        guard let title = text(item.title), !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let start = item.startDate, let end = item.endDate, item.status != .canceled,
              !(item.attendees ?? []).contains(where: { $0.isCurrentUser && $0.participantStatus == .declined })
        else { return nil }
        var out = ImportContents.Event(id: key(item), title: title, cal: calendar, place: text(item.location),
                                       url: text(item.url?.absoluteString))
        if item.isAllDay {
            (out.day, out.last) = (day(start), day(max(start, end.addingTimeInterval(-1))))     // until midnight = not the next day
        } else {
            (out.start, out.end) = (Int(start.timeIntervalSince1970), Int(end.timeIntervalSince1970))
        }
        return out
    }

    private static func day(_ date: Date) -> String {
        let parts = Calendar(identifier: .gregorian).dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", parts.year ?? 0, parts.month ?? 0, parts.day ?? 0)
    }

    static func color(_ color: CGColor?) -> String {
        guard let space = CGColorSpace(name: CGColorSpace.sRGB),
              let parts = color?.converted(to: space, intent: .defaultIntent, options: nil)?.components, parts.count >= 3
        else { return "" }                              // the computer has one of its own
        return "#" + parts.prefix(3).map { String(format: "%02x", Int((min(1, max(0, $0)) * 255).rounded())) }.joined()
    }
}

/// Works for one pairing at a time. Connection opens and closes it, and passes on what the computer says.
@MainActor
final class PhoneImport: ObservableObject {
    enum Stage: Equatable { case start, reading, sending, waiting, done, denied, failed(String) }

    @Published private(set) var state = ImportState()
    @Published private(set) var answer: ImportAnswer?
    @Published private var step: Stage?         // anything that doesn't follow from state
    @Published private(set) var demo = false
    private(set) var work: Task<Void, Never>?
    private var source: ImportSource
    private var file: ImportStateFile?
    private var send: ((Data) async throws -> Void)?
    private var timer: Task<Void, Never>?
    private var foreground = false
    private var looked: ContinuousClock.Instant?
    private var due: ContinuousClock.Instant?
    private var backoff = 5
    private var changes: AnyCancellable?

    init(source: ImportSource = PhoneCalendars()) {
        self.source = source
        changes = NotificationCenter.default.publisher(for: .EKEventStoreChanged).receive(on: DispatchQueue.main)
            .sink { [weak self] _ in Task { @MainActor in self?.look(after: 30) } }
    }

    var stage: Stage {
        step ?? (state.id == nil ? .start : state.arrived != nil ? .done : state.digest == nil ? .reading : .waiting)
    }
    var allowed: (reminders: Bool, events: Bool) { source.allowed }
    /// An older version on the computer doesn't answer. Then there is nothing to show.
    var available: Bool { answer != nil || demo }
    /// The page opens by itself once for every computer, and whenever someone clicks Import there.
    var offered: Bool { answer != nil && !state.settled }
    /// Someone is watching the first import. Then it's worth asking the computer every few seconds.
    var hurry: Bool {
        state.id != nil && state.arrived == nil && (looked.map { $0.duration(to: .now) < .seconds(120) } ?? false)
    }

    // MARK: One pairing

    func open(_ file: ImportStateFile, answer: ImportAnswer?, send: @escaping (Data) async throws -> Void) {
        close()
        (self.file, self.send) = (file, send)
        state = file.load() ?? ImportState()
        hear(answer)
    }

    func openDemo(_ sample: DemoCalendars) {
        close()
        (source, demo) = (sample, true)
        send = { [weak self] _ in
            try await Task.sleep(for: .seconds(1))
            Task {
                try await Task.sleep(for: sample.delay)
                guard let self, self.demo, let id = self.state.id else { return }
                self.change { $0.hear(ImportAnswer(id: id, ask: "", on: true, n: .max, again: false)) }
            }
        }
    }

    func close() {
        work?.cancel()
        timer?.cancel()
        if demo { source = PhoneCalendars() }
        (work, timer, file, send, looked, due) = (nil, nil, nil, nil, nil, nil)
        (step, answer, state, demo, foreground, backoff) = (nil, nil, ImportState(), false, false, 5)
    }

    func hear(_ answer: ImportAnswer?) {
        if self.answer != answer { self.answer = answer }
        guard let answer else { return }
        change { $0.hear(answer) }
        if state.over != nil { look(after: 0) }
        if let digest = state.digest, state.sends(digest, answer) { look(after: 60) }
    }

    /// true after unlocking, false when the app is left. An import that was started goes on.
    func setForeground(_ active: Bool) {
        foreground = active
        if active { look(after: state.digest == nil ? 0 : 60) } else { timer?.cancel() }
    }

    private func change(_ edit: (inout ImportState) -> Void) {
        var next = state
        edit(&next)
        if next.id == nil, step != nil { step = nil }
        guard next != state else { return }
        state = next
        file?.save(next)
    }

    // MARK: What the person taps

    func start() {
        change {
            $0 = ImportState(id: UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(),
                             asked: $0.asked, settled: $0.settled)
        }
        step = .reading
        run(asking: true)
    }

    func stop() {
        change { $0.end() }
        run()
    }

    /// The page was closed.
    func settle() {
        change {
            $0.settled = true
            if step == .denied, $0.digest == nil { $0.id = nil }
        }
    }

    // MARK: Looking and sending, one at a time

    /// gap = seconds since the last look
    private func look(after gap: Int) {
        let next = looked.map { max(.now, $0.advanced(by: .seconds(gap))) } ?? .now
        due = due.map { min($0, next) } ?? next
        wait()
    }

    private func wait() {
        timer?.cancel()
        guard foreground, work == nil, let due, state.id != nil || state.over != nil else { return }
        timer = Task { [weak self] in
            do { try await Task.sleep(until: due, clock: .continuous) } catch { return }
            self?.run()
        }
    }

    private func run(asking: Bool = false) {
        guard let send else { return }
        timer?.cancel()
        let previous = work
        previous?.cancel()
        (looked, due) = (.now, nil)
        work = Task { [weak self] in
            await previous?.value               // so an older file can't arrive after a newer one
            guard let self, !Task.isCancelled else { return }
            do {
                try await self.exchange(asking: asking, send: send)
                if Task.isCancelled { return }
                self.backoff = 5
            } catch {
                if Task.isCancelled { return }
                let first = self.state.id != nil && self.state.digest == nil
                self.step = first ? .failed((error as? PhoneError ?? PhoneError("offline")).localizedDescription) : nil
                self.backoff = min(300, self.backoff * 2)
                self.due = .now.advanced(by: .seconds(self.backoff))
            }
            self.work = nil
            self.wait()
        }
    }

    private func exchange(asking: Bool, send: (Data) async throws -> Void) async throws {
        if let over = state.over {
            try await send(ImportFile(id: over, n: next()).packed())
            try Task.checkCancellation()
            change { $0.over = nil }
        }
        guard let id = state.id else { return }
        if asking { await source.ask() }
        try Task.checkCancellation()
        let may = source.allowed, first = state.digest == nil
        guard may.reminders || may.events else {
            step = .denied
            return
        }
        step = first ? .reading : nil
        let found = try await source.read(since: (state.arrived ?? .now).addingTimeInterval(-30 * 86400)), n = next()
        let (digest, packed) = try await Task.detached(priority: .userInitiated) {
            (try found.digest(), try ImportFile(id: id, n: n, contents: found).packed())
        }.value
        try Task.checkCancellation()
        guard state.id == id, state.sends(digest, answer) else { return }
        if first { step = .sending }
        try await send(packed)
        try Task.checkCancellation()
        change {
            guard $0.id == id else { return }           // stopped on the computer in the meantime
            $0.twice = $0.digest == digest
            ($0.n, $0.digest, $0.reminders, $0.events) = (n, digest, found.reminderCount, found.eventCount)
        }
        step = nil
    }

    /// Goes up even if we never heard whether the last one arrived.
    private func next() -> Int64 { max(state.n + 1, Int64(Date().timeIntervalSince1970 * 1000)) }
}
