"""Persistent local library: one SQLite file on this computer.

Original uploads are kept byte-for-byte next to the normalized workouts, so a
library can always be rebuilt or re-exported from what was actually imported.
The same file is opened by the dashboard and by the MCP server; SQLite's WAL
mode lets them read concurrently while writes are serialized.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

# One entry per schema version; never edit a released step, append a new one.
MIGRATIONS = [
    [
        """CREATE TABLE sources (
               sha256      TEXT PRIMARY KEY,
               filename    TEXT NOT NULL,
               size        INTEGER NOT NULL,
               data        BLOB NOT NULL,
               imported_at TEXT NOT NULL)""",
        """CREATE TABLE workouts (
               id            TEXT PRIMARY KEY,
               ts            TEXT NOT NULL,
               sport         TEXT,
               source_sha256 TEXT REFERENCES sources(sha256),
               summary       TEXT NOT NULL,
               body          TEXT NOT NULL,
               added_at      TEXT NOT NULL)""",
        "CREATE INDEX workouts_by_time ON workouts(ts DESC)",
        "CREATE INDEX workouts_by_source ON workouts(source_sha256)",
    ],
    [
        # Goal and plan: every accepted change is a new immutable revision.
        """CREATE TABLE context_revisions (
               target      TEXT NOT NULL CHECK (target IN ('goal', 'plan')),
               version     INTEGER NOT NULL CHECK (version > 0),
               content     TEXT NOT NULL,
               reason      TEXT NOT NULL,
               author      TEXT NOT NULL,
               proposal_id TEXT,
               created_at  TEXT NOT NULL,
               PRIMARY KEY (target, version))""",
        # Changes suggested by an assistant; only the owner can apply them.
        """CREATE TABLE proposals (
               id            TEXT PRIMARY KEY,
               target        TEXT NOT NULL CHECK (target IN ('goal', 'plan')),
               base_version  INTEGER NOT NULL CHECK (base_version >= 0),
               content       TEXT NOT NULL,
               reason        TEXT NOT NULL,
               author        TEXT NOT NULL,
               evidence      TEXT NOT NULL,
               status        TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'stale', 'expired')),
               request_key   TEXT UNIQUE,
               created_at    TEXT NOT NULL,
               expires_at    TEXT NOT NULL,
               decided_at    TEXT,
               decision_note TEXT)""",
        "CREATE INDEX proposals_by_status ON proposals(status, created_at)",
    ],
    [
        # Diary questions: what the athlete wants to find out, the workouts that answer it,
        # and the conclusion. Every edit appends a version.
        """CREATE TABLE diary_questions (
               id          TEXT NOT NULL,
               version     INTEGER NOT NULL CHECK (version > 0),
               title       TEXT NOT NULL,
               sport       TEXT,
               notes       TEXT NOT NULL,
               conclusion  TEXT NOT NULL,
               closed      INTEGER NOT NULL CHECK (closed IN (0, 1)),
               evidence    TEXT NOT NULL,
               created_at  TEXT NOT NULL,
               PRIMARY KEY (id, version))""",
    ],
]
SCHEMA_VERSION = len(MIGRATIONS)
MAX_WORKOUTS = 20_000
DATABASE_NAME = "library.sqlite3"


class LibraryFull(ValueError):
    """Raised when an import would exceed the library limits."""


def default_data_dir() -> Path:
    configured = os.environ.get("FIT_STUDIO_DATA")
    return Path(configured).expanduser() if configured else Path.home() / ".fit-studio"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def summary(workout: dict) -> dict:
    """The fields the library list needs, computed once at import time."""
    keys = ["id", "sport", "ts", "session", "quality", "provenance", "metric_units"]
    return {key: workout.get(key) for key in keys} | {
        "lap_count": len(workout.get("laps", workout.get("swim_sets", []))),
        "sample_count": len(workout.get("samples", {}).get("rows", [])),
    }


class LibraryStore:
    def __init__(self, data_dir: Path | str | None = None):
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.data_dir / DATABASE_NAME
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        os.chmod(self.path, 0o600)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=10000")
        self._migrate()

    # -- Schema --------------------------------------------------------------

    def _migrate(self):
        with self.lock, self.transaction():
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"This library was created by a newer FIT Studio (schema {version}). Update the app.")
            # executescript() would commit implicitly; run statements one by one instead.
            for step in MIGRATIONS[version:]:
                for statement in step:
                    self.db.execute(statement)
            self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def transaction(self):
        return _Transaction(self.db)

    def reading(self):
        """A read transaction: several SELECTs see one consistent state, without taking the write lock."""
        return _Transaction(self.db, "BEGIN DEFERRED")

    # -- Writes --------------------------------------------------------------

    def add(self, workouts: list[dict], source: tuple[str, str, bytes] | None = None) -> dict:
        """Store parsed workouts and, optionally, the original upload (sha256, filename, bytes).

        Re-importing the same content is a no-op: workout ids are content-derived.
        """
        with self.lock, self.transaction():
            existing = {row[0] for row in self.db.execute(
                f"SELECT id FROM workouts WHERE id IN ({','.join('?' * len(workouts))})",
                [w["id"] for w in workouts])} if workouts else set()
            additions = {w["id"]: w for w in workouts if w["id"] not in existing}
            count = self.db.execute("SELECT count(*) FROM workouts").fetchone()[0]
            if count + len(additions) > MAX_WORKOUTS:
                raise LibraryFull(f"The library is limited to {MAX_WORKOUTS:,} workouts.")
            source_sha = None
            if source and additions:
                source_sha, filename, data = source
                self.db.execute(
                    "INSERT OR IGNORE INTO sources(sha256, filename, size, data, imported_at) VALUES (?,?,?,?,?)",
                    (source_sha, filename, len(data), data, now()))
            stamp = now()
            self.db.executemany(
                "INSERT INTO workouts(id, ts, sport, source_sha256, summary, body, added_at) VALUES (?,?,?,?,?,?,?)",
                [(w["id"], w["ts"], w.get("sport"), source_sha,
                  _dumps(summary(w)), _dumps(w), stamp) for w in additions.values()])
        return {"added": list(additions), "duplicates": len(workouts) - len(additions)}

    def delete(self, workout_id: str) -> bool:
        """Remove a workout; drop its original file once no other workout uses it."""
        with self.lock, self.transaction():
            row = self.db.execute("SELECT source_sha256 FROM workouts WHERE id=?", (workout_id,)).fetchone()
            if row is None:
                return False
            self.db.execute("DELETE FROM workouts WHERE id=?", (workout_id,))
            if row[0]:
                self.db.execute("""DELETE FROM sources WHERE sha256=? AND NOT EXISTS
                                   (SELECT 1 FROM workouts WHERE source_sha256=?)""", (row[0], row[0]))
        return True

    # -- Reads ---------------------------------------------------------------

    def summaries(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT summary FROM workouts ORDER BY ts DESC, id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def get(self, workout_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT body FROM workouts WHERE id=?", (workout_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def get_many(self, ids: list[str]) -> list[dict] | None:
        """Return the workouts in the requested order, or None if any id is missing."""
        if not ids:
            return []
        with self.lock:
            rows = {row[0]: row[1] for row in self.db.execute(
                f"SELECT id, body FROM workouts WHERE id IN ({','.join('?' * len(ids))})", ids)}
        if len(rows) != len(set(ids)):
            return None
        return [json.loads(rows[i]) for i in ids]

    def source(self, workout_id: str) -> tuple[str, bytes] | None:
        with self.lock:
            row = self.db.execute("""SELECT s.filename, s.data FROM workouts w
                                     JOIN sources s ON s.sha256 = w.source_sha256
                                     WHERE w.id=?""", (workout_id,)).fetchone()
        return (row[0], bytes(row[1])) if row else None

    def stats(self) -> dict:
        with self.lock:
            workouts = self.db.execute("SELECT count(*) FROM workouts").fetchone()[0]
            sources, size = self.db.execute("SELECT count(*), coalesce(sum(size), 0) FROM sources").fetchone()
        return {"workouts": workouts, "original_files": sources, "original_bytes": size}

    def close(self):
        with self.lock:
            self.db.close()


class _Transaction:
    """BEGIN IMMEDIATE … COMMIT, rolled back on error (autocommit connection)."""

    def __init__(self, db, begin="BEGIN IMMEDIATE"):
        self.db = db
        self.begin = begin

    def __enter__(self):
        self.db.execute(self.begin)

    def __exit__(self, kind, value, traceback):
        self.db.execute("ROLLBACK" if kind else "COMMIT")
        return False


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
