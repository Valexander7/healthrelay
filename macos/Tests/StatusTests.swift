import Foundation

@main
struct StatusTests {
    static func main() {
        let valid = SigningResult.decode(Data(#"{"status":"not_due","expiry":"2027-01-06T13:00:00+08:00","window":259200}"#.utf8))
        precondition(valid.status == .current)
        let end = valid.expiry!
        let due = end.addingTimeInterval(-3 * 86400)
        let start = due.addingTimeInterval(-4 * 86400)
        var state = SigningState()
        precondition(state.begin(at: start))
        precondition(!state.begin(at: start, explicit: true))
        state.finish(valid, at: start)
        for event in 0..<10000 {
            precondition(!state.begin(at: start.addingTimeInterval(TimeInterval(event))))
        }
        precondition(!state.begin(at: due.addingTimeInterval(-1)))
        precondition(state.begin(at: due))
        state.finish(SigningResult(.away), at: due)
        precondition(state.expiry == end)
        precondition(!state.begin(at: due.addingTimeInterval(899)))
        let retry = due.addingTimeInterval(900)
        precondition(state.begin(at: retry))
        state.finish(SigningResult(.busy), at: retry)
        precondition(!state.begin(at: retry.addingTimeInterval(119)))
        precondition(state.begin(at: retry.addingTimeInterval(120)))
        let updated = retry.addingTimeInterval(7 * 86400)
        state.finish(SigningResult(.renewed, expiry: updated, window: valid.window), at: retry)
        precondition(!state.begin(at: end))
        precondition(state.expiry == updated)
        precondition(state.begin(at: end, explicit: true))
        state.finish(SigningResult(.disabled), at: end)
        precondition(state.expiry == nil)
        precondition(!state.begin(at: end))
        precondition(state.begin(at: updated.addingTimeInterval(1)))
        state.finish(SigningResult(.attention), at: updated)
        precondition(!state.begin(at: updated.addingTimeInterval(60)))
        for raw in ["no output", "{}", #"{"status":"not_due"}"#, #"{"status":"unexpected"}"#] {
            precondition(SigningResult.decode(Data(raw.utf8)).status == .unavailable)
        }
        print("Mac event gate, time zones, offline retries, overlap and later expiry passed.")
    }
}
