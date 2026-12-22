import Foundation
import Observation
import SwiftUI

enum AppLanguage: String, CaseIterable {
    case system
    case english = "en"
    case simplified = "zh-Hans"
    case traditional = "zh-Hant"

    static let defaultsKey = "DeskMemory.language"

    static func preferred(_ identifiers: [String]) -> Self {
        for identifier in identifiers {
            let parts = identifier.lowercased().split(whereSeparator: { $0 == "-" || $0 == "_" })
            switch parts.first {
            case "en": return .english
            case "zh":
                if parts.contains("hans") { return .simplified }
                if parts.contains("hant") || parts.contains("tw") || parts.contains("hk") || parts.contains("mo") {
                    return .traditional
                }
                return .simplified
            default: continue
            }
        }
        return .english
    }

    static var current: Self { LanguagePreference.shared.selection.resolved }

    private var resolved: Self {
        self == .system ? Self.preferred(Locale.preferredLanguages) : self
    }

    var locale: Locale {
        self == .system ? .autoupdatingCurrent : Locale(identifier: rawValue)
    }

    var speechIdentifier: String {
        switch resolved {
        case .simplified: return "zh-CN"
        case .traditional: return "zh-TW"
        default: return "en-US"
        }
    }

    func text(_ english: String, _ chinese: String) -> String {
        switch resolved {
        case .traditional: return chinese.applyingTransform(StringTransform("Hans-Hant"), reverse: false) ?? chinese
        case .simplified: return chinese
        default: return english
        }
    }

    // Allow regional wording when character conversion alone changes the meaning.
    func text(_ english: String, _ chinese: String, traditional: String) -> String {
        resolved == .traditional ? traditional : text(english, chinese)
    }

    var label: String {
        switch self {
        case .system: return wording("Follow System", "跟随系统")
        case .english: return "English"
        case .simplified: return "简体中文"
        case .traditional: return "繁體中文"
        }
    }
}

// SwiftUI tracks any view that calls wording(), including labels inside the tab bar.
// UserDefaults also supports synchronized reads from background import/error handlers.
final class LanguagePreference: Observable {
    static let shared = LanguagePreference(defaults: .standard)

    private let registrar = ObservationRegistrar()
    private let defaults: UserDefaults

    init(defaults: UserDefaults) { self.defaults = defaults }

    var selection: AppLanguage {
        get {
            registrar.access(self, keyPath: \.selection)
            return defaults.string(forKey: AppLanguage.defaultsKey).flatMap(AppLanguage.init(rawValue:)) ?? .system
        }
        set {
            guard selection != newValue else { return }
            registrar.withMutation(of: self, keyPath: \.selection) {
                defaults.set(newValue.rawValue, forKey: AppLanguage.defaultsKey)
            }
        }
    }
}

struct LanguagePicker: View {
    @Bindable private var preference = LanguagePreference.shared

    var body: some View {
        Picker(selection: $preference.selection) {
            ForEach(AppLanguage.allCases, id: \.self) { language in
                Text(language.label).tag(language)
            }
        } label: {
            Label(wording("Language", "语言"), systemImage: "globe")
        }
        .pickerStyle(.menu)
        .accessibilityIdentifier("settings.language")
    }
}
