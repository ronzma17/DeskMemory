import XCTest
@testable import DeskMemory

final class DriveLoginTests: XCTestCase {
    @MainActor
    func testAppBundleRegistersDriveLoginCallback() async throws {
        // Read the built app, including Xcode's expanded Info.plist settings.
        let info = try XCTUnwrap(Bundle.main.infoDictionary)
        let id = try XCTUnwrap(info["DMGoogleIOSID"] as? String)
        let client = try XCTUnwrap(DriveOAuth(identifier: id))
        XCTAssertTrue(DriveLogin.configured)
        let types = try XCTUnwrap(info["CFBundleURLTypes"] as? [[String: Any]])
        let schemes = types.flatMap { $0["CFBundleURLSchemes"] as? [String] ?? [] }
        XCTAssertTrue(schemes.contains(client.scheme))

        let attempt = DriveOAuth.Attempt()
        let url = try client.start(attempt)
        let request = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
        let query = try XCTUnwrap(request.queryItems)
        XCTAssertEqual(query.first { $0.name == "client_id" }?.value, id + ".apps.googleusercontent.com")
        let redirect = try XCTUnwrap(query.first { $0.name == "redirect_uri" }?.value)
        let callback = try XCTUnwrap(URL(string: redirect + "?code=test&state=" + attempt.state))
        XCTAssertEqual(callback.scheme, client.scheme)
        XCTAssertEqual(try client.exchange(callback, for: attempt)["code"], "test")
    }

    @MainActor
    func testOnlyDriveCodesCanStartPairing() async throws {
        let key = Data(repeating: 17, count: 32)
        let channel = String(repeating: "b", count: 32)
        let (decodedChannel, decodedKey) = try Snapshot.cloudPair("dmcloud1:\(channel):\(key.base64EncodedString())")
        XCTAssertEqual(decodedChannel, channel)
        XCTAssertEqual(decodedKey, key)
        for retired in [#"{"v":1}"#, "dmicloud1:\(channel):\(key.base64EncodedString())", "dmsnap1:\(key.base64EncodedString())"] {
            XCTAssertThrowsError(try Snapshot.cloudPair(retired)) { error in
                XCTAssertEqual((error as? PhoneError)?.code, "drive_required")
                XCTAssertTrue(error.localizedDescription.contains("Google Drive"))
            }
        }
        for invalid in ["", "https://example.org/", "dmcloud1:\(channel):invalid"] {
            XCTAssertThrowsError(try Snapshot.cloudPair(invalid)) { error in
                XCTAssertEqual((error as? PhoneError)?.code, "qr")
            }
        }
    }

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

    @MainActor
    func testFirstSyncToleratesCloudListingLagWithoutLoggingInAgain() async throws {
        let login = DriveLogin(client: nil) { _ in
            XCTFail("Waiting for a new snapshot must not request new credentials")
            throw PhoneError("drive_auth")
        }
        var reads = 0
        let first = try await login.waitForSnapshot(delays: [.zero, .zero, .zero]) {
            reads += 1
            switch reads {
            case 1: throw PhoneError("drive_missing")
            case 2: throw PhoneError("cloud_offline")
            case 3: return nil
            default: return (Data([1, 2]), "v1")
            }
        }
        XCTAssertEqual(reads, 4)
        XCTAssertEqual(first.bytes, Data([1, 2]))
        XCTAssertEqual(first.version, "v1")
    }

    @MainActor
    func testFirstSyncRetriesAreBoundedAndNeverRetryRejectedAuthorization() async {
        let login = DriveLogin(client: nil) { _ in throw PhoneError("drive_auth") }
        for (code, expected) in [("drive_missing", 3), ("drive_auth", 1), ("invalid", 1), ("drive_quota", 1)] {
            var reads = 0
            do {
                _ = try await login.waitForSnapshot(delays: [.zero, .zero]) {
                    reads += 1
                    throw PhoneError(code)
                }
                XCTFail("Must report sync failure")
            } catch {
                XCTAssertEqual((error as? PhoneError)?.code, code)
            }
            XCTAssertEqual(reads, expected)
        }
    }

    @MainActor
    func testCancelFirstSyncStopsPolling() async {
        let login = DriveLogin(client: nil) { _ in throw PhoneError("drive_auth") }
        var reads = 0
        let task = Task { @MainActor in
            try await login.waitForSnapshot(delays: [.seconds(2)]) {
                reads += 1
                throw PhoneError("drive_missing")
            }
        }
        for _ in 0..<100 where reads == 0 { await Task.yield() }
        task.cancel()
        do {
            _ = try await task.value
            XCTFail("Cancellation should not return a snapshot")
        } catch {
            XCTAssertTrue(error is CancellationError)
        }
        XCTAssertEqual(reads, 1)
    }
}
