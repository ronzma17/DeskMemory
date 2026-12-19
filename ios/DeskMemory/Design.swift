import SwiftUI
import UIKit

// Match the desktop's "pixel desk" palette in both appearances.
enum Paper {
    static let background = adaptive(0xF6F3EC, 0x15141A)
    static let panel = adaptive(0xFFFFFF, 0x1E1D24)
    static let ink = adaptive(0x1E1530, 0xEDEBF2)
    static let muted = adaptive(0x5E5670, 0xA9A6B4)
    static let line = adaptive(0xDDD6C8, 0x34323D)
    static let edge = adaptive(0x1E1530, 0x5B5769)
    static let shadow = adaptive(0x1E1530, 0x000000)
    static let accent = adaptive(0x3D4FB8, 0x9AA8FF)
    static let error = adaptive(0xB3261E, 0xFF8A80)
    static let success = adaptive(0x13724D, 0x87F5D0)
    static let spectrum = LinearGradient(colors: [Color(uiColor: rgb(0x3D4FB8)),
                                                   Color(uiColor: rgb(0x7B4FD6)),
                                                   Color(uiColor: rgb(0xE8A33D))],
                                          startPoint: .leading, endPoint: .trailing)
    static func rgb(_ value: Int) -> UIColor {
        UIColor(red: CGFloat((value >> 16) & 255) / 255,
                green: CGFloat((value >> 8) & 255) / 255,
                blue: CGFloat(value & 255) / 255, alpha: 1)
    }
    private static func adaptive(_ light: Int, _ dark: Int) -> Color {
        Color(uiColor: UIColor { rgb($0.userInterfaceStyle == .dark ? dark : light) })
    }
}

// Resolve copy from the phone's preferred languages, independently of the computer.
func wording(_ en: String, _ zh: String) -> String {
    Locale.preferredLanguages.first?.hasPrefix("zh") == true ? zh : en
}

struct DeskPaper: View {
    var body: some View {
        Canvas { context, size in
            context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(Paper.background))
            var dots = Path()
            for y in stride(from: CGFloat(8), to: size.height, by: 18) {
                for x in stride(from: CGFloat(8), to: size.width, by: 18) {
                    dots.addEllipse(in: CGRect(x: x, y: y, width: 2, height: 2))
                }
            }
            context.fill(dots, with: .color(Paper.ink.opacity(0.07)))
        }
        .ignoresSafeArea().accessibilityHidden(true)
    }
}

// Same 16 × 16 sprite as deskmemory/brainicon.py. No image interpolation.
struct PixelBrain: View {
    var side: CGFloat = 36
    private static let pixels = [
        "................", "................", "....ooo.ooo.....", "..oohhoohppoo...",
        ".ohhpppsppspso..", "ohppsspppsspppo.", "ohpppppsppppspso", "oppsppppsspppppo",
        "oppspsppppspsppo", "opppepppppeppsso", ".opprpppppprppo.", "..osspppppppsso.",
        "...oossssoossoo.", ".......oosso....", "........oso.....", ".........o......"
    ]
    private static let palette: [Character: Int] = [
        "o": 0x3A1E3C, "p": 0xF28AAA, "h": 0xFFC4D6, "s": 0xCD6088, "e": 0x281428, "r": 0xFF6E82
    ]
    var body: some View {
        Canvas { context, size in
            let unit = size.width / 16
            for (y, row) in Self.pixels.enumerated() {
                for (x, pixel) in row.enumerated() {
                    guard let value = Self.palette[pixel] else { continue }
                    let rect = CGRect(x: CGFloat(x) * unit, y: CGFloat(y) * unit, width: unit, height: unit)
                    context.fill(Path(rect), with: .color(Color(uiColor: Paper.rgb(value))),
                                 style: FillStyle(antialiased: false))
                }
            }
        }
        .frame(width: side, height: side).accessibilityHidden(true)
    }
}

extension View {
    func outlined(_ fill: Color = Paper.panel, depth: CGFloat = 2, radius: CGFloat = 10) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        return self.background(shape.fill(fill))
            .overlay(shape.strokeBorder(Paper.edge, lineWidth: 1.5).allowsHitTesting(false))
            .background(shape.fill(Paper.shadow).offset(x: depth, y: depth))
    }

    func deskPage() -> some View {
        self.background(DeskPaper())
            .toolbarBackground(Paper.background, for: .navigationBar, .tabBar)
            .toolbarBackground(.visible, for: .navigationBar, .tabBar)
            .navigationBarTitleDisplayMode(.inline)
    }
}

struct DeskButton: ButtonStyle {
    var primary = false
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.headline)
            .foregroundStyle(primary ? Paper.background : Paper.ink)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 12).padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: 48)
            .contentShape(Rectangle())
            .outlined(primary ? Paper.ink : Paper.panel, depth: configuration.isPressed ? 0 : 2, radius: 8)
            .offset(x: configuration.isPressed ? 2 : 0, y: configuration.isPressed ? 2 : 0)
            .opacity(enabled ? 1 : 0.52)
    }
}

struct DeskNotice: View {
    let symbol: String
    let title: String
    var message = ""
    var retry: (() -> Void)?
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: symbol).font(.title).foregroundStyle(Paper.muted).accessibilityHidden(true)
            Text(title).font(.headline)
            if !message.isEmpty {
                Text(message).font(.subheadline).foregroundStyle(Paper.muted)
            }
            if let retry {
                Button(wording("Try again", "重试"), action: retry)
                    .font(.headline).frame(minHeight: 44)
            }
        }
        .multilineTextAlignment(.center).padding(20).frame(maxWidth: .infinity)
    }
}

struct SearchField: View {
    @Binding var text: String
    var ai = false
    var actionLabel = wording("Ask AI", "问 AI")
    let submit: () -> Void
    @FocusState private var editing: Bool

    private var prompt: String {
        ai ? wording("Ask about your day", "问问今天发生了什么")
           : wording("Search memories", "搜索记忆")
    }

    var body: some View {
        HStack(spacing: 4) {
            TextField(prompt, text: $text, axis: .vertical)
                .focused($editing).lineLimit(1...4)
                .submitLabel(ai ? .send : .search)
                .onSubmit { send() }
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .accessibilityLabel(prompt)
                .accessibilityIdentifier("search.field")
                .privacySensitive()
            if !text.isEmpty {
                Button { text = ""; editing = true } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(Paper.muted).frame(width: 44, height: 44)
                }
                .accessibilityLabel(wording("Clear", "清空"))
            }
            Button { send() } label: {
                Image(systemName: ai ? "arrow.up" : "magnifyingglass")
                    .font(.headline)
                    .foregroundStyle(Paper.background).frame(width: 44, height: 44)
                    .background(Paper.ink, in: RoundedRectangle(cornerRadius: 6))
            }
            .disabled(ai && text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            .accessibilityLabel(ai ? actionLabel : wording("Search", "搜索"))
            .accessibilityIdentifier("search.submit")
        }
        .padding(.leading, 14).padding(.trailing, 6).padding(.vertical, 6)
        .outlined(depth: 3)
        .overlay {
            if ai {
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(Paper.spectrum, lineWidth: 2).allowsHitTesting(false)
            }
        }
        .onChange(of: text) { old, new in
            // Multiline SwiftUI fields otherwise treat the keyboard's Search/Send key as a newline.
            if new == old + "\n" {
                text = old
                send()
            } else if !ai && new.isEmpty && !old.isEmpty {
                submit()
            }
        }
    }

    private func send() {
        editing = false
        submit()
    }
}

// Three pixel dots echo the paper pattern. Keep their layout fixed and keep
// the label stable for VoiceOver. Stop animating while the app is inactive.
struct SyncActivity: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    let title: String

    var body: some View {
        HStack(spacing: 7) {
            Text(title)
            if reduceMotion || phase != .active {
                Text("…").accessibilityHidden(true)
            } else {
                TimelineView(.periodic(from: .now, by: 0.3)) { time in
                    let step = Int(time.date.timeIntervalSinceReferenceDate / 0.3) % 3
                    HStack(spacing: 3) {
                        ForEach(0..<3, id: \.self) { index in
                            RoundedRectangle(cornerRadius: 1)
                                .frame(width: 5, height: 5)
                                .opacity(index == step ? 1 : 0.32)
                        }
                    }
                }
                .accessibilityHidden(true)
            }
        }
        .foregroundStyle(Paper.accent)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(title)
    }
}
