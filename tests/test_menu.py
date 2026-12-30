"""The menu helper never runs real device commands or sends diagnostic output."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from healthrelay import signing as s
from macos.check import check


class MenuTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "DeviceSigning"
        self.folder.mkdir(mode=0o700)
        self.enterContext(patch.object(s.sys, "platform", "darwin"))
        self.now = 1800000000
        self.enterContext(patch.object(s.time, "time", return_value=self.now))
        self.external = self.enterContext(
            patch.object(s.subprocess, "run", side_effect=AssertionError("Unexpected real command"))
        )
        self.config = {
            "bundle": "test.example.HealthRelay",
            "team": "TESTTEAM01",
            "device": "F" * 24,
            "uuid": "CCCCCCCC-DDDD-EEEE-FFFF-AAAAAAAAAAAA",
            "enabled": True,
            "expires": self.now + s.WINDOW,
            "digest": "a" * 64,
            "project": str(self.root / "ios"),
        }

    def test_no_account_and_disabled(self):
        self.assertEqual(check(self.root), {"status": "disabled"})
        s._save(self.folder, dict(self.config, enabled=False))
        self.assertEqual(check(self.root), {"status": "disabled"})
        self.external.assert_not_called()

    def test_daily_event_while_early_and_read_only_when_due(self):
        s._save(self.folder, dict(self.config, expires=self.now + s.WINDOW + 1))
        self.assertEqual(check(self.root)["status"], "not_due")
        s._save(self.folder, self.config)
        self.assertEqual(check(self.root, read_only=True)["status"], "enabled")
        self.external.assert_not_called()

    def test_offline_or_locked_keeps_last_expiry_with_no_identifiers(self):
        s._save(self.folder, self.config)
        for error in (b"Device locked", b"Disconnected"):
            self.external.side_effect = None
            self.external.return_value = Mock(returncode=1, stderr=error, stdout=b"")
            result = check(self.root)
            self.assertEqual(result["status"], "away")
            self.assertEqual(result["window"], 3 * 86400)
            self.assertEqual(result["expiry"], s._status(self.config, "enabled")["verified_expiry"])
            self.assertNotIn(self.config["device"], json.dumps(result))
            self.assertNotIn(error.decode(), json.dumps(result))
        self.external.side_effect = subprocess.TimeoutExpired(["devicectl"], 60)
        self.assertEqual(check(self.root)["status"], "away")

    def test_local_overlap_and_invalid_settings_never_sign(self):
        s._save(self.folder, self.config)
        with (self.folder / "renew.lock").open("a") as handle:
            s.fcntl.flock(handle, s.fcntl.LOCK_EX)
            self.assertEqual(check(self.root), {"status": "busy"})
        (self.folder / "settings.json").write_text("broken")
        self.assertEqual(check(self.root), {"status": "attention"})
        self.external.assert_not_called()

    def test_due_while_receiver_closed_and_retry_after_reconnect(self):
        s._save(self.folder, self.config)
        profile = {"expires": self.now + 7 * 86400, "uuid": "D" * 36}
        with (
            patch.object(s, "_installed", side_effect=[s.DeviceUnavailable("away"), None]),
            patch.object(s, "_build", return_value=(self.root / "synthetic.app", profile)) as build,
            patch.object(s, "_receipt", side_effect=[False, True]),
            patch.object(s, "_device") as install,
        ):
            self.assertEqual(check(self.root)["status"], "away")
            build.assert_not_called()
            self.assertEqual(check(self.root)["status"], "renewed")
            self.assertEqual(check(self.root)["status"], "not_due")
            build.assert_called_once()
            install.assert_called_once_with(
                self.config, "install", "app", self.root / "synthetic.app"
            )
        self.assertFalse((self.root / "phone.sqlite3").exists())

    def test_profile_or_source_failure_stays_private(self):
        s._save(self.folder, self.config)
        with (
            patch.object(s, "_installed"),
            patch.object(s, "_build", side_effect=s.SigningError("private text")),
        ):
            result = check(self.root)
        self.assertEqual(result["status"], "attention")
        self.assertNotIn("private text", json.dumps(result))
        self.external.assert_not_called()
