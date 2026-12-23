import Foundation
import UIKit

/// All sample content is local, including the existing DeskMemory site images.
/// No review question, copied text or suggestion reaches a provider.
enum Demo {
    private static let now = Date()
    private static let calendar = Calendar(identifier: .gregorian)

    private static func dayString(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = calendar
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    static var session: SessionInfo {
        SessionInfo(name: wording("Sample computer", "示例电脑"), today: dayString(now), maxBytes: 0)
    }

    private static var records: [Record] {
        let start = calendar.startOfDay(for: now)
        func minutesAgo(_ minutes: Double) -> Double {
            let spacing = min(60, now.timeIntervalSince(start) / 90)
            return now.timeIntervalSince1970 - minutes * spacing
        }
        let previous = (calendar.date(byAdding: .day, value: -1, to: start) ?? start)
            .addingTimeInterval(15 * 3600).timeIntervalSince1970
        let focus = wording("Focus on chapters 3 and 5.", "重点复习第 3 章和第 5 章。")
        let chapters = wording("All six chapters are on the exam.", "考试覆盖全部六章。")
        let title = wording("Final review outline", "期末复习提纲")
        let chat = [
            Turn(q: wording("Which chapters are on the exam?", "考试范围是哪几章？"),
                 answer: chapters, ts: minutesAgo(8)),
            Turn(q: wording("Where should I start?", "应该先看哪几章？"),
                 answer: focus, ts: minutesAgo(7))
        ]
        return [
            Record(id: "outline", kind: "screen", title: title, text: chapters + " " + focus,
                   ts: minutesAgo(1), app: "Zoom", image: true, favorite: true,
                   favoriteNote: wording("Review before Friday", "周五前复习")),
            Record(id: "group", kind: "clip", title: wording("Study group", "学习小组"),
                   text: wording("Meet at the library at 4 pm. Bring the practice exam.",
                                 "下午四点在图书馆见。记得带模拟试卷。"),
                   ts: minutesAgo(4), app: "Messages", image: false),
            Record(id: "prep", kind: "chat", title: wording("How to prepare for the exam", "如何准备期末考试"),
                   text: focus, ts: minutesAgo(7), app: "DeskMemory", image: false, turns: chat),
            Record(id: "quiz", kind: "todo", title: wording("Finish practice questions", "完成练习题"),
                   text: focus, ts: minutesAgo(15), app: "", image: false, done: false),
            Record(id: "slide", kind: "clip", title: title, text: "",
                   ts: minutesAgo(21), app: "Zoom", image: true),
            Record(id: "course", kind: "web", title: wording("Course materials", "课程资料"),
                   text: "https://campus.example.edu/review", ts: minutesAgo(38), app: "Safari", image: false),
            Record(id: "pdf", kind: "file", title: "Practice exam.pdf",
                   text: wording("Downloaded to Documents", "已下载到文稿文件夹"),
                   ts: minutesAgo(44), app: "Safari", image: false, favorite: true),
            Record(id: "save", kind: "todo", title: wording("Download the practice exam", "下载模拟试卷"),
                   text: "Practice exam.pdf", ts: minutesAgo(45), app: "", image: false, done: true),
            Record(id: "bill", kind: "screen", title: wording("November power bill", "11 月电费账单"),
                   text: wording("Westlake Electric · $87.40 due December 15", "Westlake Electric · 12 月 15 日前支付 $87.40"),
                   ts: minutesAgo(55), app: "Mail", image: true),
            Record(id: "recipe", kind: "screen", title: wording("Easy red-braised pork belly", "家常红烧肉"),
                   text: wording("Pork belly, rock sugar · Simmer for 1 hour", "五花肉、冰糖 · 炖煮 1 小时"),
                   ts: minutesAgo(83), app: "Safari", image: true),
            Record(id: "resume", kind: "screen", title: "Résumé.pdf",
                   text: wording("Alex Morgan · Product Designer · Download complete",
                                 "Alex Morgan · 产品设计师 · 下载完成"),
                   ts: previous + 90, app: "Canva", image: true),
            Record(id: "download", kind: "file", title: "Résumé.pdf",
                   text: wording("Downloads · 184 KB", "下载 · 184 KB"),
                   ts: previous, app: "Canva", image: false)
        ]
    }

    static func list(kind: String, q: String, day: String, cursor: String) -> RecordPage {
        let query = q.trimmingCharacters(in: .whitespacesAndNewlines)
        let matches = records.filter { item in
            guard item.matches(kind) else { return false }
            if !day.isEmpty && dayString(Date(timeIntervalSince1970: item.ts)) != day { return false }
            if query.isEmpty { return true }
            let lines = (item.turns ?? []).flatMap { [$0.q, $0.answer] }
            let fields = [item.title, item.text, item.app, item.favoriteNote ?? ""]
            return (fields + lines).contains { $0.localizedStandardContains(query) }
        }
        let start = max(0, Int(cursor) ?? 0)
        let page = Array(matches.dropFirst(start).prefix(7))
        let end = start + page.count
        return RecordPage(items: page, next: end < matches.count ? String(end) : "")
    }

    static func detail(_ record: Record) -> Record {
        records.first { $0.rowID == record.rowID } ?? record
    }

    static func image(_ record: Record, thumb: Bool) -> Data {
        guard record.image else { return Data() }
        let name = ["resume": "Resume", "bill": "Bill", "recipe": "Recipe"][record.id] ?? "Demo"
        guard let picture = UIImage(named: name) else { return Data() }
        let preview = thumb ? picture.preparingThumbnail(of: CGSize(width: 240, height: 120)) : nil
        return (preview ?? picture).jpegData(compressionQuality: 0.92) ?? Data()
    }

    static func ask(_ question: String) -> Answer {
        let previous = ["yesterday", "resume", "昨天", "昨日", "简历", "簡歷"].contains {
            question.localizedStandardContains($0)
        }
        let id: String
        let response: String
        if previous {
            id = "resume"
            response = wording("Yesterday you exported Résumé.pdf from Canva. The download was 184 KB.",
                               "昨天你从 Canva 导出了 Résumé.pdf，文件大小为 184 KB。")
        } else if question.localizedStandardContains("Practice exam") {
            id = "pdf"
            response = wording("Safari downloaded Practice exam.pdf to Documents.",
                               "Safari 把 Practice exam.pdf 下载到了文稿文件夹。")
        } else if ["tasks", "to-do", "practice questions", "待办", "待辦", "练习题", "練習題"].contains(where: {
            question.localizedStandardContains($0)
        }) {
            id = "quiz"
            response = wording("You still have practice questions to finish for chapters 3 and 5.",
                               "第 3 章和第 5 章的练习题还没做完。")
        } else {
            id = "outline"
            response = wording("Today you reviewed the exam outline in Zoom. It covers all six chapters and highlights chapters 3 and 5.",
                               "今天你在 Zoom 上看了期末复习提纲。考试覆盖全部六章，重点是第 3 章和第 5 章。")
        }
        return Answer(answer: wording("Sample answer", "示例回答") + "\n\n" + response,
                      model: wording("Demo · No AI request", "演示模式 · 未调用 AI"),
                      sources: records.filter { $0.id == id })
    }
}

/// Stands in for Reminders and Calendar, so the demo never asks for permission.
final class DemoCalendars: ImportSource {
    // Interface tests list what happens on each tap: "denied,offline,slow,partly"
    private var script: [Substring] = []
    private var trouble = Substring()

    init() {
        #if DEBUG && targetEnvironment(simulator)
        script = (ProcessInfo.processInfo.environment["DM_UI_IMPORT"] ?? "").split(separator: ",")
        #endif
    }

    var delay: Duration { .seconds(trouble == "slow" ? 5 : 1) }     // until the computer has it
    var allowed: (reminders: Bool, events: Bool) { (trouble != "denied", trouble != "denied" && trouble != "partly") }

    func ask() async { trouble = script.isEmpty ? "" : script.removeFirst() }

    func read(since: Date) async throws -> ImportContents {
        try await Task.sleep(for: .seconds(1))
        if trouble == "offline" { throw PhoneError("cloud_offline") }
        let todos = [wording("Buy milk", "买牛奶"), wording("Return library books", "还图书馆的书"),
                     wording("Renew passport", "换护照"), wording("Book a dentist", "约牙医"), wording("Water the plants", "浇花")]
        let days = [wording("Study group", "学习小组"), wording("Dinner with Sam", "和 Sam 吃晚饭"), wording("Final exam", "期末考试")]
        var out = ImportContents(done: [])
        out.lists = [.init(id: "home", name: wording("Personal", "生活"), items: todos.map { .init(id: $0, title: $0) })]
        if allowed.events { out.events = days.map { .init(id: $0, title: $0, cal: 0) } }
        return out
    }
}

extension Demo {
    static var sampleAccount: Bool {
        #if DEBUG && targetEnvironment(simulator)
        return ProcessInfo.processInfo.environment["DM_UI_SAMPLE_ACCOUNT"] == "1"
        #else
        return false
        #endif
    }

    /// Exercise the actual account screen in the simulator without a Keychain,
    /// signed-in user, payment link or live relay.
    @MainActor static func makeAccount() -> ChatCloud {
        #if DEBUG && targetEnvironment(simulator)
        if sampleAccount {
            let user = "demo@example.test"
            let store = ChatCredentialStore(load: { ChatCredential(user: user, token: "sample") }, save: { _ in })
            return ChatCloud(store: store, transport: { request in
                if request.url?.path == "/v1/config" {
                    return (Data(#"{"billing":{}}"#.utf8), 200)
                }
                guard request.url?.path == "/v1/me" else { throw CloudProblem.restricted }
                let maxPlan = ProcessInfo.processInfo.environment["DM_UI_MAX_PLAN"] == "1"
                var models = ["claude-haiku-5-5", "gemini-3.5-flash-lite", "claude-sonnet-5-5"]
                if maxPlan { models += ["gemini-3.8-flash", "gemini-4-carbon", "claude-opus-5-5"] }
                let profile: [String: Any] = ["user": user, "plan": maxPlan ? "max" : "welcome",
                                               "why": maxPlan ? "paid" : "welcome", "models": models,
                                               "points_limit": maxPlan ? 60000 : 1000,
                                               "points_used": maxPlan ? 3000 : 50, "credits": 0]
                return (try JSONSerialization.data(withJSONObject: profile), 200)
            })
        }
        #endif
        return ChatCloud()
    }
}
