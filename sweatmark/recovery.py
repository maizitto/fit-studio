"""Sleep, resting heart rate and HRV per day, as imported from an Apple Health export.

Simple, visible numbers only: daily values, weekly means (Monday to Sunday) and the mean of
the last 7 days next to the 28 days before them. Nothing here is a readiness score: the
values are compared with the athlete's own earlier values, never with population norms.
HRV is SDNN as Apple Health records it, not RMSSD, so it cannot be compared with apps that
report RMSSD.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .applehealth import DAILY_RULE

KEYS = ("sleep_min", "resting_hr", "hrv_sdnn_ms")
MAX_DAYS = 366


def _mean(rows: list[dict], key: str) -> float | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    return round(sum(values) / len(values), 1) if values else None


def _means(rows: list[dict]) -> dict:
    return {key: _mean(rows, key) for key in KEYS} | {"days_with_data": len(rows)}


def recovery(store, days: int = 56, today: date | None = None, zone=None) -> dict:
    today = today or datetime.now(zone).date()
    days = max(7, min(int(days), MAX_DAYS))
    since = today - timedelta(days=days - 1)
    rows = store.daily_health(min(since, today - timedelta(days=34)), today)
    shown = [row for row in rows if row["day"] >= since.isoformat()]
    last_7 = [row for row in rows if row["day"] > (today - timedelta(days=7)).isoformat()]
    baseline = [row for row in rows if (today - timedelta(days=35)).isoformat() < row["day"] <= (today - timedelta(days=7)).isoformat()]
    monday = today - timedelta(days=today.weekday())
    weeks = []
    start = monday - timedelta(weeks=(days - 1) // 7)
    while start <= monday:
        end = start + timedelta(days=6)
        week = [row for row in shown if start.isoformat() <= row["day"] <= end.isoformat()]
        weeks.append({"week_start": start.isoformat(), **_means(week)})
        start += timedelta(weeks=1)
    latest = store.daily_health()
    return {"since": since.isoformat(), "until": today.isoformat(), "days": shown, "weeks": weeks,
            "last_7_days": _means(last_7), "previous_28_days": _means(baseline),
            "latest_day": latest[-1]["day"] if latest else None,
            "rule": DAILY_RULE + " Weeks run Monday to Sunday; the last 7 days are compared with the 28 days before them.",
            "note": None if latest else "No daily values yet: import an Apple Health export (export.zip) to add sleep, resting heart rate and HRV."}
