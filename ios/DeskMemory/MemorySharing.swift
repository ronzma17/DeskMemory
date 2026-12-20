import Foundation

/// A one-time confirmation for the current chat and attachments. No preference
/// or approval is loaded from disk, including on upgrades from the old switch.
struct MemorySharing: Equatable {
    let context: UUID
    let owner: String
    let model: String
    let attachmentIDs: [UUID]

    static var disclosure: String {
        wording("Each question automatically includes up to five relevant text excerpts from synced records. Clipboard history and other chats are excluded.",
                "每次提问会自动附上最多 5 条相关记录的文字节选，不含剪贴板和其他聊天。")
    }
}
