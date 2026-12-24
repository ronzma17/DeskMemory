import XCTest

// Most views have settled by the time tap() returns. Avoid a whole
// polling interval per control while retaining the timeout for slow devices.
private extension XCUIElement {
    @MainActor
    func appears(within timeout: TimeInterval) -> Bool {
        exists || waitForExistence(timeout: timeout)
    }
}

/// These flows use bundled samples only. No LAN, camera, clipboard or AI access.
final class CompanionUITests: XCTestCase {
    @MainActor
    private func launchDemo(language: String = "en", account: Bool = false, computer: String? = nil,
                            maxPlan: Bool = false, editableTodos: Bool = false, importing: String? = nil) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        let locale = language == "en" ? "en_US" : "zh_CN"
        app.launchArguments = ["-AppleLanguages", "(\"\(language)\")", "-AppleLocale", locale,
                               "-DeskMemory.desktopIntro.v1", "YES", "-DeskMemory.hasUsedTransfer.v1", "NO"]
        if account { app.launchEnvironment["DM_UI_SAMPLE_ACCOUNT"] = "1" }
        if maxPlan { app.launchEnvironment["DM_UI_MAX_PLAN"] = "1" }
        if editableTodos { app.launchEnvironment["DM_UI_SAMPLE_TODOS"] = "1" }
        if let computer { app.launchEnvironment["DM_UI_DESKTOP_SIGNAL"] = computer }
        if let importing { app.launchEnvironment["DM_UI_IMPORT"] = importing }
        app.launch()
        let demo = app.buttons["welcome.demo"]
        XCTAssertTrue(demo.waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["welcome.scan"].exists)
        snapshot("\(language)-welcome")
        demo.tap()
        let firstTab = app.tabBars.buttons.element(boundBy: 0)
        XCTAssertTrue(firstTab.waitForExistence(timeout: 8))
        XCTAssertEqual(firstTab.label, language == "en" ? "Transfer" : "秒传")
        XCTAssertTrue(firstTab.isSelected)
        XCTAssertTrue(app.buttons["transfer.files"].appears(within: 6))
        XCTAssertFalse(app.buttons["connection.settings"].exists)
        XCTAssertFalse(app.buttons["transfer.settings"].exists)
        return app
    }

    @MainActor
    private func snapshot(_ name: String) {
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    @MainActor
    private func openSettings(_ app: XCUIApplication) {
        let gear = app.buttons.matching(identifier: "settings.open").firstMatch
        XCTAssertTrue(gear.appears(within: 5))
        XCTAssertTrue(gear.isHittable)
        gear.tap()
        XCTAssertTrue(app.buttons["settings.close"].appears(within: 5))
    }

    @MainActor
    private func closeSettings(_ app: XCUIApplication) {
        let done = app.buttons["settings.close"]
        XCTAssertTrue(done.appears(within: 5))
        done.tap()
        XCTAssertTrue(done.waitForNonExistence(timeout: 5))
    }

    @MainActor
    func testWelcomeHasOneScanActionAndNoFolderChoice() {
        continueAfterFailure = false
        let app = XCUIApplication()
        // Exercise both tab changes and a cold restart with the actual saved
        // preference. A launch-argument override would mask the user's choice.
        app.launchArguments = ["-AppleLanguages", "(\"zh-Hans\")", "-AppleLocale", "zh_CN"]
        app.launch()
        let prompt = app.alerts.firstMatch
        let scan = app.buttons["welcome.scan"]
        XCTAssertTrue(prompt.waitForExistence(timeout: 12))
        let gotIt = prompt.buttons.matching(NSPredicate(format: "label == %@", "知道了")).firstMatch
        XCTAssertTrue(gotIt.waitForExistence(timeout: 3))
        XCTAssertTrue(prompt.buttons.matching(NSPredicate(format: "label == %@", "复制下载链接")).firstMatch.exists)
        snapshot("zh-Hans-desktop-intro")
        gotIt.tap()
        XCTAssertTrue(prompt.waitForNonExistence(timeout: 4))
        XCTAssertTrue(app.tabBars.buttons["秒传"].isSelected)
        let empty = app.staticTexts["transfer.empty"]
        let hint = app.staticTexts["welcome.autoSync"]
        XCTAssertTrue(empty.waitForExistence(timeout: 5))
        XCTAssertEqual(empty.label, "暂无文件")
        XCTAssertTrue(hint.label.contains("设置"))
        XCTAssertGreaterThan(hint.frame.minY, empty.frame.maxY)
        XCTAssertTrue(scan.isHittable)
        XCTAssertGreaterThan(scan.frame.minY, hint.frame.maxY)
        XCTAssertGreaterThanOrEqual(scan.frame.height, 44)
        snapshot("zh-Hans-transfer-empty")
        openSettings(app)
        XCTAssertTrue(app.navigationBars["设置"].waitForExistence(timeout: 4))
        // The welcome button still exists behind the sheet. Check the
        // actual control in Settings, then the welcome button on dismissal.
        let settingsScan = app.buttons["settings.scan"]
        XCTAssertTrue(settingsScan.appears(within: 4))
        XCTAssertTrue(settingsScan.isHittable)
        XCTAssertGreaterThanOrEqual(settingsScan.frame.height, 44)
        XCTAssertTrue(app.buttons["复制电脑版下载链接"].isHittable)
        snapshot("zh-Hans-connect-settings")
        closeSettings(app)
        XCTAssertTrue(empty.waitForExistence(timeout: 4))
        XCTAssertTrue(app.tabBars.buttons["秒传"].isSelected)
        XCTAssertFalse(prompt.exists)
        XCTAssertTrue(scan.isHittable)

        app.terminate()
        app.launchArguments = ["-AppleLanguages", "(\"en\")", "-AppleLocale", "en_US"]
        app.launch()
        XCTAssertTrue(scan.waitForExistence(timeout: 12))
        XCTAssertTrue(scan.isHittable)
        XCTAssertTrue(app.tabBars.buttons["Transfer"].isSelected)
        XCTAssertEqual(app.buttons.matching(identifier: "welcome.scan").count, 1)
        XCTAssertFalse(prompt.exists)
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "welcome.autoSync").firstMatch.exists)
        XCTAssertFalse(app.buttons["Choose sync folder"].exists)
        XCTAssertFalse(app.buttons["Import one file"].exists)
        XCTAssertFalse(app.buttons["Sync now"].exists)
        XCTAssertFalse(app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] 'iCloud'")).firstMatch.exists)

        // Override only for the second language's first-launch screenshot.
        app.terminate()
        app.launchArguments += ["-DeskMemory.desktopIntro.v1", "NO"]
        app.launch()
        XCTAssertTrue(prompt.waitForExistence(timeout: 12))
        let accept = prompt.buttons.matching(NSPredicate(format: "label == %@", "Got it")).firstMatch
        XCTAssertTrue(accept.waitForExistence(timeout: 3))
        XCTAssertTrue(prompt.buttons.matching(NSPredicate(format: "label == %@", "Copy download link")).firstMatch.exists)
        snapshot("en-desktop-intro")
        accept.tap()
        XCTAssertTrue(prompt.waitForNonExistence(timeout: 4))
    }

    @MainActor
    func testUsedTransferHidesFirstUseActionsButSettingsCanReconnect() {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(\"zh-Hans\")", "-AppleLocale", "zh_CN",
                               "-DeskMemory.hasUsedTransfer.v1", "YES"]
        app.launch()
        XCTAssertTrue(app.staticTexts["transfer.empty"].waitForExistence(timeout: 12))
        XCTAssertFalse(app.alerts.firstMatch.exists)
        XCTAssertFalse(app.staticTexts["welcome.autoSync"].exists)
        XCTAssertFalse(app.buttons["welcome.scan"].exists)
        XCTAssertFalse(app.buttons["welcome.demo"].exists)
        snapshot("zh-Hans-transfer-returning")
        app.tabBars.buttons["记录库"].tap()
        let settings = app.buttons["前往设置"]
        XCTAssertTrue(settings.waitForExistence(timeout: 4))
        settings.tap()
        XCTAssertTrue(app.buttons["settings.scan"].waitForExistence(timeout: 4))
        XCTAssertTrue(app.buttons["settings.scan"].isHittable)
        XCTAssertTrue(app.navigationBars["设置"].waitForExistence(timeout: 4))
        closeSettings(app)
        XCTAssertTrue(app.tabBars.buttons["记录库"].isSelected)
        app.tabBars.buttons["搜索问答"].tap()
        XCTAssertTrue(settings.waitForExistence(timeout: 4))
        XCTAssertFalse(app.buttons["search.submit"].exists)
    }

    @MainActor
    func testDemoNavigationAndDisconnect() {
        let app = launchDemo()
        let names = ["Transfer", "Messages", "Search & Ask", "Library"]
        XCTAssertFalse(app.tabBars.buttons["Settings"].exists)
        for (index, name) in names.enumerated() {
            let tab = app.tabBars.buttons.element(boundBy: index)
            XCTAssertEqual(tab.label, name)
            if index > 0 { tab.tap() }
            XCTAssertTrue(tab.isSelected, name)
            XCTAssertFalse(app.buttons["connection.settings"].exists)
            XCTAssertFalse(app.buttons["transfer.settings"].exists)
            if name != "Search & Ask" {
                let gear = app.buttons.matching(identifier: "settings.open").firstMatch
                XCTAssertTrue(gear.appears(within: 4))
                XCTAssertGreaterThan(gear.frame.midX, app.frame.midX)
                XCTAssertLessThan(gear.frame.midY, app.frame.midY)
            }
            if name == "Library" {
                XCTAssertFalse(app.descendants(matching: .any).matching(identifier: "library.chat").firstMatch.exists)
                var previous = CGFloat.zero
                for kind in ["favorite", "todo", "timeline", "web", "file", "screen", "clip"] {
                    let link = app.descendants(matching: .any).matching(identifier: "library.\(kind)").firstMatch
                    XCTAssertTrue(link.waitForExistence(timeout: 4), kind)
                    let gap = link.frame.minY - previous
                    if kind == "timeline" || kind == "file" {
                        XCTAssertGreaterThan(gap, 6, kind)
                    } else if previous > 0 {
                        XCTAssertLessThan(gap, 6, kind)
                    }
                    XCTAssertGreaterThan(link.frame.midY, previous, kind)
                    previous = link.frame.maxY
                }
            }
            snapshot("en-tab-\(index)")
        }
        openSettings(app)
        snapshot("en-settings")
        let disconnect = app.buttons["connection.disconnect"]
        if !disconnect.exists || !disconnect.isHittable { app.swipeUp() }
        XCTAssertTrue(disconnect.waitForExistence(timeout: 6))
        disconnect.tap()
        XCTAssertTrue(app.buttons["welcome.demo"].waitForExistence(timeout: 6))
        XCTAssertTrue(app.buttons["welcome.scan"].isHittable)
        XCTAssertTrue(app.tabBars.buttons["Transfer"].isSelected)
        XCTAssertFalse(app.buttons["connection.settings"].exists)
    }

    @MainActor
    func testDeviceMessagesSendAndFilterTextSeparatelyFromAsk() {
        let app = launchDemo()
        app.tabBars.buttons["Messages"].tap()
        func element(_ id: String) -> XCUIElement {
            app.descendants(matching: .any).matching(identifier: id).firstMatch
        }
        let received = element("messages.open")
        XCTAssertTrue(received.appears(within: 6))
        XCTAssertLessThan(received.frame.midX, app.frame.midX)
        XCTAssertFalse(app.buttons["search.submit"].exists)
        XCTAssertFalse(element("chat.input").exists)
        XCTAssertFalse(element("messages.attach").isEnabled, "Sample messages must not enable real transfers")
        let input = element("messages.input")
        let send = app.buttons["messages.send"]
        XCTAssertTrue(input.appears(within: 4))
        XCTAssertTrue(send.exists)
        XCTAssertFalse(send.isEnabled)
        input.tap()
        input.typeText("Gate 618")
        XCTAssertTrue(send.isEnabled)
        send.tap()
        // The context menu can expose the bubble as a button or text.
        let sent = app.descendants(matching: .any).matching(
            NSPredicate(format: "label == %@", "Gate 618")
        ).firstMatch
        XCTAssertTrue(sent.appears(within: 5))
        XCTAssertGreaterThan(sent.frame.midX, app.frame.midX)
        XCTAssertFalse(send.isEnabled)
        snapshot("en-device-messages")

        // Presenting settings must not leave the thread or reset the demo.
        openSettings(app)
        closeSettings(app)
        XCTAssertTrue(app.tabBars.buttons["Messages"].isSelected)
        XCTAssertTrue(sent.appears(within: 5))
        let search = app.buttons["messages.search"]
        search.tap()
        let query = element("messages.query")
        XCTAssertTrue(query.appears(within: 4))
        query.tap()
        query.typeText("618")
        XCTAssertTrue(received.waitForNonExistence(timeout: 5))
        XCTAssertTrue(sent.exists)
        snapshot("en-device-messages-search")
        search.tap()
        XCTAssertTrue(received.appears(within: 5))
    }

    @MainActor
    func testSampleQuestionAndScreenshot() {
        let app = launchDemo()
        app.tabBars.buttons["Search & Ask"].tap()
        app.buttons["mode.ask"].tap()
        let example = app.buttons["chat.suggestion.0"]
        XCTAssertTrue(example.waitForExistence(timeout: 5))
        XCTAssertEqual(example.label, "What did I work on today?")
        XCTAssertTrue(app.buttons["chat.suggestion.1"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["chat.suggestion.3"].exists)
        XCTAssertFalse(app.buttons["Which documents did I open yesterday?"].exists)
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "chat.plan").firstMatch.exists)
        snapshot("en-ask")
        example.tap()
        app.buttons["search.submit"].tap()
        XCTAssertTrue(app.staticTexts["Sources"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons.matching(identifier: "chat.copy").firstMatch.exists)
        XCTAssertTrue(app.buttons.matching(identifier: "chat.play").firstMatch.exists)
        snapshot("en-sample-answer")
        let result = app.descendants(matching: .any).matching(identifier: "record.screen").firstMatch
        XCTAssertTrue(result.waitForExistence(timeout: 5))
        if !result.isHittable { app.swipeUp() }
        result.tap()
        let zoom = app.buttons["Zoom in"]
        XCTAssertTrue(zoom.waitForExistence(timeout: 6))
        snapshot("en-record-detail")
        zoom.tap()
        let close = app.buttons["Close"]
        XCTAssertTrue(close.waitForExistence(timeout: 5))
        close.tap()
        XCTAssertTrue(zoom.waitForExistence(timeout: 5))
    }

    @MainActor
    func testKeywordSearchOpensScreen() {
        let app = launchDemo()
        app.tabBars.buttons["Search & Ask"].tap()
        let field = app.descendants(matching: .any).matching(identifier: "search.field").firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("87.40")
        app.buttons["search.submit"].tap()
        XCTAssertTrue(app.staticTexts["Results"].waitForExistence(timeout: 5))
        let match = app.descendants(matching: .any).matching(identifier: "record.screen").firstMatch
        XCTAssertTrue(match.waitForExistence(timeout: 5))
        match.tap()
        XCTAssertTrue(app.staticTexts["November power bill"].waitForExistence(timeout: 6))
    }

    @MainActor
    func testEditToDoAndFindItByNotes() {
        let app = launchDemo(editableTodos: true)
        func element(_ id: String) -> XCUIElement {
            app.descendants(matching: .any).matching(identifier: id).firstMatch
        }
        app.tabBars.buttons["Library"].tap()
        XCTAssertTrue(element("library.todo").waitForExistence(timeout: 5))
        element("library.todo").tap()
        let add = app.buttons["todo.new"]
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        add.tap()
        let title = element("todo.title")
        let notes = element("todo.notes")
        let save = app.buttons["todo.save"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        XCTAssertFalse(save.isEnabled)
        app.buttons["todo.today"].tap()
        app.buttons["todo.flag"].tap()
        title.tap()
        title.typeText("Confirm pickup")
        notes.tap()
        notes.typeText("Parcel 618")
        snapshot("en-todo-quick-add")
        save.tap()
        XCTAssertTrue(save.waitForNonExistence(timeout: 5))
        let pickup = app.buttons.matching(NSPredicate(
            format: "identifier == 'todo.toggle' AND value == %@ AND label == 'Mark complete'", "Confirm pickup"
        )).firstMatch
        XCTAssertTrue(pickup.appears(within: 5))
        snapshot("en-todo-list")
        for filter in ["Today", "Flagged"] {
            let button = app.segmentedControls.buttons[filter]
            XCTAssertTrue(button.appears(within: 4), filter)
            button.tap()
            XCTAssertTrue(pickup.appears(within: 4), filter)
        }
        pickup.tap()
        let undo = app.buttons["todo.undo"]
        XCTAssertTrue(undo.appears(within: 4))
        undo.tap()
        XCTAssertTrue(pickup.appears(within: 4))

        // The list filters by the notes too, even when the row only shows a title.
        let sample = app.buttons.matching(NSPredicate(
            format: "identifier == 'todo.toggle' AND value == %@", "Finish practice questions"
        )).firstMatch
        XCTAssertTrue(sample.appears(within: 4))
        let find = app.buttons["todo.search"]
        find.tap()
        let query = element("todo.query")
        XCTAssertTrue(query.appears(within: 4))
        query.tap()
        query.typeText("618")
        XCTAssertTrue(sample.waitForNonExistence(timeout: 4))
        XCTAssertTrue(pickup.exists)
        find.tap()
        XCTAssertTrue(sample.appears(within: 4))

        app.tabBars.buttons["Search & Ask"].tap()
        let search = element("search.field")
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("618")
        app.buttons["search.submit"].tap()
        XCTAssertTrue(app.staticTexts["Results"].waitForExistence(timeout: 5))
        let match = element("record.todo")
        XCTAssertTrue(match.waitForExistence(timeout: 5))
        let check = app.buttons.matching(NSPredicate(format: "identifier == 'todo.toggle' AND label == 'Mark complete'")).firstMatch
        let uncheck = app.buttons.matching(NSPredicate(format: "identifier == 'todo.toggle' AND label == 'Mark incomplete'")).firstMatch
        XCTAssertTrue(check.waitForExistence(timeout: 5))
        check.tap()
        XCTAssertTrue(uncheck.waitForExistence(timeout: 5))
        uncheck.tap()
        XCTAssertTrue(check.waitForExistence(timeout: 5))
        match.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        XCTAssertEqual(title.value as? String, "Confirm pickup")
        XCTAssertEqual(notes.value as? String, "Parcel 618")
        title.coordinate(withNormalizedOffset: CGVector(dx: 0.93, dy: 0.5)).tap()
        title.typeText(" today")
        save.tap()
        XCTAssertTrue(save.waitForNonExistence(timeout: 5))
        match.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        XCTAssertTrue((title.value as? String)?.contains("today") == true)
        snapshot("en-todo-detail")
        let delete = app.buttons["todo.delete"]
        if !delete.exists || !delete.isHittable { app.swipeUp() }
        XCTAssertTrue(delete.appears(within: 4))
        delete.tap()
        let confirm = app.alerts.buttons["Delete"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 4))
        app.alerts.buttons["Cancel"].tap()
        XCTAssertTrue(delete.waitForExistence(timeout: 4))
        delete.tap()
        XCTAssertTrue(confirm.waitForExistence(timeout: 4))
        confirm.tap()
        XCTAssertTrue(save.waitForNonExistence(timeout: 5))
        XCTAssertTrue(match.waitForNonExistence(timeout: 5))
    }

    @MainActor
    func testOlderToDoRecordsRemainReadable() {
        let app = launchDemo()
        app.tabBars.buttons["Library"].tap()
        let link = app.descendants(matching: .any).matching(identifier: "library.todo").firstMatch
        XCTAssertTrue(link.waitForExistence(timeout: 5))
        link.tap()
        let row = app.descendants(matching: .any).matching(identifier: "record.todo").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["todo.new"].exists)
        XCTAssertFalse(app.buttons["todo.toggle"].exists)
        row.tap()
        XCTAssertTrue(app.staticTexts["Finish practice questions"].waitForExistence(timeout: 5))
    }

    @MainActor
    func testOpenChatFromRecentSearchRecords() {
        let app = launchDemo()
        app.tabBars.buttons["Search & Ask"].tap()
        let chat = app.descendants(matching: .any).matching(identifier: "record.chat").firstMatch
        XCTAssertTrue(chat.waitForExistence(timeout: 5))
        chat.tap()
        XCTAssertTrue(app.staticTexts["Where should I start?"].waitForExistence(timeout: 5))
        snapshot("en-chat")
    }

    @MainActor
    func testAllChatsAndLongPress() {
        let app = launchDemo()
        app.tabBars.buttons["Search & Ask"].tap()
        XCTAssertFalse(app.buttons["mode.chat"].exists)
        app.buttons["chat.history"].tap()
        let row = app.descendants(matching: .any).matching(identifier: "record.chat").firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        snapshot("en-chats")
        row.press(forDuration: 1.1)
        for action in ["Copy title", "Share"] {
            let item = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", action)).firstMatch
            XCTAssertTrue(item.waitForExistence(timeout: 5), action)
        }
    }

    @MainActor
    func testContinueExistingChatAndStartAnother() {
        let app = launchDemo()
        app.tabBars.buttons["Search & Ask"].tap()
        app.buttons["chat.history"].tap()
        let chat = app.descendants(matching: .any).matching(identifier: "record.chat").firstMatch
        XCTAssertTrue(chat.waitForExistence(timeout: 5))
        chat.tap()
        let input = app.descendants(matching: .any).matching(identifier: "chat.input").firstMatch
        XCTAssertTrue(input.waitForExistence(timeout: 5))
        input.tap()
        input.typeText("Next lesson")
        app.buttons["search.submit"].tap()
        XCTAssertTrue(app.staticTexts["Next lesson"].waitForExistence(timeout: 6))
        let actions = app.buttons["chat.actions"]
        XCTAssertTrue(actions.waitForExistence(timeout: 5))
        snapshot("en-follow-up")
        // Older iOS exposes a SwiftUI Menu as two nested buttons. Tap the
        // visible center and verify that the actual menu opens on both OSes.
        let bounds = actions.frame
        XCTAssertTrue(app.frame.contains(bounds))
        // Allow fractional-point rounding in the accessibility frame.
        XCTAssertGreaterThanOrEqual(bounds.width, 44 - 0.001)
        XCTAssertGreaterThanOrEqual(bounds.height, 44 - 0.001)
        app.coordinate(withNormalizedOffset: .zero)
            .withOffset(CGVector(dx: bounds.midX, dy: bounds.midY)).tap()
        let find = app.buttons["Find in chat"]
        XCTAssertTrue(find.waitForExistence(timeout: 5))
        snapshot("en-chat-actions")
        find.tap()
        let field = app.descendants(matching: .any).matching(identifier: "chat.find").firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.tap()
        field.typeText("lesson")
        XCTAssertTrue(app.staticTexts["1/1"].waitForExistence(timeout: 5))
        app.buttons["chat.new"].tap()
        for id in ["chat.mic", "chat.camera", "chat.attach", "chat.model"] {
            XCTAssertTrue(app.descendants(matching: .any).matching(identifier: id).firstMatch.waitForExistence(timeout: 4), id)
        }
        XCTAssertFalse(app.staticTexts["Next lesson"].exists)
    }

    @MainActor
    func testAccountDeletionIsSeparateAndCanBeCancelledWithoutAServerRequest() {
        let app = launchDemo(account: true)
        openSettings(app)
        let account = app.descendants(matching: .any).matching(identifier: "settings.account").firstMatch
        XCTAssertTrue(account.waitForExistence(timeout: 5))
        account.tap()
        let delete = app.buttons["account.delete"]
        XCTAssertTrue(delete.waitForExistence(timeout: 5))
        if !delete.isHittable { app.swipeUp() }
        delete.tap()
        XCTAssertTrue(app.textFields["account.delete.email"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["account.delete.code"].exists)
        let review = app.buttons["account.delete.review"]
        if !review.isHittable { app.swipeUp() }
        XCTAssertTrue(review.exists)
        XCTAssertFalse(review.isEnabled)
        app.navigationBars.buttons["Cancel"].firstMatch.tap()
        XCTAssertTrue(app.buttons["cloud.signOut"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["connection.disconnect"].exists)
    }

    @MainActor
    func testAskShowsAutoAndThreeLevelsAndNewChatReturnsToDesktopLevel() {
        let app = launchDemo(account: true, maxPlan: true)
        app.tabBars.buttons["Search & Ask"].tap()
        app.buttons["mode.ask"].tap()
        let models = app.descendants(matching: .any).matching(identifier: "chat.model")
        func selected(_ name: String) -> XCUIElement {
            models.matching(NSPredicate(format: "label CONTAINS %@", name)).firstMatch
        }
        let first = selected("Light")
        XCTAssertTrue(first.waitForExistence(timeout: 6))
        snapshot("en-ask-plan")
        first.tap()
        func entry(_ name: String) -> XCUIElement {
            app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@",
                                             "chat.level." + name.lowercased(), name)).firstMatch
        }
        XCTAssertTrue(entry("Medium").waitForExistence(timeout: 5))
        XCTAssertTrue(entry("Light").exists)
        XCTAssertTrue(entry("Complex").exists)
        XCTAssertTrue(entry("Auto").exists)
        for hidden in ["Claude Haiku 5.5", "Gemini 3.5 Flash-Lite", "Account"] {
            XCTAssertFalse(app.buttons[hidden].exists)
        }
        XCTAssertFalse(app.switches["settings.includeRecords"].exists)
        snapshot("en-ask-models")
        entry("Medium").tap()
        XCTAssertTrue(selected("Medium").waitForExistence(timeout: 5))
        selected("Medium").tap()
        XCTAssertTrue(entry("Auto").waitForExistence(timeout: 5))
        entry("Auto").tap()
        XCTAssertTrue(selected("Auto").waitForExistence(timeout: 5))
        app.buttons["chat.new"].tap()
        XCTAssertTrue(first.waitForExistence(timeout: 5))
    }

    @MainActor
    func testSampleMembershipAndDestructiveConfirmations() {
        let app = launchDemo(account: true)
        app.tabBars.buttons["Search & Ask"].tap()
        app.buttons["mode.ask"].tap()
        let plan = app.descendants(matching: .any).matching(identifier: "chat.plan").firstMatch
        XCTAssertTrue(plan.waitForExistence(timeout: 6))
        XCTAssertEqual(plan.value as? String, "Gift")
        app.tabBars.buttons["Transfer"].tap()
        openSettings(app)
        let summary = app.descendants(matching: .any).matching(identifier: "settings.membership").firstMatch
        XCTAssertTrue(summary.waitForExistence(timeout: 5))
        let security = app.descendants(matching: .any).matching(identifier: "settings.security").firstMatch
        XCTAssertTrue(security.waitForExistence(timeout: 5))
        XCTAssertEqual(summary.label, "Usage")
        XCTAssertEqual(summary.value as? String, "95%")
        XCTAssertGreaterThan(summary.frame.midY, security.frame.midY)
        XCTAssertLessThan(summary.frame.minY - security.frame.maxY, 6)
        snapshot("en-membership-summary")
        summary.tap()
        XCTAssertTrue(app.navigationBars["Usage"].waitForExistence(timeout: 5))
        snapshot("en-usage-details")
        app.navigationBars["Usage"].buttons.element(boundBy: 0).tap()
        let account = app.descendants(matching: .any).matching(identifier: "settings.account").firstMatch
        XCTAssertTrue(account.waitForExistence(timeout: 5))
        account.tap()
        let signOut = app.buttons["cloud.signOut"]
        let remove = app.buttons["connection.disconnect"]
        XCTAssertTrue(signOut.waitForExistence(timeout: 5))
        XCTAssertTrue(remove.exists)
        snapshot("en-account")
        let alert = app.alerts.firstMatch
        // iOS 26 can expose the same alert button twice at the same frame.
        func alertButton(_ label: String) -> XCUIElement {
            alert.buttons.matching(NSPredicate(format: "label == %@", label)).firstMatch
        }
        for (action, label) in [(signOut, "Sign out"), (remove, "Remove offline copy")] {
            action.tap()
            XCTAssertTrue(alert.waitForExistence(timeout: 5))
            XCTAssertTrue(alertButton(label).exists)
            if label == "Sign out" { snapshot("en-account-confirm") }
            alertButton("Cancel").tap()
            XCTAssertTrue(alert.waitForNonExistence(timeout: 5))
            XCTAssertTrue(signOut.waitForExistence(timeout: 4))
        }
        signOut.tap()
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alertButton("Sign out").tap()
        XCTAssertTrue(app.secureTextFields["cloud.password"].waitForExistence(timeout: 5))
        let google = app.buttons["cloud.google"]
        XCTAssertTrue(google.waitForExistence(timeout: 5))
        XCTAssertTrue(google.isHittable)
        XCTAssertTrue(google.label.contains("Sign in with Google"))
        let primary = app.buttons["cloud.signIn"]
        XCTAssertTrue(primary.exists)
        XCTAssertGreaterThan(google.frame.minY, primary.frame.maxY)
        XCTAssertEqual(google.frame.midX, primary.frame.midX, accuracy: 2)
        XCTAssertGreaterThanOrEqual(google.frame.height, 44)
        snapshot("en-account-sign-in")
        XCTAssertFalse(signOut.exists)
        XCTAssertTrue(remove.exists)
        if !remove.isHittable { app.swipeUp() }
        remove.tap()
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alertButton("Remove offline copy").tap()
        XCTAssertTrue(app.buttons["welcome.demo"].waitForExistence(timeout: 6))
    }

    @MainActor
    func testLanguageSwitchInSettings() {
        let app = launchDemo(account: true)
        openSettings(app)
        let menu = app.descendants(matching: .any).matching(identifier: "settings.language").firstMatch
        XCTAssertTrue(menu.waitForExistence(timeout: 5))
        menu.tap()
        app.buttons["简体中文"].tap()
        XCTAssertTrue(app.navigationBars["设置"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.switches["settings.includeRecords"].exists)
        XCTAssertFalse(app.staticTexts["附带相关记忆"].exists)
        let usage = app.descendants(matching: .any).matching(identifier: "settings.membership").firstMatch
        XCTAssertEqual(usage.label, "用量")
        XCTAssertEqual(usage.value as? String, "95%")
        snapshot("zh-Hans-settings")
        closeSettings(app)
        XCTAssertTrue(app.tabBars.buttons["秒传"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.tabBars.buttons.element(boundBy: 1).label, "消息")
        openSettings(app)
        menu.tap()
        app.buttons["跟随系统"].tap()
        XCTAssertTrue(app.navigationBars["Settings"].waitForExistence(timeout: 5))
        closeSettings(app)
        XCTAssertTrue(app.tabBars.buttons["Transfer"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.tabBars.buttons.element(boundBy: 1).label, "Messages")
    }

    @MainActor
    func testModelPreferencesAreScopedToTheirLevelInUsage() {
        let app = launchDemo(language: "zh-Hans", account: true, maxPlan: true)
        app.tabBars.buttons["搜索问答"].tap()
        app.buttons["mode.ask"].tap()
        let label = app.descendants(matching: .any).matching(identifier: "chat.model")
            .matching(NSPredicate(format: "label CONTAINS %@", "轻量")).firstMatch
        XCTAssertTrue(label.waitForExistence(timeout: 6))
        label.tap()
        let medium = app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@",
                                                       "chat.level.medium", "中等")).firstMatch
        XCTAssertTrue(medium.waitForExistence(timeout: 5))
        snapshot("zh-Hans-ask-levels")
        medium.tap()
        app.tabBars.buttons["秒传"].tap()
        openSettings(app)
        XCTAssertFalse(app.switches["settings.includeRecords"].exists)
        let usage = app.descendants(matching: .any).matching(identifier: "settings.membership").firstMatch
        XCTAssertTrue(usage.waitForExistence(timeout: 6))
        usage.tap()
        func item(_ level: String) -> XCUIElement {
            app.descendants(matching: .any).matching(identifier: "usage.level." + level).firstMatch
        }
        let light = item("light")
        XCTAssertTrue(light.waitForExistence(timeout: 6))
        XCTAssertGreaterThanOrEqual(light.frame.height, 44)
        XCTAssertEqual(light.value as? String, "自动")
        XCTAssertTrue(item("medium").exists)
        XCTAssertTrue(item("complex").exists)
        snapshot("zh-Hans-usage-models")
        light.tap()
        let lite = app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@",
                                                     "usage.model.gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite")).firstMatch
        XCTAssertTrue(lite.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Claude Sonnet 5.5"].exists)
        XCTAssertFalse(app.buttons["Gemini 4 Carbon"].exists)
        snapshot("zh-Hans-light-models")
        lite.tap()
        let changed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "Gemini 3.5 Flash-Lite"),
                                                object: light)
        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 5), .completed)
        XCTAssertEqual(item("medium").value as? String, "自动")
        XCTAssertEqual(item("complex").value as? String, "自动")
        // Target the title even when a long model name moves the value's frame.
        light.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5)).tap()
        let auto = app.buttons.matching(NSPredicate(format: "identifier == %@ OR label == %@",
                                                     "usage.model.auto", "自动")).firstMatch
        XCTAssertTrue(auto.waitForExistence(timeout: 5))
        auto.tap()
        let reset = XCTNSPredicateExpectation(predicate: NSPredicate(format: "value == %@", "自动"), object: light)
        XCTAssertEqual(XCTWaiter.wait(for: [reset], timeout: 5), .completed)
    }

    @MainActor
    func testSecurityAndComputerNickname() {
        let app = launchDemo()
        openSettings(app)
        let name = app.buttons["settings.computerName"]
        XCTAssertTrue(name.waitForExistence(timeout: 6))
        if !name.isHittable { app.swipeDown() }
        name.tap()
        let dialog = app.alerts.firstMatch
        let field = dialog.textFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 4))
        field.tap()
        field.typeText("Cabin")
        dialog.buttons.matching(NSPredicate(format: "label == %@", "Save")).firstMatch.tap()
        XCTAssertTrue(dialog.waitForNonExistence(timeout: 4))
        XCTAssertEqual(name.value as? String, "Cabin")
        closeSettings(app)
        XCTAssertTrue(app.tabBars.buttons["Transfer"].isSelected)
        let send = app.descendants(matching: .any).matching(identifier: "transfer.destination").firstMatch
        XCTAssertTrue(send.waitForExistence(timeout: 5))
        XCTAssertTrue(send.label.contains("Cabin"))
        snapshot("en-computer-name")
        openSettings(app)
        let security = app.descendants(matching: .any).matching(identifier: "settings.security").firstMatch
        XCTAssertTrue(security.waitForExistence(timeout: 5))
        if !security.isHittable { app.swipeDown() }
        security.tap()
        XCTAssertTrue(app.switches.matching(identifier: "security.immediate").firstMatch.waitForExistence(timeout: 5))
        snapshot("en-security")
    }

    @MainActor
    func testRemindersAndCalendarGoToTheComputerWithOneTap() {
        // The first two taps run into something, the third one works
        let app = launchDemo(language: "zh-Hans", importing: "denied,offline,slow")
        openSettings(app)
        let row = app.descendants(matching: .any).matching(identifier: "settings.import").firstMatch
        XCTAssertTrue(row.appears(within: 5))
        row.tap()
        let start = app.buttons["import.start"], title = app.staticTexts["import.title"], close = app.buttons["import.close"]
        XCTAssertTrue(start.appears(within: 5))
        XCTAssertEqual(title.label, "带到电脑上")
        snapshot("zh-Hans-import")
        start.tap()
        XCTAssertTrue(app.buttons["import.settings"].appears(within: 5))
        snapshot("zh-Hans-import-denied")
        app.buttons["import.later"].tap()
        XCTAssertTrue(row.appears(within: 5))
        row.tap()
        XCTAssertTrue(start.appears(within: 5))
        start.tap()
        XCTAssertTrue(app.staticTexts["import.error"].waitForExistence(timeout: 8))
        snapshot("zh-Hans-import-offline")
        start.tap()
        XCTAssertTrue(close.waitForExistence(timeout: 10))
        XCTAssertEqual(title.label, "等电脑收到")
        snapshot("zh-Hans-import-waiting")
        let stop = app.buttons["import.stop"]
        XCTAssertTrue(stop.waitForExistence(timeout: 12))
        XCTAssertEqual(title.label, "已经在电脑上了")
        snapshot("zh-Hans-import-done")
        close.tap()
        XCTAssertTrue(row.appears(within: 5))
        XCTAssertEqual(row.value as? String, "自动更新中")
        snapshot("zh-Hans-import-settings")
        row.tap()
        stop.tap()
        XCTAssertTrue(start.appears(within: 5))
        XCTAssertTrue(app.staticTexts["已停止更新，导入的内容会保留。"].exists)
        snapshot("zh-Hans-import-stopped")
    }

    @MainActor
    func testFavoriteRecords() {
        let app = launchDemo()
        app.tabBars.buttons["Library"].tap()
        app.descendants(matching: .any).matching(identifier: "library.favorite").firstMatch.tap()
        for id in ["record.screen", "record.file"] {
            let record = app.descendants(matching: .any).matching(identifier: id).firstMatch
            XCTAssertTrue(record.waitForExistence(timeout: 5), id)
        }
        snapshot("en-favorites")
    }

    @MainActor
    func testComputerIndicatorOnTransfer() {
        for (status, language, text) in [("online", "en", "Computer online"), ("offline", "zh-Hans", "电脑离线")] {
            let app = launchDemo(language: language, computer: status)
            let indicator = app.descendants(matching: .any).matching(identifier: "transfer.computerStatus").firstMatch
            XCTAssertTrue(indicator.waitForExistence(timeout: 6))
            XCTAssertEqual(indicator.label, text)
            XCTAssertTrue(app.buttons["transfer.files"].isHittable)
            snapshot("computer-" + status)
            app.terminate()
        }
    }

    @MainActor
    func testCompactTransferAndConnectionTips() {
        let app = launchDemo()
        let firstShare = app.buttons.matching(identifier: "transfer.share").firstMatch
        XCTAssertTrue(firstShare.waitForExistence(timeout: 6))
        XCTAssertTrue(firstShare.isHittable)
        XCTAssertTrue(app.buttons["transfer.files"].exists)
        XCTAssertFalse(app.buttons["transfer.files"].isEnabled, "Sending must stay disabled in the demo")
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "transfer.photos").firstMatch.exists)
        XCTAssertFalse(app.staticTexts["Tap to open. Touch and hold to copy, share or save."].exists)
        let advice = app.descendants(matching: .any).matching(
            NSPredicate(format: "label CONTAINS 'cellular data'")
        ).firstMatch
        XCTAssertFalse(advice.exists)
        openSettings(app)
        let tips = app.descendants(matching: .any).matching(
            NSPredicate(format: "label == 'Transfer tips'")
        ).firstMatch
        if !tips.exists || !tips.isHittable { app.swipeUp() }
        XCTAssertTrue(tips.waitForExistence(timeout: 5))
        tips.tap()
        XCTAssertTrue(advice.waitForExistence(timeout: 5))
        snapshot("en-transfer-tips")
    }

    @MainActor
    func testLongPressTransferOffersFileActions() {
        let app = launchDemo()
        let file = app.buttons.matching(identifier: "transfer.open").firstMatch
        XCTAssertTrue(file.waitForExistence(timeout: 6))
        file.press(forDuration: 1.1)
        for action in ["Copy image", "Share", "Save to Files"] {
            let button = app.descendants(matching: .any).matching(
                NSPredicate(format: "label == %@", action)
            ).firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 5), action)
        }
        snapshot("en-transfer-menu")
    }

    @MainActor
    func testSimplifiedChineseDemo() {
        let app = launchDemo(language: "zh-Hans")
        app.tabBars.buttons["搜索问答"].tap()
        XCTAssertTrue(app.buttons["search.submit"].waitForExistence(timeout: 4))
        snapshot("zh-Hans-search")
        app.buttons["mode.ask"].tap()
        XCTAssertTrue(app.buttons["chat.mic"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["chat.suggestion.1"].waitForExistence(timeout: 5))
        snapshot("zh-Hans-ask")
        let library = app.tabBars.buttons["记录库"]
        XCTAssertTrue(library.waitForExistence(timeout: 5))
        library.tap()
        XCTAssertTrue(app.descendants(matching: .any).matching(identifier: "library.clip").firstMatch.waitForExistence(timeout: 5))
        snapshot("zh-Hans-library")
        app.descendants(matching: .any).matching(identifier: "library.timeline").firstMatch.tap()
        let receipt = app.descendants(matching: .any).matching(identifier: "record.screen").firstMatch
        XCTAssertTrue(receipt.waitForExistence(timeout: 5))
        snapshot("zh-Hans-timeline")
        app.tabBars.buttons["秒传"].tap()
        let file = app.buttons.matching(identifier: "transfer.open").element(boundBy: 1)
        XCTAssertTrue(file.waitForExistence(timeout: 6))
        snapshot("zh-Hans-transfer")
        file.press(forDuration: 1.1)
        let copyText = app.descendants(matching: .any).matching(
            NSPredicate(format: "label == %@", "复制文字")
        ).firstMatch
        XCTAssertTrue(copyText.waitForExistence(timeout: 5))
        snapshot("zh-Hans-transfer-menu")
    }
}
