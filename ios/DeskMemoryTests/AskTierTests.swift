import XCTest
@testable import DeskMemory

final class AskTierTests: XCTestCase {
    func testDesktopTierColors() {
        let free = AskTier.free.palette, gift = AskTier.gift.palette
        let pro = AskTier.pro.palette, max = AskTier.max.palette
        XCTAssertEqual(free.start, 0x111111)
        XCTAssertEqual(free.text, 0xFFFFFF)
        XCTAssertEqual(gift.start, 0xBDF4E1)
        XCTAssertEqual(gift.text, 0x104C3B)
        XCTAssertEqual(gift.border, 0x319B81)
        XCTAssertEqual(pro.start, 0xF28AAA)
        XCTAssertEqual(pro.middle, 0xB57BFF)
        XCTAssertEqual(pro.end, 0x5AA9FF)
        XCTAssertEqual(pro.text, 0xFFFFFF)
        XCTAssertEqual(max.start, 0x1E1530)
        XCTAssertEqual(max.middle, 0x4A3A7A)
        XCTAssertEqual(max.end, max.start)
        XCTAssertEqual(max.text, 0xF5C451)
    }

    @MainActor
    func testOnlyOneAutoChoiceWithoutChangingTheDefault() {
        let claude = "claude-haiku-5-5", gemini = "gemini-3.5-flash-lite"
        XCTAssertTrue(ChatRoom.modelChoices([]).isEmpty)
        XCTAssertEqual(ChatRoom.modelChoices(["auto"]), ["auto"])
        XCTAssertEqual(ChatRoom.modelChoices([claude, "auto", gemini, "auto", claude, ""]),
                       ["auto", claude, gemini])
        let session = ChatSession()
        session.followDesktop(claude)
        XCTAssertEqual(session.model, claude)
        session.selectModel("auto")
        XCTAssertEqual(session.model, "auto")
        XCTAssertFalse(session.followsDesktop)
        session.open(nil)
        XCTAssertTrue(session.followsDesktop)
    }

    func testBadgeUsesEffectiveTierAndDoesNotGuessAnUnloadedPlan() {
        XCTAssertEqual(AskTier(signedIn: false, plan: "pro"), .free)
        XCTAssertNil(AskTier(signedIn: true, plan: nil))
        XCTAssertNil(AskTier(signedIn: true, plan: "unknown"))
        for (name, label) in [("free", "Free"), ("welcome", "Gift"), ("gift", "Gift"),
                              ("pro", "Pro"), ("max", "Max")] {
            XCTAssertEqual(AskTier(signedIn: true, plan: name)?.rawValue, label)
        }
    }

    @MainActor
    func testTabSwitchesDoNotPollForPlanOrSubmitQuestions() async throws {
        let user = "trial@example.test"
        var calls = 0
        let store = ChatCredentialStore(load: { ChatCredential(user: user, token: "fixture") }, save: { _ in })
        let cloud = ChatCloud(store: store, transport: { request in
            XCTAssertEqual(request.url?.path, "/v1/me")
            calls += 1
            let answer = ["user": user, "plan": calls == 1 ? "welcome" : "pro"]
            return (try JSONSerialization.data(withJSONObject: answer), 200)
        })
        await cloud.refreshPlanIfNeeded()
        await cloud.refreshPlanIfNeeded()
        XCTAssertEqual(calls, 1)
        XCTAssertEqual(cloud.me["plan"] as? String, "welcome")
        await cloud.refreshPlanIfNeeded(now: Date().addingTimeInterval(121))
        XCTAssertEqual(calls, 2)
        XCTAssertEqual(cloud.me["plan"] as? String, "pro")
        cloud.signOut()
        await cloud.refreshPlanIfNeeded()
        XCTAssertEqual(calls, 2)
        XCTAssertTrue(cloud.me.isEmpty)
    }
}
