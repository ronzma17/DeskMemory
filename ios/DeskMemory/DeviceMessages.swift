import CryptoKit
import Foundation

/// Paired-device text and transfer receipts stay outside the AI chat store,
/// search index and model context. Only text and sequence acknowledgments
/// travel over this channel. Files use the existing transfer path exactly once.
struct DeviceMessage: Identifiable, Hashable, Codable {
    enum Delivery: String, Codable, Hashable { case queued, sent, delivered }
    static let textLimit = 8192

    let id: String
    let ts: Double
    let outgoing: Bool
    let text: String
    let file: DropFile?
    var delivery: Delivery
    fileprivate var seq: Int64? = nil
    fileprivate var unread = false

    fileprivate var pending: Bool { outgoing && file == nil && delivery != .delivered }

    fileprivate static func valid(_ text: String) -> Bool {
        text.utf8.count <= textLimit && !text.utf8.contains(0) &&
        !text.trimmingCharacters(in: .whitespacesAndNewlines.union(
            CharacterSet(charactersIn: "\u{1c}\u{1d}\u{1e}\u{1f}"))).isEmpty
    }
}

enum DeviceMessageIssue: LocalizedError {
    case changePair, queueFull, invalidText

    var errorDescription: String? {
        switch self {
        case .changePair:
            return wording("Wait until your messages reach this computer before switching.",
                           "还有消息未送达，请等当前电脑收到后再切换。")
        case .queueFull:
            return wording("Your outbox is full. Open DeskMemory on your computer to receive messages.",
                           "待发送队列已满，请在电脑上打开 DeskMemory 收取消息。")
        case .invalidText:
            return wording("Enter a nonempty message up to 8 KB. Split longer messages before sending.",
                           "请输入不超过 8 KB 的消息，较长的内容请分开发送。")
        }
    }
}

struct DeviceMessageState: Codable {
    private struct Item: Codable {
        let id: String
        let seq: Int64
        let ts: Double
        let text: String
    }

    private struct Envelope: Codable {
        let v: Int
        let client: String
        let acks: [String: Int64]
        let items: [Item]
    }

    struct Batch {
        let bytes: Data
        fileprivate let cursor: Int64
        fileprivate let sequence: Int64
    }

    private static let wireLimit = 2 * 1024 * 1024
    private static func newID() -> String {
        UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    }

    private(set) var client = DeviceMessageState.newID()
    private(set) var version: String?
    private(set) var messages: [DeviceMessage] = []
    private(set) var needsWrite = false
    private var sequence: Int64 = 0
    private var acks: [String: Int64] = [:]
    private var inboxIDs: Set<String> = []

    var pendingCount: Int { messages.lazy.filter(\.pending).count }
    var unreadCount: Int { messages.lazy.filter(\.unread).count }

    private mutating func trim() {
        // Evict by local arrival order, never by a remote clock. Keep all
        // pending texts and give unread arrivals priority over older receipts.
        var excess = messages.count - pendingCount - 300
        for unread in [false, true] where excess > 0 {
            messages.removeAll { row in
                guard !row.pending, row.unread == unread, excess > 0 else { return false }
                excess -= 1
                return true
            }
        }
    }

    func composing(_ text: String, now: Date = Date()) throws -> Self {
        guard DeviceMessage.valid(text) else { throw DeviceMessageIssue.invalidText }
        guard now.timeIntervalSince1970 > 0, now.timeIntervalSince1970 < 253_402_300_800,
              sequence < Int64.max else { throw PhoneError("invalid") }
        let pending = messages.filter(\.pending)
        guard pending.count < 500,
              pending.reduce(text.utf8.count, { $0 + $1.text.utf8.count }) <= 1024 * 1024
        else { throw DeviceMessageIssue.queueFull }
        var next = self
        next.sequence += 1
        next.messages.append(DeviceMessage(id: Self.newID(), ts: now.timeIntervalSince1970,
                                           outgoing: true, text: text, file: nil, delivery: .queued,
                                           seq: next.sequence))
        next.needsWrite = true
        next.trim()
        return next
    }

    func read() -> Self {
        var next = self
        for index in next.messages.indices { next.messages[index].unread = false }
        return next
    }

    func addingFiles(_ files: [DropFile], outgoing: Bool) -> Self? {
        guard !files.isEmpty else { return nil }
        let incoming = outgoing ? files : files.filter { !inboxIDs.contains($0.id) }
        guard !incoming.isEmpty else { return nil }
        var known = Set(messages.map(\.id))
        var next = self
        // Avoid repeatedly importing aged-out receipts from a static inbox.
        if !outgoing { next.inboxIDs = Set(files.prefix(100).map(\.id)) }
        for file in incoming.sorted(by: { $0.ts < $1.ts }) {
            let id = (outgoing ? "out-" : "in-") + file.id
            guard known.insert(id).inserted else { continue }
            // Transfer has its own badge. Only text increments Messages.
            next.messages.append(DeviceMessage(id: id, ts: file.ts, outgoing: outgoing, text: "",
                                               file: file, delivery: outgoing ? .sent : .delivered))
        }
        guard next.messages.count != messages.count else { return nil }
        next.trim()
        return next.messages == messages ? nil : next
    }

    func upload() throws -> Batch {
        // Network ordering follows the sequence, not device wall clocks.
        let rows = messages.filter(\.pending).sorted { ($0.seq ?? 0) < ($1.seq ?? 0) }
        var items = try rows.prefix(100).map { row -> Item in
            guard let seq = row.seq else { throw PhoneError("invalid") }
            return Item(id: row.id, seq: seq, ts: row.ts, text: row.text)
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        while true {
            let bytes = try encoder.encode(Envelope(v: 1, client: client, acks: acks, items: items))
            if bytes.count <= Self.wireLimit {
                return Batch(bytes: bytes, cursor: items.last?.seq ?? 0, sequence: sequence)
            }
            // Control characters can expand to six bytes in JSON.
            guard items.count > 1 else { throw PhoneError("invalid") }
            items.removeLast(items.count / 2)
        }
    }

    /// An edit saved during the upload must stay queued. A successful Drive
    /// write alone is never sufficient to mark a message as delivered.
    func uploaded(_ batch: Batch) -> Self {
        var next = self
        for i in messages.indices where messages[i].pending && (messages[i].seq ?? Int64.max) <= batch.cursor {
            next.messages[i].delivery = .sent
        }
        next.needsWrite = batch.sequence != sequence && (batch.cursor == 0 || batch.cursor == batch.sequence)
        return next
    }

    func receiving(_ bytes: Data, version: String) throws -> Self {
        guard !version.isEmpty, bytes.count <= Self.wireLimit,
              let packet = try? JSONDecoder().decode(Envelope.self, from: bytes),
              packet.v == 1, DriveEnvelope.hexID(packet.client), packet.client != client,
              packet.acks.count <= 32, packet.acks.allSatisfy({ DriveEnvelope.hexID($0.key) && $0.value >= 0 }),
              packet.items.count <= 100, Set(packet.items.map(\.id)).count == packet.items.count,
              (packet.acks[client] ?? 0) <= sequence else { throw PhoneError("invalid") }
        var next = self
        next.version = version
        if let through = packet.acks[client] {
            for i in messages.indices where messages[i].pending && (messages[i].seq ?? Int64.max) <= through {
                next.messages[i].delivery = .delivered
                // Publish the next page or clear the delivered text from Drive.
                next.needsWrite = true
            }
        }

        var high = acks[packet.client]
        var previous: Int64?
        for item in packet.items {
            guard item.seq > 0, previous == nil || item.seq - 1 == previous,
                  DriveEnvelope.hexID(item.id), DeviceMessage.valid(item.text),
                  item.ts > 0, item.ts < 253_402_300_800 else { throw PhoneError("invalid") }
            previous = item.seq
            if let high {
                if item.seq <= high { continue }
                guard item.seq - 1 == high else { throw PhoneError("invalid") }
            }
            // After reinstall the peer may have already delivered an earlier
            // prefix. Only a never-before-seen client can start beyond seq 1.
            guard !messages.contains(where: { $0.id == item.id }) else { throw PhoneError("invalid") }
            next.messages.append(DeviceMessage(id: item.id, ts: item.ts, outgoing: false, text: item.text,
                                               file: nil, delivery: .delivered, unread: true))
            high = item.seq
        }
        if !packet.items.isEmpty, let high {
            next.acks[packet.client] = high
            guard next.acks.count <= 32 else { throw PhoneError("invalid") }
            // Repeat an ack on a retransmission with a new Drive version.
            next.needsWrite = true
        }
        next.trim()
        return next
    }

    static func demo(files: [DropFile]) -> Self {
        var state = Self()
        state.messages = [DeviceMessage(id: "welcome", ts: (files.map(\.ts).min() ?? Date().timeIntervalSince1970) - 90,
                                        outgoing: false, text: wording("Welcome to DeskMemory", "欢迎使用 DeskMemory"),
                                        file: nil, delivery: .delivered)]
        return state.addingFiles(files, outgoing: false) ?? state
    }

    func simulatedDelivery() -> Self {
        var next = self
        for i in messages.indices where messages[i].pending { next.messages[i].delivery = .delivered }
        next.needsWrite = false
        next.trim()
        return next
    }
}

/// An acknowledged cursor and the text it confirms must hit disk together.
/// Use a dedicated key / filename in the existing backup-excluded directory.
struct DeviceMessageFile {
    let directory: URL
    let pair: String
    let channel: String
    let readKey: () throws -> Data

    private var context: Data { Data("DeskMemory iPhone local messages v1:\(pair):\(channel)".utf8) }
    private var url: URL {
        let digest = SHA256.hash(data: context).map { String(format: "%02x", $0) }.joined()
        return directory.appendingPathComponent("messages-" + digest + ".enc")
    }

    private func key() throws -> SymmetricKey {
        let source = try readKey()
        guard source.count == 32 else { throw PhoneError("keychain") }
        return HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: source),
                                      salt: Data(pair.utf8), info: context, outputByteCount: 32)
    }

    func load() throws -> DeviceMessageState? {
        let data: Data
        do { data = try Data(contentsOf: url) }
        catch let error as CocoaError where error.code == .fileReadNoSuchFile { return nil }
        let box = try AES.GCM.SealedBox(combined: data)
        let bytes = try AES.GCM.open(box, using: key(), authenticating: context)
        return try PropertyListDecoder().decode(DeviceMessageState.self, from: bytes)
    }

    func save(_ state: DeviceMessageState) throws {
        let writer = PropertyListEncoder()
        writer.outputFormat = .binary
        let bytes = try writer.encode(state)
        let box = try AES.GCM.seal(bytes, using: key(), authenticating: context)
        guard let data = box.combined else { throw PhoneError("storage") }
        do { try data.write(to: url, options: [.atomic, .completeFileProtection]) }
        catch { throw PhoneError("storage") }
    }

    func remove() { try? FileManager.default.removeItem(at: url) }
}
