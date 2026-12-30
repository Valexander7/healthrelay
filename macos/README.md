# HealthRelay for the Mac menu bar

Keep your iPhone build signed over Wi-Fi without opening Sync iPhone. This optional app runs in your Mac menu bar. The heart shows the last verified expiry. The menu app does not sync or read Health records.

## Setup

1. Use macOS 13 or later with full Xcode, the [Mac development environment](../README.md#try-it-without-health-data) and your paired iPhone. Install the iPhone build and [enable signing](../ios/README.md#automatic-signing-at-sync-startup) once with your Personal Team. The menu uses the default private store.
2. Confirm that Xcode can see the unplugged iPhone. Use the same trusted, IPv6-enabled Wi-Fi network or plug in by USB. See [Apple's device pairing guide](https://developer.apple.com/documentation/xcode/managing-your-simulated-and-physical-devices-in-device-hub/).
3. From the repository root, build your own copy and open it.

```sh
bash macos/build.sh "$HOME/Applications/HealthRelay.app"
open -g "$HOME/Applications/HealthRelay.app"
```

For future Mac logins, click the heart and select **Open at Login**. If macOS asks for approval, use **Review Login Items** in the same menu. You can switch it off at any time.

The local build uses an ad hoc signature and stores the path to your Python interpreter. Keep the app local. It contains a copy of the signing helper, so rebuild after a helper upgrade or if you replace the Python interpreter. To upgrade, quit the menu app and move the previous copy aside before building the new one. Keep your approved iPhone source in place.

## What happens

[Apple's free profile lasts seven days](https://developer.apple.com/help/account/basics/about-your-developer-account). HealthRelay checks the expiry on launch. The running app considers renewal when the Mac wakes, the calendar day changes, network connectivity returns or you switch apps. No repeating timer wakes your Mac. Most events only compare a date in memory.

- With three days or less remaining, the Mac asks Xcode to sign the approved iPhone source. HealthRelay verifies the team, device, HealthKit access and later expiry, then checks the new profile on the phone. The update can close the iPhone app. Reopen it to sync.
- If your iPhone is away, the app tries again on a later event after 15 minutes. For other failures it waits up to an hour before another event can retry. **Check Now** skips the wait, but it never forces an early update. The menu and the sync launcher share a lock.
- Keep the Mac awake and signed in to Xcode with internet access. The iPhone needs to be reachable at least once during the renewal window. If Xcode cannot find it, unlock it or connect a cable and select **Check Now**. If the Mac stays off or the phone is out of range until expiration, the app can stop opening until a successful refresh.
- **Quit HealthRelay** stops the menu checks after any current operation finishes. Normal sync startup still checks signing. To stop both, run `.venv/bin/healthrelay signing disable` in the checkout. The iPhone app stays installed.

The menu app uses local [signing settings](../PRIVACY.md#personal-team-signing). It opens no upload port and cannot start an MCP session. Start [Sync iPhone](../README.md#sync-from-iphone) separately when you want to transfer Health data.
