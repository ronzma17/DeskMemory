import Observation
import SwiftUI

/// Only the preference survives a restart. Approval to send excerpts never does.
@MainActor @Observable
final class MemorySharing {
    static let shared = MemorySharing(defaults: .standard)
    static let key = "ask.includeRecords"

    struct Choice: Equatable {
        let enabled: Bool
        // Even toggling off and back on invalidates a previous disclosure.
        private let revision = UUID()
        init(enabled: Bool) { self.enabled = enabled }
    }

    private let defaults: UserDefaults
    private(set) var choice: Choice

    init(defaults: UserDefaults) {
        self.defaults = defaults
        choice = Choice(enabled: defaults.object(forKey: Self.key) as? Bool ?? true)
    }

    var enabled: Bool {
        get { choice.enabled }
        set {
            guard choice.enabled != newValue else { return }
            defaults.set(newValue, forKey: Self.key)
            choice = Choice(enabled: newValue)
        }
    }
}

struct MemorySharingRow: View {
    var body: some View {
        @Bindable var sharing = MemorySharing.shared
        Section {
            Toggle(isOn: $sharing.enabled) {
                Label(wording("Include matching memories", "附带相关记忆"), systemImage: "books.vertical")
            }
            .accessibilityIdentifier("settings.includeRecords")
        } header: {
            Text(wording("Ask AI", "问 AI"))
        } footer: {
            Text(wording("Each question can share up to five matching text excerpts with cloud AI. Clipboard history and other chats are excluded.",
                         "提问时，最多向云端 AI 发送 5 条相关文字节选，不含剪贴板和其他聊天。"))
        }
    }
}
