import XCTest
@testable import DeskMemory

final class PhoneAccountActionTests: XCTestCase {
    @MainActor
    private func account(signedIn: Bool = true) -> ChatCloud {
        let credential = ChatCredential(user: "sample@example.test", token: "fixture")
        return ChatCloud(store: ChatCredentialStore(load: { signedIn ? credential : nil }, save: { _ in }),
                         transport: { _ in
                             XCTFail("A local account action must not contact the relay")
                             throw CloudProblem.network
                         })
    }

    @MainActor
    func testSignOutKeepsPairingAndLocalData() {
        let cloud = account()
        XCTAssertTrue(cloud.signedIn)
        PhoneAccountAction.signOut.confirm(cloud: cloud, disconnect: { XCTFail("Unexpected disconnect") })
        XCTAssertFalse(cloud.signedIn)
        XCTAssertTrue(cloud.email.isEmpty)
    }

    func testPendingMessagesAndTodosWarnTogetherOnlyWhenRemovingTheCopy() {
        let remove = PhoneAccountAction.removeCopy
        let warning = remove.warning(signedIn: false, pendingTodos: 2, pendingMessages: 5)
        XCTAssertTrue(warning.contains("2") && warning.contains("5"))
        XCTAssertNotEqual(remove.warning(signedIn: true, pendingMessages: 1), remove.warning(signedIn: true))
        let signOut = PhoneAccountAction.signOut
        XCTAssertEqual(signOut.warning(signedIn: true, pendingMessages: 3), signOut.warning(signedIn: true))
    }

    func testPendingToDosWarnOnlyWhenRemovingTheOfflineCopy() {
        let remove = PhoneAccountAction.removeCopy
        let signOut = PhoneAccountAction.signOut
        XCTAssertTrue(remove.warning(signedIn: false, pendingTodos: 3).contains("3"))
        XCTAssertNotEqual(remove.warning(signedIn: true, pendingTodos: 1), remove.warning(signedIn: true))
        XCTAssertEqual(signOut.warning(signedIn: true, pendingTodos: 3), signOut.warning(signedIn: true))
    }

    @MainActor
    func testOfflineCopyRemovalWorksWithOrWithoutAnAccount() {
        for signedIn in [true, false] {
            let cloud = account(signedIn: signedIn)
            var disconnects = 0
            PhoneAccountAction.removeCopy.confirm(cloud: cloud) {
                XCTAssertFalse(cloud.signedIn)
                disconnects += 1
            }
            XCTAssertEqual(disconnects, 1)
        }
    }

    @MainActor
    func testComposerRouteCannotRemoveOfflineCopyOrSignOutByRemovingIt() {
        let cloud = account()
        PhoneAccountAction.removeCopy.confirm(cloud: cloud, disconnect: nil)
        XCTAssertTrue(cloud.signedIn)
        XCTAssertNotEqual(PhoneAccountAction.signOut.question, PhoneAccountAction.removeCopy.question)
        XCTAssertNotEqual(PhoneAccountAction.removeCopy.warning(signedIn: true),
                          PhoneAccountAction.removeCopy.warning(signedIn: false))
    }
}
