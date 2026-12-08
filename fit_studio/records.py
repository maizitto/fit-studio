"""Personal records and aerobic efficiency, from the workouts in the library.

Rules (shown to the athlete and to assistants, nothing hidden):

* Running best efforts: the fastest stretch of a run covering 1 km, 1 mile, 5 km, 10 km,
  half marathon and marathon, found anywhere in the run from its distance samples. Time is
  elapsed time, as in a race: a pause inside the stretch counts. The start of the stretch is
  interpolated between samples. A stretch never crosses a distance jump (cleaning.py), and
  results faster than the world record are discarded as measurement errors.
* Cycling power bests: the highest average power over 5 s, 1, 5, 20 and 60 minutes, from
  the power samples. Each sample holds until the next one; gaps over 30 s count as zero.
  Windows shorter than twice the recording interval are skipped.
* Efficiency: speed (metres per minute) divided by average heart rate, for runs of 20 minutes
  or more with less than 15 m of ascent per km. With a maximum heart rate set, only easy runs
  (average under 80% of it) count, so sessions of similar intensity are compared.
  Heat, hills, fatigue and the watch's heart-rate quality all move it: it is a trend, not a test.

Best efforts are computed once per workout and cached in the library (workout_bests), together
with the heart-rate histogram, aerobic decoupling and route outline from analysis.py.
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta
from typing import Any

from .analysis import _active, _rows, clean_heart_rate, decoupling, hr_histogram, route_outline
from .importers import refresh_swim_sets
from .structured import executed_reps, steps_from_fit
from .cleaning import distance_segments
from .training import SPORT_ALIASES, local_day

METHOD = 4  # bump when the rules above or in analysis.py change: cached results are recomputed
RUN_DISTANCES = [(1000, "1 km"), (1609.344, "1 mile"), (5000, "5 km"), (10000, "10 km"),
                 (21097.5, "Half marathon"), (42195, "Marathon")]
# Men's outdoor world records in seconds, rounded down: anything faster is a measurement error.
WORLD_RECORD_S = {1000: 131, 1609.344: 223, 5000: 755, 10000: 1571, 21097.5: 3451, 42195: 7235}
POWER_WINDOWS = [(5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")]
MAX_POWER_W = 2500
MAX_GAP_S = 30
TOP = 3
RUNNING = SPORT_ALIASES["running"]
CYCLING = SPORT_ALIASES["cycling"]
EF_MIN_MINUTES = 20
EF_MAX_ASCENT_M_PER_KM = 15
EF_EASY_SHARE = 0.80


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def _series(workout: dict, field: str) -> list[tuple[float, float]]:
    samples = workout.get("samples") or {}
    fields = samples.get("fields") or []
    if "t_s" not in fields or field not in fields:
        return []
    ti, vi = fields.index("t_s"), fields.index(field)
    points = [(row[ti], row[vi]) for row in samples.get("rows", [])
              if isinstance(row, list) and len(row) == len(fields) and _number(row[ti]) and _number(row[vi])]
    points.sort()
    return points


def _median_interval(points) -> float | None:
    gaps = [b[0] - a[0] for a, b in zip(points, points[1:]) if b[0] > a[0]]
    return statistics.median(gaps) if gaps else None


def best_distances(workout: dict, jumps: list[int] | None = None) -> dict:
    """Fastest elapsed seconds for each running distance, keyed by metres as text."""
    raw = _series(workout, "distance_m")
    points: list[tuple[float, float]] = []
    top = -1.0
    for t, d in raw:  # distance must not go backwards; keep the first sample of each time
        if d >= top and (not points or t > points[-1][0]):
            points.append((t, d))
            top = d
    segments, found = distance_segments(points, workout.get("sport"))
    if jumps is not None:
        jumps.append(found)
    result: dict[str, float] = {}
    for segment in segments:
        for key, seconds in _segment_bests(segment).items():
            if key not in result or seconds < result[key]:
                result[key] = seconds
    return result


def _segment_bests(points: list[tuple[float, float]]) -> dict[str, float]:
    result: dict[str, float] = {}
    for meters, _ in RUN_DISTANCES:
        if points[-1][1] - points[0][1] < meters:
            continue
        best, i = None, 0
        for j in range(1, len(points)):
            tj, dj = points[j]
            if dj - points[0][1] < meters:
                continue
            target = dj - meters
            while i + 1 < j and points[i + 1][1] <= target:
                i += 1
            (t0, d0), (t1, d1) = points[i], points[i + 1]
            start = t0 if d1 == d0 else t0 + (t1 - t0) * (target - d0) / (d1 - d0)
            seconds = tj - start
            if seconds > 0 and (best is None or seconds < best):
                best = seconds
        if best is not None and best >= WORLD_RECORD_S[meters]:
            result[str(meters)] = round(best, 1)
    return result


def best_powers(workout: dict) -> dict:
    """Highest average watts for each window, keyed by seconds as text."""
    points = [(t, p) for t, p in _series(workout, "power_w") if 0 <= p <= MAX_POWER_W]
    if len(points) < 2:
        return {}
    interval = _median_interval(points) or 1
    # Cumulative energy at each sample time; a sample's power holds until the next (up to MAX_GAP_S).
    times, energy = [points[0][0]], [0.0]
    for (t0, p0), (t1, _) in zip(points, points[1:]):
        if t1 <= t0:
            continue
        gap = t1 - t0
        energy.append(energy[-1] + (p0 * gap if gap <= MAX_GAP_S else 0.0))
        times.append(t1)

    def energy_at(moment, hint):
        k = hint
        while k > 0 and times[k] > moment:
            k -= 1
        while k + 1 < len(times) and times[k + 1] <= moment:
            k += 1
        if k + 1 >= len(times) or times[k] == moment:
            return energy[k], k
        share = (moment - times[k]) / (times[k + 1] - times[k])
        return energy[k] + (energy[k + 1] - energy[k]) * share, k

    result = {}
    for window, _ in POWER_WINDOWS:
        if window < 2 * interval or times[-1] - times[0] < window:
            continue
        best, hint = None, 0
        for j in range(len(times)):
            start = times[j] - window
            if start < times[0]:
                continue
            value, hint = energy_at(start, hint)
            watts = (energy[j] - value) / window
            if best is None or watts > best:
                best = watts
        if best is not None and best > 0:
            result[str(window)] = round(best)
    return result


def workout_bests(workout: dict) -> dict:
    """Everything cached for one workout: best efforts, heart-rate histogram, decoupling,
    data-cleaning counts and route outline."""
    sport = workout.get("sport")
    bests: dict[str, Any] = {}
    fields, rows = _rows(workout)
    heart, spikes = clean_heart_rate(fields, rows)
    jumps: list[int] = []
    if sport in RUNNING:
        bests["run"] = best_distances(workout, jumps)
    if sport in CYCLING:
        bests["power"] = best_powers(workout)
    histogram = hr_histogram(workout, fields, rows, heart)
    if histogram:
        bests["hr"] = histogram
    reps = executed_reps(workout, fields, rows, _active(workout))
    if reps and reps["reps"]:
        bests["reps"] = reps
    drift = decoupling(workout, fields, rows, heart, structured=bool(reps and reps["steps_used"] > 1))
    if drift:
        bests["drift"] = drift
    bests["clean"] = {"hr_spikes": spikes, "distance_jumps": sum(jumps)}
    track = route_outline(workout, fields, rows)
    if track:
        bests["track"] = track
    return bests


SWIM_SETS_METHOD = 2  # bump when importers.swim_sets changes: stored swims are rebuilt once


def upgrade_swims(store) -> int:
    """Rebuild the sets of swims stored by an earlier version from their kept laps and lengths."""
    if store.setting("swim_sets_method") == SWIM_SETS_METHOD:
        return 0
    changed = []
    for item in store.summaries():
        if item.get("sport") == "swimming":
            workout = store.get(item["id"])
            if workout and refresh_swim_sets(workout):
                changed.append(workout)
    if changed:
        store.replace_bodies(changed)
    store.set_setting("swim_sets_method", SWIM_SETS_METHOD)
    return len(changed)


def fill_cache(store) -> int:
    """Compute best efforts for workouts that have none yet. Called after imports and at startup,
    so the Progress page does not wait for a whole library. Returns how many were computed."""
    upgrade_swims(store)
    return _refresh_cache(store)


def _refresh_cache(store) -> int:
    missing = store.workouts_without_bests(METHOD)
    for start in range(0, len(missing), 100):
        chunk = missing[start:start + 100]
        bodies = [_with_steps(store, store.get(workout_id)) for workout_id in chunk]
        store.save_bests([(body["id"], METHOD, workout_bests(body)) for body in bodies if body])
    return len(missing)


def _with_steps(store, workout: dict | None) -> dict | None:
    """Earlier imports kept no workout steps: read them from the original FIT file,
    only for workouts whose laps carry step numbers. Nothing is written back."""
    if not workout:
        return workout
    source = workout.get("source_data")
    if not isinstance(source, dict):
        return workout
    laps = source.get("lap")
    if "workout_step" in source or not isinstance(laps, list) or not any(
            isinstance(lap, dict) and isinstance(lap.get("wkt_step_index"), int) for lap in laps):
        return workout
    original = store.source(workout["id"])
    if not original:
        return workout
    name, data = original
    if name.lower().endswith(".gz"):
        import gzip
        try:
            data = gzip.decompress(data)
        except OSError:
            return workout
    if data[8:12] != b".FIT":
        return workout
    return {**workout, "source_data": {**source, **steps_from_fit(data)}}


def _reps(value) -> dict | None:
    """A cached structured-workout table, kept only if well formed."""
    if not isinstance(value, dict) or not isinstance(value.get("reps"), list):
        return None
    keys = {"rep", "lap", "step", "name", "dur_s", "dist_m", "speed_mps", "fc_avg", "power_avg", "target", "in_target_pct"}
    reps = []
    for rep in value["reps"][:200]:
        if not isinstance(rep, dict):
            continue
        clean = {k: rep.get(k) for k in keys}
        if not all(clean[k] is None or _number(clean[k]) for k in keys - {"name", "target"}):
            continue
        target = clean["target"]
        clean["target"] = ({k: v for k, v in target.items() if k in {"type", "low", "high", "zone"}
                            and (isinstance(v, str) if k == "type" else _number(v))} if isinstance(target, dict) else None)
        clean["name"] = clean["name"] if isinstance(clean["name"], str) else None
        reps.append(clean)
    name = value.get("name")
    return {"source": value.get("source") if value.get("source") in {"workout_steps", "lap_step_numbers"} else None,
            "name": name if isinstance(name, str) else None, "reps": reps}


def _drift(value) -> dict | None:
    if not isinstance(value, dict) or value.get("basis") not in {"speed", "power"}:
        return None
    reasons = [r for r in value.get("reasons") or [] if isinstance(r, str)]
    if value.get("valid") is True and _number(value.get("pct")):
        return {**value, "reasons": []}
    return {"valid": False, "reasons": reasons, "basis": value["basis"],
            **{k: value[k] for k in ("output_change_pct", "moving_minutes") if _number(value.get(k))}}


def _clean(bests) -> dict:
    """Cached values come from the library file (maybe a restored backup): keep well-formed values only."""
    if not isinstance(bests, dict):
        return {}
    result: dict[str, Any] = {kind: {key: value for key, value in table.items() if isinstance(key, str) and _number(value) and value > 0}
                              for kind, table in bests.items() if kind in {"run", "power", "hr"} and isinstance(table, dict)}
    drift = _drift(bests.get("drift"))
    if drift:
        result["drift"] = drift
    reps = _reps(bests.get("reps"))
    if reps and reps["reps"]:
        result["reps"] = reps
    clean = bests.get("clean")
    if isinstance(clean, dict):
        result["clean"] = {key: value for key, value in clean.items() if key in {"hr_spikes", "distance_jumps"}
                           and isinstance(value, int) and not isinstance(value, bool) and value >= 0}
    track = bests.get("track")
    if isinstance(track, list):
        result["track"] = [point for point in track if isinstance(point, list) and len(point) == 2
                           and all(_number(v) for v in point) and -90 <= point[0] <= 90 and -180 <= point[1] <= 180]
    return result


def cached(store, ids: list[str] | None = None) -> list[dict]:
    """Cached analysis rows ({id, ts, sport, bests}), computing what is missing first."""
    _refresh_cache(store)
    return [row | {"bests": _clean(row["bests"])} for row in store.cached_bests(METHOD, ids)]


def _efforts(bests: dict) -> list[tuple[str, str, float, bool]]:
    """(kind, key, value, lower_is_better) for every best effort of one workout."""
    result = [("run", key, value, True) for key, value in (bests.get("run") or {}).items()]
    return result + [("power", key, value, False) for key, value in (bests.get("power") or {}).items()]


def _label(kind: str, key: str) -> str:
    table = RUN_DISTANCES if kind == "run" else POWER_WINDOWS
    return next((label for value, label in table if str(value) == key), key)


def workout_records(store, workout_id: str) -> list[dict]:
    """This workout's best efforts with their all-time rank and whether each was a personal best
    on the day (better than every earlier workout)."""
    rows = cached(store)
    mine = next((row for row in rows if row["id"] == workout_id), None)
    if mine is None:
        return []
    excluded = store.excluded_duplicates()  # a second recording does not compete with the first
    rows = [row for row in rows if row["id"] == workout_id or row["id"] not in excluded]
    result = []
    for kind, key, value, lower in _efforts(mine["bests"]):
        others = [row for row in rows if row["id"] != workout_id and key in (row["bests"].get(kind) or {})]
        better = [row for row in others if (row["bests"][kind][key] < value if lower else row["bests"][kind][key] > value)]
        earlier_better = [row for row in better if row["ts"] < mine["ts"]]
        earlier = [row for row in others if row["ts"] < mine["ts"]]
        result.append({"kind": kind, "key": key, "label": _label(kind, key), "value": value,
                       "unit": "s" if kind == "run" else "W", "rank": len(better) + 1, "of": len(others) + 1,
                       "personal_best_when_set": not earlier_better and bool(earlier),
                       "first_of_its_kind": not earlier})
    order = {str(v): i for i, v in enumerate([meters for meters, _ in RUN_DISTANCES] + [seconds for seconds, _ in POWER_WINDOWS])}
    return sorted(result, key=lambda item: (item["kind"] != "run", order.get(item["key"], 99)))


def new_records(store, workout_ids: list[str]) -> list[dict]:
    """Personal bests set by these (just imported) workouts: better than every other workout."""
    if not workout_ids:
        return []
    excluded = store.excluded_duplicates()
    rows = [row for row in cached(store) if row["id"] not in excluded]
    chosen = set(workout_ids)
    result = []
    for row in rows:
        if row["id"] not in chosen:
            continue
        for kind, key, value, lower in _efforts(row["bests"]):
            others = [other["bests"][kind][key] for other in rows
                      if other["id"] != row["id"] and key in (other["bests"].get(kind) or {})]
            if others and all((value < other if lower else value > other) for other in others):
                result.append({"workout_id": row["id"], "kind": kind, "key": key, "label": _label(kind, key),
                               "value": value, "unit": "s" if kind == "run" else "W", "previous_best": min(others) if lower else max(others)})
    return result


def records(store, months: int | None = None, today: date | None = None, zone=None) -> dict:
    since = None
    if months:
        today = today or datetime.now(zone).date()
        since = today - timedelta(days=round(months * 30.44))
    excluded = store.excluded_duplicates()
    rows = [row for row in cached(store) if row["id"] not in excluded and (since is None or local_day(row["ts"], zone) >= since)]
    running = []
    for meters, label in RUN_DISTANCES:
        efforts = sorted(((row["bests"]["run"][str(meters)], row) for row in rows
                          if str(meters) in (row["bests"].get("run") or {})), key=lambda pair: (pair[0], pair[1]["ts"]))
        running.append({"distance_m": meters, "label": label, "efforts": [
            {"workout_id": row["id"], "date": local_day(row["ts"], zone).isoformat(), "sport": row["sport"],
             "seconds": seconds, "pace_s_km": round(seconds / meters * 1000, 1)} for seconds, row in efforts[:TOP]]})
    power = []
    for window, label in POWER_WINDOWS:
        efforts = sorted(((row["bests"]["power"][str(window)], row) for row in rows
                          if str(window) in (row["bests"].get("power") or {})), key=lambda pair: (-pair[0], pair[1]["ts"]))
        power.append({"seconds": window, "label": label, "efforts": [
            {"workout_id": row["id"], "date": local_day(row["ts"], zone).isoformat(), "sport": row["sport"],
             "watts": watts} for watts, row in efforts[:TOP]]})
    return {"since": since.isoformat() if since else None, "running": running, "cycling_power": power,
            "workouts_checked": sum(row["sport"] in RUNNING | CYCLING for row in rows),
            "rule": ("Running: fastest stretch of the given distance inside any run, elapsed time, from distance samples; "
                     "a stretch never crosses a GPS distance jump and faster than the world record is discarded. "
                     "Cycling: highest average power over the window, gaps over 30 s count as zero.")}


def efficiency(store, months: int = 12, today: date | None = None, zone=None) -> dict:
    today = today or datetime.now(zone).date()
    months = max(1, min(int(months), 60))
    since = today - timedelta(days=round(months * 30.44))
    max_hr = store.setting("max_hr")
    limit = round(max_hr * EF_EASY_SHARE) if max_hr else None
    points = []
    for item in store.summaries(since, today, counted_only=True):
        if item.get("sport") not in RUNNING:
            continue
        day = local_day(item["ts"], zone)
        session: dict[str, Any] = item.get("session") or {}
        dist: Any
        dur: Any
        hr: Any
        ascent: Any
        dist, dur, hr, ascent = session.get("dist_m"), session.get("dur_s"), session.get("fc_avg"), session.get("asc_m")
        if not (since <= day <= today and _number(dist) and _number(dur) and _number(hr)) or dist <= 0 or hr <= 0:
            continue
        if dur < EF_MIN_MINUTES * 60 or (limit and hr > limit):
            continue
        if _number(ascent) and ascent / (dist / 1000) > EF_MAX_ASCENT_M_PER_KM:
            continue
        speed = dist / dur * 60
        points.append({"workout_id": item["id"], "date": day.isoformat(), "ef": round(speed / hr, 3),
                       "speed_m_min": round(speed, 1), "pace_s_km": round(dur / dist * 1000, 1), "fc_avg": round(hr),
                       "minutes": round(dur / 60)})
    points.sort(key=lambda p: p["date"])
    for index, point in enumerate(points):
        window = [p["ef"] for p in points[max(0, index - 4):index + 1]]
        point["rolling_median"] = round(statistics.median(window), 3)
    change = None
    if len(points) >= 6:
        recent = statistics.median(p["ef"] for p in points[-5:])
        earlier = statistics.median(p["ef"] for p in points[-10:-5])
        change = {"recent_median": round(recent, 3), "earlier_median": round(earlier, 3),
                  "pct": round((recent / earlier - 1) * 100, 1)}
    return {"since": since.isoformat(), "points": points, "change": change,
            "filter": {"easy_below_bpm": limit, "min_minutes": EF_MIN_MINUTES, "max_ascent_m_per_km": EF_MAX_ASCENT_M_PER_KM},
            "rule": ("Speed in metres per minute divided by average heart rate. Higher means faster at the same heart rate. "
                     "Runs of 20 minutes or more with less than 15 m of ascent per km"
                     + (f", average heart rate under {limit} bpm (80% of your maximum)." if limit else
                        "; set a maximum heart rate to compare easy runs only.")
                     + " Heat, hills, fatigue and heart-rate quality move it: read it as a trend.")}
