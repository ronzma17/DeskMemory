import XCTest
import Security
@testable import DeskMemory

final class OfflineTests: XCTestCase {
    // Synthetic fixtures emitted by deskmemory.phone_sync.seal with bytes(0...31).
    // Keep the wire format cross-platform. No desktop credentials or user history.
    let key = Data((0..<32).map { UInt8($0) })
    let first = Data(base64Encoded: "RE1TTkFQMQoAAAMRoSLNikVcWiQ+j/0tH4t5inlF4RND1QZTE5kQZe7pKgNpM6aHzw8dE3mzq2jZeDdDr3GzlLo+uh2dUJIA6JJhUgntENN5VEpf7xKAT0pyvrPkzEBhAXlJ9yLYSdG8WRyh5LntRVlMU9lyDPCj3WSLLrJnpCfH9IsEpnoMmn2Ag5zgh0cCpjFmO/D1rAX4e/qLNAIga4mbq/wTqjVmKdl4n29Il6Y9QnoHk8znNroRwoL/rMS5vZTaE2e8WrgFsConyyh7hMLt1XPbmx5oo+3q0Yp7yGFiA48s8E5HzExYT68YVpmn5NziKokDewa6L8l1vxA0uNk6mKLW8ZjsY3ERxB5xPydh77eGUIIFEq+qv8TFgVRbQI4o9Anpn1U8D9rpdGLoaUeHuptXX1QlbNzUPpmn3YHF80orpUYrvbz9YLMkrWi47V19Y6X9W45WReNknYBMYQ04jcOUsMI=")!
    let replacement = Data(base64Encoded: "RE1TTkFQMQoAAAKr4kdiJ14cHLERFxS16xMCtSbKVor9+UkP5rP6pEDPap25NkZD+fvK0I8D9BPJ21LO5xBJk111zdymphRGzoNhtyCH5Go3NzBKvHPizLQBniuxpq8dwQHFP/AS1qkSnlaYC+HfA9lopeBOxkFyIDL2r5LOFNS2R7chKdQadrDcSqIprsagodMR6O7l3yndT11b3nFD3IP1UtjBsq4ssvj9b0BCKeBS5WjszffWitqmyW5riITQH732IoKKYBHS4pWCsBso1EuvulWyyMsjIs/jRXcaZob8iTSzNjf+t/N6Bc6jh5H4fP7pNwEieJAs0+7hgSG6gl/zMYzfmHuMU0kqnsGlXxIciu7I60QtD+zCoesE6LiACTLQ5Gtqcyc5KAyxSOaZaSCT0tPfV9r0KpgL1kAftlBlyl1bTV1zF63RwdtKgsnwKcEkfHnx5qw=")!

    @MainActor
    func testPythonDesktopPreferenceSurvivesInstallAndOldArchivesRemainReadable() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let export = try XCTUnwrap(Data(base64Encoded: "RE1TTkFQMQoAAABsi8pc2w3I8nl2aTtQLhCbNcwMLSJ8aW1roWnS5ZVWtPGtoQMfn3cb6ZWuUDD96u2MiTItsK4LST89fw1b9nRj4TJBnWYO75BHUNxR23/700Kdqg8SqT/WDiPF0975l0nV0a6zdT99eQN+8EdTrZ4ThMtE4bt3XOu2l3lSl6vl"))
        let current = try await Snapshot.installCloud(channel: channel, key: key, bytes: export,
                                                       version: "model") { try $0() }
        XCTAssertEqual(current.desktopAskModel, "claude-haiku-5-5")
        let resumed = try await Snapshot.resume()
        XCTAssertEqual(resumed?.desktopAskModel, "claude-haiku-5-5")
        XCTAssertNil(try Archive.decode(first, key: key).askModel)
    }

    func testReadDesktopFormatAndRejectDamage() throws {
        let snapshot = try Archive.decode(first, key: key)
        XCTAssertEqual(snapshot.items.count, 6)
        XCTAssertEqual(snapshot.images["screen/1"], Data("preview".utf8))
        var damaged = first
        damaged[33] ^= 1
        XCTAssertThrowsError(try Archive.decode(damaged, key: key))
        XCTAssertThrowsError(try Archive.decode(first, key: Data(repeating: 0, count: 32)))
        XCTAssertThrowsError(try Archive.decode(Data(first.prefix(20)), key: key))
        let index = OfflineIndex(snapshot)
        XCTAssertEqual(index.page(kind: "all", q: "苹果", day: "", cursor: "").items.count, 3)
        XCTAssertEqual(index.page(kind: "all", q: "０１２３", day: "", cursor: "").items.count, 1)
        XCTAssertTrue(index.page(kind: "all", q: "missing", day: "", cursor: "").items.isEmpty)
        XCTAssertEqual(index.page(kind: "chat", q: "meeting", day: "", cursor: "").items.first?.title, "Notes")
        XCTAssertEqual(index.page(kind: "timeline", q: "0123", day: "", cursor: "").items.first?.id, "1")
        XCTAssertEqual(index.page(kind: "todo", q: "", day: "", cursor: "").items.first?.done, false)
        XCTAssertTrue(index.page(kind: "all", q: "", day: "2012-01-01", cursor: "").items.isEmpty)
    }

    private let channel = String(repeating: "7f", count: 16)

    @MainActor
    private func sample() async throws -> Snapshot {
        try await Snapshot.installCloud(channel: channel, key: key, bytes: first, version: "a") { try $0() }
    }

    // Construct an actual previous-version plist around synthetic data with
    // its own keychain entry. The retired fields must never be used for I/O.
    @MainActor
    private func legacy(native: Bool) async throws -> Snapshot {
        let initial = try await sample()
        let file = InboxHistory.file.deletingLastPathComponent().appendingPathComponent("records.plist")
        var fields: [String: Any] = ["folder": true, "keyID": initial.inboxHistory.pair, "bytes": first]
        if native {
            fields["iCloud"] = ["channel": channel, "identity": Data(repeating: 3, count: 32)] as [String: Any]
        } else {
            fields["bookmark"] = Data("obsolete".utf8)
        }
        try PropertyListSerialization.data(fromPropertyList: fields, format: .binary, options: 0)
            .write(to: file, options: [.atomic, .completeFileProtection])
        let restored = try await Snapshot.resume()
        return try XCTUnwrap(restored)
    }

    @MainActor
    func testColdStartWithoutComputerOrDrive() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let opened = try await sample()
        XCTAssertEqual(opened.session.name, "Test Mac")
        XCTAssertTrue(Snapshot.hasSavedSession)
        let resumed = try await Snapshot.resume()
        let local = try XCTUnwrap(resumed)
        let results = await local.list(kind: "all", q: "苹果", day: "", cursor: "")
        XCTAssertEqual(results.items.count, 3)
        let chat = try XCTUnwrap(results.items.first { $0.kind == "chat" })
        XCTAssertEqual(try local.detail(chat).turns?.first?.answer, "Meeting 苹果")
        Snapshot.remove()
        let cleared = try await Snapshot.resume()
        XCTAssertNil(cleared)
    }

    @MainActor
    func testUpdateRemovesDeletedRowsAndRejectsRollback() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let opened = try await sample()
        let oldRows = await opened.list(kind: "clip", q: "", day: "", cursor: "")
        let deleted = try XCTUnwrap(oldRows.items.first)
        let changed = await opened.refresh { version in
            XCTAssertEqual(version, "a")
            return (self.replacement, "b")
        }
        XCTAssertTrue(changed)
        XCTAssertThrowsError(try opened.detail(deleted))
        let rolledBack = await opened.refresh { version in
            XCTAssertEqual(version, "b")
            return (self.first, "c")
        }
        XCTAssertFalse(rolledBack)
        let restored = try await Snapshot.resume()
        let after = await restored?.list(kind: "clip", q: "", day: "", cursor: "")
        XCTAssertEqual(after?.items.count, 0)
    }

    @MainActor
    func testRemovingCopyWhileDriveRefreshesPreventsResurrection() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let opened = try await sample()
        let changed = await opened.refresh { _ in
            Snapshot.remove()
            return (self.replacement, "b")
        }
        XCTAssertFalse(changed)
        XCTAssertFalse(Snapshot.hasSavedSession)
    }

    @MainActor
    func testUpgradeDiscardsRetiredCredentialAndPreservesSearchableCopy() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        let item: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "com.mydeskmemory.companion.pairing.v1",
            kSecAttrAccount as String: "desktop",
            kSecAttrSynchronizable as String: false
        ]
        try XCTSkipUnless(SecItemCopyMatching(item as CFDictionary, nil) == errSecItemNotFound,
                          "Use a clean simulator")
        var old = item
        old[kSecValueData as String] = Data("obsolete".utf8)
        guard SecItemAdd(old as CFDictionary, nil) == errSecSuccess else {
            return XCTFail("Could not create the test credential")
        }
        defer {
            _ = SecItemDelete(item as CFDictionary)
            connection.disconnect()
            Snapshot.remove()
        }
        _ = try await legacy(native: false)
        await connection.resume()
        XCTAssertEqual(SecItemCopyMatching(item as CFDictionary, nil), errSecItemNotFound)
        XCTAssertTrue(connection.isSnapshot)
        let chat = try await connection.list(kind: "chat", q: "Meeting")
        XCTAssertEqual(chat.items.first?.title, "Notes")
    }

    @MainActor
    func testOfflineChatSearchAndDetailWithoutAI() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        defer { connection.disconnect(); Snapshot.remove() }
        _ = try await legacy(native: false)
        await connection.resume()
        let matches = try await connection.chatEvidence("Meeting")
        let turn = try XCTUnwrap(matches.first { $0.kind == "chat" })
        let detail = try await connection.detail(turn)
        XCTAssertEqual(detail.title, "Notes")
        XCTAssertEqual(detail.turns?.first?.answer, "Meeting 苹果")
        let miss = try await connection.chatEvidence("ZZZunknown")
        XCTAssertTrue(miss.isEmpty)
    }

    @MainActor
    func testChatPostsOnlyTheApprovedModelAndKeepsDraftOnFailure() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        defer { connection.disconnect(); Snapshot.remove() }
        _ = try await legacy(native: false)
        await connection.resume()
        let store = ChatStore()
        try await store.load(connection)
        let user = "sample@example.test"
        let desktop = "claude-haiku-5-5"
        let alternate = "gemini-3.5-flash-lite"
        var sent = [String]()
        var excerpts = [Bool]()
        let credentials = ChatCredentialStore(load: { ChatCredential(user: user, token: "fixture") }, save: { _ in })
        let cloud = ChatCloud(store: credentials, transport: { request in
            if request.url?.path == "/v1/me" {
                let info: ChatRelay.JSON = ["user": user, "models": [desktop, alternate], "plan": "pro"]
                return (try JSONSerialization.data(withJSONObject: info), 200)
            }
            XCTAssertEqual(request.url?.path, "/v1/step")
            let body = try XCTUnwrap(request.httpBody)
            let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? ChatRelay.JSON)
            sent.append(try XCTUnwrap(payload["model"] as? String))
            excerpts.append(String(decoding: body, as: UTF8.self).contains("[Attached file: record excerpts]"))
            if sent.count > 1 { throw CloudProblem.network }
            let response: ChatRelay.JSON = ["candidates": [["content": ["parts": [["text": "Cloud reply"]]]]]]
            let reply: ChatRelay.JSON = ["response": response, "model": desktop]
            return (try JSONSerialization.data(withJSONObject: reply), 200)
        }, foreground: { true })
        await cloud.refresh()
        let key = "ask.includeRecords"
        let previous = UserDefaults.standard.object(forKey: key)
        defer { UserDefaults.standard.set(previous, forKey: key) }
        UserDefaults.standard.set(false, forKey: key) // Old installations still require fresh consent.
        let session = ChatSession()
        session.draft = "Question"
        for id in ["", "unavailable", "auto"] {
            session.prepareModel(id)
            session.send(connection, store: store, cloud: cloud, approved: session.proposal(for: cloud.email))
            XCTAssertNil(session.sending)
            XCTAssertEqual(session.draft, "Question")
        }
        session.prepareModel(desktop)
        session.draft = "screen"
        let previouslyShown = session.proposal(for: cloud.email)
        session.prepareModel(alternate)
        session.prepareModel(desktop)
        session.send(connection, store: store, cloud: cloud, approved: previouslyShown)
        XCTAssertNil(session.sending)
        session.send(connection, store: store, cloud: cloud)
        XCTAssertTrue(session.needsConsent)
        XCTAssertNil(session.sending)
        XCTAssertTrue(sent.isEmpty)
        session.send(connection, store: store, cloud: cloud, approved: session.proposal(for: cloud.email))
        session.prepareModel(alternate)
        XCTAssertEqual(session.model, desktop)
        for _ in 0..<300 where !session.canSwitch { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertNil(session.problem)
        XCTAssertEqual(sent, [desktop])
        XCTAssertEqual(excerpts, [true])
        XCTAssertEqual(session.current(in: store)?.turns.last?.answer, "Cloud reply")
        XCTAssertEqual(session.model, desktop)
        XCTAssertFalse(session.needsConsent)
        session.draft = "screen"
        session.selectMode(.fixed(.medium))
        session.prepareModel(desktop)
        session.send(connection, store: store, cloud: cloud, approved: session.proposal(for: cloud.email))
        XCTAssertNil(session.sending)
        XCTAssertEqual(sent, [desktop])
        session.selectMode(.fixed(.light))
        session.prepareModel(alternate)
        XCTAssertTrue(session.needsConsent)
        session.send(connection, store: store, cloud: cloud)
        XCTAssertNil(session.sending)
        session.send(connection, store: store, cloud: cloud, approved: session.proposal(for: cloud.email))
        for _ in 0..<300 where !session.canSwitch { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(sent, [desktop, alternate])
        XCTAssertEqual(excerpts, [true, true])
        XCTAssertNotNil(session.problem)
        XCTAssertEqual(session.draft, "screen")
        XCTAssertEqual(session.current(in: store)?.turns.count, 1)
    }

    func testFavoritesAndChatPinsArePagedWithoutReorderingSearch() throws {
        var rows: [Record] = []
        for i in 0..<30 {
            rows.append(Record(id: String(i), kind: i == 0 ? "file" : "screen", title: "Row",
                               text: "", ts: Double(1000 - i), app: "Test", image: false, favorite: true,
                               favoriteNote: i == 0 ? "预算" : nil, sectionOrder: 30 - i))
        }
        for i in 0..<300 {
            rows.append(Record(id: String(i), kind: "chat", title: "Chat", text: "", ts: Double(900 - i),
                               app: "", image: false, sectionOrder: i == 299 ? 0 : nil))
        }
        let index = OfflineIndex(Archive(created: 2000, name: "Test", tzOffset: 0, items: rows, images: [:]))
        func pages(_ kind: String) -> [String] {
            var ids: [String] = []
            var cursor = ""
            repeat {
                let page = index.page(kind: kind, q: "", day: "", cursor: cursor)
                ids += page.items.map(\.id)
                cursor = page.next
            } while !cursor.isEmpty && ids.count <= rows.count
            return ids
        }
        XCTAssertEqual(pages("favorite"), (0..<30).reversed().map { String($0) })
        XCTAssertEqual(pages("chat"), ["299"] + (0..<299).map { String($0) })
        XCTAssertEqual(pages("all"), rows.map(\.id))
        XCTAssertEqual(pages("timeline").count, 29)
        let hit = index.page(kind: "favorite", q: "预算", day: "", cursor: "")
        XCTAssertEqual(hit.items.map(\.rowID), ["file/0"])
        XCTAssertEqual(index.record("file/0"), hit.items.first)
    }

    // Keep release decisions independent of simulator host load. Verify the
    // results on every pass and publish timing samples in the xcodebuild log.
    func testFullSizedOfflineIndexAndRepeatedSearch() {
        let body = String(repeating: "Offline planning 项目工作会议 ", count: 56)
        var rows = [Record]()
        for i in 0..<3000 {
            let title = i == 2999 ? "报价-30987654" : "Row " + String(i)
            let kind = i < 1800 ? "screen" : "file"
            let content = i < 1800 ? body : ""
            let row = Record(id: String(i), kind: kind, title: title, text: content,
                             ts: Double(3000 - i), app: "Office", image: false)
            rows.append(row)
        }
        let start = ProcessInfo.processInfo.systemUptime
        let index = OfflineIndex(Archive(created: 3000, name: "Test", tzOffset: 0, items: rows, images: [:]))
        let build = ProcessInfo.processInfo.systemUptime - start
        var milliseconds: [Double] = []
        for n in 0..<20 {
            let term = n.isMultiple(of: 2) ? "报价-３０９８７６５４" : "未找到的编号"
            let begin = ProcessInfo.processInfo.systemUptime
            let results = index.page(kind: "all", q: term, day: "", cursor: "")
            milliseconds.append((ProcessInfo.processInfo.systemUptime - begin) * 1000)
            XCTAssertEqual(results.items.count, n.isMultiple(of: 2) ? 1 : 0)
        }
        milliseconds.sort()
        print("DeskMemory offline 3000 rows, index ms=\(Int(build * 1000)), search ms median=\(milliseconds[10]), p95=\(milliseconds[18])")
    }

    @MainActor
    func testDriveSnapshotKeepsOfflineAccessAndRejectsBadPairing() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let channel = String(repeating: "7f", count: 16)
        let qr = "dmcloud1:" + channel + ":" + key.base64EncodedString()
        let saved = try Snapshot.cloudPair(qr)
        XCTAssertEqual(saved.0, channel)
        XCTAssertEqual(saved.1, key)
        XCTAssertThrowsError(try Snapshot.cloudPair(qr + ":https://example.org"))
        XCTAssertThrowsError(try Snapshot.cloudPair("dmcloud1:bad:" + key.base64EncodedString()))
        defer { Snapshot.remove() }
        var accepted = false
        let initial = try await Snapshot.installCloud(channel: channel, key: key, bytes: first,
                                                       version: "a") { save in try save(); accepted = true }
        XCTAssertTrue(accepted && initial.isCloud)
        do {
            _ = try await Snapshot.installCloud(channel: channel, key: key, bytes: Data("wrong".utf8),
                                                version: "b") { _ in XCTFail("Unverified data committed") }
            XCTFail("Damaged data accepted")
        } catch {}
        do {
            _ = try await Snapshot.installCloud(channel: channel, key: key, bytes: replacement,
                                                version: "b") { _ in throw PhoneError("drive_auth") }
            XCTFail("Authorization failure ignored")
        } catch {}
        let resumed = try await Snapshot.resume()
        let local = try XCTUnwrap(resumed)
        XCTAssertTrue(local.isCloud)
        let rows = await local.list(kind: "all", q: "苹果", day: "", cursor: "")
        XCTAssertEqual(rows.items.count, 3)
    }

    @MainActor
    func testUpgradedNativeCopyStaysLocalAndCachedFileOpensOffline() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        defer { connection.disconnect(); Snapshot.remove() }
        // This fixture exercises the real installation-wide upgrade marker.
        // Restore the host app's state before the first-launch UI tests run.
        let key = TransferExperience.key
        let defaults = UserDefaults.standard
        let previous = defaults.object(forKey: key)
        defer { defaults.set(previous, forKey: key) }
        defaults.removeObject(forKey: key)
        let local = try await legacy(native: true)
        XCTAssertFalse(local.isCloud)
        let changed = await local.refresh { _ in XCTFail("Legacy data fetched from the network"); return nil }
        XCTAssertFalse(changed)

        let data = Data(repeating: 17, count: 1024 * 1024 + 1)
        let file = DropFile(id: "old", name: "收件.bin", size: data.count, ts: 12)
        let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: path) }
        try data.write(to: path)
        try await local.inboxCache.store(file, from: path)
        await connection.resume()
        XCTAssertTrue(connection.isSnapshot)
        XCTAssertNil(connection.presenceSnapshot)
        XCTAssertFalse(connection.cloudOnline)
        let receiver = TransferInbox()
        defer { receiver.clear() }
        let watch = TransferInbox.Watch(connection, active: true, visible: true)
        guard !watch.connected else { return XCTFail("Must not poll any provider for an old copy") }
        await receiver.watch(watch, connection: connection)
        XCTAssertEqual(receiver.rows(for: connection.modeID), [file])
        XCTAssertTrue(defaults.bool(forKey: key))
        receiver.clear()
        XCTAssertTrue(defaults.bool(forKey: key))
        await receiver.watch(watch, connection: connection)
        let offline = try await receiver.prepare(file, connection: connection) { _ in }
        XCTAssertEqual(try Data(contentsOf: offline.url), data)
        do {
            _ = try await connection.upload(path) { _ in XCTFail("Stale pairing uploaded data") }
            XCTFail("Stale pairing accepted")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "drive_required") }
    }

    @MainActor
    func testFolderCopyNeedsNoBookmarkAndNeverUsesDriveBeforePairing() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let local = try await legacy(native: false)
        XCTAssertFalse(local.isCloud)
        let changed = await local.refresh { _ in XCTFail("Unexpected request"); return nil }
        XCTAssertFalse(changed)
        XCTAssertNil(local.problem)
        let records = await local.list(kind: "all", q: "苹果", day: "", cursor: "")
        XCTAssertEqual(records.items.count, 3)
        do {
            _ = try await local.withDrive { _ in XCTFail("Unexpected Drive access"); return true }
            XCTFail("Legacy session incorrectly treated as a Drive account")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "drive_required") }
    }

    @MainActor
    func testFailedMigrationPreservesOldSnapshotAndInboxUntilImportSucceeds() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let local = try await legacy(native: true)
        let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: path) }
        try Data("test".utf8).write(to: path)
        let file = DropFile(id: "legacy", name: "saved.txt", size: 4, ts: 10)
        try await local.inboxCache.store(file, from: path)
        do {
            _ = try await Snapshot.installCloud(channel: channel, key: key, bytes: replacement,
                                                version: "b") { _ in throw PhoneError("drive_auth") }
            XCTFail("Replaced old copy without auth")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "drive_auth") }
        let stillLocal = try await Snapshot.resume()
        XCTAssertEqual(stillLocal?.inboxHistory.pair, local.inboxHistory.pair)
        XCTAssertTrue(local.inboxCache.available(file))
        let synced = try await sample()
        XCTAssertTrue(synced.isCloud)
        XCTAssertNotEqual(synced.inboxHistory.pair, local.inboxHistory.pair)
        XCTAssertFalse(local.inboxCache.available(file))
        XCTAssertTrue(FileManager.default.fileExists(atPath: path.path))
    }

    @MainActor
    func testOlderDrivePairCannotRollBackNewerSnapshot() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove() }
        let current = try await Snapshot.installCloud(channel: channel, key: key, bytes: replacement,
                                                      version: "b") { try $0() }
        do {
            _ = try await sample()
            XCTFail("Replaced a newer copy from the same channel")
        } catch let issue as PhoneError { XCTAssertEqual(issue.code, "invalid") }
        let saved = try await Snapshot.resume()
        XCTAssertEqual(saved?.inboxHistory.pair, current.inboxHistory.pair)
    }
}
