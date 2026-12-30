"""Fictional data. Keep demos in their own snapshot."""

from datetime import datetime, time, timedelta


def samples(zone):
    today = datetime.now(zone).date()

    def row(metric, start, end, value, source="Demo Watch"):
        return {
            "metric": metric,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "value": value,
            "source": source,
        }

    for i in range(28):
        day = today - timedelta(days=27 - i)
        wake = datetime.combine(day, time(7), zone)
        start = wake - timedelta(minutes=390 + (30 if i >= 14 else 0) + 5 * (i % 4))
        split = start + timedelta(minutes=90)
        yield row("sleep", start, split, "deep")
        yield row("sleep", split, split + timedelta(minutes=10), "awake")
        yield row("sleep", split + timedelta(minutes=10), wake - timedelta(minutes=60), "core")
        yield row("sleep", wake - timedelta(minutes=60), wake, "rem")
        noon = wake + timedelta(hours=5)
        for metric, value in (
            ("steps", 4300 + i * 93),
            ("heart_rate", 75 + i % 7),
            ("hrv", 40 + i % 5),
            ("active_energy", 215 + i * 4),
            ("resting_heart_rate", 60 + i % 3),
        ):
            yield row(metric, noon, noon, value)
        yield row("steps", noon, noon, 2300 + i * 44, "Demo Phone")
        if i % 3 == 0:
            yield row("workout", noon, noon + timedelta(minutes=25), "Walking")
