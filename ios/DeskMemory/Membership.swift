import Foundation
import CoreFoundation
import SwiftUI

// Only the authenticated relay provides entitlements. Purchased credits outlast a plan;
// lesson rewards are already included in points_limit and must not be added a second time.
struct MembershipStatus {
    let user: String
    let plan: String
    let reason: String
    let cycle: String
    let limit: Int
    let left: Int
    let extra: Int
    private let metered: Bool
    let diaryLimit: Int?
    let diaryLeft: Int?
    let diaryBudgetReached: Bool
    let resets: Date?
    let ends: Date?
    let cancels: Bool
    let pending: Bool
    let failed: Bool
    let review: Bool
    let scheduled: String?
    let introductory: Bool
    let pendingGift: Bool

    init?(_ data: [String: Any]) {
        guard let user = data["user"] as? String, !user.isEmpty,
              let name = data["plan"] as? String, !name.isEmpty,
              let why = data["why"] as? String,
              let allowance = Self.integer(data["points_limit"]),
              let used = Self.integer(data["points_used"]),
              let bought = Self.integer(data["credits"]) else { return nil }
        self.user = user
        plan = name
        reason = why
        cycle = data["billing_cycle"] as? String ?? ""
        limit = allowance
        left = max(0, allowance - used)
        extra = bought
        if let max = Self.integer(data["diary_limit"]), max > 0, let count = Self.integer(data["diary_used"]) {
            diaryLimit = max
            diaryLeft = Swift.max(0, max - count)
        } else {
            diaryLimit = nil
            diaryLeft = nil
        }
        diaryBudgetReached = data["diary_budget_reached"] as? Bool == true
        resets = Self.date(data["resets_at"])
        ends = Self.date(data[why == "paid" ? "billing_until" : "plan_until"])
        cancels = data["cancels"] as? Bool == true
        pending = data["payment_pending"] as? Bool == true
        failed = data["payment_failed"] as? Bool == true
        review = data["dup_refund_pending"] as? Bool == true
        introductory = data["intro_eligible"] as? Bool == true
        pendingGift = (data["welcome"] as? [String: Any])?["pending"] as? Bool == true
        metered = allowance > 0 && (data["ai"] as? Bool) != false &&
            why != "credits" && (data["per"] as? String) != "credits"
        if let next = data["next_plan"] as? [String: Any] {
            scheduled = next["plan"] as? String == "pro" && next["cycle"] as? String == "year" ? "pro_year" :
                next["plan"] as? String == "pro" && next["cycle"] as? String == "month" ? "pro" : "unknown"
        } else {
            scheduled = nil
        }
    }

    static func integer(_ value: Any?) -> Int? {
        guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
              let int = value as? Int, (0...9_007_199_254_740_991).contains(int) else { return nil }
        return int
    }

    static func date(_ raw: Any?) -> Date? {
        guard let seconds = raw as? NSNumber, CFGetTypeID(seconds) != CFBooleanGetTypeID(),
              seconds.doubleValue > 0, seconds.doubleValue < 253_402_300_800 else { return nil }
        return Date(timeIntervalSince1970: seconds.doubleValue)
    }

    var paid: Bool { reason == "paid" && (plan == "pro" || plan == "max") }
    var blocked: Bool { pending || failed || review || reason == "dispute" }
    var paymentNotice: String? {
        if reason == "dispute" { return wording("Payment disputed.", "付款存在争议。") }
        if review { return wording("Refund pending.", "退款处理中。") }
        if pending { return wording("Payment pending.", "付款处理中。") }
        if failed { return wording("Payment failed.", "付款失败。") }
        return nil
    }
    #if DEBUG || DM_DIRECT_BILLING
    var portal: Bool { paid || blocked }
    var canSubscribe: Bool {
        !blocked && !cancels && scheduled == nil && (plan == "free" || plan == "welcome") &&
            ["free", "welcome", "credits", "lesson"].contains(reason)
    }
    var canSwitch: Bool { paid && !blocked && !cancels && ["month", "year"].contains(cycle) && ends != nil }
    #endif
    var current: String { plan + (cycle == "year" ? "_year" : "") }
    var total: Int { left + extra }
    var nextCreditReset: Date? {
        guard limit > 0, let resets, !cancels || (ends ?? .distantFuture) > resets else { return nil }
        return resets
    }

    func usageNotes(_ language: AppLanguage) -> [String] {
        var notes: [String] = []
        if paid {
            notes.append(language.text(
                "Plan credits reset on the date shown, counted from your subscription date (UTC). Unused plan credits expire at reset.",
                "套餐点数从订阅日（UTC）算起，到上面显示的日期重置，未用完的套餐点数不结转。",
                traditional: "方案點數從訂閱日（UTC）算起，在上方顯示的日期重設，剩餘的方案點數不累計。"))
        }
        if paid || extra > 0 {
            notes.append(language.text("Purchased credits never expire.", "加购点数长期有效。",
                                       traditional: "加購點數沒有使用期限。"))
        }
        if diaryLimit != nil {
            notes.append(language.text(
                "Journal entries, weekly reports and to-dos share daily limits. AI updates pause until tomorrow if the count or budget runs out, even with credits left.",
                "日记、周报和待办共用每日整理次数和预算。任一用完，即使还有点数，自动整理也会暂停到次日。",
                traditional: "日記、週報與待辦事項共用每日整理次數和預算。任一用完，即使還有點數，自動整理也會暫停到隔天。"))
            if paid {
                notes.append(language.text(
                    "Renewing the same plan on the same billing cycle keeps your existing daily limits.",
                    "按原套餐和原计费周期续费，可保留原有每日上限。",
                    traditional: "以原方案和原繳費週期續訂，可保留原有的每日上限。"))
            }
        }
        return notes
    }
    // Only the allowance has a denominator. Keep purchased credits in the
    // details and never round a nearly empty or nearly full balance to an endpoint.
    var remainingShare: String? {
        guard metered, !pendingGift else { return nil }
        if left == 0 { return "0%" }
        if left == limit { return "100%" }
        let scaled = left * 100   // integer() bounds this safely below Int.max.
        if scaled < limit { return "<1%" }
        if scaled > 99 * limit { return ">99%" }
        return "\((scaled + limit / 2) / limit)%"
    }

    var label: String {
        switch plan {
        case "free": return wording("Free", "免费版")
        case "welcome": return wording("Welcome", "体验版")
        default: return plan.capitalized
        }
    }

    #if DEBUG || DM_DIRECT_BILLING
    // A pending offer is tied to the subscription that was shown on screen.
    func matches(_ other: MembershipStatus) -> Bool {
        user == other.user && plan == other.plan && reason == other.reason && cycle == other.cycle &&
            ends == other.ends && scheduled == other.scheduled && cancels == other.cancels &&
            pending == other.pending && failed == other.failed && review == other.review &&
            introductory == other.introductory
    }
    #endif
}

enum MembershipBilling {
    static func title(_ target: String) -> String {
        let plan = target.hasPrefix("pro") ? "Pro" : "Max"
        return plan + " · " + (target.hasSuffix("_year") ? wording("Yearly", "年付") : wording("Monthly", "月付"))
    }

    #if DEBUG || DM_DIRECT_BILLING
    enum Page: String {
        case payment = "buy.stripe.com"
        case checkout = "checkout.stripe.com"
        case portal = "billing.stripe.com"
        case invoice = "invoice.stripe.com"
    }

    // Never put the relay session token or upgrade confirmation in a browser URL.
    static func url(_ value: Any?, page: Page) -> URL? {
        guard let raw = value as? String, raw.utf8.count <= 8192,
              raw.hasPrefix("https://" + page.rawValue + "/"),
              !raw.contains("\\"), !raw.contains(where: { $0.isWhitespace }),
              let parts = URLComponents(string: raw), parts.scheme == "https",
              parts.host == page.rawValue, parts.port == nil, parts.user == nil, parts.password == nil,
              parts.path.count > 1 else { return nil }
        if page == .payment {
            guard parts.query == nil, parts.fragment == nil,
                  parts.percentEncodedPath.dropFirst().allSatisfy({
                      $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-")
                  }) else { return nil }
        }
        return parts.url
    }

    static func checkout(_ target: String, config: [String: Any], user: String) -> URL? {
        let keys = ["pro": "checkout", "max": "max_checkout", "pro_year": "pro_year", "max_year": "max_year"]
        guard let key = keys[target], let link = url(config[key], page: .payment),
              var parts = URLComponents(url: link, resolvingAgainstBaseURL: false),
              user.contains("@"), !user.contains(where: { $0.isWhitespace }) else { return nil }
        let ref = Data(user.utf8).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
        parts.queryItems = [URLQueryItem(name: "client_reference_id", value: ref),
                            URLQueryItem(name: "prefilled_email", value: user)]
        parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return parts.url
    }

    // Earlier relays advertise monthly rates and annual checkout links. A
    // link is not a quote. Never infer a renewal amount from a prorated invoice.
    static func rate(_ target: String, config: [String: Any]) -> String? {
        let fields = ["pro": "price", "max": "max_price", "pro_year": "pro_year_price", "max_year": "max_year_price"]
        guard let key = fields[target], let raw = config[key] as? String else { return nil }
        let year = target.hasSuffix("_year")
        let parts = raw.components(separatedBy: "/").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        guard (parts.count == 1 || (parts.count == 2 && parts[1] == (year ? "year" : "month"))),
              let price = parts.first,
              price.range(of: #"^(US)?\$[0-9]{1,6}(\.[0-9]{2})?$"#, options: .regularExpression) != nil
        else { return nil }
        return price + (year ? wording("/year", "/年") : wording("/month", "/月"))
    }

    struct Quote {
        let due: Int
        let credit: Int?
        let carry: Int?
        let confirmation: String

        init?(_ data: [String: Any], target: String, fromYearly: Bool) {
            guard ["max", "max_year"].contains(target), data["to"] as? String == target,
                  data["preview"] as? Bool == true, data["currency"] as? String == "usd",
                  let amount = MembershipStatus.integer(data["amount_due"]),
                  let token = data["confirmation"] as? String, !token.isEmpty else { return nil }
            if fromYearly || data["unused_months"] != nil || data["pro_credit"] != nil || data["remaining_credit"] != nil {
                guard let months = MembershipStatus.integer(data["unused_months"]), months <= 11,
                      let deduction = MembershipStatus.integer(data["pro_credit"]),
                      let remaining = MembershipStatus.integer(data["remaining_credit"]) else { return nil }
                credit = deduction
                carry = remaining
            } else {
                credit = nil
                carry = nil
            }
            due = amount
            confirmation = token
        }
    }
    #endif
}


@MainActor
struct AccountSection: View {
    @ObservedObject var cloud: ChatCloud
    let disconnect: (@MainActor () -> Void)?

    var body: some View {
        Section {
            NavigationLink {
                ChatCloudSettings(cloud: cloud, disconnect: disconnect)
            } label: {
                HStack {
                    Label(wording("DeskMemory account", "DeskMemory 账号"), systemImage: "person.crop.circle")
                    if !cloud.signedIn {
                        Spacer()
                        Text(wording("Sign in", "登录")).font(.subheadline).foregroundStyle(Paper.accent)
                    }
                }
            }
            .accessibilityIdentifier("settings.account")
        }
    }
}

@MainActor
struct UsageRow: View {
    @ObservedObject var cloud: ChatCloud

    var body: some View {
        let title = wording("Usage", "用量")
        let share = cloud.signedIn ? MembershipStatus(cloud.me)?.remainingShare : nil
        NavigationLink {
            if cloud.signedIn {
                MembershipDetails(cloud: cloud)
            } else {
                ChatCloudSettings(cloud: cloud)
            }
        } label: {
            HStack {
                Label(title, systemImage: "chart.pie")
                Spacer(minLength: 8)
                if let share {
                    Text(verbatim: share).font(.subheadline).monospacedDigit().foregroundStyle(Paper.muted)
                } else if cloud.signedIn && cloud.loading {
                    ProgressView()
                }
            }
        }
        .accessibilityLabel(title)
        .accessibilityValue(share ?? "")
        .accessibilityHint(hint(share))
        .accessibilityIdentifier("settings.membership")
        .task(id: cloud.signedIn) { await cloud.refreshPlanIfNeeded() }
    }

    private func hint(_ share: String?) -> String {
        guard cloud.signedIn else { return wording("Sign in to view usage.", "登录后查看用量。") }
        guard share != nil else { return wording("View plan details.", "查看套餐详情。") }
        return cloud.issue == nil ? wording("Plan allowance remaining.", "套餐剩余比例。") :
            wording("Last known plan allowance remaining.", "上次更新的套餐剩余比例。")
    }
}

@MainActor
private struct TaskModelRow: View {
    let level: AskLevel
    @ObservedObject var cloud: ChatCloud

    var body: some View {
        let account = cloud.email
        let models = cloud.models
        let available = level.available(in: models)
        let choice = AskPreferences.shared.choice(for: level, account: account, models: models)
        let enabled = !account.isEmpty && !available.isEmpty
        let value = enabled ? cloud.modelName(choice) : wording("Unavailable", "暂不可用")
        Menu {
            ForEach(["auto"] + available, id: \.self) { id in
                Button {
                    guard cloud.email == account else { return }
                    AskPreferences.shared.set(id, for: level, account: account, models: cloud.models)
                } label: {
                    if id == choice { Label(cloud.modelName(id), systemImage: "checkmark") }
                    else { Text(cloud.modelName(id)) }
                }
                .accessibilityIdentifier("usage.model." + id)
            }
        } label: {
            let title = Text(level.title).foregroundStyle(Paper.ink)
            let selection = HStack(spacing: 6) {
                Text(value).lineLimit(nil).multilineTextAlignment(.trailing)
                if enabled { Image(systemName: "chevron.up.chevron.down").font(.caption2.bold()) }
            }
            .font(.subheadline).foregroundStyle(enabled ? Paper.accent : Paper.muted)
            ViewThatFits(in: .horizontal) {
                HStack {
                    title.fixedSize()
                    Spacer(minLength: 8)
                    selection.fixedSize()
                }
                VStack(alignment: .leading, spacing: 4) {
                    title
                    selection.frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .menuOrder(.fixed)
        .listRowInsets(EdgeInsets(top: 0, leading: 20, bottom: 0, trailing: 20))
        .disabled(!enabled)
        .accessibilityLabel(level.title)
        .accessibilityValue(value)
        .accessibilityIdentifier("usage.level." + level.rawValue)
    }
}

@MainActor
private struct MembershipDetails: View {
    @ObservedObject var cloud: ChatCloud
    @Environment(\.scenePhase) private var phase
    @Environment(\.dismiss) private var dismiss
    @State private var busy = false
    @State private var note = ""
    @State private var visible = false
    @State private var owner = ""
    @State private var needsRefresh = false

    // The App Store companion shows existing entitlements and usage only.
    #if DEBUG || DM_DIRECT_BILLING
    @Environment(\.openURL) private var openURL
    @State private var config: [String: Any] = [:]
    @State private var prompt: Offer?

    private struct Offer: Identifiable {
        let id = UUID()
        let member: MembershipStatus
        let target: String
        let message: String
        let confirm: String
        var quote: MembershipBilling.Quote? = nil
    }
    #endif

    private var membership: MembershipStatus? { MembershipStatus(cloud.me) }
    private var current: Bool { visible && phase == .active && cloud.signedIn && owner == cloud.email }

    var body: some View {
        List {
            if let account = membership {
                usage(account)
                Section(wording("Models by task", "任务模型")) {
                    ForEach(AskLevel.allCases, id: \.rawValue) { level in
                        TaskModelRow(level: level, cloud: cloud)
                    }
                }
                if !note.isEmpty || cloud.issue != nil || needsRefresh {
                    Section {
                        Text(!note.isEmpty ? note : wording("Refresh to verify the latest status.", "请刷新以核对最新状态。"))
                            .font(.callout).foregroundStyle(Paper.muted)
                    }
                }
                #if DEBUG || DM_DIRECT_BILLING
                if !needsRefresh && cloud.issue == nil {
                    if account.canSubscribe {
                        subscriptions(account)
                    } else if account.canSwitch {
                        changes(account)
                    }
                }
                if account.portal {
                    Section {
                        Button {
                            run { try await portal(account) }
                        } label: {
                            Label(account.cancels ? wording("Resume renewal in Stripe", "在 Stripe 恢复续订")
                                  : wording("Manage subscription", "管理订阅"), systemImage: "arrow.up.right.square")
                        }
                        .accessibilityIdentifier("membership.portal")
                        .disabled(busy)
                    }
                }
                #endif
            } else if busy || cloud.loading {
                ProgressView()
            } else {
                Text(wording("Couldn’t load your plan. Refresh to try again.", "无法读取会员状态，请刷新重试。"))
            }
        }
        .scrollContentBackground(.hidden)
        .deskPage()
        .navigationTitle(wording("Usage", "用量"))
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                if busy || cloud.loading {
                    ProgressView()
                } else {
                    Button { Task { await refresh() } } label: {
                        Label(wording("Refresh", "刷新"), systemImage: "arrow.clockwise")
                    }
                    .accessibilityIdentifier("membership.refresh")
                }
            }
        }
        .refreshable { await refresh() }
        .task {
            owner = cloud.email
            visible = true
            await refresh()
        }
        .onDisappear {
            visible = false
            #if DEBUG || DM_DIRECT_BILLING
            prompt = nil
            #endif
        }
        .onChange(of: cloud.email) { _, _ in dismiss() }
        .onChange(of: phase) { _, now in
            #if DEBUG || DM_DIRECT_BILLING
            guard prompt == nil else { return }
            #endif
            if now == .active && visible && !busy {
                Task { await refresh() }
            }
        }
        #if DEBUG || DM_DIRECT_BILLING
        .alert(item: $prompt) { offer in
            Alert(title: Text(MembershipBilling.title(offer.target)),
                  message: Text(offer.message),
                  primaryButton: .default(Text(offer.confirm)) { run { try await approve(offer) } },
                  secondaryButton: .cancel(Text(wording("Cancel", "取消"))))
        }
        #endif
    }

    @ViewBuilder private func usage(_ member: MembershipStatus) -> some View {
        Section {
            HStack {
                Text(member.paid ? MembershipBilling.title(member.current) : member.label)
                    .font(.headline).foregroundStyle(Paper.accent)
                Spacer()
                Text(wording("Credits left · \(member.total.formatted())", "剩余 \(member.total.formatted()) 点"))
                    .font(.subheadline.bold()).monospacedDigit()
            }
            if member.limit > 0 {
                ProgressView(value: Double(member.left), total: Double(member.limit))
                    .tint(Paper.accent)
                LabeledContent(AppLanguage.current.text("Plan credits left", "套餐剩余点数", traditional: "方案剩餘點數"),
                               value: "\(member.left.formatted()) / \(member.limit.formatted())")
                if let when = member.nextCreditReset {
                    LabeledContent(AppLanguage.current.text("Next credit reset", "下次点数重置", traditional: "下次點數重設"),
                                   value: when.formatted(date: .abbreviated, time: .shortened))
                }
            }
            LabeledContent(wording("Purchased credits", "加购点数"), value: member.extra.formatted())
            if let diary = member.diaryLeft, let limit = member.diaryLimit {
                LabeledContent(wording("AI updates left today", "今日整理剩余次数"),
                               value: member.diaryBudgetReached ? wording("Budget used up", "预算已用完") :
                                    "\(diary.formatted()) / \(limit.formatted())")
            }
            if member.pendingGift {
                Text(wording("Welcome gift not yet claimed.", "新手礼包尚未领取。")).font(.callout)
            }
        } header: {
            Text(member.user).textCase(nil)
        } footer: {
            let notes = member.usageNotes(.current)
            if !notes.isEmpty {
                Text(notes.joined(separator: "\n"))
            } else if member.plan == "free" || member.plan == "welcome" {
                Text(AppLanguage.current == .traditional ? "免費版支援超快速檔案傳輸" :
                     wording("Free includes ultra-fast file transfers with your computer.", "免费版支持超快速文件传输"))
            }
        }
        if member.ends != nil || member.blocked || member.scheduled != nil {
            Section {
                if let ends = member.ends {
                    let renews = member.paid && !member.cancels && !member.blocked && member.scheduled == nil
                    let title = renews ? wording("Renews", "续费日") :
                        member.cancels || !member.paid ? wording("Expires", "到期日") : wording("Period ends", "本期结束")
                    LabeledContent(title) { Text(ends, style: .date) }
                }
                if let next = member.scheduled, next != "unknown" {
                    LabeledContent(AppLanguage.current.text("Next plan", "下期套餐", traditional: "下期方案"),
                                   value: MembershipBilling.title(next))
                }
                if member.cancels { Text(wording("Auto-renewal off", "已关闭自动续费")) }
                if let status = member.paymentNotice {
                    Text(status).foregroundStyle(Paper.error).font(.callout)
                }
            }
        }
    }

    private func refresh() async {
        guard current, !busy else { return }
        busy = true
        defer { busy = false }
        do {
            _ = try await cloud.request("/v1/me")
            guard current else { return }
            needsRefresh = false
            note = ""
            #if DEBUG || DM_DIRECT_BILLING
            let response = try await cloud.request("/v1/config")
            guard current else { return }
            config = response["billing"] as? [String: Any] ?? [:]
            #endif
        } catch {
            #if DEBUG || DM_DIRECT_BILLING
            config = [:]
            #endif
            needsRefresh = true
            note = wording("Couldn’t refresh. Check your connection and pull down to retry.", "刷新失败，请检查网络后下拉重试。")
        }
    }

    #if DEBUG || DM_DIRECT_BILLING
    private func subscriptions(_ member: MembershipStatus) -> some View {
        Section(wording("Subscribe", "订阅")) {
            if config.isEmpty {
                Text(wording("Refresh to load available plans.", "请刷新以加载可选套餐。"))
            }
            ForEach(["pro", "pro_year", "max", "max_year"], id: \.self) { target in
                let introductory = target == "pro" && member.introductory
                if introductory ? config["intro"] as? Bool == true :
                    MembershipBilling.checkout(target, config: config, user: member.user) != nil {
                    Button {
                        let details = wording("Review the price and automatic renewal on Stripe before paying. This can make a real charge.",
                                              "请在 Stripe 核对金额和自动续费条款后再付款。此操作可能产生实际扣费。")
                        prompt = Offer(member: member, target: target, message: details,
                                       confirm: wording("Review in Stripe", "前往 Stripe 核对"))
                    } label: {
                        HStack {
                            Text(MembershipBilling.title(target))
                            Spacer()
                            if introductory {
                                Text(wording("First month offer", "首月优惠")).font(.caption)
                            } else if let rate = MembershipBilling.rate(target, config: config) {
                                Text(rate).font(.caption)
                            }
                            Image(systemName: "arrow.up.right")
                        }
                    }
                    .accessibilityIdentifier("membership.buy." + target)
                }
            }
            if member.introductory && !config.isEmpty && config["intro"] as? Bool != true {
                Text(wording("First-month offer unavailable. Check on your computer.", "首月优惠暂不可用，请在电脑端查看。"))
                    .font(.footnote).foregroundStyle(Paper.muted)
            }
        }.disabled(busy || config.isEmpty)
    }

    private func changes(_ member: MembershipStatus) -> some View {
        Section(wording("Change plan", "更改套餐")) {
            if member.scheduled != nil {
                if member.plan == "max" {
                    Button(wording("Keep Max", "保留 Max")) {
                        prompt = Offer(member: member, target: member.current,
                                       message: wording("Cancel the scheduled switch to Pro and keep your current Max renewal.", "撤销转为 Pro 的预约，保留当前 Max 续订。"),
                                       confirm: wording("Keep Max", "保留 Max"))
                    }
                }
            } else {
                let tier = member.plan == "max" ? "pro" : "max"
                ForEach([tier, tier + "_year"], id: \.self) { target in
                    if let rate = MembershipBilling.rate(target, config: config) {
                        Button { review(member, target, rate) } label: {
                            HStack {
                                Text(MembershipBilling.title(target))
                                Spacer()
                                Text(rate).font(.caption)
                            }
                        }
                        .accessibilityIdentifier("membership.change." + target)
                    }
                }
                let otherCycle = member.plan + (member.cycle == "year" ? "" : "_year")
                Button {
                    prompt = Offer(member: member, target: otherCycle,
                                   message: wording("Review the new price and renewal date in Stripe before confirming.", "请在 Stripe 确认更改前核对新价格和续费时间。"),
                                   confirm: wording("Review in Stripe", "前往 Stripe 核对"))
                } label: {
                    Label(member.cycle == "year" ? wording("Switch to monthly", "改为月付") :
                            wording("Switch to yearly", "改为年付"), systemImage: "calendar")
                }
                if MembershipBilling.rate(tier + "_year", config: config) == nil {
                    let name = MembershipBilling.title(tier + "_year")
                    Text(wording("To switch to \(name), use the desktop app.", "如需改为 \(name)，请在电脑端操作。"))
                        .font(.footnote).foregroundStyle(Paper.muted)
                }
            }
        }.disabled(busy)
    }

    private func run(_ work: @escaping @MainActor () async throws -> Void) {
        guard current, !busy else { return }
        busy = true
        note = ""
        Task { @MainActor in
            defer { busy = false }
            do {
                guard current else { throw CancellationError() }
                try await work()
            } catch {
                // An interrupted update might already have reached Stripe.
                // Never auto-retry, fall back to a new checkout or infer success.
                needsRefresh = true
                note = wording("Couldn’t confirm. Refresh and check billing before trying again.",
                               "未能确认，请先刷新并核对账单，避免重复付款。")
            }
        }
    }

    private func verify(_ previous: MembershipStatus) async throws {
        let result = try await cloud.request("/v1/me")
        guard current, let fresh = MembershipStatus(result), fresh.user == owner, previous.matches(fresh) else {
            throw CloudProblem.billing
        }
    }

    private func open(_ link: URL?) throws {
        guard current, let link else { throw CloudProblem.billing }
        needsRefresh = true
        note = wording("Return here and refresh after completing your changes.", "在 Stripe 操作后，请回到这里刷新。")
        openURL(link) { accepted in
            if !accepted { note = wording("Couldn’t open Stripe. Refresh and try again.", "无法打开 Stripe，请刷新重试。") }
        }
    }

    private func portal(_ account: MembershipStatus) async throws {
        guard account.portal else { throw CloudProblem.billing }
        try await verify(account)
        let result = try await cloud.request("/v1/billing/portal", body: [:])
        try open(MembershipBilling.url(result["url"], page: .portal))
    }

    private func review(_ account: MembershipStatus, _ target: String, _ rate: String) {
        guard account.canSwitch, account.scheduled == nil, let when = account.ends else { return }
        let terms = wording("Renews automatically at \(rate) before tax until canceled.",
                            "按 \(rate) 自动续费，税费另计，可随时取消。")
        if account.plan == "max" {
            let date = when.formatted(date: .abbreviated, time: .omitted)
            prompt = Offer(member: account, target: target,
                           message: wording("No charge today. Max stays active until \(date). Pro starts then. ",
                                            "本次不扣款。保留 Max 至 \(date)，到期后转为 Pro。") + terms,
                           confirm: wording("Schedule Pro", "预约转为 Pro"))
            return
        }
        run {
            try await verify(account)
            let response = try await change(account, target: target)
            guard let quote = MembershipBilling.Quote(response, target: target, fromYearly: account.cycle == "year")
            else {
                if response["pending"] as? Bool == true {
                    note = wording("Check the pending invoice in Manage subscription.", "请在管理订阅中核对待付账单。")
                    await cloud.refresh()
                    return
                }
                throw CloudProblem.billing
            }
            let style = FloatingPointFormatStyle<Double>(locale: Locale(identifier: "en_US")).precision(.fractionLength(2))
            let format: (Int) -> String = { "US$" + (Double($0) / 100).formatted(style) }
            let due = format(quote.due)
            var message = wording("Due now · \(due). Max starts a new billing period after payment. ",
                                  "现在应付 \(due)。支付成功后立即启用 Max，并重新开始计费周期。")
            if let credit = quote.credit {
                message += wording("Pro credit for full unused months · \(format(credit)). ",
                                   "未开始的整月 Pro 抵扣 \(format(credit))。")
            }
            if let carry = quote.carry, carry > 0 {
                message += wording("Remaining credit of \(format(carry)) applies to future invoices. ",
                                   "结余 \(format(carry)) 自动抵扣后续账单。")
            }
            prompt = Offer(member: account, target: target, message: message + terms,
                           confirm: wording("Confirm · \(due)", "确认 · \(due)"), quote: quote)
        }
    }

    private func change(_ member: MembershipStatus, target: String, quote: MembershipBilling.Quote? = nil)
        async throws -> [String: Any] {
        guard current, member.canSwitch else { throw CloudProblem.billing }
        var body: [String: Any] = ["to": target, "from_plan": member.plan]
        if let quote { body["confirmation"] = quote.confirmation }
        let result = try await cloud.request("/v1/billing/switch", body: body)
        guard current, result["gone"] as? Bool != true, result["unchanged"] as? Bool != true
        else { throw CloudProblem.billing }
        return result
    }

    private func approve(_ offer: Offer) async throws {
        let member = offer.member, target = offer.target
        guard !needsRefresh else { throw CloudProblem.billing }
        try await verify(member)
        if member.canSubscribe {
            if target == "pro" && member.introductory {
                let result = try await cloud.request("/v1/billing/intro", body: [:])
                try open(MembershipBilling.url(result["url"], page: .checkout))
            } else {
                try open(MembershipBilling.checkout(target, config: config, user: member.user))
            }
            return
        }

        let differentTier = !target.hasPrefix(member.plan)
        if differentTier {
            // The final invoice and recurring rate are distinct. Check both.
            let response = try await cloud.request("/v1/config")
            guard let billing = response["billing"] as? [String: Any],
                  let currentRate = MembershipBilling.rate(target, config: billing),
                  currentRate == MembershipBilling.rate(target, config: config),
                  member.plan != "pro" || offer.quote != nil else { throw CloudProblem.billing }
        }
        let result = try await change(member, target: target, quote: offer.quote)
        if result["pending"] as? Bool == true {
            if let link = MembershipBilling.url(result["url"], page: .invoice) {
                try open(link)
                return
            }
        } else if !differentTier && member.scheduled == nil {
            try open(MembershipBilling.url(result["url"], page: .portal))
            return
        } else if member.plan == "max" {
            guard let scheduled = result["scheduled"] as? Bool, scheduled == differentTier else {
                throw CloudProblem.billing
            }
        } else if result["upgraded"] as? Bool != true {
            throw CloudProblem.billing
        }
        let fresh = try await cloud.request("/v1/me")
        guard current, let status = MembershipStatus(fresh) else { throw CloudProblem.billing }
        let confirmed = member.plan == "max" ?
            status.paid && status.plan == "max" && status.scheduled == (differentTier ? target : nil) :
            status.paid && status.current == target && !status.pending
        guard confirmed else { throw CloudProblem.billing }
        note = wording("Subscription updated.", "订阅已更新。")
    }
    #endif
}
