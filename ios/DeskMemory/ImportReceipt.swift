import CryptoKit
import Foundation

/// These messages only affect desktop UI. Neither grants access to any data.
enum ImportReceipt {
    private static func signed(_ value: String, key: Data) -> String {
        let mac = HMAC<SHA256>.authenticationCode(for: Data(value.utf8), using: SymmetricKey(data: key))
        return mac.prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    static func tag(channel: String, key: Data) -> String {
        signed("DeskMemory:imported:v1:" + channel, key: key)
    }

    // The fixed tag selects one metadata-only object. A separate, time-bound
    // tag proves freshness, so an old pairing receipt can never show as active.
    static func presence(channel: String, key: Data, at seconds: Int64? = nil) -> String {
        let base = "DeskMemory:foreground:v1:" + channel
        guard let seconds else { return signed(base, key: key) }
        let stamp = String(seconds)
        return stamp + ":" + signed(base + ":" + stamp, key: key)
    }
}
