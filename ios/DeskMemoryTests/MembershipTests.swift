import XCTest
@testable import DeskMemory

final class MembershipTests: XCTestCase {
    private var sample: [String: Any] {
        ["user": "alex+work@example.org", "plan": "pro", "why": "paid", "billing_cycle": "month",
         "points_limit": 1000, "lesson_left": 100, "points_used": 345, "credits": 200,
         "diary_limit": 30, "diary_used": 7, "billing_until": 2_100_000_000, "plan_until": 2_100_000_300]
    }

    func testAnnualPointsAndDailyBudgetAreIndependentOfRenewalAndRunCount() throws {
        var data = sample
        data["billing_cycle"] = "year"
        data["resets_at"] = 2_080_000_000
        data["diary_budget_reached"] = true
        let member = try XCTUnwrap(MembershipStatus(data))
        XCTAssertEqual(member.resets?.timeIntervalSince1970, 2_080_000_000)
        XCTAssertEqual(member.ends?.timeIntervalSince1970, 2_100_000_000)
        XCTAssertTrue(member.diaryBudgetReached)
        XCTAssertEqual(member.diaryLeft, 23)
        XCTAssertFalse(try XCTUnwrap(MembershipStatus(sample)).diaryBudgetReached)
    }

    func testUsageShowsAccountLimitsAndLocalizedTerms() throws {
        let existing = try XCTUnwrap(MembershipStatus(sample))
        XCTAssertEqual(existing.diaryLimit, 30)
        var data = sample
        data["diary_limit"] = 6
        data["diary_used"] = 2
        let member = try XCTUnwrap(MembershipStatus(data))
        XCTAssertEqual(member.diaryLimit, 6)
        XCTAssertEqual(member.diaryLeft, 4)
        for (language, reset, daily) in [(AppLanguage.english, "subscription date", "daily limits"),
                                         (.simplified, "订阅日", "每日上限"), (.traditional, "訂閱日", "每日上限")] {
            let copy = member.usageNotes(language).joined()
            XCTAssertTrue(copy.contains(reset))
            XCTAssertTrue(copy.contains(daily))
        }
        data["plan"] = "welcome"
        data["why"] = "welcome"
        let gift = try XCTUnwrap(MembershipStatus(data))
        XCTAssertFalse(gift.usageNotes(.english).joined().contains("subscription date"))
    }

    func testCancellationKeepsOnlyResetsBeforeAnnualExpiration() throws {
        var data = sample
        data["billing_cycle"] = "year"
        data["cancels"] = true
        data["resets_at"] = 2_080_000_000
        XCTAssertNotNil(try XCTUnwrap(MembershipStatus(data)).nextCreditReset)
        data["resets_at"] = data["billing_until"]
        XCTAssertNil(try XCTUnwrap(MembershipStatus(data)).nextCreditReset)
    }

    func testBalanceExcludesDoubleCountingAndRenewalExcludesGrace() throws {
        let data = try JSONSerialization.data(withJSONObject: sample)
        let account = try XCTUnwrap(MembershipStatus(try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])))
        XCTAssertTrue(account.paid)
        XCTAssertNil(account.paymentNotice)
        #if DEBUG || DM_DIRECT_BILLING
        XCTAssertTrue(account.portal && account.canSwitch)
        XCTAssertFalse(account.canSubscribe)
        #endif
        XCTAssertEqual(account.left, 655)
        XCTAssertEqual(account.total, 855)
        XCTAssertEqual(account.diaryLeft, 23)
        XCTAssertEqual(account.ends?.timeIntervalSince1970, 2_100_000_000)
        var exhausted = sample
        exhausted["points_used"] = 1002
        XCTAssertEqual(MembershipStatus(exhausted)?.total, 200)
        exhausted["credits"] = false
        XCTAssertNil(MembershipStatus(exhausted))
    }

    func testSettingsShareUsesPlanAllowanceAndKeepsExtraCreditsInDetails() throws {
        var data = sample
        data["points_used"] = 80
        for plan in ["pro", "max", "welcome"] {
            data["plan"] = plan
            data["why"] = plan == "welcome" ? "welcome" : "paid"
            let account = try XCTUnwrap(MembershipStatus(data))
            XCTAssertEqual(account.remainingShare, "92%")
            XCTAssertEqual(account.total, 1120)
            XCTAssertEqual(account.extra, 200)
        }
        data["points_used"] = 1001
        XCTAssertEqual(MembershipStatus(data)?.remainingShare, "0%")
        XCTAssertEqual(MembershipStatus(data)?.total, 200)
        data["credits"] = 0
        data["points_used"] = 50
        XCTAssertEqual(MembershipStatus(data)?.remainingShare, "95%")
    }

    func testSettingsShareDoesNotInventUnavailablePercentages() throws {
        var data = sample
        data["points_limit"] = 0
        data["points_used"] = 0
        XCTAssertNil(MembershipStatus(data)?.remainingShare)
        XCTAssertEqual(MembershipStatus(data)?.total, 200)
        for field in [["why": "credits"], ["per": "credits"], ["ai": false],
                      ["welcome": ["pending": true]]] as [[String: Any]] {
            let hidden = try XCTUnwrap(MembershipStatus(sample.merging(field) { _, new in new }))
            XCTAssertNil(hidden.remainingShare)
        }
        data.removeValue(forKey: "points_limit")
        XCTAssertNil(MembershipStatus(data))
    }

    func testSettingsSharePreservesNearZeroAndNearFullBalances() {
        var data = sample
        for (used, expected) in [(0, "100%"), (1, ">99%"), (10, "99%"), (345, "66%"),
                                 (990, "1%"), (999, "<1%"), (1000, "0%")] {
            data["points_used"] = used
            XCTAssertEqual(MembershipStatus(data)?.remainingShare, expected)
        }
        data["points_limit"] = 9_007_199_254_740_991
        data["points_used"] = 4_503_599_627_370_495
        XCTAssertEqual(MembershipStatus(data)?.remainingShare, "50%")
    }

    func testPaymentProblemsAreStatusOnlyAndKeepUsageVisible() throws {
        for field in [["payment_pending": true], ["payment_failed": true],
                      ["dup_refund_pending": true], ["why": "dispute"]] as [[String: Any]] {
            let account = try XCTUnwrap(MembershipStatus(sample.merging(field) { _, new in new }))
            let notice = try XCTUnwrap(account.paymentNotice)
            XCTAssertTrue(account.blocked)
            XCTAssertEqual(account.total, 855)
            XCTAssertFalse(notice.isEmpty)
            XCTAssertFalse(notice.lowercased().contains("stripe"))
            XCTAssertFalse(notice.contains("://"))
        }
        var scheduled = sample
        scheduled["next_plan"] = ["plan": "pro", "cycle": "year"]
        XCTAssertEqual(MembershipStatus(scheduled)?.scheduled, "pro_year")
        XCTAssertNil(MembershipStatus(scheduled)?.paymentNotice)
    }

    #if DEBUG || DM_DIRECT_BILLING
    func testStaleAndPendingStatusesDoNotOfferNewSubscriptions() throws {
        let active = try XCTUnwrap(MembershipStatus(sample))
        for flag in ["payment_failed", "payment_pending", "dup_refund_pending", "cancels"] {
            var raw = sample
            raw[flag] = true
            let pending = try XCTUnwrap(MembershipStatus(raw))
            XCTAssertTrue(pending.portal)
            XCTAssertFalse(pending.canSwitch || pending.canSubscribe || pending.matches(active))
        }
        var account = sample
        account["why"] = "comped"
        let gift = try XCTUnwrap(MembershipStatus(account))
        XCTAssertFalse(gift.portal || gift.canSwitch || gift.canSubscribe)
        account["plan"] = "free"
        account["why"] = "dispute"
        let disputed = try XCTUnwrap(MembershipStatus(account))
        XCTAssertTrue(disputed.portal)
        XCTAssertFalse(disputed.canSubscribe)
        account["why"] = "free"
        let free = try XCTUnwrap(MembershipStatus(account))
        XCTAssertTrue(free.canSubscribe)
        XCTAssertFalse(free.canSwitch || free.portal)
        var scheduled = sample
        scheduled["next_plan"] = ["plan": "pro", "cycle": "year"]
        XCTAssertFalse(try XCTUnwrap(MembershipStatus(scheduled)).matches(active))
    }

    func testCheckoutUsesOnlyTheRelayUserAndTheExpectedStripeOrigin() throws {
        let user = try XCTUnwrap(sample["user"] as? String)
        let config = ["max_year": "https://buy.stripe.com/test_abc123", "price": "$12.34/month"]
        let url = try XCTUnwrap(MembershipBilling.checkout("max_year", config: config, user: user))
        let query = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems)
        XCTAssertEqual(query.map(\.name), ["client_reference_id", "prefilled_email"])
        XCTAssertEqual(query.last?.value, user)
        XCTAssertTrue(url.absoluteString.contains("alex%2Bwork"))
        let ref = Data(user.utf8).base64EncodedString().replacingOccurrences(of: "=", with: "")
        XCTAssertEqual(query.first?.value, ref)
        XCTAssertNil(MembershipBilling.checkout("max", config: config, user: user))
        XCTAssertNil(MembershipBilling.rate("max_year", config: config))
        XCTAssertNil(MembershipBilling.rate("max_year", config: ["max_year_price": "$100/month"]))
        let yearly = try XCTUnwrap(MembershipBilling.rate("max_year", config: ["max_year_price": "$1068.00/year"]))
        XCTAssertTrue(yearly.hasPrefix("$1068.00"))
        XCTAssertTrue(try XCTUnwrap(MembershipBilling.rate("pro", config: config)).contains("$12.34"))
        XCTAssertNil(MembershipBilling.rate("max", config: ["max_price": "$12.34/year"]))
        for invalid in ["http://buy.stripe.com/test_abc", "https://buy.stripe.com.evil.example/a",
                        "https://bad.example@buy.stripe.com/test_abc", "https://buy.stripe.com/test_abc?x=1",
                        "https://buy.stripe.com/", "https://buy.stripe.com/../x", "https://buy.stripe.com:443/test",
                        "https://buy.stripe.com/test_abc#x", "https://buy.stripe.com/redirect%2Fto"] {
            XCTAssertNil(MembershipBilling.url(invalid, page: .payment))
        }
        XCTAssertNotNil(MembershipBilling.url("https://billing.stripe.com/p/session/test_xyz", page: .portal))
        XCTAssertNil(MembershipBilling.url("https://invoice.stripe.com/test", page: .checkout))
    }

    func testUpgradeRequiresMatchingQuoteAndAnnualCreditBreakdown() throws {
        var quote: [String: Any] = ["preview": true, "currency": "usd", "to": "max",
                                     "amount_due": 0, "confirmation": "synthetic"]
        XCTAssertEqual(MembershipBilling.Quote(quote, target: "max", fromYearly: false)?.due, 0)
        XCTAssertNil(MembershipBilling.Quote(quote, target: "max_year", fromYearly: false))
        XCTAssertNil(MembershipBilling.Quote(quote, target: "max", fromYearly: true))
        quote["unused_months"] = 8
        quote["pro_credit"] = 12000
        quote["remaining_credit"] = 2000
        let annual = try XCTUnwrap(MembershipBilling.Quote(quote, target: "max", fromYearly: true))
        XCTAssertEqual(annual.carry, 2000)
        XCTAssertEqual(annual.credit, 12000)
        for (field, value) in ["unused_months": 12, "amount_due": -1, "remaining_credit": true,
                               "currency": "eur", "confirmation": ""] as [String: Any] {
            var invalid = quote
            invalid[field] = value
            XCTAssertNil(MembershipBilling.Quote(invalid, target: "max", fromYearly: true), field)
        }
    }
    #endif
}
