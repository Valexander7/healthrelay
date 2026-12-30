import Foundation

enum ResultKind: String, Decodable {
    case enabled, disabled, renewed, away, busy, attention, unavailable
    case current = "not_due"
}

struct SigningResult: Decodable {
    let status: ResultKind
    let expiry: Date?
    let window: TimeInterval?

    init(_ status: ResultKind, expiry: Date? = nil, window: TimeInterval? = nil) {
        self.status = status
        self.expiry = expiry
        self.window = window
    }

    static func decode(_ data: Data) -> SigningResult {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let failure = SigningResult(.unavailable)
        guard let result = try? decoder.decode(SigningResult.self, from: data) else { return failure }
        switch result.status {
        case .enabled, .current, .renewed:
            guard result.expiry != nil, let window = result.window, window > 0 else { return failure }
        default: break
        }
        return result
    }
}

// No polling. System events consult this in memory before launching a signing check.
struct SigningState {
    private(set) var last: ResultKind?
    private(set) var expiry: Date?
    private(set) var active = false
    private var eligible = Date.distantPast

    mutating func begin(at now: Date, explicit: Bool = false) -> Bool {
        guard !active, explicit || now >= eligible else { return false }
        active = true
        return true
    }

    mutating func finish(_ result: SigningResult, at now: Date) {
        active = false
        last = result.status
        if let confirmed = result.expiry { expiry = confirmed }
        switch result.status {
        case .current, .renewed, .enabled:
            if let end = result.expiry, let renewalWindow = result.window {
                eligible = max(end.addingTimeInterval(-renewalWindow), now.addingTimeInterval(60))
            } else {
                last = .unavailable
                eligible = now.addingTimeInterval(3600)
            }
        case .busy: eligible = now.addingTimeInterval(120)
        case .away: eligible = now.addingTimeInterval(15 * 60)
        case .disabled:
            expiry = nil
            eligible = now.addingTimeInterval(3600)
        case .attention, .unavailable: eligible = now.addingTimeInterval(3600)
        }
    }

    var display: (title: String, hint: String, symbol: String) {
        if active || last == nil { return ("Checking iPhone signing…", "", "arrow.triangle.2.circlepath") }
        switch last {
        case .current, .enabled: return ("iPhone app signed", "Automatic renewal is on", "heart")
        case .renewed: return ("iPhone signing renewed", "Automatic renewal is on", "heart.fill")
        case .disabled: return ("Signing is off", "Enable signing in HealthRelay first", "pause.circle")
        case .away: return ("Waiting for your iPhone", "Same Wi-Fi or USB. Unlock if needed.", "iphone")
        case .busy: return ("Another check is running", "HealthRelay will check again", "arrow.triangle.2.circlepath")
        case .attention: return ("Renewal needs attention", "Check Xcode and the approved iPhone source", "exclamationmark.circle")
        case .unavailable: return ("Signing helper unavailable", "Rebuild the Mac menu app", "exclamationmark.circle")
        case nil: return ("Checking iPhone signing…", "", "heart")
        }
    }
}
