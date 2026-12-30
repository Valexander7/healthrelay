import AppKit
import Network
import ServiceManagement

// The signed bundle contains its own Python sources. Never run shell commands or
// import a Python package out of an editable checkout in a long-lived process.
enum Bridge {
    static func run(readOnly: Bool = false) -> SigningResult {
        let failure = SigningResult(.unavailable)
        guard let resources = Bundle.main.resourceURL,
              let python = try? String(contentsOf: resources.appendingPathComponent("python-path"), encoding: .utf8),
              python.hasPrefix("/"), FileManager.default.isExecutableFile(atPath: python)
        else { return failure }
        let proc = Process()
        let output = Pipe()
        proc.executableURL = URL(fileURLWithPath: python)
        proc.arguments = ["-I", "-B", "-S", resources.appendingPathComponent("check.py").path,
                          readOnly ? "status" : "check"]
        proc.environment = [
            "HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "en_US.UTF-8", "TMPDIR": NSTemporaryDirectory()
        ]
        proc.currentDirectoryURL = resources
        proc.standardInput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        proc.standardOutput = output
        do { try proc.run() } catch { return failure }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        guard proc.terminationReason == .exit, proc.terminationStatus == 0 else { return failure }
        return SigningResult.decode(data)
    }
}

@MainActor
final class MenuApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let network = NWPathMonitor()
    private let menu = NSMenu(title: "HealthRelay")
    private let title = NSMenuItem()
    private let hint = NSMenuItem()
    private let expiry = NSMenuItem()
    private let checkItem = NSMenuItem(title: "Check Now", action: #selector(checkNow), keyEquivalent: "r")
    private let login = NSMenuItem(title: "Open at Login", action: #selector(toggleLogin), keyEquivalent: "")
    private var status: NSStatusItem?
    private var state = SigningState()
    private var quitting = false
    private var loginFailed = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        status = item
        item.menu = menu
        menu.delegate = self
        menu.autoenablesItems = false
        for row in [title, expiry, hint] {
            row.isEnabled = false
            menu.addItem(row)
        }
        menu.addItem(.separator())
        for row in [checkItem, login] {
            row.target = self
            menu.addItem(row)
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit HealthRelay", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let workspace = NSWorkspace.shared.notificationCenter
        // Treat a workspace event as a chance to retry. Do not read the app name,
        // event details, window titles, keystrokes or the user's Health database.
        for name in [NSWorkspace.didWakeNotification, NSWorkspace.screensDidWakeNotification,
                     NSWorkspace.sessionDidBecomeActiveNotification, NSWorkspace.didActivateApplicationNotification] {
            workspace.addObserver(self, selector: #selector(systemEvent(_:)), name: name, object: nil)
        }
        NotificationCenter.default.addObserver(self, selector: #selector(systemEvent(_:)),
                                               name: .NSCalendarDayChanged, object: nil)
        network.pathUpdateHandler = { [weak self] path in
            if path.status == .satisfied {
                DispatchQueue.main.async { [weak self] in self?.consider() }
            }
        }
        network.start(queue: DispatchQueue(label: "HealthRelay.Network"))
        consider()
    }

    @objc private func systemEvent(_ notification: Notification) {
        consider()
    }

    @objc private func checkNow() { consider(explicit: true) }

    private func consider(explicit: Bool = false) {
        guard !quitting, state.begin(at: Date(), explicit: explicit) else { return }
        refresh()
        DispatchQueue.global(qos: .utility).async { [weak self] in
            let outcome = Bridge.run()
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.state.finish(outcome, at: Date())
                self.refresh()
                if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) }
            }
        }
    }

    private func refresh() {
        let view = state.display
        title.title = view.title
        hint.title = view.hint
        hint.isHidden = view.hint.isEmpty
        expiry.isHidden = state.expiry == nil
        if let date = state.expiry {
            let label = date.formatted(date: .abbreviated, time: .shortened)
            expiry.title = (date > Date() ? "Expires " : "Expired ") + label
        }
        let accessible = (["HealthRelay", view.title] + (expiry.isHidden ? [] : [expiry.title])).joined(separator: ". ")
        let icon = NSImage(systemSymbolName: view.symbol, accessibilityDescription: accessible)
        icon?.isTemplate = true
        status?.button?.image = icon
        status?.button?.title = icon == nil ? "HR" : ""
        status?.button?.setAccessibilityLabel(accessible)
        status?.button?.toolTip = accessible
        checkItem.isEnabled = !state.active
        checkItem.toolTip = "Check for renewal only if three days or less remain."
    }

    func menuWillOpen(_ menu: NSMenu) {
        refresh()
        refreshLogin()
    }

    private func refreshLogin() {
        let service = SMAppService.mainApp.status
        login.state = service == .enabled ? .on : .off
        login.title = loginFailed || service == .requiresApproval ? "Review Login Items…" : "Open at Login"
    }

    // Login preference is changed only when the user clicks this menu item.
    @objc private func toggleLogin() {
        let service = SMAppService.mainApp
        if service.status == .requiresApproval || loginFailed {
            SMAppService.openSystemSettingsLoginItems()
            loginFailed = false
        } else {
            do {
                if service.status == .enabled { try service.unregister() }
                else { try service.register() }
            } catch { loginFailed = true }
        }
        refreshLogin()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        quitting = true
        return state.active ? .terminateLater : .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) {
        network.cancel()
        NSWorkspace.shared.notificationCenter.removeObserver(self)
        NotificationCenter.default.removeObserver(self)
        if let item = status { NSStatusBar.system.removeStatusItem(item) }
    }
}

@main
struct HealthRelayMain {
    @MainActor
    static func main() {
        // Check the bundled interpreter and last confirmed expiry without trying a renewal.
        if CommandLine.arguments.dropFirst().elementsEqual(["--status"]) {
            let response = Bridge.run(readOnly: true)
            print(response.status.rawValue, response.expiry?.ISO8601Format() ?? "")
            if ![.enabled, .disabled].contains(response.status) { exit(1) }
            return
        }
        let app = NSApplication.shared
        let delegate = MenuApp()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) { app.run() }
    }
}
