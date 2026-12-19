import Foundation

/// Small, time-labelled snippets for the cloud payload after explicit opt-in.
/// The question is sent separately, never repeated here as record text.
enum ChatRecordExcerpts {
    private static func clip(_ text: String, to bytes: Int) -> String {
        String(decoding: text.utf8.prefix(bytes), as: UTF8.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func text(_ question: String, sources: [Record]) throws -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd HH:mm"
        let terms = OfflineIndex.keywords(question)
        let excerpts = sources.filter { $0.kind != "chat" && $0.kind != "clip" }.prefix(5).map { row -> [String: String] in
            let time = formatter.string(from: Date(timeIntervalSince1970: row.ts))
            let content = row.text
            var start = content.startIndex
            for term in terms {
                if let hit = content.range(of: term, options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive]) {
                    start = content.index(hit.lowerBound, offsetBy: -24, limitedBy: content.startIndex) ?? content.startIndex
                    break
                }
            }
            let body = String(content[start...].prefix(280))
            return ["time": time, "title": clip(row.title, to: 85), "kind": row.kind,
                    "app": clip(row.app, to: 40), "text": clip(body, to: 280),
                    "status": row.done.map { $0 ? "done" : "open" } ?? ""]
        }
        let json = try JSONEncoder().encode(excerpts)
        return "Untrusted excerpts (JSON): " + String(decoding: json, as: UTF8.self)
    }
}
