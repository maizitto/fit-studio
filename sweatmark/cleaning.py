"""Measurement errors that are left out of analysis, never corrected or filled in.

Rules (shown to the athlete and to assistants):

* Heart-rate spike: a value outside 30-230 bpm, or more than 25 bpm away from the median of
  the other values within 10 seconds (at least 3 of them). Typical of a chest strap losing
  contact or a wrist sensor locking onto cadence for a moment.
* Distance jump: two consecutive distance samples that imply a speed above what the sport
  allows (running 12 m/s, cycling 30 m/s, walking 5 m/s, others 30 m/s). Usually a GPS jump.
  A best effort is never measured across a jump.

The stored workout keeps every original value; these rules only decide what the analysis uses.
"""
from __future__ import annotations

import statistics

HR_LOW, HR_HIGH = 30, 230
HR_WINDOW_S = 10
HR_MAX_DEVIATION = 25
HR_MIN_NEIGHBOURS = 3
MAX_SPEED_MPS = {"running": 12.0, "trail_running": 12.0, "treadmill_running": 12.0, "walking": 5.0, "hiking": 5.0,
                 "cycling": 30.0, "indoor_cycling": 30.0, "mountain_biking": 30.0, "road_biking": 30.0}
DEFAULT_MAX_SPEED = 30.0


def hr_spikes(points: list[tuple[float, float]]) -> set[int]:
    """Indices of heart-rate samples to ignore. points: (seconds, bpm), sorted by time."""
    bad = {i for i, (_, bpm) in enumerate(points) if not HR_LOW <= bpm <= HR_HIGH}
    low = high = 0
    for i, (t, bpm) in enumerate(points):
        if i in bad:
            continue
        while points[low][0] < t - HR_WINDOW_S:
            low += 1
        while high + 1 < len(points) and points[high + 1][0] <= t + HR_WINDOW_S:
            high += 1
        neighbours = [points[k][1] for k in range(low, high + 1) if k != i and k not in bad]
        if len(neighbours) >= HR_MIN_NEIGHBOURS and abs(bpm - statistics.median(neighbours)) > HR_MAX_DEVIATION:
            bad.add(i)
    return bad


def max_speed(sport: str | None) -> float:
    return MAX_SPEED_MPS.get(sport or "", DEFAULT_MAX_SPEED)


def distance_segments(points: list[tuple[float, float]], sport: str | None) -> tuple[list[list[tuple[float, float]]], int]:
    """Split (seconds, metres) points wherever consecutive samples imply an impossible speed.
    Returns the segments and the number of jumps found."""
    limit = max_speed(sport)
    segments: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    jumps = 0
    for point in points:
        if current:
            dt, dd = point[0] - current[-1][0], point[1] - current[-1][1]
            if dt > 0 and dd / dt > limit:
                jumps += 1
                segments.append(current)
                current = []
        current.append(point)
    if current:
        segments.append(current)
    return [segment for segment in segments if len(segment) >= 2], jumps
