import XCTest
@testable import DeskMemory

private final class RelayFixture {
    var saved: ChatCredential?
    var requests = [URLRequest]()
    var answers: [(Int, [String: Any])] = []
    let profile: [String: Any] = ["user": "person@example.test",
                                  "models": ["gemini-3.5-flash-lite", "claude-haiku-5-5"],
                                  "points_limit": 100, "points_used": 20, "credits": 5]

    @MainActor
    func cloud(active: Bool = true) -> ChatCloud {
        let store = ChatCredentialStore(load: { self.saved }, save: { self.saved = $0 })
        return ChatCloud(store: store, transport: { request in
            self.requests.append(request)
            guard !self.answers.isEmpty else {
                XCTFail("Unexpected request")
                throw CloudProblem.network
            }
            let result = self.answers.removeFirst()
            return (try JSONSerialization.data(withJSONObject: result.1), result.0)
        }, foreground: { active })
    }
}

final class ChatCloudTests: XCTestCase {
    private let identity = "eyJhbGciOiJSUzI1NiJ9.eyJhdWQiOiJmaXh0dXJlIn0.c2ln"

    @MainActor
    func testCreditResumeChecksTheLatestBalanceAndOnlyClaimsTicket() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "fixture")
        let model = "gemini-3.5-flash-lite"
        var depleted = fixture.profile
        depleted["plan"] = "pro"
        depleted["why"] = "paid"
        depleted["points_used"] = 100
        depleted["credits"] = 2
        var funded = depleted
        funded["credits"] = 3
        let hold: ChatRelay.JSON = ["detail": "Insufficient points to finish answer", "quota": "points",
                                    "required_points": 3, "paused": true, "resume_id": "single-ticket"]
        let answer: ChatRelay.JSON = ["candidates": [["content": ["parts": [["text": "Done"]]]]]]
        fixture.answers = [(200, depleted), (429, hold), (200, depleted), (200, funded),
                           (200, depleted), (200, funded), (200, funded), (200, ["response": answer, "credits": 0])]
        let cloud = fixture.cloud()
        var pending: ChatCloud.PausedStep?
        do {
            _ = try await cloud.ask(question: "private question", history: [], attachments: [], sources: [],
                                    model: model, onPause: { pending = $0 })
            XCTFail("The initial request must pause")
        } catch { XCTAssertEqual(error as? CloudProblem, .quota) }
        let step = try XCTUnwrap(pending)
        XCTAssertEqual(step.required, 3)
        XCTAssertFalse(cloud.canResume(step))
        await cloud.refresh()
        XCTAssertFalse(cloud.canResume(step))
        await cloud.refresh()
        XCTAssertTrue(cloud.canResume(step))
        do {
            _ = try await cloud.ask(question: "", history: [], attachments: [], sources: [], model: model, resuming: step)
            XCTFail("Another device spent the balance")
        } catch { XCTAssertEqual(error as? CloudProblem, .quota) }
        XCTAssertFalse(cloud.canResume(step))
        await cloud.refresh()
        XCTAssertTrue(cloud.canResume(step))
        XCTAssertEqual(fixture.requests.filter { $0.url?.path == "/v1/step" }.count, 1)
        let result = try await cloud.ask(question: "", history: [], attachments: [], sources: [],
                                         model: model, resuming: step)
        XCTAssertEqual(result.answer, "Done")
        XCTAssertEqual(cloud.remaining, 0)
        let bytes = try XCTUnwrap(fixture.requests.last?.httpBody)
        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: bytes) as? ChatRelay.JSON)
        XCTAssertEqual(Set(body.keys), ["allow_pause", "resume_id"])
        XCTAssertEqual(body["resume_id"] as? String, "single-ticket")
        XCTAssertEqual(body["allow_pause"] as? Bool, true)
        cloud.signOut()
        XCTAssertFalse(cloud.canResume(step))
    }

    @MainActor
    func testQuotaBeforeInferenceKeepsTheApprovedPayloadAndResetEnablesIt() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "fixture")
        let model = "claude-haiku-5-5"
        var profile = fixture.profile
        profile["plan"] = "pro"
        profile["why"] = "paid"
        profile["credits"] = 0
        profile["points_used"] = 0
        let hold: ChatRelay.JSON = ["detail": "Insufficient points to finish answer",
                                    "quota": "points", "paused": true, "required_points": 1]
        let answer: ChatRelay.JSON = ["candidates": [["content": ["parts": [["text": "Restored"]]]]]]
        fixture.answers = [(200, profile), (429, hold), (503, [:]), (200, profile),
                           (200, profile), (200, ["response": answer])]
        let cloud = fixture.cloud()
        var pending: ChatCloud.PausedStep?
        do {
            _ = try await cloud.ask(question: "original", history: [], attachments: [], sources: [],
                                    model: model, onPause: { pending = $0 })
            XCTFail("Should pause")
        } catch { XCTAssertEqual(error as? CloudProblem, .quota) }
        let step = try XCTUnwrap(pending)
        XCTAssertFalse(cloud.canResume(step))
        await cloud.refresh()
        XCTAssertFalse(cloud.canResume(step))
        await cloud.refresh()
        XCTAssertTrue(cloud.canResume(step))
        do {
            _ = try await cloud.ask(question: "new prompt", history: [], attachments: [], sources: [],
                                    model: "gemini-3.5-flash-lite", resuming: step)
            XCTFail("Model changed")
        } catch { XCTAssertEqual(error as? CloudProblem, .resumeExpired) }
        XCTAssertEqual(fixture.requests.count, 4)
        let restored = try await cloud.ask(question: "", history: [], attachments: [],
                                           sources: [], model: model, resuming: step)
        XCTAssertEqual(restored.answer, "Restored")
        XCTAssertEqual(fixture.requests.last?.httpBody, fixture.requests[1].httpBody)
        XCTAssertTrue(fixture.answers.isEmpty)
    }

    func testProviderRateLimitAndExpiredTicketAreNotCreditPauses() {
        XCTAssertEqual(ChatRelay.failure("/v1/step", status: 429, body: ["error": ["code": 429]]), .busy)
        XCTAssertEqual(ChatRelay.failure("/v1/step", status: 410, body: ["detail": "resume_expired"]), .resumeExpired)
        XCTAssertEqual(ChatRelay.failure("/v1/step", status: 429, body: ["detail": "the purchased points are used up"]), .quota)
    }

    @MainActor
    func testGoogleLoginUsesOnlyIDTokenAndSavesVerifiedDeskMemorySession() async throws {
        let fixture = RelayFixture()
        let account = "person@example.test"
        fixture.answers = [(200, ["user": account, "token": "relay-only"]), (200, fixture.profile)]
        let cloud = fixture.cloud()
        let result = try await cloud.signInWithGoogle { self.identity }
        XCTAssertNil(result)
        XCTAssertEqual(fixture.requests.map { $0.url?.path }, ["/v1/login/google", "/v1/me"])
        let login = try XCTUnwrap(fixture.requests.first)
        XCTAssertEqual(login.httpMethod, "POST")
        XCTAssertEqual(login.url?.absoluteString, ChatRelay.origin + "/v1/login/google")
        XCTAssertNil(login.value(forHTTPHeaderField: "Authorization"))
        let body = try JSONDecoder().decode([String: String].self, from: XCTUnwrap(login.httpBody))
        XCTAssertEqual(body, ["id_token": identity])
        XCTAssertEqual(fixture.requests.last?.value(forHTTPHeaderField: "Authorization"), "Bearer relay-only")
        XCTAssertEqual(fixture.saved?.token, "relay-only")
        XCTAssertEqual(cloud.remaining, 85)
        XCTAssertTrue(cloud.signedIn)
        do {
            _ = try await cloud.signInWithGoogle { XCTFail("Already signed in"); return self.identity }
            XCTFail("Session replaced")
        } catch { XCTAssertEqual(error as? CloudProblem, .busy) }
        XCTAssertEqual(fixture.saved?.user, account)
    }

    @MainActor
    func testGoogleLoginSupportsSecondFactorAndBackupWithoutRepeatedAuthorization() async throws {
        let fixture = RelayFixture()
        fixture.answers = [
            (428, ["need": "totp"]), (400, ["need": "totp"]),
            (200, ["user": "person@example.test", "token": "relay-only"]), (200, fixture.profile)
        ]
        let cloud = fixture.cloud()
        var prompts = 0
        let authorize: @MainActor () async throws -> String = { prompts += 1; return self.identity }
        let start = try await cloud.signInWithGoogle(authorize: authorize)
        XCTAssertEqual(start?.prompt, .secondFactor)
        XCTAssertFalse(cloud.signedIn)
        XCTAssertNil(fixture.saved)
        let retry = try await cloud.signInWithGoogle(continuing: start, totp: "123456", authorize: authorize)
        XCTAssertEqual(retry?.prompt, .wrongCode)
        XCTAssertEqual(retry?.expires, start?.expires)
        XCTAssertNil(fixture.saved)
        let backup = "ABCD-EFAB-6789-ABCD"
        let result = try await cloud.signInWithGoogle(continuing: retry, totp: backup, authorize: authorize)
        XCTAssertNil(result)
        XCTAssertTrue(cloud.signedIn)
        XCTAssertEqual(prompts, 1)
        let body = try JSONDecoder().decode([String: String].self, from: XCTUnwrap(fixture.requests[2].httpBody))
        XCTAssertEqual(body, ["id_token": identity, "totp": backup])
        cloud.signOut()
        do {
            _ = try await cloud.signInWithGoogle(continuing: retry, totp: backup, authorize: authorize)
            XCTFail("A prior sign-in challenge cannot be reused")
        } catch { XCTAssertEqual(error as? CloudProblem, .googleFailed) }
        XCTAssertNil(fixture.saved)
        XCTAssertEqual(fixture.requests.count, 4)
    }

    @MainActor
    func testCancelledStaleOrOpaqueGoogleGrantNeverReachesRelay() async throws {
        let fixture = RelayFixture()
        let cloud = fixture.cloud()
        for invalid in ["", "ya29.access-token", "1//drive-refresh", "not a token"] {
            do {
                _ = try await cloud.signInWithGoogle { invalid }
                XCTFail("Invalid grant accepted")
            } catch { XCTAssertEqual(error as? CloudProblem, .googleFailed) }
        }
        do {
            _ = try await cloud.signInWithGoogle { throw CancellationError() }
            XCTFail("Cancelled browser returned a credential")
        } catch is CancellationError {}
        do {
            _ = try await cloud.signInWithGoogle { cloud.signOut(); return self.identity }
            XCTFail("Old browser callback signed back in")
        } catch is CancellationError {}
        XCTAssertFalse(cloud.signedIn)
        XCTAssertFalse(cloud.loading)
        XCTAssertTrue(fixture.requests.isEmpty)
        XCTAssertNil(fixture.saved)
    }

    @MainActor
    func testGoogleSessionRejectsProfileMismatchAndMapsProviderErrors() async throws {
        let fixture = RelayFixture()
        fixture.answers = [(200, ["user": "different@example.test", "token": "other"]), (200, fixture.profile)]
        let cloud = fixture.cloud()
        do {
            _ = try await cloud.signInWithGoogle { self.identity }
            XCTFail("Mismatched account saved")
        } catch { XCTAssertEqual(error as? CloudProblem, .malformed) }
        XCTAssertNil(fixture.saved)
        XCTAssertFalse(cloud.signedIn)
        XCTAssertEqual(ChatRelay.failure("/v1/login/google", status: 403, body: ["need": "email"]), .useEmail)
        XCTAssertEqual(ChatRelay.failure("/v1/login/google", status: 429, body: ["need": "totp"]), .busy)
        XCTAssertEqual(ChatRelay.failure("/v1/login/google", status: 401, body: [:]), .googleFailed)
    }

    @MainActor
    func testGoogleDistinguishesServerSetupFromDeviceAuthorizationAndDoesNotRetry() async throws {
        let fixture = RelayFixture()
        let cloud = fixture.cloud()
        let failures: [(Int, String, CloudProblem)] = [
            (401, "this sign-in was made for a different app", .googleUnavailable),
            (401, "Google sign-in isn't enabled", .googleUnavailable),
            (401, "sign-in expired, try again", .googleExpired),
            (401, "your Google email isn't verified", .googleUnverified),
            (403, "private@example.org isn't invited yet", .inviteRequired),
            (401, "Google says this sign-in isn't valid", .googleFailed)
        ]
        for (code, detail, expected) in failures {
            fixture.answers = [(code, ["detail": detail])]
            do {
                _ = try await cloud.signInWithGoogle { self.identity }
                XCTFail("A rejected login created a session")
            } catch {
                XCTAssertEqual(error as? CloudProblem, expected)
                XCTAssertFalse(error.localizedDescription.contains("private@example.org"))
            }
        }
        do {
            _ = try await cloud.signInWithGoogle { throw PhoneError("google_auth") }
            XCTFail("Incomplete Google authorization reached the relay")
        } catch { XCTAssertEqual(error as? CloudProblem, .googleAuthorization) }
        XCTAssertFalse(cloud.loading)
        XCTAssertFalse(cloud.signedIn)
        XCTAssertNil(fixture.saved)
        XCTAssertEqual(fixture.requests.count, failures.count)
        XCTAssertTrue(fixture.requests.allSatisfy { $0.url?.path == "/v1/login/google" })
    }

    @MainActor
    func testCancelledApprovalBeforePostDoesNotSend() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "fixture")
        fixture.answers = [(200, fixture.profile)]
        let cloud = fixture.cloud()
        await cloud.refresh()
        do {
            _ = try await cloud.ask(question: "Question", history: [], attachments: [],
                                    sources: [], model: "auto", stillApproved: { false })
            XCTFail("Submitted after the request was cancelled")
        } catch is CancellationError {}
        XCTAssertEqual(fixture.requests.compactMap { $0.url?.path }, ["/v1/me"])
    }

    @MainActor
    func testDesktopPreferenceUsesPhoneEntitlementsAndNeverStartsAnAIRequest() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "fixture")
        fixture.answers = [(200, fixture.profile)]
        let cloud = fixture.cloud()
        XCTAssertEqual(cloud.desktopDefault("claude-haiku-5-5"), "")
        await cloud.refresh()
        for id in ["claude-haiku-5-5", "gemini-3.5-flash-lite", "auto"] {
            XCTAssertEqual(cloud.desktopDefault(id), id)
        }
        XCTAssertEqual(cloud.desktopDefault(nil), "auto")
        XCTAssertEqual(cloud.desktopDefault("claude-opus-5-5"), "auto")
        XCTAssertEqual(cloud.desktopDefault("unrecognized"), "auto")
        cloud.signOut()
        XCTAssertEqual(cloud.desktopDefault("auto"), "")
        XCTAssertEqual(fixture.requests.compactMap { $0.url?.path }, ["/v1/me"])
    }

    @MainActor
    func testAutoUsesTheSelectedLevelsPreferenceAndNeverCallsTheRelayToChoose() async throws {
        let fixture = RelayFixture()
        let user = "person@example.test"
        let suite = "DeskMemory.RouteTests." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let preferences = AskPreferences(defaults: defaults)
        let haiku = "claude-haiku-5-5", lite = "gemini-3.5-flash-lite", sonnet = "claude-sonnet-5-5"
        var profile = fixture.profile
        profile["models"] = [haiku, lite, sonnet]
        profile["all_models"] = [sonnet: ["manual": true]]
        fixture.saved = ChatCredential(user: user, token: "fixture")
        fixture.answers = [(200, profile)]
        let cloud = fixture.cloud()
        await cloud.refresh()
        func pick(_ mode: AskMode, _ question: String) -> ChatCloud.Selection? {
            cloud.selectModel(mode: mode, question: question, attachments: [], preferences: preferences)
        }
        XCTAssertEqual(pick(.automatic, "Find an invoice")?.id, haiku)
        XCTAssertEqual(pick(.fixed(.light), "整理所有发票")?.id, lite)
        XCTAssertNil(pick(.fixed(.complex), "Compare everything"))
        XCTAssertEqual(pick(.fixed(.medium), "Draft a note")?.explicitConfirmation, true)
        XCTAssertEqual(pick(.automatic, "Draft a note")?.id, haiku)
        preferences.set(lite, for: .light, account: user, models: cloud.models)
        preferences.set(sonnet, for: .medium, account: user, models: cloud.models)
        XCTAssertEqual(pick(.automatic, "Find an invoice")?.id, lite)
        XCTAssertEqual(pick(.automatic, "Draft a note")?.id, sonnet)
        XCTAssertEqual(pick(.fixed(.medium), "Draft a note")?.explicitConfirmation, false)
        XCTAssertEqual(fixture.requests.compactMap { $0.url?.path }, ["/v1/me"])
        cloud.signOut()
        XCTAssertNil(pick(.automatic, "Find an invoice"))
    }

    @MainActor
    func testLoginAndFollowupAreIndependentOfDriveAndDesktopClaim() async throws {
        let fixture = RelayFixture()
        let parts: [[String: Any]] = [["thought": true, "text": "hidden"], ["text": "First."], ["text": "Second."]]
        let content: [String: Any] = ["parts": parts]
        let response: [String: Any] = ["candidates": [["content": content]]]
        fixture.answers = [
            (428, ["need": "totp"]),
            (200, ["user": "person@example.test", "token": "test-grant"]),
            (200, fixture.profile),
            (200, ["model": "gemini-3.5-flash-lite", "points_used": 27, "response": response])
        ]
        let cloud = fixture.cloud()
        XCTAssertFalse(cloud.signedIn)
        do {
            try await cloud.signIn(email: "person@example.test", password: "fixture")
            XCTFail("Missing second factor")
        } catch { XCTAssertEqual(error as? CloudProblem, .secondFactor) }
        XCTAssertNil(fixture.saved)
        try await cloud.signIn(email: "Person@example.test ", password: "fixture", totp: "123456")
        XCTAssertEqual(cloud.email, "person@example.test")
        XCTAssertTrue(cloud.signedIn)
        XCTAssertEqual(cloud.models.count, 2)
        XCTAssertEqual(cloud.remaining, 85)
        let turns = [Turn(q: "First question", answer: "Previous answer", ts: 0)]
        let result = try await cloud.ask(question: "Which one?", history: turns,
                                         attachments: [], sources: [], model: "auto")
        XCTAssertEqual(result.answer, "First.\nSecond.")
        XCTAssertEqual(result.model, "Gemini 3.5 Flash-Lite")
        XCTAssertEqual(cloud.remaining, 78)
        XCTAssertEqual(fixture.requests.compactMap { $0.url?.path },
                       ["/v1/auth/login", "/v1/auth/login", "/v1/me", "/v1/step"])
        XCTAssertEqual(fixture.requests.compactMap { $0.httpMethod }, ["POST", "POST", "GET", "POST"])
        XCTAssertNil(fixture.requests.first?.value(forHTTPHeaderField: "Authorization"))
        let sent = try XCTUnwrap(fixture.requests.last)
        XCTAssertEqual(sent.value(forHTTPHeaderField: "Authorization"), "Bearer test-grant")
        XCTAssertEqual(sent.url?.absoluteString, ChatRelay.origin + "/v1/step")
        let bytes = try XCTUnwrap(sent.httpBody)
        let body = String(decoding: bytes, as: UTF8.self)
        XCTAssertTrue(body.contains("First question"))
        XCTAssertTrue(body.contains("Previous answer"))
        XCTAssertFalse(body.contains("test-grant"))
        XCTAssertFalse(body.contains("123456"))
        let restarted = fixture.cloud()
        XCTAssertTrue(restarted.signedIn)
        restarted.signOut()
        XCTAssertNil(fixture.saved)
        XCTAssertFalse(fixture.cloud().signedIn)
        XCTAssertEqual(fixture.requests.count, 4)
    }

    @MainActor
    func testDeletionChecksEmailCodeAndSessionBeforeOneFinalPost() async throws {
        let fixture = RelayFixture()
        let user = "person@example.test"
        fixture.saved = ChatCredential(user: user, token: "test")
        fixture.answers = [(200, ["sent": true]), (200, ["ok": true]),
                           (200, ["deleted": true, "refund_cents": 1499])]
        let cloud = fixture.cloud()
        let target = try XCTUnwrap(cloud.deletionTarget)
        for (address, pin) in [("different@example.test", "012345"), (user, "12345"), (user, "12345a")] {
            do {
                _ = try await cloud.deleteAccount(target, confirmation: address, code: pin)
                XCTFail("Invalid confirmation accepted")
            } catch { XCTAssertEqual(error as? AccountDeletionError, .input) }
        }
        XCTAssertTrue(fixture.requests.isEmpty)
        try await cloud.sendDeletionCode(for: target)
        let amount = try await cloud.deleteAccount(target, confirmation: " PERSON@example.test ", code: "012345")
        XCTAssertEqual(amount, 1499)
        XCTAssertEqual(fixture.requests.compactMap { $0.url?.path }, ["/v1/pin/code", "/v1/pin/check", "/v1/account/delete"])
        let bodies = try fixture.requests.map { request -> [String: String] in
            XCTAssertEqual(request.httpMethod, "POST")
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer test")
            return try JSONDecoder().decode([String: String].self, from: XCTUnwrap(request.httpBody))
        }
        XCTAssertEqual(bodies, [["for": "delete", "lang": AppLanguage.current.rawValue],
                                ["code": "012345"], ["confirm": user]])
        XCTAssertNil(fixture.saved)
        XCTAssertFalse(cloud.signedIn)
        XCTAssertNil(cloud.deletionTarget)
        XCTAssertFalse(cloud.loading)
    }

    @MainActor
    func testDeletionRejectsInvalidCodeAndNeverRetriesUncertainResult() async throws {
        let user = "person@example.test"
        let cases: [([(Int, [String: Any])], AccountDeletionError)] = [
            ([(400, [:])], .code), ([(200, ["ok": false])], .code),
            ([(200, ["ok": true]), (409, [:])], .payment),
            ([(200, ["ok": true]), (403, [:])], .code),
            ([(200, ["ok": true]), (502, [:])], .unknownResult),
            ([(200, ["ok": true]), (200, ["deleted": false])], .unknownResult)
        ]
        for (responses, expected) in cases {
            let fixture = RelayFixture()
            fixture.saved = ChatCredential(user: user, token: "test")
            fixture.answers = responses
            let cloud = fixture.cloud()
            let target = try XCTUnwrap(cloud.deletionTarget)
            do {
                _ = try await cloud.deleteAccount(target, confirmation: user, code: "123456")
                XCTFail("Deletion not confirmed")
            } catch { XCTAssertEqual(error as? AccountDeletionError, expected) }
            XCTAssertEqual(fixture.requests.count, responses.count)
            XCTAssertEqual(fixture.requests.first?.url?.path, "/v1/pin/check")
            XCTAssertEqual(fixture.saved?.user, user)
            XCTAssertTrue(cloud.signedIn)
            XCTAssertFalse(cloud.loading)
        }
    }

    @MainActor
    func testDeletionCannotCrossSignInsOrBypassTheSpecializedAPI() async throws {
        let fixture = RelayFixture()
        let user = "person@example.test"
        fixture.saved = ChatCredential(user: user, token: "old")
        fixture.answers = [(429, ["retry_after": 53]), (200, ["user": user, "token": "new"]), (200, fixture.profile)]
        let cloud = fixture.cloud()
        let stale = try XCTUnwrap(cloud.deletionTarget)
        do {
            try await cloud.sendDeletionCode(for: stale)
            XCTFail("Resend limit ignored")
        } catch { XCTAssertEqual(error as? AccountDeletionError, .wait(53)) }
        cloud.signOut()
        try await cloud.signIn(email: user, password: "fixture")
        do {
            _ = try await cloud.deleteAccount(stale, confirmation: user, code: "123456")
            XCTFail("Used a stale confirmation")
        } catch { XCTAssertEqual(error as? CloudProblem, .expired) }
        for path in ["/v1/account/delete", "/v1/pin/code", "/v1/pin/check"] {
            do {
                _ = try await cloud.request(path, body: [:])
                XCTFail("Unexpected access")
            } catch { XCTAssertEqual(error as? CloudProblem, .restricted) }
        }
        XCTAssertEqual(fixture.requests.count, 3)
        XCTAssertEqual(fixture.saved?.token, "new")
    }

    @MainActor
    func testAccountRequestsLimitedAndNoAutomaticRetry() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "test")
        fixture.answers = [(200, fixture.profile), (200, ["billing": [String: String](), "google_client_secret": "unused"]),
                           (429, ["detail": "this month's points are used up"]), (401, ["detail": "device_switched"])]
        let cloud = fixture.cloud()
        for path in ["/v1/device/claim", "/v1/key", "https://example.test/", "/v1/step", "/v1/me?key=abc"] {
            do {
                _ = try await cloud.request(path)
                XCTFail("Invalid request reached transport")
            } catch { XCTAssertEqual(error as? CloudProblem, .restricted) }
        }
        XCTAssertTrue(fixture.requests.isEmpty)
        await cloud.refresh()
        #if DEBUG || DM_DIRECT_BILLING
        let config = try await cloud.request("/v1/config")
        XCTAssertNil(config["google_client_secret"])
        XCTAssertNil(fixture.requests.last?.value(forHTTPHeaderField: "Authorization"))
        #else
        fixture.answers.removeFirst()
        do {
            _ = try await cloud.request("/v1/config")
            XCTFail("Unexpected access to billing configuration")
        } catch { XCTAssertEqual(error as? CloudProblem, .restricted) }
        #endif
        for (model, expected) in [("not-offered", CloudProblem.restricted), ("auto", .quota)] {
            do {
                _ = try await cloud.ask(question: "Hello", history: [], attachments: [], sources: [], model: model)
                XCTFail("Unexpected answer")
            } catch { XCTAssertEqual(error as? CloudProblem, expected) }
        }
        XCTAssertEqual(fixture.requests.filter { $0.url?.path == "/v1/step" }.count, 1)
        await cloud.refresh()
        XCTAssertFalse(cloud.signedIn)
        XCTAssertTrue(cloud.me.isEmpty)
        XCTAssertNil(fixture.saved)
    }

    @MainActor
    func testBackgroundCannotPostOrLoadAI() async throws {
        let fixture = RelayFixture()
        fixture.saved = ChatCredential(user: "person@example.test", token: "test")
        let cloud = fixture.cloud(active: false)
        do {
            _ = try await cloud.ask(question: "hi", history: [], attachments: [], sources: [], model: "auto")
            XCTFail("Send occurred while backgrounded")
        } catch { XCTAssertEqual(error as? CloudProblem, .appInactive) }
        XCTAssertTrue(fixture.requests.isEmpty)
    }

    func testProviderAuthFailureDoesNotDiscardUserSession() {
        for status in [401, 403] {
            XCTAssertEqual(ChatRelay.failure("/v1/step", status: status,
                                             body: ["error": ["code": status]]), .incomplete)
        }
        XCTAssertEqual(ChatRelay.failure("/v1/step", status: 401, body: ["detail": "device_switched"]), .expired)
        XCTAssertEqual(ChatRelay.failure("/v1/auth/login", status: 409, body: ["need": "google"]), .googleOnly)
    }

    func testAttachmentsModelRoutingAndLimits() throws {
        let data = Data([0xff,0xd8,0xff]) + Data(repeating: 35, count: 90_000)
        let photo = ChatAttachment(name: "test.jpg", mimeType: "image/jpeg", data: data, text: "text in image")
        let models = ["gemini-3.5-flash-lite", "gemini-3.8-flash", "claude-haiku-5-5"]
        func body(_ model: String, _ attachments: [ChatAttachment]) throws -> String {
            let json = try ChatRelay.payload(question: "Explain", history: [], attachments: attachments,
                                            sources: [], model: model, models: models)
            return String(decoding: json, as: UTF8.self)
        }
        let auto = try body("auto", [photo, photo])
        XCTAssertTrue(auto.contains("gemini-3.5-flash-lite"))
        XCTAssertTrue(auto.contains(data.base64EncodedString()))
        XCTAssertThrowsError(try body("gemini-3.8-flash", [photo, photo])) {
            XCTAssertEqual($0 as? CloudProblem, .size)
        }
        let claude = try body("claude-haiku-5-5", [photo])
        XCTAssertFalse(claude.contains("inlineData"))
        XCTAssertTrue(claude.contains("text in image"))
        let empty = ChatAttachment(name: "test.jpg", mimeType: "image/jpeg", data: data, text: "")
        XCTAssertThrowsError(try body("claude-haiku-5-5", [empty]))
    }

    func testSwitchingModelsDoesNotPromoteHistoryToSearchEvidence() throws {
        let models = ["claude-haiku-5-5", "claude-sonnet-5-5", "gemini-3.5-flash-lite"]
        let history = [Turn(q: "123", answer: "I searched all files for 123.", ts: 1)]
        func instructions(_ model: String, sources: [Record] = []) throws -> String {
            let data = try ChatRelay.payload(question: "123", history: history, attachments: [],
                                             sources: sources, model: model, models: models)
            let body = try XCTUnwrap(try JSONSerialization.jsonObject(with: data) as? ChatRelay.JSON)
            let system = try XCTUnwrap(body["systemInstruction"] as? ChatRelay.JSON)
            let parts = try XCTUnwrap(system["parts"] as? [ChatRelay.JSON])
            return try XCTUnwrap(parts.first?["text"] as? String)
        }
        let empty = try instructions(models[0])
        XCTAssertTrue(empty.contains("Evidence parts after it this turn: 0."))
        XCTAssertTrue(empty.contains("Decline unrelated requests"))
        XCTAssertFalse(empty.contains("123"))
        for model in models.dropFirst() {
            XCTAssertEqual(try instructions(model), empty)
        }
        let record = Record(id: "r", kind: "screen", title: "Note", text: "123", ts: 1, app: "Notes", image: true)
        let grounded = try instructions(models[1], sources: [record])
        XCTAssertTrue(grounded.contains("Evidence parts after it this turn: 1."))
        XCTAssertFalse(grounded.contains("123"))
    }

    func testOnlyApprovedExcerptsAndFilteredTextLeavePhone() throws {
        let file = ChatAttachment(name: "/private/path/contract.pdf", mimeType: "application/pdf",
                                  data: Data("binary".utf8), text: "Terms\npassword: hidden123")
        let turns = (0...9).map { Turn(q: "item-\($0)", answer: "OTP: 123456", ts: Double($0)) }
        let sources = (0...6).map { Record(id: "id-\($0)", kind: "screen", title: "Note-\($0)", text: "example",
                                          ts: Double($0), app: "Notes", image: true) }
        let bytes = try ChatRelay.payload(question: "Compare 4111 1111 1111 1111", history: turns,
                                          attachments: [file], sources: sources, model: "auto", models: ["example"])
        let text = String(decoding: bytes, as: UTF8.self)
        let request = try XCTUnwrap(try JSONSerialization.jsonObject(with: bytes) as? ChatRelay.JSON)
        let contents = try XCTUnwrap(request["contents"] as? [ChatRelay.JSON])
        let parts = try XCTUnwrap(contents.last?["parts"] as? [ChatRelay.JSON])
        XCTAssertTrue((parts.first?["text"] as? String)?.hasPrefix("Compare ") == true)
        XCTAssertTrue((parts.last?["text"] as? String)?.hasPrefix("[Attached file:") == true)
        for included in ["item-9", "Terms", "Note-0", "contract.pdf", "[redacted]"] {
            XCTAssertTrue(text.contains(included), included)
        }
        for excluded in ["item-0", "/private", "hidden123", "123456", "4111", "Note-5",
                         "inlineData", "id-0", file.data.base64EncodedString()] {
            XCTAssertFalse(text.contains(excluded), excluded)
        }
        XCTAssertThrowsError(try ChatRelay.text(["response": [:]]))
    }
}
