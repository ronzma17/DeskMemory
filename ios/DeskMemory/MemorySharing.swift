import Foundation

/// A one-time confirmation for the current chat and attachments. No preference
/// or approval is loaded from disk, including on upgrades from the old switch.
struct MemorySharing: Equatable {
    let context: UUID
    let owner: String
    let model: String
    let attachmentIDs: [UUID]

    static var disclosure: String {
        wording("Each question includes up to 5 matching synced excerpts, which may include screen text or browsing history. Clipboard history and other chats are excluded.",
                "每次提问会自动附上最多 5 条同步记录的文字节选，可能包含屏幕文字或浏览记录，不含剪贴板历史和其他聊天。")
    }

    static func confirmation(model: String, name: String, attachments: [ChatAttachment]) -> String {
        // The relay can change providers for long Haiku inputs or a changed plan.
        let gemini = model.hasPrefix("gemini-")
        let provider = gemini ? "Google" : "Anthropic"
        var lines = [
            provider + " " + name + " · " + wording("Each send uses credits.", "每次发送会消耗点数。"),
            wording("To answer you, DeskMemory shares your message and up to 8 recent turns with Google (Gemini) or Anthropic (Claude).",
                    "为回答你的问题，DeskMemory 会将消息和最近最多 8 轮对话发送给 Google（Gemini）或 Anthropic（Claude）。"),
            disclosure
        ]
        if model == "claude-haiku-5-5" {
            lines.append(wording("Long Haiku requests may go to both providers.",
                                 "较长的 Haiku 请求可能会发送给这两家服务商。"))
        }
        if attachments.contains(where: { $0.mimeType == "image/jpeg" }) {
            lines.append(gemini
                ? wording("Your selected photos will be sent with their visible contents.", "所选图片及其可见内容会一起发送。")
                : wording("Images are shared as file names and recognized text only.", "图片仅发送文件名和识别出的文字。"))
        }
        if attachments.contains(where: { $0.mimeType != "image/jpeg" }) {
            lines.append(wording("Selected documents include file names and extracted text.",
                                 "文档会发送文件名和提取出的文字。"))
        }
        return lines.joined(separator: "\n")
    }
}
