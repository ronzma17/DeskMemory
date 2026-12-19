import XCTest
@testable import DeskMemory

final class AskTierTests: XCTestCase {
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
