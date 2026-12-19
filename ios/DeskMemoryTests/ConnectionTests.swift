import XCTest
@testable import DeskMemory

final class ConnectionTests: XCTestCase {
    private let digest = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    private let code = String(repeating: "A", count: 41) + "_-"

    private func qr(_ host: String, port: Int = 44201) throws -> String {
        let input: [String: Any] = ["v": 1, "host": host, "port": port, "pin": digest, "code": code]
        return String(decoding: try JSONSerialization.data(withJSONObject: input), as: UTF8.self)
    }

    func testOnlyCanonicalTailnetIPsAndExpectedFingerprint() throws {
        for host in ["100.64.0.1", "100.100.1.51", "100.127.255.254"] {
            let parsed = try Endpoint.parse(qr(host))
            XCTAssertEqual(parsed.code, code)
            XCTAssertEqual(parsed.endpoint.port, 44201)
            XCTAssertEqual(parsed.endpoint.host, host)
            XCTAssertTrue(parsed.endpoint.matches(Data("abc".utf8)))
            XCTAssertFalse(parsed.endpoint.matches(Data("abd".utf8)))
        }
        for host in ["100.63.255.255", "100.128.0.0", "127.0.0.1", "10.0.0.1", "192.168.1.1",
                     "100.64.1.256", "100.064.1.2", "100.64.01.1", "100.64..2", "100.64.1.2.",
                     "100.64.1.2@invalid.test", "100.64.1.2:99", "100.64.1.2/other",
                     "100.64.1.2?token=x", "100.64.1.2\n", "::1", "localhost", "example.test"] {
            XCTAssertThrowsError(try Endpoint.parse(qr(host)), host)
        }
    }

    func testRejectBadPairingFields() throws {
        let host = "100.64.1.1"
        let text = try qr(host)
        for port in [-1, 0, 65536] {
            XCTAssertThrowsError(try Endpoint.parse(qr(host, port: port)))
        }
        for input in [text.replacingOccurrences(of: digest, with: digest.uppercased()),
                      text.replacingOccurrences(of: code, with: code + "="),
                      text.replacingOccurrences(of: code, with: "invalid"),
                      text.replacingOccurrences(of: code, with: String(repeating: "/", count: 43)),
                      text + String(repeating: " ", count: 1025), "https://100.64.1.1/", "{}"] {
            XCTAssertThrowsError(try Endpoint.parse(input))
        }
    }

    func testDownloadedFilesAreContainedAndNeverOverwriteOneAnother() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let original = folder.appendingPathComponent("first")
        let duplicate = folder.appendingPathComponent("second")
        try Data("one".utf8).write(to: original)
        try Data("two".utf8).write(to: duplicate)
        let first = Download(original)
        for name in ["", ".", "..", "../secret", "nested/file", "nested\\file", "abc:txt", "name\n.txt"] {
            XCTAssertThrowsError(try first.stage(named: name))
        }
        let url = try first.stage(named: "记录.txt")
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) }
        let url2 = try Download(duplicate).stage(named: "记录.txt")
        defer { try? FileManager.default.removeItem(at: url2.deletingLastPathComponent()) }
        XCTAssertNotEqual(url, url2)
        XCTAssertEqual(try Data(contentsOf: url), Data("one".utf8))
        XCTAssertEqual(try Data(contentsOf: url2), Data("two".utf8))
    }

    func testMixedRowsAndOptionalWireFields() throws {
        let wire = """
        {"items":[{"id":"5","kind":"screen","title":"Example","ts":15,"app":"Mail","text":"","image":true},
        {"id":"5","kind":"chat","title":"Recap","ts":16,"app":"","text":"","image":false,
          "turns":[{"q":"What?","answer":"Example","ts":15.5}]}],"next":"opaque"}
        """
        let page = try JSONDecoder().decode(RecordPage.self, from: Data(wire.utf8))
        XCTAssertNotEqual(page.items[0].rowID, page.items[1].rowID)
        XCTAssertEqual(page.items[1].turns?.first?.answer, "Example")
        XCTAssertNil(page.items[0].done)
        XCTAssertEqual(page.next, "opaque")
    }

    @MainActor
    func testDemoNeverRequiresDesktopAndDisconnectClosesReads() async throws {
        let connection = Connection()
        connection.demo()
        XCTAssertTrue(connection.isDemo)
        let page = try await connection.list(kind: "all")
        XCTAssertFalse(page.items.isEmpty)
        let files = try await connection.files()
        XCTAssertTrue(files.isEmpty)
        connection.disconnect()
        XCTAssertNil(connection.session)
        do {
            _ = try await connection.list(kind: "all")
            XCTFail("No live requests without pairing")
        } catch let error as PhoneError {
            XCTAssertEqual(error.code, "unauthorized")
        }
    }
}
