"""Training load over time: fitness, fatigue and form, and weeks that rose too fast.

Rules (shown to the athlete and to assistants, nothing hidden):

* Load of one workout, with one of two bases the athlete chooses:
  - effort: the athlete's effort rating (1-10) x minutes (session RPE). Unrated workouts count 0.
  - heart rate: minutes in each heart-rate zone x the zone number (1-5), from the samples,
    spikes left out. Needs a maximum heart rate; workouts without heart rate count 0.
* Fitness is the 42-day exponentially weighted average of daily load, fatigue the 7-day one:
  each day moves it by (load - previous value) / 42 or / 7. The model starts 90 days before
  the period shown, at zero. Form is yesterday's fitness minus yesterday's fatigue.
* A week is marked as a sharp rise when its load is more than 30% above the average of the
  four weeks before it (and that average is not zero).

This is a description of the training done, not a prediction of performance or injury.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .records import cached
from .training import local_day
from .zones import ZONE_BOUNDS_PCT

FITNESS_DAYS = 42
FATIGUE_DAYS = 7
WARMUP_DAYS = 90
RISE_SHARE = 0.30
BASES = {"effort", "hr"}


def zone_minutes(histogram: dict, max_hr: int) -> list[float]:
    limits = [round(max_hr * pct / 100) for pct in ZONE_BOUNDS_PCT]
    minutes = [0.0] * 5
    for bpm, seconds in histogram.items():
        try:
            value = int(bpm)
        except ValueError:
            continue
        minutes[sum(1 for limit in limits if value >= limit)] += seconds / 60
    return minutes


def workout_loads(store, basis: str, since: date, until: date, zone=None) -> tuple[dict[str, float], list[dict]]:
    """Load per workout id and the workouts considered."""
    workouts = [w for w in store.summaries(since, until, counted_only=True) if since <= local_day(w["ts"], zone) <= until]
    loads: dict[str, float] = {}
    if basis == "effort":
        for w in workouts:
            rpe = (w.get("feel") or {}).get("rpe")
            seconds = (w.get("session") or {}).get("dur_s") or (w.get("session") or {}).get("elapsed_s")
            if rpe and isinstance(seconds, (int, float)) and seconds > 0:
                loads[w["id"]] = rpe * seconds / 60
    else:
        max_hr = store.setting("max_hr")
        if max_hr:
            histograms = {row["id"]: row["bests"].get("hr") for row in cached(store, [w["id"] for w in workouts])}
            for w in workouts:
                histogram = histograms.get(w["id"])
                if histogram:
                    loads[w["id"]] = sum((i + 1) * m for i, m in enumerate(zone_minutes(histogram, max_hr)))
    return loads, workouts


def training_load(store, months: int = 6, basis: str = "effort", today: date | None = None, zone=None) -> dict:
    if basis not in BASES:
        raise ValueError("basis must be 'effort' or 'hr'.")
    months = max(1, min(int(months), 24))
    today = today or datetime.now(zone).date()
    since = today - timedelta(days=round(months * 30.44))
    start = since - timedelta(days=WARMUP_DAYS)
    max_hr = store.setting("max_hr")
    loads, workouts = workout_loads(store, basis, start, today, zone)
    daily: dict[date, float] = {}
    for w in workouts:
        if w["id"] in loads:
            day = local_day(w["ts"], zone)
            daily[day] = daily.get(day, 0.0) + loads[w["id"]]
    fitness = fatigue = 0.0
    days = []
    for offset in range((today - start).days + 1):
        day = start + timedelta(days=offset)
        form = fitness - fatigue
        load = daily.get(day, 0.0)
        fitness += (load - fitness) / FITNESS_DAYS
        fatigue += (load - fatigue) / FATIGUE_DAYS
        if day >= since:
            days.append({"date": day.isoformat(), "load": round(load), "fitness": round(fitness, 1),
                         "fatigue": round(fatigue, 1), "form": round(form, 1)})
    # Monday-to-Sunday weeks, each compared with the four before it.
    monday = today - timedelta(days=today.weekday())
    week_starts = [monday - timedelta(weeks=i) for i in range((monday - start).days // 7, -1, -1)]
    totals = {week: sum(load for day, load in daily.items() if week <= day < week + timedelta(days=7)) for week in week_starts}
    weeks = []
    for index, week in enumerate(week_starts):
        if week < since - timedelta(days=6):
            continue
        before = [totals[w] for w in week_starts[max(0, index - 4):index]]
        average = sum(before) / len(before) if len(before) == 4 else None
        change = round((totals[week] / average - 1) * 100) if average else None
        weeks.append({"week_start": week.isoformat(), "load": round(totals[week]),
                      "previous_4_weeks_avg": round(average) if average is not None else None,
                      "change_pct": change, "sharp_rise": change is not None and change > RISE_SHARE * 100,
                      "in_progress": week == monday})
    shown = [w for w in workouts if local_day(w["ts"], zone) >= since]
    result: dict[str, Any] = {
        "basis": basis, "since": since.isoformat(), "max_hr": max_hr, "days": days, "weeks": weeks,
        "current": days[-1] if days else None,
        "coverage": {"workouts": len(shown), "with_load": sum(1 for w in shown if w["id"] in loads)},
        "rule": ("Load: " + ("effort rating (1-10) x minutes; unrated workouts count 0. " if basis == "effort" else
                             "minutes in each heart-rate zone x zone number (1-5); workouts without heart rate count 0. ")
                 + "Fitness: 42-day weighted average of daily load; fatigue: 7-day; form: yesterday's fitness minus fatigue. "
                 "A sharp rise is a week more than 30% above the average of the 4 weeks before. "
                 "A description of training done, not a prediction.")}
    if basis == "hr" and not max_hr:
        result["problem"] = "no_max_hr"
    return result
