"""Calendar-aware summaries. Source labels never leave the local CLI."""

import re
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .store import UNITS

DAY = timedelta(days=1)
PULSE = {"heart_rate", "resting_heart_rate", "hrv"}


def _date(epoch, zone):
    return datetime.fromtimestamp(epoch, zone).date()


def _stamp(epoch, zone):
    return datetime.fromtimestamp(epoch, zone).isoformat(timespec="seconds")


def _window(days, end, zone):
    if type(days) is not int or not 1 <= days <= 31:
        raise ValueError("Choose between 1 and 31 days.")
    try:
        last = date.fromisoformat(end) if end else datetime.now(zone).date()
        if not 1900 <= last.year <= 2200 or (end and last.isoformat() != end):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Use an end date like 2026-05-12.") from None
    return last - (days - 1) * DAY, last


def _nights(events, zone):
    """Sweep interval boundaries. Count concurrent asleep stages just once."""
    changes = defaultdict(Counter)
    for start, end, stage in events:
        if stage != "in_bed":
            changes[start][stage] += 1
            changes[end][stage] -= 1
    current = Counter()
    main = {}
    previous = asleep_until = None
    stages = Counter()
    awake = pending_awake = 0

    def finish():
        if not stages:
            return
        day = _date(asleep_until, zone)
        seconds = stages.total()
        if day not in main or seconds > main[day]["seconds_asleep"]:
            main[day] = {
                "value": round(seconds / 60, 4),
                "seconds_asleep": seconds,
                "recorded_awake_minutes": round(awake / 60, 2),
                "stage_minutes": {k: round(v / 60, 2) for k, v in sorted(stages.items())},
            }

    for boundary in sorted(changes):
        if previous is not None:
            length = boundary - previous
            sleeping = {k for k, count in current.items() if count and k != "awake"}
            if sleeping:
                if asleep_until is not None and previous - asleep_until > 90 * 60:
                    finish()
                    stages = Counter()
                    awake = pending_awake = 0
                known = sleeping - {"asleep"}
                stage = next(iter(known)) if len(known) == 1 else "mixed" if known else "asleep"
                stages[stage] += length
                awake += pending_awake
                pending_awake = 0
                asleep_until = boundary
            elif current["awake"] and asleep_until is not None:
                pending_awake += length
        current.update(changes[boundary])
        previous = boundary
    finish()
    return main


def _series(rows, metric, zone):
    if metric == "sleep":
        return _nights(rows, zone)
    grouped = defaultdict(list)
    for start, _, value in rows:
        day = date.fromisoformat(start) if isinstance(start, str) else _date(start, zone)
        grouped[day].append(value)
    result = {}
    for day, values in grouped.items():
        if metric in PULSE:
            amount = statistics.fmean(values)
        else:
            amount = sum(values) / (60 if metric == "workout" else 1)
        result[day] = {"value": round(amount, 4), "samples": len(values)}
    return result


def _summary(values, days):
    return {
        "recorded_days": len(values),
        "missing_days": days - len(values),
        "mean": round(statistics.fmean(values), 2) if values else None,
        "median": round(statistics.median(values), 2) if values else None,
    }


class Health:
    def __init__(self, db, dataset: str, zone: ZoneInfo):
        self.db, self.dataset, self.zone = db, dataset, zone
        imported, generated, lower, metrics = db.execute("SELECT * FROM snapshot").fetchone()
        self.meta = {
            "dataset": dataset,
            "timezone": str(zone),
            "imported_at": _stamp(imported, zone),
            "selected_metrics": metrics.split(","),
        }
        if generated is not None:
            self.meta.update(
                phone_from=_stamp(lower, zone), phone_generated_at=_stamp(generated, zone)
            )

    def status(self, show_names=False):
        groups = self.db.execute(
            """SELECT metric,source,n,first,last,label,first_day,last_day FROM coverage
            JOIN sources ON source=id ORDER BY metric,n DESC,source"""
        )
        items = []
        for metric, source, count, start, end, label, first_day, last_day in groups:
            row = {
                "metric": metric,
                "source": source,
                "samples": count,
                "first": _stamp(start, self.zone),
                "latest": _stamp(end, self.zone),
            }
            if first_day:
                row.update(first_phone_day=first_day, last_phone_day=last_day)
            if show_names:
                row["name"] = label
            items.append(row)
        return {
            **self.meta,
            "coverage": items,
            "note": "Source IDs represent separate source labels. Never add devices together. "
            "Missing data may mean no samples or limited access.",
        }

    def _check(self, metric, source):
        if metric not in UNITS:
            raise ValueError("Unsupported metric.")
        if source and (
            not re.fullmatch("S[0-9a-f]{12}", source)
            or not self.db.execute(
                "SELECT 1 FROM coverage WHERE source=? AND metric=?", (source, metric)
            ).fetchone()
        ):
            raise ValueError("Choose a source ID listed for this metric in health_status.")

    def _query(self, metric, source, first, last, *, workouts=False, limit=0):
        self._check(metric, source)
        pad = 2 * DAY if metric == "sleep" else timedelta()
        lo = datetime.combine(first - pad, time.min, self.zone).timestamp()
        hi = datetime.combine(last + DAY + pad, time.min, self.zone).timestamp()
        sql = (
            "SELECT source,start,end,value,duration FROM samples "
            "WHERE metric=? AND start>=? AND start<?"
        )
        args = [metric, lo, hi]
        if self.dataset == "phone" and metric in {"steps", "active_energy"}:
            sql = (
                "SELECT source,phone_day,end,value,duration FROM samples "
                "WHERE metric=? AND phone_day BETWEEN ? AND ?"
            )
            args = [metric, first.isoformat(), last.isoformat()]
        if source:
            sql += " AND source=?"
            args.append(source)
        if workouts:
            sql += " ORDER BY start DESC, end DESC, source LIMIT ?"
            args.append(limit)
        return self.db.execute(sql, args)

    def report(self, metric, days=7, end=None, source=None, *, compare=False):
        first, last = _window(days, end, self.zone)
        lo = first - days * DAY if compare else first
        grouped = defaultdict(list)
        for key, start, stop, value, duration in self._query(metric, source, lo, last):
            grouped[key].append((start, stop, duration if metric == "workout" else value))

        result = {
            **self.meta,
            "metric": metric,
            "unit": UNITS[metric],
            "from": first.isoformat(),
            "through": last.isoformat(),
            "sources": [],
        }
        if compare:
            result.update(previous_from=lo.isoformat(), previous_through=(first - DAY).isoformat())
        if metric == "sleep":
            result["method"] = (
                "Longest sleep per wake date, joining gaps up to 90 minutes. "
                "Overlapping sleep is counted once. Only recorded awake time inside sleep is shown."
            )
        elif self.dataset == "phone" and metric in {"steps", "active_energy"}:
            result["method"] = "HealthKit daily totals retain the phone's calendar date."
        elif metric in PULSE:
            result["method"] = "Daily sample mean. Each recorded day has equal weight."
        else:
            result["method"] = "Daily total by start date. Do not sum overlapping sources."
        result["coverage_note"] = (
            "Missing days are excluded. The first and last day may be partial. "
            "A source is identified by its recorded label."
        )
        for key in sorted(grouped):
            series = _series(grouped[key], metric, self.zone)
            current = sorted(d for d in series if first <= d <= last)
            prior = sorted(d for d in series if lo <= d < first)
            if not current and not prior:
                continue
            summary = _summary([series[d]["value"] for d in current], days)
            row = {"source": key, "current": summary}
            if compare:
                previous = _summary([series[d]["value"] for d in prior], days)
                row.update(previous=previous, mean_change=None)
                if current and prior:
                    row["mean_change"] = round(
                        statistics.fmean(series[d]["value"] for d in current)
                        - statistics.fmean(series[d]["value"] for d in prior),
                        2,
                    )
            else:
                row["daily"] = [{"date": d.isoformat(), **series[d]} for d in current]
            result["sources"].append(row)
        if not result["sources"]:
            result["coverage_note"] = (
                "No matching records. Check health_status for dates and sources."
            )
        return result

    def workouts(self, days=7, end=None, source=None, limit=10):
        first, last = _window(days, end, self.zone)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Choose a workout limit from 1 to 50.")
        rows = self._query("workout", source, first, last, workouts=True, limit=limit + 1)
        items = [
            {
                "source": key,
                "start": _stamp(start, self.zone),
                "end": _stamp(stop, self.zone),
                "activity": activity,
                "minutes": round(duration / 60, 2),
            }
            for key, start, stop, activity, duration in rows
        ]
        return {
            **self.meta,
            "from": first.isoformat(),
            "through": last.isoformat(),
            "workouts": items[:limit],
            "more_available": len(items) > limit,
        }
