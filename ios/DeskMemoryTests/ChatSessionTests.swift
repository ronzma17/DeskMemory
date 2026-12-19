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
        session.model = "cloud"
        session.send(connection, store: store, cloud: cloud, approved: false)
        XCTAssertTrue(session.needsConsent)
        XCTAssertNil(session.sending)
        session.model = "local"
        session.send(connection, store: store, cloud: cloud, approved: false)
        session.stop()
        XCTAssertEqual(session.draft, "Next lesson")
        XCTAssertEqual(store.thread(id: original.id), original)
        session.send(connection, store: store, cloud: cloud, approved: false)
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

    func testNoFalseSuccessWhenLocalModelCannotProcessAttachment() async throws {
        let file = ChatAttachment(name: "notes.txt", mimeType: "text/plain", data: Data(), text: "Notes")
        do {
            _ = try await OnDeviceAnswer.answer(String(repeating: "文", count: 901), sources: [],
                                               useModel: true, attachments: [file])
            XCTFail("The draft needs to be restored")
        } catch {
            XCTAssertFalse(error.localizedDescription.isEmpty)
        }
    }
}
