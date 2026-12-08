"""Synthetic examples. No personal workouts are distributed with the app."""
import math
from datetime import date, datetime, timedelta

from .importers import LAP_FIELDS, SWIM_FIELDS, SAMPLE_FIELDS, finish


# The example data is written as if this were the current week (a Monday). It is moved by
# whole weeks, so the finished block is always last week, Monday to Sunday, whenever the
# example is loaded, and weekdays stay the same.
REFERENCE_WEEK = date(2026, 11, 9)


def _shift_days(today=None) -> int:
    today = today or date.today()
    return (today - timedelta(days=today.weekday()) - REFERENCE_WEEK).days


def _shift(value: str, days: int) -> str:
    if "T" in value:
        moved = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ") + timedelta(days=days)
        return moved.strftime("%Y-%m-%dT%H:%M:%SZ")
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def demo_workouts(today=None):
    days = _shift_days(today)
    specs = [
        ("running", "2026-11-08T08:15:00Z", 10180, 3240, 146, 256, 10),
        ("swimming", "2026-11-07T17:30:00Z", 1800, 2460, 132, None, 6),
        ("cycling", "2026-11-06T07:40:00Z", 42600, 5820, 139, 184, 8),
        ("running", "2026-11-04T11:05:00Z", 6420, 2220, 137, 235, 6),
        ("running", "2026-11-02T08:00:00Z", 14500, 4920, 143, 248, 14),
        ("swimming", "2026-10-31T16:20:00Z", 1500, 2100, None, None, 5),
        # Comparable to the first run (same sport, distance within 15%), so the demo shows a comparison.
        ("running", "2026-10-25T08:20:00Z", 9600, 3170, 152, 244, 10),
    ]
    result = []
    for n, (sport, ts, dist, duration, hr, power, count) in enumerate(specs):
        swim = sport == "swimming"
        pace_s = duration / dist * (100 if swim else 1000)
        seconds = round(pace_s)
        item = {"sport": sport, "ts": _shift(ts, days), "session": {"dist_m": dist, "dur_s": duration,
            "elapsed_s": duration + (300 if swim else 0), "fc_avg": hr, "fc_max": hr + 22 if hr else None,
            "power_avg": power, "cal": round(duration / 60 * 10), "asc_m": None if swim else 75 + n * 12,
            "pace_avg": f"{seconds // 60}:{seconds % 60:02}", "pace_s_km": round(duration / dist * 1000, 1)},
            "metric_units": {"session_pace": "min/100m" if swim else "min/km", "cadence": "rpm" if sport == "cycling" else "steps/min"},
            "quality": {"warnings": [], "synthetic": True, "segmentation_source": "synthetic_example"}}
        if n == 3:
            item["quality"]["warnings"].append({"code": "partial_hr", "level": "warning",
                                                "message": "Example of partial heart rate coverage: 64% of active time."})
            item["data_quality"] = {"hr_coverage_pct": 64}
        if swim:
            item["swim_pool_m"] = 25
            item["swim_set_fields"] = list(SWIM_FIELDS)
            item["swim_sets"] = [[i + 1, dist / count, round(dist / count / 25), "freestyle", round(duration / count),
                item["session"]["pace_avg"], hr + i if hr else None, 112, 50, 50, 30 if i < count - 1 else None] for i in range(count)]
        else:
            distances = [1000] * (dist // 1000)
            if dist % 1000:
                distances.append(dist % 1000)
            item["lap_fields"] = list(LAP_FIELDS)
            item["laps"] = [[i + 1, hr + round(math.sin(i) * 5), hr + 15, power + round(math.cos(i) * 12),
                86 if sport == "cycling" else 170 + i % 4, item["session"]["pace_avg"],
                260 if sport == "running" else None, 83 if sport == "running" else None,
                1120 if sport == "running" else None, 7.4 if sport == "running" else None,
                8, 6, lap_distance, duration * lap_distance / dist] for i, lap_distance in enumerate(distances)]
        item["samples"] = {"fields": list(SAMPLE_FIELDS), "rows": []}
        for i in range(121):
            fraction = i / 120
            observed_hr = round(hr - 16 * math.exp(-fraction * 14) + math.sin(i * .23) * 4 + fraction * 5) if hr else None
            if n == 3 and 40 < i < 85:
                observed_hr = None
            item["samples"]["rows"].append([round(duration * fraction), observed_hr,
                round(power + math.sin(i * .32) * 24) if power else None,
                round(dist / duration * (1 + math.sin(i * .18) * .06), 3),
                86 if sport == "cycling" else (171 if sport == "running" else None),
                round(dist * fraction, 1), None if swim else round(110 + math.sin(i * .04) * 12, 1), None, None])
        result.append(finish(item, "synthetic-example.json", f"demo-{n}", "demo"))
    return result


# How some example workouts felt, by position in demo_workouts(): (effort 1-10, note).
DEMO_FEEL = {0: (4, "Felt easy, legs fresh."), 2: (6, ""), 4: (8, "Last 3 km hard, windy on the way back."), 6: (5, "")}


def seed_demo_feel(store, workouts):
    """Rate a few example workouts, without overwriting what the owner already wrote."""
    for index, (rpe, note) in DEMO_FEEL.items():
        if index < len(workouts) and not store.feel(workouts[index]["id"]):
            store.set_feel(workouts[index]["id"], rpe, note)


DEMO_AUTHOR = "example assistant (synthetic demo)"


def seed_demo_context(context, workout_ids, today=None):
    """Give an empty goal/plan a synthetic example with one pending suggestion.

    Never touches an existing goal or plan: the example is only for a fresh library.
    """
    if context.current("goal") or context.current("plan"):
        return False
    start = (today or date.today()) + timedelta(days=1)

    def day(offset):
        return (start + timedelta(days=offset)).isoformat()

    context.save("goal", 0, {"title": "Run a 10K under 50 minutes", "target_date": day(70), "weekly_hours": 4,
                              "notes": "Example goal created by the synthetic demo."}, "Example goal")
    # A finished block on the example workouts' dates (plan versus actual has something to show),
    # then the coming week.
    past = [
        {"date": "2026-11-02", "sport": "running", "minutes": 80, "description": "Long run"},
        {"date": "2026-11-04", "sport": "running", "minutes": 40, "description": "Easy run"},
        {"date": "2026-11-05", "sport": "running", "minutes": 50, "description": "Tempo 3 x 10 min"},
        {"date": "2026-11-06", "sport": "cycling", "minutes": 90, "description": "Endurance ride"},
        {"date": "2026-11-07", "sport": "swimming", "minutes": 40, "description": "Technique"},
        {"date": "2026-11-08", "sport": "running", "minutes": 40, "description": "Easy run"},
    ]
    coming = [
        {"date": day(0), "sport": "running", "minutes": 40, "description": "Easy run"},
        {"date": day(2), "sport": "running", "minutes": 55, "description": "Tempo 3 x 10 min"},
        {"date": day(3), "sport": "swimming", "minutes": 40, "description": "Technique"},
        {"date": day(5), "sport": "running", "minutes": 80, "description": "Long run"},
    ]
    shift = _shift_days(today)
    for session in past:
        session["date"] = _shift(session["date"], shift)
    plan = {"sessions": [s for s in past if s["date"] < day(0)] + coming}
    context.save("plan", 0, plan, "Example plan")
    suggested = {"sessions": [dict(s) for s in plan["sessions"]]}
    tempo = next(s for s in suggested["sessions"] if s["date"] == day(2))
    tempo.update(minutes=45, description="Tempo 3 x 8 min")
    suggested["sessions"].append({"date": day(6), "sport": "cycling", "minutes": 45, "description": "Recovery spin"})
    context.propose("plan", 1, suggested,
                    "You missed the last tempo session and ran the easy day 14 minutes longer than planned. "
                    "Shorten the tempo session and add an easy spin instead of more running.", DEMO_AUTHOR, evidence=list(workout_ids)[:2])
    return True
