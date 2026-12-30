"""Fictional identifiers only. No devices, signing keys or Apple services required."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from healthrelay import signing as s


class RenewalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "DeviceSigning"
        self.folder.mkdir(mode=0o700)
        self.ios = self.root / "ios"
        for name in s.INPUTS:
            path = self.ios / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("approved fixture")
        self.cache = self.root / "profiles"
        self.cache.mkdir()
        self.enterContext(patch.object(s, "CACHES", (self.cache, self.root / "legacy")))
        self.enterContext(patch.object(s.sys, "platform", "darwin"))
        self.enterContext(patch.object(s.time, "time", return_value=1800000000))
        self.run_mock = self.enterContext(
            patch.object(s, "_run", side_effect=AssertionError("Unexpected external command"))
        )
        self.config = {
            "bundle": "org.example.HealthRelay",
            "team": "TESTTEAM01",
            "device": "1" * 24,
            "project": str(self.ios),
            "digest": s._inputs(self.ios)[0],
            "uuid": "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
            "expires": 1800003600,
            "enabled": True,
        }
        self.current = {
            "devices": [self.config["device"]],
            **{key: self.config[key] for key in ["team", "uuid", "bundle", "expires"]},
        }
        self.next = {
            **self.current,
            "uuid": "AAAAAAAA-BBBB-CCCC-DDDD-FFFFFFFFFFFF",
            "expires": 1800604800,
        }
        self.app = self.root / "app"
        self.profile = self.cache / (self.current["uuid"] + ".mobileprovision")
        self.profile.write_bytes(b"current")

    def test_opt_in_hashes_source_and_requires_verified_install(self):
        self.assertEqual(s.signing(self.root, "if-due"), {"status": "disabled"})
        with (
            patch.object(s, "_profile", return_value=self.current),
            patch.object(s, "_receipt", return_value=False) as verify,
        ):
            with self.assertRaisesRegex(s.SigningError, "did not match"):
                s.signing(self.root, "enable", bundle=self.config["bundle"], project=self.ios)
            self.assertFalse((self.folder / "settings.json").exists())
            verify.return_value = True
            self.assertTrue(
                s.signing(self.root, "enable", bundle=self.config["bundle"], project=self.ios)[
                    "enabled"
                ]
            )
            self.assertEqual((self.folder / "settings.json").stat().st_mode & 0o777, 0o600)
        with patch.object(s, "_installed"):
            (self.ios / s.INPUTS[-1]).write_text("unreviewed")
            with self.assertRaisesRegex(s.SigningError, "source changed"):
                s.signing(self.root, "renew")
        self.assertEqual(s.signing(self.root, "disable")["status"], "disabled")
        self.assertEqual(s.signing(self.root, "if-due")["status"], "disabled")

    def test_not_due_never_contacts_apple(self):
        s._save(self.folder, dict(self.config, expires=1800000000 + s.WINDOW + 1))
        self.assertEqual(s.signing(self.root, "if-due")["status"], "not_due")
        self.run_mock.assert_not_called()

    def test_signed_update_only_after_later_expiry_and_device_readback(self):
        s._save(self.folder, self.config)
        with (
            patch.object(s, "_installed"),
            patch.object(s, "_build", return_value=(self.app, self.next)),
            patch.object(s, "_device") as device,
            patch.object(s, "_receipt", side_effect=[False, True]),
        ):
            result = s.signing(self.root, "if-due")
            self.assertEqual(result["status"], "renewed")
            device.assert_called_once_with(self.config, "install", "app", self.app)
        self.assertEqual(s.signing(self.root, "if-due")["status"], "not_due")
        self.assertEqual(
            json.loads((self.folder / "settings.json").read_text())["uuid"], self.next["uuid"]
        )
        self.assertNotIn(self.config["device"], str(result))

    def test_unconfirmed_install_recovers_without_reinstalling(self):
        s._save(self.folder, self.config)
        with (
            patch.object(s, "_installed"),
            patch.object(s, "_build", return_value=(self.app, self.next)),
            patch.object(s, "_device") as device,
            patch.object(s, "_receipt", side_effect=[False, False, True]),
        ):
            with self.assertRaisesRegex(s.SigningError, "not confirmed"):
                s.signing(self.root, "if-due")
            self.assertEqual(json.loads((self.folder / "settings.json").read_text()), self.config)
            self.assertEqual(s.signing(self.root, "if-due")["status"], "renewed")
            self.assertEqual(device.call_count, 1)

    def test_same_profile_never_prompts_an_install(self):
        with (
            patch.object(s, "_installed"),
            patch.object(s, "_build", return_value=(self.app, self.current)),
            self.assertRaisesRegex(s.SigningError, "later profile"),
        ):
            s._renew(self.folder, self.config)
        self.run_mock.assert_not_called()

    def test_disconnected_iphone_is_nonfatal_to_sync(self):
        s._save(self.folder, self.config)
        error = io.StringIO()
        with (
            patch.object(s, "_installed", side_effect=s.SigningError("Unlock the paired iPhone.")),
            redirect_stderr(error),
        ):
            s.on_sync_start(self.root)
        self.assertIn("Unlock", error.getvalue())
        self.assertEqual(json.loads((self.folder / "settings.json").read_text()), self.config)

    def test_restore_exact_profile_even_on_interruption(self):
        other = self.cache / "BBBBBBBB-BBBB-CCCC-DDDD-EEEEEEEEEEEE.mobileprovision"
        other.write_bytes(b"other")

        def profile(path):
            if path == other:
                return dict(self.current, devices=["2" * 24], uuid=other.stem)
            return self.current

        with (
            patch.object(s, "_profile", side_effect=profile),
            self.assertRaises(KeyboardInterrupt),
            s._request_later_profile(self.folder, self.config),
        ):
            self.assertFalse(self.profile.exists())
            self.assertEqual(other.read_bytes(), b"other")
            raise KeyboardInterrupt
        self.assertEqual(self.profile.read_bytes(), b"current")
        self.assertEqual(other.read_bytes(), b"other")

    def test_keep_new_profiles_and_never_overwrite_replacements(self):
        with (
            patch.object(s, "_profile", return_value=self.current),
            s._request_later_profile(self.folder, self.config),
        ):
            self.assertFalse(self.profile.exists())
            self.profile.write_bytes(b"new on disk")
        self.assertEqual(self.profile.read_bytes(), b"new on disk")
        self.assertEqual(next(self.folder.glob("held-*")).read_bytes(), b"current")
        newer = self.cache / (self.next["uuid"] + ".mobileprovision")
        newer.write_bytes(b"new")
        with (
            patch.object(s, "_profile", return_value=self.next),
            s._request_later_profile(self.folder, self.config),
        ):
            self.assertEqual(newer.read_bytes(), b"new")

    def test_signed_profile_cannot_change_device_or_app(self):
        (self.root / "build").mkdir()
        forged = dict(self.next, devices=["2" * 24])
        self.run_mock.side_effect = None
        with (
            patch.object(s, "_candidates", return_value=[]),
            patch.object(s, "_profile", return_value=forged),
            self.assertRaisesRegex(s.SigningError, "does not match"),
        ):
            s._build(self.config, self.folder, self.root / "build")
        self.assertEqual(self.run_mock.call_count, 1)

    def test_profile_receipt_needs_exact_uuid_and_team(self):
        cfg = self.config
        row = {
            "teamIdentifier": cfg["team"],
            "uuid": cfg["uuid"].lower(),
            "entitlements": ["com.apple.developer.healthkit"],
            "hasExpired": False,
        }
        row["expirationDate"] = s.datetime.fromtimestamp(cfg["expires"], s.UTC).isoformat()
        with (
            patch.object(s, "_installed"),
            patch.object(s, "_device", return_value={"provisioningProfiles": [row]}),
        ):
            self.assertTrue(s._receipt(cfg))
            row["teamIdentifier"] = "OTHERTEAM1"
            self.assertFalse(s._receipt(cfg))
            row["teamIdentifier"] = cfg["team"]
            row["uuid"] = self.next["uuid"]
            self.assertFalse(s._receipt(cfg))
