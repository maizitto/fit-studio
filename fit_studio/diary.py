"""Athlete diary: questions answered with workouts, and explainable comparisons.

A question ("Does my heart rate drift less on long runs than in October?") collects
workouts as evidence and ends with the athlete's own conclusion. Comparable sessions
are chosen by simple, visible rules (same sport, earlier, distance within ±15%),
and every match says why it was chosen. Nothing here is a physiological model.
"""
from __future__ import annotations

import json
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .context import ContextError
from .store import LibraryStore, now

DISTANCE_TOLERANCE = 0.15
MAX_COMPARABLE = 5
MAX_EVIDENCE = 50


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300)
    sport: str | None = Field(default=None, max_length=40)
    notes: str = Field(default="", max_length=4000)
    conclusion: str = Field(default="", max_length=4000)
    closed: bool = False
    evidence: list[str] = Field(default_factory=list, max_length=MAX_EVIDENCE)


class Diary:
    def __init__(self, store: LibraryStore):
        self.store = store
        self.db = store.db

    def questions(self, include_closed: bool = True) -> list[dict]:
        with self.store.lock:
            rows = self.db.execute("""SELECT q.* FROM diary_questions q
                JOIN (SELECT id, max(version) AS version FROM diary_questions GROUP BY id) latest
                  USING (id, version)
                ORDER BY q.closed, q.created_at DESC""").fetchall()
        items = [self._question(row) for row in rows]
        return items if include_closed else [q for q in items if not q["closed"]]

    def question(self, question_id: str) -> dict:
        with self.store.lock:
            row = self.db.execute("SELECT * FROM diary_questions WHERE id=? ORDER BY version DESC LIMIT 1",
                                  (question_id,)).fetchone()
        if row is None:
            raise ContextError("not_found", "Question not found.", 404)
        return self._question(row)

    def save(self, question_id: str | None, expected_version: int, fields: dict) -> dict:
        """Create (question_id None, expected_version 0) or append a new version."""
        try:
            question = Question.model_validate(fields)
        except ValidationError as error:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in error.errors()[:5])
            raise ContextError("invalid_question", f"Invalid question: {problems}", 422) from None
        evidence = list(dict.fromkeys(question.evidence))
        question_id = question_id or str(uuid.uuid4())
        with self.store.lock, self.store.transaction():
            version = self.db.execute("SELECT coalesce(max(version), 0) FROM diary_questions WHERE id=?",
                                      (question_id,)).fetchone()[0]
            if version != expected_version:
                raise ContextError("stale_question", "This question changed in the meantime. Reload it and try again.")
            if evidence:
                found = {row[0] for row in self.db.execute(
                    f"SELECT id FROM workouts WHERE id IN ({','.join('?' * len(evidence))})", evidence)}
                missing = set(evidence) - found
                previous = set(self.question(question_id)["evidence"]) if version else set()
                if missing - previous:
                    raise ContextError("invalid_evidence", "Some evidence workouts are not in the library.", 422)
                # Workouts removed from the library since they were added drop out of the evidence.
                evidence = [e for e in evidence if e in found]
            self.db.execute("""INSERT INTO diary_questions(id, version, title, sport, notes, conclusion, closed,
                                   evidence, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                            (question_id, version + 1, question.title, question.sport, question.notes,
                             question.conclusion, int(question.closed), json.dumps(evidence), now()))
        return self.question(question_id)

    def comparable(self, workout_id: str) -> dict:
        """Earlier sessions of the same sport and similar distance, each with its reason."""
        summaries = self.store.summaries()
        subject = next((s for s in summaries if s["id"] == workout_id), None)
        if subject is None:
            raise ContextError("not_found", "Workout not found.", 404)
        base = subject.get("session") or {}
        distance = base.get("dist_m")
        rule = {"sport": subject.get("sport"), "earlier_only": True, "distance_tolerance_pct": DISTANCE_TOLERANCE * 100}
        if not distance:
            return {"workout_id": workout_id, "rule": rule, "matches": [],
                    "note": "This workout has no distance, so similar sessions cannot be chosen by distance."}
        matches = []
        for other in summaries:
            session = other.get("session") or {}
            other_distance = session.get("dist_m")
            if (other["id"] == workout_id or other.get("sport") != subject.get("sport")
                    or other["ts"] >= subject["ts"] or not other_distance
                    or abs(other_distance / distance - 1) > DISTANCE_TOLERANCE):
                continue
            matches.append((abs(other_distance - distance), _negated(other["ts"]), other, session))
        matches.sort(key=lambda item: (item[0], item[1]))
        unit = 100 if subject.get("sport") == "swimming" else 1000
        result = []
        for _, _, other, session in matches[:MAX_COMPARABLE]:
            delta_pct = round((session["dist_m"] / distance - 1) * 100, 1)
            result.append({
                "id": other["id"], "start": other["ts"], "dist_m": session["dist_m"], "dur_s": session.get("dur_s"),
                "fc_avg": session.get("fc_avg"), "power_avg": session.get("power_avg"),
                "distance_delta_pct": delta_pct,
                "pace_delta_s": _pace_delta(base, session, unit),
                "hr_delta": _delta(session.get("fc_avg"), base.get("fc_avg")),
                "reason": f"Same sport, earlier, distance {_signed(delta_pct)}% "
                          f"({session['dist_m'] / 1000:.2f} vs {distance / 1000:.2f} km)",
            })
        return {"workout_id": workout_id, "rule": rule, "matches": result,
                "note": "Deltas compare the earlier session with this one: negative pace = it was faster."}

    def _question(self, row) -> dict:
        return {"id": row["id"], "version": row["version"], "title": row["title"], "sport": row["sport"],
                "notes": row["notes"], "conclusion": row["conclusion"], "closed": bool(row["closed"]),
                "evidence": json.loads(row["evidence"]), "updated_at": row["created_at"]}


def _negated(ts: str):
    # Sort newer first among equal distance deltas.
    return tuple(-ord(char) for char in ts)


def _delta(value, reference):
    return round(value - reference, 1) if isinstance(value, (int, float)) and isinstance(reference, (int, float)) else None


def _pace_delta(base, session, unit):
    def pace(s):
        dist, dur = s.get("dist_m"), s.get("dur_s")
        return dur / dist * unit if dist and dur else None
    return _delta(pace(session), pace(base))


def _signed(value):
    return f"+{value}" if value > 0 else f"{value}"
