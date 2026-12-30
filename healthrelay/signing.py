"""Opt-in, Mac-only Personal Team renewal. Never exposed as an MCP tool."""

import fcntl
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .locations import _private

WINDOW = 3 * 86400
PROJECT = "HealthRelay.xcodeproj"
INPUTS = (
    PROJECT + "/project.pbxproj",
    "HealthRelay/Info.plist",
    "HealthRelay/HealthRelay.entitlements",
    "HealthRelay/HealthRelay.swift",
    "HealthRelay/CodeScanner.swift",
    "HealthRelay/HealthReader.swift",
    "HealthRelay/Pairing.swift",
)
CACHES = (
    Path.home() / "Library/Developer/Xcode/UserData/Provisioning Profiles",
    Path.home() / "Library/MobileDevice/Provisioning Profiles",
)


class SigningError(ValueError):
    """Only show actionable messages, never raw device, build or Keychain output."""


class DeviceUnavailable(SigningError):
    """A connection or lock issue that can resolve without account changes."""


class RenewalBusy(SigningError):
    """Another local process already owns the signing lock."""


def _run(cmd, *, cwd=None, timeout=30):
    try:
        cp = subprocess.run(
            cmd,
            capture_output=True,
            cwd=cwd,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, subprocess.TimeoutExpired) and "devicectl" in cmd:
            raise DeviceUnavailable("The paired iPhone did not respond.") from None
        raise SigningError("Xcode tools unavailable or timed out. Check Xcode setup.") from None
    if cp.returncode:
        diagnostic = (cp.stdout + cp.stderr).lower()
        if b"locked" in diagnostic and b"unlocked" not in diagnostic:
            raise DeviceUnavailable("Unlock the paired iPhone, then try again.")
        if cmd[0] == "/usr/bin/xcodebuild":
            raise SigningError(
                "Xcode could not sign. Check your Personal Team and account in Xcode."
            )
        if "devicectl" in cmd:
            raise DeviceUnavailable("Connect and unlock the original iPhone. Check it in Xcode.")
        raise SigningError("The development signature or profile could not be verified.")
    return cp.stdout


def _profile(path):
    try:
        doc = plistlib.loads(_run(["/usr/bin/security", "cms", "-D", "-i", str(path)]))
        ent = doc["Entitlements"]
        team = doc["TeamIdentifier"][0]
        full = ent["application-identifier"]
        if not (
            doc.get("LocalProvision")
            and ent.get("com.apple.developer.healthkit")
            and ent.get("get-task-allow")
            and full.startswith(team + ".")
        ):
            return None
        return {
            "team": team,
            "bundle": full[len(team) + 1 :],
            "devices": doc["ProvisionedDevices"],
            "uuid": doc["UUID"].upper(),
            "expires": int(doc["ExpirationDate"].replace(tzinfo=UTC).timestamp()),
        }
    except (KeyError, TypeError, IndexError, AttributeError, plistlib.InvalidFileException):
        raise SigningError("Could not decode the development profile.") from None


def _candidates(bundle):
    for i, folder in enumerate(CACHES):
        for path in folder.glob("*.mobileprovision"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                profile = _profile(path)
            except SigningError:
                continue
            if profile and profile["bundle"] == bundle:
                yield i, path, profile


def _inputs(project):
    contents = {}
    for name in INPUTS:
        path = project / name
        if not path.is_file() or path.is_symlink() or path.resolve().parent.parent != project:
            raise SigningError("Choose the trusted HealthRelay ios source directory.")
        contents[name] = path.read_bytes()
    digest = hashlib.sha256()
    for name, data in contents.items():
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest(), contents


def _validate(cfg):
    rules = {
        "team": r"[A-Z0-9]{10}",
        "bundle": r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
        "device": r"[A-Fa-f0-9-]{20,44}",
        "digest": r"[a-f0-9]{64}",
        "uuid": r"[A-F0-9-]{36}",
    }
    if not (
        isinstance(cfg, dict)
        and all(
            isinstance(cfg.get(k), str) and re.fullmatch(pattern, cfg[k])
            for k, pattern in rules.items()
        )
        and type(cfg.get("expires")) is int
        and 0 < cfg["expires"] < 7258118400
        and isinstance(cfg.get("project"), str)
        and Path(cfg["project"]).is_absolute()
        and type(cfg.get("enabled")) is bool
    ):
        raise SigningError("Invalid renewal settings. Enable again from a trusted checkout.")


def _device(cfg, group, verb, *args):
    raw = _run(
        [
            "/usr/bin/xcrun",
            "devicectl",
            "device",
            group,
            verb,
            "--device",
            cfg["device"],
            "--timeout",
            "45",
            "--json-output",
            "-",
            *map(str, args),
        ],
        timeout=60,
    )
    try:
        response = json.loads(raw)
        if response["info"]["outcome"] == "success" and isinstance(response["result"], dict):
            return response["result"]
    except (ValueError, TypeError, KeyError):
        pass
    raise SigningError("Could not verify the operation on the paired iPhone.")


def _installed(cfg):
    found = _device(cfg, "info", "apps", "--bundle-id", cfg["bundle"]).get("apps", [])
    if (
        len(found) != 1
        or found[0].get("bundleIdentifier") != cfg["bundle"]
        or found[0].get("name") != "HealthRelay"
        or not found[0].get("builtByDeveloper")
    ):
        raise SigningError(
            "Expected a developer build of HealthRelay on this phone. No app installed."
        )


def _receipt(cfg):
    _installed(cfg)
    profiles = _device(cfg, "profile", "list", "--type", "provisioning", "--search", cfg["bundle"])
    for entry in profiles.get("provisioningProfiles", []):
        if (
            entry.get("teamIdentifier") == cfg["team"]
            and entry.get("uuid", "").upper() == cfg["uuid"]
            and "com.apple.developer.healthkit" in entry.get("entitlements", [])
            and not entry.get("hasExpired", True)
        ):
            expiry = datetime.fromisoformat(entry["expirationDate"])
            if expiry.tzinfo and int(expiry.timestamp()) == cfg["expires"]:
                return True
    return False


def _matches(cfg, profile):
    return bool(
        profile
        and profile["team"] == cfg["team"]
        and profile["bundle"] == cfg["bundle"]
        and profile["devices"] == [cfg["device"]]
    )


def _restore(folder):
    # A process may have been interrupted during a previous build. Never overwrite Xcode files.
    for path in folder.glob("held-*"):
        match = re.fullmatch(r"held-([01])-([A-Fa-f0-9-]{36}\.mobileprovision)", path.name)
        if match and path.is_file() and not path.is_symlink():
            original = CACHES[int(match[1])] / match[2]
            if not original.exists() and not original.is_symlink():
                path.rename(original)


@contextmanager
def _request_later_profile(folder, cfg):
    # Xcode reuses any eligible local profile. Temporarily move only the exact single-device
    # Personal Team matches. A newer profile from an interrupted install remains available.
    _restore(folder)
    try:
        for i, path, p in _candidates(cfg["bundle"]):
            if (
                not _matches(cfg, p)
                or p["expires"] > cfg["expires"]
                or not re.fullmatch(r"[A-Fa-f0-9-]{36}", path.stem)
                or path.stem.upper() != p["uuid"]
            ):
                continue
            parked = folder / f"held-{i}-{path.name}"
            if parked.exists() or parked.is_symlink():
                raise SigningError("Existing profile backup requires review. Originals preserved.")
            path.rename(parked)
        yield
    finally:
        _restore(folder)


def _build(cfg, folder, scratch):
    digest, files = _inputs(Path(cfg["project"]))
    if digest != cfg["digest"]:
        raise SigningError("The iPhone source changed. Review it before enabling renewal again.")
    for name, data in files.items():
        path = scratch / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    with _request_later_profile(folder, cfg):
        _run(
            [
                "/usr/bin/xcodebuild",
                "-project",
                PROJECT,
                "-scheme",
                "HealthRelay",
                "-configuration",
                "Debug",
                "-destination",
                "platform=iOS,id=" + cfg["device"],
                "-destination-timeout",
                "30",
                "-derivedDataPath",
                "Build",
                "CODE_SIGN_STYLE=Automatic",
                "DEVELOPMENT_TEAM=" + cfg["team"],
                "PRODUCT_BUNDLE_IDENTIFIER=" + cfg["bundle"],
                "-allowProvisioningUpdates",
                "-allowProvisioningDeviceRegistration",
                "build",
            ],
            cwd=scratch,
            timeout=300,
        )
    app = scratch / "Build/Build/Products/Debug-iphoneos/HealthRelay.app"
    profile = _profile(app / "embedded.mobileprovision")
    if not _matches(cfg, profile):
        raise SigningError("Signed profile does not match the approved team, app and phone.")
    _run(["/usr/bin/codesign", "--verify", "--strict", str(app)])
    ent = plistlib.loads(
        _run(["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(app)])
    )
    info = plistlib.loads((app / "Info.plist").read_bytes())
    if not (
        ent.get("application-identifier") == cfg["team"] + "." + cfg["bundle"]
        and ent.get("com.apple.developer.healthkit")
        and not info.get("NSHealthUpdateUsageDescription")
        and info.get("CFBundleIdentifier") == cfg["bundle"]
    ):
        raise SigningError("Unexpected app identity or Health permissions. Installation skipped.")
    return app, profile


def _save(folder, cfg):
    _validate(cfg)
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as tmp:
        json.dump(cfg, tmp)
    os.replace(tmp.name, folder / "settings.json")


def _enable(folder, bundle, project):
    if not bundle:
        raise SigningError("Provide --bundle-id for your installed developer build.")
    project = project.resolve()
    digest, _ = _inputs(project)
    matches = [p for _, _, p in _candidates(bundle) if len(p["devices"]) == 1]
    if len({(p["team"], p["devices"][0]) for p in matches}) != 1:
        raise SigningError(
            "Expected exactly one Personal Team and one iPhone. Check the bundle ID in Xcode."
        )
    for p in sorted(matches, key=lambda v: v["expires"], reverse=True):
        cfg = {
            "bundle": bundle,
            "team": p["team"],
            "device": p["devices"][0],
            "uuid": p["uuid"],
            "expires": p["expires"],
            "digest": digest,
            "project": str(project),
            "enabled": True,
        }
        _validate(cfg)
        if _receipt(cfg):
            _save(folder, cfg)
            return _status(cfg, "enabled")
    raise SigningError("The Mac and iPhone profiles did not match. Deploy from Xcode first.")


def _status(cfg, action):
    return {
        "status": action,
        "enabled": cfg["enabled"],
        "verified_expiry": datetime.fromtimestamp(cfg["expires"], UTC).astimezone().isoformat(),
    }


def _renew(folder, cfg, force=False):
    if not cfg["enabled"]:
        return {"status": "disabled"}
    if not force and cfg["expires"] > time.time() + WINDOW:
        return _status(cfg, "not_due")
    print(
        "Checking the paired iPhone for signing. Keep it connected and unlocked.",
        file=sys.stderr,
        flush=True,
    )
    _installed(cfg)
    with tempfile.TemporaryDirectory(prefix="build-", dir=folder) as tmp:
        app, new = _build(cfg, folder, Path(tmp))
        if new["expires"] <= max(cfg["expires"], time.time()) or new["uuid"] == cfg["uuid"]:
            raise SigningError(
                "Apple did not issue a later profile. The installed app was left alone."
            )
        next_cfg = dict(cfg, expires=new["expires"], uuid=new["uuid"])
        _validate(next_cfg)
        # An interrupted install may already have succeeded. Never install a second time.
        if not _receipt(next_cfg):
            _device(cfg, "install", "app", app)
            if not _receipt(next_cfg):
                raise SigningError(
                    "Install returned but the newer profile is not confirmed on the phone."
                )
        _save(folder, next_cfg)
        return _status(next_cfg, "renewed")


def signing(root, action, *, bundle=None, project=None):
    folder = root / "DeviceSigning"
    if action != "enable" and not (folder / "settings.json").exists():
        return {"status": "disabled"}
    if sys.platform != "darwin":
        raise SigningError("Device signing needs macOS with Xcode.")
    _private(root, create=True)
    _private(folder, create=True)
    with (folder / "renew.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RenewalBusy("Another renewal is in progress.") from None
        _restore(folder)
        if action == "enable":
            return _enable(folder, bundle, project.expanduser() if project else Path.cwd() / "ios")
        cfg = json.loads((folder / "settings.json").read_text())
        _validate(cfg)
        if action == "disable":
            cfg["enabled"] = False
            _save(folder, cfg)
            return {"status": "disabled"}
        if action == "status":
            return _status(cfg, "enabled" if cfg["enabled"] else "disabled")
        if action not in ("renew", "if-due"):
            raise SigningError("Unknown signing action.")
        return _renew(folder, cfg, force=action == "renew")


def on_sync_start(root):
    """A signing failure never blocks an otherwise valid health upload."""
    try:
        status = signing(root, "if-due")
    except SigningError as exc:
        print(f"Signing check delayed. {exc}", file=sys.stderr)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        plistlib.InvalidFileException,
    ):
        print(
            "Could not verify local signing state. Run healthrelay signing status.", file=sys.stderr
        )
    else:
        if status["status"] == "renewed":
            print("Updated HealthRelay on the iPhone. Reopen the app to sync.", file=sys.stderr)
