"""Read the supported top-level records of an Apple Health export, without extraction."""

import math
import stat
import zipfile
import zlib
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from xml.parsers import expat

_MAX_XML = 16 * 1024**3
_CHUNK = 128 * 1024
_HEART_UNITS = {"count/min": 1, "bpm": 1, "count/s": 60}
_QUANTITIES = {
    "HKQuantityTypeIdentifierStepCount": ("steps", {"count": 1}),
    "HKQuantityTypeIdentifierActiveEnergyBurned": (
        "active_energy",
        {"kcal": 1, "Cal": 1, "cal": 0.001, "kJ": 1 / 4.184, "J": 1 / 4184},
    ),
    "HKQuantityTypeIdentifierHeartRate": ("heart_rate", _HEART_UNITS),
    "HKQuantityTypeIdentifierRestingHeartRate": ("resting_heart_rate", _HEART_UNITS),
    "HKQuantityTypeIdentifierHeartRateVariabilitySDNN": ("hrv", {"ms": 1, "s": 1000}),
}
_STAGES = {
    "Asleep": "asleep",
    "AsleepUnspecified": "asleep",
    "AsleepCore": "core",
    "AsleepDeep": "deep",
    "AsleepREM": "rem",
    "Awake": "awake",
    "InBed": "in_bed",
}


def _number(raw: str, unit: str, factors: dict[str, float]) -> float:
    if unit not in factors:
        raise ValueError("Unsupported measurement unit in Apple Health export.")
    try:
        value = float(raw) * factors[unit]
    except (ValueError, OverflowError):
        raise ValueError("Invalid measurement in Apple Health export.") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid measurement in Apple Health export.")
    return value


def _sample(tag: str, attrs: dict[str, str]) -> dict | None:
    kind = attrs["type"] if tag == "Record" else None
    if tag == "Workout":
        activity = attrs["workoutActivityType"].removeprefix("HKWorkoutActivityType")
        if not activity.strip():
            raise ValueError("Missing workout activity.")
        row = {"metric": "workout", "value": activity}
        if "duration" in attrs:
            row["duration_seconds"] = _number(
                attrs["duration"], attrs["durationUnit"], {"s": 1, "min": 60, "hr": 3600}
            )
    elif kind == "HKCategoryTypeIdentifierSleepAnalysis":
        stage = attrs["value"].removeprefix("HKCategoryValueSleepAnalysis")
        if stage not in _STAGES:
            raise ValueError("Unknown Apple Health sleep stage.")
        row = {"metric": "sleep", "value": _STAGES[stage]}
    elif kind in _QUANTITIES:
        metric, factors = _QUANTITIES[kind]
        row = {"metric": metric, "value": _number(attrs["value"], attrs["unit"], factors)}
    else:
        return None

    try:
        start = datetime.fromisoformat(attrs["startDate"])
        end = datetime.fromisoformat(attrs["endDate"])
    except ValueError:
        raise ValueError("Invalid Apple Health sample date.") from None
    if start.tzinfo is None or end.tzinfo is None or end < start:
        raise ValueError("Invalid or missing time zone or sample interval.")
    source = attrs["sourceName"].strip()
    if not source:
        raise ValueError("Missing Apple Health sample source.")
    row.update(start=start.isoformat(), end=end.isoformat(), source=source)
    return row


def _reject_entity(*_args):
    raise ValueError("XML entities and external references are not supported.")


def _doctype(name, system_id, public_id, _internal):
    # Apple includes an inline DTD with element and attribute declarations.
    if name != "HealthData" or system_id is not None or public_id is not None:
        raise ValueError("Unsupported Apple Health document type.")


def _parse(stream: BinaryIO) -> Iterator[dict]:
    pending = []
    depth = total = 0
    found_root = found_sample = False

    def start(tag, attrs):
        nonlocal depth, found_root
        depth += 1
        if depth == 1:
            if tag != "HealthData":
                raise ValueError("Expected an Apple Health export.")
            found_root = True
        elif depth > 64:
            raise ValueError("Excessive XML nesting.")
        elif depth == 2 and tag in ("Record", "Workout"):
            # Records inside correlations duplicate standalone samples.
            row = _sample(tag, attrs)
            if row is not None:
                pending.append(row)

    def end(_tag):
        nonlocal depth
        depth -= 1

    parser = expat.ParserCreate(intern=None)
    parser.specified_attributes = True
    parser.StartDoctypeDeclHandler = _doctype
    parser.EntityDeclHandler = _reject_entity
    parser.ExternalEntityRefHandler = _reject_entity
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    while True:
        chunk = stream.read(_CHUNK)
        total += len(chunk)
        if total > _MAX_XML:
            raise ValueError("Apple Health XML is too large.")
        parser.Parse(chunk, not chunk)
        if (not found_root and total > 1024**2) or total - parser.CurrentByteIndex > 4 * 1024**2:
            raise ValueError("Oversized XML declaration or token.")
        if pending:
            found_sample = True
            yield from pending
            pending.clear()
        if not chunk:
            break
    if not found_sample:
        raise ValueError("No supported samples found in Apple Health export.")


def _member(archive: zipfile.ZipFile) -> zipfile.ZipInfo:
    candidates = []
    for item in archive.infolist():
        path = PurePosixPath(item.filename)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in item.filename
            or stat.S_ISLNK(item.external_attr >> 16)
        ):
            raise ValueError("Unsafe entry in Apple Health archive.")
        name = path.name.lower()
        if (
            name.endswith(".xml")
            and not name.endswith("_cda.xml")
            and not name.startswith("._")
            and "__MACOSX" not in path.parts
        ):
            candidates.append(item)
    # The main file may be localized. Never use the clinical CDA document.
    preferred = [i for i in candidates if PurePosixPath(i.filename).name.lower() == "export.xml"]
    matches = preferred or candidates
    if len(matches) != 1:
        raise ValueError("Expected one Apple Health export XML file in the ZIP.")
    item = matches[0]
    if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError("Unsupported compression or encrypted Apple Health archive.")
    if item.file_size > _MAX_XML or item.file_size > 250 * item.compress_size:
        raise ValueError("Excessive size or compression ratio in Apple Health archive.")
    return item


def iter_export(path: Path) -> Iterator[dict]:
    """Consume fully inside one transaction. Errors may follow valid rows."""
    try:
        with Path(path).open("rb") as file:
            if zipfile.is_zipfile(file):
                with zipfile.ZipFile(file) as archive, archive.open(_member(archive)) as xml:
                    yield from _parse(xml)
            else:
                file.seek(0)
                yield from _parse(file)
    except (
        LookupError,
        UnicodeError,
        expat.ExpatError,
        zipfile.BadZipFile,
        EOFError,
        NotImplementedError,
        zlib.error,
    ):
        raise ValueError("Malformed or incomplete Apple Health export.") from None
