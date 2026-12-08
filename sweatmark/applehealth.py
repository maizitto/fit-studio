"""Apple Health export (export.zip from the Health app, or its unzipped folder).

The export has one large export.xml with every sample of every type, and a GPX file per
workout route in workout-routes/. It is read as a stream, never loaded whole:

* Workouts come from <Workout>: sport, start and end, active duration (pauses excluded),
  distance, energy, heart rate and elevation from its statistics and metadata, and its pause
  and resume events (so time in zones and splits skip the pauses).
* Heart rate samples are the heart-rate records inside the workout's time, from any source.
  Distance and power samples are taken only from the same source as the workout (usually
  the watch), so the phone's own step distance is not added on top.
* The route comes from the workout's GPX file; its distance is measured from the points.
  Without a route, distance over time comes from the distance records.

Daily recovery values are read in the same pass (see _Daily): sleep, resting heart rate and
heart-rate variability. They are stored per day, without the names of the apps or devices.

Each workout is stored with a small archive in the same format (its <Workout> element, the
samples used and its route), so it can be exported or imported again on its own.
XML that declares entities is refused before parsing.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from array import array
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator
from xml.etree import ElementTree
from xml.sax.saxutils import quoteattr

from .formats import _haversine, gpx_points
from .importers import ImportProblem, from_messages, warning

EXPORT_NAME = "export.xml"
HEAD_BYTES = 1024 * 1024
MAX_ROUTE_BYTES = 32 * 1024 * 1024
HR = "HKQuantityTypeIdentifierHeartRate"
DISTANCES = {"HKQuantityTypeIdentifierDistanceWalkingRunning", "HKQuantityTypeIdentifierDistanceCycling",
             "HKQuantityTypeIdentifierDistanceSwimming"}
POWERS = {"HKQuantityTypeIdentifierRunningPower", "HKQuantityTypeIdentifierCyclingPower"}
KIND = {HR: 0, **{name: 1 for name in DISTANCES}, **{name: 2 for name in POWERS}}
METERS = {"m": 1.0, "km": 1000.0, "mi": 1609.344, "yd": 0.9144, "ft": 0.3048, "cm": 0.01}
KCAL = {"kcal": 1.0, "Cal": 1.0, "cal": 0.001, "kJ": 1 / 4.184, "J": 1 / 4184}
SECONDS = {"s": 1.0, "min": 60.0, "hr": 3600.0, "h": 3600.0}
SPORTS = {"Running": "running", "Cycling": "cycling", "Walking": "walking", "Hiking": "hiking",
          "Swimming": "swimming", "TraditionalStrengthTraining": "strength_training",
          "FunctionalStrengthTraining": "functional_strength_training", "HighIntensityIntervalTraining": "hiit",
          "Other": "other", "MixedCardio": "mixed_cardio", "CrossTraining": "cross_training"}
PAUSE = {"HKWorkoutEventTypePause", "HKWorkoutEventTypeMotionPaused"}
RESUME = {"HKWorkoutEventTypeResume", "HKWorkoutEventTypeMotionResumed"}


class _Source:
    """The export as a ZIP or as an unzipped folder."""

    def __init__(self, archive: zipfile.ZipFile | None = None, folder: Path | None = None):
        self.archive, self.folder = archive, folder
        if archive is not None:
            names = [info.filename for info in archive.infolist() if not info.is_dir()]
        else:
            assert folder is not None
            names = [path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()]
        self.export = next((name for name in names if PurePosixPath(name).name == EXPORT_NAME), None)
        self.routes = {PurePosixPath(name).name: name for name in names if "workout-routes/" in name and name.lower().endswith(".gpx")}

    def open(self, name: str):
        if self.archive is not None:
            return self.archive.open(name)
        assert self.folder is not None
        return open(self.folder / name, "rb")

    def size(self, name: str) -> int:
        if self.archive is not None:
            return self.archive.getinfo(name).file_size
        assert self.folder is not None
        return (self.folder / name).stat().st_size


def is_export(archive: zipfile.ZipFile) -> bool:
    return any(PurePosixPath(info.filename).name == EXPORT_NAME for info in archive.infolist())


def is_export_folder(folder: Path) -> bool:
    if not (folder / EXPORT_NAME).is_file():
        return False
    with open(folder / EXPORT_NAME, "rb") as handle:
        return b"<HealthData" in handle.read(HEAD_BYTES)


def _offset(text: str) -> timezone:
    sign = -1 if text[0] == "-" else 1
    return timezone(sign * timedelta(hours=int(text[1:3]), minutes=int(text[3:5])))


_OFFSETS: dict[str, timezone] = {}


def apple_time(text: str | None) -> float | None:
    """'2024-05-01 07:30:00 +0200' → seconds since the epoch."""
    if not text or len(text) < 25:
        return None
    try:
        zone = _OFFSETS.get(text[20:25])
        if zone is None:
            zone = _OFFSETS[text[20:25]] = _offset(text[20:25])
        return datetime.fromisoformat(text[:19]).replace(tzinfo=zone).timestamp()
    except (ValueError, IndexError):
        return None


def _number(text: str | None) -> float | None:
    try:
        value = float(text) if text is not None else None
    except ValueError:
        return None
    return value if value is not None and value == value and abs(value) != float("inf") else None


def _quantity(text: str | None, table: dict[str, float]) -> float | None:
    """'1234 cm' → value in the table's unit."""
    match = re.match(r"^\s*([-\d.]+)\s*([A-Za-z]+)\s*$", text or "")
    if not match or match.group(2) not in table:
        return None
    value = _number(match.group(1))
    return value * table[match.group(2)] if value is not None else None


def sport_name(activity: str | None, indoor: bool) -> str:
    name = (activity or "").removeprefix("HKWorkoutActivityType") or "Other"
    sport = SPORTS.get(name) or re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    if indoor and sport == "running":
        return "treadmill_running"
    if indoor and sport == "cycling":
        return "indoor_cycling"
    return sport


def _check_head(source: _Source):
    with source.open(source.export) as handle:  # type: ignore[arg-type]
        head = handle.read(HEAD_BYTES)
    marker = head.find(b"<HealthData")
    if marker < 0:
        raise ImportProblem("export.xml is not an Apple Health export.")
    if b"<!ENTITY" in head[:marker]:
        raise ImportProblem("This Apple Health export declares entities and is not read.")


def _elements(source: _Source) -> Iterator[ElementTree.Element]:
    """Direct children of <HealthData>, one at a time, cleared after use."""
    with source.open(source.export) as handle:  # type: ignore[arg-type]
        depth, root = 0, None
        try:
            for event, element in ElementTree.iterparse(handle, events=("start", "end")):
                if event == "start":
                    depth += 1
                    if root is None:
                        root = element
                    continue
                depth -= 1
                if depth == 1:
                    yield element
                    assert root is not None
                    root.clear()
        except ElementTree.ParseError as error:
            raise ImportProblem("Unreadable Apple Health export: export.xml is not valid XML.") from error


def _workout(element) -> dict | None:
    start, end = apple_time(element.get("startDate")), apple_time(element.get("endDate"))
    if start is None or end is None or end <= start:
        return None
    meta = {item.get("key"): item.get("value") for item in element if item.tag == "MetadataEntry"}
    indoor = meta.get("HKIndoorWorkout") == "1"
    stats: dict[str, dict] = {}
    for item in element:
        if item.tag == "WorkoutStatistics" and item.get("type"):
            stats[item.get("type")] = dict(item.attrib)
    duration = _number(element.get("duration"))
    duration = duration * SECONDS.get(element.get("durationUnit") or "min", 60.0) if duration is not None else None
    distance = None
    for kind in DISTANCES:
        if kind in stats and _number(stats[kind].get("sum")) is not None:
            distance = _number(stats[kind]["sum"]) * METERS.get(stats[kind].get("unit") or "km", 1000.0)  # type: ignore[operator]
            break
    if distance is None and _number(element.get("totalDistance")) is not None:
        distance = _number(element.get("totalDistance")) * METERS.get(element.get("totalDistanceUnit") or "km", 1000.0)  # type: ignore[operator]
    energy = None
    active = stats.get("HKQuantityTypeIdentifierActiveEnergyBurned")
    if active and _number(active.get("sum")) is not None:
        energy = _number(active["sum"]) * KCAL.get(active.get("unit") or "kcal", 1.0)  # type: ignore[operator]
    elif _number(element.get("totalEnergyBurned")) is not None:
        energy = _number(element.get("totalEnergyBurned")) * KCAL.get(element.get("totalEnergyBurnedUnit") or "kcal", 1.0)  # type: ignore[operator]
    heart = stats.get(HR, {})
    power = next((stats[k] for k in POWERS if k in stats), {})
    events = []
    for item in element:
        if item.tag == "WorkoutEvent" and item.get("type") in PAUSE | RESUME:
            moment = apple_time(item.get("date"))
            if moment is not None and start <= moment <= end:
                events.append((moment, "stop" if item.get("type") in PAUSE else "start"))
    routes = [ref.get("path") for route in element if route.tag == "WorkoutRoute"
              for ref in route if ref.tag == "FileReference" and ref.get("path")]
    return {"sport": sport_name(element.get("workoutActivityType"), indoor), "start": start, "end": end,
            "duration": duration, "distance": distance, "energy": energy,
            "hr_avg": _number(heart.get("average")), "hr_max": _number(heart.get("maximum")),
            "power_avg": _number(power.get("average")),
            "ascent": _quantity(meta.get("HKElevationAscended"), METERS),
            "pool": _quantity(meta.get("HKLapLength"), METERS), "source": element.get("sourceName") or "",
            "events": sorted(events), "routes": routes, "xml": ElementTree.tostring(element, encoding="utf-8")}


class _Samples:
    """Heart-rate, distance and power records in compact arrays."""

    def __init__(self):
        self.start, self.end, self.value = array("d"), array("d"), array("d")
        self.kind, self.source = array("B"), array("H")
        self.sources: dict[str, int] = {}

    def add(self, element):
        kind = KIND.get(element.get("type"))
        if kind is None:
            return
        start, value = apple_time(element.get("startDate")), _number(element.get("value"))
        if start is None or value is None:
            return
        end = apple_time(element.get("endDate")) or start
        if kind == 1:
            value *= METERS.get(element.get("unit") or "km", 1000.0)
        name = element.get("sourceName") or ""
        if name not in self.sources:
            if len(self.sources) >= 65535:
                return
            self.sources[name] = len(self.sources)
        self.start.append(start)
        self.end.append(end)
        self.value.append(value)
        self.kind.append(kind)
        self.source.append(self.sources[name])


SLEEP = "HKCategoryTypeIdentifierSleepAnalysis"
ASLEEP = {"HKCategoryValueSleepAnalysisAsleep", "HKCategoryValueSleepAnalysisAsleepUnspecified",
          "HKCategoryValueSleepAnalysisAsleepCore", "HKCategoryValueSleepAnalysisAsleepDeep",
          "HKCategoryValueSleepAnalysisAsleepREM"}
AWAKE = "HKCategoryValueSleepAnalysisAwake"
RESTING_HR = "HKQuantityTypeIdentifierRestingHeartRate"
HRV_SDNN = "HKQuantityTypeIdentifierHeartRateVariabilitySDNN"
NIGHT_SHIFT = timedelta(hours=6)  # sleep ending after 18:00 counts for the next day
MAX_SLEEP_MIN = 24 * 60
DAILY_RULE = ("Sleep: minutes asleep (core, deep, REM or unspecified; in bed is not counted), "
              "overlapping records from different apps counted once, minus the time any of them marks awake; a night counts for the day it ends, "
              "and sleep ending after 18:00 counts for the next day. Resting heart rate: mean of the day's values. "
              "HRV: mean of the day's SDNN values in ms (Apple's measure, not RMSSD). Days use the time zone "
              "written in each record.")


class _Daily:
    """Sleep intervals, resting heart rate and HRV (SDNN) values, by local day."""

    def __init__(self):
        self.sleep: dict[str, list[tuple[float, float]]] = {}
        self.awake: dict[str, list[tuple[float, float]]] = {}
        self.values: dict[tuple[str, str], list[float]] = {}

    def add(self, element) -> bool:
        kind = element.get("type")
        if kind == SLEEP:
            value = element.get("value")
            target = self.sleep if value in ASLEEP else self.awake if value == AWAKE else None
            if target is not None:
                start, end, text = apple_time(element.get("startDate")), apple_time(element.get("endDate")), element.get("endDate") or ""
                if start is not None and end is not None and end > start:
                    day = (datetime.fromisoformat(text[:19]) + NIGHT_SHIFT).date().isoformat()
                    target.setdefault(day, []).append((start, end))
            return True
        if kind in (RESTING_HR, HRV_SDNN):
            value, text = _number(element.get("value")), element.get("startDate") or ""
            if value is not None and value > 0 and apple_time(text) is not None:
                self.values.setdefault((text[:10], "resting_hr" if kind == RESTING_HR else "hrv_sdnn_ms"), []).append(value)
            return True
        return False

    @staticmethod
    def _merged(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
        merged: list[tuple[float, float]] = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return merged

    def days(self) -> list[dict]:
        result: dict[str, dict[str, Any]] = {}
        for day, intervals in self.sleep.items():
            asleep, awake = self._merged(intervals), self._merged(self.awake.get(day, []))
            total = sum(end - start for start, end in asleep)
            # Time one source marks awake is not sleep, even when another source's coarser record covers it.
            total -= sum(max(0.0, min(a_end, w_end) - max(a_start, w_start)) for a_start, a_end in asleep for w_start, w_end in awake)
            result.setdefault(day, {})["sleep_min"] = round(min(max(total, 0) / 60, MAX_SLEEP_MIN))
        for (day, key), values in self.values.items():
            result.setdefault(day, {})[key] = round(sum(values) / len(values), 1)
        return [{"day": day, "sleep_min": v.get("sleep_min"), "resting_hr": v.get("resting_hr"),
                 "hrv_sdnn_ms": v.get("hrv_sdnn_ms")} for day, v in sorted(result.items())]


def read_export(source: _Source, daily: _Daily | None = None) -> tuple[list[dict], _Samples]:
    if source.export is None:
        raise ImportProblem("No export.xml in this Apple Health export.")
    _check_head(source)
    workouts, samples = [], _Samples()
    for element in _elements(source):
        if element.tag == "Record":
            if daily is None or not daily.add(element):
                samples.add(element)
        elif element.tag == "Workout":
            found = _workout(element)
            if found:
                workouts.append(found)
    return workouts, samples


def _assign(workouts: list[dict], samples: _Samples):
    """Attach each sample to the workout whose time contains it."""
    order = sorted(range(len(workouts)), key=lambda i: workouts[i]["start"])
    starts = [workouts[i]["start"] for i in order]
    for workout in workouts:
        workout["hr"], workout["dist"], workout["power"] = [], [], []
    source_ids = samples.sources
    for k in range(len(samples.start)):
        t = samples.start[k]
        index = bisect_right(starts, t) - 1
        # Workouts rarely overlap; check the latest few that started before t.
        for position in range(index, max(-1, index - 3), -1):
            workout = workouts[order[position]]
            if not workout["start"] <= t <= workout["end"]:
                continue
            kind = samples.kind[k]
            if kind == 0:
                workout["hr"].append((t, samples.value[k]))
            elif samples.source[k] == source_ids.get(workout["source"]):
                if kind == 1:
                    workout["dist"].append((samples.start[k], samples.end[k], samples.value[k]))
                else:
                    workout["power"].append((t, samples.value[k]))
            break


def _route(source: _Source, workout: dict) -> tuple[list[dict], list[tuple[str, bytes]]]:
    points, files = [], []
    for path in workout["routes"]:
        name = source.routes.get(PurePosixPath(path).name)
        if not name or source.size(name) > MAX_ROUTE_BYTES:
            continue
        with source.open(name) as handle:
            raw = handle.read()
        try:
            found = gpx_points(raw)
        except ImportProblem:
            continue
        points += [p for p in found if workout["start"] - 60 <= p["timestamp"].timestamp() <= workout["end"] + 60]
        files.append((PurePosixPath(name).name, raw))
    points.sort(key=lambda p: p["timestamp"])
    return points, files


def _apple_date(t: float, zone) -> str:
    return datetime.fromtimestamp(t, zone).strftime("%Y-%m-%d %H:%M:%S %z")


def _original(workout: dict, files: list[tuple[str, bytes]]) -> bytes:
    """A small Apple Health export with only this workout, the samples used and its route."""
    zone = timezone.utc
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<HealthData>"]
    source = quoteattr(workout["source"])
    for t, value in workout["hr"]:
        stamp = _apple_date(t, zone)
        lines.append(f'<Record type="{HR}" sourceName={source} unit="count/min" startDate="{stamp}" endDate="{stamp}" value="{value:g}"/>')
    for start, end, meters in workout["dist"]:
        lines.append(f'<Record type="HKQuantityTypeIdentifierDistanceWalkingRunning" sourceName={source} unit="m" '
                     f'startDate="{_apple_date(start, zone)}" endDate="{_apple_date(end, zone)}" value="{meters:g}"/>')
    for t, watts in workout["power"]:
        stamp = _apple_date(t, zone)
        lines.append(f'<Record type="HKQuantityTypeIdentifierRunningPower" sourceName={source} unit="W" '
                     f'startDate="{stamp}" endDate="{stamp}" value="{watts:g}"/>')
    body = "\n".join(lines).encode() + b"\n" + workout["xml"] + b"\n</HealthData>\n"
    buffer = io.BytesIO()
    # Fixed dates inside the archive: the same workout always gives the same bytes.
    moment = datetime.fromtimestamp(workout["start"], timezone.utc)
    fixed = (moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second)
    members = [(f"apple_health_export/{EXPORT_NAME}", body)] + [(f"apple_health_export/workout-routes/{n}", r) for n, r in files]
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for member, raw in members:
            archive.writestr(zipfile.ZipInfo(member, date_time=fixed), raw, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def to_workout(workout: dict, route: list[dict], filename: str, digest: str) -> dict:
    start = datetime.fromtimestamp(workout["start"], timezone.utc)
    rows: dict[int, dict[str, Any]] = {}

    def row(t: float) -> dict:
        key = int(round(t))
        return rows.setdefault(key, {"timestamp": datetime.fromtimestamp(key, timezone.utc)})

    distance = 0.0
    for i, point in enumerate(route):
        if i:
            distance += _haversine((route[i - 1]["lat"], route[i - 1]["lon"]), (point["lat"], point["lon"]))
        entry = row(point["timestamp"].timestamp())
        entry.update(position_lat=point["lat"], position_long=point["lon"], altitude=point["ele"], distance=round(distance, 1))
    if not route and workout["dist"]:
        total = 0.0
        row(workout["dist"][0][0]).setdefault("distance", 0.0)
        for _, end, meters in sorted(workout["dist"], key=lambda item: item[1]):
            total += meters
            row(end)["distance"] = round(total, 1)
    for t, bpm in workout["hr"]:
        row(t)["heart_rate"] = bpm
    for t, watts in workout["power"]:
        row(t)["power"] = watts
    records = [rows[key] for key in sorted(rows)]
    with_distance = [r for r in records if r.get("distance") is not None]
    for i, record in enumerate(with_distance):  # speed over the neighbouring distance samples
        a, b = with_distance[max(0, i - 1)], with_distance[min(len(with_distance) - 1, i + 1)]
        seconds = (b["timestamp"] - a["timestamp"]).total_seconds()
        record["speed"] = round((b["distance"] - a["distance"]) / seconds, 3) if seconds > 0 else None
    heart = [bpm for _, bpm in workout["hr"]]
    events = [{"event": "timer", "event_type": "start", "timestamp": start}]
    events += [{"event": "timer", "event_type": kind, "timestamp": datetime.fromtimestamp(t, timezone.utc)}
               for t, kind in workout["events"]]
    session = {"sport": workout["sport"], "start_time": start, "total_timer_time": workout["duration"],
               "total_elapsed_time": workout["end"] - workout["start"], "total_distance": workout["distance"],
               "avg_heart_rate": workout["hr_avg"] if workout["hr_avg"] is not None else (sum(heart) / len(heart) if heart else None),
               "max_heart_rate": workout["hr_max"] if workout["hr_max"] is not None else (max(heart) if heart else None),
               "total_calories": workout["energy"], "total_ascent": workout["ascent"], "avg_power": workout["power_avg"],
               "pool_length": workout["pool"]}
    result = from_messages(session, [], records, [], filename, digest, "apple_health", events)
    quality = result["quality"]
    quality.update({"duration_basis": "apple_health_duration",
                    "hr_summary_basis": "apple_health_statistics" if workout["hr_avg"] is not None else "mean_of_samples",
                    "distance_basis": "workout_statistics", "samples_basis": "route_and_health_records"})
    if route:
        quality["warnings"].append(warning("apple_route", "Distance over time is measured from the route; the total is Apple's.", "info"))
    if not workout["hr"]:
        quality["warnings"].append(warning("apple_no_hr", "No heart-rate records were found inside this workout's time.", "info"))
    return result


def apple_items(source: _Source, on_daily=None) -> Iterator[tuple[str, bytes | ImportProblem, list[dict] | None]]:
    """(stored file name, original bytes or problem, parsed workouts) for each workout in the export.
    on_daily, when given, receives the daily recovery values (_Daily.days) before any workout."""
    daily = _Daily() if on_daily else None
    workouts, samples = read_export(source, daily)
    days = daily.days() if daily else []
    if days:
        on_daily(days)
    if not workouts:
        if days:
            return
        raise ImportProblem("This Apple Health export contains no workouts.")
    _assign(workouts, samples)
    del samples
    for workout in sorted(workouts, key=lambda w: w["start"]):
        local = datetime.fromtimestamp(workout["start"]).strftime("%Y-%m-%d-%H%M")
        name = f"apple-health-{local}-{workout['sport']}.zip"
        try:
            route, files = _route(source, workout)
            raw = _original(workout, files)
            digest = hashlib.sha256(raw).hexdigest()
            parsed = to_workout(workout, route, name, digest)
        except ImportProblem as problem:
            yield name, problem, None
            continue
        yield name, raw, [parsed]


def zip_items(archive: zipfile.ZipFile, on_daily=None):
    return apple_items(_Source(archive=archive), on_daily)


def folder_items(folder: Path, on_daily=None):
    return apple_items(_Source(folder=folder), on_daily)
