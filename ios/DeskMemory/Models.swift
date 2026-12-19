import Foundation

struct SessionInfo: Codable {
    let name: String
    let ai: Bool
    let today: String
    let maxBytes: Int
    let expires: Double
    var tzOffset: Int? = nil
}

struct RecordPage: Codable {
    let items: [Record]
    let next: String
}

struct Record: Codable, Identifiable, Hashable {
    // Identity within a category. A mixed list must also include kind in its key.
    let id: String
    let kind: String
    let title: String
    let text: String
    let ts: Double
    let app: String
    let image: Bool
    var done: Bool? = nil
    var turns: [Turn]? = nil

    var rowID: String { kind + "/" + id }
}

struct Turn: Codable, Hashable {
    let q: String
    let answer: String
    let ts: Double
}

struct Answer: Codable {
    let answer: String
    let model: String
    var points: Int? = nil
    let sources: [Record]
}

struct DropFile: Codable, Identifiable, Hashable {
    let id: String
    let name: String
    let size: Int
    let ts: Double
}

struct PhoneError: LocalizedError {
    let code: String

    init(_ code: String) { self.code = code }

    var errorDescription: String? {
        let zh = Locale.preferredLanguages.first?.hasPrefix("zh") ?? false
        switch code {
        case "icloud_unavailable": return zh ? "请在 iPhone 设置中开启 iCloud 云盘，并确认此版本支持 iCloud。" : "Turn on iCloud Drive in Settings and check that this build supports iCloud."
        case "icloud_wait": return zh ? "还没收到 Mac 的记录。请确认两端使用同一 Apple 账户，并已开启 iCloud 云盘。" : "Still waiting for your Mac. Check that both devices use the same Apple Account with iCloud Drive on."
        case "icloud_changed": return zh ? "iCloud 账户已更改。请切回原账户或重新扫码配对。" : "Your iCloud account changed. Switch back or scan a new code to pair."
        case "drive_config": return zh ? "此版本未配置 Google 登录，请安装支持 Google Drive 的版本。" : "This build needs Google sign-in configured. Install a version with Google Drive support."
        case "drive_auth": return zh ? "请用电脑端相同的 Google 账号重新授权。" : "Sign in again with the Google account used on your computer."
        case "drive_missing": return zh ? "还没收到记录。请确认两端使用同一个 Google 账号。" : "No records received yet. Check that both devices use the same Google account."
        case "drive_quota": return zh ? "请检查 Google 云端硬盘剩余空间，稍后再试。" : "Check your Drive storage and try again."
        case "cloud_offline": return zh ? "暂时无法连接云端。联网后重试，已保存的记录仍可查阅。" : "Check your connection and retry. Saved records remain available."
        case "qr": return zh ? "请扫描电脑上最新的 DeskMemory 二维码。" : "Scan the current DeskMemory QR code on your computer."
        case "unauthorized": return zh ? "配对已失效。请在电脑上生成新二维码。" : "Pairing expired. Generate a new QR code on your computer."
        case "locked": return zh ? "请先在电脑上解锁 DeskMemory，再重新配对。" : "Unlock DeskMemory on your computer, then pair again."
        case "busy": return zh ? "电脑正忙，请稍后再试。" : "Your computer is busy. Try again shortly."
        case "missing": return zh ? "这条记录或文件已不可用。" : "This record or file is no longer available."
        case "invalid": return zh ? "请求无效，请刷新后重试。" : "Invalid request. Refresh and try again."
        case "too_large": return zh ? "文件超过传输大小限制。" : "This file exceeds the transfer limit."
        case "keychain": return zh ? "无法安全读取或保存配对。请先解锁 iPhone。" : "Can’t access the saved pairing. Unlock your iPhone and try again."
        case "storage": return zh ? "无法保存文件。请检查两台设备的可用空间。" : "Couldn’t save the file. Check available space on both devices."
        case "folder_missing": return zh ? "请在同步目录中确认 To iPhone 和 From iPhone 都存在。部分云盘不会同步空文件夹。" : "Check that To iPhone and From iPhone both exist in the sync folder. Some providers skip empty folders."
        case "folder_access": return zh ? "无法访问同步目录。请在「文件」中确认云盘已登录并重新选择文件夹。" : "Check the provider in Files, then select the sync folder again."
        case "local_file": return zh ? "无法读取所选文件。请先下载到本机再试。" : "Can’t read this file. Download it to your iPhone and try again."
        case "bad_question": return zh ? "请换一个简短的问题。" : "Try a shorter question."
        case "ai_disabled": return zh ? "请先在电脑上允许手机使用 AI。" : "Enable AI for this phone on your computer first."
        case "signin": return zh ? "请先在电脑上的 DeskMemory 登录。" : "Sign in to DeskMemory on your computer first."
        case "gift_pending": return zh ? "请先在电脑上领取体验点数。" : "Claim your welcome credits on your computer first."
        case "credits": return zh ? "点数不足，请在电脑上查看余额。" : "Insufficient credits. Check your balance on your computer."
        case "ai_unavailable": return zh ? "AI 暂时不可用，请在电脑上检查 AI 设置。" : "AI is unavailable. Check AI settings on your computer."
        case "incomplete": return zh ? "传输未完成，请重试。" : "The transfer was incomplete. Try again."
        case "timeout": return zh ? "连接超时。请检查电脑和网络状态。" : "The connection timed out. Check your computer and network."
        case "offline": return zh ? "请确认电脑已唤醒，且两台设备都已连接到同一个 Tailscale 网络。" : "Check that your computer is awake and both devices are on the same Tailscale network."
        case "trust": return zh ? "无法验证电脑身份。请重新扫描电脑上的二维码。" : "Couldn’t verify your computer. Scan its QR code again."
        case "demo": return zh ? "配对电脑后即可传输文件。" : "Pair a computer to transfer files."
        default: return zh ? "电脑暂时无法处理请求，请稍后再试。" : "Your computer couldn’t process the request. Try again shortly."
        }
    }
}
