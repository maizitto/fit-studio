"""Heart-rate zones from a maximum heart rate the athlete enters.

Five zones as a share of maximum heart rate: below 65%, 65-80%, 80-88%, 88-95%, 95% and above.
Time in zone is weighted by the time to the next sample (gaps over 30 s count as missing)
and, when pauses are known, only active time counts. Heart-rate spikes (cleaning.py) are left out. Nothing is estimated: without a
maximum heart rate or heart-rate samples there are no zones.
"""
from __future__ import annotations

from .cleaning import hr_spikes
from .splits import active_intervals, overlap, valid

ZONE_BOUNDS_PCT = [65, 80, 88, 95]
MIN_MAX_HR, MAX_MAX_HR = 120, 230
MAX_GAP_S = 30


def zone_table(max_hr: int) -> list[dict]:
    edges = [0] + [round(max_hr * pct / 100) for pct in ZONE_BOUNDS_PCT] + [None]
    pcts = [0] + ZONE_BOUNDS_PCT + [None]
    return [{"zone": i + 1, "from_bpm": edges[i], "to_bpm": edges[i + 1], "from_pct": pcts[i], "to_pct": pcts[i + 1]}
            for i in range(5)]


def check_max_hr(value) -> int | None:
    if value is None:
        return None
    if not valid(value) or not MIN_MAX_HR <= value <= MAX_MAX_HR:
        raise ValueError(f"Maximum heart rate must be between {MIN_MAX_HR} and {MAX_MAX_HR} bpm.")
    return round(value)


def time_in_zones(workout: dict, max_hr: int) -> dict | None:
    samples = workout.get("samples") or {}
    fields = samples.get("fields") or []
    if "t_s" not in fields or "fc" not in fields:
        return None
    ti, hi = fields.index("t_s"), fields.index("fc")
    rows = sorted((row for row in samples.get("rows", []) if valid(row[ti]) and valid(row[hi]) and row[hi] > 0),
                  key=lambda row: row[ti])
    spikes = hr_spikes([(row[ti], row[hi]) for row in rows])
    rows = [row for i, row in enumerate(rows) if i not in spikes]
    session = workout.get("session", {})
    elapsed = session.get("elapsed_s") if valid(session.get("elapsed_s")) else (workout.get("timing") or {}).get("elapsed_s")
    active = active_intervals(workout, elapsed)
    table = zone_table(max_hr)
    limits = [zone["from_bpm"] for zone in table[1:]]
    seconds = [0.0] * 5
    for row, following in zip(rows, rows[1:]):
        value, gap = row[hi], following[ti] - row[ti]
        if not valid(value) or value <= 0 or not 0 < gap <= MAX_GAP_S:
            continue
        span = overlap(row[ti], following[ti], active) if active else gap
        if span <= 0:
            continue
        zone = sum(1 for limit in limits if value >= limit)
        seconds[zone] += span
    total = sum(seconds)
    if total <= 0:
        return None
    for row, amount in zip(table, seconds):
        row["seconds"] = round(amount)
        row["pct"] = round(amount / total * 100, 1)
    return {"max_hr": max_hr, "zones": table, "seconds_with_hr": round(total), "hr_spikes_left_out": len(spikes),
            "basis": "active time" if active else "recorded time (pauses unknown)",
            "rule": "Share of maximum heart rate: <65%, 65-80%, 80-88%, 88-95%, >=95%."}


def highest_recorded(summaries: list[dict]) -> int | None:
    values = [s.get("session", {}).get("fc_max") for s in summaries]
    values = [v for v in values if valid(v) and MIN_MAX_HR <= v <= MAX_MAX_HR]
    return round(max(values)) if values else None
