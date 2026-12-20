import Foundation

/// Installation-wide so clearing the inbox, signing out or pairing a different
/// computer never brings back first-use instructions. No file metadata is saved.
enum TransferExperience {
    static let key = "DeskMemory.hasUsedTransfer.v1"

    @MainActor
    static func markUsed(in defaults: UserDefaults = .standard) {
        guard !Task.isCancelled, !defaults.bool(forKey: key) else { return }
        defaults.set(true, forKey: key)
    }

    @MainActor
    static func observeInbox(_ files: [DropFile], history: InboxHistory? = nil,
                             in defaults: UserDefaults = .standard) {
        // Only the initial cache load supplies legacy history, never the poll.
        guard !files.isEmpty || history?.hasViewedFiles == true else { return }
        markUsed(in: defaults)
    }
}
