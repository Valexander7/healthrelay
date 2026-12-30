"""Private paths shared by the reader and the independent signing helper."""

import os
import stat
import sys
from pathlib import Path


def default_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "HealthRelay"
    return Path.home() / ".local" / "share" / "healthrelay"


def _private(root: Path, *, create: bool = False):
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError("Choose a private directory owned by your account (mode 0700).")
