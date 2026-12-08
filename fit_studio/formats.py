"""GPX, TCX, gzip and ZIP archives (such as a Strava bulk export).

GPX and TCX are converted into the same session, lap and record messages a FIT file gives,
then normalized by importers.from_messages, so the rules stay the same for every format.
What a format does not record stays null: GPX has no timer (active time is the elapsed time,
pauses included) and no laps; its distance is measured from the track points.
XML with a DOCTYPE or entities is refused before parsing.
"""
from __future__ import annotations

import csv
import gzip
import io
import math
import zipfile
from datetime import timedelta
from pathlib import PurePosixPath
from xml.etree import ElementTree

from .importers import ImportProblem, from_messages, parse_time, warning

MAX_MEMBER_BYTES = 32 * 1024 * 1024
MAX_GZIP_BYTES = 64 * 1024 * 1024
MAX_MEMBERS = 20_000
MEMBER_SUFFIXES = {".fit", ".gpx", ".tcx", ".json", ".jsonl", ".ndjson"}
TCX_SPORTS = {"running": "running", "biking": "cycling", "other": "other"}
EARTH_RADIUS_M = 6_371_008.8


def _xml(data: bytes, label: str):
    head = data[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in data.lower():
        raise ImportProblem(f"This {label} file declares a DOCTYPE or entities and is not read.")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ImportProblem(f"Unreadable {label} file: the XML is not valid.") from error


def _local(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _child(element, *names):
    """The first descendant along a path of local names, ignoring namespaces."""
    for name in names:
        if element is None:
            return None
        element = next((child for child in element if _local(child) == name), None)
    return element


def _float(element, *names):
    found = _child(element, *names) if names else element
    if found is None or found.text is None:
        return None
    try:
        value = float(found.text.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _find_extension(element, name):
    """A value inside <Extensions> or <extensions>, whatever the vendor namespace."""
    for child in element.iter():
        if _local(child) == name and child.text and child.text.strip():
            try:
                value = float(child.text.strip())
                return value if math.isfinite(value) else None
            except ValueError:
                return None
    return None


def _haversine(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, h)))


def _weighted_mean(pairs):
    pairs = [(value, weight) for value, weight in pairs if value is not None and weight]
    total = sum(weight for _, weight in pairs)
    return sum(value * weight for value, weight in pairs) / total if total else None


def parse_tcx(data: bytes, filename: str, digest: str, sport_hint: str | None = None) -> list[dict]:
    root = _xml(data, "TCX")
    activities = [element for element in root.iter() if _local(element) == "Activity"]
    if not activities:
        raise ImportProblem("No activity found in the TCX file.")
    result = []
    for activity in activities:
        sport = TCX_SPORTS.get((activity.get("Sport") or "other").lower(), "other")
        if sport == "other" and sport_hint:
            sport = sport_hint
        laps, records = [], []
        for lap in (child for child in activity if _local(child) == "Lap"):
            start = parse_time(lap.get("StartTime"))
            seconds = _float(lap, "TotalTimeSeconds")
            points = [p for p in lap.iter() if _local(p) == "Trackpoint"]
            for point in points:
                time = _child(point, "Time")
                records.append({"timestamp": parse_time((time.text or "").strip()) if time is not None else None,
                                "position_lat": _float(point, "Position", "LatitudeDegrees"),
                                "position_long": _float(point, "Position", "LongitudeDegrees"),
                                "altitude": _float(point, "AltitudeMeters"), "distance": _float(point, "DistanceMeters"),
                                "heart_rate": _float(point, "HeartRateBpm", "Value"),
                                "cadence": _float(point, "Cadence") if _float(point, "Cadence") is not None else _find_extension(point, "RunCadence"),
                                "speed": _find_extension(point, "Speed"), "power": _find_extension(point, "Watts")})
            end = start + timedelta(seconds=seconds) if start and seconds is not None else None
            laps.append({"start_time": start, "timestamp": end, "total_timer_time": seconds,
                         "total_distance": _float(lap, "DistanceMeters"), "avg_heart_rate": _float(lap, "AverageHeartRateBpm", "Value"),
                         "max_heart_rate": _float(lap, "MaximumHeartRateBpm", "Value"), "total_calories": _float(lap, "Calories"),
                         "avg_cadence": _float(lap, "Cadence"), "avg_power": _find_extension(lap, "AvgWatts")})
        records = [r for r in records if r["timestamp"] is not None]
        start = parse_time((_child(activity, "Id").text or "").strip()) if _child(activity, "Id") is not None else None
        start = start or (laps[0]["start_time"] if laps else None) or (records[0]["timestamp"] if records else None)
        if start is None:
            raise ImportProblem("The TCX activity has no start time.")
        timer = sum(l["total_timer_time"] for l in laps if l["total_timer_time"] is not None) if laps else None
        distance = sum(l["total_distance"] for l in laps if l["total_distance"] is not None) if any(l["total_distance"] is not None for l in laps) else None
        if distance is None and records and records[-1]["distance"] is not None:
            distance = records[-1]["distance"]
        last = max([r["timestamp"] for r in records] + [l["timestamp"] for l in laps if l["timestamp"]], default=None)
        session = {"sport": sport, "start_time": start, "total_timer_time": timer or None,
                   "total_elapsed_time": (last - start).total_seconds() if last else None, "total_distance": distance,
                   "avg_heart_rate": _weighted_mean((l["avg_heart_rate"], l["total_timer_time"]) for l in laps),
                   "max_heart_rate": max((l["max_heart_rate"] for l in laps if l["max_heart_rate"] is not None), default=None),
                   "total_calories": sum(l["total_calories"] for l in laps if l["total_calories"] is not None) or None,
                   "avg_power": _weighted_mean((l["avg_power"], l["total_timer_time"]) for l in laps)}
        workout = from_messages(session, laps, records, [], filename, digest, "tcx")
        workout["quality"]["hr_summary_basis"] = "lap_time_weighted_mean"
        result.append(workout)
    return result


def gpx_track_points(track) -> list[dict]:
    """Timed points of one <trk>, with optional heart rate, cadence, power and speed extensions."""
    points = []
    for point in (p for p in track.iter() if _local(p) == "trkpt"):
        time = _child(point, "time")
        moment = parse_time(time.text.strip()) if time is not None and time.text else None
        try:
            lat, lon = float(point.get("lat")), float(point.get("lon"))
        except (TypeError, ValueError):
            continue
        if moment is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        points.append({"timestamp": moment, "lat": lat, "lon": lon, "ele": _float(point, "ele"),
                       "hr": _find_extension(point, "hr"), "cad": _find_extension(point, "cad"),
                       "power": _float(point, "power") if _child(point, "power") is not None else _find_extension(point, "power")})
    points.sort(key=lambda p: p["timestamp"])
    return points


def gpx_points(data: bytes) -> list[dict]:
    """All timed points of a GPX file (every track), sorted by time."""
    root = _xml(data, "GPX")
    points = [point for track in root.iter() if _local(track) == "trk" for point in gpx_track_points(track)]
    points.sort(key=lambda p: p["timestamp"])
    return points


def parse_gpx(data: bytes, filename: str, digest: str, sport_hint: str | None = None) -> list[dict]:
    root = _xml(data, "GPX")
    tracks = [element for element in root.iter() if _local(element) == "trk"]
    if not tracks:
        raise ImportProblem("No track found in the GPX file.")
    result = []
    for track in tracks:
        points = gpx_track_points(track)
        if len(points) < 2:
            if any(_local(p) == "trkpt" and p.get("lat") is None for p in track.iter()):
                raise ImportProblem("The GPX track has times but no coordinates, as some apps write for pool swims: "
                                    "import the .fit file of the same workout instead.")
            raise ImportProblem("The GPX track has fewer than two timed points.")
        distance, records = 0.0, []
        for i, point in enumerate(points):
            if i:
                distance += _haversine((points[i - 1]["lat"], points[i - 1]["lon"]), (point["lat"], point["lon"]))
            records.append({"timestamp": point["timestamp"], "position_lat": point["lat"], "position_long": point["lon"],
                            "altitude": point["ele"], "distance": round(distance, 1), "heart_rate": point["hr"],
                            "cadence": point["cad"], "power": point["power"]})
        for i, record in enumerate(records):  # speed over the neighbouring points
            a, b = records[max(0, i - 1)], records[min(len(records) - 1, i + 1)]
            seconds = (b["timestamp"] - a["timestamp"]).total_seconds()
            record["speed"] = round((b["distance"] - a["distance"]) / seconds, 3) if seconds > 0 else None
        elapsed = (points[-1]["timestamp"] - points[0]["timestamp"]).total_seconds()
        heart = [p["hr"] for p in points if p["hr"]]
        kind = _child(track, "type")
        sport = (kind.text.strip() if kind is not None and kind.text and not kind.text.strip().isdigit() else None) or sport_hint or "unknown"
        session = {"sport": sport, "start_time": points[0]["timestamp"], "total_timer_time": elapsed, "total_elapsed_time": elapsed,
                   "total_distance": round(distance, 1), "avg_heart_rate": sum(heart) / len(heart) if heart else None,
                   "max_heart_rate": max(heart) if heart else None,
                   "avg_power": _weighted_mean((p["power"], 1) for p in points)}
        workout = from_messages(session, [], records, [], filename, digest, "gpx")
        workout["quality"].update({"duration_basis": "gpx_elapsed_time", "hr_summary_basis": "mean_of_samples",
                                   "distance_basis": "track_points"})
        workout["quality"]["warnings"].append(warning(
            "gpx_no_timer", "GPX has no timer: active time is the elapsed time, pauses included. Distance is measured from the track.", "info"))
        result.append(workout)
    return result


def gunzip(data: bytes, filename: str) -> tuple[bytes, str]:
    inner = filename[:-3] if filename.lower().endswith(".gz") else filename
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
            raw = handle.read(MAX_GZIP_BYTES + 1)
    except (OSError, EOFError) as error:
        raise ImportProblem("Unreadable compressed file (.gz).") from error
    if len(raw) > MAX_GZIP_BYTES:
        raise ImportProblem("The compressed file expands beyond 64 MB.")
    return raw, inner


def _strava_types(archive: zipfile.ZipFile) -> dict[str, str]:
    """File name → activity type from a Strava export's activities.csv, when present."""
    names = [info for info in archive.infolist() if PurePosixPath(info.filename).name.lower() == "activities.csv"]
    if not names or names[0].file_size > MAX_MEMBER_BYTES:
        return {}
    try:
        text = archive.read(names[0]).decode("utf-8-sig", "replace")
        types = {}
        for row in csv.DictReader(io.StringIO(text)):
            file = (row.get("Filename") or "").strip()
            kind = (row.get("Activity Type") or "").strip()
            if file and kind:
                types[PurePosixPath(file).name] = kind
        return types
    except (csv.Error, KeyError, zipfile.BadZipFile):
        return {}


def archive_members(path_or_bytes):
    """Yield (name, bytes, sport_hint) for each supported file in a ZIP, decompressing .gz members.
    Errors for single members are yielded as (name, ImportProblem, None)."""
    try:
        archive = zipfile.ZipFile(path_or_bytes if not isinstance(path_or_bytes, bytes) else io.BytesIO(path_or_bytes))
    except zipfile.BadZipFile as error:
        raise ImportProblem("This is not a valid ZIP archive.") from error
    with archive:
        types = _strava_types(archive)
        members = [info for info in archive.infolist() if not info.is_dir()]
        supported = []
        for info in members:
            name = PurePosixPath(info.filename.replace("\\", "/")).name
            plain = name[:-3] if name.lower().endswith(".gz") else name
            if name.startswith(".") or PurePosixPath(plain).suffix.lower() not in MEMBER_SUFFIXES:
                continue
            supported.append((info, name))
        if not supported:
            raise ImportProblem("The archive contains no FIT, GPX, TCX or JSON files.")
        if len(supported) > MAX_MEMBERS:
            raise ImportProblem(f"The archive has more than {MAX_MEMBERS:,} workout files.")
        for info, name in supported:
            if info.file_size > MAX_MEMBER_BYTES:
                yield name, ImportProblem("Skipped: larger than 32 MB."), None
                continue
            try:
                with archive.open(info) as handle:
                    raw = handle.read(MAX_MEMBER_BYTES + 1)
                if len(raw) > MAX_MEMBER_BYTES:
                    raise ImportProblem("Skipped: larger than 32 MB.")
                hint = types.get(name) or types.get(name[:-3] if name.lower().endswith(".gz") else name)
                yield name, raw, hint
            except ImportProblem as problem:
                yield name, problem, None
            except (zipfile.BadZipFile, OSError, EOFError, RuntimeError):
                yield name, ImportProblem("Unreadable file in the archive."), None
