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
    func testConfirmationAppliesOnlyToThisAccountChatModelAndAttachments() {
        let session = ChatSession()
        let owner = "person@example.test"
        session.draft = "Draft"
        session.prepareModel("claude-haiku-5-5")
        let initial = session.proposal(for: owner)
        XCTAssertTrue(session.needsConsent)
        XCTAssertNotEqual(session.proposal(for: "other@example.test"), initial)
        session.draft = "New dictation"
        XCTAssertNotEqual(session.proposal(for: owner), initial)
        session.draft = "Draft"
        let edited = session.proposal(for: owner)
        session.attachments = [ChatAttachment(name: "note.txt", mimeType: "text/plain", data: Data(), text: "Notes")]
        XCTAssertNotEqual(session.proposal(for: owner), edited)
        session.attachments = []
        let beforeSwitch = session.proposal(for: owner)
        session.prepareModel("gemini-3.5-flash-lite")
        session.prepareModel("claude-haiku-5-5")
        XCTAssertNotEqual(session.proposal(for: owner), beforeSwitch)
        let previous = session.proposal(for: owner)
        session.open(nil)
        session.prepareModel("claude-haiku-5-5")
        XCTAssertNotEqual(session.proposal(for: owner), previous)
        session.resetAccount()
        XCTAssertNil(session.pickedLevel)
        XCTAssertTrue(session.model.isEmpty)
        XCTAssertEqual(session.draft, "Draft")
    }

    func testConsentNamesModelProvidersAndDistinguishesPhotoFromText() {
        let photo = ChatAttachment(name: "private.jpg", mimeType: "image/jpeg", data: Data(), text: "private image")
        let document = ChatAttachment(name: "private.txt", mimeType: "text/plain", data: Data(), text: "private text")
        let gemini = MemorySharing.confirmation(model: "gemini-3.5-flash-lite", name: "Gemini 3.5 Flash-Lite",
                                                attachments: [photo])
        let haiku = MemorySharing.confirmation(model: "claude-haiku-5-5", name: "Claude Haiku 5.5",
                                              attachments: [photo, document])
        XCTAssertTrue(gemini.hasPrefix("Google Gemini 3.5 Flash-Lite"))
        XCTAssertTrue(haiku.hasPrefix("Anthropic Claude Haiku 5.5"))
        for message in [gemini, haiku] {
            XCTAssertTrue(message.contains(MemorySharing.disclosure))
            XCTAssertFalse(message.contains("private"))
        }
        XCTAssertTrue(haiku.contains("Google"))
        XCTAssertTrue(haiku.contains(wording("both providers", "两家服务商")))
        XCTAssertTrue(haiku.contains(wording("recognized text", "识别出的文字")))
        XCTAssertTrue(haiku.contains(wording("extracted text", "提取出的文字")))
        XCTAssertTrue(gemini.contains(wording("visible contents", "可见内容")))
        XCTAssertFalse(gemini.contains(wording("extracted text", "提取出的文字")))
    }

    @MainActor
    func testSignedOutKeepsTextAndAttachmentsWithoutGeneratingAnAnswer() {
        let connection = Connection()
        let store = ChatStore()
        let session = ChatSession()
        let cloud = ChatCloud(store: ChatCredentialStore(load: { nil }, save: { _ in }),
                              transport: { _ in XCTFail("Unexpected network call"); throw CloudProblem.network })
        let file = ChatAttachment(name: "notes.txt", mimeType: "text/plain", data: Data(), text: "Notes")
        session.prepareModel("claude-haiku-5-5")
        session.draft = "What did I work on today?"
        session.attachments = [file]
        session.send(connection, store: store, cloud: cloud, approved: session.proposal(for: cloud.email))
        XCTAssertNotNil(session.problem)
        XCTAssertNil(session.sending)
        XCTAssertEqual(session.draft, "What did I work on today?")
        XCTAssertEqual(session.attachments, [file])
        XCTAssertTrue(store.threads.isEmpty)
    }
}
