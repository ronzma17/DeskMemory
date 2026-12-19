import XCTest
@testable import DeskMemory

private let sampleChannel = String(repeating: "a", count: 32)
private let sampleLabel = "dm1-" + sampleChannel + "-p-" + String(repeating: "b", count: 32)

// Synthetic desktop bytes produced by deskmemory.phone_drive with bytes(range(32)).
private let sampleKey = Data((0..<32).map { UInt8($0) })
private let sealedDescription = "/Mu4CTZd2uy/XUUzwW5IHC/mSS3tKNwdjScn8QuAoy5oottRwWH6PBDIee0dmNkWNV3thYexslo1F5sUifdAOzn/PRDmY6wwmoSkpOw="
private let sealedContent = "SCIPmmUAZoE0DG0zKLwCFOZ5W6PTvnVzBcn2RVzkRmF3jXEZtCJRew=="

/// No network or Google account is used, including on the simulator.
private final class DriveFixtureProtocol: URLProtocol {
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
        guard request.value(forHTTPHeaderField: "Authorization") == "Bearer sample" else {
            send(401, Data())
            return
        }
        let entry: [String: String] = ["name": sampleLabel, "id": "incoming", "size": "40",
                                       "description": sealedDescription]
        switch (request.httpMethod, url.path) {
        case ("GET", "/drive/v3/files") where args["spaces"] == "appDataFolder":
            if args["q"]?.contains("name = 'dm1-" + sampleChannel + "-s'") == true {
                let row = ["id": "snapshot", "name": "dm1-" + sampleChannel + "-s", "version": "9", "size": "64"]
                json(["files": [row]])
            } else if args["q"]?.contains("name contains 'dm1-" + sampleChannel + "-p-'") == true {
                var altered = entry
                altered["name"] = sampleLabel.replacingOccurrences(of: "-p-", with: "-d-")
                json(["files": [entry, altered]])
            } else { send(400, Data()) }
        case ("GET", "/drive/v3/files/incoming"):
            if args["alt"] == "media" { send(200, Data(base64Encoded: sealedContent)!) }
            else { json(entry) }
        case ("GET", "/drive/v3/files/snapshot") where args["alt"] == "media":
            send(200, Data(repeating: 7, count: 64))
        case ("POST", "/upload/drive/v3/files") where args["uploadType"] == "resumable":
            guard request.value(forHTTPHeaderField: "X-Upload-Content-Length") == "40" else {
                send(400, Data())
                return
            }
            send(200, Data(), ["Location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=test"])
        case ("PUT", "/upload/drive/v3/files") where args["upload_id"] == "test":
            json(["id": "outgoing", "size": "40"])
        default:
            send(400, Data())
        }
    }
}

final class PhoneDriveTests: XCTestCase {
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
        let path = try await drive.download(file) { _ in }
        defer { try? FileManager.default.removeItem(at: path.deletingLastPathComponent()) }
        XCTAssertEqual(try Data(contentsOf: path), Data("Hello 苹果".utf8))
        let receipt = try await drive.upload(path) { _ in }
        XCTAssertEqual(receipt.id, "outgoing")
        XCTAssertEqual(receipt.size, file.size)
        XCTAssertEqual(receipt.name, file.name)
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
