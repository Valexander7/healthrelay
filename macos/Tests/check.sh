#!/bin/bash
# Build the Mac app and exercise the bundled bridge with an empty, private home.
set -euo pipefail
cd "$(dirname "$0")/../.."
.venv/bin/python -I - <<'PY'
import json
import os
import platform
import plistlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory(prefix="HealthRelay Mac ") as tmp:
    root = Path(tmp)
    target = platform.machine() + "-apple-macos13.0"
    executable = root / "status-tests"
    subprocess.run([
        "/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-target", target,
        "macos/Status.swift", "macos/Tests/StatusTests.swift", "-o", executable,
    ], check=True)
    subprocess.run([executable], check=True)
    app = root / "HealthRelay.app"
    subprocess.run(["/bin/bash", "macos/build.sh", app], check=True)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["LSUIElement"] and info["CFBundleIdentifier"] == "org.healthrelay.macos"
    assert os.access(app / "Contents/MacOS" / info["CFBundleExecutable"], os.X_OK)
    resources = app / "Contents/Resources"
    assert {x.name for x in (resources / "healthrelay").iterdir()} == {
        "__init__.py", "signing.py", "locations.py"
    }
    home = root / "empty home"
    home.mkdir(mode=0o700)
    bridge = [(resources / "python-path").read_text(), "-I", "-B", "-S", resources / "check.py"]
    for action in ("check", "status", "renew", "receive"):
        result = subprocess.run([*bridge, action], capture_output=True, env={**os.environ, "HOME": str(home)})
        if action in ("check", "status"):
            assert result.returncode == 0 and json.loads(result.stdout) == {"status": "disabled"}
        else:
            assert result.returncode == 2 and not result.stdout
    assert not list(home.iterdir())
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    print("Mac app signature and bundled bridge passed without an account or a phone.")
PY
