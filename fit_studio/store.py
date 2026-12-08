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
import uuid
from datetime import date, datetime, timedelta, timezone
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
    [
        # What a connected assistant read or proposed over MCP: tool names and arguments only,
        # never results. Kept to the most recent rows (see ACTIVITY_ROWS).
        """CREATE TABLE assistant_activity (
               id       INTEGER PRIMARY KEY,
               at       TEXT NOT NULL,
               client   TEXT NOT NULL,
               tool     TEXT NOT NULL,
               summary  TEXT NOT NULL)""",
        # The athlete's own settings, such as maximum heart rate. One JSON value per key.
        """CREATE TABLE settings (
               key         TEXT PRIMARY KEY,
               value       TEXT NOT NULL,
               updated_at  TEXT NOT NULL)""",
    ],
    [
        # How a workout felt, written by the athlete: effort 1-10 (RPE) and a short note.
        # The device cannot record either; assistants read them, only the owner writes them.
        """CREATE TABLE workout_feel (
               workout_id  TEXT PRIMARY KEY REFERENCES workouts(id) ON DELETE CASCADE,
               rpe         INTEGER CHECK (rpe IS NULL OR rpe BETWEEN 1 AND 10),
               note        TEXT NOT NULL,
               updated_at  TEXT NOT NULL)""",
        # Best efforts per workout (fastest 5 km, best 20-minute power...), computed once by
        # records.py and recomputed when its method number changes.
        """CREATE TABLE workout_bests (
               workout_id  TEXT PRIMARY KEY REFERENCES workouts(id) ON DELETE CASCADE,
               method      INTEGER NOT NULL,
               bests       TEXT NOT NULL)""",
    ],
]
MAX_NOTE_CHARS = 1000
ACTIVITY_ROWS = 1000
SCHEMA_VERSION = len(MIGRATIONS)
MAX_WORKOUTS = 20_000
DATABASE_NAME = "library.sqlite3"


class FeelProblem(ValueError):
    """Raised when an effort rating or note is not valid."""


class LibraryFull(ValueError):
    """Raised when an import would exceed the library limits."""


class BackupProblem(ValueError):
    """Raised when a file cannot be restored as a library."""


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

    def log_activity(self, client: str, tool: str, summary: str):
        """Record one assistant call. Never raises: logging must not break the tool."""
        try:
            with self.lock, self.transaction():
                cursor = self.db.execute("INSERT INTO assistant_activity(at, client, tool, summary) VALUES (?,?,?,?)",
                                         (now(), client[:120], tool[:60], summary[:300]))
                self.db.execute("DELETE FROM assistant_activity WHERE id <= ?", ((cursor.lastrowid or 0) - ACTIVITY_ROWS,))
        except sqlite3.Error:
            pass

    def activity(self, limit: int = 50) -> dict:
        with self.lock, self.reading():
            rows = self.db.execute("SELECT at, client, tool, summary FROM assistant_activity ORDER BY id DESC LIMIT ?",
                                   (max(1, min(limit, 500)),)).fetchall()
            counts = self.db.execute("""SELECT tool, count(*) AS calls, max(at) AS last FROM assistant_activity
                                        GROUP BY tool ORDER BY calls DESC""").fetchall()
        return {"last_seen": rows[0]["at"] if rows else None, "clients": sorted({row["client"] for row in rows}),
                "items": [dict(row) for row in rows], "by_tool": [dict(row) for row in counts],
                "kept": ACTIVITY_ROWS}

    def setting(self, key: str, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, key: str, value):
        with self.lock, self.transaction():
            if value is None:
                self.db.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                self.db.execute("""INSERT INTO settings(key, value, updated_at) VALUES (?,?,?)
                                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                                (key, _dumps(value), now()))

    def set_feel(self, workout_id: str, rpe, note) -> dict | None:
        """Save how a workout felt. rpe: whole number 1-10 or None; note: text up to MAX_NOTE_CHARS.
        Both empty removes the entry. Returns the saved feel ({} when removed), None if the workout is unknown."""
        if rpe is not None and (isinstance(rpe, bool) or not isinstance(rpe, int) or not 1 <= rpe <= 10):
            raise FeelProblem("Effort must be a whole number from 1 to 10.")
        if note is None:
            note = ""
        if not isinstance(note, str):
            raise FeelProblem("The note must be text.")
        note = note.strip()
        if len(note) > MAX_NOTE_CHARS:
            raise FeelProblem(f"The note is limited to {MAX_NOTE_CHARS} characters.")
        with self.lock, self.transaction():
            if self.db.execute("SELECT 1 FROM workouts WHERE id=?", (workout_id,)).fetchone() is None:
                return None
            if rpe is None and not note:
                self.db.execute("DELETE FROM workout_feel WHERE workout_id=?", (workout_id,))
                return {}
            stamp = now()
            self.db.execute("""INSERT INTO workout_feel(workout_id, rpe, note, updated_at) VALUES (?,?,?,?)
                               ON CONFLICT(workout_id) DO UPDATE SET rpe=excluded.rpe, note=excluded.note,
                               updated_at=excluded.updated_at""", (workout_id, rpe, note, stamp))
        return {"rpe": rpe, "note": note, "updated_at": stamp}

    def feel(self, workout_id: str) -> dict:
        with self.lock:
            row = self.db.execute("SELECT rpe, note, updated_at FROM workout_feel WHERE workout_id=?",
                                  (workout_id,)).fetchone()
        return dict(row) if row else {}

    def workouts_without_bests(self, method: int, sports: list[str]) -> list[str]:
        with self.lock:
            rows = self.db.execute(f"""SELECT w.id FROM workouts w LEFT JOIN workout_bests b ON b.workout_id = w.id
                                       WHERE w.sport IN ({','.join('?' * len(sports))})
                                       AND (b.workout_id IS NULL OR b.method != ?) ORDER BY w.ts""",
                                   [*sports, method]).fetchall()
        return [row[0] for row in rows]

    def save_bests(self, rows: list[tuple[str, int, dict]]):
        with self.lock, self.transaction():
            self.db.executemany("""INSERT INTO workout_bests(workout_id, method, bests) VALUES (?,?,?)
                                   ON CONFLICT(workout_id) DO UPDATE SET method=excluded.method, bests=excluded.bests""",
                                [(workout_id, method, _dumps(bests)) for workout_id, method, bests in rows])

    def cached_bests(self, method: int) -> list[dict]:
        with self.lock:
            rows = self.db.execute("""SELECT w.id, w.ts, w.sport, b.bests FROM workout_bests b JOIN workouts w ON w.id = b.workout_id
                                      WHERE b.method = ? ORDER BY w.ts""", (method,)).fetchall()
        return [{"id": row[0], "ts": row[1], "sport": row[2], "bests": json.loads(row[3])} for row in rows]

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

    def summaries(self, since: date | None = None, until: date | None = None) -> list[dict]:
        """Workout summaries, newest first. since/until (inclusive local days) narrow the query with
        a day of margin on both sides for time zones; callers still filter by their exact local day."""
        where, params = [], []
        if since is not None:
            where.append("w.ts >= ?")
            params.append((since - timedelta(days=1)).isoformat())
        if until is not None:
            where.append("w.ts < ?")
            params.append((until + timedelta(days=2)).isoformat())
        sql = ("SELECT w.summary, f.rpe, f.note FROM workouts w LEFT JOIN workout_feel f ON f.workout_id = w.id"
               + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY w.ts DESC, w.id")
        with self.lock:
            rows = self.db.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = json.loads(row[0])
            if row[1] is not None or row[2]:
                item["feel"] = {"rpe": row[1], "note": row[2]}
            result.append(item)
        return result

    def highest_heart_rate(self, low: int, high: int) -> int | None:
        with self.lock:
            row = self.db.execute("""SELECT max(json_extract(summary, '$.session.fc_max')) FROM workouts
                                     WHERE json_extract(summary, '$.session.fc_max') BETWEEN ? AND ?""", (low, high)).fetchone()
        return round(row[0]) if row and row[0] is not None else None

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

    # -- Backup and restore ---------------------------------------------------

    def backup_to(self, path: Path | str) -> Path:
        """Write a consistent, standalone copy of the whole library to a new file."""
        path = Path(path)
        with self.lock:
            copy = sqlite3.connect(path)
            try:
                self.db.backup(copy)
                copy.execute("PRAGMA journal_mode=DELETE")
            finally:
                copy.close()
        os.chmod(path, 0o600)
        return path

    def restore(self, path: Path | str) -> dict:
        """Replace the library with a backup file written by backup_to().

        Nothing is replaced unless the file is a FIT Studio library: its schema must match
        this app's migrations exactly (no extra tables, triggers or views), it must pass
        SQLite's integrity check, every stored JSON value must parse, and it must respect
        the limits. The current library is saved first to backups/ in the data folder.
        """
        path = Path(path)
        _rollback_header_in_place(path)
        try:
            candidate = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        except sqlite3.Error:
            raise BackupProblem("This is not a FIT Studio backup.") from None
        try:
            try:
                candidate.execute("PRAGMA trusted_schema=OFF")
                version = candidate.execute("PRAGMA user_version").fetchone()[0]
                schema = set(candidate.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall())
            except sqlite3.DatabaseError:
                raise BackupProblem("This is not a FIT Studio backup.") from None
            if version > SCHEMA_VERSION:
                raise BackupProblem("This backup comes from a newer FIT Studio. Update the app first.")
            if version < 1 or schema != _reference_schema(version):
                raise BackupProblem("This is not a FIT Studio backup.")
            try:
                if candidate.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupProblem("The backup file is damaged.")
                count = candidate.execute("SELECT count(*) FROM workouts").fetchone()[0]
                if count > MAX_WORKOUTS:
                    raise BackupProblem(f"The backup has more than {MAX_WORKOUTS:,} workouts.")
                _check_json(candidate, version)
            except sqlite3.DatabaseError:
                raise BackupProblem("The backup file is damaged.") from None
            with self.lock:
                folder = self.data_dir / "backups"
                folder.mkdir(exist_ok=True, mode=0o700)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                saved = self.backup_to(folder / f"before-restore-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3")
                candidate.backup(self.db)
                self.db.execute("PRAGMA journal_mode=WAL")
                self._migrate()
            return {"workouts": count, "previous_library_saved_to": str(saved)}
        finally:
            candidate.close()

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


def _rollback_header_in_place(path: Path):
    """Mark a database file as rollback-journal mode, so it opens read-only without -wal/-shm files."""
    with open(path, "r+b") as handle:
        header = handle.read(100)
        if len(header) == 100 and header[:16] == b"SQLite format 3\x00" and header[18:20] == b"\x02\x02":
            handle.seek(18)
            handle.write(b"\x01\x01")


def _reference_schema(version: int) -> set:
    """sqlite_master as this app creates it at a schema version."""
    reference = sqlite3.connect(":memory:")
    try:
        for step in MIGRATIONS[:version]:
            for statement in step:
                reference.execute(statement)
        return set(reference.execute("SELECT type, name, tbl_name, sql FROM sqlite_master").fetchall())
    finally:
        reference.close()


# JSON columns per table, checked row by row before a restore.
_JSON_COLUMNS = {"workouts": ["summary", "body"], "context_revisions": ["content"],
                 "proposals": ["content", "evidence"], "diary_questions": ["evidence"], "settings": ["value"],
                 "workout_bests": ["bests"]}


def _check_json(db: sqlite3.Connection, version: int):
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, columns in _JSON_COLUMNS.items():
        if table not in present:
            continue
        for row in db.execute(f"SELECT {', '.join(columns)} FROM {table}"):
            for value in row:
                try:
                    json.loads(value)
                except (TypeError, ValueError):
                    raise BackupProblem("The backup file is damaged: a stored value is not valid.") from None


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
