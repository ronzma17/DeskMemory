import Foundation
import Combine
import CryptoKit
import ImageIO
import Darwin

struct ChatTurn: Identifiable, Hashable {
    let id: String
    var q: String
    var answer: String
    var model: String
    var attachments: [ChatAttachment]
    var sources: [Record]
    var ts: Double

    init(q: String, answer: String, model: String = "", attachments: [ChatAttachment] = [],
         sources: [Record] = [], ts: Double = Date().timeIntervalSince1970, id: String = UUID().uuidString) {
        self.id = id
        self.q = q
        self.answer = answer
        self.model = model
        self.attachments = attachments
        self.sources = sources
        self.ts = ts
    }

    fileprivate var fromComputer: Bool { id.hasPrefix("computer/") }
    func hash(into hasher: inout Hasher) { hasher.combine(id) }

    func matches(_ query: String) -> Bool {
        query.isEmpty || q.localizedStandardContains(query) || answer.localizedStandardContains(query)
            || attachments.contains { $0.name.localizedStandardContains(query) }
    }
}

struct ChatThread: Identifiable, Hashable {
    let id: String
    var title: String
    var pinned = false
    var turns: [ChatTurn] = []
    var updated: Double
    var truncated = false
    var desktop: Bool { id.hasPrefix("chat/") }
    fileprivate var pinRank: Double = 0
    fileprivate var owner: UUID?

    init(title: String = "", id: String = "phone/" + UUID().uuidString) {
        self.id = id
        self.title = title
        self.updated = Date().timeIntervalSince1970
    }

    func hash(into hasher: inout Hasher) { hasher.combine(id) }

    var transcript: String {
        var lines = [title]
        for turn in turns {
            let files = turn.attachments.map(\.name).joined(separator: ", ")
            let prompt = [turn.q, files].filter { !$0.isEmpty }.joined(separator: "\n")
            lines.append(wording("You", "你") + "\n" + prompt)
            lines.append("DeskMemory\n" + turn.answer)
        }
        return lines.filter { !$0.isEmpty }.joined(separator: "\n\n")
    }

    func matches(_ query: String) -> Bool {
        query.isEmpty || title.localizedStandardContains(query) || turns.contains { $0.matches(query) }
    }
}

// Save only phone contributions. Desktop turns and cited records are resolved
// from the current archive, so deleted desktop text never survives as a cache.
private struct StoredChat: Codable {
    struct Message: Codable {
        let id: String
        let q: String
        let answer: String
        let model: String
        let attachments: [ChatAttachment]
        let sourceIDs: [String]
        let ts: Double

        init(_ turn: ChatTurn) {
            id = turn.id
            q = turn.q
            answer = turn.answer
            model = turn.model
            ts = turn.ts
            sourceIDs = turn.sources.map(\.rowID)
            attachments = turn.attachments.map { file in
                let image = file.mimeType.hasPrefix("image/") ? Self.thumbnail(file.data) : nil
                return ChatAttachment(id: file.id, name: file.name, mimeType: image == nil ? file.mimeType : "image/jpeg",
                                      data: image ?? Data(), text: "")
            }
        }

        // Preview only. Strip source metadata, raw bytes and extracted content.
        private static func thumbnail(_ data: Data) -> Data? {
            let options: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                            kCGImageSourceCreateThumbnailWithTransform: true,
                                            kCGImageSourceThumbnailMaxPixelSize: 128]
            let result = NSMutableData()
            guard let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary),
                  let output = CGImageDestinationCreateWithData(result as CFMutableData, "public.jpeg" as CFString, 1, nil)
            else { return nil }
            CGImageDestinationAddImage(output, image, nil)
            return CGImageDestinationFinalize(output) ? result as Data : nil
        }
    }

    let id: String
    var title = ""
    var messages: [Message] = []
    var pin: Double? // nil follows computer order, zero explicitly unpins.
    var deleted = false

    mutating func update(_ thread: ChatThread) {
        // A second append may have begun before the previous write completed.
        // Keep the earlier messages and make repeated saves idempotent.
        var previous = Set(messages.map(\.id))
        for turn in thread.turns where !turn.fromComputer && previous.insert(turn.id).inserted {
            messages.append(Message(turn))
        }
        // Never keep a copy of a desktop title once that conversation vanishes.
        title = thread.desktop ? "" : String(thread.title.prefix(160))
    }

    func merged(with record: Record?, records: [String: Record], owner: UUID) -> ChatThread? {
        guard !deleted, record != nil || !messages.isEmpty else { return nil }
        var chat = ChatThread(title: record?.title ?? title, id: id)
        chat.owner = owner
        if chat.title.isEmpty, let first = messages.first {
            let prompt = first.q.trimmingCharacters(in: .whitespacesAndNewlines)
            chat.title = String((prompt.isEmpty ? first.attachments.first?.name ?? "" : prompt).prefix(60))
        }
        chat.updated = max(record?.ts ?? 0, messages.last?.ts ?? 0)
        chat.truncated = record?.chatTruncated == true || (record == nil && chat.desktop)
        chat.pinned = pin.map { $0 > 0 } ?? (record?.sectionOrder != nil)
        chat.pinRank = pin ?? -Double(record?.sectionOrder ?? 0)
        chat.turns = (record?.turns ?? []).enumerated().map { index, turn in
            ChatTurn(q: turn.q, answer: turn.answer, ts: turn.ts, id: "computer/\(index)/\(turn.ts)")
        }
        for message in messages {
            chat.turns.append(ChatTurn(q: message.q, answer: message.answer, model: message.model,
                                       attachments: message.attachments,
                                       sources: message.sourceIDs.compactMap { records[$0] },
                                       ts: message.ts, id: message.id))
        }
        return chat
    }
}

// Each write seals a single conversation. The random scope is local to a
// pairing, survives snapshot refresh, and is retired on removal or re-pairing.
struct ChatScope {
    let pair: String
    let key: @Sendable () throws -> SymmetricKey

    private static func digest(_ value: String) -> String {
        SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func directory(_ pair: String) -> URL {
        InboxHistory.file.deletingLastPathComponent().appendingPathComponent("chats-" + digest(pair), isDirectory: true)
    }

    static func remove(pair: String) {
        let url = directory(pair)
        let retired = url.deletingLastPathComponent().appendingPathComponent(UUID().uuidString + ".retired")
        if Darwin.rename(url.path, retired.path) == 0 {
            Task.detached(priority: .utility) { try? FileManager.default.removeItem(at: retired) }
        }
    }

    private func target(_ id: String) -> URL {
        Self.directory(pair).appendingPathComponent(Self.digest(id) + ".chat")
    }

    fileprivate func read() throws -> [String: StoredChat] {
        let fm = FileManager.default
        var folder = Self.directory(pair)
        if !fm.fileExists(atPath: folder.path) {
            try fm.createDirectory(at: folder, withIntermediateDirectories: false,
                                   attributes: [.protectionKey: FileProtectionType.complete])
        }
        var resources = URLResourceValues()
        resources.isExcludedFromBackup = true
        try folder.setResourceValues(resources)
        let urls = try fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "chat" }
        guard !urls.isEmpty else { return [:] }
        let secret = try key()
        var result = [String: StoredChat]()
        for url in urls {
            try Task.checkCancellation()
            let sealed = try AES.GCM.SealedBox(combined: Data(contentsOf: url))
            let bytes = try AES.GCM.open(sealed, using: secret, authenticating: Data(url.lastPathComponent.utf8))
            let chat = try PropertyListDecoder().decode(StoredChat.self, from: bytes)
            guard target(chat.id).lastPathComponent == url.lastPathComponent else { throw PhoneError("invalid") }
            result[chat.id] = chat
        }
        return result
    }

    fileprivate func stage(_ chat: StoredChat) throws -> ChatWrite {
        let destination = target(chat.id)
        let writer = PropertyListEncoder()
        writer.outputFormat = .binary
        let sealed = try AES.GCM.seal(writer.encode(chat), using: key(), authenticating: Data(destination.lastPathComponent.utf8))
        guard let bytes = sealed.combined else { throw PhoneError("storage") }
        let write = ChatWrite(destination)
        try bytes.write(to: write.temporary, options: [.atomic, .completeFileProtection])
        return write
    }
}

private final class ChatWrite: @unchecked Sendable {
    let temporary: URL
    let destination: URL

    init(_ url: URL) {
        destination = url
        temporary = url.deletingLastPathComponent().appendingPathComponent(UUID().uuidString + ".partial")
    }

    @MainActor func publish() throws {
        guard Darwin.rename(temporary.path, destination.path) == 0 else { throw PhoneError("storage") }
    }

    deinit { try? FileManager.default.removeItem(at: temporary) }
}

@MainActor
final class ChatStore: ObservableObject {
    private(set) var suggestionRevision = UUID()
    @Published private(set) var threads: [ChatThread] = [] {
        didSet { suggestionRevision = UUID() }
    }
    private weak var owner: Connection?
    private var sessionChanges: AnyCancellable?
    private var mode: UUID?
    private var loading = UUID()
    private var loaded = false
    private var records = [String: Record]()
    private var saved = [String: StoredChat]()
    private var writing: Task<Void, Error>?
    private var latestWrite = UUID()
    private var revision = UUID()

    func new() -> ChatThread {
        var chat = ChatThread()
        chat.owner = mode
        return chat
    }

    func thread(id: String) -> ChatThread? { threads.first { $0.id == id } }
    func thread(for record: Record) -> ChatThread? { thread(id: record.rowID) }
    func isDeleted(_ record: Record) -> Bool { saved[record.rowID]?.deleted == true }

    func search(_ query: String) async -> [ChatThread] {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !term.isEmpty else { return threads }
        let rows = threads
        let current = mode
        let worker = Task.detached(priority: .userInitiated) {
            rows.filter { !Task.isCancelled && $0.matches(term) }
        }
        let result = await withTaskCancellationHandler(operation: { await worker.value },
                                                        onCancel: { worker.cancel() })
        return !Task.isCancelled && mode == current ? result : []
    }

    private func clear() {
        mode = nil
        loaded = false
        saved = [:]
        records = [:]
        threads = []
    }

    func load(_ connection: Connection) async throws {
        let token = UUID()
        loading = token
        let current = connection.modeID
        if mode != current {
            clear()
            owner = connection
            mode = current
            sessionChanges = connection.$session.dropFirst().sink { [weak self, weak connection] _ in
                // Release all typed text and answer sources on replacement or sign-out,
                // even if the parent view remains alive on the pairing screen.
                if connection?.modeID != current { self?.clear() }
            }
        }
        guard connection.session != nil else { return }
        let date = connection.snapshotDate
        let context = connection.chatContext
        let needsDisk = !loaded
        let (all, disk) = try await Task.detached(priority: .userInitiated) {
            let rows = Dictionary(uniqueKeysWithValues: context.records.map { ($0.rowID, $0) })
            let entries = needsDisk ? try context.scope?.read() : nil
            return (rows, entries)
        }.value
        // A refresh must not undo a pin, deletion or message concurrently saved
        // on this iPhone. Rebuild against the latest local changes if necessary.
        while true {
            try Task.checkCancellation()
            guard mode == current, connection.modeID == current, loading == token,
                  date == connection.snapshotDate else { throw CancellationError() }
            let expected = revision
            let entries = disk ?? saved
            let (rows, list) = await Task.detached(priority: .userInitiated) {
                let rows = all.filter { entries[$0.key]?.deleted != true }
                return (rows, Self.assemble(rows, saved: entries, owner: current))
            }.value
            try Task.checkCancellation()
            guard mode == current, connection.modeID == current, loading == token,
                  date == connection.snapshotDate else { throw CancellationError() }
            if expected != revision { continue }
            saved = entries
            records = rows
            loaded = true
            threads = list
            return
        }
    }

    private nonisolated static func assemble(_ records: [String: Record], saved: [String: StoredChat],
                                              owner current: UUID) -> [ChatThread] {
        var list = records.values.filter { $0.kind == "chat" }.compactMap { row in
            (saved[row.rowID] ?? StoredChat(id: row.rowID)).merged(with: row, records: records, owner: current)
        }
        for item in saved.values where records[item.id] == nil {
            if let chat = item.merged(with: nil, records: records, owner: current) { list.append(chat) }
        }
        return list.sorted(by: Self.ordered)
    }

    private nonisolated static func ordered(_ a: ChatThread, _ b: ChatThread) -> Bool {
        if a.pinned != b.pinned { return a.pinned }
        if a.pinned && a.pinRank != b.pinRank { return a.pinRank > b.pinRank }
        if a.updated != b.updated { return a.updated > b.updated }
        return a.id < b.id
    }

    func save(_ thread: ChatThread) async throws { try await change(.save(thread)) }
    func delete(_ thread: ChatThread) async throws { try await change(.delete(thread)) }
    func togglePin(_ thread: ChatThread) async throws { try await change(.pin(thread)) }

    private enum Action {
        case save(ChatThread), delete(ChatThread), pin(ChatThread)
    }

    private func change(_ action: Action) async throws {
        guard let owner, mode == owner.modeID, loaded else { throw PhoneError("unauthorized") }
        let previous = writing
        let token = UUID()
        latestWrite = token
        let expected = owner.modeID
        let task = Task { @MainActor in
            _ = try? await previous?.value
            guard self.mode == expected, owner.modeID == expected else { throw CancellationError() }
            try await self.apply(action, connection: owner, expected: expected)
        }
        writing = task
        defer { if latestWrite == token { writing = nil } }
        try await task.value
    }

    private func apply(_ action: Action, connection: Connection, expected: UUID) async throws {
        let id: String
        switch action {
        case .save(let chat), .pin(let chat), .delete(let chat):
            if let original = chat.owner, original != expected { throw CancellationError() }
            id = chat.id
        }
        var item = saved[id] ?? StoredChat(id: id)
        guard !item.deleted else { throw PhoneError("missing") }
        switch action {
        case .delete:
            // Erase local text and retain only the ID to hide an incoming desktop copy.
            item = StoredChat(id: id, deleted: true)
        case .pin(let chat):
            item.pin = (thread(id: id) ?? chat).pinned ? 0 : Date().timeIntervalSince1970
        case .save(let chat):
            if item.pin == nil && chat.pinned && records[id]?.sectionOrder == nil {
                item.pin = Date().timeIntervalSince1970
            }
        }
        let scope = connection.chatContext.scope
        let prior = item
        let (changed, staged) = try await Task.detached(priority: .userInitiated) {
            var value = prior
            if case .save(let chat) = action { value.update(chat) }
            return (value, try scope?.stage(value))
        }.value
        guard connection.modeID == expected, mode == expected else { throw CancellationError() }
        try staged?.publish()
        saved[id] = changed
        revision = UUID()
        var list = threads.filter { $0.id != id }
        if changed.deleted, records.removeValue(forKey: id) != nil {
            // References in other answers are links, not hidden copies.
            for i in list.indices {
                for j in list[i].turns.indices where list[i].turns[j].sources.contains(where: { $0.rowID == id }) {
                    list[i].turns[j].sources.removeAll { $0.rowID == id }
                }
            }
        }
        if let updated = changed.merged(with: records[id], records: records, owner: expected) { list.append(updated) }
        threads = list.sorted(by: Self.ordered)
    }
}
