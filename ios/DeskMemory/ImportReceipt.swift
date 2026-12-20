import CryptoKit
import Foundation

/// These messages only affect status indicators. None grants access to data.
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
        marker("DeskMemory:foreground:v1:" + channel, key: key, at: seconds)
    }

    static let desktopLifetime: TimeInterval = 35

    // A desktop signs the time from the phone's foreground marker under a
    // different role. Seeing our own marker or a snapshot is never a reply.
    static func desktop(channel: String, key: Data, at seconds: Int64? = nil) -> String {
        marker("DeskMemory:desktop:v1:" + channel, key: key, at: seconds)
    }

    static func desktopStamp(_ proof: String, channel: String, key: Data, now: Date) -> Int64? {
        guard (43...44).contains(proof.utf8.count),
              let stamp = Int64(proof.prefix(while: { $0 != ":" })),
              stamp > 0, proof == desktop(channel: channel, key: key, at: stamp) else { return nil }
        let age = now.timeIntervalSince1970 - TimeInterval(stamp)
        return age >= -5 && age < desktopLifetime ? stamp : nil
    }

    private static func marker(_ base: String, key: Data, at seconds: Int64?) -> String {
        guard let seconds else { return signed(base, key: key) }
        let stamp = String(seconds)
        return stamp + ":" + signed(base + ":" + stamp, key: key)
    }
}
