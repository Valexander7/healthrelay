"""Fabricated samples only. No exports are needed for these tests."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from healthrelay import apple

_COMMON = (
    'sourceName="Watch &amp; Phone" sourceVersion="1" device="private" '
    'startDate="2026-02-01 12:00:00 +0530" endDate="2026-02-01 12:15:00 +0530"'
)
_STEP = f'<Record type="HKQuantityTypeIdentifierStepCount" {_COMMON} unit="count" value="123"/>'
_DOCUMENT = f"<HealthData>{_STEP}</HealthData>"


class AppleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "export.xml"

    def parse(self, text):
        self.path.write_text(text, encoding="utf-8")
        return list(apple.iter_export(self.path))

    def archive(self, files):
        path = self.path.with_suffix(".zip")
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return list(apple.iter_export(path))

    def test_dtd_dates_privacy_and_nested_duplicates(self):
        document = f"""<?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE HealthData [
            <!ELEMENT HealthData (Record*)>
            <!ATTLIST HealthData locale CDATA #IMPLIED>
            <!ELEMENT Record EMPTY>
            <!ATTLIST Record sourceName CDATA #REQUIRED>
        ]>
        <HealthData locale="en_US">
            <Me HKCharacteristicTypeIdentifierDateOfBirth="private"/>
            <Record type="HKQuantityTypeIdentifierBodyMass" value="private"/>
            <Correlation>{_STEP}</Correlation>
            {_STEP}
        </HealthData>"""
        self.assertEqual(
            self.parse(document),
            [
                {
                    "metric": "steps",
                    "value": 123,
                    "source": "Watch & Phone",
                    "start": "2026-02-01T12:00:00+05:30",
                    "end": "2026-02-01T12:15:00+05:30",
                }
            ],
        )

    def test_quantities_and_units(self):
        cases = [
            ("ActiveEnergyBurned", "kJ", 41.84, "active_energy", 10),
            ("ActiveEnergyBurned", "kcal", 24.5, "active_energy", 24.5),
            ("HeartRate", "count/min", 96, "heart_rate", 96),
            ("RestingHeartRate", "count/s", 1.1, "resting_heart_rate", 66),
            ("HeartRateVariabilitySDNN", "ms", 32, "hrv", 32),
            ("HeartRateVariabilitySDNN", "s", 0.032, "hrv", 32),
        ]
        for kind, unit, raw, metric, value in cases:
            with self.subTest(kind=kind, unit=unit):
                document = f"""<HealthData>
                    <Record type="HKQuantityTypeIdentifier{kind}" {_COMMON} unit="{unit}" value="{raw}">
                        <MetadataEntry key="private" value="private"/>
                    </Record>
                </HealthData>"""
                (row,) = self.parse(document)
                self.assertEqual(row["metric"], metric)
                self.assertAlmostEqual(row["value"], value)
                self.assertNotIn("private", str(row))

    def test_stages_and_workout(self):
        stages = [
            "InBed",
            "Awake",
            "Asleep",
            "AsleepUnspecified",
            "AsleepREM",
            "AsleepCore",
            "AsleepDeep",
        ]
        samples = "".join(
            f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" {_COMMON} value="HKCategoryValueSleepAnalysis{s}"/>'
            for s in stages
        )
        workout = f'<Workout workoutActivityType="HKWorkoutActivityTypeRunning" {_COMMON} duration="12.5" durationUnit="min"/>'
        rows = self.parse(f"<HealthData>{samples}{workout}</HealthData>")
        self.assertEqual(
            [row["value"] for row in rows],
            ["in_bed", "awake", "asleep", "asleep", "rem", "core", "deep", "Running"],
        )
        self.assertEqual(rows[-1]["duration_seconds"], 750)

    def test_localized_zip_and_cda_exclusion(self):
        for name in ("export.xml", "輸出.xml"):
            rows = self.archive(
                {
                    f"apple_health_export/{name}": _DOCUMENT,
                    "apple_health_export/export_cda.xml": "ignored",
                    "__MACOSX/._export.xml": "ignored",
                    "apple_health_export/workout-routes/sample.gpx": "ignored",
                }
            )
            self.assertEqual(rows, self.parse(_DOCUMENT))
        self.assertFalse((self.path.parent / "apple_health_export").exists())

    def test_unsafe_or_ambiguous_archive(self):
        for files in [
            {"../export.xml": _DOCUMENT},
            {"export.xml": _DOCUMENT, "other/export.xml": _DOCUMENT},
            {"export_cda.xml": _DOCUMENT},
            {"export.xml": _DOCUMENT + " " * 1024**2},
        ]:
            with self.assertRaises(ValueError):
                self.archive(files)

    def test_invalid_xml_and_empty_exports(self):
        for xml in [
            "<HealthData/>",
            _DOCUMENT.replace("HealthData", "ClinicalDocument"),
            _DOCUMENT.replace("StepCount", "BodyMass"),
            _DOCUMENT.replace('unit="count"', 'unit="km"'),
            _DOCUMENT.replace('value="123"', 'value="nan"'),
            _DOCUMENT.replace('value="123"', 'value="private"'),
            _DOCUMENT.replace(" +0530", ""),
            _DOCUMENT.replace("12:15", "11:15"),
            _DOCUMENT.replace("sourceName", "absent"),
            '<!DOCTYPE HealthData SYSTEM "external.dtd">' + _DOCUMENT,
            '<!DOCTYPE HealthData [<!ENTITY test "fake">]>' + _DOCUMENT,
            _DOCUMENT[:-1],
        ]:
            with self.assertRaises(ValueError) as error:
                self.parse(xml)
            self.assertNotIn("private", str(error.exception))

    def test_streams_before_eof_but_rejects_incomplete_tail(self):
        self.path.write_text("<HealthData>" + _STEP * 10, encoding="utf-8")
        with patch.object(apple, "_CHUNK", 31):
            rows = apple.iter_export(self.path)
            self.assertEqual(next(rows)["metric"], "steps")
            with self.assertRaises(ValueError):
                list(rows)
