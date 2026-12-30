# HealthRelay privacy

HealthRelay is a personal health and fitness reader. It has no developer account service, ads, analytics or hosted data store. Use it with your own records.

## On your iPhone

You choose the categories and grant HealthKit read access. HealthRelay does not write to Health. The app reads the selected time window into memory and sends it to the paired receiver. No workout routes, birth dates, contact details or hardware identifiers are requested. Source labels, activity types and timestamps may still identify you. Apple Health can hide records when access is limited, denied or the phone is locked. See [Apple's HealthKit privacy guide](https://developer.apple.com/documentation/healthkit/protecting-user-privacy).

The app saves the destination, certificate fingerprint, upload token, selection, sync preference and last sync time in the device-only Keychain. Scanning a code uses the camera locally. Pasting a code can leave a copy on the clipboard. Keep the QR code and JSON secret. Each is sufficient to replace the receiver's phone snapshot.

## On your computer

The CLI reads the export you specify. The importer stores the selected metrics, timestamps, values, units through their metric definitions, activity names, durations and source labels. It skips other categories, attachments and clinical documents. The default private directory is `~/Library/Application Support/HealthRelay` on macOS or `~/.local/share/healthrelay` on Linux. A custom `--store` must be a private directory owned by your user. Avoid shared and cloud-synced folders.

The SQLite snapshots are **unencrypted on disk**. The directory allows access only to your account and the files use owner-only permissions. Software running as you, system administrators and computer backups may access them. Use device encryption and consider your backup settings. The database is rebuilt in a private temporary folder at import and swapped into place after validation. A forced shutdown can leave temporary data in that folder.

The local receiver runs only while you start it. It accepts authenticated HTTPS uploads from private IPv4 addresses. The phone checks the certificate fingerprint before sending. Pair only with your own trusted computer. Terminal scrollback may retain a code. Stop the receiver to invalidate the code and restart it to create a fresh pairing. The receiver cannot serve health queries.

## Personal Team signing

This optional macOS feature is off until you enable it. A private `DeviceSigning` folder in the data directory contains the selected device, app, signing team, profile identifiers, source path, file fingerprint and last verified expiration. Temporary builds and matching cached profiles can be present there during a renewal. Close any active signing process before inspecting interrupted builds. Disable renewal with `healthrelay signing disable`. This retains local settings and leaves the app and its profile in place.

Signing uses Xcode and the Mac Keychain. The helper does not store your Apple password or copy private keys. Xcode contacts Apple for signing and registration using the developer account, device and app identifiers. No health records are included in the build. Only the local commands and the optional [Mac menu app](macos/README.md) can initiate signing. GitHub, the upload endpoint and MCP clients have no signing access.

The menu listens for Mac wake, session, app activation, calendar and network changes. It uses these events to check a date and does not inspect or store which app you use. It does not open a listening port or access the Health databases. It contains a local interpreter path and a copy of the signing code. Keep the built app private. Open at Login is a separate user preference. Switch it off and quit the menu to stop menu checks.

## Connected clients

MCP clients can query all included categories for the configured snapshot. The tools return summaries, timestamps, activity names and stable source aliases. Aliases derive from names and can be guessed. They do not anonymize the records. Actual source labels are visible with the local `status --show-names` command.

Results can enter model requests, transcripts, logs or synced chat history, depending on the client. Only connect real data after reviewing the client's permissions, retention settings and service terms. For offline use, run local CLI queries or use an entirely local client and model. Never send a real export, screenshot with personal details, log containing health data or pairing code in an issue.

## Disconnect and remove copies

1. Stop the receiver with Control+C and let any imports finish. If an import was interrupted, inspect hidden `.loading-` folders in the private directory for partial copies. The removal command will warn you if one remains for the selected dataset. In the app, tap **Forget this Mac**. Change read access separately in Apple Health.
2. Remove the server entry from your AI client settings and close the client. A query already in progress can finish on its earlier snapshot.
3. Choose the local copy to delete. Each command permanently removes that snapshot only.

```sh
healthrelay forget --dataset phone --confirm
healthrelay forget --dataset archive --confirm
healthrelay forget --dataset demo --confirm
```

Revoking access and removing a snapshot leave original Health data, exported files, backups and prior chats in place. Review those copies separately. This is a local source build. Review privacy, signing and distribution requirements before offering a build to anyone else.
