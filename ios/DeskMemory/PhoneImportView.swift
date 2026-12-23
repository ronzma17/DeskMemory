import SwiftUI

// Reminders, Calendar and their events have names of their own in Traditional Chinese.
private func say(_ english: String, _ simplified: String, _ traditional: String) -> String {
    AppLanguage.current.text(english, simplified, traditional: traditional)
}

/// One tap, and what is on this iPhone is on the computer too. Opens by itself (ImportOffer) and from Settings.
struct ImportPage: View {
    @EnvironmentObject private var connection: Connection
    @EnvironmentObject private var importer: PhoneImport
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var stopped = false

    private var computer: String {
        connection.computerAlias ?? (connection.isDemo ? Demo.session.name : connection.session?.name ?? "")
    }

    var body: some View {
        let stage = importer.stage
        ScrollView {
            VStack(spacing: 18) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(title(stage)).font(.title.bold())
                        .accessibilityAddTraits(.isHeader).accessibilityIdentifier("import.title")
                    Text(message(stage)).foregroundStyle(Paper.muted).lineSpacing(3)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                contents(counted: stage == .waiting || stage == .done)
                controls(stage)
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 20).padding(.vertical, 32)
            .frame(maxWidth: 480).frame(maxWidth: .infinity)
        }
        .deskPage().navigationTitle(say("Reminders and calendar", "提醒事项和日历", "提醒事項和行事曆"))
        .onDisappear { importer.settle() }
    }

    private func title(_ stage: PhoneImport.Stage) -> String {
        switch stage {
        case .waiting: return say("Waiting for your computer", "等电脑收到", "等電腦收到")
        case .done: return say("It’s on your computer", "已经在电脑上了", "已經在電腦上了")
        default: return say("Bring it to your computer", "带到电脑上", "帶到電腦上")
        }
    }

    private func message(_ stage: PhoneImport.Stage) -> String {
        switch stage {
        case .waiting:
            return say("“\(computer)” gets it as soon as DeskMemory is open there. You can close this page.",
                       "在「\(computer)」上打开 DeskMemory 就会收到，这个页面可以关掉。",
                       "在「\(computer)」上開啟 DeskMemory 就會收到，這個頁面可以關掉。")
        case .done:
            return say("You’ll find it in To-dos on “\(computer)”.", "在「\(computer)」的「待办」里就能看到。",
                       "在「\(computer)」的「待辦」裡就能看到。")
        case .denied:
            return say("DeskMemory can’t read your reminders and calendar yet. Allow it in Settings, then come back.",
                       "DeskMemory 还不能读取提醒事项和日历。请在「设置」里允许，再回到这里。",
                       "DeskMemory 還不能讀取提醒事項和行事曆。請在「設定」裡允許，再回到這裡。")
        default:
            return say("One tap sends the reminders and calendar on this iPhone to “\(computer)”. " +
                       "The originals aren’t changed.",
                       "点一次，这台 iPhone 上的提醒事项和日历就会传到「\(computer)」。原来的内容不会改动。",
                       "點一次，這台 iPhone 上的提醒事項和行事曆就會傳到「\(computer)」。原來的內容不會更動。")
        }
    }

    private func contents(counted: Bool) -> some View {
        let blocked = say("Not allowed", "没有允许", "沒有允許")
        let reminders = importer.state.reminders.map { say("\($0)", "\($0) 条", "\($0) 項") } ?? blocked
        let events = importer.state.events.map {
            say($0 == 1 ? "1 event" : "\($0) events", "\($0) 个日程", "\($0) 個行程")
        } ?? blocked
        return VStack(spacing: 14) {
            row(say("Reminders", "提醒事项", "提醒事項"),
                counted ? reminders : say("Not completed", "未完成的", "未完成的"))
            Rectangle().fill(Paper.line).frame(height: 1)
            row(say("Calendar", "日历", "行事曆"),
                counted ? events : say("1 year back, 1 year ahead", "过去 1 年到未来 1 年", "過去 1 年到未來 1 年"))
        }
        .padding(16).outlined(depth: 3)
    }

    private func row(_ name: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(name).font(.headline)
            Spacer(minLength: 0)
            Text(value).foregroundStyle(Paper.muted).multilineTextAlignment(.trailing)
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private func controls(_ stage: PhoneImport.Stage) -> some View {
        switch stage {
        case .start:
            if stopped {
                note(say("Updates stopped. What was imported stays.", "已停止更新，导入的内容会保留。",
                         "已停止更新，匯入的內容會保留。"))
            }
            button(say("Import now", "一键导入", "一鍵匯入"), "import.start") { importer.start() }
            VStack(spacing: 4) {
                note(say("Your iPhone asks the first time. Just tap Allow.", "第一次会问你要不要允许，点「允许」就好",
                         "第一次會問你要不要允許，點「允許」就好"))
                updates
            }
            later
        case .reading:
            progress(say("Reading reminders and calendar", "正在读取提醒事项和日历", "正在讀取提醒事項和行事曆"))
        case .sending:
            progress(say("Sending to your computer", "正在传到电脑", "正在傳到電腦"))
        case .waiting:
            progress(say("Sent from this iPhone", "已经从 iPhone 传出", "已經從 iPhone 傳出"))
            button(wording("Done", "完成"), "import.close") { dismiss() }
        case .done:
            button(wording("Done", "完成"), "import.close") { dismiss() }
            updates
            if importer.state.reminders == nil || importer.state.events == nil { settings.font(.subheadline) }
            Button(say("Stop updating", "停止更新", "停止更新")) {
                stopped = true
                importer.stop()
            }
            .font(.subheadline).foregroundStyle(Paper.accent).frame(minHeight: 44).accessibilityIdentifier("import.stop")
        case .denied:
            settings.buttonStyle(DeskButton(primary: true))
            later
        case .failed(let problem):
            Text(problem).font(.callout).foregroundStyle(Paper.error).multilineTextAlignment(.center)
                .accessibilityIdentifier("import.error")
            button(wording("Try again", "重试"), "import.start") { importer.start() }
            later
        }
    }

    private func button(_ title: String, _ identifier: String, action: @escaping () -> Void) -> some View {
        Button(title, action: action).buttonStyle(DeskButton(primary: true)).accessibilityIdentifier(identifier)
    }

    private func progress(_ title: String) -> some View {
        SyncActivity(title: title).font(.subheadline).frame(maxWidth: .infinity, minHeight: 48)
            .accessibilityIdentifier("import.progress")
    }

    private func note(_ text: String) -> some View {
        Text(text).font(.footnote).foregroundStyle(Paper.muted).multilineTextAlignment(.center)
    }

    private var updates: some View {
        note(say("New ones follow when you open DeskMemory.", "以后有新的，打开 DeskMemory 时自动更新",
                 "以後有新的，開啟 DeskMemory 時自動更新"))
    }

    private var later: some View {
        Button(say("Not now", "以后再说", "以後再說")) { dismiss() }
            .font(.subheadline).foregroundStyle(Paper.accent).frame(minHeight: 44).accessibilityIdentifier("import.later")
    }

    private var settings: some View {
        Button(say("Open Settings", "打开设置", "開啟設定")) {
            if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) }
        }
        .accessibilityIdentifier("import.settings")
    }
}

/// In Settings, as soon as the paired computer knows about it.
struct ImportRow: View {
    @EnvironmentObject private var importer: PhoneImport

    private var status: String {
        switch importer.stage {
        case .done: return say("Updating automatically", "自动更新中", "自動更新中")
        case .waiting: return say("Waiting for your computer", "等电脑收到", "等電腦收到")
        case .denied: return say("Not allowed", "没有允许", "沒有允許")
        default: return ""
        }
    }

    var body: some View {
        if importer.available {
            let title = say("Reminders and calendar", "提醒事项和日历", "提醒事項和行事曆")
            NavigationLink { ImportPage() } label: {
                HStack {
                    Label(title, systemImage: "calendar")
                    Spacer(minLength: 8)
                    Text(status).font(.subheadline).foregroundStyle(Paper.muted).multilineTextAlignment(.trailing)
                }
            }
            .accessibilityLabel(title).accessibilityValue(status)
            .accessibilityIdentifier("settings.import")
        }
    }
}

/// Opens the page when the computer asks for it, but never over something that is already open.
struct ImportOffer: ViewModifier {
    @ObservedObject var importer: PhoneImport
    let ready: Bool
    @State private var shown = false

    func body(content: Content) -> some View {
        let offered = ready && importer.offered
        content
            .sheet(isPresented: $shown) { ImportPage() }
            .environmentObject(importer)
            .task(id: offered) {
                while offered, !Task.isCancelled {
                    if !covered {
                        shown = true
                        return
                    }
                    try? await Task.sleep(for: .seconds(1))
                }
            }
    }

    private var covered: Bool {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap(\.windows)
            .contains { $0.rootViewController?.presentedViewController != nil }
    }
}
