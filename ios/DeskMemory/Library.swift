import SwiftUI
import UniformTypeIdentifiers

private enum Category: String, CaseIterable {
    case chat, todo, clip, screen, file, web
    var label: String {
        switch self {
        case .chat: return wording("Chats", "聊天记录")
        case .todo: return wording("To-do", "待办")
        case .clip: return wording("Clipboard", "剪贴板")
        case .screen: return wording("Screenshots", "截图")
        case .file: return wording("File history", "文件记录")
        case .web: return wording("Web history", "浏览记录")
        }
    }
    var icon: String {
        switch self {
        case .chat: return "bubble.left.and.bubble.right"
        case .todo: return "checklist"
        case .clip: return "doc.on.clipboard"
        case .screen: return "photo.on.rectangle"
        case .file: return "folder"
        case .web: return "globe"
        }
    }
}

struct Library: View {
    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                ForEach([Array(Category.allCases.prefix(3)), Array(Category.allCases.suffix(3))], id: \.self) { group in
                    VStack(spacing: 0) {
                        ForEach(group, id: \.self) { category in
                            if category != group.first { Divider().padding(.leading, 58) }
                            NavigationLink {
                                CollectionView(category: category)
                            } label: {
                                HStack(spacing: 14) {
                                    Image(systemName: category.icon).frame(width: 28)
                                        .foregroundStyle(Paper.accent)
                                    Text(category.label).font(.headline)
                                    Spacer()
                                    Image(systemName: "chevron.right")
                                        .font(.footnote.bold()).foregroundStyle(Paper.muted)
                                }
                                .padding(16).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("library.\(category.rawValue)")
                        }
                    }.outlined()
                }
                Label(wording("Records are read-only. Use Transfer to exchange files.",
                              "电脑记录只读。请用「秒传」收发文件。"), systemImage: "lock")
                    .font(.footnote).foregroundStyle(Paper.muted)
            }
            .padding(18)
        }.deskPage().navigationTitle(wording("Library", "记录库"))
    }
}

private struct CollectionView: View {
    let category: Category
    @State private var query = ""
    @State private var submitted = ""
    var body: some View {
        VStack(spacing: 0) {
            SearchField(text: $query) {
                submitted = query.trimmingCharacters(in: .whitespacesAndNewlines)
            }.padding(.horizontal, 18).padding(.vertical, 8)
            RecordFeed(kind: category.rawValue, query: submitted, day: "").id(submitted)
        }.deskPage().navigationTitle(category.label)
    }
}

struct Timeline: View {
    @State private var date: Date
    private static var dayFormat: DateFormatter {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }

    init(today: String, offset: Int?) {
        // A live session can run across midnight. Snapshot dates refer to the export.
        var day = today
        if let offset, let zone = TimeZone(secondsFromGMT: offset) {
            let formatter = Self.dayFormat
            formatter.timeZone = zone
            day = formatter.string(from: Date())
        }
        _date = State(initialValue: Self.dayFormat.date(from: day) ?? Date())
    }
    var body: some View {
        let day = Self.dayFormat.string(from: date)
        VStack(spacing: 0) {
            HStack {
                shift(-1)
                Spacer()
                DatePicker(wording("Day on computer", "电脑日期"), selection: $date, displayedComponents: [.date])
                    .labelsHidden().datePickerStyle(.compact)
                Spacer()
                shift(1)
            }
            .padding(.horizontal, 8).padding(.vertical, 3)
            .outlined()
            .padding(.horizontal, 18).padding(.top, 10)
            RecordFeed(kind: "timeline", query: "", day: day).id(day)
        }.deskPage().navigationTitle(wording("Timeline", "时间线"))
    }
    private func shift(_ days: Int) -> some View {
        Button {
            date = Calendar.current.date(byAdding: .day, value: days, to: date) ?? date
        } label: {
            Image(systemName: days < 0 ? "chevron.left" : "chevron.right")
                .frame(width: 44, height: 44).contentShape(Rectangle())
        }
        .accessibilityLabel(days < 0 ? wording("Previous day", "前一天") : wording("Next day", "后一天"))
    }
}

struct RecordFeed: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    let kind: String
    let query: String
    let day: String
    @State private var records: [Record] = []
    @State private var cursor = ""
    @State private var loading = false
    @State private var loadID = UUID()
    @State private var errorText: String?
    @State private var refreshID = UUID()
    @State private var updated: Date?
    @State private var visible = false
    @State private var failedPage = false
    @State private var hasMorePages = false

    private var heading: String {
        if !query.isEmpty { return wording("Results", "搜索结果") }
        if kind == "timeline" {
            return connection.isSnapshot ? wording("iPhone local time", "按手机时间显示")
                                         : wording("Computer day · Local time", "按电脑日期 · 显示手机时间")
        }
        return wording("Recent", "最近记录")
    }
    private var emptyMessage: String {
        if !query.isEmpty { return wording("Try another keyword.", "换个关键词试试。") }
        if kind == "clip" {
            return wording("Check that clipboard history is enabled on your computer.",
                           "请检查电脑端是否已开启剪贴板记录。")
        }
        if kind == "timeline" { return wording("Try another date.", "选择其他日期试试。") }
        if connection.isCloud {
            return wording("New records will appear automatically after sync.", "下一次同步后会自动显示新记录。")
        }
        if connection.isSnapshot { return wording("No saved records here.", "本机还没有这类记录。") }
        return wording("Pull down to refresh.", "下拉即可刷新。")
    }
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(heading).font(.subheadline.bold())
                    Spacer()
                    if loading { ProgressView().controlSize(.small) }
                    else if kind != "all" && connection.snapshotRefreshing {
                        SyncActivity(title: wording("Syncing", "正在同步")).font(.caption)
                    }
                    else if !connection.isSnapshot, let updated {
                        Text(updated, style: .time).font(.caption.monospacedDigit()).foregroundStyle(Paper.muted)
                            .accessibilityLabel(wording("Refreshed", "上次刷新"))
                    }
                }
                if let errorText {
                    DeskNotice(symbol: "exclamationmark.triangle", title: wording("Couldn’t load records", "无法加载记录"),
                               message: errorText) {
                        Task { await load(more: failedPage) }
                    }.outlined()
                    SavedCopyButton()
                } else if !loading && records.isEmpty {
                    DeskNotice(symbol: "tray", title: wording("No records found", "没有找到记录"), message: emptyMessage)
                }
                ForEach(records, id: \.rowID) { record in
                    RecordLink(record: record, timeline: kind == "timeline",
                               preview: kind == "screen" || kind == "timeline" || kind == "clip")
                }
                if !cursor.isEmpty && errorText == nil {
                    Button {
                        Task { await load(more: true) }
                    } label: {
                        if loading { ProgressView() }
                        else { Text(wording("Load more", "加载更多")) }
                    }
                    .buttonStyle(DeskButton()).disabled(loading)
                }
            }
            .padding(18)
        }
        .scrollDismissesKeyboard(.interactively)
        .refreshable {
            let previous = connection.snapshotDate
            if connection.isSnapshot { await connection.refreshSnapshot() }
            // A changed copy already schedules a reload with the current query.
            if previous == connection.snapshotDate { await load() }
        }
        .task(id: refreshID) {
            // Retain the current page when navigating back from a detail view.
            if !hasMorePages { await load() }
        }
        .onAppear { visible = true }
        .onDisappear { visible = false }
        .onChange(of: phase) { _, newPhase in
            if newPhase == .background && !connection.isSnapshot && !connection.isDemo {
                clearRecords()
            }
            if visible && newPhase == .active {
                hasMorePages = false
                refreshID = UUID()
            }
        }
        .onChange(of: connection.snapshotDate) { _, _ in
            clearRecords()
            if visible { refreshID = UUID() }
        }
    }

    private func clearRecords() {
        loadID = UUID()
        loading = false
        records = []
        updated = nil
        cursor = ""
        errorText = nil
        hasMorePages = false
    }

    @MainActor private func load(more: Bool = false) async {
        guard !loading || !more else { return }
        guard query.unicodeScalars.count <= 256 else {
            errorText = wording("Use up to 256 characters for a search.", "搜索词不能超过 256 个字符。")
            return
        }
        let id = UUID()
        loadID = id
        loading = true
        errorText = nil
        defer { if loadID == id { loading = false } }
        do {
            let page = try await connection.list(kind: kind, q: query, day: day, cursor: more ? cursor : "")
            try Task.checkCancellation()
            guard loadID == id else { return }
            var keys: Set<String> = more ? Set(records.map(\.rowID)) : []
            let rows = page.items.filter { keys.insert($0.rowID).inserted }
            records = more ? records + rows : rows
            hasMorePages = more
            cursor = page.next
            updated = .now
        } catch {
            if loadID == id && !Task.isCancelled {
                if !more { records = []; cursor = "" }
                failedPage = more
                errorText = error.localizedDescription
            }
        }
    }
}

struct RecordLink: View {
    let record: Record
    var timeline = false
    var preview = false
    private var category: Category? { Category(rawValue: record.kind) }
    private var badge: String {
        if record.kind == "todo" {
            return record.done == true ? wording("Done", "已完成") : wording("Open", "未完成")
        }
        return category?.label ?? record.kind
    }
    private var source: String {
        guard record.kind == "file" else { return record.app == record.title ? "" : record.app }
        let actions = ["created": "创建", "modified": "修改", "moved": "移动", "downloaded": "下载",
                       "uploaded": "上传", "snapshot": "已有文件", "deleted": "删除"]
        return wording(record.app.capitalized, actions[record.app] ?? record.app)
    }
    private var icon: String {
        if record.kind == "todo" { return record.done == true ? "checkmark.circle.fill" : "circle" }
        if record.image { return "photo" }
        return category?.icon ?? "doc"
    }
    var body: some View {
        NavigationLink {
            RecordDetail(summary: record)
        } label: {
            HStack(alignment: .top, spacing: 12) {
                if timeline {
                    VStack(spacing: 5) {
                        Text(Date(timeIntervalSince1970: record.ts), style: .time)
                            .font(.caption.bold().monospacedDigit()).fixedSize()
                        Circle().fill(Paper.accent).frame(width: 8, height: 8)
                        Rectangle().fill(Paper.line).frame(width: 1.5, height: 28)
                    }
                }
                VStack(alignment: .leading, spacing: 7) {
                    HStack(spacing: 6) {
                        Label(badge, systemImage: icon).foregroundStyle(Paper.accent)
                        if !source.isEmpty { Text(source).lineLimit(1) }
                        Spacer(minLength: 0)
                        if !timeline && record.ts > 0 {
                            Text(Date(timeIntervalSince1970: record.ts)
                                .formatted(date: .numeric, time: .shortened))
                                .monospacedDigit()
                        }
                    }
                    .font(.caption.weight(.medium)).foregroundStyle(Paper.muted)
                    Text(record.title.isEmpty ? badge : record.title)
                        .font(.headline).lineLimit(2).multilineTextAlignment(.leading)
                    if preview && record.image {
                        RowPreview(record: record)
                    } else if !record.text.isEmpty && record.text != record.title {
                        Text(record.text).font(.subheadline).foregroundStyle(Paper.muted)
                            .lineLimit(2).multilineTextAlignment(.leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14).outlined()
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("record.\(record.kind)")
    }
}

// Lazy rows fetch only the small image. Keep the layout stable and release it
// on scroll so a long day never has to keep the whole gallery in memory.
private struct RowPreview: View {
    @EnvironmentObject private var connection: Connection
    let record: Record
    @State private var picture: UIImage?

    var body: some View {
        RoundedRectangle(cornerRadius: 6)
            .fill(Paper.background)
            .aspectRatio(2.05, contentMode: .fit)
            .overlay {
                if let picture {
                    Image(uiImage: picture).resizable().scaledToFit()
                } else {
                    Image(systemName: "photo").foregroundStyle(Paper.muted)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Paper.line, lineWidth: 0.5))
            .accessibilityHidden(true)
            .task(id: connection.snapshotDate) {
                picture = nil
                if !connection.isDemo && !connection.isSnapshot {
                    // Don't queue network work for rows flicked past.
                    try? await Task.sleep(for: .milliseconds(160))
                }
                guard !Task.isCancelled, let data = try? await connection.image(record, thumb: true),
                      let decoded = UIImage(data: data) else { return }
                let ready = await decoded.byPreparingForDisplay() ?? decoded
                if !Task.isCancelled { picture = ready }
            }
            .onDisappear { picture = nil }
    }
}

private struct RecordDetail: View {
    @EnvironmentObject private var connection: Connection
    @Environment(\.scenePhase) private var phase
    let summary: Record

    var body: some View {
        // Discard old detail state, including a zoomed image, on a new export.
        // Live records are revalidated whenever the app returns from the background.
        if phase == .background && !connection.isSnapshot && !connection.isDemo {
            DeskPaper()
        } else {
            RecordDetailBody(summary: summary).id(connection.snapshotDate)
        }
    }
}

private struct RecordDetailBody: View {
    @EnvironmentObject private var connection: Connection
    let summary: Record
    @State private var detail: Record?
    @State private var failure: String?
    @State private var retry = 0
    @State private var copied = false

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 16) {
                if let failure {
                    DeskNotice(symbol: "exclamationmark.triangle", title: wording("Record unavailable", "记录不可用"),
                               message: failure) { retry += 1 }
                    SavedCopyButton()
                } else if let detail {
                    if !detail.title.isEmpty {
                        Text(detail.title).font(.title3.bold()).textSelection(.enabled)
                    }
                    HStack {
                        if !detail.app.isEmpty { Text(detail.app) }
                        if detail.ts > 0 {
                            Text(Date(timeIntervalSince1970: detail.ts).formatted(date: .abbreviated, time: .standard))
                        }
                    }.font(.caption).foregroundStyle(Paper.muted)
                    if connection.isSnapshot && ["chat", "screen", "clip"].contains(detail.kind) {
                        Label(wording("Offline copy · Long records may be shortened. Images are previews.",
                                      "离线副本 · 长记录可能已截短。图片为预览图。"), systemImage: "internaldrive")
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                    if detail.image { RecordImage(record: detail).id(detail.rowID) }
                    if let turns = detail.turns, !turns.isEmpty {
                        ForEach(turns.indices, id: \.self) { index in
                            let turn = turns[index]
                            Text(turn.q).font(.headline)
                                .frame(maxWidth: .infinity, alignment: .trailing).textSelection(.enabled)
                            Text(turn.answer).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(14).outlined()
                        }
                    } else if !detail.text.isEmpty {
                        if detail.kind == "clip" && !detail.image {
                            Button {
                                copyOnPhone(detail.text, type: .utf8PlainText)
                                copied = true
                            } label: {
                                Label(copied ? wording("Copied", "已复制") : wording("Copy text", "复制文字"),
                                      systemImage: copied ? "checkmark" : "doc.on.doc")
                            }.buttonStyle(DeskButton())
                        }
                        Text(detail.text).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading).padding(14).outlined()
                    }
                    if detail.kind == "file" {
                        Label(wording("This is a file event. Share the file from your computer to download it in Transfer.",
                                      "此处仅展示文件记录。在电脑上共享该文件后，可在「秒传」里下载。"),
                              systemImage: "info.circle")
                            .font(.footnote).foregroundStyle(Paper.muted)
                    }
                } else {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }.padding(18)
        }
        .deskPage()
        .navigationTitle(Category(rawValue: summary.kind)?.label ?? "")
        .refreshable {
            if connection.isSnapshot { await connection.refreshSnapshot() }
            detail = nil
            copied = false
            retry += 1
        }
        .task(id: retry) {
            guard detail == nil else { return }
            failure = nil
            do {
                let loaded = try await connection.detail(summary)
                try Task.checkCancellation()
                detail = loaded
            } catch { if !Task.isCancelled { failure = error.localizedDescription } }
        }
    }
}

private func copyOnPhone(_ item: Any, type: UTType) {
    UIPasteboard.general.setItems([[type.identifier: item]],
                                  options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(300)])
}

private struct RecordImage: View {
    @EnvironmentObject private var connection: Connection
    let record: Record
    @State private var image: UIImage?
    @State private var failure: String?
    @State private var retry = 0
    @State private var zoom = false
    @State private var copied = false
    var body: some View {
        VStack(spacing: 14) {
            if let image {
                Button { zoom = true } label: {
                    Image(uiImage: image).resizable().scaledToFit()
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                        .overlay(alignment: .bottomTrailing) {
                            Image(systemName: "arrow.up.left.and.arrow.down.right")
                                .padding(10).foregroundStyle(.white).background(.black.opacity(0.72), in: Circle()).padding(6)
                        }
                }
                .accessibilityLabel(wording("Zoom in", "放大查看"))
                .fullScreenCover(isPresented: $zoom) {
                    ZStack(alignment: .topTrailing) {
                        Color.black.ignoresSafeArea()
                        ZoomImage(image: image)
                        Button { zoom = false } label: {
                            Image(systemName: "xmark.circle.fill").font(.title)
                                .foregroundStyle(.white, .black.opacity(0.7)).frame(width: 48, height: 48)
                        }
                        .accessibilityLabel(wording("Close", "关闭")).padding(8)
                    }
                }
                if record.kind == "clip" {
                    Button {
                        copyOnPhone(image, type: .image)
                        copied = true
                    } label: {
                        Label(copied ? wording("Copied", "已复制") : wording("Copy image", "复制图片"),
                              systemImage: copied ? "checkmark" : "doc.on.doc")
                    }.buttonStyle(DeskButton())
                }
            } else if let failure {
                DeskNotice(symbol: "photo", title: wording("Image unavailable", "图片不可用"),
                           message: failure) { retry += 1 }
            } else {
                ProgressView().frame(maxWidth: .infinity, minHeight: 140)
            }
        }.task(id: retry) {
            guard image == nil else { return }
            failure = nil
            do {
                let data = try await connection.image(record, thumb: false)
                try Task.checkCancellation()
                guard let decoded = UIImage(data: data) else { throw PhoneError("missing") }
                image = await decoded.byPreparingForDisplay() ?? decoded
            } catch {
                if !Task.isCancelled { failure = error.localizedDescription }
            }
        }
    }
}

private struct ZoomImage: UIViewRepresentable {
    let image: UIImage
    func makeUIView(context: Context) -> PhotoScroll {
        let scroll = PhotoScroll()
        scroll.picture.image = image
        scroll.picture.contentMode = .scaleAspectFit
        scroll.addSubview(scroll.picture)
        scroll.delegate = scroll
        scroll.maximumZoomScale = 8
        let gesture = UITapGestureRecognizer(target: scroll, action: #selector(PhotoScroll.toggleZoom(_:)))
        gesture.numberOfTapsRequired = 2
        scroll.addGestureRecognizer(gesture)
        return scroll
    }
    func updateUIView(_ uiView: PhotoScroll, context: Context) {}

    final class PhotoScroll: UIScrollView, UIScrollViewDelegate {
        let picture = UIImageView()
        private var viewport = CGSize.zero
        override func layoutSubviews() {
            super.layoutSubviews()
            if viewport != bounds.size {
                viewport = bounds.size
                setZoomScale(1, animated: false)
                picture.frame = CGRect(origin: .zero, size: viewport)
                contentSize = viewport
            }
        }
        func viewForZooming(in scrollView: UIScrollView) -> UIView? { picture }
        @objc func toggleZoom(_ tap: UITapGestureRecognizer) {
            if zoomScale > 1 {
                setZoomScale(1, animated: true)
            } else {
                let point = tap.location(in: picture)
                let size = CGSize(width: bounds.width / 3, height: bounds.height / 3)
                zoom(to: CGRect(x: point.x - size.width / 2, y: point.y - size.height / 2,
                                width: size.width, height: size.height), animated: true)
            }
        }
    }
}
