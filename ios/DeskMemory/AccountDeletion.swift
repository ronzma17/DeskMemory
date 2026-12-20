import SwiftUI

extension ChatCloud.DeletionTarget {
    func matches(confirmation: String, code: String) -> Bool {
        confirmation.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == email.lowercased()
            && code.utf8.count == 6 && code.utf8.allSatisfy { (48...57).contains($0) }
    }
}

enum AccountDeletionError: LocalizedError, Equatable {
    case input, delivery, code, payment, unknownResult, wait(Int)

    static func response(path: String, status: Int, body: ChatRelay.JSON?) -> Self? {
        switch path {
        case "/v1/pin/code":
            if status == 429 { return .wait(max(1, body?["retry_after"] as? Int ?? 60)) }
            return .delivery
        case "/v1/pin/check":
            return status == 400 || status == 429 ? .code : nil
        case "/v1/account/delete":
            if status == 403 { return .code }
            return status == 409 ? .payment : .unknownResult
        default: return nil
        }
    }

    var errorDescription: String? {
        switch self {
        case .input:
            return wording("Enter the account email and six-digit code.", "请填写账号邮箱和六位验证码。")
        case .delivery:
            return wording("Couldn’t confirm delivery. Check your inbox or request another code later.",
                           "无法确认验证码是否已发送。请检查收件箱，或稍后重新获取。")
        case .code:
            return wording("Incorrect or expired code. Check the latest email or request a new code.",
                           "验证码错误或已过期。请查看最新邮件或重新获取验证码。")
        case .payment:
            return wording("Check for a pending payment or refund. Once resolved, request a new code. If you need help, contact support@mydeskmemory.com.",
                           "请检查是否有待处理的付款或退款。处理完后请重新获取验证码。如需帮助，请联系 support@mydeskmemory.com。")
        case .unknownResult:
            return wording("We couldn’t confirm the result. The account or subscription may have changed. Check your account or contact support@mydeskmemory.com before trying again.",
                           "未能确认删除结果，账号或订阅状态可能已变化。再次操作前请核对账号，或联系 support@mydeskmemory.com。")
        case .wait(let seconds):
            return wording("Please wait \(seconds) seconds before requesting another code.",
                           "请等待 \(seconds) 秒后再获取验证码。")
        }
    }
}

struct AccountDeletionView: View {
    @ObservedObject var cloud: ChatCloud
    let target: ChatCloud.DeletionTarget
    @Environment(\.dismiss) private var dismiss
    @State private var confirmation = ""
    @State private var code = ""
    @State private var sent = false
    @State private var cooldown = 0
    @State private var busy = false
    @State private var confirming = false
    @State private var issue: String?
    @State private var refund: Int?

    var body: some View {
        NavigationStack {
            Group {
                if let refund {
                    receipt(refund)
                } else if cloud.deletionTarget?.id != target.id {
                    ContentUnavailableView(wording("Sign in again", "请重新登录"), systemImage: "person.crop.circle")
                } else {
                    deletionForm
                }
            }
            .navigationTitle(wording("Delete account", "删除账号"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(refund == nil ? wording("Cancel", "取消") : wording("Done", "完成")) { dismiss() }
                        .disabled(busy)
                }
            }
        }
        .interactiveDismissDisabled(busy)
        .privacySensitive()
        .task(id: cooldown) {
            guard cooldown > 0 else { return }
            do { try await Task.sleep(for: .seconds(1)) } catch { return }
            cooldown -= 1
        }
    }

    private var deletionForm: some View {
        Form {
            Section {
                Label(target.email, systemImage: "person.crop.circle").font(.headline)
                Text(wording("Your account and cloud keys will be permanently deleted. Your subscription ends immediately and all credits, including purchased credits, are lost.",
                             "账号和云端密钥将被永久删除。订阅立即终止，所有点数（含加购点数）都会清零。"))
                Text(wording("Save important files first. Your computer, this iPhone and Google Drive keep their own copies. Encrypted backups may become unreadable.",
                             "请先另存重要文件。电脑、本机和 Google Drive 中的副本会保留，加密备份可能无法再恢复。"))
                    .foregroundStyle(Paper.muted)
            } header: {
                Text(wording("Before you continue", "删除前请确认"))
            }
            Section {
                TextField(wording("Retype your account email", "重新输入账号邮箱"), text: $confirmation)
                    .keyboardType(.emailAddress)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .accessibilityIdentifier("account.delete.email")
                Button {
                    begin(deleting: false)
                } label: {
                    if cooldown > 0 {
                        Text(wording("Resend in \(cooldown)s", "\(cooldown) 秒后可重发"))
                    } else {
                        Text(sent ? wording("Resend code", "重新发送验证码") : wording("Email me a code", "发送邮箱验证码"))
                    }
                }
                .accessibilityIdentifier("account.delete.send")
                .disabled(cooldown > 0)
                TextField(wording("Six-digit code", "六位验证码"), text: $code)
                    .keyboardType(.numberPad).textContentType(.oneTimeCode)
                    .accessibilityIdentifier("account.delete.code")
            } footer: {
                Text(sent ? wording("Code sent. It expires in 10 minutes. Check Junk, Spam and Other.",
                                    "验证码已发送，10 分钟内有效。请同时检查垃圾邮件和「其他」收件箱。")
                     : wording("The code goes to the signed-in account shown above.", "验证码只会发到上方已登录的账号邮箱。"))
            }
            Section {
                if busy {
                    ProgressView(wording("Please wait…", "正在处理…"))
                } else if let issue {
                    Text(issue).foregroundStyle(Paper.error)
                }
                Button(wording("Delete account", "删除账号"), role: .destructive) { confirming = true }
                    .disabled(!target.matches(confirmation: confirmation, code: code))
                    .accessibilityIdentifier("account.delete.review")
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .scrollContentBackground(.hidden).deskPage()
        .disabled(busy || cloud.loading)
        .alert(wording("Permanently delete account?", "永久删除账号？"), isPresented: $confirming) {
            Button(wording("Delete permanently", "永久删除"), role: .destructive) { begin(deleting: true) }
                .accessibilityIdentifier("account.delete.confirm")
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: {
            Text(wording("Delete \(target.email) on all devices and end any subscription now? This can’t be undone.",
                         "确定永久删除 \(target.email) 在所有设备上的账号并立即终止订阅？此操作无法撤销。"))
        }
    }

    private func receipt(_ cents: Int) -> some View {
        ScrollView {
            VStack(spacing: 16) {
                Image(systemName: "checkmark.circle.fill").font(.largeTitle).foregroundStyle(Paper.success)
                Text(wording("Account deleted", "账号已删除")).font(.title2.bold())
                if cents > 0 {
                    let amount = (Double(cents) / 100).formatted(.currency(code: "USD"))
                    Text(wording("An annual plan refund of \(amount) was requested.", "已申请退还年付套餐费用 \(amount)。"))
                }
                Text(wording("You’re signed out. To erase local records, use Remove offline copy in Settings → DeskMemory account.",
                             "你已退出登录。如需清除本机记录，请在「设置 → DeskMemory 账号」选择「删除离线副本」。"))
                if let warning = cloud.issue {
                    Text(warning).foregroundStyle(Paper.error)
                }
            }.multilineTextAlignment(.center).padding(24)
        }
        .deskPage()
    }

    private func begin(deleting: Bool) {
        guard !busy else { return }
        busy = true
        issue = nil
        Task { @MainActor in
            defer { busy = false }
            do {
                if deleting {
                    refund = try await cloud.deleteAccount(target, confirmation: confirmation, code: code)
                    confirmation = ""
                    code = ""
                } else {
                    try await cloud.sendDeletionCode(for: target)
                    sent = true
                    code = ""
                    cooldown = 60
                }
            } catch {
                if let failure = error as? AccountDeletionError, case .wait(let seconds) = failure {
                    cooldown = seconds
                }
                if deleting { code = "" }
                issue = error.localizedDescription
            }
        }
    }
}
