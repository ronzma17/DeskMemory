import Foundation

/// A chat can follow the desktop's starting level (nil), explicitly choose
/// automatic difficulty, or stay pinned to one level.
enum AskMode: Equatable {
    case automatic
    case fixed(AskLevel)

    var title: String {
        switch self {
        case .automatic: return wording("Auto", "自动")
        case .fixed(let level): return level.title
        }
    }

    static func starting(desktop: String?, models: [String]) -> AskMode {
        guard let desktop, models.contains(desktop), let level = AskLevel.containing(desktop) else {
            return .automatic
        }
        return .fixed(level)
    }

    // Align with the relay's search, summary and analysis defaults. Never
    // inspect file contents, other conversations or clipboard text for routing.
    func levels(question: String, fileCount: Int, fallback: String?, models: [String]) -> [AskLevel] {
        if case .fixed(let level) = self { return [level] }
        let text = question.lowercased()
        let analysis = ["分析", "比较", "比較", "对比", "對比", "推理", "综合评估", "綜合評估", "深入",
                        "compare", "contrast", "analyze", "analyse", "analysis", "step by step", "debug"]
        let summaries = ["总结", "總結", "小结", "小結", "概括", "摘要", "整理", "周报", "週報", "草稿",
                         "撰写", "撰寫", "summar", "recap", "report", "draft", "rewrite"]
        let lookup = ["查找", "查询", "查詢", "找", "搜", "哪里", "哪裡", "在哪", "find", "search", "where", "look up"]
        let target: AskLevel
        if analysis.contains(where: { text.contains($0) }) {
            target = .complex
        } else if fileCount > 1 || summaries.contains(where: { text.contains($0) }) {
            target = .medium
        } else if lookup.contains(where: { text.contains($0) }) {
            target = .light
        } else {
            target = AskLevel.initial(fallback: fallback, models: models) ?? .light
        }
        let order: [AskLevel]
        switch target {
        case .light: order = [.light, .medium, .complex]
        case .medium: order = [.medium, .light, .complex]
        case .complex: order = [.complex, .medium, .light]
        }
        return order.filter { !$0.available(in: models).isEmpty }
    }
}

extension AskLevel {
    static func initial(fallback: String?, models: [String]) -> AskLevel? {
        if let fallback, models.contains(fallback), let level = containing(fallback) { return level }
        return allCases.first { !$0.available(in: models).isEmpty }
    }

    /// Resolve locally once per submission, without sending drafts to a router.
    /// Never pass global Auto to the relay: it could move the question to a different level.
    func resolve(models: [String], manual: Set<String>, choice: String,
                 question: String, attachments: [ChatAttachment]) -> String? {
        let eligible = available(in: models)
        if choice != "auto" { return eligible.contains(choice) ? choice : nil }
        let automatic = eligible.filter { !manual.contains($0) }
        guard !automatic.isEmpty else { return nil }
        if automatic.count == 1 { return automatic.first }
        let gemini = automatic.first { $0.hasPrefix("gemini-") }
        let claude = automatic.first { $0.hasPrefix("claude-") }
        if !attachments.isEmpty { return gemini ?? automatic.first }
        let text = question.lowercased()
        let preferClaude: Bool
        switch self {
        case .light:
            let bulk = ["全部", "所有", "批量", "汇总", "彙總", "总结", "總結", "整理", "summary",
                        "summarize", "summarise", "recap", "list all", "all the", "all my"]
            preferClaude = text.count < 200 && !bulk.contains(where: { text.contains($0) })
        case .medium:
            let writing = ["起草", "撰写", "撰寫", "润色", "潤色", "改写", "改寫", "代码", "程式碼",
                           "draft", "rewrite", "polish", "write", "code"]
            preferClaude = writing.contains(where: { text.contains($0) })
        case .complex:
            let reasoning = ["推理", "论证", "論證", "证明", "證明", "调试", "偵錯", "逐步",
                             "step by step", "reasoning", "prove", "debug"]
            preferClaude = reasoning.contains(where: { text.contains($0) })
        }
        return (preferClaude ? claude : gemini) ?? automatic.first
    }
}

extension ChatCloud {
    var manualModels: Set<String> {
        let details = me["all_models"] as? [String: ChatRelay.JSON] ?? [:]
        return Set(models.filter { id in
            (details[id]?["manual"] as? Bool) ?? (id == "claude-sonnet-5-5" || id == "claude-opus-5-5")
        })
    }

    func startingMode(desktop: String?) -> AskMode {
        AskMode.starting(desktop: desktopDefault(desktop), models: models)
    }

    struct Selection: Equatable {
        let id: String
        let explicitConfirmation: Bool
    }

    func selectModel(mode: AskMode, question: String, attachments: [ChatAttachment],
                     preferences: AskPreferences) -> Selection? {
        guard signedIn else { return nil }
        let levels = mode.levels(question: question, fileCount: attachments.count,
                                 fallback: me["auto_model"] as? String, models: models)
        let manual = manualModels
        for level in levels {
            let choice = preferences.choice(for: level, account: email, models: models)
            if let id = level.resolve(models: models, manual: manual, choice: choice,
                                      question: question, attachments: attachments) {
                return Selection(id: id, explicitConfirmation: false)
            }
            // A Gift account may only have a manually selectable Sonnet at
            // Medium. Offer the named choice before sending; global Auto skips it.
            let available = level.available(in: models)
            if case .fixed = mode, available.count == 1, let id = available.first, manual.contains(id) {
                return Selection(id: id, explicitConfirmation: true)
            }
        }
        return nil
    }
}
