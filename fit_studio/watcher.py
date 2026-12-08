"""Import new workout files from a folder, for example where a watch or phone app exports them.

A small polling loop with no extra dependency: every few seconds it lists the folder
(and its subfolders), skips files it has already read and files still being written,
and imports the rest exactly like a dashboard upload. Which files were read is kept in the
library, so a restart does not read them all again; a file that changes is read again, and
a file that failed is tried once more after an hour.
ZIP archives (a Strava or Apple Health export) and an unzipped Apple Health export folder
are imported too. Files are never moved or deleted. Re-importing is harmless, because
workout ids are derived from content.
"""
from __future__ import annotations

from typing import Any

import threading
from datetime import datetime, timezone
from pathlib import Path

from . import applehealth
from .importers import ImportProblem
from .ingest import after_import, import_apple_folder, import_archive, import_bytes
from .store import LibraryFull, LibraryStore, now

EXTENSIONS = {".fit", ".gpx", ".tcx", ".gz", ".json", ".jsonl", ".zip"}
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024 * 1024
MAX_FILES = 5000
MAX_ENTRIES = 50_000
SETTLE_SECONDS = 2.0
# A file that failed is read once more after this long, even if unchanged: a file may be listed
# before all of it is on this computer (for example while a cloud folder downloads it). If it
# fails again it is marked "error_final" and left alone until it changes.
ERROR_RETRY_SECONDS = 3600


def check_folder(text: str, data_dir: Path) -> Path:
    """A folder the athlete chose to watch: it must exist, and not be a whole disk, the home
    folder or the library folder itself (every few seconds the whole tree is listed)."""
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("Give the full path of the folder, e.g. /Users/you/Workouts.")
    path = path.resolve()
    if not path.is_dir():
        raise ValueError(f"This folder does not exist: {path}")
    home = Path.home().resolve()
    if path == home or path.parent == path or path in home.parents:
        raise ValueError("Choose a folder for workout files, not the whole home folder or disk.")
    if path == data_dir.resolve() or data_dir.resolve() in path.parents:
        raise ValueError("Choose a folder outside the library folder.")
    return path


class FolderWatcher:
    def __init__(self, store: LibraryStore, folder: Path | str, interval: float = 5.0):
        self.store = store
        self.folder = Path(folder).expanduser().resolve()
        self.interval = interval
        self.seen: dict[str, tuple[int, int]] = {}
        self.state: dict[str, Any] = {"folder": str(self.folder), "imported": 0, "duplicates": 0, "errors": [],
                      "last_scan": None, "last_import": None, "records": [], "busy": None}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        if not self.folder.is_dir():
            raise ValueError(f"The folder to watch does not exist: {self.folder}")
        self._thread = threading.Thread(target=self._run, name="fit-studio-watch", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.scan()
            except Exception as error:  # keep watching; report the problem in the dashboard
                self._error(str(self.folder), f"Unexpected error: {error}")
            self._stop.wait(self.interval)

    def scan(self, settle: float = SETTLE_SECONDS) -> int:
        """Import new or changed files once; return how many workouts were added."""
        import time

        added = 0
        try:
            apple = [path.parent for path in self.folder.rglob(applehealth.EXPORT_NAME)
                     if path.is_file() and applehealth.is_export_folder(path.parent)]
            found = []
            for count, path in enumerate(self.folder.rglob("*")):
                if count >= MAX_ENTRIES:
                    self._error(str(self.folder), f"More than {MAX_ENTRIES:,} files and folders: choose a smaller folder.")
                    break
                if (path.suffix.lower() in EXTENSIONS and not path.name.startswith(".") and path.is_file()
                        and not any(folder in path.parents for folder in apple)):
                    found.append((path, path.stat()))
            found += [(folder / applehealth.EXPORT_NAME, (folder / applehealth.EXPORT_NAME).stat()) for folder in apple]
        except OSError as error:
            self._error(str(self.folder), f"Cannot read the folder: {error.strerror or error}")
            return 0
        # Newest first, so a very large folder still brings in recent workouts.
        found.sort(key=lambda item: item[1].st_mtime, reverse=True)
        if len(found) > MAX_FILES and self.state.get("truncated") != len(found):
            self.state["truncated"] = len(found)
            self._error(str(self.folder), f"{len(found):,} files found; only the newest {MAX_FILES:,} are watched.")
        found = found[:MAX_FILES]
        remembered = self.store.watched([str(path) for path, _ in found])
        for path, stat in found:
            signature = (stat.st_size, stat.st_mtime_ns)
            key = str(path)
            known = remembered.get(key)
            retry = bool(known and known[:2] == signature and known[2] == "error" and _age(known[3]) > ERROR_RETRY_SECONDS)
            if time.time() - stat.st_mtime < settle or (not retry and (
                    self.seen.get(key) == signature or (known and known[:2] == signature))):
                continue
            self.seen[key] = signature
            outcome = self._import(path, stat.st_size)
            status = "error_final" if retry and outcome["status"] == "error" else outcome["status"]
            self.store.mark_watched(key, stat.st_size, stat.st_mtime_ns, status)
            added += len(outcome["added"])
        self.state["last_scan"] = now()
        return added

    def _import(self, path: Path, size: int) -> dict:
        is_apple = path.name == applehealth.EXPORT_NAME
        is_zip = path.suffix.lower() == ".zip"
        limit = MAX_ARCHIVE_BYTES if is_zip or is_apple else MAX_FILE_BYTES
        name = path.parent.name if is_apple else path.name
        if size == 0 or size > limit:
            self._error(name, f"Skipped: empty or larger than {limit // 1024 // 1024:,} MB.")
            return {"status": "skipped", "added": []}
        self.state["busy"] = name
        try:
            if is_apple:
                result = import_apple_folder(self.store, path.parent)
            elif is_zip:
                result = import_archive(self.store, path)
            else:
                result = import_bytes(self.store, path.read_bytes(), path.name)
                result["records"] = after_import(self.store, result["added"])
                result["errors"] = []
        except (ImportProblem, LibraryFull) as error:
            self._error(name, str(error))
            return {"status": "error", "added": []}
        except OSError as error:
            self._error(name, f"Cannot read the file: {error.strerror or error}")
            return {"status": "error", "added": []}
        finally:
            self.state["busy"] = None
        for problem in result.get("errors", [])[:5]:
            self._error(f"{name} › {problem['file']}", problem["message"])
        self.state["imported"] += len(result["added"])
        self.state["duplicates"] += result["duplicates"]
        if result["added"]:
            self.state["last_import"] = {"file": name, "workouts": len(result["added"]), "at": now()}
        if result.get("records"):
            self.state["records"] = (result["records"] + self.state["records"])[:20]
        return {"status": "imported" if result["added"] else "duplicate", "added": result["added"]}

    def _error(self, name: str, message: str):
        self.state["errors"] = ([{"file": name, "message": message[:300], "at": now()}] + self.state["errors"])[:10]


def _age(stamp: str) -> float:
    """Seconds since a stored ISO time; infinite when it cannot be read."""
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds()
    except (AttributeError, ValueError):
        return float("inf")
