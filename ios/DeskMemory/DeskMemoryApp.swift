import SwiftUI
import UIKit

@main
struct DeskMemoryApp: App {
    @StateObject private var connection = Connection()
    var body: some Scene {
        WindowGroup { PrivacyGate().environmentObject(connection) }
    }
}

// A separate window also covers presented sheets in the app switcher.
@MainActor
private final class SwitcherCover: ObservableObject {
    private var shield: UIWindow?
    func show() {
        guard shield == nil, let scene = UIApplication.shared.connectedScenes
            .compactMap({ $0 as? UIWindowScene }).first else { return }
        let window = UIWindow(windowScene: scene)
        window.windowLevel = .alert + 1
        window.isUserInteractionEnabled = true
        window.accessibilityViewIsModal = true
        window.rootViewController = UIHostingController(rootView: ZStack {
            DeskPaper()
            PixelBrain(side: 72)
        })
        shield = window
        window.isHidden = false
    }
    func hide() { shield?.isHidden = true; shield = nil }
}

private struct PrivacyGate: View {
    @EnvironmentObject var connection: Connection
    @Environment(\.scenePhase) private var phase
    @StateObject private var cover = SwitcherCover()
    @AppStorage(AppLanguage.defaultsKey) private var language = AppLanguage.system
    @StateObject private var lock = AppLock()
    @State private var left: ContinuousClock.Instant?
    @State private var unlocked = false
    @State private var checking = false
    @State private var failure: AppLock.Result?

    // On resume, the previous unlock state can still be visible for a frame
    // before the scene-phase handler evaluates the biometric timeout.
    private var presenceSession: UUID? {
        guard phase == .active, unlocked, left == nil, connection.cloudOnline else { return nil }
        return connection.modeID
    }

    var body: some View {
        Group {
            if unlocked {
                // Keep a draft or a file picker in place during a successful
                // re-authentication. The shield also covers any presented sheet.
                RootView()
                    .environmentObject(lock)
                    // Also keep scanner, account refresh, record views and
                    // transfers suspended until this return has been verified.
                    .environment(\.scenePhase, left == nil ? phase : .background)
                    .disabled(left != nil)
                    .accessibilityHidden(left != nil)
                    .opacity(left == nil ? 1 : 0)
            } else {
                ZStack {
                    DeskPaper()
                    VStack(spacing: 20) {
                        PixelBrain(side: 74)
                        if let failure {
                            Text(failure.message ?? wording("Unlock DeskMemory using your iPhone passcode or biometrics.",
                                                            "请用 iPhone 密码或生物识别解锁 DeskMemory。"))
                                .multilineTextAlignment(.center)
                            Button(wording("Unlock", "解锁")) { Task { await enter() } }
                                .buttonStyle(DeskButton(primary: true))
                                .accessibilityIdentifier("security.unlock")
                        } else { ProgressView() }
                    }.padding(32)
                }
            }
        }
        .environment(\.locale, language.locale)
        .task { if phase == .active, !unlocked, failure == nil { await enter() } }
        .onChange(of: phase) { _, value in
            if value == .active {
                // Biometric prompts and the system share sheet can make
                // the scene inactive. Only a real background trip re-locks.
                if checking { return }
                if failure != nil { cover.hide(); return }
                if unlocked && left == nil { cover.hide(); return }
                Task { await enter() }
            } else {
                cover.show()
                if value == .background {
                    left = .now
                    lock.wentToBackground()
                }
            }
        }
        // Publish only after local unlock. Switching accounts, locking the app
        // or leaving the foreground cancels both the timer and its HTTP task.
        .onChange(of: presenceSession, initial: true) { _, active in
            connection.setTodoForeground(active != nil)
        }
        .task(id: presenceSession) {
            guard presenceSession != nil, let snapshot = connection.presenceSnapshot else { return }
            await reportActivity(snapshot)
        }
        .task(id: phase) {
            guard phase == .active else { return }
            while !Task.isCancelled {
                // resume() checks immediately after unlocking or returning to the
                // foreground. Retry automatically if the previous fetch failed.
                let retrying = connection.snapshotProblem != nil
                let seconds = retrying ? 45 : 180
                do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
                guard !Task.isCancelled, phase == .active else { return }
                if unlocked && left == nil && connection.isSnapshot { await connection.refreshSnapshot() }
            }
        }
    }

    @MainActor private func reportActivity(_ snapshot: Snapshot) async {
        var marker: PhoneDrive.PresenceMarker?
        var backoff = 5
        while !Task.isCancelled, connection.presenceSnapshot === snapshot {
            let delay: Int
            do {
                let previous = marker
                marker = try await snapshot.withDrive { try await $0.publishPresence(previous) }
                delay = ProcessInfo.processInfo.isLowPowerModeEnabled ? 23 : 15
                backoff = 5
            } catch {
                // An optional status light must never interfere with offline
                // search, ask for a login or leave a network retry spinning.
                if Task.isCancelled { return }
                marker = nil
                delay = backoff
                backoff = min(90, backoff * 2)
            }
            do { try await Task.sleep(for: .seconds(delay)) } catch { return }
        }
    }

    @MainActor private func enter() async {
        guard !checking, phase == .active else { return }
        let departure = left
        checking = true
        failure = nil
        defer {
            checking = false
            if phase == .active {
                if departure != left && left != nil && failure == nil {
                    // A different background trip interrupted a pending check.
                    Task { await enter() }
                } else {
                    cover.hide()
                }
            }
        }
        let privateRecords = connection.hasSavedSession || (connection.session != nil && !connection.isDemo)
        if (!unlocked || departure != nil) &&
            lock.requiresUnlock(privateRecords: privateRecords, away: unlocked ? departure?.duration(to: .now) : nil) {
            let result = await lock.authenticate(wording("Unlock DeskMemory.", "解锁 DeskMemory。"))
            guard departure == left, phase != .background else { return }
            guard result == .verified else {
                unlocked = false
                failure = result
                return
            }
        }
        await connection.resume()
        guard departure == left, phase != .background else { return }
        unlocked = true
        left = nil
    }
}
