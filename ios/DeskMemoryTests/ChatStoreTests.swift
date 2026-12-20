import XCTest
import Compression
import CryptoKit
import UIKit
@testable import DeskMemory

final class ChatStoreTests: XCTestCase {
    @MainActor
    func testDemoChatContinuesLocallyAndPinAndDeletionSurviveRefresh() async throws {
        let connection = Connection()
        connection.demo()
        let store = ChatStore()
        try await store.load(connection)
        let conversation = try XCTUnwrap(store.threads.first)
        let archive = try await connection.list(kind: "chat")
        let record = try XCTUnwrap(archive.items.first)
        XCTAssertEqual(store.thread(for: record), conversation)
        XCTAssertTrue(conversation.desktop)
        XCTAssertEqual(conversation.turns.count, 2)

        var continued = conversation
        continued.turns.append(ChatTurn(q: "Next?", answer: "Try lesson 4.", model: "Example"))
        try await store.save(continued)
        try await store.save(continued)
        var local = store.new()
        local.turns.append(ChatTurn(q: "手机", answer: "The answer"))
        try await store.save(local)
        try await store.togglePin(continued)
        try await store.load(connection)
        let updated = try XCTUnwrap(store.threads.first)
        XCTAssertTrue(updated.pinned)
        XCTAssertEqual(updated.turns.count, 3)
        XCTAssertTrue(updated.matches("LESSON"))
        let hits = await store.search("lesson")
        XCTAssertEqual(hits.map(\.id), [updated.id])
        XCTAssertFalse(updated.matches("completely absent phrase"))
        XCTAssertTrue(updated.transcript.contains("Try lesson 4."))
        XCTAssertEqual(store.thread(id: local.id)?.title, "手机")

        try await store.delete(updated)
        try await store.load(connection)
        XCTAssertTrue(store.isDeleted(record))
        XCTAssertNil(store.thread(for: record))
        XCTAssertEqual(store.threads.count, 1)
        let restored = try await connection.list(kind: "chat")
        XCTAssertEqual(restored.items, archive.items, "Phone changes must not alter desktop history")
        do {
            try await store.save(continued)
            XCTFail("A delayed response must not recreate a deleted chat")
        } catch let issue as PhoneError {
            XCTAssertEqual(issue.code, "missing")
        }
        connection.disconnect()
        XCTAssertTrue(store.threads.isEmpty)
        try await store.load(connection)
        XCTAssertTrue(store.threads.isEmpty)
        connection.demo()
        try await store.load(connection)
        XCTAssertEqual(store.threads.first?.turns.count, 2)
        do {
            try await store.save(updated)
            XCTFail("A conversation must not follow the user to a different profile")
        } catch is CancellationError {}
    }

    // Build a synthetic offline archive to exercise the real Keychain and file
    // protection. No Google account, login token or test-only app code needed.
    private let key = Data((0..<32).map { UInt8($0) })

    private func archive(_ chats: [Record], created: Double) throws -> Data {
        let payload: [String: Any] = ["created": created, "tzOffset": 0, "name": "Mac",
                                     "items": try JSONSerialization.jsonObject(with: JSONEncoder().encode(chats)),
                                     "images": [String: String]()]
        let raw = try JSONSerialization.data(withJSONObject: payload)
        var data = Data(count: raw.count + 4096)
        let length = data.count
        let count = data.withUnsafeMutableBytes { (output: UnsafeMutableRawBufferPointer) in
            raw.withUnsafeBytes { (input: UnsafeRawBufferPointer) in
                compression_encode_buffer(output.bindMemory(to: UInt8.self).baseAddress!, length,
                                          input.bindMemory(to: UInt8.self).baseAddress!, raw.count, nil, COMPRESSION_ZLIB)
            }
        }
        XCTAssertGreaterThan(count, 0)
        var header = Archive.magic
        withUnsafeBytes(of: UInt32(raw.count).bigEndian) { header.append(contentsOf: $0) }
        let box = try AES.GCM.seal(data.prefix(count), using: SymmetricKey(data: key), authenticating: header)
        return header + (try XCTUnwrap(box.combined))
    }

    @MainActor
    func testProtectedChatsSurviveRelaunchResolveLatestRecordsAndNeverFollowNewPairing() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        var original = Record(id: "x", kind: "chat", title: "Test conversation", text: "original", ts: 10,
                              app: "DeskMemory", image: false, turns: [Turn(q: "Old", answer: "Original", ts: 10)],
                              sectionOrder: 1)
        let source = Record(id: "1", kind: "screen", title: "Source", text: "Private record", ts: 2,
                            app: "Editor", image: false)
        let first = try archive([original, source], created: 11)
        let channel = String(repeating: "12", count: 16)
        _ = try await Snapshot.installCloud(channel: channel, key: key, bytes: first, version: "1") { try $0() }
        let folder = InboxHistory.file.deletingLastPathComponent()
        let url = folder.appendingPathComponent("records.plist")
        var offline = try XCTUnwrap(PropertyListSerialization.propertyList(from: Data(contentsOf: url),
                                                                           format: nil) as? [String: Any])
        // Make it local-only to guarantee the test never calls a network API.
        offline.removeValue(forKey: "channel")
        func publish() throws {
            try PropertyListSerialization.data(fromPropertyList: offline, format: .binary, options: 0)
                .write(to: url, options: [.atomic, .completeFileProtection])
        }
        try publish()
        let connection = Connection()
        await connection.resume()
        let chats = ChatStore()
        try await chats.load(connection)
        var updated = try XCTUnwrap(chats.thread(for: original))
        XCTAssertTrue(updated.pinned)
        try await chats.togglePin(updated)
        updated = try XCTUnwrap(chats.thread(for: original))
        let photo = UIGraphicsImageRenderer(size: CGSize(width: 320, height: 80)).image { context in
            UIColor.blue.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 320, height: 80))
        }
        let files = [ChatAttachment(name: "document.txt", mimeType: "text/plain",
                                    data: Data("private binary".utf8), text: "private extraction"),
                     ChatAttachment(name: "camera.jpg", mimeType: "image/jpeg",
                                    data: try XCTUnwrap(photo.jpegData(compressionQuality: 0.9)), text: "private OCR")]
        updated.turns.append(ChatTurn(q: "Private question", answer: "Private response", attachments: files,
                                      sources: [source]))
        try await chats.save(updated)
        var local = chats.new()
        local.turns.append(ChatTurn(q: "Local question", answer: "Local reply"))
        try await chats.save(local)

        let fm = FileManager.default
        let chatsFolder = try XCTUnwrap(try fm.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
            .first { $0.lastPathComponent.hasPrefix("chats-") })
        let stored = try fm.contentsOfDirectory(at: chatsFolder, includingPropertiesForKeys: nil)
        XCTAssertEqual(stored.count, 2)
        for file in stored {
            let data = try Data(contentsOf: file)
            XCTAssertNil(data.range(of: Data("Private response".utf8)))
            XCTAssertNil(data.range(of: Data("Local reply".utf8)))
            XCTAssertThrowsError(try AES.GCM.open(AES.GCM.SealedBox(combined: data), using: SymmetricKey(data: key),
                                                  authenticating: Data(file.lastPathComponent.utf8)))
        }

        original.turns = [Turn(q: "New", answer: "Replacement", ts: 12)]
        offline["bytes"] = try archive([original], created: 13)
        try publish()
        let next = Connection()
        await next.resume()
        let loaded = ChatStore()
        try await loaded.load(next)
        let merged = try XCTUnwrap(loaded.thread(for: original))
        XCTAssertEqual(merged.turns.map(\.answer), ["Replacement", "Private response"])
        XCTAssertFalse(merged.pinned)
        let message = try XCTUnwrap(merged.turns.last)
        XCTAssertTrue(message.sources.isEmpty)
        XCTAssertTrue(message.attachments[0].data.isEmpty)
        XCTAssertTrue(message.attachments.allSatisfy { $0.text.isEmpty })
        let thumbnail = try XCTUnwrap(message.attachments[1].preview)
        XCTAssertLessThanOrEqual(thumbnail.size.width, 128)
        XCTAssertEqual(loaded.thread(id: local.id)?.turns.first?.answer, "Local reply")
        try await loaded.delete(merged)
        let final = ChatStore()
        try await final.load(next)
        XCTAssertNil(final.thread(for: original))
        XCTAssertTrue(final.isDeleted(original))
        next.disconnect()
        XCTAssertFalse(fm.fileExists(atPath: chatsFolder.path))
        do {
            try await loaded.save(local)
            XCTFail("Disconnect must revoke writes")
        } catch let error as PhoneError { XCTAssertEqual(error.code, "unauthorized") }
    }
}
