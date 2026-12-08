"""Training goal and plan, with assistant proposals that only the owner can apply.

Rules, enforced here and not in prompts:

* The owner edits the goal and plan directly from the dashboard.
* An assistant (over MCP) can only *propose* a change, against the version it read.
* A proposal becomes current only when the owner approves it. If the goal or plan
  changed in the meantime, approval is refused and the proposal is marked stale.
* Every accepted change is a new immutable revision with its reason and author.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Union

import json
import uuid
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, ValidationError, model_validator

from .store import LibraryStore, now

MAX_EVIDENCE = 20
DEFAULT_EXPIRY_HOURS = 72
MAX_PENDING = 20


class ContextError(ValueError):
    """A request that cannot be applied; `code` is stable for clients."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Goal(_Strict):
    title: str = Field(min_length=1, max_length=200)
    target_date: date | None = None
    weekly_hours: float | None = Field(default=None, ge=0, le=40)
    notes: str = Field(default="", max_length=2000)


TARGET_LIMITS = {"pace": (120, 900, "seconds per km"), "hr": (60, 230, "bpm"), "power": (30, 2000, "W")}
MAX_WATCH_STEPS = 100


class Target(_Strict):
    """pace: seconds per km, from the faster to the slower; hr: bpm; power: watts."""
    type: Literal["pace", "hr", "power"]
    low: float = Field(alias="from")
    high: float = Field(alias="to")
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="after")
    def _range(self):
        lowest, highest, unit = TARGET_LIMITS[self.type]
        if not lowest <= self.low <= self.high <= highest:
            raise ValueError(f"{self.type} target must be from {lowest} to {highest} {unit}, with from <= to")
        return self


class Step(_Strict):
    """One part of a structured session. Give minutes or distance_m, or neither (until the lap button)."""
    kind: Literal["warmup", "active", "recovery", "rest", "cooldown"] = "active"
    minutes: float | None = Field(default=None, gt=0, le=600)
    distance_m: int | None = Field(default=None, ge=50, le=100_000)
    target: Target | None = None
    note: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _one_length(self):
        if self.minutes is not None and self.distance_m is not None:
            raise ValueError("give minutes or distance_m, not both")
        return self


class Repeat(_Strict):
    repeat: int = Field(ge=2, le=50)
    steps: list[Step] = Field(min_length=1, max_length=10)


def _step_kind(value) -> str:
    return "repeat_block" if isinstance(value, Repeat) or (isinstance(value, dict) and "repeat" in value) else "single_step"


SessionPart = Annotated[Union[Annotated[Step, Tag("single_step")], Annotated[Repeat, Tag("repeat_block")]], Discriminator(_step_kind)]


class PlannedSession(_Strict):
    date: date
    sport: str = Field(min_length=1, max_length=40)
    minutes: int = Field(ge=1, le=600)
    description: str = Field(default="", max_length=500)
    steps: list[SessionPart] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def _watch_limit(self):
        count = sum(1 + len(part.steps) if isinstance(part, Repeat) else 1 for part in self.steps)
        if count > MAX_WATCH_STEPS:
            raise ValueError(f"at most {MAX_WATCH_STEPS} steps in a session, repeats included")
        return self


def _compact(value):
    """Drop empty optional values from steps, so a plan without them keeps its exact stored form."""
    if isinstance(value, dict):
        return {key: _compact(item) for key, item in value.items() if item is not None and item != ""}
    if isinstance(value, list):
        return [_compact(item) for item in value]
    return value


KIND_LABELS = {"warmup": "warm-up", "active": "", "recovery": "recovery", "rest": "rest", "cooldown": "cool-down"}


def _clock(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def step_text(step: dict) -> str:
    if "repeat" in step:
        return f"{step['repeat']} × (" + " + ".join(step_text(part) for part in step["steps"]) + ")"
    if step.get("minutes") is not None:
        minutes = step["minutes"]
        length = f"{minutes:g} min" if minutes >= 1 else f"{round(minutes * 60)} s"
    elif step.get("distance_m") is not None:
        meters = step["distance_m"]
        length = f"{meters / 1000:g} km" if meters >= 1000 else f"{meters} m"
    else:
        length = "until lap"
    text = " ".join(part for part in [length, KIND_LABELS.get(step.get("kind", "active"), "")] if part)
    target = step.get("target")
    if target:
        if target["type"] == "pace":
            text += f" @ {_clock(target['from'])}–{_clock(target['to'])}/km"
        else:
            text += f" @ {target['from']:g}–{target['to']:g} {'bpm' if target['type'] == 'hr' else 'W'}"
    if step.get("note"):
        text += f" ({step['note']})"
    return text


def steps_text(steps: list[dict]) -> str:
    """'10 min warm-up · 5 × (3 min @ 4:10–4:25/km + 2 min recovery) · 10 min cool-down'"""
    return " · ".join(step_text(step) for step in steps or [])


class Plan(_Strict):
    sessions: list[PlannedSession] = Field(default_factory=list, max_length=200)


MODELS = {"goal": Goal, "plan": Plan}


def normalize(target: str, content) -> dict:
    """Validate content for a target and return its canonical JSON form."""
    if target not in MODELS:
        raise ContextError("unknown_target", "Target must be 'goal' or 'plan'.", 422)
    try:
        model = MODELS[target].model_validate(content)  # type: ignore[attr-defined]
    except ValidationError as error:
        def where(loc):
            return ".".join(str(part) for part in loc if part not in {"single_step", "repeat_block"} and "[" not in str(part)) or target
        problems = "; ".join(f"{where(e['loc'])}: {e['msg'].removeprefix('Value error, ')}" for e in error.errors()[:5])
        raise ContextError("invalid_content", f"Invalid {target}: {problems}", 422) from None
    data = model.model_dump(mode="json", by_alias=True)
    if target == "plan":
        for session in data["sessions"]:
            if session.get("steps"):
                session["steps"] = _compact(session["steps"])
            else:
                session.pop("steps", None)
        data["sessions"].sort(key=lambda s: (s["date"], s["sport"], s["minutes"], s["description"],
                                             json.dumps(s.get("steps", []), sort_keys=True)))
    return data


def changes(target: str, before: dict | None, after: dict) -> list[dict]:
    """Human-readable differences, shown to the owner before approving."""
    before = before or {}
    if target == "goal":
        return [{"field": key, "before": before.get(key), "after": after.get(key)}
                for key in after if before.get(key) != after.get(key)]

    def keyed(sessions):
        result, seen = {}, {}
        for session in sessions:
            base = (session["date"], session["sport"])
            seen[base] = seen.get(base, 0) + 1
            result[base + (seen[base],)] = session
        return result

    old, new = keyed(before.get("sessions", [])), keyed(after.get("sessions", []))
    diff = []
    for key in sorted(old.keys() | new.keys()):
        a, b = old.get(key), new.get(key)
        if a == b:
            continue
        kind = "added" if a is None else "removed" if b is None else "changed"
        diff.append({"change": kind, "date": key[0], "sport": key[1], "before": a, "after": b})
    return diff


def apply_selected(target: str, before: dict | None, after: dict, accepted: list[int]) -> dict:
    """The content that results from applying only some of the changes (indices into changes())."""
    diff = changes(target, before, after)
    if not accepted or any(not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(diff) for i in accepted):
        raise ContextError("invalid_selection", f"Choose changes by number, from 0 to {len(diff) - 1}.", 422)
    chosen = [diff[i] for i in sorted(set(accepted))]
    if target == "goal":
        result = dict(before or {"title": "", "target_date": None, "weekly_hours": None, "notes": ""})
        for change in chosen:
            result[change["field"]] = change["after"]
        return normalize(target, result)
    sessions = list((before or {}).get("sessions", []))
    for change in chosen:
        if change["before"] is not None:
            sessions.remove(change["before"])
        if change["after"] is not None:
            sessions.append(change["after"])
    # Changes to sessions on the same day can depend on each other; keeping only one of them
    # must not create a session twice that neither version has twice.
    def counts(items):
        return Counter(json.dumps(item, sort_keys=True) for item in items)
    result, old, new = counts(sessions), counts((before or {}).get("sessions", [])), counts(after.get("sessions", []))
    if any(n > max(old[key], new[key]) for key, n in result.items()):
        raise ContextError("invalid_selection", "These changes depend on each other (same day and sport). "
                                                "Keep them together or reject the suggestion.", 422)
    return normalize(target, {"sessions": sessions})


class TrainingContext:
    def __init__(self, store: LibraryStore):
        self.store = store
        self.db = store.db

    # -- Reads ---------------------------------------------------------------

    def current(self, target: str) -> dict | None:
        row = self.db.execute("""SELECT version, content, reason, author, proposal_id, created_at
                                 FROM context_revisions WHERE target=? ORDER BY version DESC LIMIT 1""",
                              (target,)).fetchone()
        return self._revision(row) if row else None

    # Reads never write: a pending proposal past its expiry is reported as expired here and
    # recorded as expired by the next write (propose or decide).

    def snapshot(self) -> dict:
        with self.store.lock, self.store.reading():
            return {"goal": self.current("goal"), "plan": self.current("plan"),
                    "pending_proposals": self._pending_count()}

    def history(self, target: str, limit: int = 20) -> list[dict]:
        if target not in MODELS:
            raise ContextError("unknown_target", "Target must be 'goal' or 'plan'.", 422)
        with self.store.lock:
            rows = self.db.execute("""SELECT version, content, reason, author, proposal_id, created_at
                                      FROM context_revisions WHERE target=? ORDER BY version DESC LIMIT ?""",
                                   (target, max(1, min(limit, 100)))).fetchall()
        return [self._revision(row) for row in rows]

    def proposals(self, status: str | None = None, limit: int = 50) -> list[dict]:
        live = "(status='pending' AND expires_at >= :now)"
        where = {None: "", "pending": f"WHERE {live}",
                 "expired": f"WHERE status='expired' OR (status='pending' AND NOT {live})"}.get(status, "WHERE status=:status")
        with self.store.lock, self.store.reading():
            rows = self.db.execute(f"""SELECT * FROM proposals {where}
                                       ORDER BY {live} DESC, created_at DESC LIMIT :limit""",
                                   {"now": now(), "status": status, "limit": max(1, min(limit, 200))}).fetchall()
            return [self._proposal(row) for row in rows]

    def proposal(self, proposal_id: str) -> dict:
        with self.store.lock, self.store.reading():
            row = self.db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
            if row is None:
                raise ContextError("not_found", "Proposal not found.", 404)
            return self._proposal(row)

    # -- Owner edits ---------------------------------------------------------

    def save(self, target: str, base_version: Any, content, reason: str) -> dict:
        """Direct edit by the owner from the dashboard."""
        data = normalize(target, content)
        reason = _reason(reason, "Edited in the dashboard")
        with self.store.lock, self.store.transaction():
            self._check_base(target, base_version)
            version = self._write_revision(target, base_version, data, reason, "owner", None)
        return {"target": target, "version": version}

    def restore(self, target: str, version: Any, base_version: Any) -> dict:
        """Owner brings back an earlier version: it is written again as a new version."""
        if target not in MODELS:
            raise ContextError("unknown_target", "Target must be 'goal' or 'plan'.", 422)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ContextError("invalid_version", "version must be a positive integer.", 422)
        with self.store.lock, self.store.transaction():
            self._check_base(target, base_version)
            old = self._content(target, version)
            if old is None:
                raise ContextError("not_found", f"There is no {target} version {version}.", 404)
            if base_version and old == self._content(target, base_version):
                raise ContextError("no_change", f"Version {version} is the same as the current {target}.", 422)
            new = self._write_revision(target, base_version, old, f"Restored version {version}", "owner", None)
        return {"target": target, "version": new, "restored": version}

    # -- Assistant proposals -------------------------------------------------

    def propose(self, target: str, base_version: int, content, reason: str, author: str,
                evidence: list[str] | None = None, request_key: str | None = None,
                expires_in_hours: int = DEFAULT_EXPIRY_HOURS) -> dict:
        data = normalize(target, content)
        reason = _reason(reason, None)
        evidence = list(dict.fromkeys(evidence or []))
        if len(evidence) > MAX_EVIDENCE or any(not isinstance(e, str) for e in evidence):
            raise ContextError("invalid_evidence", f"Evidence must be at most {MAX_EVIDENCE} workout ids.", 422)
        if not 1 <= expires_in_hours <= 168:
            raise ContextError("invalid_expiry", "expires_in_hours must be between 1 and 168.", 422)
        if request_key is not None and not 1 <= len(request_key) <= 120:
            raise ContextError("invalid_request_key", "request_key must be 1-120 characters.", 422)
        payload = {"target": target, "base_version": base_version, "content": data,
                   "reason": reason, "evidence": evidence}
        with self.store.lock, self.store.transaction():
            self._expire_old()
            if request_key:
                existing = self.db.execute("SELECT * FROM proposals WHERE request_key=?", (request_key,)).fetchone()
                if existing:
                    # An exact retry returns the original proposal; a different payload is an error.
                    if _same_payload(existing, payload):
                        return self._proposal(existing)
                    raise ContextError("request_key_reused", "This request_key was already used for a different proposal.")
            self._check_base(target, base_version)
            if self._pending_count() >= MAX_PENDING:
                raise ContextError("too_many_pending", f"{MAX_PENDING} suggestions are already waiting for review. "
                                                       "Wait for the athlete to decide before proposing more.", 429)
            if evidence:
                found = self.db.execute(f"SELECT count(*) FROM workouts WHERE id IN ({','.join('?' * len(evidence))})",
                                        evidence).fetchone()[0]
                if found != len(evidence):
                    raise ContextError("invalid_evidence", "Some evidence workout ids are not in the library.", 422)
            current = self.current(target)
            if current and current["content"] == data:
                raise ContextError("no_change", f"The proposed {target} is identical to the current one.", 422)
            created = datetime.now(timezone.utc)
            proposal_id = str(uuid.uuid4())
            self.db.execute("""INSERT INTO proposals(id, target, base_version, content, reason, author, evidence,
                                   status, request_key, created_at, expires_at)
                               VALUES (?,?,?,?,?,?,?, 'pending', ?,?,?)""",
                            (proposal_id, target, base_version, _dumps(data), reason, author[:80],
                             _dumps(evidence), request_key, created.isoformat(timespec="seconds"),
                             (created + timedelta(hours=expires_in_hours)).isoformat(timespec="seconds")))
            row = self.db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
            return self._proposal(row)

    def decide(self, proposal_id: str, approve: bool, note: str = "", accepted: list[int] | None = None) -> dict:
        """Owner decision. Approval re-checks that the base version is still current.

        accepted: optional indices into the proposal's changes, to approve only some of them.
        """
        with self.store.lock:
            with self.store.transaction():
                self._expire_old()
                row = self.db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
                if row is None:
                    raise ContextError("not_found", "Proposal not found.", 404)
                if row["status"] != "pending":
                    raise ContextError("already_decided", f"This proposal is already {row['status']}.")
                target, base = row["target"], row["base_version"]
                if approve and self._version(target) != base:
                    self._set_status(proposal_id, "stale", "The plan changed after this proposal was made.")
                    stale = True
                else:
                    stale = False
                    if approve:
                        content = json.loads(row["content"])
                        total = len(changes(target, self._content(target, base), content))
                        if accepted is not None:
                            content = apply_selected(target, self._content(target, base), content, accepted)
                            if len(set(accepted)) < total:
                                part = f"Partly approved: {len(set(accepted))} of {total} changes."
                                note = f"{part} {note}".strip()
                        self._write_revision(target, base, content, row["reason"], row["author"], proposal_id)
                    self._set_status(proposal_id, "approved" if approve else "rejected", note[:500])
            if stale:
                raise ContextError("stale", f"The {target} changed after this proposal was made. "
                                            "It was marked stale; ask the assistant for a new one.")
            return self.proposal(proposal_id)

    # -- Internals -----------------------------------------------------------

    def _version(self, target: str) -> int:
        return self.db.execute("SELECT coalesce(max(version), 0) FROM context_revisions WHERE target=?",
                               (target,)).fetchone()[0]

    def _content(self, target: str, version: int) -> dict | None:
        row = self.db.execute("SELECT content FROM context_revisions WHERE target=? AND version=?",
                              (target, version)).fetchone()
        return json.loads(row[0]) if row else None

    def _pending_count(self) -> int:
        return self.db.execute("SELECT count(*) FROM proposals WHERE status='pending' AND expires_at >= ?",
                               (now(),)).fetchone()[0]

    def _check_base(self, target: str, base_version: int):
        if not isinstance(base_version, int) or isinstance(base_version, bool) or base_version < 0:
            raise ContextError("invalid_version", "base_version must be a non-negative integer.", 422)
        current = self._version(target)
        if base_version != current:
            raise ContextError("stale_base", f"The {target} is now at version {current}, not {base_version}. "
                                             "Read it again and base the change on the current version.")

    def _write_revision(self, target, base_version, data, reason, author, proposal_id) -> int:
        version = base_version + 1
        self.db.execute("""INSERT INTO context_revisions(target, version, content, reason, author, proposal_id, created_at)
                           VALUES (?,?,?,?,?,?,?)""",
                        (target, version, _dumps(data), reason, author, proposal_id, now()))
        # Other pending proposals were based on the previous version: they can no longer apply.
        self.db.execute("""UPDATE proposals SET status='stale', decided_at=?, decision_note=?
                           WHERE target=? AND status='pending' AND id IS NOT ?""",
                        (now(), f"Superseded by {target} version {version}.", target, proposal_id))
        return version

    def _set_status(self, proposal_id, status, note):
        self.db.execute("UPDATE proposals SET status=?, decided_at=?, decision_note=? WHERE id=?",
                        (status, now(), note, proposal_id))

    def _expire_old(self):
        """Record expiries; call inside a write transaction."""
        self.db.execute("""UPDATE proposals SET status='expired', decided_at=?, decision_note='Not reviewed in time.'
                           WHERE status='pending' AND expires_at < ?""", (now(), now()))

    def _revision(self, row) -> dict:
        return {"version": row["version"], "content": json.loads(row["content"]), "reason": row["reason"],
                "author": row["author"], "proposal_id": row["proposal_id"], "created_at": row["created_at"]}

    def _proposal(self, row) -> dict:
        target = row["target"]
        content = json.loads(row["content"])
        base = self.db.execute("SELECT content FROM context_revisions WHERE target=? AND version=?",
                               (target, row["base_version"])).fetchone()
        before = json.loads(base[0]) if base else None
        status = row["status"]
        if status == "pending" and row["expires_at"] < now():
            status = "expired"
        applied = None
        if status == "approved":
            revision = self.db.execute("SELECT version, content FROM context_revisions WHERE proposal_id=?",
                                       (row["id"],)).fetchone()
            if revision:
                applied = {"version": revision["version"], "complete": json.loads(revision["content"]) == content,
                           "changes_not_applied": [c for c in changes(target, json.loads(revision["content"]), content)]}
        return {"id": row["id"], "target": target, "base_version": row["base_version"], "status": status,
                "reason": row["reason"], "author": row["author"], "evidence": json.loads(row["evidence"]),
                "content": content, "before": before, "changes": changes(target, before, content),
                "created_at": row["created_at"], "expires_at": row["expires_at"],
                "decided_at": row["decided_at"], "decision_note": row["decision_note"], "applied": applied}


def _reason(reason, default):
    if reason is not None and not isinstance(reason, str):
        raise ContextError("invalid_reason", "The reason must be text.", 422)
    reason = (reason or "").strip() or default
    if not reason:
        raise ContextError("missing_reason", "Explain the reason for the change.", 422)
    if len(reason) > 1000:
        raise ContextError("invalid_reason", "The reason is limited to 1000 characters.", 422)
    return reason


def _same_payload(row, payload) -> bool:
    return (row["target"] == payload["target"] and row["base_version"] == payload["base_version"]
            and json.loads(row["content"]) == payload["content"] and row["reason"] == payload["reason"]
            and json.loads(row["evidence"]) == payload["evidence"])


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
