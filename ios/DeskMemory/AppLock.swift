import LocalAuthentication
import SwiftUI

/// Only the re-lock timing is stored. The device passcode and biometric data
/// are handled by iOS and never enter DeskMemory's storage or account API.
@MainActor
final class AppLock: ObservableObject {
    enum Result: Equatable {
        case verified, cancelled, needsPasscode, failed
        var message: String? {
            switch self {
            case .verified, .cancelled: return nil
            case .needsPasscode:
                return wording("Set a passcode in iPhone Settings first.", "请先在 iPhone 系统设置中开启锁屏密码。")
            case .failed: return wording("Couldn’t verify. Try again.", "验证失败，请重试。")
            }
        }
    }

    static let key = "DeskMemory.requireUnlockEveryTime"
    private let defaults: UserDefaults
    @Published private(set) var immediate: Bool
    @Published private(set) var changing = false
    private var context: LAContext?
    private var epoch = UUID()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        immediate = defaults.bool(forKey: Self.key)
    }

    /// A nil duration means a cold launch. The original one-minute grace
    /// period for protected records remains the minimum protection.
    func requiresUnlock(privateRecords: Bool, away: Duration?) -> Bool {
        immediate || (privateRecords && (away.map { $0 >= .seconds(60) } ?? true))
    }

    func wentToBackground() {
        epoch = UUID()
        context?.invalidate()
        context = nil
    }

    func authenticate(_ reason: String) async -> Result {
        guard context == nil, !Task.isCancelled else { return .cancelled }
        let challenge = LAContext()
        context = challenge
        defer { if context === challenge { context = nil } }
        let policy = LAPolicy.deviceOwnerAuthentication
        var error: NSError?
        guard challenge.canEvaluatePolicy(policy, error: &error) else {
            return error?.code == LAError.Code.passcodeNotSet.rawValue ? .needsPasscode : .failed
        }
        do {
            let ok = try await challenge.evaluatePolicy(policy, localizedReason: reason)
            guard context === challenge, !Task.isCancelled else { return .cancelled }
            return ok ? .verified : .failed
        } catch let issue as LAError {
            switch issue.code {
            case .systemCancel, .appCancel, .userCancel: return .cancelled
            case .passcodeNotSet: return .needsPasscode
            default: return .failed
            }
        } catch { return .failed }
    }

    func setImmediate(_ enabled: Bool, verify: @MainActor () async -> Result) async -> Result {
        guard !changing else { return .cancelled }
        guard immediate != enabled else { return .verified }
        let current = epoch
        changing = true
        defer { changing = false }
        let result = await verify()
        guard current == epoch, !Task.isCancelled else { return .cancelled }
        if result == .verified {
            defaults.set(enabled, forKey: Self.key)
            immediate = enabled
        }
        return result
    }
}

struct SecurityRow: View {
    @EnvironmentObject private var lock: AppLock
    var body: some View {
        NavigationLink {
            AppLockSettings()
        } label: {
            HStack {
                Label(wording("Security", "安全"), systemImage: "lock.shield")
                Spacer()
                Text(lock.immediate ? wording("Every time", "每次打开") : wording("After 1 min", "1 分钟后"))
                    .font(.subheadline).foregroundStyle(Paper.muted)
            }
        }
        .accessibilityIdentifier("settings.security")
    }
}

private struct AppLockSettings: View {
    @EnvironmentObject private var lock: AppLock
    @State private var status: String?
    @State private var change: Task<Void, Never>?

    var body: some View {
        List {
            Section {
                Toggle(isOn: Binding(get: { lock.immediate }, set: setLock)) {
                    Label(wording("Unlock every time", "每次打开都验证"), systemImage: "lock.fill")
                }
                .accessibilityIdentifier("security.immediate")
                .disabled(lock.changing)
                if let status {
                    Text(status).font(.callout).foregroundStyle(Paper.error)
                }
            } header: {
                Text(wording("App lock", "应用锁"))
            } footer: {
                Text(wording("Use Face ID, Touch ID or your iPhone passcode each time you open DeskMemory. When off, saved records still lock on launch and after a minute away.",
                             "打开 DeskMemory 时使用面容 ID、触控 ID 或 iPhone 锁屏密码验证。关闭后，重新启动或离开满 1 分钟仍需验证才能查看已保存的记录。"))
            }
        }
        .scrollContentBackground(.hidden).deskPage()
        .navigationTitle(wording("Security", "安全"))
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear { change?.cancel() }
    }

    private func setLock(_ enabled: Bool) {
        guard change == nil else { return }
        status = nil
        change = Task { @MainActor in
            defer { change = nil }
            let result = await lock.setImmediate(enabled) {
                await lock.authenticate(wording("Change the DeskMemory app lock.", "更改 DeskMemory 应用锁。"))
            }
            status = result.message
        }
    }
}
