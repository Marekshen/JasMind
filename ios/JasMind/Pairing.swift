import Foundation
import Security

struct PairingConfig: Codable, Equatable {
    var v: Int
    var url: String
    var cfId: String
    var cfSecret: String
    var token: String

    private static let account = "pairing"

    static func parse(_ string: String) -> PairingConfig? {
        guard let data = string.trimmingCharacters(in: .whitespacesAndNewlines).data(using: .utf8),
              let config = try? JSONDecoder().decode(PairingConfig.self, from: data),
              config.v == 1, config.url.hasPrefix("https://"), URL(string: config.url) != nil,
              !config.token.isEmpty
        else { return nil }
        return config
    }

    static func load() -> PairingConfig? {
        guard let data = Keychain.load(account: account) else { return nil }
        return try? JSONDecoder().decode(PairingConfig.self, from: data)
    }

    @discardableResult
    func save() -> Bool {
        guard let data = try? JSONEncoder().encode(self) else { return false }
        return Keychain.save(data, account: Self.account)
    }

    static func clear() {
        Keychain.delete(account: account)
    }
}

enum Keychain {
    private static let service = "net.marekshen.jasmind"

    private static func base(_ account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    static func save(_ data: Data, account: String) -> Bool {
        SecItemDelete(base(account) as CFDictionary)
        var query = base(account)
        query[kSecValueData as String] = data
        query[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(query as CFDictionary, nil) == errSecSuccess
    }

    static func load(account: String) -> Data? {
        var query = base(account)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess else { return nil }
        return result as? Data
    }

    static func delete(account: String) {
        SecItemDelete(base(account) as CFDictionary)
    }
}
