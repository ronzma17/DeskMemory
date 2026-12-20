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

    // Keep the desktop .tier colors in both appearances. Each badge is static
    // so the chat and Settings never need an animation timer.
    struct Palette {
        let text: Int
        let start: Int
        var middle: Int? = nil
        var position: CGFloat = 0.5
        var end: Int? = nil
        var border: Int? = nil
    }

    var palette: Palette {
        switch self {
        case .free: return Palette(text: 0xFFFFFF, start: 0x111111)
        case .gift: return Palette(text: 0x104C3B, start: 0xBDF4E1, border: 0x319B81)
        case .pro: return Palette(text: 0xFFFFFF, start: 0xF28AAA, middle: 0xB57BFF, position: 0.45, end: 0x5AA9FF)
        case .max: return Palette(text: 0xF5C451, start: 0x1E1530, middle: 0x4A3A7A, position: 0.55,
                                  end: 0x1E1530, border: 0xF5C451)
        }
    }
}

struct PlanBadge: View {
    let tier: AskTier
    var stale = false
    @Environment(\.colorSchemeContrast) private var contrast

    private func color(_ hex: Int) -> Color { Color(uiColor: Paper.rgb(hex)) }

    var body: some View {
        let palette = tier.palette
        let shape = RoundedRectangle(cornerRadius: 5, style: .continuous)
        HStack(spacing: 3) {
            if stale { Image(systemName: "clock").imageScale(.small) }
            Text(verbatim: tier.rawValue.uppercased()).tracking(0.5)
        }
        .font(.caption2.weight(.heavy))
        .foregroundStyle(color(tier == .pro && contrast == .increased ? 0x201934 : palette.text))
        .shadow(color: tier == .pro ? .black.opacity(0.26) : .clear, radius: 0.5, y: 1)
        .padding(.horizontal, 7).padding(.vertical, 4)
        .background {
            if let middle = palette.middle, let end = palette.end {
                shape.fill(LinearGradient(stops: [
                    .init(color: color(palette.start), location: 0),
                    .init(color: color(middle), location: palette.position),
                    .init(color: color(end), location: 1)
                ], startPoint: UnitPoint(x: 0, y: 0.28), endPoint: UnitPoint(x: 1, y: 0.72)))
            } else {
                shape.fill(color(palette.start))
            }
        }
        .overlay {
            if let border = palette.border {
                shape.strokeBorder(color(border).opacity(tier == .max ? 0.55 : 1), lineWidth: 1)
            }
        }
        .fixedSize()
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(stale ? wording("Last known plan", "上次更新的套餐") : wording("Plan", "当前套餐"))
        .accessibilityValue(tier.rawValue)
    }
}

struct AskPlanBadge: View {
    @EnvironmentObject private var cloud: ChatCloud
    let demo: Bool

    @ViewBuilder var body: some View {
        if let tier = AskTier(signedIn: !demo && cloud.signedIn, plan: cloud.me["plan"] as? String) {
            let stale = !demo && cloud.signedIn && cloud.issue != nil
            PlanBadge(tier: tier, stale: stale)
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
