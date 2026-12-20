import CryptoKit
import Foundation
import Observation

enum AskLevel: String, CaseIterable {
    case light, medium, complex

    var title: String {
        switch self {
        case .light: return wording("Light", "轻量")
        case .medium: return wording("Medium", "中等")
        case .complex: return wording("Complex", "复杂")
        }
    }

    // Same groups as modelLevels on desktop. The account supplies the order
    // and entitlements. Older servers may advertise Carbon under its old ID.
    static func containing(_ id: String) -> AskLevel? {
        switch id {
        case "claude-haiku-5-5", "gemini-3.5-flash-lite": return .light
        case "gemini-3.8-flash", "claude-sonnet-5-5": return .medium
        case "gemini-4-carbon", "gemini-4-argon", "claude-opus-5-5": return .complex
        default: return nil
        }
    }

    func available(in models: [String]) -> [String] {
        let hasCarbon = models.contains("gemini-4-carbon")
        var seen = Set<String>()
        return models.filter { id in
            Self.containing(id) == self && !(hasCarbon && id == "gemini-4-argon") && seen.insert(id).inserted
        }
    }
}

@MainActor @Observable
final class AskPreferences {
    static let shared = AskPreferences()
    private static let key = "DeskMemory.ask.levels.v1"
    private let defaults: UserDefaults
    private var choices: [String: String]

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        choices = defaults.dictionary(forKey: Self.key) as? [String: String] ?? [:]
    }

    private func slot(_ level: AskLevel, account: String) -> String? {
        let user = account.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !user.isEmpty else { return nil }
        let digest = SHA256.hash(data: Data(user.utf8)).map { String(format: "%02x", $0) }.joined()
        return digest + "." + level.rawValue
    }

    func choice(for level: AskLevel, account: String, models: [String]) -> String {
        guard let slot = slot(level, account: account), let id = choices[slot],
              level.available(in: models).contains(id) else { return "auto" }
        return id
    }

    func set(_ id: String, for level: AskLevel, account: String, models: [String]) {
        guard let slot = slot(level, account: account),
              id == "auto" || level.available(in: models).contains(id) else { return }
        let value: String? = id == "auto" ? nil : id
        guard choices[slot] != value else { return }
        choices[slot] = value
        defaults.set(choices, forKey: Self.key)
    }
}
