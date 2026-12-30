# Contributing

Use synthetic fixtures only. Keep real exports, QR codes, account names, credentials and signing settings out of the checkout and issue reports. Describe the expected result, observed result and smallest fictional example that shows the difference.

## Check a change

From the repository root with Python 3.11+ and uv installed, run the complete Python suite. The HTTPS tests use only the loopback interface. Without the sync extra the receiver tests are skipped.

```sh
uv sync --locked --extra sync
source .venv/bin/activate
ruff check .
ruff format --check .
python -m unittest discover -v
healthrelay tour
```

On macOS, follow the [Swift and device checks](ios/README.md#developer-checks) as well. Run the unsigned simulator build with full Xcode before shipping iOS changes.

```sh
bash ios/Tests/check.sh --https
bash macos/Tests/check.sh
xcodebuild -project ios/HealthRelay.xcodeproj -target HealthRelay -configuration Debug -sdk iphonesimulator CODE_SIGNING_ALLOWED=NO build
```

## Keep the boundaries clear

- The Apple XML reader streams supported top-level records. Its output and the phone payload share a validation and storage path. Do not swap in a partial import.
- The phone sends a version 1 snapshot with `generated_at`, `from`, `metrics` and `records`. The two clients share the fixture in `ios/Tests/Contract.swift`. Update the Swift and Python tests together when changing it.
- The HTTPS receiver only accepts uploads. The local MCP server opens SQLite read-only and has no access to pairing credentials through the tool interface.
- Signing tests use mock commands, disposable profiles and fictional devices. CI never invokes the Personal Team renewal on a real device. Never commit a signing directory, a built Mac app or credentials. The menu tests use an isolated home directory and a simulated clock.
- Keep source labels private by default. Include a test for overlap, missing data or a time zone change if you alter an aggregation.

Contributions use the project's [MIT license](LICENSE).
