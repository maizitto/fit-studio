"""Possible duplicates: two recordings of the same session, for example one from the watch and
one from another app, or the same workout exported twice with slightly different totals.

Workout ids come from the content (sport, start, distance, duration), so near-identical
recordings are stored as two workouts. They are flagged, never merged or deleted: the athlete
removes one, marks one as not counted (it stays in the library but leaves totals, load, gear
distance, records and trends), or says they are not duplicates. The rule is simple and visible: same sport,
starts at most 2 minutes apart, distance within 3% (or both without distance) and duration
within 10% when both have one.
"""
from __future__ import annotations

from datetime import datetime

START_S = 120
DISTANCE_TOLERANCE = 0.03
DURATION_TOLERANCE = 0.10
MAX_DISMISSED = 2000
RULE = ("Same sport, starts at most 2 minutes apart, distance within 3% (or both without distance), "
        "duration within 10%.")


def pair_key(first: str, second: str) -> str:
    return "|".join(sorted((first, second)))


def _seconds(ts: str) -> float | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _close(a, b, tolerance: float) -> bool | None:
    """True/False when both values exist, None when either is missing."""
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)) or a <= 0 or b <= 0:
        return None
    return abs(a - b) / max(a, b) <= tolerance


def similar(a: dict, b: dict) -> bool:
    if a.get("sport") != b.get("sport"):
        return False
    first, second = a.get("session") or {}, b.get("session") or {}
    distance = _close(first.get("dist_m"), second.get("dist_m"), DISTANCE_TOLERANCE)
    if distance is False:
        return False
    if distance is None and (first.get("dist_m") or second.get("dist_m")):
        return False  # one has a distance, the other does not
    return _close(first.get("dur_s"), second.get("dur_s"), DURATION_TOLERANCE) is not False


def possible_duplicates(summaries: list[dict], dismissed: set[str] | None = None,
                        excluded: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Workout id → ids of other workouts that look like the same session. Workouts already
    marked as not counted are settled and left out."""
    dismissed, excluded = dismissed or set(), excluded or {}
    timed = sorted(((t, s) for s in summaries if s["id"] not in excluded and (t := _seconds(s.get("ts", ""))) is not None),
                   key=lambda item: item[0])
    found: dict[str, list[str]] = {}
    for index, (start, item) in enumerate(timed):
        for other_start, other in timed[index + 1:]:
            if other_start - start > START_S:
                break
            if similar(item, other) and pair_key(item["id"], other["id"]) not in dismissed:
                found.setdefault(item["id"], []).append(other["id"])
                found.setdefault(other["id"], []).append(item["id"])
    return found


def dismissed_pairs(store) -> set[str]:
    value = store.setting("not_duplicates", [])
    return {key for key in value if isinstance(key, str)} if isinstance(value, list) else set()


def dismiss(store, first: str, second: str) -> None:
    """Remember that two workouts are not duplicates."""
    pairs = sorted(dismissed_pairs(store) | {pair_key(first, second)})
    store.set_setting("not_duplicates", pairs[-MAX_DISMISSED:])


def flagged(store, items: list[dict] | None = None) -> dict[str, list[str]]:
    return possible_duplicates(store.summaries() if items is None else items, dismissed_pairs(store), store.excluded_duplicates())


def exclude(store, workout_id: str, kept_id: str) -> None:
    """Leave workout_id out of every count; kept_id is the recording that stays counted."""
    store.set_setting("excluded_duplicates", store.excluded_duplicates() | {workout_id: kept_id})


def count_again(store, workout_id: str) -> bool:
    excluded = store.excluded_duplicates()
    if workout_id not in excluded:
        return False
    del excluded[workout_id]
    store.set_setting("excluded_duplicates", excluded)
    return True


def duplicates_of(store, workout_id: str) -> list[dict]:
    """The possible duplicates of one workout, with what is needed to tell them apart."""
    items = store.summaries()
    twins = flagged(store, items).get(workout_id, [])
    if not twins:
        return []
    by_id = {item["id"]: item for item in items}
    start = _seconds(by_id[workout_id]["ts"]) or 0
    result = []
    for other_id in twins:
        other = by_id[other_id]
        session = other.get("session") or {}
        result.append({"id": other_id, "start": other["ts"], "start_delta_s": round((_seconds(other["ts"]) or 0) - start),
                       "dist_m": session.get("dist_m"), "dur_s": session.get("dur_s"), "fc_avg": session.get("fc_avg"),
                       "file": (other.get("provenance") or {}).get("file"), "rule": RULE})
    return result
