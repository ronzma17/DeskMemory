import CryptoKit
import XCTest
@testable import DeskMemory

private let sampleChannel = String(repeating: "a", count: 32)
private let presenceLabel = "dm1-" + sampleChannel + "-d-6fa2ad46c9f17f75e3d835d36b6b41a6"
private let presenceValue = "1700000000:977e70e5197653efa4930107917bf126"
private let desktopLabel = "dm1-" + sampleChannel + "-p-2ee2b9d98d306d39013a5fd4e1999de4"
private let desktopValue = "1700000000:fabb5ae6c917ea186d799d76b5f25c90"
private let sampleLabel = "dm1-" + sampleChannel + "-p-" + String(repeating: "b", count: 32)

// Synthetic desktop bytes produced by deskmemory.phone_drive with bytes(range(32)).
private let sampleKey = Data((0..<32).map { UInt8($0) })
private let sealedDescription = "/Mu4CTZd2uy/XUUzwW5IHC/mSS3tKNwdjScn8QuAoy5oottRwWH6PBDIee0dmNkWNV3thYexslo1F5sUifdAOzn/PRDmY6wwmoSkpOw="
private let sealedContent = "SCIPmmUAZoE0DG0zKLwCFOZ5W6PTvnVzBcn2RVzkRmF3jXEZtCJRew=="
private let todoPrefix = "dm1-" + sampleChannel + "-t"
private let todoPlain = Data(#"{"title":"会面","v":1}"#.utf8)
private let todoTS = Data(base64Encoded: "AAECAwQFBgcICQoLPCCicrGJpzm3Y3M3KwDlz6H6pULSQW4BnXDwvALKqsf4irpLZXorCQ==")!
private let todoTW = Data(base64Encoded: "DA0ODxAREhMUFRYX49wdsQsamXENCKxpC2K7RXcvz5jURwrX9vzupIntDGBlJ4u/uxfpZg==")!

/// No network or Google account is used, including on the simulator.
private final class DriveFixtureProtocol: URLProtocol {
    private final class Counter: @unchecked Sendable {
        private let lock = NSLock()
        private var count = 0
        func increment() { lock.withLock { count += 1 } }
        var value: Int { lock.withLock { count } }
    }
    private static let desktopPolls = Counter()
    static var pollCount: Int { desktopPolls.value }
    private static let todoDownloads = Counter()
    static var downloadCount: Int { todoDownloads.value }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard let url = request.url, let address = URLComponents(url: url, resolvingAgainstBaseURL: false)
        else { return }
        let args = Dictionary(uniqueKeysWithValues: (address.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        func send(_ status: Int, _ data: Data, _ headers: [String: String] = [:]) {
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1",
                                           headerFields: headers)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        }
        func json(_ object: [String: Any]) {
            send(200, try! JSONSerialization.data(withJSONObject: object))
        }
        let auth = request.value(forHTTPHeaderField: "Authorization") ?? ""
        if auth.hasPrefix("Bearer todo") {
            let desktop = todoPrefix + "s", phone = todoPrefix + "w"
            let size = String(todoTS.count)
            switch (request.httpMethod, url.path) {
            case ("GET", "/drive/v3/files") where args["spaces"] == "appDataFolder":
                guard args["orderBy"] == "modifiedTime desc", args["pageSize"] == "1",
                      let query = args["q"], [desktop, phone].contains(where: {
                          query == "trashed = false and name = '" + $0 + "'"
                      }) else { send(400, Data()); return }
                if auth == "Bearer todoEmpty" { json(["files": []]); return }
                let reading = query.contains(desktop)
                var row = ["id": reading ? "computer" : "mobile", "name": reading ? desktop : phone,
                           "version": "7", "size": size, "mimeType": "application/octet-stream"]
                if auth == "Bearer todoBadID" { row["id"] = "foreign/id" }
                if auth == "Bearer todoBadName" { row["name"] = sampleLabel }
                if auth == "Bearer todoOversize" { row["size"] = String(2 * 1024 * 1024 + 29) }
                if auth == "Bearer todoRevision" { row["version"] = "" }
                if auth == "Bearer todoMime" { row["mimeType"] = "application/vnd.google-apps.folder" }
                json(["files": [row]])
            case ("GET", "/drive/v3/files/computer") where args["alt"] == "media":
                Self.todoDownloads.increment()
                var bytes = auth == "Bearer todoReflection" ? todoTW : todoTS
                if auth == "Bearer todoDamaged" { bytes[16] ^= 1 }
                if auth == "Bearer todoTruncated" { bytes.removeLast() }
                send(200, bytes)
            case ("POST", "/upload/drive/v3/files") where args["uploadType"] == "multipart":
                guard auth == "Bearer todoEmpty",
                      request.value(forHTTPHeaderField: "Content-Type")?.hasPrefix("multipart/related;") == true
                else { send(400, Data()); return }
                json(["id": "mobile", "name": phone, "size": size])
            case ("PATCH", "/upload/drive/v3/files/mobile") where args["uploadType"] == "media":
                guard auth != "Bearer todoEmpty",
                      request.value(forHTTPHeaderField: "Content-Type") == "application/octet-stream"
                else { send(400, Data()); return }
                let id = auth == "Bearer todoBadAck" ? "different" : "mobile"
                json(["id": id, "name": phone, "size": size])
            default:
                send(400, Data())
            }
            return
        }
        if auth == "Bearer desktop" { Self.desktopPolls.increment() }
        guard ["Bearer sample", "Bearer revised", "Bearer damaged", "Bearer desktop",
               "Bearer full", "Bearer badReply"].contains(auth) else {
            send(401, Data())
            return
        }
        let entry = ["name": sampleLabel, "id": "incoming", "size": "40",
                     "description": sealedDescription, "version": "6"]
        switch (request.httpMethod, url.path) {
        case ("GET", "/drive/v3/files") where args["spaces"] == "appDataFolder":
            if args["q"]?.contains("name = 'dm1-" + sampleChannel + "-s'") == true {
                let row = ["id": "snapshot", "name": "dm1-" + sampleChannel + "-s", "version": "9", "size": "64"]
                json(["files": [row]])
            } else if args["q"]?.contains("name = '" + presenceLabel + "'") == true {
                if auth == "Bearer sample" { json(["files": []]); return }
                let marker = ["name": presenceLabel, "id": "presence", "size": "0",
                              "description": auth == "Bearer damaged" ? presenceValue + "x" : presenceValue]
                json(["files": [marker]])
            } else if args["q"]?.contains("name contains 'dm1-" + sampleChannel + "-p-'") == true {
                let reply = ["name": desktopLabel, "id": "desktop", "description": desktopValue]
                if auth == "Bearer desktop" {
                    var older = reply
                    older["description"] = ImportReceipt.desktop(channel: sampleChannel, key: sampleKey, at: 1699999999)
                    older["size"] = "0"
                    older["id"] = "older"
                    json(["files": [reply, entry, older]])
                    return
                }
                if auth == "Bearer full" {
                    guard args["pageSize"] == "101" else { send(400, Data()); return }
                    var rows = [reply]
                    for index in 0..<100 {
                        var file = entry
                        file["id"] = "incoming_\(index)"
                        rows.append(file)
                    }
                    json(["files": rows])
                    return
                }
                if auth == "Bearer badReply" {
                    var rows = [entry]
                    for (key, value) in [("name", presenceLabel), ("size", "1"), ("id", "bad/id"),
                                         ("description", presenceValue), ("description", desktopValue + "x")] {
                        var altered = reply
                        altered[key] = value
                        rows.append(altered)
                    }
                    json(["files": rows])
                    return
                }
                var altered = entry
                altered["name"] = sampleLabel.replacingOccurrences(of: "-p-", with: "-d-")
                json(["files": [entry, altered]])
            } else { send(400, Data()) }
        case ("GET", "/drive/v3/files/incoming"):
            if args["alt"] == "media" {
                var content = Data(base64Encoded: sealedContent)!
                if auth == "Bearer damaged" { content[31] ^= 1 }
                send(200, content)
            } else {
                var current = entry
                if auth == "Bearer revised" { current["version"] = "7" }
                json(current)
            }
        case ("GET", "/drive/v3/files/snapshot") where args["alt"] == "media":
            send(200, Data(repeating: 7, count: 64))
        case ("POST", "/drive/v3/files") where args["fields"] == "id":
            guard auth == "Bearer sample" else { send(400, Data()); return }
            json(["id": "confirmation"])
        case ("PATCH", "/drive/v3/files/confirmation") where auth == "Bearer sample":
            json(["id": "confirmation"])
        case ("PATCH", "/drive/v3/files/presence") where auth == "Bearer revised":
            json(["id": "presence"])
        case ("POST", "/upload/drive/v3/files") where args["uploadType"] == "resumable":
            guard request.value(forHTTPHeaderField: "X-Upload-Content-Length") == "40" else {
                send(400, Data())
                return
            }
            send(200, Data(), ["Location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=test"])
        case ("PUT", "/upload/drive/v3/files") where args["upload_id"] == "test":
            json(["id": "outgoing", "size": auth == "Bearer damaged" ? "39" : "40"])
        default:
            send(400, Data())
        }
    }
}

final class PhoneDriveTests: XCTestCase {
    func testTodosMatchPythonAndSkipUnchangedDesktopRevisions() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let first = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "todoEmpty", http: http)
        let absent = try await first.readTodos(ifChanged: nil)
        XCTAssertNil(absent)
        try await first.writeTodos(todoPlain)
        let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "todo", http: http)
        let read = try await drive.readTodos(ifChanged: "computer:6")
        let fetched = try XCTUnwrap(read)
        XCTAssertEqual(fetched.bytes, todoPlain)
        XCTAssertEqual(fetched.version, "computer:7")
        let count = DriveFixtureProtocol.downloadCount
        let unchanged = try await drive.readTodos(ifChanged: fetched.version)
        XCTAssertNil(unchanged)
        XCTAssertEqual(count, DriveFixtureProtocol.downloadCount)
        try await drive.writeTodos(todoPlain)
        let mobile = try AES.GCM.SealedBox(combined: todoTW)
        let plain = try AES.GCM.open(mobile, using: SymmetricKey(data: sampleKey),
                                     authenticating: Data((todoPrefix + "w").utf8))
        XCTAssertEqual(plain, todoPlain)
    }

    func testTodoFilesRejectCorruptionOversizeAndWrongDirection() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        func drive(_ token: String) -> PhoneDrive {
            PhoneDrive(channel: sampleChannel, key: sampleKey, token: "todo" + token, http: http)
        }
        let invalid = ["BadID", "BadName", "Mime", "Oversize"]
        for mode in invalid + ["Revision", "Reflection", "Damaged", "Truncated"] {
            do {
                _ = try await drive(mode).readTodos(ifChanged: nil)
                XCTFail("A bad revision or envelope must never be merged")
            } catch let issue as PhoneError {
                XCTAssertEqual(issue.code, mode == "Truncated" ? "incomplete" : "invalid")
            }
        }
        for mode in invalid + ["BadAck"] {
            do {
                try await drive(mode).writeTodos(todoPlain)
                XCTFail("An unexpected file or receipt must not acknowledge pending edits")
            } catch let issue as PhoneError {
                XCTAssertEqual(issue.code, mode == "BadAck" ? "incomplete" : "invalid")
            }
        }
        do {
            try await drive("").writeTodos(Data(repeating: 0, count: 2 * 1024 * 1024 + 1))
            XCTFail("Oversized documents should fail locally")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "too_large") }
    }

    func testDesktopReplyMatchesPythonAndExpiresFromPhoneTime() {
        let time = Date(timeIntervalSince1970: 1700000000)
        func read(_ value: String, age: TimeInterval = 0) -> Int64? {
            ImportReceipt.desktopStamp(value, channel: sampleChannel, key: sampleKey,
                                      now: time.addingTimeInterval(age))
        }
        XCTAssertEqual("dm1-" + sampleChannel + "-p-" + ImportReceipt.desktop(channel: sampleChannel, key: sampleKey),
                       desktopLabel)
        XCTAssertEqual(ImportReceipt.desktop(channel: sampleChannel, key: sampleKey, at: 1700000000), desktopValue)
        XCTAssertEqual(read(desktopValue, age: 34.9), 1700000000)
        XCTAssertNil(read(desktopValue, age: 35))
        XCTAssertEqual(read(desktopValue, age: -5), 1700000000)
        XCTAssertNil(read(desktopValue, age: -6))
        XCTAssertNil(read(presenceValue))
        XCTAssertNil(read("0" + desktopValue))
        XCTAssertNil(read(desktopValue + ":"))
        XCTAssertNil(read(ImportReceipt.desktop(channel: String(repeating: "b", count: 32), key: sampleKey, at: 1700000000)))
        XCTAssertNil(read(ImportReceipt.desktop(channel: sampleChannel, key: Data(repeating: 1, count: 32), at: 1700000000)))
    }

    func testInboxReadsFreshDesktopReplyAlongsideFilesInOnePoll() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let now = Date(timeIntervalSince1970: 1700000000)
        let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "desktop", http: http)
        let before = DriveFixtureProtocol.pollCount
        let inbox = try await drive.inbox(now: now)
        XCTAssertEqual(DriveFixtureProtocol.pollCount, before + 1)
        XCTAssertEqual(inbox.desktopStamp, 1700000000)
        XCTAssertEqual(inbox.files.map(\.name), ["报价.txt"])
        let stale = try await drive.inbox(now: now.addingTimeInterval(35))
        XCTAssertNil(stale.desktopStamp)
        XCTAssertEqual(stale.files, inbox.files)
        let full = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "full", http: http)
        let page = try await full.inbox(now: now)
        XCTAssertEqual(page.files.count, 100)
        XCTAssertEqual(page.desktopStamp, 1700000000)
        for token in ["badReply", "sample"] {
            let other = PhoneDrive(channel: sampleChannel, key: sampleKey, token: token, http: http)
            let result = try await other.inbox(now: now)
            XCTAssertNil(result.desktopStamp)
            XCTAssertEqual(result.files, inbox.files)
        }
    }

    func testReceiptMatchesDesktopAndDoesNotRequireAFileUpload() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "sample", http: http)
        XCTAssertEqual(ImportReceipt.tag(channel: sampleChannel, key: sampleKey), "bd26a542129eb4699a97855328ba90bf")
        try await drive.acknowledgeImport()
    }

    func testPresenceMatchesDesktopAndReusesOnlyItsOwnMarker() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        XCTAssertEqual("dm1-" + sampleChannel + "-d-" + ImportReceipt.presence(channel: sampleChannel, key: sampleKey),
                       presenceLabel)
        XCTAssertEqual(ImportReceipt.presence(channel: sampleChannel, key: sampleKey, at: 1700000000), presenceValue)
        XCTAssertNotEqual(ImportReceipt.presence(channel: sampleChannel, key: sampleKey, at: 1700000001), presenceValue)
        let first = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "sample", http: http)
        let created = try await first.publishPresence(nil)
        _ = try await first.publishPresence(created)
        let resumed = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "revised", http: http)
        _ = try await resumed.publishPresence(nil)
        let unrelated = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "damaged", http: http)
        do {
            _ = try await unrelated.publishPresence(nil)
            XCTFail("A marker without a valid timestamp proof must never be modified")
        } catch let error as PhoneError {
            XCTAssertEqual(error.code, "invalid")
        }
    }

    @MainActor
    func testDriveQueriesTransferAndSkipUnchangedSnapshot() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "sample", http: http)
        let fetched = try await drive.snapshot(ifChanged: nil)
        let snapshot = try XCTUnwrap(fetched)
        XCTAssertEqual(snapshot.bytes, Data(repeating: 7, count: 64))
        let unchanged = try await drive.snapshot(ifChanged: snapshot.version)
        XCTAssertNil(unchanged)
        let rows = try await drive.files()
        XCTAssertEqual(rows.count, 1)
        let file = try XCTUnwrap(rows.first)
        XCTAssertEqual(file.name, "报价.txt")
        XCTAssertEqual(file.size, 12)
        XCTAssertEqual(file.ts, 1700000000.5)
        var received = [Double]()
        let path = try await drive.download(file) { received.append($0) }
        defer { try? FileManager.default.removeItem(at: path.deletingLastPathComponent()) }
        XCTAssertEqual(try Data(contentsOf: path), Data("Hello 苹果".utf8))
        var sent = [Double]()
        let receipt = try await drive.upload(path) { sent.append($0) }
        XCTAssertEqual(receipt.id, "outgoing")
        XCTAssertEqual(receipt.size, file.size)
        XCTAssertEqual(receipt.name, file.name)
        await Task.yield()
        for updates in [sent, received] {
            XCTAssertEqual(updates.last, 1)
            XCTAssertTrue(updates.dropLast().allSatisfy { $0 < 1 })
            XCTAssertEqual(updates, updates.sorted())
        }
    }

    @MainActor
    func testFailedTransfersNeverReachOne() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        var updates = [Double]()
        for (mode, expected) in [("revised", "missing"), ("damaged", "invalid")] {
            let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: mode, http: http)
            let rows = try await drive.files()
            let file = try XCTUnwrap(rows.first)
            do {
                _ = try await drive.download(file) { updates.append($0) }
                XCTFail("Only the listed, authenticated revision can be received")
            } catch let issue as PhoneError { XCTAssertEqual(issue.code, expected) }
        }
        let drive = PhoneDrive(channel: sampleChannel, key: sampleKey, token: "damaged", http: http)
        let source = try DriveEnvelope.temp()
        defer { withExtendedLifetime(source) {} }
        try Data("Hello 苹果".utf8).write(to: source.url)
        do {
            _ = try await drive.upload(source.url) { updates.append($0) }
            XCTFail("A mismatched receipt size must not mark the upload complete")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "incomplete") }
        await Task.yield()
        XCTAssertFalse(updates.contains(1))
    }

    @MainActor
    func testProgressCoalescesAndDiscardsLateEvents() async {
        let first = expectation(description: "Coalesced progress")
        var values = [Double]()
        let meter = TransferProgress { value in
            values.append(value)
            if values.count == 1 { first.fulfill() }
        }
        for n in 1...10_000 { meter.report(Int64(n), of: 10_000) }
        await fulfillment(of: [first], timeout: 2)
        XCTAssertEqual(values, [0.99])
        meter.complete()
        meter.complete()
        meter.report(50, of: 100)
        let canceled = TransferProgress { _ in XCTFail("Discard pending updates on cancel") }
        canceled.report(80, of: 100)
        canceled.close()
        canceled.complete()
        await Task.yield()
        XCTAssertEqual(values, [0.99, 1])
    }

    func testDriveRejectsInvalidCredentialsAndLabels() async throws {
        let http = DriveTransport.makeSession(protocols: [DriveFixtureProtocol.self])
        defer { http.invalidateAndCancel() }
        for (channel, expected) in [(sampleChannel, "drive_auth"), ("invalid'", "qr")] {
            let drive = PhoneDrive(channel: channel, key: sampleKey, token: "old", http: http)
            do {
                _ = try await drive.files()
                XCTFail("Expected transfer failure")
            } catch let e as PhoneError { XCTAssertEqual(e.code, expected) }
        }
        let path = "/upload/drive/v3/files?upload_id=test"
        XCTAssertTrue(PhoneDrive.uploadLocation("https://www.googleapis.com" + path))
        for base in ["http://www.googleapis.com", "https://www.googleapis.com.example.org",
                     "https://test@www.googleapis.com", "https://www.googleapis.com:8443",
                     "https://www.googleapis.com/mismatch"] {
            XCTAssertFalse(PhoneDrive.uploadLocation(base + path))
        }
    }

    func testMetadataAndUnsafeNames() throws {
        for name in ["../ab", ".hidden", "x\u{202E}fdp.exe", "LPT1", "LPT1 .txt", "a\\b.txt", String(repeating: "a", count: 226)] {
            XCTAssertFalse(DriveEnvelope.Metadata(name: name, size: 11, ts: 1).valid)
        }
        let metadata = DriveEnvelope.Metadata(name: "test.txt", size: 0, ts: 0)
        let encoded = try DriveEnvelope.sealMetadata(metadata, label: sampleLabel, key: sampleKey)
        XCTAssertEqual(try DriveEnvelope.openMetadata(encoded, label: sampleLabel, key: sampleKey).name, "test.txt")
        XCTAssertThrowsError(try DriveEnvelope.openMetadata(encoded, label: sampleLabel + "x", key: sampleKey))
        XCTAssertThrowsError(try DriveEnvelope.openMetadata(sealedDescription, label: sampleLabel,
                                                           key: Data(repeating: 0, count: 32)))
    }

    func testEmptyAndMultiChunkFilesRejectTampering() throws {
        for n in [0, DriveEnvelope.chunk, DriveEnvelope.chunk + 11] {
            let source = try DriveEnvelope.temp()
            let data = Data(repeating: 42, count: n)
            try data.write(to: source.url)
            let encrypted = try DriveEnvelope.transform(source.url, size: n, label: sampleLabel,
                                                        key: sampleKey, encrypt: true)
            let result = try DriveEnvelope.transform(encrypted.url, size: n, label: sampleLabel,
                                                     key: sampleKey, encrypt: false)
            XCTAssertEqual(try Data(contentsOf: result.url), data)
            var payload = try Data(contentsOf: encrypted.url)
            XCTAssertEqual(payload.count, DriveEnvelope.wireBytes(n))
            payload[payload.count - 1] ^= 1
            try payload.write(to: encrypted.url)
            XCTAssertThrowsError(try DriveEnvelope.transform(encrypted.url, size: n, label: sampleLabel,
                                                             key: sampleKey, encrypt: false))
            withExtendedLifetime((source, encrypted, result)) {}
        }
    }
}
