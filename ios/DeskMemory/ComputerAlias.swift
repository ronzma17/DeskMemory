import CryptoKit
import SwiftUI

/// A local label in the same backup-excluded directory as the offline copy.
/// Neither the original computer name nor its nickname is used as a path.
struct ComputerAlias {
    static let limit = 32
    private let file: URL

    init(pair: String, directory: URL = InboxHistory.file.deletingLastPathComponent()) {
        let id = SHA256.hash(data: Data(pair.utf8)).map { String(format: "%02x", $0) }.joined()
        file = directory.appendingPathComponent("computer-" + id)
    }

    static func normalized(_ draft: String) throws -> String {
        let name = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard name.utf8.count <= 1024, name.count <= limit,
              name.unicodeScalars.contains(where: { !$0.properties.isWhitespace && !$0.properties.isDefaultIgnorableCodePoint }),
              !name.unicodeScalars.contains(where: {
                  $0.properties.isBidiControl || $0.properties.generalCategory == .control ||
                  CharacterSet.newlines.contains($0)
              }) else { throw PhoneError("invalid") }
        return name
    }

    func read() -> String? {
        guard let data = try? Data(contentsOf: file), let name = String(data: data, encoding: .utf8)
        else { return nil }
        return try? Self.normalized(name)
    }

    func write(_ value: String?) throws {
        if let value {
            let name = try Self.normalized(value)
            try Data(name.utf8).write(to: file, options: [.atomic, .completeFileProtection])
        } else {
            do { try FileManager.default.removeItem(at: file) }
            catch CocoaError.fileNoSuchFile {}
        }
    }
}

struct ComputerNameRow: View {
    @EnvironmentObject private var connection: Connection
    let originalName: String
    @State private var editing = false
    @State private var draft = ""
    @State private var mode = UUID()
    @State private var failed = false

    var body: some View {
        let name = connection.computerAlias ?? originalName
        Button {
            draft = connection.computerAlias ?? ""
            mode = connection.modeID
            failed = false
            editing = true
        } label: {
            HStack {
                Label(name, systemImage: "desktopcomputer")
                    .foregroundStyle(Paper.ink).lineLimit(2).truncationMode(.middle)
                Spacer(minLength: 8)
                Image(systemName: "pencil").foregroundStyle(Paper.accent)
            }
            .frame(minHeight: 36).contentShape(Rectangle())
        }
        .accessibilityLabel(wording("Computer nickname", "电脑备注名"))
        .accessibilityValue(name)
        .accessibilityIdentifier("settings.computerName")
        .alert(wording("Computer nickname", "电脑备注名"), isPresented: $editing) {
            TextField(originalName, text: Binding(
                get: { draft },
                set: { draft = String($0.prefix(ComputerAlias.limit)) }
            ))
            .autocorrectionDisabled()
            .accessibilityIdentifier("settings.computerName.input")
            Button(wording("Save", "保存")) { save(draft) }
                .disabled((try? ComputerAlias.normalized(draft)) == nil)
                .accessibilityIdentifier("settings.computerName.save")
            if connection.computerAlias != nil {
                Button(wording("Use original name", "恢复原名")) { save(nil) }
                    .accessibilityIdentifier("settings.computerName.reset")
            }
            Button(wording("Cancel", "取消"), role: .cancel) {}
        } message: {
            Text(wording("Only on this iPhone.", "仅在此 iPhone 上显示。"))
        }
        if failed {
            Text(wording("Couldn’t save this name. Try again.", "未能保存备注，请重试。"))
                .font(.footnote).foregroundStyle(Paper.error)
        }
    }

    private func save(_ value: String?) {
        do { try connection.renameComputer(value, for: mode) }
        catch is CancellationError { return }
        catch { failed = true }
    }
}
