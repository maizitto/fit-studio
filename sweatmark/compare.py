"""Two workouts side by side, aligned by distance.

* Time gap: for every 100 m both workouts covered, the elapsed time each needed to get there
  from its start (pauses included, as on a watch's virtual partner). Negative means the
  second workout was ahead.
* Heart rate at each 100 m: the last sample at or before that point, at most 30 s old.
* 1 km splits come from the same rules as the workout detail.
* Same route: both start within 200 m and end within 200 m of each other. When not, the
  comparison is by distance only.
"""
from __future__ import annotations

from typing import Any

from .cleaning import hr_spikes
from .records import _series
from .formats import _haversine
from .splits import SplitProblem, custom_splits

STEP_M = 100
MAX_POINTS = 1000
SAME_ROUTE_M = 200


def _distance_curve(workout: dict) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    top = -1.0
    for t, d in _series(workout, "distance_m"):
        if d >= top and (not points or t > points[-1][0]):
            points.append((t, d))
            top = d
    return points


def _time_at(points, meters):
    """Interpolated seconds at a distance; points sorted, distance not decreasing."""
    low, high = 0, len(points) - 1
    if not points or meters < points[0][1] or meters > points[-1][1]:
        return None
    while high - low > 1:
        mid = (low + high) // 2
        if points[mid][1] < meters:
            low = mid
        else:
            high = mid
    (t0, d0), (t1, d1) = points[low], points[high]
    if meters <= d0:
        return t0
    return t0 if d1 == d0 else t0 + (t1 - t0) * (meters - d0) / (d1 - d0)


def _hr_at(heart, t):
    if t is None:
        return None
    low, high, found = 0, len(heart) - 1, -1
    while low <= high:
        mid = (low + high) // 2
        if heart[mid][0] <= t:
            found, low = mid, mid + 1
        else:
            high = mid - 1
    return round(heart[found][1]) if found >= 0 and t - heart[found][0] <= 30 else None


def _ends(workout: dict):
    lat, lon = _series(workout, "lat"), _series(workout, "lon")
    if not lat or not lon:
        return None
    return (lat[0][1], lon[0][1]), (lat[-1][1], lon[-1][1])


def compare(first: dict, second: dict) -> dict:
    curves = [_distance_curve(first), _distance_curve(second)]
    hearts = []
    for workout in (first, second):
        heart = _series(workout, "fc")
        bad = hr_spikes(heart)
        hearts.append([point for i, point in enumerate(heart) if i not in bad])
    common = min(c[-1][1] - c[0][1] for c in curves) if all(len(c) >= 2 for c in curves) else 0
    step = max(STEP_M, -(-common // MAX_POINTS) if common else STEP_M)
    points = []
    meters = step
    while meters <= common + 0.001:
        times = [_time_at(c, c[0][1] + meters) for c in curves]
        if None not in times:
            starts = [c[0][0] for c in curves]
            a, b = times[0] - starts[0], times[1] - starts[1]
            points.append({"m": round(meters), "a_s": round(a, 1), "b_s": round(b, 1), "gap_s": round(b - a, 1),
                           "a_hr": _hr_at(hearts[0], times[0]), "b_hr": _hr_at(hearts[1], times[1])})
        meters += step
    splits: list[Any] = []
    for workout in (first, second):
        try:
            splits.append(custom_splits(workout, every_m=1000))
        except SplitProblem:
            splits.append(None)
    same_route = None
    ends = [_ends(first), _ends(second)]
    if all(ends):
        same_route = all(_haversine(ends[0][i], ends[1][i]) <= SAME_ROUTE_M for i in range(2))
    sessions = [w.get("session") or {} for w in (first, second)]
    keys = ["dist_m", "dur_s", "elapsed_s", "fc_avg", "fc_max", "pace_avg", "power_avg", "asc_m"]
    return {"a": {"id": first.get("id"), "start": first.get("ts"), "sport": first.get("sport"), **{k: sessions[0].get(k) for k in keys}},
            "b": {"id": second.get("id"), "start": second.get("ts"), "sport": second.get("sport"), **{k: sessions[1].get(k) for k in keys}},
            "common_m": round(common), "step_m": step, "points": points, "same_route": same_route,
            "split_fields": next((s["fields"] for s in splits if isinstance(s, dict)), None),
            "splits": [s["rows"] if isinstance(s, dict) else None for s in splits],
            "rule": ("Aligned by distance from each start. Gap is the second workout's elapsed time minus the first's at "
                     "the same distance: negative means the second was ahead. Heart rate is the last sample within 30 s.")}
