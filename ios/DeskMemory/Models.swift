import Foundation

struct SessionInfo {
    let name: String
    let today: String
    let maxBytes: Int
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
    // Optional annotations keep existing offline copies readable. Favorites
    // share their original row and preview with search and the timeline.
    var favorite: Bool? = nil
    var favoriteNote: String? = nil
    var sectionOrder: Int? = nil
    var chatTruncated: Bool? = nil
    // Only the live to-do feed separates editable notes from the desktop summary.
    var notes: String? = nil
    var todo: TodoMetadata? = nil

    var rowID: String { kind + "/" + id }

    func matches(_ category: String) -> Bool {
        switch category {
        case "all": return true
        case "timeline": return kind == "screen"
        case "favorite": return favorite == true
        default: return kind == category
        }
    }
}

struct Turn: Codable, Hashable {
    let q: String
    let answer: String
    let ts: Double
}

struct Answer {
    let answer: String
    let model: String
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
        switch code {
        case "drive_required": return wording("Open iPhone in DeskMemory on your computer, connect Google Drive, then scan the new code.", "请在电脑端打开「iPhone」并连接 Google Drive，然后扫描新二维码。")
        case "drive_config": return wording("This build needs Google sign-in configured. Install a version with Google Drive support.", "此版本未配置 Google 登录，请安装支持 Google Drive 的版本。")
        case "drive_auth": return wording("Sign in again with the Google account used on your computer.", "请用电脑端相同的 Google 账号重新授权。")
        case "drive_missing": return wording("No records received yet. Check that both devices use the same Google account.", "还没收到记录。请确认两端使用同一个 Google 账号。")
        case "drive_quota": return wording("Check your Drive storage and try again.", "请检查 Google 云端硬盘剩余空间，稍后再试。")
        case "cloud_offline", "offline": return wording("Check your connection and retry. Saved records remain available.", "暂时无法连接云端。联网后重试，已保存的记录仍可查阅。")
        case "qr": return wording("Scan the current DeskMemory QR code on your computer.", "请扫描电脑上最新的 DeskMemory 二维码。")
        case "unauthorized": return wording("Connect Google Drive first.", "请先连接 Google Drive。")
        case "busy": return wording("Another request is in progress. Try again shortly.", "正在处理上一个请求，请稍后再试。")
        case "missing": return wording("This record or file is no longer available.", "这条记录或文件已不可用。")
        case "invalid": return wording("Invalid request. Refresh and try again.", "请求无效，请刷新后重试。")
        case "too_large": return wording("This file exceeds the transfer limit.", "文件超过传输大小限制。")
        case "keychain": return wording("Can’t access the saved pairing. Unlock your iPhone and try again.", "无法安全读取或保存配对。请先解锁 iPhone。")
        case "storage": return wording("Couldn’t save the file. Check available space on both devices.", "无法保存文件。请检查两台设备的可用空间。")
        case "local_file": return wording("Can’t read this file. Download it to your iPhone and try again.", "无法读取所选文件。请先下载到本机再试。")
        case "incomplete": return wording("The transfer was incomplete. Try again.", "传输未完成，请重试。")
        case "trust": return wording("Couldn’t verify the Google Drive connection. Check your network.", "无法验证 Google Drive 连接，请检查网络。")
        case "demo": return wording("Pair a computer to transfer files.", "配对电脑后即可传输文件。")
        default: return wording("Couldn’t process the request. Try again shortly.", "暂时无法处理请求，请稍后再试。")
        }
    }
}
