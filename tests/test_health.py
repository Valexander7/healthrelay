import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from healthrelay.queries import Health
from healthrelay.store import accept_phone, db_file, forget, reader, save


def record(metric, value, start="2025-01-04T04:00:00Z", end=None, source="Watch", **fields):
    return {
        "metric": metric,
        "value": value,
        "source": source,
        "start": start,
        "end": end or start,
        **fields,
    }


def phone(**overrides):
    return {
        "version": 1,
        "from": "2025-01-03T00:00:00Z",
        "generated_at": "2025-01-05T00:00:00Z",
        "metrics": ["steps"],
        "records": [record("steps", 123)],
        **overrides,
    }


class Tests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "private"
        self.zone = ZoneInfo("Asia/Manila")

    def read(self, dataset="archive"):
        db = self.enterContext(reader(self.root, dataset))
        return Health(db, dataset, self.zone)

    def test_overnight_sleep_with_overlap_nap_and_unrecorded_intervals(self):
        def part(stage, start, end):
            return record(
                "sleep", stage, "2025-01-03T" + start + ":00Z", "2025-01-03T" + end + ":00Z"
            )

        events = [
            part("in_bed", "13:30", "22:50"),
            part("deep", "14:00", "15:00"),
            part("deep", "14:30", "15:30"),
            part("asleep", "15:00", "16:00"),
            part("awake", "15:55", "16:30"),
            part("core", "16:30", "19:30"),
            part("rem", "19:00", "20:00"),
            part("awake", "20:00", "20:10"),
            part("core", "22:00", "22:20"),
        ]
        self.assertEqual(save(self.root, "archive", events * 2), len(events))
        h = self.read()
        day = h.report("sleep", 1, "2025-01-04")["sources"][0]["daily"][0]
        self.assertEqual(day["date"], "2025-01-04")
        self.assertEqual(day["value"], 330)
        self.assertEqual(day["recorded_awake_minutes"], 30)
        self.assertEqual(
            day["stage_minutes"], {"deep": 90, "asleep": 30, "core": 150, "mixed": 30, "rem": 30}
        )
        self.assertEqual(h.report("sleep", 1, "2025-01-03")["sources"], [])

    def test_dst_and_session_gap_boundary(self):
        self.zone = ZoneInfo("America/New_York")
        save(
            self.root,
            "archive",
            [
                record("sleep", "core", "2025-03-09T01:30:00-05:00", "2025-03-09T03:30:00-04:00"),
                record("sleep", "core", "2025-03-09T05:00:00-04:00", "2025-03-09T05:30:00-04:00"),
                record("sleep", "core", "2025-03-09T07:00:01-04:00", "2025-03-09T07:30:00-04:00"),
            ],
        )
        day = self.read().report("sleep", 1, "2025-03-09")["sources"][0]["daily"][0]
        self.assertEqual(day["value"], 90)
        self.assertEqual(day["seconds_asleep"], 5400)

    def test_daily_means_missing_and_sources(self):
        save(
            self.root,
            "archive",
            [
                record("heart_rate", 70),
                record("heart_rate", 80),
                record("heart_rate", 45, source="Phone"),
                record("heart_rate", 90, "2025-01-01T13:00:00Z"),
                record("steps", 52),
                record("steps", 50),
                record("steps", 200, source="Phone"),
            ],
        )
        h = self.read()
        self.assertNotIn("Watch", json.dumps(h.status()))
        key = next(s["source"] for s in h.status(True)["coverage"] if s["name"] == "Watch")
        self.assertEqual(len(h.report("steps", 1, "2025-01-04")["sources"]), 2)
        self.assertEqual(
            h.report("steps", 1, "2025-01-04", key)["sources"][0]["current"]["mean"], 102
        )
        report = h.report("heart_rate", 2, "2025-01-04", key, compare=True)["sources"][0]
        self.assertEqual(report["current"]["mean"], 75)
        self.assertEqual(report["current"]["missing_days"], 1)
        self.assertEqual(report["mean_change"], -15)
        self.assertIsNone(
            h.report("steps", 2, "2025-01-04", key, compare=True)["sources"][0]["mean_change"]
        )
        for args in (
            ("hrv", 32),
            ("hrv", 0),
            ("hrv", 4, "2025-02-30"),
            ("other", 4),
            ("steps", 1, None, "wrong"),
        ):
            with self.assertRaises(ValueError):
                h.report(*args)

    def test_workouts_use_active_duration(self):
        save(
            self.root,
            "archive",
            [
                record("workout", "Running", end="2025-01-04T05:00:00Z", duration_seconds=1500),
                record("workout", "Walking", "2025-01-04T05:00:00Z", "2025-01-04T05:10:00Z"),
            ],
        )
        h = self.read()
        result = h.workouts(1, "2025-01-04", limit=1)
        self.assertTrue(result["more_available"])
        self.assertEqual(result["workouts"][0]["activity"], "Walking")
        self.assertEqual(h.report("workout", 1, "2025-01-04")["sources"][0]["current"]["mean"], 35)

    def test_private_atomic_replace_and_readonly(self):
        save(self.root, "archive", [record("steps", 1)])
        old = self.read()
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(db_file(self.root, "archive").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(sqlite3.OperationalError):
            old.db.execute("DELETE FROM samples")

        def interrupted():
            yield record("steps", 2)
            raise ValueError("bad archive")

        with self.assertRaises(ValueError):
            save(self.root, "archive", interrupted())
        self.assertEqual(self.read().db.execute("SELECT value FROM samples").fetchone()[0], 1)
        save(self.root, "archive", [record("steps", 3)])
        self.assertEqual(old.db.execute("SELECT value FROM samples").fetchone()[0], 1)
        self.assertEqual(self.read().db.execute("SELECT value FROM samples").fetchone()[0], 3)
        self.assertFalse(list(self.root.glob(".loading-*")))

    def test_untrusted_directory_and_symlinks(self):
        self.root.mkdir(mode=0o700)
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            save(self.root, "archive", [record("steps", 1)])
        self.root.chmod(0o700)
        save(self.root, "archive", [record("steps", 1)])
        db_file(self.root, "phone").symlink_to(db_file(self.root, "archive"))
        with self.assertRaises(ValueError):
            self.read("phone")

    def test_daily_total_retains_phone_date_across_timezones(self):
        self.zone = ZoneInfo("America/Los_Angeles")
        rec = record("steps", 800, "2025-01-04T00:00:00+08:00", "2025-01-05T00:00:00+08:00")
        accept_phone(self.root, phone(records=[rec]))
        h = self.read("phone")
        self.assertEqual(h.status()["coverage"][0]["first_phone_day"], "2025-01-04")
        self.assertEqual(h.report("steps", 1, "2025-01-04")["sources"][0]["current"]["mean"], 800)
        self.assertEqual(h.report("steps", 1, "2025-01-03")["sources"], [])

    def test_forget_checks_partial_copies(self):
        save(self.root, "archive", [record("steps", 1)])
        partial = self.root / ".loading-archive-fixture"
        partial.mkdir()
        with self.assertRaisesRegex(ValueError, "Unfinished import"):
            forget(self.root, "archive")
        self.assertTrue(db_file(self.root, "archive").exists())
        partial.rmdir()
        forget(self.root, "archive")
        self.assertFalse(db_file(self.root, "archive").exists())

    def test_phone_validation_rollback_and_separate_store(self):
        save(self.root, "archive", [record("steps", 1)])
        self.assertEqual(accept_phone(self.root, phone()), 1)
        self.assertEqual(accept_phone(self.root, phone()), 1)
        for payload in [
            phone(version=True),
            phone(extra=0),
            phone(records=[]),
            phone(metrics=["steps", "steps"]),
            phone(metrics=["steps", []]),
            phone(generated_at="2025-01-04T23:59:00Z"),
            phone(records=[record("hrv", 20)]),
            phone(records=[record("steps", 200, "2024-01-02T00:00:00Z")]),
            phone(records=[record("steps", 1, "2025-01-04T04:00:00")]),
            phone(records=[record("steps", 1, patient="not allowed")]),
            phone(records=[record("steps", 1, source="")]),
            phone(records=[record("steps", 1, source="x\ny")]),
            phone(records=[record("steps", -1)]),
            phone(records=[record("steps", float("nan"))]),
            phone(records=[record("steps", True)]),
            phone(records=[record("steps", "250")]),
            phone(metrics=["sleep"], records=[record("sleep", "wrong")]),
        ]:
            with self.assertRaises(ValueError):
                accept_phone(self.root, payload)
        self.assertEqual(
            self.read("phone").db.execute("SELECT value FROM samples").fetchone()[0], 123
        )
        accept_phone(self.root, phone(metrics=["hrv"], records=[record("hrv", 28)]))
        self.assertEqual(self.read("phone").status()["selected_metrics"], ["hrv"])
        self.assertEqual(self.read("phone").report("steps", 1, "2025-01-04")["sources"], [])
        self.assertEqual(self.read().db.execute("SELECT value FROM samples").fetchone()[0], 1)
