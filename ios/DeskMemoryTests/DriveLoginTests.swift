import XCTest
@testable import DeskMemory

final class DriveLoginTests: XCTestCase {
    func testAuthorizationUsesConfiguredClientAndPKCE() throws {
        for id in [nil, "", "disabled-deskmemory", "123.invalid", "bad/123", "123\n"] as [String?] {
            XCTAssertNil(DriveOAuth(identifier: id))
        }
        let client = try XCTUnwrap(DriveOAuth(identifier: "12345-abc"))
        let attempt = DriveOAuth.Attempt()
        let url = try client.start(attempt)
        let parts = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
        let values = Dictionary(uniqueKeysWithValues: (parts.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(parts.scheme, "https")
        XCTAssertEqual(parts.host, "accounts.google.com")
        XCTAssertEqual(values["client_id"], "12345-abc.apps.googleusercontent.com")
        XCTAssertEqual(values["redirect_uri"], "com.googleusercontent.apps.12345-abc:/oauth2redirect")
        XCTAssertEqual(values["scope"], "https://www.googleapis.com/auth/drive.appdata")
        XCTAssertEqual(values["code_challenge_method"], "S256")
        XCTAssertEqual(values["code_challenge"]?.count, 43)
        XCTAssertEqual(attempt.verifier.count, 43)
        XCTAssertFalse(url.absoluteString.contains(attempt.verifier))
        XCTAssertNotEqual(attempt.state, DriveOAuth.Attempt().state)
        let callback = try XCTUnwrap(URL(string: "\(client.redirect)?code=x%2By%3Dz%26a&state=\(attempt.state)"))
        let exchange = try client.exchange(callback, for: attempt)
        XCTAssertEqual(exchange["code_verifier"], attempt.verifier)
        XCTAssertEqual(exchange["redirect_uri"], client.redirect)
        XCTAssertNil(exchange["client_secret"])
        let post = try DriveOAuth.tokenRequest(exchange)
        XCTAssertEqual(post.url?.absoluteString, "https://oauth2.googleapis.com/token")
        XCTAssertEqual(post.httpMethod, "POST")
        let payload = String(decoding: try XCTUnwrap(post.httpBody), as: UTF8.self)
        XCTAssertTrue(payload.contains("code=x%2By%3Dz%26a"))
    }

    func testBadCallbackAndInvalidGrantAreRejected() throws {
        let client = try XCTUnwrap(DriveOAuth(identifier: "12345-abc"))
        let attempt = DriveOAuth.Attempt()
        let state = "state=" + attempt.state
        let path = client.redirect + "?"
        for callback in [path + "code=x", path + "code=x&state=wrong", path + "code=x&\(state)&\(state)",
                         path + "code=x&\(state)&code=y", path + "code=x&\(state)&error=access_denied",
                         path + "code=&\(state)", path + "error=access_denied&\(state)",
                         client.scheme + "://host/oauth2redirect?code=x&\(state)",
                         client.scheme + ":/wrong?code=x&\(state)", "other:/oauth2redirect?code=x&\(state)"] {
            let url = try XCTUnwrap(URL(string: callback))
            XCTAssertThrowsError(try client.exchange(url, for: attempt))
        }
        let partial = Data(#"{"access_token":"a","expires_in":3600,"token_type":"Bearer","scope":"openid"}"#.utf8)
        XCTAssertThrowsError(try DriveOAuth.grant(partial, status: 200))
        XCTAssertThrowsError(try DriveOAuth.grant(Data(), status: 400)) { error in
            XCTAssertEqual((error as? PhoneError)?.code, "drive_auth")
        }
        XCTAssertThrowsError(try DriveOAuth.grant(Data(), status: 503)) { error in
            XCTAssertEqual((error as? PhoneError)?.code, "offline")
        }
    }

    @MainActor
    func testRePairIsTransactionalAndRefreshSurvivesLaunch() async throws {
        // Artificial client name isolates this test from user credentials.
        let id = "123-" + UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")
        let client = try XCTUnwrap(DriveOAuth(identifier: id))
        let refresh: ([String: String]) async throws -> DriveOAuth.Grant = { fields in
            XCTAssertEqual(fields["grant_type"], "refresh_token")
            XCTAssertEqual(fields["refresh_token"], "first-refresh")
            return DriveOAuth.Grant(access_token: "refreshed", expires_in: 3600, refresh_token: nil,
                                    scope: nil, token_type: "Bearer")
        }
        let login = DriveLogin(client: client, fetch: refresh)
        defer { login.forget() }
        let initial = try login.stage(.init(access_token: "first", expires_in: 3600, refresh_token: "first-refresh",
                                            scope: nil, token_type: "Bearer"))
        try login.accept(accessToken: initial)
        let candidate = try login.stage(.init(access_token: "wrong", expires_in: 3600, refresh_token: "wrong-refresh",
                                              scope: nil, token_type: "Bearer"))
        XCTAssertThrowsError(try login.accept(accessToken: initial))
        XCTAssertThrowsError(try login.accept(accessToken: candidate) { throw PhoneError("storage") })
        login.discard(accessToken: candidate)
        XCTAssertThrowsError(try login.accept(accessToken: candidate))
        let previous = try await login.token()
        XCTAssertEqual(previous, initial)
        let resumed = DriveLogin(client: client, fetch: refresh)
        let token = try await resumed.token()
        XCTAssertEqual(token, "refreshed")
        resumed.forget()
        do {
            _ = try await resumed.token()
            XCTFail("Local sign out must remove the refresh token")
        } catch let error as PhoneError {
            XCTAssertEqual(error.code, "drive_auth")
        }
    }
}
