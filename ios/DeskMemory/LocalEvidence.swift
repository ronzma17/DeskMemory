import Foundation

extension OfflineIndex {
    static func keywords(_ question: String) -> [String] {
        EvidenceQuery(Self.fold(String(question.prefix(512))), now: Date())
            .terms.sorted { $0.count > $1.count }.map { String(decoding: $0, as: UTF8.self) }
    }

    /// Select a bounded set of sources entirely from the already-unlocked
    /// index. Date filters follow the same local calendar as the offline timeline.
    func evidence(for question: String, now: Date = Date()) -> [Record] {
        let query = EvidenceQuery(Self.fold(String(question.prefix(512))), now: now)
        guard query.hasScope || !query.terms.isEmpty else { return [] }
        var ranked: [(index: Int, score: Int)] = []
        for (i, record) in archive.items.enumerated() {
            if Task.isCancelled { return [] }
            guard query.includes(record) else { continue }
            var hits = 0
            var score = 0
            for term in query.terms {
                if let range = text[i].range(of: term) {
                    hits += 1
                    // Prefer title matches, then matches in OCR, clips and chat turns.
                    score += range.lowerBound < record.title.utf8.count ? 5 : 4
                }
            }
            guard query.terms.isEmpty || hits * 2 > query.terms.count else { continue }
            if query.kinds.contains("todo"), record.kind == "todo", record.done == false { score += 1 }
            ranked.append((i, score))
        }
        ranked.sort {
            if $0.score != $1.score { return $0.score > $1.score }
            let a = archive.items[$0.index], b = archive.items[$1.index]
            return a.ts != b.ts ? a.ts > b.ts : $0.index < $1.index
        }

        // Repeated captures of one window must not consume the whole context.
        var seen = Set<Data>()
        var groups = Set<String>()
        var selected: [Record] = [], reserve: [Record] = []
        for candidate in ranked {
            let row = archive.items[candidate.index]
            guard seen.insert(text[candidate.index]).inserted else { continue }
            let group = row.kind == "screen" ? row.kind + "/" + row.app + "/" + row.title : row.kind
            if groups.insert(group).inserted { selected.append(row) }
            else if reserve.count < 5 { reserve.append(row) }
            if selected.count == 5 { break }
        }
        return Array((selected + reserve).prefix(5))
    }
}

private struct EvidenceQuery {
    let terms: [Data]
    let kinds: Set<String>
    let days: [DateInterval]
    let done: Bool?
    var hasScope: Bool { !kinds.isEmpty || !days.isEmpty }

    func includes(_ row: Record) -> Bool {
        if !kinds.isEmpty && !kinds.contains(row.kind) { return false }
        if let done, row.kind == "todo", row.done != done { return false }
        return days.isEmpty || days.contains {
            row.ts >= $0.start.timeIntervalSince1970 && row.ts < $0.end.timeIntervalSince1970
        }
    }

    init(_ question: String, now: Date) {
        // Strip intent words before splitting. English markers need word
        // boundaries so "file" never changes a search for "profile".
        var words = question.replacingOccurrences(of: "to-do", with: "todo")
            .replacingOccurrences(of: "to do list", with: "todo")
        let markers = [
            ("today", "今天 今日 today"), ("yesterday", "昨天 昨日 yesterday"),
            ("file", "文件 档案 文档 下载 檔案 file files document documents download downloads downloaded"),
            ("clip", "剪贴板 剪切板 剪貼簿 剪貼板 复制 複製 拷贝 clipboard clip clips copied copy pasted"),
            ("chat", "聊天 对话 對話 chat chats conversation conversations"),
            ("todo", "待办事项 待辦事項 待办 待辦 任务 任務 tasks task todos todo reminders"),
            ("screen", "截图 截圖 屏幕 螢幕 screenshots screenshot screen"),
            ("web", "浏览记录 瀏覽紀錄 网页 網頁 网站 網站 visited website websites browser"),
            ("open", "未完成 没完成 沒完成 pending incomplete unfinished"),
            ("done", "已完成 完成 completed finished done")
        ]
        var found = Set<String>()
        var english: [String: String] = [:]
        for (kind, labels) in markers {
            for raw in labels.split(separator: " ") {
                let label = String(raw)
                if label.first?.isASCII == true { english[label] = kind }
                else if words.contains(label) {
                    found.insert(kind)
                    words = words.replacingOccurrences(of: label, with: " ")
                }
            }
        }
        for word in "帮我 让我 看看 找到 查询 搜索 最近 刚才 刚刚 什么时候 什么 哪些 哪个 哪里 怎么 多少 几点 关于 有关 里面 内容 记录 名字 开始 有没有 还有 告诉 说了 总结 回顾 一下 做了 做过 哪儿 了吗".split(separator: " ") {
            words = words.replacingOccurrences(of: String(word), with: " ")
        }
        let ignore = Set("i me my we you did do does what where when who how why which any much many was were is are a an the show tell find get about in on into to and for from of by that it last latest recent recently list history name named please summarize have has had discussed say said".split(separator: " ").map(String.init))
        var keywords: [String] = []
        let fillers = Set("我你他它的了呢吗啊么过在有是和与及帮找查下说做叫些")
        for token in words.split(whereSeparator: { (!$0.isLetter && !$0.isNumber) || fillers.contains($0) }) {
            let value = String(token)
            if let marker = english[value] { found.insert(marker) }
            else if !ignore.contains(value), value.count > 1 || value.first?.isASCII == false || value.first?.isNumber == true {
                if !keywords.contains(value) { keywords.append(value) }
            }
        }
        let calendar = Calendar(identifier: .gregorian)
        days = [("today", 0), ("yesterday", -1)].compactMap { label, delta -> DateInterval? in
            guard found.contains(label), let date = calendar.date(byAdding: .day, value: delta, to: now)
            else { return nil }
            return calendar.dateInterval(of: .day, for: date)
        }
        kinds = found.intersection(["screen", "file", "web", "todo", "chat", "clip"])
        if found.contains("file") || found.contains("web") {
            keywords.removeAll { ["open", "opened", "打开", "打開"].contains($0) }
        }
        if !days.isEmpty && kinds.isEmpty && keywords.count == 1 &&
            ["work", "worked", "工作"].contains(keywords[0]) {
            keywords.removeAll()
        }
        if found.contains("todo") && keywords.contains("open") {
            found.insert("open")
            keywords.removeAll { $0 == "open" }
        }
        done = found.contains("open") ? false : (found.contains("done") ? true : nil)
        terms = keywords.prefix(8).map { Data($0.utf8) }
    }
}
