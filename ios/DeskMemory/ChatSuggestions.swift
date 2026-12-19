import Foundation

/// Local ranking for the empty composer. No OCR, clipboard, attachment,
/// answer, URL or raw user-authored text is ever interpolated into a chip.
enum ChatSuggestions {
    static func today(language: AppLanguage = .current) -> String {
        language.text("What did I work on today?", "我今天做了什么？")
    }

    // A small public vocabulary intentionally trades recall for privacy. Match
    // the indexed spelling (including Chinese script) even when UI language
    // changes. The surrounding question is localized separately.
    private static let topics = """
        invoice invoices receipt receipts estimate quotation quote pricing shipment freight booking delivery
        proposal contract agreement budget presentation slides report review feedback deadline agenda
        timeline roadmap milestone release deployment build design layout prototype mockup dashboard
        meeting workshop interview research project assignment syllabus exam homework lecture
        outline quarterly weekly monthly final practice draft summary test training documentation template schedule worksheet
        schema diagram specification tutorial manual spreadsheet
        internship portfolio application reservation itinerary flight hotel
        表格 模板 演示 简报 簡報 讲义 講義 教程 方案 清单 清單 日程 周报 週報 报表 報表 计划 計劃
        发票 發票 收据 收據 报价 報價 价格 價格 货运 貨運 订舱 訂艙 物流 运费 運費
        提案 合同 协议 協議 预算 預算 报告 反馈 反饋 截止日期 议程 議程
        进度 進度 发布 發布 部署 测试 測試 设计 設計 布局 佈局 原型 会议 會議 纪要 紀要
        面试 面試 研究 项目 項目 作业 作業 课程 課程 期末 考试 考試 复习 復習 提纲 提綱
        实习 實習 作品集 申请 申請 行程 航班 酒店
        Swift Python JavaScript TypeScript React GitHub Xcode Figma Canva Zoom Excel PowerPoint
        Keynote Notion Teams Slack Word Blender AutoCAD Photoshop Illustrator VSCode
        ChatGPT DeskMemory Claude Gemini GoFreight Git Chrome Safari Outlook Gmail PowerBI Docker
        """.split(whereSeparator: { $0.isWhitespace }).map(String.init)

    private static let labels = Dictionary(uniqueKeysWithValues: Set(topics).map { ($0.lowercased(), $0) })
    private static let pattern: NSRegularExpression = {
        let latin = topics.filter { $0.first?.isASCII == true }.joined(separator: "|")
        let han = topics.filter { $0.first?.isASCII == false }.joined(separator: "|")
        return try! NSRegularExpression(pattern: "(?<![a-z0-9])(?:\(latin))(?![a-z0-9])|\(han)",
                                        options: .caseInsensitive)
    }()
    private static let sensitive = try! NSRegularExpression(
        pattern: #"@|https?://|\d{6}|password|secret|token|api[ _-]?key|passcode|private|confidential|passport|medical|bank|verification|\b(ssn|otp|pin)\b|密码|密碼|密钥|金鑰|验证码|驗證碼|私密|机密|機密|银行|銀行|病历|病歷|护照|護照"#,
        options: .caseInsensitive)

    private static func matches(_ input: String) -> [String] {
        guard input.utf8.count <= 512 else { return [] }
        let range = NSRange(input.startIndex..., in: input)
        guard sensitive.firstMatch(in: input, range: range) == nil else { return [] }
        let text = input as NSString
        let words = pattern.matches(in: input, range: range).prefix(6)
        var subjects: [String] = []
        for (i, word) in words.enumerated() {
            guard let first = labels[text.substring(with: word.range).lowercased()] else { continue }
            // Keep adjacent familiar terms together, e.g. "quarterly report".
            // A path separator, number or unknown word always breaks a phrase.
            var phrase = first
            var end = NSMaxRange(word.range)
            for next in words.dropFirst(i + 1).prefix(2) {
                let gap = text.substring(with: NSRange(location: end, length: next.range.location - end))
                guard gap.isEmpty || gap == " ",
                      let label = labels[text.substring(with: next.range).lowercased()] else { break }
                phrase += gap + label
                end = NSMaxRange(next.range)
            }
            if phrase != first { subjects.append(phrase) }
            subjects.append(first)
        }
        return subjects
    }

    private struct Candidate {
        let kind: String
        let topic: String
        let score: Int
        let timestamp: Double

        func question(_ language: AppLanguage) -> String {
            let template: String
            switch kind {
            case "todo":
                template = language.text("Which tasks about “%” are pending?", "哪些「%」待办未完成？")
            case "file":
                template = language.text("Where is my latest “%” file?", "最近的「%」文件有哪些？")
            case "web":
                template = language.text("Which websites about “%” did I open?", "最近打开了哪些「%」网页？")
            default:
                template = language.text("When was “%” last on my screen?", "最近哪些截图有「%」？")
            }
            return template.replacingOccurrences(of: "%", with: topic)
        }
    }

    static func questions(records: [Record], threads: [ChatThread],
                          language: AppLanguage = .current, now: Date = Date()) -> [String] {
        var result = [today(language: language)]
        let time = now.timeIntervalSince1970
        let day: Double = 86_400
        var asked = [String: Int]()
        // Count each subject at most once per user turn, including local
        // follow-ups. Don't surface old questions with no matching record.
        for thread in threads.prefix(32) {
            if Task.isCancelled { return result }
            for turn in thread.turns.suffix(6) where time - turn.ts <= 90 * day {
                for topic in Set(matches(turn.q)) { asked[topic, default: 0] += 1 }
            }
        }

        // Exported rows are newest first. Collapse repeated captures of the
        // same window so a long-running app can't crowd out the user's files.
        var remaining = ["screen": 144, "file": 96, "todo": 64, "web": 64]
        var seen = Set<String>()
        var frequency = [String: Int]()
        var candidates = [Candidate]()
        for row in records.prefix(3000) {
            if Task.isCancelled { return result }
            let age = time - row.ts
            guard let limit = remaining[row.kind], limit > 0, age >= -300, age <= 30 * day,
                  row.kind != "todo" || row.done == false else { continue }
            let source = row.title + (row.kind == "screen" ? "\n" + row.app : "")
            guard source.utf8.count <= 512, seen.insert(row.kind + "/" + source).inserted else { continue }
            remaining[row.kind] = limit - 1
            let subjects = matches(source)
            guard !subjects.isEmpty else { continue }
            for topic in Set(subjects) { frequency[topic, default: 0] += 1 }
            // The first title subject beats the application or extension
            // unless the user's question history points to a different one.
            func frequencyBonus(_ subject: String) -> Int {
                let count = asked[subject, default: 0]
                return count >= 2 ? min(count, 4) * 5 : 0
            }
            guard let topic = subjects.max(by: { frequencyBonus($0) < frequencyBonus($1) }) else { continue }
            let freshness = age <= day ? 6 : age <= 7 * day ? 3 : 0
            let interest = frequencyBonus(topic)
            let relevance = (row.favorite == true ? 4 : 0) + (row.kind == "todo" ? 3 : 0)
            candidates.append(Candidate(kind: row.kind, topic: topic, score: freshness + interest + relevance,
                                        timestamp: row.ts))
        }

        var chosen = [Candidate]()
        for _ in 0..<2 {
            func rank(_ item: Candidate) -> Int {
                let variety = chosen.first?.kind == item.kind ? 0 : 3
                return item.score + min(frequency[item.topic, default: 0], 4) * 2 + variety
            }
            let next = candidates.filter { $0.topic != chosen.first?.topic }.max { a, b in
                let left = rank(a), right = rank(b)
                return left == right ? a.timestamp < b.timestamp : left < right
            }
            guard let next else { break }
            chosen.append(next)
            result.append(next.question(language))
        }
        return result
    }
}
