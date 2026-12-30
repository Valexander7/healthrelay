"""Small terminal tour using a real MCP client and a temporary, fictional dataset."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .demo import samples
from .store import save


def _duration(minutes):
    hours, minutes = divmod(round(minutes), 60)
    return f"{hours} h {minutes:02d} min"


async def tour(zone):
    print("\nHealthRelay    /    Apple Health demo\n", flush=True)
    print("Fictional records. This demo runs locally and uses no AI account.\n", flush=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "demo"
        save(root, "demo", samples(zone))
        spec = StdioServerParameters(
            command=sys.executable,
            args=[
                "-I",
                "-m",
                "healthrelay",
                "--store",
                str(root),
                "--timezone",
                str(zone),
                "serve",
                "--dataset",
                "demo",
            ],
        )
        async with stdio_client(spec) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def ask(tool, **params):
                result = await client.call_tool(tool, params)
                if result.isError or not result.structuredContent:
                    raise RuntimeError(f"Demo tool {tool} could not read its snapshot.")
                return result.structuredContent

            status = await ask("health_status")
            print(
                f"{len(status['selected_metrics'])} categories  /  28 days  /  {status['timezone']}"
            )
            print("\nHow has my sleep changed over the last two weeks?")
            sleep = (await ask("compare_periods", metric="sleep"))["sources"][0]
            print(
                f"  {_duration(sleep['current']['mean'])} per night, "
                f"up from {_duration(sleep['previous']['mean'])}."
            )
            print(f"  {sleep['current']['recorded_days']} nights recorded in each period.")
            print("\nWhat was my resting heart rate this week?")
            rates = (await ask("daily_summary", metric="resting_heart_rate"))["sources"][0]
            print(f"  {rates['current']['mean']:g} bpm on average over the last seven days.")
            print("\nWhat were my last three workouts?")
            workouts = (await ask("list_workouts", limit=3, days=14))["workouts"]
            for item in workouts:
                print(f"  {item['start'][:10]}    {item['activity']}    {item['minutes']:g} min")
    print("\nAll four read-only tools answered. The temporary demo is closed.\n")
