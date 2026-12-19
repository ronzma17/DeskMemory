import SwiftUI

/// Use the effective plan, not leftover credits, pending gifts or the next invoice.
enum AskTier: String {
    case free = "Free"
    case gift = "Gift"
    case pro = "Pro"
    case max = "Max"

    init?(signedIn: Bool, plan: String?) {
        guard signedIn else { self = .free; return }
        switch plan?.lowercased() {
        case "free": self = .free
        case "welcome", "gift": self = .gift
        case "pro": self = .pro
        case "max": self = .max
        default: return nil
        }
    }

    var color: Color {
        switch self {
        case .free: return Paper.muted
        case .gift: return Paper.success
        case .pro: return Paper.accent
        case .max: return Paper.ink
        }
    }
}

struct AskPlanBadge: View {
    @EnvironmentObject private var cloud: ChatCloud
    let demo: Bool

    @ViewBuilder var body: some View {
        if let tier = AskTier(signedIn: !demo && cloud.signedIn, plan: cloud.me["plan"] as? String) {
            let stale = !demo && cloud.signedIn && cloud.issue != nil
            HStack(spacing: 3) {
                if stale { Image(systemName: "clock").imageScale(.small) }
                Text(verbatim: tier.rawValue)
            }
            .font(.caption.weight(.bold))
            .foregroundStyle(tier.color)
            .padding(.horizontal, 9).padding(.vertical, 4)
            .background(tier.color.opacity(0.10), in: Capsule())
            .overlay(Capsule().strokeBorder(tier.color.opacity(0.25)))
            .fixedSize()
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(stale ? wording("Last known plan", "上次更新的套餐") : wording("Plan", "当前套餐"))
            .accessibilityValue(tier.rawValue)
            .accessibilityIdentifier("chat.plan")
        } else if cloud.loading {
            ProgressView().controlSize(.small)
        } else {
            Button { Task { await cloud.refresh() } } label: {
                Image(systemName: "arrow.clockwise").frame(width: 44, height: 44)
            }
            .accessibilityLabel(wording("Refresh plan", "刷新套餐"))
        }
    }
}
