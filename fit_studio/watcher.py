"""Import new workout files from a folder, for example where a watch or phone app exports them.

A small polling loop with no extra dependency: every few seconds it lists the folder
(and its subfolders), skips files it has already seen and files still being written,
and imports the rest exactly like a dashboard upload. Re-importing is harmless,
because workout ids are derived from content.
"""
from __future__ import annotations

from typing import Any

import hashlib
import threading
from pathlib import Path

from .importers import ImportProblem, parse_upload
from .records import fill_cache
from .store import LibraryFull, LibraryStore, now

EXTENSIONS = {".fit", ".gpx", ".tcx", ".gz", ".json", ".jsonl"}
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_FILES = 5000
SETTLE_SECONDS = 2.0


class FolderWatcher:
    def __init__(self, store: LibraryStore, folder: Path | str, interval: float = 5.0):
        self.store = store
        self.folder = Path(folder).expanduser().resolve()
        self.interval = interval
        self.seen: dict[str, tuple[int, int]] = {}
        self.state: dict[str, Any] = {"folder": str(self.folder), "imported": 0, "duplicates": 0, "errors": [],
                      "last_scan": None, "last_import": None}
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
            found = []
            for path in self.folder.rglob("*"):
                if path.suffix.lower() in EXTENSIONS and not path.name.startswith(".") and path.is_file():
                    found.append((path, path.stat()))
        except OSError as error:
            self._error(str(self.folder), f"Cannot read the folder: {error.strerror or error}")
            return 0
        # Newest first, so a very large folder still brings in recent workouts.
        found.sort(key=lambda item: item[1].st_mtime, reverse=True)
        if len(found) > MAX_FILES and self.state.get("truncated") != len(found):
            self.state["truncated"] = len(found)
            self._error(str(self.folder), f"{len(found):,} files found; only the newest {MAX_FILES:,} are watched.")
        for path, stat in found[:MAX_FILES]:
            signature = (stat.st_size, stat.st_mtime_ns)
            if self.seen.get(str(path)) == signature or time.time() - stat.st_mtime < settle:
                continue
            self.seen[str(path)] = signature
            if stat.st_size == 0 or stat.st_size > MAX_FILE_BYTES:
                self._error(path.name, "Skipped: empty or larger than 32 MB.")
                continue
            try:
                raw = path.read_bytes()
                parsed = parse_upload(raw, path.name)
                result = self.store.add(parsed, (hashlib.sha256(raw).hexdigest(), path.name, raw))
            except (ImportProblem, LibraryFull) as error:
                self._error(path.name, str(error))
                continue
            except OSError as error:
                self._error(path.name, f"Cannot read the file: {error.strerror or error}")
                continue
            if result["added"]:
                try:
                    fill_cache(self.store)
                except Exception:  # noqa: BLE001 - computed again when the Progress page is read
                    pass
            added += len(result["added"])
            self.state["imported"] += len(result["added"])
            self.state["duplicates"] += result["duplicates"]
            if result["added"]:
                self.state["last_import"] = {"file": path.name, "workouts": len(result["added"]), "at": now()}
        self.state["last_scan"] = now()
        return added

    def _error(self, name: str, message: str):
        self.state["errors"] = ([{"file": name, "message": message[:300], "at": now()}] + self.state["errors"])[:10]
