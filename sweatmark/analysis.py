"""Per-workout numbers computed once from the samples and cached with the best efforts.

* Heart-rate histogram: seconds spent at each whole bpm, over active time, each sample
  holding until the next one (gaps over 30 s count as missing), spikes left out. Time in
  zones and the heart-rate training load are read from it for any maximum heart rate.
* Aerobic decoupling (cardiac drift): for runs and rides of 40 minutes or more, the first
  10 minutes are left out as warm-up and the rest is cut in two halves of equal active time.
  Efficiency is speed (runs) or power (rides) divided by heart rate in each half;
  decoupling is how much lower the second half's efficiency is, in percent. Under 5% is
  usually read as a well-paced, aerobically steady effort. Hills, heat, stops and intervals
  change it: it is meaningful on steady sessions only. For every run and ride the result says
  whether it is valid and, when not, why: no heart rate, no speed or power, under 40 minutes,
  too little data in a half, a structured session, or halves whose average speed (or power)
  differ by more than 10% (intervals, a tempo finish, a progression). The percentage is given
  only when valid.
* Route outline: at most 200 GPS points, for the route map. Never sent to assistants.
"""
from __future__ import annotations

from typing import Any

from .cleaning import hr_spikes
from .splits import active_intervals, overlap, valid

MAX_GAP_S = 30
DRIFT_MIN_S = 40 * 60
DRIFT_WARMUP_S = 10 * 60
DRIFT_MIN_COVERAGE = 0.8
DRIFT_MAX_OUTPUT_CHANGE = 0.10
MIN_MOVING_MPS = 0.5
TRACK_POINTS = 200
RUNNING = {"running", "trail_running", "treadmill_running"}
CYCLING = {"cycling", "indoor_cycling", "mountain_biking", "road_biking"}


def _rows(workout: dict) -> tuple[list[str], list[list]]:
    samples = workout.get("samples") or {}
    fields = samples.get("fields") or []
    if "t_s" not in fields:
        return [], []
    ti = fields.index("t_s")
    rows = [row for row in samples.get("rows", []) if isinstance(row, list) and len(row) == len(fields) and valid(row[ti])]
    rows.sort(key=lambda row: row[ti])
    return fields, rows


def _active(workout: dict):
    session = workout.get("session") or {}
    elapsed = session.get("elapsed_s") if valid(session.get("elapsed_s")) else None
    try:
        return active_intervals(workout, elapsed)
    except (KeyError, TypeError, AttributeError):
        return None


def clean_heart_rate(fields: list[str], rows: list[list]) -> tuple[list[tuple[float, float]], int]:
    """(seconds, bpm) samples without spikes, and how many spikes were left out."""
    if "fc" not in fields:
        return [], 0
    ti, hi = fields.index("t_s"), fields.index("fc")
    points = [(row[ti], row[hi]) for row in rows if valid(row[hi]) and row[hi] > 0]
    bad = hr_spikes(points)
    return [point for i, point in enumerate(points) if i not in bad], len(bad)


def hr_spike_times(fields: list[str], rows: list[list], limit: int = 1000) -> list[float]:
    """Times (t_s) of the heart-rate samples left out as spikes, so a chart can hide them too."""
    if "fc" not in fields or "t_s" not in fields:
        return []
    ti, hi = fields.index("t_s"), fields.index("fc")
    points = [(row[ti], row[hi]) for row in rows if valid(row[hi]) and row[hi] > 0]
    return [points[i][0] for i in sorted(hr_spikes(points))][:limit]


def hr_histogram(workout: dict, fields=None, rows=None, heart=None) -> dict[str, float]:
    if fields is None:
        fields, rows = _rows(workout)
        heart, _ = clean_heart_rate(fields, rows or [])
    active = _active(workout)
    seconds: dict[int, float] = {}
    points = heart or []
    for (t0, bpm), (t1, _) in zip(points, points[1:]):
        gap = t1 - t0
        if not 0 < gap <= MAX_GAP_S:
            continue
        span = overlap(t0, t1, active) if active else gap
        if span > 0:
            seconds[round(bpm)] = seconds.get(round(bpm), 0.0) + span
    return {str(bpm): round(value, 1) for bpm, value in sorted(seconds.items())}


def _hold(points: list[tuple[float, float]], t: float) -> float | None:
    """The value of the last sample at or before t, if it is at most MAX_GAP_S old (points sorted)."""
    low, high = 0, len(points) - 1
    found = -1
    while low <= high:
        mid = (low + high) // 2
        if points[mid][0] <= t:
            found, low = mid, mid + 1
        else:
            high = mid - 1
    if found < 0 or t - points[found][0] > MAX_GAP_S:
        return None
    return points[found][1]


def _invalid(basis: str, *reasons: str, **extra) -> dict:
    return {"valid": False, "reasons": list(reasons), "basis": basis, **extra}


def decoupling(workout: dict, fields=None, rows=None, heart=None, structured: bool = False) -> dict | None:
    """Aerobic decoupling for runs and rides (None for other sports), with valid and reasons."""
    sport = workout.get("sport")
    if sport not in RUNNING and sport not in CYCLING:
        return None
    basis = "power" if sport in CYCLING else "speed"
    if fields is None:
        fields, rows = _rows(workout)
        heart, _ = clean_heart_rate(fields, rows or [])
    rows = rows or []
    if not heart or len(rows) < 2:
        return _invalid(basis, "no_heart_rate")
    ti = fields.index("t_s")
    if basis == "power":
        if "power_w" not in fields:
            return _invalid(basis, "no_power")
        pi = fields.index("power_w")
        output = [(row[ti], row[pi]) for row in rows if valid(row[pi]) and row[pi] >= 0]
    else:
        si = fields.index("speed_mps") if "speed_mps" in fields else None
        di = fields.index("distance_m") if "distance_m" in fields else None
        output = [(row[ti], row[si]) for row in rows if si is not None and valid(row[si]) and row[si] >= 0]
        if len(output) < 2 and di is not None:  # speed from distance when no speed was recorded
            dist = [(row[ti], row[di]) for row in rows if valid(row[di])]
            output = [(a[0], (b[1] - a[1]) / (b[0] - a[0])) for a, b in zip(dist, dist[1:]) if b[0] > a[0] and b[1] >= a[1]]
    if len(output) < 2:
        return _invalid(basis, "no_power" if basis == "power" else "no_speed")
    active = _active(workout)
    # Active, moving intervals with both values, as (start, end, output, bpm).
    spans = []
    for (t0, value), (t1, _) in zip(output, output[1:]):
        gap = t1 - t0
        if not 0 < gap <= MAX_GAP_S or (basis == "speed" and value < MIN_MOVING_MPS):
            continue
        bpm = _hold(heart, t0)
        if bpm is None:
            continue
        span = overlap(t0, t1, active) if active else gap
        if span > 0:
            spans.append((span, value, bpm))
    total = sum(span for span, _, _ in spans)
    analysed_total = total - DRIFT_WARMUP_S
    if total < DRIFT_MIN_S or analysed_total <= 0:
        return _invalid(basis, "under_40_minutes", moving_minutes=round(total / 60))
    halves: list[list[float]] = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]  # seconds, output x s, bpm x s
    clock = 0.0
    for span, value, bpm in spans:
        start, end = clock, clock + span
        clock = end
        for index, (low, high) in enumerate([(DRIFT_WARMUP_S, DRIFT_WARMUP_S + analysed_total / 2),
                                             (DRIFT_WARMUP_S + analysed_total / 2, total)]):
            part = max(0.0, min(end, high) - max(start, low))
            if part:
                halves[index][0] += part
                halves[index][1] += value * part
                halves[index][2] += bpm * part
    if any(h[0] < analysed_total / 2 * DRIFT_MIN_COVERAGE for h in halves):
        return _invalid(basis, "low_coverage")
    means = [(h[1] / h[0], h[2] / h[0]) for h in halves]
    if any(out <= 0 or bpm <= 0 for out, bpm in means):
        return _invalid(basis, "no_power" if basis == "power" else "no_speed")
    change = means[1][0] / means[0][0] - 1
    reasons = []
    if structured:
        reasons.append("structured_session")
    if abs(change) > DRIFT_MAX_OUTPUT_CHANGE:
        reasons.append("not_steady")  # decoupling would measure the change of pace, not the heart
    if reasons:
        return _invalid(basis, *reasons, output_change_pct=round(change * 100, 1))
    first, second = means[0][0] / means[0][1], means[1][0] / means[1][1]
    result: dict[str, Any] = {"valid": True, "reasons": [], "pct": round((first - second) / first * 100, 1), "basis": basis,
                              "analysed_minutes": round(analysed_total / 60),
                              "first_half": {"bpm": round(means[0][1]), basis: round(means[0][0], 3 if basis == "speed" else 0)},
                              "second_half": {"bpm": round(means[1][1]), basis: round(means[1][0], 3 if basis == "speed" else 0)}}
    return result


def route_outline(workout: dict, fields=None, rows=None) -> list[list[float]]:
    if fields is None:
        fields, rows = _rows(workout)
    if "lat" not in fields or "lon" not in fields:
        return []
    la, lo = fields.index("lat"), fields.index("lon")
    points = [(row[la], row[lo]) for row in rows or [] if valid(row[la]) and valid(row[lo])
              and -90 <= row[la] <= 90 and -180 <= row[lo] <= 180 and (row[la], row[lo]) != (0, 0)]
    if len(points) < 2:
        return []
    step = max(1, -(-len(points) // TRACK_POINTS))
    chosen = points[::step]
    if chosen[-1] != points[-1]:
        chosen.append(points[-1])
    return [[round(lat, 5), round(lon, 5)] for lat, lon in chosen]
