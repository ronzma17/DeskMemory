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

    static let session = SessionInfo(
        name: wording("Sample computer", "示例电脑"), ai: true, today: dayString(now),
        maxBytes: 0, expires: now.addingTimeInterval(86_400).timeIntervalSince1970,
        tzOffset: TimeZone.current.secondsFromGMT(for: now)
    )

    private static let records: [Record] = {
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
                   ts: minutesAgo(1), app: "Zoom", image: true),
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
                   ts: minutesAgo(44), app: "Safari", image: false),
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
    }()

    static func list(kind: String, q: String, day: String, cursor: String) -> RecordPage {
        let category = kind == "timeline" ? "screen" : kind
        let query = q.trimmingCharacters(in: .whitespacesAndNewlines)
        let matches = records.filter { item in
            guard kind == "all" || item.kind == category else { return false }
            if !day.isEmpty && dayString(Date(timeIntervalSince1970: item.ts)) != day { return false }
            if query.isEmpty { return true }
            let lines = (item.turns ?? []).flatMap { [$0.q, $0.answer] }
            return ([item.title, item.text, item.app] + lines).contains { $0.localizedStandardContains(query) }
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
        let previous = ["yesterday", "resume", "昨天", "昨日", "简历"].contains {
            question.localizedStandardContains($0)
        }
        let response = previous
            ? wording("Yesterday you exported Résumé.pdf from Canva. The download was 184 KB.",
                      "昨天你从 Canva 导出了 Résumé.pdf，文件大小为 184 KB。")
            : wording("Today you reviewed the exam outline in Zoom. It covers all six chapters and highlights chapters 3 and 5.",
                      "今天你在 Zoom 上看了期末复习提纲。考试覆盖全部六章，重点是第 3 章和第 5 章。")
        let id = previous ? "resume" : "outline"
        return Answer(answer: wording("Sample answer", "示例回答") + "\n\n" + response,
                      model: wording("Demo · No AI request", "演示模式 · 未调用 AI"),
                      points: 0, sources: records.filter { $0.id == id })
    }
}
