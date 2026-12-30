import Foundation
import Security
import CryptoKit

enum RelayError: Error {
    case invalidPairing, keychain, healthUnavailable, empty, tooLarge, rejected, unconfirmed

    var help: String {
        switch self {
        case .invalidPairing: "Check the pairing code on your Mac, then scan or paste it again."
        case .keychain: "Unlock your phone and try again. HealthRelay couldn’t update the saved pairing."
        case .healthUnavailable: "Apple Health is unavailable. Use an unlocked iPhone with access to Health."
        case .empty: "No records were visible. Check your categories and access in Health. Your Mac still has its previous copy."
        case .tooLarge: "Too many records for one sync. Try fewer categories, starting with heart rate turned off."
        case .rejected: "Your Mac rejected the pairing. Tap Use a new code to pair again."
        case .unconfirmed: "Sync unconfirmed. Check the receiver, Wi-Fi, Local Network access and pairing code, then try again."
        }
    }
}

struct Pairing: Codable, Sendable {
    let url: URL
    let pin: String
    let token: String

    init(from decoder: Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        let address = try fields.decode(String.self, forKey: .url)
        pin = try fields.decode(String.self, forKey: .pin)
        token = try fields.decode(String.self, forKey: .token)
        guard let endpoint = URL(string: address), let host = endpoint.host,
              let port = endpoint.port, (1024...65535).contains(port),
              address == "https://\(host):\(port)/v1/sync",
              Self.isPrivate(host),
              pin.utf8.count == 64, pin.utf8.allSatisfy("0123456789abcdef".utf8.contains),
              token.utf8.count == 43,
              token.utf8.allSatisfy("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-".utf8.contains)
        else { throw RelayError.invalidPairing }
        url = endpoint
    }

    #if os(macOS) && RELAY_TEST
    // Host fixed in code for the synthetic transport test, never compiled into the app.
    init(loopbackPort port: UInt16, testPin: String, testToken: String) {
        url = URL(string: "https://127.0.0.1:\(port)/v1/sync")!
        pin = testPin
        token = testToken
    }
    #endif

    private static func isPrivate(_ host: String) -> Bool {
        let parts = host.split(separator: ".").compactMap { UInt8($0) }
        guard parts.count == 4, parts.map(String.init).joined(separator: ".") == host else { return false }
        return parts[0] == 10
            || (parts[0] == 172 && (16...31).contains(parts[1]))
            || (parts[0] == 192 && parts[1] == 168)
    }

    static func parse(_ code: String) throws -> Pairing {
        guard code.utf8.count <= 1024,
              let pairing = try? JSONDecoder().decode(Self.self, from: Data(code.utf8))
        else { throw RelayError.invalidPairing }
        return pairing
    }
}

/// Store the destination and its consent settings together, on this device only.
struct Connection: Codable {
    let pairing: Pairing
    var selection: Set<Metric> = []
    var lastSync: Date?
    var syncedSelection: Set<Metric> = []
    var syncOnOpen = false

    private static var item: [CFString: Any] {
        [kSecClass: kSecClassGenericPassword,
         kSecAttrService: Bundle.main.bundleIdentifier ?? "HealthRelay",
         kSecAttrAccount: "receiver"]
    }

    static func load() throws -> Connection? {
        var request = item
        request[kSecReturnData] = true
        var result: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &result)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = result as? Data,
              let connection = try? JSONDecoder().decode(Connection.self, from: data)
        else { throw RelayError.keychain }
        return connection
    }

    func save() throws {
        let values: [CFString: Any] = [
            kSecValueData: try JSONEncoder().encode(self),
            kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        var status = SecItemUpdate(Self.item as CFDictionary, values as CFDictionary)
        if status == errSecItemNotFound {
            status = SecItemAdd(Self.item.merging(values) { _, value in value } as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw RelayError.keychain }
    }

    static func forget() throws {
        let status = SecItemDelete(item as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw RelayError.keychain }
    }
}

/// A fresh, ephemeral session for exactly one receiver and one upload.
final class Delivery: NSObject, URLSessionTaskDelegate {
    private let pairing: Pairing

    init(_ pairing: Pairing) {
        self.pairing = pairing
    }

    func send(_ data: Data) async throws {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.urlCredentialStorage = nil
        config.httpCookieStorage = nil
        config.allowsCellularAccess = false
        config.timeoutIntervalForResource = 45
        config.tlsMinimumSupportedProtocolVersion = .TLSv12
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }

        var request = URLRequest(url: pairing.url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(pairing.token)", forHTTPHeaderField: "Authorization")
        let response: URLResponse
        do {
            (_, response) = try await session.upload(for: request, from: data)
        } catch {
            throw RelayError.unconfirmed
        }
        guard let http = response as? HTTPURLResponse, http.url == pairing.url else {
            throw RelayError.unconfirmed
        }
        switch http.statusCode {
        case 200: return
        case 401, 403: throw RelayError.rejected
        case 413: throw RelayError.tooLarge
        default: throw RelayError.unconfirmed
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping @Sendable (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let space = challenge.protectionSpace
        guard space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              space.host == pairing.url.host, space.port == pairing.url.port,
              let trust = space.serverTrust, Self.accept(trust, pin: pairing.pin)
        else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    static func accept(_ trust: SecTrust, pin: String) -> Bool {
        guard SecTrustSetNetworkFetchAllowed(trust, false) == errSecSuccess,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return false }
        let der = SecCertificateCopyData(leaf) as Data
        let fingerprint = SHA256.hash(data: der).map { String(format: "%02x", $0) }.joined()
        guard fingerprint == pin,
              SecTrustSetAnchorCertificates(trust, [leaf] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust, true) == errSecSuccess
        else { return false }
        return SecTrustEvaluateWithError(trust, nil)
    }
}
