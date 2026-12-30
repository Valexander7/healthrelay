import Foundation
import Security

// Pure synthetic fixture. Never requests Health, camera, network or Keychain access.
@main
struct Contract {
    static func main() async throws {
        let pin = String(repeating: "a", count: 64)
        let token = String(repeating: "Z", count: 43)
        let address = "https://192.168.3.50:8787/v1/sync"
        let text = #"{"url":"\#(address)","pin":"\#(pin)","token":"\#(token)"}"#
        let validated = try Pairing.parse(text)
        precondition(validated.url.absoluteString == address)
        for mutation in ["http://192.168.3.50:8787/v1/sync", "https://example.org:8787/v1/sync",
                         "https://192.168.3.50:8787@10.0.0.1:443/v1/sync", address + "?leak",
                         address + "#link", "https://127.0.0.1:8787/v1/sync",
                         "https://172.32.0.1:8787/v1/sync", "https://192.168.3.50:0/v1/sync"] {
            let invalid = text.replacingOccurrences(of: address, with: mutation)
            precondition((try? Pairing.parse(invalid)) == nil)
        }
        let badToken = text.replacingOccurrences(of: token, with: "short")
        let badPin = text.replacingOccurrences(of: pin, with: String(repeating: "x", count: 64))
        precondition((try? Pairing.parse(badToken)) == nil)
        precondition((try? Pairing.parse(badPin)) == nil)
        let saved = Connection(pairing: validated, selection: [.sleep, .workout])
        let decoded = try JSONDecoder().decode(Connection.self, from: JSONEncoder().encode(saved))
        precondition(decoded.selection == saved.selection && !decoded.syncOnOpen)

        let stamp = Date(timeIntervalSince1970: 1_735_732_800)
        let zone = TimeZone(secondsFromGMT: 28800)!
        let start = stamp.addingTimeInterval(-3600)
        var snapshot = Snapshot(generatedAt: stamp, from: start, metrics: Metric.allCases)
        precondition((try? snapshot.encoded()) == nil)
        for (metric, value) in [(Metric.steps, 200.0), (.activeEnergy, 150), (.heartRate, 70),
                                (.restingHeartRate, 50), (.hrv, 25.2)] {
            snapshot.records.append(.init(metric: metric, start: start, end: stamp,
                                          source: "Apple Health", value: .number(value)))
        }
        snapshot.records.append(.init(metric: .sleep, start: start, end: stamp,
                                      source: "Demo", value: .text("core")))
        snapshot.records.append(.init(metric: .workout, start: start, end: stamp, source: "Demo",
                                      value: .text("Walking"), durationSeconds: 1200))
        let bytes = try snapshot.encoded(zone: zone)
        let json = String(decoding: bytes, as: UTF8.self)
        precondition(json.contains("+08:00") && json.contains("generated_at") && json.contains("duration_seconds"))
        guard CommandLine.arguments.count == 3 else {
            fatalError("Pass a test leaf certificate and its expected SHA256 fingerprint.")
        }
        let leaf = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        let certificate = SecCertificateCreateWithData(nil, leaf as CFData)!
        func trust(_ host: String) -> SecTrust {
            var result: SecTrust?
            let policy = SecPolicyCreateSSL(true, host as CFString)
            precondition(SecTrustCreateWithCertificates(certificate, policy, &result) == errSecSuccess)
            return result!
        }
        let expected = CommandLine.arguments[2]
        precondition(Delivery.accept(trust("192.168.3.50"), pin: expected))
        precondition(!Delivery.accept(trust("192.168.3.50"), pin: pin))
        precondition(!Delivery.accept(trust("192.168.3.51"), pin: expected))
        if ProcessInfo.processInfo.environment["TEST_UPLOAD"] == "1" {
            let credentials = try JSONDecoder().decode([String: String].self,
                                                        from: FileHandle.standardInput.readDataToEndOfFile())
            let port = UInt16(credentials["port"]!)!
            let pin = credentials["pin"]!
            let token = credentials["token"]!
            func post(_ leaf: String, _ secret: String) async throws {
                let destination = Pairing(loopbackPort: port, testPin: leaf, testToken: secret)
                try await Delivery(destination).send(bytes)
            }
            func expectPinFailure() async throws {
                do {
                    try await post(String(repeating: "0", count: 64), token)
                    fatalError("Accepted an unexpected certificate.")
                } catch RelayError.unconfirmed {}
            }
            try await expectPinFailure()
            do {
                try await post(pin, "wrong")
                fatalError("Receiver accepted a bad token.")
            } catch RelayError.rejected {}
            try await post(pin, token)
            try await expectPinFailure()
        }
        FileHandle.standardOutput.write(bytes)
    }
}
