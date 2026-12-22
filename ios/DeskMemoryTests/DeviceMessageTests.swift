import CryptoKit
import XCTest
@testable import DeskMemory

// Same synthetic Python vectors as tests/test_phone_messages.py.
private let channel = String(repeating: "0123456789abcdef", count: 2)
private let prefix = "dm1-\(channel)-"
private let fixtureKey = Data((0..<32).map { UInt8($0) })
private let desktopBox = Data(base64Encoded: "AAECAwQFBgcICQoLPCCgOf/U7jnuLf7u351aV6G35lWRGj4dWQaE5HwIYdNgcc+dzqBz+RXFHozp5klZj3tMrzu1yKkdrVFkNMGcmpVRtVjpil1DdTCIVM3sbYtb6aoBFQAwC56e/a8bk9ruqJs6hcciq3n9f13RK1cNXckCE4nZ9Am4OYx197PRXj6LYjD2hOfncXyEMNUf4G6GU4eIFUF+szrkMIYS2hBezncqPvBMQu4D+h5ybtbVBvepeMnfVAfqfBlO")!
private let phoneBox = Data(base64Encoded: "DA0ODxAREhMUFRYX49wf+kVH0HFURiGw//8E3Xdhj4yUH1nI+cCYgobCophOlQhHg6dEA32RbDCMzni47nSX88iXf8BsxQF+24wr2XpLIaqQ070wlBnWGiFta+lbSa0mMLdhV/dMrqo8nhTmmYG3nFhbKYZT1lCHgPoGykNLGFiRG0kQAYSg/geZgEpbg48ZEyToVXWxc8UrvTNA560+KuO0v2sDlSC9LIzvaVNTa9DiDA2t3e//FOyMlK5NQ5OZEdBXqmJVTNunuphDkHH1jZiDq4tUymymfjWjxehIu4op2wxoGEkk5lQt")!

private final class MessageFixtureProtocol: URLProtocol {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let url = request.url!
        let parts = URLComponents(url: url, resolvingAgainstBaseURL: false)!
        let args = Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        func send(_ data: Data, status: Int = 200) {
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: [:])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }
        let mirrored = request.value(forHTTPHeaderField: "Authorization") == "Bearer reflection"
        let bytes = mirrored ? phoneBox : desktopBox
        switch (request.httpMethod, url.path) {
        case ("GET", "/drive/v3/files") where args["spaces"] == "appDataFolder":
            let query = args["q"]
            let reading = query == "trashed = false and name = '\(prefix)md'"
            guard reading || query == "trashed = false and name = '\(prefix)mp'"
            else { send(Data(), status: 400); return }
            let row = ["name": prefix + (reading ? "md" : "mp"), "version": "7",
                       "id": reading ? "desk" : "mobile", "size": String(reading ? bytes.count : phoneBox.count)]
            send(try! JSONSerialization.data(withJSONObject: ["files": [row]]))
        case ("GET", "/drive/v3/files/desk") where args["alt"] == "media":
            send(bytes)
        case ("PATCH", "/upload/drive/v3/files/mobile") where args["uploadType"] == "media":
            let result = ["name": prefix + "mp", "id": "mobile", "size": String(phoneBox.count)]
            send(try! JSONSerialization.data(withJSONObject: result))
        default:
            send(Data(), status: 400)
        }
    }
}

final class DeviceMessageTests: XCTestCase {
    func testWireMatchesPythonAndRejectsReflectedPhoneData() async throws {
        let http = DriveTransport.makeSession(protocols: [MessageFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let drive = PhoneDrive(channel: channel, key: fixtureKey, token: "sample", http: http)
        let reply = try await drive.readMessages(ifChanged: nil)
        let packet = try XCTUnwrap(reply)
        XCTAssertEqual(packet.version, "desk:7")
        let received = try DeviceMessageState().receiving(packet.bytes, version: packet.version)
        XCTAssertEqual(received.messages.first?.text, "Desk to phone · 你好")
        XCTAssertTrue(received.needsWrite)
        let unchanged = try await drive.readMessages(ifChanged: packet.version)
        XCTAssertNil(unchanged)
        let phone = try AES.GCM.open(AES.GCM.SealedBox(combined: phoneBox),
                                     using: SymmetricKey(data: fixtureKey),
                                     authenticating: Data((prefix + "mp").utf8))
        let sent = try DeviceMessageState().receiving(phone, version: "mobile:1")
        XCTAssertEqual(sent.messages.first?.text, "Phone to desk · 早安")
        try await drive.writeMessages(phone)
        let reflected = PhoneDrive(channel: channel, key: fixtureKey, token: "reflection", http: http)
        do {
            _ = try await reflected.readMessages(ifChanged: nil)
            XCTFail("A phone packet cannot authenticate as a desktop packet")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "invalid") }
    }

    func testInFlightEditsAndDuplicateBatchesDoNotDropOrMultiplyMessages() throws {
        let phone = try DeviceMessageState().composing("第一条")
        let first = try phone.upload()
        let more = try phone.composing("second").uploaded(first)
        XCTAssertEqual(more.messages.map(\.delivery), [.sent, .queued])
        XCTAssertTrue(more.needsWrite)
        let desktop = try DeviceMessageState().receiving(first.bytes, version: "a")
        let again = try desktop.read().receiving(first.bytes, version: "b")
        XCTAssertEqual(again.messages.count, 1)
        XCTAssertEqual(again.unreadCount, 0)
        let accepted = try more.receiving(again.upload().bytes, version: "1")
        XCTAssertEqual(accepted.messages.map(\.delivery), [.delivered, .queued])
        let next = try accepted.upload()
        let all = try again.receiving(next.bytes, version: "c")
        XCTAssertEqual(all.messages.map(\.text), ["第一条", "second"])
        XCTAssertEqual(all.unreadCount, 1)
        let complete = try accepted.uploaded(next).receiving(all.upload().bytes, version: "2")
        XCTAssertEqual(complete.pendingCount, 0)
        XCTAssertTrue(complete.needsWrite)
        let empty = try complete.upload()
        XCTAssertFalse(complete.uploaded(empty).needsWrite)
        XCTAssertFalse(String(decoding: empty.bytes, as: UTF8.self).contains("second"))
    }

    func testNoAckAcrossGapsNoMarkingFutureMessagesAndNoInvalidText() throws {
        let peer = String(repeating: "a", count: 32)
        func batch(_ seqs: [Int], acks: [String: Int] = [:]) throws -> Data {
            let items: [[String: Any]] = seqs.map { seq in
                ["seq": seq, "ts": 1, "text": "Test", "id": String(format: "%032d", seq)]
            }
            return try JSONSerialization.data(withJSONObject: [
                "v": 1, "client": peer, "acks": acks, "items": items
            ] as [String: Any])
        }
        let joined = try DeviceMessageState().receiving(batch([15]), version: "1")
        XCTAssertEqual(joined.unreadCount, 1)
        XCTAssertThrowsError(try joined.receiving(batch([17]), version: "2"))
        XCTAssertThrowsError(try joined.receiving(batch([16, 16]), version: "2"))
        XCTAssertThrowsError(try joined.receiving(batch([16, 18]), version: "2"))
        XCTAssertThrowsError(try joined.receiving(batch([16], acks: [joined.client: 1]), version: "2"))
        XCTAssertThrowsError(try joined.receiving(batch(Array(16...116)), version: "2"))
        XCTAssertEqual(joined.version, "1")
        XCTAssertEqual(try joined.receiving(batch([15, 16]), version: "2").unreadCount, 2)
        for text in ["", " \n ", "test\0", String(repeating: "音", count: 2731)] {
            XCTAssertThrowsError(try joined.composing(text))
        }
        XCTAssertNoThrow(try joined.composing(String(repeating: "a", count: 8_192)))
    }

    func testPagesAdvanceOnlyOnAckAndFileNamesStayLocal() throws {
        var phone = DeviceMessageState()
        for i in 1...101 { phone = try phone.composing("Item \(i)") }
        let file = DropFile(id: "1", name: "local-note.pdf", size: 24, ts: 1)
        let history = try XCTUnwrap(phone.addingFiles([file], outgoing: false))
        XCTAssertNil(history.addingFiles([file], outgoing: false))
        XCTAssertEqual(history.messages.last?.file, file)
        XCTAssertEqual(history.pendingCount, 101)
        let page = try history.upload()
        XCTAssertFalse(String(decoding: page.bytes, as: UTF8.self).contains(file.name))
        let waiting = history.uploaded(page)
        XCTAssertEqual(waiting.messages.filter { $0.delivery == .sent }.count, 100)
        let peer = try DeviceMessageState().receiving(page.bytes, version: "1")
        let updated = try waiting.receiving(peer.upload().bytes, version: "2")
        XCTAssertEqual(updated.pendingCount, 1)
        XCTAssertEqual(try peer.receiving(updated.upload().bytes, version: "3").messages.last?.text, "Item 101")
    }

    func testLateArrivalsSurviveHistoryTrimAndPendingIsNeverPruned() throws {
        var state = try DeviceMessageState().composing("do not lose")
        let old = try DeviceMessageState().composing("arrived late", now: Date(timeIntervalSince1970: 1))
        state = try state.receiving(old.upload().bytes, version: "a")
        let files = (1...400).map { DropFile(id: String($0), name: "a", size: 1, ts: Double($0 + 1)) }
        let trimmed = try XCTUnwrap(state.addingFiles(files, outgoing: true))
        XCTAssertEqual(trimmed.messages.count, 301)
        XCTAssertEqual(trimmed.unreadCount, 1)
        XCTAssertEqual(trimmed.messages.prefix(2).map(\.text), ["do not lose", "arrived late"])
    }

    func testEncryptedLocalStateIsScopedToPairAndChannel() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: root) }
        let disk = DeviceMessageFile(directory: root, pair: "a", channel: channel, readKey: { fixtureKey })
        let message = "private unsent text"
        let state = try DeviceMessageState().composing(message)
        try disk.save(state)
        let files = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        XCTAssertEqual(files.count, 1)
        let bytes = try Data(contentsOf: XCTUnwrap(files.first))
        XCTAssertNil(bytes.range(of: Data(message.utf8)))
        let other = DeviceMessageFile(directory: root, pair: "a", channel: "x", readKey: { fixtureKey })
        XCTAssertNil(try other.load())
        let wrong = DeviceMessageFile(directory: root, pair: "a", channel: channel, readKey: { Data(repeating: 0, count: 32) })
        XCTAssertThrowsError(try wrong.load())
        XCTAssertEqual(try disk.load()?.messages, state.messages)
        disk.remove()
        XCTAssertNil(try disk.load())
    }
}

extension OfflineTests {
    @MainActor
    func testMessagesSurviveImmediateExitAndSamePairAuthorization() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let pair = String(repeating: "7f", count: 16)
        let opened = try await Snapshot.installCloud(channel: pair, key: key, bytes: first, version: "a") { try $0() }
        try opened.commitMessages(opened.messages.composing("offline"))
        let afterRestart = try await Snapshot.resume()
        let restored = try XCTUnwrap(afterRestart)
        XCTAssertEqual(restored.messages.pendingCount, 1)
        XCTAssertEqual(restored.messages.client, opened.messages.client)
        do {
            _ = try await Snapshot.installCloud(channel: String(repeating: "9", count: 32), key: key,
                                                bytes: replacement, version: "b") { try $0() }
            XCTFail("Pair switch must not silently discard undelivered text")
        } catch let issue as DeviceMessageIssue {
            guard case .changePair = issue else { return XCTFail("Wrong failure") }
        }
        let authorized = try await Snapshot.installCloud(channel: pair, key: key,
                                                         bytes: replacement, version: "c") { try $0() }
        XCTAssertEqual(authorized.messages.messages, restored.messages.messages)
        XCTAssertThrowsError(try restored.commitMessages(restored.messages))
        Snapshot.remove()
        XCTAssertThrowsError(try authorized.commitMessages(authorized.messages))
        let clean = try await Snapshot.installCloud(channel: pair, key: key, bytes: first, version: "d") { try $0() }
        XCTAssertTrue(clean.messages.messages.isEmpty)
        XCTAssertNotEqual(clean.messages.client, opened.messages.client)
    }
}
