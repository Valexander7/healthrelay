"""One immutable SQLite snapshot per input. Only the CLI and receiver create snapshots."""

import hashlib
import math
import os
import sqlite3
import stat
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterable
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

UNITS = {
    "sleep": "minutes asleep",
    "steps": "steps",
    "active_energy": "kcal",
    "workout": "workout minutes",
    "heart_rate": "bpm",
    "resting_heart_rate": "bpm",
    "hrv": "ms",
}
STAGES = {"core", "deep", "rem", "asleep", "awake", "in_bed"}
DATASETS = ("archive", "phone", "demo")
_FIELDS = {"metric", "start", "end", "source", "value"}
_SCHEMA = """
PRAGMA temp_store=MEMORY;
CREATE TABLE sources(id TEXT PRIMARY KEY, label TEXT UNIQUE NOT NULL);
CREATE TABLE samples(
    metric TEXT, start INTEGER, end INTEGER, source TEXT,
    value BLOB, duration REAL, phone_day TEXT,
    PRIMARY KEY(metric, start, end, source, value, duration)
) WITHOUT ROWID;
CREATE TABLE snapshot(imported INTEGER, generated INTEGER, range_start INTEGER, selected TEXT);
"""


def default_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "HealthRelay"
    return Path.home() / ".local" / "share" / "healthrelay"


def db_file(root: Path, dataset: str) -> Path:
    if dataset not in DATASETS:
        raise ValueError("Unknown dataset.")
    return root / (dataset + ".sqlite3")


def _private(root: Path, *, create: bool = False):
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError("Choose a private directory owned by your account (mode 0700).")


@contextmanager
def reader(root: Path, dataset: str):
    path = db_file(root, dataset)
    if not path.exists():
        raise ValueError(f"No {dataset} snapshot yet. Load data with the local CLI first.")
    _private(root)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise ValueError("Expected a private snapshot file (mode 0600).")
    # Files are atomically replaced, never modified. An open reader keeps its old view.
    uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        yield db


def _timestamp(raw) -> int:
    if not isinstance(raw, str) or len(raw) > 40:
        raise ValueError("Expected an ISO timestamp with a time zone.")
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None or not 1900 <= dt.year <= 2200:
            raise ValueError
        return int(dt.timestamp())
    except ValueError:
        raise ValueError("Expected a valid timestamp with a time zone.") from None


def _text(raw, limit=256) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > limit:
        raise ValueError("Missing or invalid source or activity name.")
    if any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in raw):
        raise ValueError("Unexpected characters in sample label.")
    return raw.strip()


def _number(value) -> float:
    if type(value) not in (float, int) or not 0 <= value <= 1e12 or not math.isfinite(value):
        raise ValueError("Expected a finite, nonnegative measurement.")
    return float(value)


def _rows(records, selected, sources, lower, upper):
    for item in records:
        if not isinstance(item, dict) or not _FIELDS <= item.keys():
            raise ValueError("Incomplete sample.")
        metric, value = item["metric"], item["value"]
        if not isinstance(metric, str) or metric not in selected:
            raise ValueError("Unexpected metric.")
        if item.keys() - _FIELDS - ({"duration_seconds"} if metric == "workout" else set()):
            raise ValueError("Unexpected sample fields.")
        start, end = _timestamp(item["start"]), _timestamp(item["end"])
        if end < start or (lower is not None and (start < lower or end > upper)):
            raise ValueError("Sample outside the declared time window.")
        duration = end - start
        if metric == "sleep":
            if not isinstance(value, str) or value not in STAGES:
                raise ValueError("Unexpected sleep stage.")
            if not duration:
                continue
        elif metric == "workout":
            value = _text(value, 128)
            duration = _number(item.get("duration_seconds", duration))
        else:
            value = _number(value)
        label = _text(item["source"])
        if label not in sources:
            # A stable, non-secret alias keeps personal device names out of tool output.
            sources[label] = "S" + hashlib.sha256(label.encode()).hexdigest()[:12]
        phone_day = None
        if lower is not None and metric in {"steps", "active_energy"}:
            # The phone has already grouped these measurements into local calendar days.
            phone_day = datetime.fromisoformat(item["start"]).date().isoformat()
        yield metric, start, end, sources[label], value, duration, phone_day


def save(
    root: Path, dataset: str, records: Iterable[dict], *, selected=None, lower=None, generated=None
) -> int:
    """Stream and validate the entire input before changing any visible data."""
    path = db_file(root, dataset)
    _private(root, create=True)
    metrics = set(UNITS if selected is None else selected)
    if not metrics or metrics - UNITS.keys():
        raise ValueError("Choose at least one supported metric.")
    sources = {}
    with tempfile.TemporaryDirectory(dir=root, prefix=f".loading-{dataset}-") as scratch:
        pending = Path(scratch) / "new.sqlite3"
        pending.touch(mode=0o600)
        with closing(sqlite3.connect(pending)) as db, db:
            db.executescript(_SCHEMA)
            db.executemany(
                "INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?,?)",
                _rows(records, metrics, sources, lower, generated),
            )
            count = db.total_changes
            if not count:
                raise ValueError("No usable records. Previous snapshot kept.")
            db.execute("""CREATE TABLE coverage AS
                           SELECT metric,source,count(*) AS n,min(start) AS first,max(end) AS last,
                                  min(phone_day) AS first_day,max(phone_day) AS last_day
                           FROM samples GROUP BY metric,source""")
            db.executemany("INSERT INTO sources(label,id) VALUES (?,?)", sources.items())
            db.execute(
                "INSERT INTO snapshot VALUES (?,?,?,?)",
                (int(time.time()), generated, lower, ",".join(sorted(metrics))),
            )
        # Serialize final swaps for simultaneous receiver connections, including two processes.
        import fcntl

        with (root / ".writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if generated is not None and path.exists():
                with reader(root, dataset) as prior:
                    last = prior.execute("SELECT generated FROM snapshot").fetchone()[0]
                    if last is not None and generated < last:
                        raise ValueError("An older phone snapshot cannot replace a newer one.")
            os.replace(pending, path)
    return count


def forget(root: Path, dataset: str):
    """A pending import may be active or abandoned. Do not silently leave a second copy."""
    import fcntl

    path = db_file(root, dataset)
    _private(root)
    with (root / ".writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if any(root.glob(f".loading-{dataset}-*")):
            raise ValueError(
                "Unfinished import detected. Stop writers, check the store for partial "
                "copies in .loading- folders and remove them before retrying."
            )
        with reader(root, dataset):
            path.unlink()


def accept_phone(root: Path, payload: dict) -> int:
    if (
        not isinstance(payload, dict)
        or set(payload) != {"version", "generated_at", "from", "metrics", "records"}
        or type(payload["version"]) is not int
        or payload["version"] != 1
    ):
        raise ValueError("Unsupported snapshot format.")
    metrics, records = payload["metrics"], payload["records"]
    if (
        not isinstance(metrics, list)
        or not all(isinstance(m, str) for m in metrics)
        or len(set(metrics)) != len(metrics)
        or not isinstance(records, list)
        or len(records) > 100_000
    ):
        raise ValueError("Invalid selection or sample count.")
    lower, upper = _timestamp(payload["from"]), _timestamp(payload["generated_at"])
    if not 0 < upper - lower <= 32 * 86400 or upper > time.time() + 300:
        raise ValueError("Unexpected snapshot time window.")
    return save(root, "phone", records, selected=metrics, lower=lower, generated=upper)
