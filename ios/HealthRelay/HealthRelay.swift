import SwiftUI

@main
struct HealthRelay: App {
    var body: some Scene {
        WindowGroup { Home() }
    }
}

@MainActor
final class Relay: ObservableObject {
    @Published private(set) var connection: Connection?
    @Published private(set) var progress: String?
    @Published private(set) var notice: String?
    @Published private(set) var warning = false
    @Published private(set) var inaccessible = false

    init() {
        do { connection = try Connection.load() }
        catch {
            inaccessible = true
            show("The saved Mac couldn’t be loaded. Unlock your phone and reopen the app, or forget this Mac.", warning: true)
        }
    }

    private func show(_ message: String?, warning: Bool = false) {
        self.warning = warning
        notice = message
    }

    @discardableResult
    func save(_ next: Connection?) -> Bool {
        guard progress == nil else { return false }
        do {
            if let next { try next.save() } else { try Connection.forget() }
            connection = next
            inaccessible = false
            show(nil)
            return true
        } catch {
            show(RelayError.keychain.help, warning: true)
            return false
        }
    }

    func metric(_ metric: Metric) -> Binding<Bool> {
        Binding(get: { self.connection?.selection.contains(metric) == true }, set: { selected in
            guard var next = self.connection else { return }
            if selected { next.selection.insert(metric) } else { next.selection.remove(metric) }
            next.syncOnOpen = false
            if self.save(next), next.lastSync != nil {
                self.show("Sync manually to apply changes. Automatic sync is off.")
            }
        })
    }

    var automatic: Binding<Bool> {
        Binding(get: { self.connection?.syncOnOpen == true }, set: { enabled in
            guard var next = self.connection else { return }
            guard next.selection == next.syncedSelection else { return }
            next.syncOnOpen = enabled
            self.save(next)
        })
    }

    func sync(automatic: Bool = false) async {
        guard var current = connection, progress == nil, !current.selection.isEmpty else { return }
        if automatic {
            guard current.syncOnOpen, current.selection == current.syncedSelection,
                  let last = current.lastSync,
                  Date().timeIntervalSince(last) >= 300 else { return }
        }
        show(nil)
        progress = "Reading Apple Health"
        defer { progress = nil }
        do {
            let reader = try HealthReader()
            if !automatic { try await reader.authorize(current.selection) }
            let snapshot = try await reader.read(current.selection)
            try Task.checkCancellation()
            progress = "Sending to your Mac"
            try await Delivery(current.pairing).send(snapshot.encoded())
            current.lastSync = Date()
            current.syncedSelection = current.selection
            connection = current
            do { try current.save() }
            catch {
                show("Your Mac received the data. The sync time couldn’t be saved.", warning: true)
                return
            }
            let received = Set(snapshot.records.map(\.metric))
            let missing = snapshot.metrics.filter { !received.contains($0) }.map(\.label)
            if missing.isEmpty {
                show("Your Mac received \(snapshot.records.count.formatted()) records.")
            } else {
                show("Synced. No visible records for \(missing.joined(separator: ", ")). Check access in Health.")
            }
        } catch let error as RelayError {
            show(error.help, warning: true)
        } catch {
            show("Can’t read Health right now. Unlock the phone, check access in Health and retry.", warning: true)
        }
    }
}

private struct Home: View {
    @StateObject private var relay = Relay()
    @Environment(\.scenePhase) private var phase
    @State private var pairing = false
    @State private var forget = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 12) {
                        RouteGraphic(connected: relay.connection != nil)
                        Text(relay.connection == nil ? "Connect your Mac" : "Health to Mac")
                            .font(.system(.largeTitle, design: .rounded, weight: .bold))
                        if let connection = relay.connection {
                            Text(connection.pairing.url.host ?? "").font(.headline.monospacedDigit())
                            if let last = connection.lastSync {
                                Text("Last synced \(last.formatted(date: .abbreviated, time: .shortened))")
                            } else {
                                Text("Choose what to share, then tap Sync now.")
                            }
                        } else {
                            Text("Ask your AI about sleep, activity and heart rate. You choose what leaves this phone.")
                        }
                        if relay.connection == nil { syncNotice }
                    }
                    .padding(.vertical, 12)
                    .listRowBackground(Color.clear)
                }
                if let connection = relay.connection {
                    sharing(connection)
                }
                Section {
                    if !relay.inaccessible {
                        Button { pairing = true } label: {
                            Label(relay.connection == nil ? "Pair with Mac" : "Use a new code",
                                  systemImage: "qrcode.viewfinder")
                        }
                    }
                    if relay.connection != nil || relay.inaccessible {
                        Button("Forget this Mac", role: .destructive) { forget = true }
                    }
                } footer: {
                    Text("Use a new code each time you restart the receiver. To revoke read access, open Health and change HealthRelay’s permissions.")
                }
            }
            .formStyle(.grouped)
            .navigationTitle("HealthRelay")
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .disabled(relay.progress != nil)
            .sheet(isPresented: $pairing) { PairView(relay: relay) }
            .confirmationDialog("Stop syncing and remove the saved connection?", isPresented: $forget,
                                titleVisibility: .visible) {
                Button("Forget this Mac", role: .destructive) { relay.save(nil) }
            } message: {
                Text("Data already on the Mac and permissions in Health stay in place.")
            }
            .onChange(of: phase, initial: true) { _, next in
                if next == .active && !pairing && !forget {
                    Task { await relay.sync(automatic: true) }
                }
            }
        }
        .tint(.indigo)
    }

    @ViewBuilder
    private var syncNotice: some View {
        if let notice = relay.notice {
            Label(notice, systemImage: relay.warning ? "exclamationmark.triangle" : "info.circle")
                .font(.subheadline)
                .foregroundStyle(relay.warning ? Color.primary : Color.secondary)
        }
    }

    @ViewBuilder
    private func sharing(_ connection: Connection) -> some View {
        Section {
            ForEach(Metric.allCases, id: \.self) { metric in
                Toggle(metric.label, isOn: relay.metric(metric))
            }
        } header: {
            Text("Share since midnight 30 days ago")
        } footer: {
            Text("Steps and energy are daily totals. Other records include times and source names. Each successful sync replaces the previous phone data on your Mac, including categories with no visible records.")
        }
        Section {
            Button { Task { await relay.sync() } } label: {
                HStack {
                    if relay.progress != nil { ProgressView() }
                    Text(relay.progress ?? "Sync now").fontWeight(.semibold)
                }.frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(connection.selection.isEmpty)
            syncNotice
            if connection.lastSync != nil && connection.selection == connection.syncedSelection {
                Toggle("Sync when I open the app", isOn: relay.automatic)
            }
        } footer: {
            Text("Connected AI apps can read the copy on your Mac and may send answers to cloud services. Only connect apps you trust.")
        }
    }
}

private struct RouteGraphic: View {
    let connected: Bool
    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: "iphone")
            Rectangle().frame(width: 16, height: 2)
            Image(systemName: connected ? "waveform.path.ecg" : "qrcode")
            Rectangle().frame(width: 16, height: 2)
            Image(systemName: "desktopcomputer")
        }
        .font(.title)
        .foregroundStyle(.tint)
        .accessibilityHidden(true)
    }
}

private struct PairView: View {
    @ObservedObject var relay: Relay
    @Environment(\.dismiss) private var dismiss
    @State private var code = ""
    @State private var proposal: Pairing?
    @State private var scan = false
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                if let newPair = proposal {
                    Section("Check your Mac") {
                        Text(newPair.url.host ?? "").font(.title2.monospacedDigit())
                        Text(newPair.pin).font(.footnote.monospaced())
                        Text("Match this address and certificate fingerprint with your own receiver. The next sync will send records to this Mac.")
                    }
                    Button("Pair with this Mac") {
                        let keepSelection = relay.connection?.pairing.url == newPair.url
                        let selection = keepSelection ? relay.connection?.selection ?? [] : []
                        if relay.save(Connection(pairing: newPair, selection: selection)) {
                            dismiss()
                        } else { error = RelayError.keychain.help }
                    }
                    Button("Use another code") { proposal = nil; error = nil }
                } else {
                    Section {
                        Text("Start the HealthRelay receiver on your Mac. Join the same Wi-Fi and use only the code from your own terminal.")
                        #if os(iOS)
                        Button {
                            Task {
                                if await CodeScanner.requestCamera() { scan = true }
                                else { error = "Check camera access or paste the pairing text." }
                            }
                        } label: {
                            Label("Scan QR code", systemImage: "qrcode.viewfinder")
                        }.disabled(!CodeScanner.supported)
                        #endif
                        SecureField("Paste pairing text", text: $code)
                            .privacySensitive()
                            .autocorrectionDisabled()
                            #if os(iOS)
                            .textInputAutocapitalization(.never)
                            #endif
                        Button("Review code") { review(code) }.disabled(code.isEmpty)
                    } footer: {
                        Text("The code contains a secret. Keep it private.")
                    }
                }
                if let error { Text(error) }
            }
            .navigationTitle("Mac pairing")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
            }
            #if os(iOS)
            .sheet(isPresented: $scan) {
                NavigationStack {
                    CodeScanner { result in
                        scan = false
                        if let result { review(result) }
                        else { error = "Can’t scan. Check camera access or paste the pairing text." }
                    }
                    .navigationTitle("Scan the Mac code")
                    .toolbar {
                        ToolbarItem(placement: .cancellationAction) {
                            Button("Cancel") { scan = false }
                        }
                    }
                }
            }
            #endif
        }
    }

    private func review(_ text: String) {
        defer { code = "" }
        do {
            proposal = try Pairing.parse(text)
            error = nil
        } catch {
            self.error = RelayError.invalidPairing.help
        }
    }
}
