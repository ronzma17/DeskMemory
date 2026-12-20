import XCTest
@testable import DeskMemory

final class ChatSessionTests: XCTestCase {
    @MainActor
    func testFollowupAndCancellationKeepTheOriginalConversation() async throws {
        let connection = Connection()
        connection.demo()
        let store = ChatStore()
        try await store.load(connection)
        let cloud = ChatCloud(store: ChatCredentialStore(load: { nil }, save: { _ in }),
                              transport: { _ in XCTFail("Unexpected network call"); throw CloudProblem.network })
        let original = try XCTUnwrap(store.threads.first)
        let session = ChatSession(id: original.id)
        session.draft = "Next lesson"
        session.send(connection, store: store, cloud: cloud)
        session.stop()
        XCTAssertEqual(session.draft, "Next lesson")
        XCTAssertEqual(store.thread(id: original.id), original)
        session.send(connection, store: store, cloud: cloud)
        for _ in 0..<200 where session.sending != nil || session.waitingToSave {
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertNil(session.problem)
        XCTAssertNil(session.unsaved)
        let updated = try XCTUnwrap(store.thread(id: original.id))
        XCTAssertEqual(updated.turns.count, original.turns.count + 1)
        XCTAssertEqual(updated.turns.last?.q, "Next lesson")
        XCTAssertEqual(session.selected, original.id)
        session.draft = "Unsent"
        session.open(nil)
        XCTAssertTrue(session.draft.isEmpty)
        let file = ChatAttachment(name: "example.txt", mimeType: "text/plain", data: Data(), text: "Notes")
        session.draft = "Not sent yet"
        session.attachments = [file]
        session.open(original.id)
        XCTAssertEqual(session.draft, "Unsent")
        XCTAssertTrue(session.attachments.isEmpty)
        session.removed(original.id)
        XCTAssertNil(session.selected)
        XCTAssertEqual(session.draft, "Not sent yet")
        XCTAssertEqual(session.attachments, [file])
        session.reset()
        XCTAssertTrue(session.draft.isEmpty)
        XCTAssertTrue(session.attachments.isEmpty)
    }

    @MainActor
    func testSharingDefaultsOnAndPersistsAcrossConversationsModelsAccountsAndRestarts() throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let memory = MemorySharing(defaults: defaults)
        let session = ChatSession(memory: memory)
        let older = ChatSession(id: "older", memory: memory)
        XCTAssertTrue(session.followsDesktop)
        XCTAssertTrue(session.model.isEmpty)
        XCTAssertTrue(session.includeRecords)
        XCTAssertTrue(older.includeRecords)
        session.draft = "Draft"
        session.followDesktop("claude-haiku-5-5")
        XCTAssertTrue(session.needsConsent)
        session.selectModel("gemini-3.5-flash-lite")
        XCTAssertTrue(session.includeRecords)
        memory.enabled = false
        XCTAssertFalse(session.followsDesktop)
        XCTAssertFalse(session.includeRecords)
        XCTAssertFalse(older.includeRecords)
        session.open(nil)
        XCTAssertTrue(session.followsDesktop)
        XCTAssertTrue(session.model.isEmpty)
        session.selectModel("auto")
        session.resetAccount()
        XCTAssertTrue(session.followsDesktop)
        XCTAssertTrue(session.model.isEmpty)
        XCTAssertFalse(session.includeRecords)
        XCTAssertFalse(MemorySharing(defaults: defaults).enabled)
        memory.enabled = true
        XCTAssertTrue(MemorySharing(defaults: defaults).enabled)
        XCTAssertTrue(older.includeRecords)
        XCTAssertEqual(session.draft, "Draft")
    }

    @MainActor
    func testSignedOutKeepsTextAndAttachmentsWithoutGeneratingAnAnswer() {
        let connection = Connection()
        let store = ChatStore()
        let session = ChatSession()
        let cloud = ChatCloud(store: ChatCredentialStore(load: { nil }, save: { _ in }),
                              transport: { _ in XCTFail("Unexpected network call"); throw CloudProblem.network })
        let file = ChatAttachment(name: "notes.txt", mimeType: "text/plain", data: Data(), text: "Notes")
        session.followDesktop("auto")
        session.draft = "What did I work on today?"
        session.attachments = [file]
        session.send(connection, store: store, cloud: cloud, approved: session.memory.choice)
        XCTAssertNotNil(session.problem)
        XCTAssertNil(session.sending)
        XCTAssertEqual(session.draft, "What did I work on today?")
        XCTAssertEqual(session.attachments, [file])
        XCTAssertTrue(store.threads.isEmpty)
    }
}
