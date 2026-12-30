# HealthRelay for iPhone

This is a source build for iOS 17 or later. A Mac with full Xcode and an Apple signing team that supports HealthKit are needed to install it. The companion reads the categories you choose. It never writes to Health.

## First launch on a personal iPhone

Sign in to Xcode under **Settings → Apple Accounts** and select your Personal Team in the target’s **Signing & Capabilities** tab. Leave automatic signing on. Keep the iPhone unlocked while Xcode prepares the device. [Apple’s free Personal Team profile expires after seven days](https://developer.apple.com/help/account/basics/about-your-developer-account). Rebuild and install using the same account and bundle ID to refresh it.

If iOS reports an untrusted developer, open **Settings → General → VPN & Device Management** on the phone. Under **Developer App**, check your own Apple Account and make sure HealthRelay is listed before trusting that developer. If the account or app is unfamiliar, stop.

## Pair and sync

1. Open `HealthRelay.xcodeproj` in Xcode. In the HealthRelay target, select your signing team, give the app a unique bundle identifier and keep the HealthKit capability enabled. Select your iPhone and run the app.
2. Install the Mac connector with the `sync` extra as described in the [main guide](../README.md). Connect the Mac and phone to the same trusted Wi-Fi. Replace the example address below with the Mac’s private IPv4 address.

   ```sh
   healthrelay receive --host 192.168.1.20
   ```

3. Tap **Pair with Mac**. Scan the terminal QR code inside HealthRelay or paste the complete JSON line. Check that the address and fingerprint match the terminal, then tap **Pair with this Mac**. Anyone with this code can upload to this receiver. Keep it private.
4. Choose categories and tap **Sync now**. Allow the selected Health reads and local network access. Leave the phone unlocked during sync. Open a second terminal in the project folder and check the result.

   ```sh
   source .venv/bin/activate
   healthrelay status --dataset phone
   healthrelay config --dataset phone
   ```

5. To refresh when you return to the app, turn on **Sync when I open the app** after a successful transfer. HealthRelay waits at least five minutes between successful automatic uploads. It never wakes in the background. Changing the selection turns this option off.

For later transfers on a Mac, double-click **Sync iPhone.command** in the project folder instead of entering the receiver command. Press Control+C to stop receiving. Tap **Use a new code** after a restart or certificate expiry (30 days). **Forget this Mac** removes the saved connection from the iPhone. Revoke read access separately in Health. To remove the Mac copy, run `healthrelay forget --dataset phone --confirm`.

## What moves

Each successful upload replaces the phone snapshot, including categories that were deselected or returned no data. An entirely empty selection or result leaves the existing copy untouched. [HealthKit limits what apps can infer about read permissions](https://developer.apple.com/documentation/healthkit/authorizing-access-to-health-data), so check Health if you expected to see records. A ZIP import stays separate.

The window starts at local midnight 30 days ago and ends at sync time. Steps and active energy use daily HealthKit totals. Sleep intervals, workouts and heart measurements include timestamps and source names. Source names can identify you. Workout routes and device identifiers stay off the wire. For large histories, try fewer categories if the snapshot exceeds 100,000 records or 16 MiB.

The app stores pairing details and preferences in the unlocked, device-only Keychain. It checks the receiver’s TLS certificate fingerprint and address, and refuses redirects. The copy on your Mac is available to connected AI clients. Their providers may receive results.

## Developer checks

On macOS 14 or later with the Python environment and `sync` dependencies active, run `bash ios/Tests/check.sh --https` from the repository root. This compiles the shared Swift code, uses a disposable loopback-only receiver and checks all seven metrics, invalid pairings, rejected tokens and certificate mismatches. Omit `--https` for offline checks. Both use fictional records.

Before each release, use Xcode to run the iPhone build. Check camera denial and paste fallback, missing Health permissions, a disconnected receiver, an interrupted sync, and relaunch after forgetting a Mac. Confirm only the selected categories arrive. The Mac tests cannot exercise these interactions.
