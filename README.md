# HealthRelay

Ask how much you slept, compare two weeks of activity or look up recent workouts from a local MCP client. HealthRelay reads an Apple Health export on your Mac. An optional iPhone app sends a fresh snapshot over Wi-Fi.

**Mac 0.3.0 · iPhone 0.1.0 · MIT**  |  [Privacy](PRIVACY.md)  |  [iPhone setup](ios/README.md)  |  [Contributing](CONTRIBUTING.md)

The Mac reader works without an iPhone build. HealthRelay has been tested on a physical iPhone with a free Personal Team. Installation, pairing, Health permissions, manual sync, local queries and in-place renewal over Wi-Fi worked. An actual recorded workout and automatic refresh on reopening still need on-device confirmation.

## Try it without health data

Use macOS or Linux with [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer. If you have a checkout already, start at the `uv sync` line in its root folder.

```sh
git clone https://github.com/Valexander7/healthrelay.git
cd healthrelay
uv sync --locked
source .venv/bin/activate
healthrelay tour
```

On a Mac with setup complete, double-click **Try HealthRelay.command**. The tour creates 28 fictional days in a temporary folder, starts a real MCP client and server, asks four questions and removes the sample data. It works offline.

## Read an Apple Health export

1. In Health on iPhone, tap your profile picture, then **Export All Health Data**. Transfer the ZIP privately to your computer. [Apple’s export guide](https://support.apple.com/en-asia/guide/iphone/iph5ede58c3d/27/ios/27)
2. Start with just the categories you want to use. Change the example path to your export. The reader also accepts the main XML file.

```sh
healthrelay import ~/Downloads/export.zip --only sleep steps workout
healthrelay status --dataset archive --show-names
healthrelay compare sleep --dataset archive --days 14
```

Omit `--only` to include all seven supported categories. Each successful import **replaces** the previous archive snapshot. A parsing failure or an empty selection leaves the previous snapshot intact. A valid file with only some categories replaces it. The original export stays where you put it. Keep it outside this project.

Dates default to today in the computer’s time zone. For older data, choose the latest recorded day shown by `status`. To select a particular watch, add `--source` followed by its ID. The optional global time zone goes before the command.

```sh
healthrelay --timezone Asia/Manila daily sleep --dataset archive --end 2026-05-12 --days 7
healthrelay workouts --dataset archive --days 30 --limit 5
```

## Connect a desktop AI client

HealthRelay uses [MCP over standard input and output](https://py.sdk.modelcontextprotocol.io/client/transports/). A desktop client starts its own local process. This version has no hosted URL or sign-in service for web connectors.

First, try connecting the fictional dataset. Choose the settings format your client accepts.

```sh
healthrelay demo
healthrelay config --dataset demo --client codex
healthrelay config --dataset demo --client json
```

The first config command prints a TOML section for [Codex settings](https://developers.openai.com/codex/mcp), normally at `~/.codex/config.toml`. The second prints a JSON entry under `mcpServers`. Merge the chosen entry into your client's existing settings and restart the client. The commands only print settings. Recreate them if you move the project or its Python environment.

> Check the dates first. Compare my last 14 nights with the previous 14. Show how many nights were recorded and keep each source separate.

Remove or disable the demo entry before using real data. Run the config command with `--dataset archive` or `--dataset phone`. Each entry exposes exactly one snapshot. **A connected client can send answers to its AI provider.** Use a client and model you trust, and review [what leaves your device](PRIVACY.md) before connecting real data.

## Sync from iPhone

The optional [iOS 17+ companion](ios/README.md) requires Xcode and HealthKit signing. Both devices must be on a trusted local network. Use your Mac’s private Wi-Fi address in place of the example below.

```sh
uv sync --locked --extra sync
source .venv/bin/activate
healthrelay receive --host 192.168.1.20
```

On a Mac, once the sync extra is installed, you can double-click **Sync iPhone.command** in the project folder to start the receiver on Wi-Fi. This replaces the manual receiver command above. If port 8787 is busy, HealthRelay chooses a free port and includes it in the code. Use `--port` to require a particular port.

Scan the code in HealthRelay, check the destination, select categories and tap **Sync now**. Keep the receiver open for transfers. You can enable sync on opening the app after the first successful transfer. There is no unattended background sync. Restarting the receiver requires a new code.

A successful transfer replaces the phone snapshot with records starting at local midnight 30 days ago. This includes removing deselected categories. A completely empty transfer keeps the last good copy. The phone and archive snapshots stay separate. The receiver accepts uploads only. Never expose it to the internet.

## Renew a free iPhone build

Free Personal Team profiles last seven days. [Enable signing](ios/README.md#automatic-signing-at-sync-startup), then open the optional [Mac menu bar app](macos/README.md) to renew over Wi-Fi without starting the receiver. The app checks during normal Mac use and shows the last confirmed expiry. Select **Open at Login** if you want it to return after restarting your Mac.

With three days or less left, Xcode can renew the same app in place on the paired iPhone. The Mac needs internet access and a connection to your phone. If you prefer to leave the menu app closed, starting the sync receiver also checks for renewal.

## What the four tools report

| Tool | Result |
| --- | --- |
| `health_status` | Source IDs, category coverage, first and latest samples, time zone and import time |
| `daily_summary` | Daily values for one metric over 1 to 31 calendar days |
| `compare_periods` | Recorded days, missing days, mean, median and mean change across adjacent periods of 1 to 31 days each |
| `list_workouts` | Up to 50 recent activities, with timestamps and active minutes where available |

Each query reads the latest complete snapshot. There are no MCP tools to import, edit, erase, run SQL or open arbitrary files. You can also use the CLI alone.

| Metric | Calculation |
| --- | --- |
| `sleep` | Minutes asleep in the longest session ending on each wake date. Asleep intervals up to 90 minutes apart form a session. Gaps and time in bed add no sleep. Overlap counts once. Conflicting known stages appear as mixed. Wake minutes include only recorded awake intervals inside the session. |
| `steps`, `active_energy` | Total steps or kcal by start date. The phone sends daily HealthKit totals. Export samples stay separate by source label. |
| `heart_rate`, `resting_heart_rate`, `hrv` | Daily sample mean in beats per minute or milliseconds for HRV (SDNN). Each recorded day has equal weight in comparisons. |
| `workout` | Total workout minutes by start date. Missing duration falls back to elapsed time. |

**Limits.** Missing days are excluded. The first and last day can be partial. A day with no recorded workouts does not lower the average. Compare like sources only. Export totals may differ from Health’s prioritized totals. Different devices with the same source label cannot be distinguished. Identical samples at whole-second precision collapse to one. Daily phone totals keep the date assigned by the iPhone. Other measurements use the configured time zone. These summaries describe recorded data and cannot diagnose a condition.
