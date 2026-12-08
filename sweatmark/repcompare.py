"""Planned repetitions against the repetitions the watch recorded.

A planned session with steps lists its work steps in order: every step of kind "active",
repeats expanded (5 × (3 min + 2 min recovery) gives 5 work steps). The workout matched to
that session (see training.py) gives its work laps, as structured.py reads them from a watch
that ran a structured workout. The two lists are paired in order, first with first.

For each pair:

* length_delta_pct compares the planned minutes (or distance) with the lap's moving time
  (or distance).
* on_target says whether the lap's average sits inside the planned target: pace for a pace
  target, average heart rate for a heart-rate target, average power for a power target.
  It is null when the step has no target or the lap has no such average.

These are averages of whole laps: a rep can be on target on average and still drift inside.
The watch's own share of time in target (in_target_pct) is passed through when present.
"""
from __future__ import annotations

from typing import Any

from .context import step_text

MAX_REPS = 200


def planned_work(steps: list[dict] | None) -> list[dict]:
    """The planned work steps of a session, in order, repeats expanded."""
    work: list[dict] = []
    for part in steps or []:
        inner = part["steps"] * part["repeat"] if "repeat" in part else [part]
        for step in inner:
            if step.get("kind", "active") == "active" and len(work) < MAX_REPS:
                work.append(step)
    return work


def _actual_value(kind: str, rep: dict) -> float | None:
    if kind == "pace":
        speed = rep.get("speed_mps")
        return round(1000 / speed, 1) if isinstance(speed, (int, float)) and speed > 0 else None
    value = rep.get("fc_avg" if kind == "hr" else "power_avg")
    return value if isinstance(value, (int, float)) and value > 0 else None


def _length_delta(step: dict, rep: dict) -> float | None:
    if step.get("minutes") is not None and isinstance(rep.get("dur_s"), (int, float)):
        planned, actual = step["minutes"] * 60, rep["dur_s"]
    elif step.get("distance_m") is not None and isinstance(rep.get("dist_m"), (int, float)):
        planned, actual = step["distance_m"], rep["dist_m"]
    else:
        return None
    return round((actual - planned) / planned * 100, 1)


def compare(steps: list[dict] | None, executed: dict | None) -> dict | None:
    """None when the session has no planned work steps. Otherwise the pairs, a count of the
    reps on target and, when the workout has no structured laps, a reason instead of pairs."""
    work = planned_work(steps)
    if not work:
        return None
    done = (executed or {}).get("reps") or []
    result: dict[str, Any] = {"planned_reps": len(work), "recorded_reps": len(done), "with_target": 0, "on_target": 0,
                              "reps": [], "reason": None}
    if not done:
        result["reason"] = "no_structured_laps"
        return result
    for number, step in enumerate(work, 1):
        rep = done[number - 1] if number <= len(done) else None
        target = step.get("target")
        entry: dict[str, Any] = {"rep": number, "planned": step_text(step), "step": step, "target": target, "lap": None,
                                 "dur_s": None, "dist_m": None, "actual": None, "length_delta_pct": None,
                                 "on_target": None, "in_target_pct": None}
        if target:
            result["with_target"] += 1
        if rep:
            entry.update(lap=rep.get("lap"), dur_s=rep.get("dur_s"), dist_m=rep.get("dist_m"),
                         length_delta_pct=_length_delta(step, rep), in_target_pct=rep.get("in_target_pct"))
            if target:
                value = _actual_value(target["type"], rep)
                entry["actual"] = value
                if value is not None:
                    entry["on_target"] = target["from"] <= value <= target["to"]
                    result["on_target"] += entry["on_target"]
        result["reps"].append(entry)
    return result
