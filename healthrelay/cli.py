"""Local imports and terminal queries. None of the write commands are MCP tools."""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tzlocal import get_localzone_name

from .queries import Health
from .store import DATASETS, UNITS, accept_phone, default_dir, forget, reader, save


def parser():
    p = argparse.ArgumentParser(
        prog="healthrelay", description="Read Apple Health snapshots locally."
    )
    p.add_argument(
        "--store", type=Path, default=default_dir(), help="private directory outside the code"
    )
    p.add_argument("--timezone", help="IANA time zone, defaults to this computer's local zone")
    commands = p.add_subparsers(required=True, dest="command")
    commands.add_parser("tour", help="try all four tools on temporary fictional data")
    commands.add_parser("demo", help="create an isolated 28-day fictional snapshot")
    load = commands.add_parser(
        "import", help="replace the archive snapshot from a ZIP or XML export"
    )
    load.add_argument("file", type=Path)
    load.add_argument("--only", nargs="+", choices=UNITS, help="store only the chosen metrics")
    receive = commands.add_parser("receive", help="pair an iPhone on this Wi-Fi network")
    receive.add_argument("--host", required=True, help="this computer's private LAN IPv4 address")
    receive.add_argument(
        "--port", type=int, help="use a fixed port (default: 8787 or a free port if busy)"
    )
    sign = commands.add_parser(
        "signing", help="opt in to Personal Team renewal on Mac sync startup"
    )
    sign.add_argument("action", choices=("enable", "disable", "status", "renew", "if-due"))
    sign.add_argument("--bundle-id", help="installed app identifier, required to enable")
    sign.add_argument("--project", type=Path, help="trusted iOS source folder, defaults to ./ios")
    for cmd, help_text in (
        ("status", "list sources and coverage"),
        ("daily", "daily values for one metric"),
        ("compare", "compare two adjacent periods"),
        ("workouts", "list recent workouts"),
        ("serve", "run read-only MCP over stdio"),
        ("config", "print MCP client settings"),
        ("forget", "remove one local snapshot"),
    ):
        sub = commands.add_parser(cmd, help=help_text)
        sub.add_argument("--dataset", choices=DATASETS, required=True)
        if cmd == "status":
            sub.add_argument(
                "--show-names", action="store_true", help="reveal original source labels here"
            )
        if cmd == "forget":
            sub.add_argument("--confirm", action="store_true", required=True)
        if cmd == "config":
            sub.add_argument("--client", choices=("json", "codex"), default="json")
        if cmd in ("daily", "compare"):
            sub.add_argument("metric", choices=UNITS)
        if cmd in ("daily", "compare", "workouts"):
            sub.add_argument("--days", type=int, default=14 if cmd == "compare" else 7)
            sub.add_argument("--end", help="inclusive YYYY-MM-DD, defaults to today")
            sub.add_argument("--source", help="ID from status")
        if cmd == "workouts":
            sub.add_argument("--limit", type=int, default=10)
    return p


def _config(args, zone):
    # Use the interpreter inside this environment even if a desktop client has a different PATH.
    options = {
        "command": sys.executable,
        "args": [
            "-I",
            "-m",
            "healthrelay",
            "--store",
            str(args.store.absolute()),
            "--timezone",
            str(zone),
            "serve",
            "--dataset",
            args.dataset,
        ],
    }
    name = "healthrelay-" + args.dataset
    if args.client == "codex":
        print(f"[mcp_servers.{name}]")
        for key, value in options.items():
            print(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    else:
        print(json.dumps({"mcpServers": {name: options}}, indent=2, ensure_ascii=False))


def run(a):
    root = a.store.expanduser()
    a.store = root
    zone = ZoneInfo(a.timezone or get_localzone_name())
    if a.command == "tour":
        import asyncio

        from .tour import tour

        asyncio.run(tour(zone))
        return
    if a.command == "config":
        _config(a, zone)
        return
    if a.command == "serve":
        from .server import create_server

        create_server(root, a.dataset, zone).run(transport="stdio")
        return
    if a.command == "signing":
        from .signing import signing

        return signing(root, a.action, bundle=a.bundle_id, project=a.project)
    if a.command == "receive":
        try:
            from .receiver import serve
        except ModuleNotFoundError:
            raise ValueError("Install the sync extra first with uv sync --extra sync.") from None

        def prepare():
            if sys.platform == "darwin":
                from .signing import on_sync_start

                on_sync_start(root)

        def accept(payload):
            accept_phone(root, payload)
            print("Phone snapshot saved.", flush=True)

        serve(a.host, a.port, accept, before_pairing=prepare)
        return
    if a.command == "demo":
        from .demo import samples

        count = save(root, "demo", samples(zone))
        return {"dataset": "demo", "saved": count, "fictional": True}
    if a.command == "import":
        from .apple import iter_export

        selected = set(a.only or UNITS)
        rows = (r for r in iter_export(a.file.expanduser()) if r["metric"] in selected)
        return {"dataset": "archive", "saved": save(root, "archive", rows, selected=selected)}
    if a.command == "forget":
        forget(root, a.dataset)
        return {"removed": a.dataset}
    with reader(root, a.dataset) as db:
        health = Health(db, a.dataset, zone)
        if a.command == "status":
            return health.status(a.show_names)
        if a.command == "workouts":
            return health.workouts(a.days, a.end, a.source, a.limit)
        return health.report(a.metric, a.days, a.end, a.source, compare=a.command == "compare")


def main():
    os.umask(0o077)
    try:
        result = run(parser().parse_args())
        if result is not None:
            print(json.dumps(result, indent=2))
    except ZoneInfoNotFoundError:
        sys.exit("Unknown timezone. Try --timezone UTC before the command.")
    except ValueError as exc:
        sys.exit(str(exc))
    except (OSError, sqlite3.Error):
        sys.exit(
            "Could not access the file, database or network address. Check permissions and space."
        )
    except KeyboardInterrupt:
        sys.exit(130)
