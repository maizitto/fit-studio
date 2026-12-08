"""Plan versus what was actually done, and weekly totals.

Simple, visible rules only; nothing here is a physiological model:

* A planned session is matched to a workout of the same sport on the same local day.
  Each workout answers at most one planned session.
* "done" when its duration is within ±25% of the planned minutes, "different" when it
  is outside that range, "missed" when the day has passed without a matching workout,
  "upcoming" for today and later. Workouts inside the plan's dates that match nothing
  are listed as unplanned.
* A matched session with steps also compares its work steps with the reps the watch
  recorded, one by one (see repcompare.py).
* Weekly totals are sums over Monday-to-Sunday weeks in the computer's local time.
* Effort load is the athlete's own effort rating (1-10) times the minutes (session RPE),
  summed only over the workouts that have a rating.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .context import TrainingContext
from .repcompare import compare
from .store import LibraryStore

DURATION_TOLERANCE = 0.25
MAX_WEEKS = 52

# Planned sport names → workout sport names that count for them.
SPORT_ALIASES = {
    "running": {"running", "trail_running", "treadmill_running"},
    "cycling": {"cycling", "indoor_cycling", "mountain_biking", "road_biking"},
    "swimming": {"swimming", "open_water_swimming", "pool_swimming"},
    "walking": {"walking", "hiking"},
    "strength": {"strength", "strength_training", "training", "functional_strength_training"},
    "other": {"other", "unknown"},
}


def local_day(timestamp: str, zone: tzinfo | None = None) -> date:
    moment = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return moment.astimezone(zone).date()


def sport_matches(planned: str, actual: str | None) -> bool:
    if not actual:
        return False
    return actual == planned or actual in SPORT_ALIASES.get(planned, set())


def _minutes(summary: dict) -> float | None:
    session = summary.get("session") or {}
    seconds = session.get("dur_s") or session.get("elapsed_s")
    return round(seconds / 60, 1) if isinstance(seconds, (int, float)) and seconds > 0 else None


def _workout_line(summary: dict) -> dict:
    session = summary.get("session") or {}
    return {"id": summary["id"], "sport": summary.get("sport"), "start": summary.get("ts"),
            "minutes": _minutes(summary), "dist_m": session.get("dist_m"), "fc_avg": session.get("fc_avg"),
            "rpe": (summary.get("feel") or {}).get("rpe")}


class Training:
    def __init__(self, store: LibraryStore, context: TrainingContext, zone: tzinfo | None = None):
        self.store = store
        self.context = context
        self.zone = zone  # None: the computer's local time zone

    def adherence(self, today: date | None = None) -> dict:
        today = today or datetime.now(self.zone).date()
        plan = self.context.snapshot()["plan"]
        sessions = plan["content"]["sessions"] if plan else []
        result: dict[str, Any] = {"rule": {"match": "same sport, same local day", "duration_tolerance_pct": round(DURATION_TOLERANCE * 100)},
                  "plan_version": plan["version"] if plan else 0, "sessions": [], "unplanned": [],
                  "totals": {"done": 0, "different": 0, "missed": 0, "upcoming": 0,
                             "planned_minutes_past": 0, "actual_minutes_past": 0.0, "completion_pct": None}}
        if not sessions:
            return result
        first, last = date.fromisoformat(sessions[0]["date"]), date.fromisoformat(sessions[-1]["date"])
        by_day: dict[date, list[dict]] = {}
        for summary in self.store.summaries(first, last, counted_only=True):
            day = local_day(summary["ts"], self.zone)
            if first <= day <= last:
                by_day.setdefault(day, []).append(summary)
        for workouts in by_day.values():
            workouts.sort(key=lambda w: w["ts"])
        # Pair planned sessions and workouts of the same day, closest durations first.
        matches: dict[int, dict] = {}
        used: set[str] = set()
        pairs = sorted(((abs((_minutes(w) or 0) - planned["minutes"]), index, w["ts"], w)
                        for index, planned in enumerate(sessions)
                        for w in by_day.get(date.fromisoformat(planned["date"]), [])
                        if sport_matches(planned["sport"], w.get("sport"))), key=lambda p: p[:3])
        for _, index, _, workout in pairs:
            if index not in matches and workout["id"] not in used:
                matches[index] = workout
                used.add(workout["id"])
        reps = self._executed_reps([matches[i]["id"] for i, planned in enumerate(sessions) if i in matches and planned.get("steps")])
        totals = result["totals"]
        for index, planned in enumerate(sessions):
            day = date.fromisoformat(planned["date"])
            match = matches.get(index)
            entry: dict[str, Any] = {"planned": planned, "workout": None, "status": None, "minutes_delta": None, "note": None, "reps": None}
            if match:
                actual = _minutes(match)
                entry["workout"] = _workout_line(match)
                entry["reps"] = compare(planned.get("steps"), reps.get(match["id"]))
                if actual is None:
                    entry["status"], entry["note"] = "done", "Duration not recorded."
                else:
                    delta = actual - planned["minutes"]
                    entry["minutes_delta"] = round(delta, 1)
                    within = abs(delta) <= planned["minutes"] * DURATION_TOLERANCE
                    entry["status"] = "done" if within else "different"
                    if not within:
                        entry["note"] = f"{'Longer' if delta > 0 else 'Shorter'} than planned by {abs(round(delta))} min."
            else:
                entry["status"] = "upcoming" if day >= today else "missed"
            totals[entry["status"]] += 1
            if day < today or match:
                totals["planned_minutes_past"] += planned["minutes"]
                totals["actual_minutes_past"] += (entry["workout"] or {}).get("minutes") or 0
            result["sessions"].append(entry)
        totals["actual_minutes_past"] = round(totals["actual_minutes_past"], 1)
        past = totals["done"] + totals["different"] + totals["missed"]
        if past:
            totals["completion_pct"] = round(100 * (totals["done"] + totals["different"]) / past)
        result["unplanned"] = [_workout_line(w) for day in sorted(by_day) for w in by_day[day] if w["id"] not in used]
        return result

    def _executed_reps(self, ids: list[str]) -> dict[str, dict]:
        """Recorded work reps of the given workouts (from the analysis cache), by workout id."""
        if not ids:
            return {}
        from .records import cached  # records imports this module
        return {row["id"]: row["bests"]["reps"] for row in cached(self.store, ids) if row["bests"].get("reps")}

    def weekly(self, weeks: int = 8, today: date | None = None) -> dict:
        weeks = max(1, min(int(weeks), MAX_WEEKS))
        today = today or datetime.now(self.zone).date()
        this_monday = today - timedelta(days=today.weekday())
        mondays = [this_monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
        rows: dict[date, dict[str, Any]] = {monday: {"week_start": monday.isoformat(), "sessions": 0, "minutes": 0.0, "dist_km": 0.0,
                         "by_sport": {}, "longest_minutes": None, "planned_minutes": 0, "planned_sessions": 0,
                         "rpe_load": 0, "rated_sessions": 0}
                for monday in mondays}
        start = mondays[0]
        for summary in self.store.summaries(start, this_monday + timedelta(days=6), counted_only=True):
            day = local_day(summary["ts"], self.zone)
            monday = day - timedelta(days=day.weekday())
            row = rows.get(monday)
            if row is None:
                continue
            minutes = _minutes(summary) or 0
            dist = (summary.get("session") or {}).get("dist_m")
            sport = summary.get("sport") or "other"
            row["sessions"] += 1
            row["minutes"] += minutes
            row["dist_km"] += dist / 1000 if isinstance(dist, (int, float)) else 0
            bucket = row["by_sport"].setdefault(sport, {"sessions": 0, "minutes": 0.0, "dist_km": 0.0})
            bucket["sessions"] += 1
            bucket["minutes"] += minutes
            bucket["dist_km"] += dist / 1000 if isinstance(dist, (int, float)) else 0
            row["longest_minutes"] = max(row["longest_minutes"] or 0, minutes) or None
            rpe = (summary.get("feel") or {}).get("rpe")
            if rpe and minutes:
                row["rpe_load"] += rpe * minutes
                row["rated_sessions"] += 1
        plan = self.context.snapshot()["plan"]
        for planned in plan["content"]["sessions"] if plan else []:
            day = date.fromisoformat(planned["date"])
            row = rows.get(day - timedelta(days=day.weekday()))
            if row:
                row["planned_minutes"] += planned["minutes"]
                row["planned_sessions"] += 1
        for row in rows.values():
            row["minutes"] = round(row["minutes"], 1)
            row["dist_km"] = round(row["dist_km"], 2)
            row["rpe_load"] = round(row["rpe_load"]) if row["rated_sessions"] else None
            for bucket in row["by_sport"].values():
                bucket["minutes"] = round(bucket["minutes"], 1)
                bucket["dist_km"] = round(bucket["dist_km"], 2)
        return {"weeks": [rows[m] for m in mondays], "from": start.isoformat(), "to": (this_monday + timedelta(days=6)).isoformat(),
                "note": ("Monday-to-Sunday weeks in local time. Distance sums only workouts that recorded one. "
                         "Load is effort (1-10) x minutes, only for rated workouts.")}
