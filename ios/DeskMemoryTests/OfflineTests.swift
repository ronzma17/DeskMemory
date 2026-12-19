import XCTest
@testable import DeskMemory

final class OfflineTests: XCTestCase {
    // Synthetic fixtures emitted by deskmemory.phone_sync.seal with bytes(0...31).
    // Keep the wire format cross-platform. No desktop credentials or user history.
    let key = Data((0..<32).map { UInt8($0) })
    let first = Data(base64Encoded: "RE1TTkFQMQoAAAMRoSLNikVcWiQ+j/0tH4t5inlF4RND1QZTE5kQZe7pKgNpM6aHzw8dE3mzq2jZeDdDr3GzlLo+uh2dUJIA6JJhUgntENN5VEpf7xKAT0pyvrPkzEBhAXlJ9yLYSdG8WRyh5LntRVlMU9lyDPCj3WSLLrJnpCfH9IsEpnoMmn2Ag5zgh0cCpjFmO/D1rAX4e/qLNAIga4mbq/wTqjVmKdl4n29Il6Y9QnoHk8znNroRwoL/rMS5vZTaE2e8WrgFsConyyh7hMLt1XPbmx5oo+3q0Yp7yGFiA48s8E5HzExYT68YVpmn5NziKokDewa6L8l1vxA0uNk6mKLW8ZjsY3ERxB5xPydh77eGUIIFEq+qv8TFgVRbQI4o9Anpn1U8D9rpdGLoaUeHuptXX1QlbNzUPpmn3YHF80orpUYrvbz9YLMkrWi47V19Y6X9W45WReNknYBMYQ04jcOUsMI=")!
    let replacement = Data(base64Encoded: "RE1TTkFQMQoAAAKr4kdiJ14cHLERFxS16xMCtSbKVor9+UkP5rP6pEDPap25NkZD+fvK0I8D9BPJ21LO5xBJk111zdymphRGzoNhtyCH5Go3NzBKvHPizLQBniuxpq8dwQHFP/AS1qkSnlaYC+HfA9lopeBOxkFyIDL2r5LOFNS2R7chKdQadrDcSqIprsagodMR6O7l3yndT11b3nFD3IP1UtjBsq4ssvj9b0BCKeBS5WjszffWitqmyW5riITQH732IoKKYBHS4pWCsBso1EuvulWyyMsjIs/jRXcaZob8iTSzNjf+t/N6Bc6jh5H4fP7pNwEieJAs0+7hgSG6gl/zMYzfmHuMU0kqnsGlXxIciu7I60QtD+zCoesE6LiACTLQ5Gtqcyc5KAyxSOaZaSCT0tPfV9r0KpgL1kAftlBlyl1bTV1zF63RwdtKgsnwKcEkfHnx5qw=")!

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

    @MainActor
    func testColdStartWithoutComputerOrDrive() async throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent("DeskMemory.dmsnap")
        try first.write(to: file)
        // Do not replace local records if a developer runs this on their everyday phone.
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        defer { Snapshot.remove(); try? fm.removeItem(at: folder) }
        let opened = try await Snapshot.open(folder, key: "dmsnap1:" + key.base64EncodedString())
        XCTAssertEqual(opened.session.name, "Test Mac")
        XCTAssertTrue(Snapshot.hasSavedSession)
        try fm.removeItem(at: folder)
        let resumed = try await Snapshot.resume()
        let local = try XCTUnwrap(resumed)
        let changed = await local.refresh()
        XCTAssertFalse(changed)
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
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: dir) }
        let file = dir.appendingPathComponent("DeskMemory.dmsnap")
        try first.write(to: file)
        let opened = try await Snapshot.open(dir, key: "dmsnap1:" + key.base64EncodedString())
        let oldRows = await opened.list(kind: "clip", q: "", day: "", cursor: "")
        let deleted = try XCTUnwrap(oldRows.items.first)
        try replacement.write(to: file, options: .atomic)
        let changed = await opened.refresh()
        XCTAssertTrue(changed)
        XCTAssertThrowsError(try opened.detail(deleted))
        try first.write(to: file, options: .atomic)
        let rolledBack = await opened.refresh()
        XCTAssertFalse(rolledBack)
        let restored = try await Snapshot.resume()
        let after = await restored?.list(kind: "clip", q: "", day: "", cursor: "")
        XCTAssertEqual(after?.items.count, 0)
    }

    @MainActor
    func testSavedFolderTransfersAfterReopening() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let dir = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let inbox = dir.appendingPathComponent("To iPhone", isDirectory: true)
        let outbox = dir.appendingPathComponent("From iPhone", isDirectory: true)
        try fm.createDirectory(at: inbox, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: dir) }
        try fm.createDirectory(at: outbox, withIntermediateDirectories: true)
        try first.write(to: dir.appendingPathComponent("DeskMemory.dmsnap"))
        let data = Data(repeating: 42, count: 4 * 1024 * 1024 + 1)
        try data.write(to: inbox.appendingPathComponent("样本.bin"))
        _ = try await Snapshot.open(dir, key: "dmsnap1:" + key.base64EncodedString())
        let saved = try await Snapshot.resume()
        let local = try XCTUnwrap(saved)
        let list = try await local.files()
        XCTAssertEqual(list.count, 1)
        let item = try XCTUnwrap(list.first)
        let downloaded = try await local.download(item) { _ in }
        defer { try? fm.removeItem(at: downloaded.deletingLastPathComponent()) }
        XCTAssertEqual(try Data(contentsOf: downloaded), data)
        let sent = try await local.upload(downloaded) { _ in }
        XCTAssertEqual(sent.name, "样本.bin")
        XCTAssertEqual(try Data(contentsOf: outbox.appendingPathComponent(sent.name)), data)
    }

    @MainActor
    func testOfflineQuestionWithNoModelOrProvider() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let file = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try first.write(to: file)
        defer { connection.disconnect(); try? fm.removeItem(at: file) }
        try await connection.openSnapshot(file, key: "dmsnap1:" + key.base64EncodedString())
        try fm.removeItem(at: file)
        let answer = try await connection.ask("Meeting")
        let turn = try XCTUnwrap(answer.sources.first { $0.kind == "chat" })
        XCTAssertNil(answer.points)
        XCTAssertEqual(try OnDeviceAnswer.prompt("Meeting", sources: [turn]).contains("Meeting 苹果"), true)
        let detail = try await connection.detail(turn)
        XCTAssertEqual(detail.title, "Notes")
        let miss = try await connection.ask("ZZZunknown")
        XCTAssertTrue(miss.sources.isEmpty)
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
        XCTAssertTrue(accepted && initial.isCloud && initial.hasFolder)
        XCTAssertNil(initial.bookmark)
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
    func testVisibleTransferPollsForAFileAndCanOpenItAfterLosingTheProvider() async throws {
        let connection = Connection()
        try XCTSkipIf(connection.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let inbox = root.appendingPathComponent("To iPhone", isDirectory: true)
        try fm.createDirectory(at: inbox, withIntermediateDirectories: true)
        defer { connection.disconnect(); try? fm.removeItem(at: root) }
        try fm.createDirectory(at: root.appendingPathComponent("From iPhone"), withIntermediateDirectories: true)
        try first.write(to: root.appendingPathComponent("DeskMemory.dmsnap"))
        try await connection.openSnapshot(root, key: "dmsnap1:" + key.base64EncodedString())
        let cache = try XCTUnwrap(connection.inboxCache)
        let receiver = TransferInbox()
        let watch = TransferInbox.Watch(connection, active: true, visible: true)
        let task = Task { await receiver.watch(watch, connection: connection) }
        defer { task.cancel(); receiver.clear() }
        for _ in 0..<100 where !receiver.state.known {
            try await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertTrue(receiver.state.known)
        let data = Data(repeating: 17, count: 1024 * 1024 + 1)
        try data.write(to: inbox.appendingPathComponent("即时接收.bin"), options: .atomic)
        for _ in 0..<160 where receiver.received == nil {
            try await Task.sleep(for: .milliseconds(30))
        }
        let file = try XCTUnwrap(receiver.received)
        XCTAssertEqual(file.name, "即时接收.bin")
        XCTAssertTrue(cache.available(file))
        XCTAssertEqual(receiver.fraction, 1)
        XCTAssertEqual(receiver.local.count, 1)
        task.cancel()
        await task.value
        try fm.removeItem(at: root)
        let offline = try await receiver.prepare(file, connection: connection) { _ in }
        XCTAssertEqual(try Data(contentsOf: offline.url), data)
        connection.disconnect()
        XCTAssertFalse(cache.available(file))
    }
}

extension OfflineTests {
    func testICloudQRIsAChannelAndKeyOnly() throws {
        let channel = String(repeating: "01af", count: 8)
        let qr = "dmicloud1:" + channel + ":" + key.base64EncodedString()
        let pair = try ICloudLocation.parse(qr)
        XCTAssertEqual(pair.0, channel)
        XCTAssertEqual(pair.1, key)
        for wrong in ["../" + channel, channel.uppercased(), " ", String(channel.dropFirst()), channel + ":dir"] {
            XCTAssertThrowsError(try ICloudLocation.parse("dmicloud1:" + wrong + ":" + key.base64EncodedString()))
        }
        XCTAssertThrowsError(try ICloudLocation.parse(qr + ":more"))
        XCTAssertThrowsError(try ICloudLocation.parse("dmicloud1:" + channel + ":AAAA"))
        XCTAssertThrowsError(try ICloudLocation.parse("dmcloud1:" + channel + ":" + key.base64EncodedString()))
    }

    @MainActor
    func testNativeICloudJoinsWithQRAndOnlyReadsItsContainer() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let container = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let channel = String(repeating: "42", count: 16)
        let root = container.appendingPathComponent("Channels/" + channel + "/DeskMemory Sync", isDirectory: true)
        let inbox = root.appendingPathComponent("To iPhone", isDirectory: true)
        try fm.createDirectory(at: inbox, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: container) }
        let qr = "dmicloud1:" + channel + ":" + key.base64EncodedString()
        let file = root.appendingPathComponent("DeskMemory.dmsnap")
        let stub = root.appendingPathComponent(".DeskMemory.dmsnap.icloud")
        let initial = first
        try Data().write(to: stub)
        let provider = ICloudProvider(account: { "Alice" as NSString }, container: {
            XCTAssertFalse(Thread.isMainThread)
            return container
        }, request: { url in
            XCTAssertEqual(url.path, file.path)
            try initial.write(to: url, options: .atomic)
            try fm.removeItem(at: stub)
        })
        let original = try await Snapshot.openICloud(qr, service: provider)
        XCTAssertEqual(original.session.name, "Test Mac")
        XCTAssertTrue(original.hasFolder)
        XCTAssertFalse(original.isCloud)
        XCTAssertNotNil(original.iCloud)
        XCTAssertNil(original.bookmark)
        // Cross-language receipt fixture from the desktop HMAC for this channel.
        let receipt = root.appendingPathComponent("Imported-7e66470882939013320241ef1f89d411")
        for _ in 0..<100 where !fm.fileExists(atPath: receipt.path) {
            try await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertEqual(try Data(contentsOf: receipt), Data([1]))

        let restored = try await Snapshot.resume(service: provider)
        let copy = try XCTUnwrap(restored)
        let payload = Data("跨网传输".utf8)
        try payload.write(to: inbox.appendingPathComponent("test.txt"))
        let incoming = try await copy.files()
        let item = try XCTUnwrap(incoming.first)
        XCTAssertEqual(item.name, "test.txt")
        let downloaded = try await copy.download(item) { _ in }
        defer { try? fm.removeItem(at: downloaded.deletingLastPathComponent()) }
        XCTAssertEqual(try Data(contentsOf: downloaded), payload)
        let sent = try await copy.upload(downloaded) { _ in }
        XCTAssertEqual(try Data(contentsOf: root.appendingPathComponent("From iPhone/" + sent.name)), payload)
        try replacement.write(to: file, options: .atomic)
        let changed = await copy.refresh()
        XCTAssertTrue(changed)
        let clips = await copy.list(kind: "clip", q: "", day: "", cursor: "")
        XCTAssertTrue(clips.items.isEmpty)

        let other = ICloudProvider(account: { "Bob" as NSString }, container: {
            XCTFail("Accessed another Apple account")
            return container
        }, request: { _ in XCTFail("Downloaded from another Apple account") })
        let saved = try await Snapshot.resume(service: other)
        let switched = try XCTUnwrap(saved)
        let didRead = await switched.refresh()
        XCTAssertFalse(didRead)
        XCTAssertNotNil(switched.problem)
        do {
            _ = try await switched.upload(downloaded) { _ in }
            XCTFail("Sent to another Apple account")
        } catch let error as PhoneError { XCTAssertEqual(error.code, "icloud_changed") }
        let unavailable = ICloudProvider(account: { nil }, container: { nil }, request: { _ in })
        let offline = try await Snapshot.resume(service: unavailable)
        XCTAssertEqual(offline?.session.name, "Test Mac")
        let offlineChanged = await offline?.refresh()
        XCTAssertEqual(offlineChanged, false)
    }

    @MainActor
    func testNativeICloudCancelsOrRejectsCorruptPairWithoutReplacingCache() async throws {
        try XCTSkipIf(Snapshot.hasSavedSession, "Use a clean simulator")
        let fm = FileManager.default
        let container = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let channel = String(repeating: "76", count: 16)
        let root = container.appendingPathComponent("Channels/" + channel + "/DeskMemory Sync", isDirectory: true)
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        defer { Snapshot.remove(); try? fm.removeItem(at: container) }
        let qr = "dmicloud1:" + channel + ":" + key.base64EncodedString()
        let file = root.appendingPathComponent("DeskMemory.dmsnap")
        let provider = ICloudProvider(account: { "Alice" as NSString }, container: { container }, request: { _ in })
        try first.write(to: container.appendingPathComponent("DeskMemory.dmsnap"))
        let original = try await Snapshot.open(container, key: "dmsnap1:" + key.base64EncodedString())
        let pending = Task { try await Snapshot.openICloud(qr, service: provider) }
        try await Task.sleep(for: .milliseconds(50))
        pending.cancel()
        do {
            _ = try await pending.value
            XCTFail("Canceled pairing was accepted")
        } catch is CancellationError {}
        try Data("invalid".utf8).write(to: file)
        do {
            _ = try await Snapshot.openICloud(qr, service: provider)
            XCTFail("Invalid iCloud archive accepted")
        } catch let error as PhoneError { XCTAssertEqual(error.code, "invalid") }
        let saved = try await Snapshot.resume()
        XCTAssertEqual(saved?.inboxHistory.pair, original.inboxHistory.pair)
        let files = try fm.contentsOfDirectory(atPath: root.path)
        XCTAssertTrue(files.filter { $0.hasPrefix("Imported-") }.isEmpty)
        XCTAssertNil(saved?.iCloud)
        try fm.removeItem(at: root)
        try fm.createSymbolicLink(at: root, withDestinationURL: container)
        let access = ICloudAccess(try provider.location(channel), provider: provider)
        XCTAssertThrowsError(try access.folder())
    }
}
