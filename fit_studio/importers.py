"""Normalize FIT, HealthKitExporter and FIT Studio JSON without guessed thresholds.

Source measurements remain nullable. No readiness, TRIMP, HR-zone or physiological
drift calculation is performed here. Detailed exports retain decoded source data;
they are not a lossless replacement for the original binary FIT file.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

import fitparse

from .splits import normalize_splits

LAP_FIELDS = ["i", "fc_avg", "fc_max", "power", "cad", "pace", "stance_ms",
              "vosc_mm", "step_mm", "vr_pct", "asc_m", "desc_m", "dist_m", "dur_s"]
SWIM_FIELDS = ["i", "dist_m", "laps", "stroke", "dur_s", "pace_100m",
               "fc_avg", "strokes", "swolf", "cal", "rest_s"]
SAMPLE_FIELDS = ["t_s", "fc", "power_w", "speed_mps", "cad", "distance_m", "altitude_m", "lat", "lon"]
SPORTS = {"run": "running", "corsa": "running", "bike": "cycling", "riding": "cycling",
          "ciclismo": "cycling", "swim": "swimming", "nuoto": "swimming",
          "walk": "walking", "camminata": "walking", "ride": "cycling", "virtual_ride": "cycling",
          "e-bike_ride": "cycling", "mountain_bike_ride": "mountain_biking", "gravel_ride": "cycling",
          "trail_run": "trail_running", "virtual_run": "running", "hike": "hiking",
          "weight_training": "strength_training", "biking": "cycling",
          "53": "diving"}  # FIT sport 53, newer than the fitparse profile
# Formats whose coordinates are already in degrees (FIT stores semicircles).
DEGREE_FORMATS = {"gpx", "tcx", "apple_health"}


class ImportProblem(ValueError):
    """A readable error for an unsupported or inconsistent source file."""


def finite(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (float, int)) and math.isfinite(value):
        return value
    return None


def number(value, digits=1):
    value = finite(value)
    return round(value, digits) if value is not None else None


def pace(speed, distance=1000):
    speed = finite(speed)
    if speed is None or speed <= 0:
        return None
    seconds = int(math.floor(distance / speed + 0.5))
    return f"{seconds // 60}:{seconds % 60:02d}"


def parse_time(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str):
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)


def iso(value):
    date = parse_time(value)
    return date.isoformat().replace("+00:00", "Z") if date else None


def clean(value):
    if isinstance(value, datetime):
        return iso(value)
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, bytes):
        return value.hex()
    return value


def unbox(value):
    if isinstance(value, dict):
        if "value" in value and set(value) <= {"value", "units", "unit", "display"}:
            return unbox(value["value"])
        return {k: unbox(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unbox(v) for v in value]
    return value


def first(*values):
    return next((v for v in values if v is not None), None)


def warning(code, message, level="warning"):
    return {"code": code, "message": message, "level": level}


def span(seconds):
    """A gap length for a warning: "45 s", "2 min 10 s", "75 min"."""
    minutes, rest = divmod(round(seconds), 60)
    if not minutes:
        return f"{rest} s"
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def clock(seconds):
    """Elapsed time from the start as m:ss or h:mm:ss."""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def validate_matrix(fields, rows, label):
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
        raise ImportProblem(f"Invalid {label} header.")
    if len(fields) > 128 or len(set(fields)) != len(fields):
        raise ImportProblem(f"Duplicate or too many {label} columns.")
    if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) != len(fields) for r in rows):
        raise ImportProblem(f"The {label} rows do not match the declared columns.")


def normalized_sport(value):
    sport = str(value or "unknown").lower().replace(" ", "_")
    return SPORTS.get(sport, sport)


def finish(workout, filename, digest, source_format):
    workout = clean(workout)
    session = workout.get("session")
    if not isinstance(session, dict):
        raise ImportProblem("The session summary is not a JSON object.")
    timestamp = iso(workout.get("ts"))
    if not timestamp:
        raise ImportProblem("Missing or invalid start time: the session cannot be identified.")
    workout["ts"] = timestamp
    workout["sport"] = normalized_sport(workout.get("sport"))
    # Only the built-in example is synthetic; an imported file cannot mark itself as example data.
    if source_format != "demo" and isinstance(workout.get("quality"), dict):
        workout["quality"].pop("synthetic", None)
    for fields_key, rows_key in [("lap_fields", "laps"), ("swim_set_fields", "swim_sets")]:
        if fields_key in workout or rows_key in workout:
            validate_matrix(workout.get(fields_key), workout.get(rows_key), rows_key)
    if "samples" in workout:
        sample = workout["samples"]
        if not isinstance(sample, dict):
            raise ImportProblem("Invalid time series.")
        validate_matrix(sample.get("fields"), sample.get("rows"), "samples")
    for key in ["dur_s", "elapsed_s", "moving_s", "dist_m", "fc_avg", "fc_max", "power_avg", "cal"]:
        if key in session:
            session[key] = finite(session[key])
            if session[key] is not None and session[key] < 0:
                raise ImportProblem(f"Invalid negative value: {key}.")
    quality = workout.get("quality", {})
    quality = quality if isinstance(quality, dict) else {"source_quality": quality}
    warnings = quality.get("warnings", [])
    warnings = [w for w in warnings if isinstance(w, dict) and isinstance(w.get("message"), str)] if isinstance(warnings, list) else []
    missing = [key for key in ["dur_s", "dist_m", "fc_avg"] if session.get(key) is None]
    if missing and not any(w.get("code") == "missing_metrics" for w in warnings):
        warnings.append(warning("missing_metrics", "Some session metrics are not available; they stay null in the export.", "info"))
    quality.update({"warnings": warnings, "missing_session_fields": missing,
                    "history_coverage": "imported_files_only"})
    workout["quality"] = quality
    units = workout.setdefault("metric_units", {})
    if not isinstance(units, dict):
        raise ImportProblem("metric_units must be an object.")
    units.setdefault("heart_rate", "bpm")
    units.setdefault("distance", "m")
    units.setdefault("duration", "s")
    units.setdefault("power", "W")
    units.setdefault("session_pace", "unknown")
    units.setdefault("lap_pace", "min/km")
    units.setdefault("swim_set_pace", "min/100m")
    provenance = workout.get("provenance", {})
    if not isinstance(provenance, dict):
        provenance = {"source_provenance": provenance}
    provenance.update({"import_format": source_format, "file": PurePosixPath(filename.replace('\\', '/')).name,
                       "source_sha256": digest, "extractor_version": "fit-studio/0.1.0"})
    workout["provenance"] = provenance
    # Exact identity only: similar activities are not silently merged.
    uuid = session.get("hk_uuid")
    identity = [workout["sport"], timestamp, session.get("dist_m"), session.get("dur_s")]
    workout["id"] = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()[:24]
    if uuid:
        workout["source_activity_id"] = str(uuid)
    workout["v"] = 1
    return normalize_splits(workout)


SWIM_QUALITY = {"swim_rows_are": "recorded laps with distance; rest laps (no distance) are not sets",
                "rest_basis": "clock time from the end of a set to the start of the next; last_or_unknown=null",
                "swolf_basis": "mean of time + strokes over the set's active lengths, else from the lap totals"}


def swim_sets(laps: list, lengths: list) -> list[list]:
    """Pool sets from recorded laps. Watches record a pause at the wall as a lap with no distance:
    it is not a set, its time is the rest after the previous set. SWOLF (seconds + strokes per
    length) is averaged over the set's own active lengths; idle lengths never count."""
    by_index = {l.get("message_index"): l for l in lengths if isinstance(l, dict) and isinstance(l.get("message_index"), int)}
    sets = [lap for lap in laps if finite(lap.get("total_distance")) != 0]
    rows = []
    for i, lap in enumerate(sets):
        seconds = finite(lap.get("total_timer_time"))
        dist = finite(lap.get("total_distance"))
        count = first(finite(lap.get("num_active_lengths")), finite(lap.get("num_lengths")))
        strokes = first(finite(lap.get("total_cycles")), finite(lap.get("total_strokes")))
        lap_speed = first(finite(lap.get("enhanced_avg_speed")), finite(lap.get("avg_speed")))
        if lap_speed is None and seconds and dist is not None:
            lap_speed = dist / seconds
        start = parse_time(lap.get("start_time"))
        elapsed = finite(lap.get("total_elapsed_time"))
        end = parse_time(lap.get("timestamp")) or (start + timedelta(seconds=elapsed) if start and elapsed is not None else None)
        next_start = parse_time(sets[i + 1].get("start_time")) if i + 1 < len(sets) else None
        rest = number(max(0, (next_start - end).total_seconds())) if end and next_start else None
        swolf = None
        first_length, total = lap.get("first_length_index"), finite(lap.get("num_lengths"))
        if isinstance(first_length, int) and total:
            own = [length for k in range(int(total)) if (length := by_index.get(first_length + k))
                   and length.get("length_type") == "active"]
            scores = [finite(l.get("total_timer_time")) for l in own], [finite(l.get("total_strokes")) for l in own]
            if own and all(v is not None for v in scores[0] + scores[1]):
                swolf = number(sum(t + k for t, k in zip(*scores)) / len(own), 0)
        if swolf is None and count and seconds is not None and strokes is not None:
            swolf = number((seconds + strokes) / count, 0)
        rows.append([i + 1, number(dist), number(count, 0), lap.get("swim_stroke"), number(seconds), pace(lap_speed, 100),
                     number(lap.get("avg_heart_rate")), number(strokes, 0), swolf, number(lap.get("total_calories")), rest])
    return rows


def refresh_swim_sets(workout: dict) -> bool:
    """Rebuild a stored swim's sets from its kept laps and lengths. True when they changed."""
    source = workout.get("source_data")
    if workout.get("sport") != "swimming" or not isinstance(source, dict) or not isinstance(source.get("lap"), list):
        return False
    laps = [lap for lap in source["lap"] if isinstance(lap, dict)]
    lengths = [l for l in source.get("length") or [] if isinstance(l, dict)]
    rows = swim_sets(laps, lengths)
    if rows == workout.get("swim_sets"):
        return False
    workout["swim_sets"] = rows
    workout["swim_set_fields"] = list(SWIM_FIELDS)
    workout.setdefault("quality", {}).update(SWIM_QUALITY)
    return True


def from_messages(session, laps, records, lengths, filename, digest, source_format, events=None):
    """Read source summaries directly; do not replace missing data with zero."""
    sport = normalized_sport(session.get("sport"))
    swim = sport == "swimming"
    start = parse_time(session.get("start_time"))
    if start is None:
        raise ImportProblem("The session has no valid start time.")
    duration = finite(session.get("total_timer_time"))
    distance = finite(session.get("total_distance"))
    speed = first(finite(session.get("enhanced_avg_speed")), finite(session.get("avg_speed")))
    speed_source = "source_average_speed"
    if speed is None and distance is not None and duration is not None and duration > 0:
        speed = distance / duration
        speed_source = "timer_distance_ratio"
    fields = {"dur_s": "total_timer_time", "elapsed_s": "total_elapsed_time", "moving_s": "total_moving_time",
              "dist_m": "total_distance", "fc_avg": "avg_heart_rate", "fc_max": "max_heart_rate",
              "power_avg": "avg_power", "cal": "total_calories", "asc_m": "total_ascent", "desc_m": "total_descent"}
    out = {"sport": sport, "ts": iso(start), "session": {k: number(session.get(v)) for k, v in fields.items()},
           "metric_units": {"session_pace": "min/100m" if swim else "min/km", "lap_pace": "min/km",
                            "cadence": "rpm" if sport == "cycling" else "steps/min"},
           "quality": {"warnings": [], "duration_basis": "source_total_timer_time", "pace_basis": speed_source,
                       "hr_summary_basis": "source_session_summary", "segmentation_source": "recorded_laps"},
           "source_data": {"session": session, "lap": laps, "record": records, "length": lengths, "event": events or []}}
    out["session"]["pace_avg"] = pace(speed, 100 if swim else 1000)
    out["session"]["pace_s_km"] = number(1000 / speed) if speed and speed > 0 else None
    warnings = out["quality"]["warnings"]
    if swim:
        out["swim_pool_m"] = number(session.get("pool_length"))
        out["swim_set_fields"] = list(SWIM_FIELDS)
        out["swim_sets"] = swim_sets(laps, lengths)
        out["quality"].update(SWIM_QUALITY)
        if lengths:
            out["swim_lengths"] = {"observed": len(lengths), "active": sum(l.get("length_type") == "active" for l in lengths),
                                   "idle": sum(l.get("length_type") == "idle" for l in lengths)}
        if out["swim_pool_m"] is None:
            warnings.append(warning("unknown_pool", "Pool length not available.", "info"))
    else:
        out["lap_fields"] = list(LAP_FIELDS)
        out["laps"] = []
        for i, lap in enumerate(laps):
            seconds, dist = finite(lap.get("total_timer_time")), finite(lap.get("total_distance"))
            lap_speed = first(finite(lap.get("enhanced_avg_speed")), finite(lap.get("avg_speed")))
            if lap_speed is None and seconds and dist is not None:
                lap_speed = dist / seconds
            cadence = first(finite(lap.get("avg_running_cadence")), finite(lap.get("avg_cadence")))
            if cadence is not None:
                cadence += finite(lap.get("avg_fractional_cadence")) or 0
                if sport == "running":
                    cadence *= 2
            out["laps"].append([i + 1, number(lap.get("avg_heart_rate")), number(lap.get("max_heart_rate")),
                number(lap.get("avg_power")), number(cadence), pace(lap_speed), number(lap.get("avg_stance_time")),
                number(lap.get("avg_vertical_oscillation")), number(lap.get("avg_step_length")), number(lap.get("avg_vertical_ratio")),
                number(lap.get("total_ascent")), number(lap.get("total_descent")), number(dist), number(seconds)])
    rows = []
    for record in records:
        timestamp = parse_time(record.get("timestamp"))
        if timestamp is None:
            continue
        cadence = first(finite(record.get("running_cadence")), finite(record.get("cadence")))
        if cadence is not None and sport == "running":
            cadence *= 2
        lat, lon = finite(record.get("position_lat")), finite(record.get("position_long"))
        # Only the binary FIT contract guarantees semicircle units. For a legacy
        # JSON without coordinate units, keep the original in source_data instead
        # of inventing a conversion in the normalized samples.
        if source_format not in DEGREE_FORMATS:
            lat = lat * 180 / 2**31 if lat is not None and source_format == "fit" else None
            lon = lon * 180 / 2**31 if lon is not None and source_format == "fit" else None
        rows.append([round((timestamp - start).total_seconds(), 2), number(record.get("heart_rate")),
            number(record.get("power")), number(first(record.get("enhanced_speed"), record.get("speed")), 3),
            number(cadence), number(record.get("distance")), number(first(record.get("enhanced_altitude"), record.get("altitude"))),
            number(lat, 6), number(lon, 6)])
    rows.sort(key=lambda row: row[0])
    out["samples"] = {"fields": list(SAMPLE_FIELDS), "rows": rows}
    hr_times = [r[0] for r in rows if r[1] is not None and r[1] > 0]
    holes = [(a, b - a) for a, b in zip(hr_times, hr_times[1:]) if b - a > 30]
    out["quality"].update({"hr_sample_count": len(hr_times), "hr_gaps_over_30s": len(holes)})
    if holes:
        at, length = max(holes, key=lambda hole: hole[1])
        out["quality"].update({"hr_longest_gap_s": round(length), "hr_longest_gap_at_s": round(at)})
        if len(holes) == 1:
            text = f"The heart rate series has 1 gap of {span(length)} without samples, at {clock(at)} from the start."
        else:
            text = (f"The heart rate series has {len(holes)} gaps of more than 30 seconds without samples; "
                    f"the longest is {span(length)}, at {clock(at)} from the start.")
        warnings.append(warning("hr_gaps", text))
    if not rows:
        warnings.append(warning("no_samples", "The file contains summaries only, with no time series to display.", "info"))
    distances = [finite(l.get("total_distance")) for l in laps]
    if laps and all(d is not None for d in distances) and distance is not None:
        delta = round(sum(distances) - distance, 1)
        out["quality"]["lap_distance_delta_m"] = delta
        if abs(delta) > max(10, distance * .01):
            warnings.append(warning("lap_distance_mismatch", "The sum of lap distances differs from the session distance."))
    return finish(out, filename, digest, source_format)


def message_groups(data, filename, digest, source_format):
    sessions = data.get("session", [])
    sessions = sessions if isinstance(sessions, list) else [sessions]
    if not sessions or not all(isinstance(s, dict) for s in sessions):
        raise ImportProblem("No workout session found.")
    laps, records, lengths = (data.get(key, []) for key in ["lap", "record", "length"])
    events = data.get("event", [])
    if any(not isinstance(group, list) or any(not isinstance(v, dict) for v in group) for group in [laps, records, lengths, events]):
        raise ImportProblem("Invalid lap, record or length messages.")
    result = []
    for session in sessions:
        if len(sessions) == 1:
            own_laps, own_records, own_lengths, own_events = laps, records, lengths, events
        else:
            start = parse_time(session.get("start_time"))
            end = parse_time(session.get("timestamp"))
            elapsed = finite(session.get("total_elapsed_time"))
            if start and not end and elapsed is not None:
                end = start + timedelta(seconds=elapsed)
            if not start or not end or end <= start:
                raise ImportProblem("Multisport FIT: session time ranges are incomplete; sessions are not merged automatically.")
            def in_session(message, start=start, end=end):
                timestamp = parse_time(first(message.get("start_time"), message.get("timestamp")))
                return timestamp is not None and start <= timestamp < end
            own_laps = [l for l in laps if in_session(l)]
            own_records = [r for r in records if in_session(r)]
            own_lengths = [l for l in lengths if in_session(l)]
            own_events = [event for event in events if in_session(event)]
        workout = from_messages(session, own_laps, own_records, own_lengths, filename, digest, source_format, own_events)
        if len(sessions) == 1:  # workout steps belong to the file; keep them for a single session only
            for key in ["workout", "workout_step"]:
                if isinstance(data.get(key), list) and data[key] and all(isinstance(v, dict) for v in data[key]):
                    workout["source_data"][key] = clean(data[key][:200])
        result.append(workout)
    return result


def from_compact(source, filename, digest):
    if not isinstance(source.get("session"), dict) or not source.get("sport"):
        raise ImportProblem("Unrecognised JSON format: expected a workout with sport and session.")
    out = copy.deepcopy(source)
    # Avoid nesting an entire prior detailed export at every round trip.
    out.setdefault("source_data", copy.deepcopy({k: v for k, v in source.items() if k != "source_data"}))
    quality = out.get("quality") if isinstance(out.get("quality"), dict) else {}
    warnings = quality.get("warnings") if isinstance(quality.get("warnings"), list) else []
    if not out.get("metric_units", {}).get("session_pace"):
        warnings.append(warning("unknown_pace_unit", "The source does not declare the session pace unit; it is not guessed."))
    if source.get("v") == 1 and not source.get("metric_quality") and not source.get("quality"):
        warnings.append(warning("legacy_zeros", "Older compact export: some zeros in laps may mean missing measurements."))
    if source.get("data_quality"):
        quality["source_data_quality"] = source["data_quality"]
        coverage = finite(source["data_quality"].get("hr_coverage_pct")) if isinstance(source["data_quality"], dict) else None
        if coverage is not None and coverage < 70:
            warnings.append(warning("partial_hr", "The source reports partial heart rate coverage."))
    quality["warnings"] = warnings
    out["quality"] = quality
    return finish(out, filename, digest, "compact_json")


def parse_json_document(document, filename, digest):
    document = unbox(document)
    if isinstance(document, list):
        result = []
        for item in document:
            result.extend(parse_json_document(item, filename, digest))
        return result
    if not isinstance(document, dict):
        raise ImportProblem("The JSON must contain a workout or a list of workouts.")
    if isinstance(document.get("workouts"), list):
        return parse_json_document(document["workouts"], filename, digest)
    if isinstance(document.get("session_summary"), dict):
        return message_groups({"session": [document["session_summary"]], "lap": document.get("laps_summary", [])}, filename, digest, "healthkit_summary")
    if isinstance(document.get("session"), list) or (isinstance(document.get("session"), dict) and "start_time" in document["session"]):
        return message_groups(document, filename, digest, "healthkit_full")
    return [from_compact(document, filename, digest)]


def parse_upload(data: bytes, filename: str, sport_hint: str | None = None):
    digest = hashlib.sha256(data).hexdigest()
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".gz":
        from .formats import gunzip
        inner, name = gunzip(data, filename)
        if PurePosixPath(name).suffix.lower() == ".gz":
            raise ImportProblem("Nested compressed files are not read.")
        parsed = parse_upload(inner, name, sport_hint)
        for workout in parsed:  # the stored original is the .gz; identify it, not the inner bytes
            workout["provenance"].update({"file": PurePosixPath(filename.replace("\\", "/")).name, "source_sha256": digest,
                                          "compressed": "gzip"})
        return parsed
    if suffix == ".fit" and data.lstrip()[:1] == b"<":
        # GPX or TCX text under a .fit name (a renamed or mislabelled file): read what the file is.
        head = data[:2000].lower()
        suffix = ".tcx" if b"<trainingcenterdatabase" in head else ".gpx" if b"<gpx" in head else suffix
    if suffix in {".gpx", ".tcx"}:
        from .formats import parse_gpx, parse_tcx
        hint = normalized_sport(sport_hint) if sport_hint else None
        return (parse_gpx if suffix == ".gpx" else parse_tcx)(data, filename, digest, hint)
    if suffix == ".fit":
        try:
            fit = fitparse.FitFile(io.BytesIO(data), check_crc=True)
            keys = ["session", "lap", "record", "length", "event", "workout", "workout_step"]
            messages = {key: [m.get_values() for m in fit.get_messages(key)] for key in keys}
            return message_groups(messages, filename, digest, "fit")
        except ImportProblem:
            raise
        except Exception as error:
            raise ImportProblem("Unreadable FIT file or CRC check failed. The original file is not modified.") from error
    if suffix not in {".json", ".jsonl", ".ndjson"}:
        raise ImportProblem("Unsupported format. Choose .fit, .gpx, .tcx, .json, .jsonl or .zip files.")
    try:
        text = data.decode("utf-8-sig")
        document = [json.loads(line) for line in text.splitlines() if line.strip()] if suffix in {".jsonl", ".ndjson"} else json.loads(text)
        result = parse_json_document(document, filename, digest)
        if not result:
            raise ImportProblem("The file contains no workouts.")
        return result
    except ImportProblem:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        raise ImportProblem("Invalid JSON or unsupported structure. No data from the file was imported.") from error
