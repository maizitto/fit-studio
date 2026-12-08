"""Structured workouts as they were run: each work repetition with its target and the share
of its time inside the target.

A watch that runs a structured workout writes the steps (workout_step messages) into the
activity file and marks every lap with the step it belongs to (wkt_step_index). Work laps are
the laps of active or interval steps. For a pace, heart-rate or power target, in_target_pct is
the share of the lap's active time with a sample inside the range, each sample holding for
at most 5 seconds. It is null when the target is open, a zone number, a percentage of a
maximum the file does not state, or when less than half of the lap has samples.
"""
from __future__ import annotations

import io
from typing import Any

from .importers import finite, parse_time
from .splits import overlap, valid

INTENSITY = ["active", "rest", "warmup", "cooldown", "recovery", "interval", "other"]
WORK = {"active", "interval"}
HOLD_S = 5
MAX_STEPS = 200
SAMPLE_COLUMN = {"speed": "speed_mps", "hr": "fc", "power": "power_w"}


def intensity(value) -> str | None:
    if isinstance(value, str) and value in INTENSITY:
        return value
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(INTENSITY):
        return INTENSITY[value]
    return None


def _pair(step: dict, name: str) -> tuple[float, float] | None:
    low, high = finite(step.get(f"custom_target_{name}_low")), finite(step.get(f"custom_target_{name}_high"))
    if low is None or high is None or low <= 0 or high <= 0:
        return None
    return min(low, high), max(low, high)


def _target(step: dict) -> dict | None:
    kind = step.get("target_type")
    if kind == "speed":
        pair = _pair(step, "speed")
        if pair:
            return {"type": "speed", "low": round(pair[0], 3), "high": round(pair[1], 3)}
        zone = step.get("target_speed_zone")
        return {"type": "speed_zone", "zone": zone} if isinstance(zone, int) and zone > 0 else None
    if kind == "heart_rate":
        pair = _pair(step, "heart_rate")
        if pair and pair[0] > 100:  # FIT: values over 100 are bpm + 100, the others % of maximum
            return {"type": "hr", "low": round(pair[0] - 100), "high": round(pair[1] - 100)}
        if pair:
            return {"type": "hr_pct_max", "low": round(pair[0]), "high": round(pair[1])}
        zone = step.get("target_hr_zone")
        return {"type": "hr_zone", "zone": zone} if isinstance(zone, int) and zone > 0 else None
    if kind == "power":
        pair = _pair(step, "power")
        if pair and pair[0] > 1000:  # FIT: values over 1000 are watts + 1000, the others % of FTP
            return {"type": "power", "low": round(pair[0] - 1000), "high": round(pair[1] - 1000)}
        if pair:
            return {"type": "power_pct_ftp", "low": round(pair[0]), "high": round(pair[1])}
        zone = step.get("target_power_zone")
        return {"type": "power_zone", "zone": zone} if isinstance(zone, int) and zone > 0 else None
    return None


def read_steps(messages) -> list[dict]:
    """Decoded workout_step messages → [{"i", "name", "intensity", "target"}], by step number."""
    if not isinstance(messages, list):
        return []
    steps = []
    for message in messages[:MAX_STEPS]:
        if not isinstance(message, dict) or not isinstance(message.get("message_index"), int):
            continue
        name = message.get("wkt_step_name")
        steps.append({"i": message["message_index"] + 1, "name": name if isinstance(name, str) else None,
                      "intensity": intensity(message.get("intensity")), "target": _target(message)})
    return sorted(steps, key=lambda step: step["i"])


def steps_from_fit(data: bytes) -> dict[str, list]:
    """Only the workout and workout_step messages of an original FIT file (for libraries
    imported before these were kept). Empty when the file has none or cannot be read."""
    import fitparse
    try:
        fit = fitparse.FitFile(io.BytesIO(data), check_crc=False)
        return {key: [m.get_values() for m in fit.get_messages(key)] for key in ["workout", "workout_step"]}
    except Exception:
        return {}


def _in_target(target: dict | None, fields: list[str], rows: list[list], start: float, end: float, active) -> int | None:
    if not target or target["type"] not in SAMPLE_COLUMN or SAMPLE_COLUMN[target["type"]] not in fields:
        return None
    ti, vi = fields.index("t_s"), fields.index(SAMPLE_COLUMN[target["type"]])
    low, high = target["low"], target["high"]
    seen = inside = 0.0
    for row, following in zip(rows, rows[1:]):
        t0 = row[ti]
        if t0 >= end or following[ti] <= start or not valid(row[vi]):
            continue
        a, b = max(t0, start), min(following[ti], t0 + HOLD_S, end)
        span = overlap(a, b, active) if active else b - a
        if span <= 0:
            continue
        seen += span
        if low <= row[vi] <= high:
            inside += span
    window = overlap(start, end, active) if active else end - start
    if not window or seen < window / 2:
        return None
    return round(inside / seen * 100)


def executed_reps(workout: dict, fields: list[str], rows: list[list], active) -> dict | None:
    """Work repetitions of a structured workout, or None when the laps carry no step numbers."""
    source = workout.get("source_data") or {}
    laps = source.get("lap") or []
    if not isinstance(laps, list) or not any(isinstance(lap, dict) and isinstance(lap.get("wkt_step_index"), int) for lap in laps):
        return None
    steps = {step["i"]: step for step in read_steps(source.get("workout_step"))}
    start = parse_time(workout.get("ts"))
    name = next((w.get("wkt_name") for w in source.get("workout") or [] if isinstance(w, dict)), None)
    reps: list[dict[str, Any]] = []
    for number, lap in enumerate(laps, 1):
        if not isinstance(lap, dict) or not isinstance(lap.get("wkt_step_index"), int):
            continue
        step_number = lap["wkt_step_index"] + 1
        step = steps.get(step_number) or {}
        kind = step.get("intensity") or intensity(lap.get("intensity"))
        if kind not in WORK:
            continue
        seconds, metres = finite(lap.get("total_timer_time")), finite(lap.get("total_distance"))
        elapsed = finite(lap.get("total_elapsed_time")) or seconds
        lap_start = parse_time(lap.get("start_time"))
        target = step.get("target")
        pct = None
        if start and lap_start and elapsed and rows:
            offset = (lap_start - start).total_seconds()
            pct = _in_target(target, fields, rows, offset, offset + elapsed, active)
        speed = metres / seconds if metres and seconds else None
        reps.append({"rep": len(reps) + 1, "lap": number, "step": step_number, "name": step.get("name"),
                     "dur_s": round(seconds, 1) if seconds is not None else None,
                     "dist_m": round(metres, 1) if metres is not None else None,
                     "speed_mps": round(speed, 3) if speed else None,
                     "fc_avg": finite(lap.get("avg_heart_rate")), "power_avg": finite(lap.get("avg_power")),
                     "target": target, "in_target_pct": pct})
    used = {lap["wkt_step_index"] for lap in laps if isinstance(lap, dict) and isinstance(lap.get("wkt_step_index"), int)}
    return {"source": "workout_steps" if steps else "lap_step_numbers", "name": name if isinstance(name, str) else None,
            "steps_used": len(used), "reps": reps}
