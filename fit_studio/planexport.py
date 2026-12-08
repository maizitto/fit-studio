"""The current plan outside FIT Studio: a calendar file (.ics) and workout files (.fit) for a watch.

Both are written from the approved plan only. A planned session has a sport, minutes and a
description, so each FIT workout has one timed step with the description as its name and
note: nothing is invented (no paces, no intervals). Many Garmin watches load workouts copied
to GARMIN/NewFiles over USB; other devices import them through their own app.
"""
from __future__ import annotations

import hashlib
import io
import re
import struct
import zipfile
from datetime import date, datetime, timezone

FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
PROFILE_VERSION = 2132
# Plan sport → (FIT sport, FIT sub_sport). Values from the FIT profile.
FIT_SPORTS = {"running": (1, 0), "cycling": (2, 0), "swimming": (5, 0), "walking": (11, 0),
              "hiking": (17, 0), "strength": (10, 20), "other": (0, 0)}
SPORT_LABELS = {"running": "Run", "cycling": "Ride", "swimming": "Swim", "walking": "Walk",
                "hiking": "Hike", "strength": "Strength", "other": "Workout"}
_CRC_TABLE = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
              0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def fit_crc(data: bytes, crc: int = 0) -> int:
    for byte in data:
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[byte & 0xF]
        tmp = _CRC_TABLE[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE[(byte >> 4) & 0xF]
    return crc


def _text(value: str, limit: int) -> bytes:
    """UTF-8, cut on a character boundary, null-terminated."""
    raw = value.encode("utf-8")[:limit - 1]
    return raw.decode("utf-8", "ignore").encode("utf-8") + b"\x00"


class _FitWriter:
    def __init__(self):
        self.body = bytearray()

    def message(self, local: int, global_number: int, fields: list[tuple[int, int, int, bytes]]):
        """One definition and one data message. fields: (number, size, base type, value bytes)."""
        self.body += struct.pack("<BBBHB", 0x40 | local, 0, 0, global_number, len(fields))
        for number, size, base, _ in fields:
            self.body += struct.pack("<BBB", number, size, base)
        self.body += bytes([local])
        for _, size, _, value in fields:
            assert len(value) == size
            self.body += value

    def finish(self) -> bytes:
        header = struct.pack("<BBHI4s", 12 + 2, 0x10, PROFILE_VERSION, len(self.body), b".FIT")
        header += struct.pack("<H", fit_crc(header))
        data = header + bytes(self.body)
        return data + struct.pack("<H", fit_crc(data))


def workout_fit(session: dict, created: datetime | None = None) -> bytes:
    """A FIT workout file for one planned session: one step for its duration."""
    created = created or datetime.now(timezone.utc)
    sport, sub_sport = FIT_SPORTS.get(str(session.get("sport")), (0, 0))
    description = (session.get("description") or "").strip()
    label = SPORT_LABELS.get(str(session.get("sport")), "Workout")
    name = _text(f"{session['date'][5:]} {description or label}", 40)
    notes = _text(description or f"{label} {session['minutes']} min", 120)
    stamp = int((created - FIT_EPOCH).total_seconds())
    # Serial from the session, so the same session always gives the same file id.
    serial = int.from_bytes(hashlib.sha256(f"{session['date']}|{session.get('sport')}|{description}".encode()).digest()[:4], "little") or 1
    writer = _FitWriter()
    writer.message(0, 0, [(0, 1, 0x00, bytes([5])),                       # file_id.type = workout
                          (1, 2, 0x84, struct.pack("<H", 255)),             # manufacturer = development
                          (2, 2, 0x84, struct.pack("<H", 0)),               # product
                          (3, 4, 0x8C, struct.pack("<I", serial)),          # serial_number
                          (4, 4, 0x86, struct.pack("<I", stamp))])          # time_created
    writer.message(1, 26, [(4, 1, 0x00, bytes([sport])),                    # workout.sport
                           (11, 1, 0x00, bytes([sub_sport])),               # workout.sub_sport
                           (6, 2, 0x84, struct.pack("<H", 1)),              # num_valid_steps
                           (8, len(name), 0x07, name)])                     # wkt_name
    writer.message(2, 27, [(254, 2, 0x84, struct.pack("<H", 0)),            # message_index
                           (0, len(name), 0x07, name),                      # wkt_step_name
                           (1, 1, 0x00, bytes([0])),                        # duration_type = time
                           (2, 4, 0x86, struct.pack("<I", int(session["minutes"]) * 60 * 1000)),  # ms
                           (3, 1, 0x00, bytes([2])),                        # target_type = open
                           (4, 4, 0x86, struct.pack("<I", 0)),              # target_value
                           (7, 1, 0x00, bytes([0])),                        # intensity = active
                           (8, len(notes), 0x07, notes)])                   # notes
    return writer.finish()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:40] or "workout"


def workouts_zip(sessions: list[dict], created: datetime | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        seen: set[str] = set()
        for session in sessions:
            base = f"{session['date']}-{_slug(session.get('description') or session.get('sport') or '')}"
            name, n = base, 2
            while name in seen:
                name, n = f"{base}-{n}", n + 1
            seen.add(name)
            archive.writestr(f"{name}.fit", workout_fit(session, created))
    return buffer.getvalue()


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space (RFC 5545)."""
    out: list[str] = []
    current = b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not out else 74):
            out.append(current.decode("utf-8"))
            current = b""
        current += encoded
    out.append(current.decode("utf-8"))
    return "\r\n ".join(out)


def plan_calendar(plan: dict, sport_names: dict | None = None, stamp: datetime | None = None) -> str:
    """All-day events, one per planned session. UIDs are stable, so importing again updates events."""
    stamp_text = (stamp or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    names = sport_names or {}
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//FIT Studio//Training plan//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_ics_text('FIT Studio plan')}"]
    counts: dict[tuple, int] = {}
    for session in plan["content"].get("sessions", []):
        day = date.fromisoformat(session["date"])
        key = (session["date"], session.get("sport"))
        counts[key] = counts.get(key, 0) + 1
        uid = hashlib.sha256(f"{session['date']}|{session.get('sport')}|{counts[key]}".encode()).hexdigest()[:24]
        sport = names.get(session.get("sport"), session.get("sport") or "")
        title = f"{sport} {session['minutes']} min" + (f" · {session['description']}" if session.get("description") else "")
        lines += ["BEGIN:VEVENT", f"UID:{uid}@fit-studio.local", f"DTSTAMP:{stamp_text}",
                  f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                  f"DTEND;VALUE=DATE:{date.fromordinal(day.toordinal() + 1).strftime('%Y%m%d')}",
                  f"SUMMARY:{_ics_text(title)}",
                  "DESCRIPTION:" + _ics_text(f"{session.get('description') or ''}\n(FIT Studio plan, version {plan['version']})".strip()),
                  "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
