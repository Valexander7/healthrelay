"""Exercise the installed entry point and a real MCP client on stdin/stdout."""

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def test_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "space in path"

            def cli(*args):
                return subprocess.check_output(
                    [
                        sys.executable,
                        "-I",
                        "-m",
                        "healthrelay",
                        "--store",
                        str(root),
                        "--timezone",
                        "UTC",
                        *args,
                    ],
                    cwd=tmp,
                    text=True,
                )

            demo = json.loads(cli("demo"))
            self.assertTrue(demo["fictional"])
            spec = json.loads(cli("config", "--dataset", "demo"))["mcpServers"]["healthrelay-demo"]
            codex = tomllib.loads(cli("config", "--dataset", "demo", "--client", "codex"))
            self.assertEqual(codex["mcp_servers"]["healthrelay-demo"], spec)
            async with (
                stdio_client(StdioServerParameters(**spec, cwd=tmp)) as streams,
                ClientSession(*streams) as client,
            ):
                await client.initialize()
                tools = (await client.list_tools()).tools
                self.assertEqual(
                    {t.name for t in tools},
                    {"health_status", "daily_summary", "compare_periods", "list_workouts"},
                )
                self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
                for tool, args in (
                    ("health_status", {}),
                    ("daily_summary", {"metric": "steps"}),
                    ("list_workouts", {}),
                    ("compare_periods", {"metric": "sleep"}),
                ):
                    response = await client.call_tool(tool, args)
                    self.assertFalse(response.isError, response.content)
                    self.assertEqual(response.structuredContent["dataset"], "demo")
                    self.assertNotIn("Demo Watch", str(response.content))
                comparison = response.structuredContent["sources"][0]
                self.assertEqual(comparison["previous"]["recorded_days"], 14)
                self.assertGreater(comparison["mean_change"], 25)
                self.assertTrue(
                    (await client.call_tool("daily_summary", {"metric": "hrv", "days": 60})).isError
                )
                self.assertTrue(
                    (await client.call_tool("daily_summary", {"metric": "private"})).isError
                )
                self.assertTrue((await client.call_tool("import_zip", {})).isError)
                cli("forget", "--dataset", "demo", "--confirm")
                missing = await client.call_tool("health_status", {})
                self.assertTrue(missing.isError)
                self.assertNotIn(tmp, str(missing.content))

    def test_import_only_and_partial_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "export.xml"
            xml.write_text(
                "<HealthData>"
                + "".join(
                    f'<Record type="HKQuantityTypeIdentifier{kind}" unit="{unit}" value="2" '
                    'sourceName="Example" startDate="2025-09-01 10:00:00 +0000" '
                    'endDate="2025-09-01 10:00:00 +0000"/>'
                    for kind, unit in [("StepCount", "count"), ("HeartRate", "count/min")]
                )
                + "</HealthData>"
            )
            command = [sys.executable, "-I", "-m", "healthrelay", "--store", tmp]
            data = json.loads(
                subprocess.check_output(command + ["import", str(xml), "--only", "steps"])
            )
            self.assertEqual(data["saved"], 1)
            xml.write_text("<HealthData>")
            bad = subprocess.run(
                command + ["import", str(xml)], check=False, capture_output=True, text=True
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertNotIn("Traceback", bad.stderr)
            status = json.loads(
                subprocess.check_output(command + ["status", "--dataset", "archive"])
            )
            self.assertEqual(status["selected_metrics"], ["steps"])
            self.assertEqual(len(status["coverage"]), 1)
