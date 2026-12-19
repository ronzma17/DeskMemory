import CryptoKit
import Foundation

/// UI feedback only. A receipt never authorizes a connection, and a failed
/// receipt must not delay or roll back a successful offline import.
enum ImportReceipt {
    static func tag(channel: String, key: Data) -> String {
        let message = Data(("DeskMemory:imported:v1:" + channel).utf8)
        let mac = HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key))
        return mac.prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    static func send(to access: ICloudAccess, key: Data) throws {
        let name = "Imported-" + tag(channel: access.location.channel, key: key)
        let url = try access.folder().appendingPathComponent(name)
        var issue: NSError?
        var result: Result<Void, Error>?
        NSFileCoordinator().coordinate(writingItemAt: url, options: .forReplacing, error: &issue) { target in
            result = Result {
                try access.verify()
                guard target.lastPathComponent == name,
                      target.deletingLastPathComponent().resolvingSymlinksInPath().standardizedFileURL ==
                          url.deletingLastPathComponent().resolvingSymlinksInPath().standardizedFileURL,
                      (try? target.resourceValues(forKeys: [.isSymbolicLinkKey]))?.isSymbolicLink != true
                else { throw PhoneError("invalid") }
                try Data([1]).write(to: target, options: .atomic)
            }
        }
        if let issue { throw issue }
        try result?.get()
    }
}
