"""Loopback-only API over the persistent local library."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .context import ContextError, TrainingContext
from .diary import Diary
from .duplicates import count_again, dismiss as dismiss_duplicate, duplicates_of, exclude as exclude_duplicate, flagged
from .demo import demo_workouts, seed_demo_context, seed_demo_feel
from .analysis import hr_spike_times
from .compare import compare
from .exports import build_export
from .heatmap import heatmap
from .importers import ImportProblem
from .ingest import after_import, import_archive, import_bytes
from .load import training_load
from .recovery import recovery
from .mcp_http import DEFAULT_PORT as MCP_HTTP_PORT, HttpMcp, ensure_token, rotate_token
from .pack import HEADINGS, build_pack, to_markdown
from .planexport import plan_calendar, workouts_zip
from .sandbox import MARKER as SANDBOX_MARKER, paths as sandbox_paths, tour as sandbox_tour
from .records import cached, efficiency, fill_cache, records, workout_records
from .splits import SplitProblem, custom_splits
from .store import MAX_WORKOUTS, BackupProblem, FeelProblem, GearProblem, LibraryFull, LibraryStore, default_data_dir
from .training import Training
from .watcher import FolderWatcher, check_folder
from .zones import MAX_MAX_HR, MIN_MAX_HR, ZONE_BOUNDS_PCT, check_max_hr, time_in_zones

PACKAGE = Path(__file__).resolve().parent
STATIC = PACKAGE / "static"
RUN_SCRIPT = PACKAGE.parent / "run.py"  # present in a downloaded copy, absent when installed
IN_CHECKOUT = RUN_SCRIPT.is_file() and (PACKAGE.parent / "pyproject.toml").is_file()
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_BACKUP_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"]
# In a container the servers listen on all of the container's interfaces; publish ports on the host's loopback only.
LISTEN_HOST = "0.0.0.0" if os.environ.get("FIT_STUDIO_CONTAINER") == "1" else "127.0.0.1"  # noqa: S104
mimetypes.add_type("application/manifest+json", ".webmanifest")


def open_folder(folder: Path) -> dict:
    """Open a folder in Finder, Explorer or the desktop's file manager."""
    folder_text = str(folder)
    command = (["open", folder_text] if sys.platform == "darwin" else ["explorer", folder_text] if os.name == "nt"
               else ["xdg-open", folder_text])
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: S603 - fixed program, own folder
    except OSError:
        raise HTTPException(501, "Cannot open a file manager on this computer.") from None
    return {"opened": folder_text}


class NoFolderDialog(Exception):
    """This computer has no folder dialog FIT Studio can open (a container, or Linux without zenity or kdialog)."""


def choose_folder(start: Path, prompt: str = "Folder to watch for new workouts") -> str | None:
    """Ask for a folder with the operating system's own dialog, on this computer. None when cancelled.
    The start folder and the prompt are passed as arguments or environment, never spliced into a script."""
    if LISTEN_HOST != "127.0.0.1":
        raise NoFolderDialog("Choosing a folder needs a desktop: type the path instead.")
    start = start if start.is_dir() else Path.home()
    env = None
    if sys.platform == "darwin":
        script = ["on run argv", "activate", "try",
                  "return POSIX path of (choose folder with prompt (item 2 of argv) default location (POSIX file (item 1 of argv)))",
                  "on error number -128", 'return ""', "end try", "end run"]
        command = ["osascript", *[part for line in script for part in ("-e", line)], str(start), prompt]
    elif os.name == "nt":
        command = ["powershell", "-NoProfile", "-STA", "-Command",
                   "Add-Type -AssemblyName System.Windows.Forms; [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                   "$d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = $env:FIT_STUDIO_PROMPT; "
                   "$d.SelectedPath = $env:FIT_STUDIO_START; if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"]
        env = {**os.environ, "FIT_STUDIO_PROMPT": prompt, "FIT_STUDIO_START": str(start)}
    elif shutil.which("zenity"):
        command = ["zenity", "--file-selection", "--directory", f"--title={prompt}", f"--filename={start}{os.sep}"]
    elif shutil.which("kdialog"):
        command = ["kdialog", "--getexistingdirectory", str(start), "--title", prompt]
    else:
        raise NoFolderDialog("No folder dialog is available on this computer: type the path instead.")
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env,  # noqa: S603 - fixed program
                                timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    chosen = result.stdout.strip() if result.returncode == 0 else ""
    if len(chosen) > 1:
        chosen = chosen.rstrip("/\\") or chosen
    return chosen or None


def _quietly(function, *args):
    """Run a cache fill; a failure there must never fail an import or the startup."""
    try:
        return function(*args)
    except Exception:  # noqa: BLE001 - the cache is rebuilt on the next read
        return None


def default_inbox(store: LibraryStore) -> Path:
    """The folder watched unless the athlete chooses another: visible in the home folder for the
    default library, inside the library folder for any other."""
    if store.data_dir.resolve() == default_data_dir().resolve():
        return Path.home() / "FIT Studio Inbox"
    return store.data_dir / "Inbox"


def create_app(data_dir: Path | str | None = None, watch: Path | str | None = None, inbox: bool = False,
               mcp_http: bool = False) -> FastAPI:
    """watch: a folder given on the command line, for this run only. inbox: watch the folder saved in
    settings, or the default inbox (created if missing), unless the athlete turned watching off.
    mcp_http: start the MCP server over HTTP if the athlete turned it on in Settings."""
    app = FastAPI(title="FIT Studio", docs_url=None, redoc_url=None, openapi_url=None)
    store = LibraryStore(data_dir)
    app.state.store = store
    app.state.watcher = None
    app.state.watch_source = None
    app.state.watch_lock = threading.Lock()
    app.state.dialog_lock = threading.Lock()

    def start_watching(folder: Path, source: str):
        if app.state.watcher:
            app.state.watcher.stop()
        app.state.watcher = FolderWatcher(store, folder)
        app.state.watcher.start()
        app.state.watch_source = source

    if watch:
        start_watching(Path(watch), "command_line")
    elif inbox and store.setting("watch_enabled", True):
        saved = store.setting("watch_folder")
        try:
            if saved:
                start_watching(Path(saved), "setting")
            else:
                folder = default_inbox(store)
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                start_watching(folder, "default")
        except (ValueError, OSError):
            app.state.watcher = None  # reported in the dashboard: the saved folder is missing
    app.state.mcp_http = HttpMcp(store.data_dir, host=LISTEN_HOST)
    if mcp_http and store.setting("mcp_http_enabled", False):
        app.state.mcp_http.start(store.setting("mcp_http_port", MCP_HTTP_PORT), store.setting("mcp_http_read_only", False))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)
    # Best efforts for workouts imported by an older version, computed once in the background.
    threading.Thread(target=_quietly, args=(fill_cache, store), name="fit-studio-bests", daemon=True).start()

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        # Writes must come from this page: same origin and the app's own header,
        # so another website open in the browser cannot change the library.
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("origin")
            if origin and (urlparse(origin).netloc != request.headers.get("host") or urlparse(origin).scheme != "http"):
                return JSONResponse({"detail": "Cross-origin requests are not allowed."}, status_code=403)
            if request.headers.get("x-fit-studio") != "1":
                return JSONResponse({"detail": "Invalid local request."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        return response

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    def status():
        args = [str(RUN_SCRIPT), "--mcp"] if IN_CHECKOUT else ["-m", "fit_studio", "--mcp"]
        if store.data_dir != default_data_dir():
            args += ["--data-dir", str(store.data_dir)]
        return {"name": "FIT Studio", "version": __version__, "storage": "sqlite",
                "network": "loopback", "library": store.stats(), "data_dir": str(store.data_dir),
                "mcp": {"command": sys.executable, "args": args}, "sandbox": bool(store.setting("sandbox", False)),
                "watch": app.state.watcher.state if app.state.watcher else None}

    # -- Assistants: MCP over stdio (a command) or HTTP (a URL) ------------------------

    def connect_info() -> dict:
        http = app.state.mcp_http
        token = ensure_token(store)
        port = http.port if http.running else store.setting("mcp_http_port", MCP_HTTP_PORT)
        base = f"http://127.0.0.1:{port}"
        return {"stdio": status()["mcp"],
                "http": {"enabled": bool(store.setting("mcp_http_enabled", False)), "running": http.running,
                         "error": http.error, "port": port, "read_only": bool(store.setting("mcp_http_read_only", False)),
                         "url": f"{base}/mcp", "url_with_token": f"{base}/{token}/mcp", "token": token,
                         "container": LISTEN_HOST != "127.0.0.1"}}

    @app.get("/api/connect")
    def connect():
        return connect_info()

    @app.put("/api/connect/http")
    async def connect_http(request: Request):
        body = await json_body(request)
        enabled, read_only = body.get("enabled"), body.get("read_only", False)
        port = body.get("port", store.setting("mcp_http_port", MCP_HTTP_PORT))
        if not isinstance(enabled, bool) or not isinstance(read_only, bool):
            raise HTTPException(422, "enabled and read_only must be true or false.")
        if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535 or port == request.url.port:
            raise HTTPException(422, "Choose a port between 1024 and 65535, other than the dashboard's.")
        http = app.state.mcp_http
        if enabled:
            await asyncio.to_thread(http.start, port, read_only)
            deadline = time.monotonic() + 5
            while not http.running and not http.error and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            if not http.running:
                error = http.error
                await asyncio.to_thread(http.stop)
                raise HTTPException(409, error or "The HTTP server did not start.")
        else:
            await asyncio.to_thread(http.stop)
        store.set_setting("mcp_http_enabled", enabled)
        store.set_setting("mcp_http_read_only", read_only)
        store.set_setting("mcp_http_port", port)
        return connect_info()

    @app.post("/api/connect/token")
    def connect_token():
        rotate_token(store)
        return connect_info()

    # -- Watched folder ------------------------------------------------------------

    def watch_info() -> dict:
        watcher = app.state.watcher
        saved = store.setting("watch_folder")
        return {"enabled": watcher is not None, "source": app.state.watch_source,
                "folder": str(watcher.folder) if watcher else (saved or str(default_inbox(store))),
                "default_folder": str(default_inbox(store)), "saved_folder": saved,
                "state": watcher.state if watcher else None,
                "missing": bool(inbox and not watcher and store.setting("watch_enabled", True)),
                "fixed": app.state.watch_source == "command_line"}

    @app.get("/api/watch")
    def get_watch():
        return watch_info()

    @app.put("/api/watch")
    async def put_watch(request: Request):
        if app.state.watch_source == "command_line":
            raise HTTPException(409, "The folder was chosen with --watch when FIT Studio started.")
        body = await json_body(request)
        enabled = body.get("enabled", True)
        folder = body.get("folder")
        if not isinstance(enabled, bool) or (folder is not None and not isinstance(folder, str)):
            raise HTTPException(400, "Send enabled: true or false and folder as text or null.")
        with app.state.watch_lock:
            if not enabled:
                if app.state.watcher:
                    app.state.watcher.stop()
                app.state.watcher, app.state.watch_source = None, None
                store.set_setting("watch_enabled", False)
                return watch_info()
            if folder and folder.strip():
                try:
                    path = check_folder(folder.strip(), store.data_dir)
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
                source, saved = "setting", str(path)
            else:
                path = default_inbox(store)
                path.mkdir(parents=True, exist_ok=True, mode=0o700)
                source, saved = "default", None
            start_watching(path, source)
            store.set_setting("watch_folder", saved)
            store.set_setting("watch_enabled", None)  # default: on
        return watch_info()

    @app.post("/api/watch/scan")
    async def scan_now():
        if not app.state.watcher:
            raise HTTPException(409, "No folder is being watched.")
        added = await run_in_threadpool(app.state.watcher.scan, 0)
        return {"added": added, **watch_info()}

    @app.post("/api/watch/choose")
    async def choose_watch_folder():
        """Open the system's folder dialog on this computer and return the chosen path (null if cancelled).
        Watching starts only when the page then saves it with PUT /api/watch."""
        if app.state.watch_source == "command_line":
            raise HTTPException(409, "The folder was chosen with --watch when FIT Studio started.")
        if not app.state.dialog_lock.acquire(blocking=False):
            raise HTTPException(409, "A folder dialog is already open.")
        try:
            start = app.state.watcher.folder if app.state.watcher else default_inbox(store)
            folder = await run_in_threadpool(choose_folder, start)
        except NoFolderDialog as error:
            raise HTTPException(501, str(error)) from None
        finally:
            app.state.dialog_lock.release()
        return {"folder": folder}

    @app.post("/api/watch/reveal")
    def reveal_folder():
        """Open the watched folder in Finder, Explorer or the desktop's file manager."""
        if not app.state.watcher:
            raise HTTPException(409, "No folder is being watched.")
        return open_folder(app.state.watcher.folder)

    # -- Sandbox: a practice library with a guided tour (sandbox.py) ------------------

    def sandbox_folders() -> dict[str, Path]:
        root = store.data_dir.parent
        if not store.setting("sandbox", False) or not (root / SANDBOX_MARKER).exists():
            raise HTTPException(404, "This library is not a sandbox.")
        return sandbox_paths(root)

    @app.get("/api/sandbox")
    def sandbox_state():
        folders = sandbox_folders()
        return {**sandbox_tour(store, app.state.context), "folders": {k: str(v) for k, v in folders.items()},
                "samples": sorted(p.name for p in folders["samples"].iterdir() if not p.name.startswith("."))}

    @app.post("/api/sandbox/reveal/{which}")
    def sandbox_reveal(which: str):
        folders = sandbox_folders()
        if which not in {"inbox", "samples", "root"}:
            raise HTTPException(404, "Unknown folder.")
        return open_folder(folders[which])

    @app.post("/api/sandbox/assistant")
    async def sandbox_assistant():
        folders = sandbox_folders()
        from .example_assistant import run as run_example
        try:
            return await asyncio.to_thread(run_example, folders["library"])
        except Exception as error:  # noqa: BLE001 - shown to the athlete; the sandbox must not crash
            raise HTTPException(500, f"The example assistant stopped: {error}") from None

    @app.get("/api/workouts")
    def workouts():
        items = store.summaries()
        twins, excluded = flagged(store, items), store.excluded_duplicates()
        for item in items:
            if item["id"] in twins:
                item["possible_duplicates"] = twins[item["id"]]
            if item["id"] in excluded:
                item["not_counted_duplicate_of"] = excluded[item["id"]]
        return {"workouts": items}

    @app.post("/api/workouts/{workout_id}/duplicate")
    async def mark_duplicate(workout_id: str, request: Request):
        """Leave this workout out of every count, as a second recording of other_id."""
        body = await json_body(request)
        other = body.get("other_id")
        if not isinstance(other, str) or other not in {d["id"] for d in duplicates_of(store, workout_id)}:
            raise HTTPException(409, "Only a workout flagged as a possible duplicate of other_id can be left out.")
        exclude_duplicate(store, workout_id, other)
        return {"not_counted_duplicate_of": other}

    @app.post("/api/workouts/{workout_id}/count-again")
    def count_workout_again(workout_id: str):
        if not count_again(store, workout_id):
            raise HTTPException(404, "This workout is not marked as a duplicate.")
        return {"counted": True}

    @app.post("/api/workouts/{workout_id}/not-duplicate")
    async def not_duplicate(workout_id: str, request: Request):
        body = await json_body(request)
        other = body.get("other_id")
        if not isinstance(other, str) or other == workout_id or store.get(workout_id) is None or store.get(other) is None:
            raise HTTPException(400, "Send other_id: the id of the other workout.")
        dismiss_duplicate(store, workout_id, other)
        return {"dismissed": True}

    @app.get("/api/workouts/{workout_id}")
    def workout(workout_id: str):
        item = store.get(workout_id)
        if item is None:
            raise HTTPException(404, "Workout not found.")
        # Full decoded sources are available only through the explicit detailed export.
        analysis = next(iter(cached(store, [workout_id])), {}).get("bests", {})
        extra = {"drift": analysis.get("drift"), "clean": analysis.get("clean"), "reps": analysis.get("reps")}
        if (analysis.get("clean") or {}).get("hr_spikes"):
            samples = item.get("samples") or {}
            extra["hr_spike_times"] = hr_spike_times(samples.get("fields") or [], samples.get("rows") or [])
        return {k: v for k, v in item.items() if k != "source_data"} | {
            "feel": store.feel(workout_id), "gear_id": store.workout_gear(workout_id), "analysis": extra,
            "possible_duplicates": duplicates_of(store, workout_id),
            "not_counted_duplicate_of": store.excluded_duplicates().get(workout_id)}

    @app.get("/api/workouts/{workout_id}/records")
    def workout_bests(workout_id: str):
        if store.get(workout_id) is None:
            raise HTTPException(404, "Workout not found.")
        return {"records": workout_records(store, workout_id)}

    @app.put("/api/workouts/{workout_id}/gear")
    async def put_workout_gear(workout_id: str, request: Request):
        body = await json_body(request)
        gear_id = body.get("gear_id")
        if gear_id is not None and not isinstance(gear_id, str):
            raise HTTPException(400, "gear_id must be text or null.")
        saved = store.set_workout_gear(workout_id, gear_id)
        if saved is None:
            raise HTTPException(404, "Workout not found.")
        if saved is False:
            raise HTTPException(404, "Gear not found.")
        return {"gear_id": gear_id}

    @app.get("/api/compare")
    def compare_workouts(a: str, b: str):
        items = store.get_many([a, b]) if a != b else None
        if items is None:
            raise HTTPException(404, "Choose two different workouts from the library.")
        return compare(items[0], items[1])

    # -- Gear ------------------------------------------------------------------------

    @app.get("/api/gear")
    def list_gear():
        return {"gear": store.gear_list()}

    @app.post("/api/gear")
    async def create_gear(request: Request):
        body = await json_body(request)
        try:
            return store.save_gear(None, body)
        except GearProblem as error:
            raise HTTPException(422, str(error)) from None

    @app.put("/api/gear/{gear_id}")
    async def update_gear(gear_id: str, request: Request):
        body = await json_body(request)
        try:
            saved = store.save_gear(gear_id, body)
        except GearProblem as error:
            raise HTTPException(422, str(error)) from None
        if not saved:
            raise HTTPException(404, "Gear not found.")
        return saved

    @app.delete("/api/gear/{gear_id}")
    def delete_gear(gear_id: str):
        if not store.delete_gear(gear_id):
            raise HTTPException(404, "Gear not found.")
        return {"removed": True}

    @app.put("/api/workouts/{workout_id}/feel")
    async def put_feel(workout_id: str, request: Request):
        body = await json_body(request)
        try:
            saved = store.set_feel(workout_id, body.get("rpe"), body.get("note", ""))
        except FeelProblem as error:
            raise HTTPException(422, str(error)) from None
        if saved is None:
            raise HTTPException(404, "Workout not found.")
        return saved

    @app.get("/api/workouts/{workout_id}/splits")
    def splits(workout_id: str, every_m: float | None = None, every_s: float | None = None):
        item = store.get(workout_id)
        if item is None:
            raise HTTPException(404, "Workout not found.")
        try:
            return custom_splits(item, every_m=every_m, every_s=every_s)
        except SplitProblem as error:
            raise HTTPException(422, str(error)) from None

    @app.get("/api/workouts/{workout_id}/zones")
    def zones(workout_id: str):
        item = store.get(workout_id)
        if item is None:
            raise HTTPException(404, "Workout not found.")
        max_hr = store.setting("max_hr")
        if max_hr is None:
            return {"max_hr": None, "zones": None, "reason": "no_max_hr"}
        result = time_in_zones(item, max_hr)
        return result or {"max_hr": max_hr, "zones": None, "reason": "no_hr_samples"}

    @app.get("/api/settings")
    def get_settings():
        return {"max_hr": store.setting("max_hr"), "highest_recorded_hr": store.highest_heart_rate(MIN_MAX_HR, MAX_MAX_HR),
                "zone_bounds_pct": ZONE_BOUNDS_PCT, "map_tiles": bool(store.setting("map_tiles", False))}

    @app.put("/api/settings")
    async def put_settings(request: Request):
        body = await json_body(request)
        if "max_hr" in body:
            try:
                store.set_setting("max_hr", check_max_hr(body["max_hr"]))
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
        if "map_tiles" in body:
            if not isinstance(body["map_tiles"], bool):
                raise HTTPException(400, "Send map_tiles as true or false.")
            store.set_setting("map_tiles", body["map_tiles"] or None)  # default: off
        return get_settings()

    @app.get("/api/workouts/{workout_id}/source")
    def original(workout_id: str):
        found = store.source(workout_id)
        if found is None:
            raise HTTPException(404, "No original file is stored for this workout.")
        filename, data = found
        safe = Path(filename).name or "original"
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe)}"})

    @app.post("/api/import")
    async def import_file(request: Request, filename: str):
        if not filename or len(filename) > 1024:
            raise HTTPException(400, "Invalid file name.")
        if filename.lower().endswith(".zip"):
            handle, name = tempfile.mkstemp(prefix=".import-", suffix=".zip", dir=store.data_dir)
            try:
                size = 0
                with os.fdopen(handle, "wb") as upload:
                    async for chunk in request.stream():
                        size += len(chunk)
                        if size > MAX_ARCHIVE_BYTES:
                            raise HTTPException(413, "The archive is larger than 8 GB.")
                        upload.write(chunk)
                if not size:
                    raise HTTPException(400, "The file is empty.")
                try:
                    return await run_in_threadpool(import_archive, store, name)
                except ImportProblem as error:
                    raise HTTPException(422, str(error)) from None
            finally:
                Path(name).unlink(missing_ok=True)
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(413, "File too large: the limit is 32 MB per file.")
        if not data:
            raise HTTPException(400, "The file is empty.")
        raw = bytes(data)
        try:
            # Parsing is CPU-bound; keep the event loop responsive during a FIT import.
            result = await run_in_threadpool(import_bytes, store, raw, filename)
            result["records"] = await run_in_threadpool(after_import, store, result["added"])
            return result
        except (ImportProblem, LibraryFull) as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/demo")
    def demo():
        workouts = demo_workouts()
        result = store.add(workouts)
        _quietly(fill_cache, store)
        seed_demo_feel(store, workouts)
        result["example_plan"] = seed_demo_context(app.state.context, [w["id"] for w in workouts if w["sport"] == "running"])
        return result

    @app.delete("/api/workouts/{workout_id}")
    def remove(workout_id: str):
        if not store.delete(workout_id):
            raise HTTPException(404, "Workout not found.")
        return {"removed": True}

    async def prepare_export(request):
        try:
            options = await request.json()
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Invalid export options.") from None
        if not isinstance(options, dict):
            raise HTTPException(400, "Invalid export options.")
        ids = options.get("ids", [])
        if not isinstance(ids, list) or not ids or len(ids) > MAX_WORKOUTS or any(not isinstance(i, str) for i in ids):
            raise HTTPException(400, "Select at least one workout.")
        ids = list(dict.fromkeys(ids))
        items = store.get_many(ids)
        if items is None:
            raise HTTPException(404, "One of the selected workouts is no longer available.")
        for key in ["include_gps", "include_identifiers"]:
            if key in options and not isinstance(options[key], bool):
                raise HTTPException(400, "Invalid privacy options.")
        try:
            content = build_export(items, profile=options.get("profile", "compact"), format=options.get("format", "json"),
                                   include_gps=options.get("include_gps", False),
                                   include_identifiers=options.get("include_identifiers", False))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return content, options, len(items)

    @app.post("/api/export/preview")
    async def export_preview(request: Request):
        content, options, count = await prepare_export(request)
        if options.get("format", "json") == "json":
            display = json.dumps(json.loads(content), ensure_ascii=False, indent=2)
        else:
            display = content.decode()
        return {"bytes": len(content), "count": count, "preview": display[:14000], "truncated": len(display) > 14000}

    @app.post("/api/export")
    async def export(request: Request):
        content, options, _ = await prepare_export(request)
        format = options.get("format", "json")
        profile = options.get("profile", "compact")
        return Response(content, media_type="application/x-ndjson" if format == "jsonl" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="fit-studio-{profile}.{format}"'})

    # -- Goal, plan and assistant proposals ---------------------------------

    context = TrainingContext(store)
    app.state.context = context

    @app.exception_handler(ContextError)
    async def context_error(_request: Request, error: ContextError):
        return JSONResponse({"detail": str(error), "code": error.code}, status_code=error.status)

    async def json_body(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > MAX_JSON_BYTES:
            raise HTTPException(413, "Request body too large.")
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Invalid JSON body.") from None
        if not isinstance(body, dict):
            raise HTTPException(400, "Invalid JSON body.")
        return body

    @app.get("/api/assistant/activity")
    def assistant_activity(limit: int = 20):
        return store.activity(limit)

    @app.get("/api/context")
    def get_context():
        return {**context.snapshot(), "pending_diary_answers": diary.pending_answers()}

    @app.get("/api/context/{target}/history")
    def context_history(target: str, limit: int = 20):
        return {"revisions": context.history(target, limit)}

    @app.post("/api/context/{target}/restore")
    async def restore_context(target: str, request: Request):
        body = await json_body(request)
        return await run_in_threadpool(context.restore, target, body.get("version"), body.get("base_version"))

    @app.put("/api/context/{target}")
    async def save_context(target: str, request: Request):
        body = await json_body(request)
        return await run_in_threadpool(context.save, target, body.get("base_version"), body.get("content"),
                                       body.get("reason", ""))

    @app.get("/api/proposals")
    def list_proposals(status: str | None = None):
        return {"proposals": context.proposals(status)}

    @app.get("/api/proposals/{proposal_id}")
    def get_proposal(proposal_id: str):
        return context.proposal(proposal_id)

    @app.post("/api/proposals/{proposal_id}/decision")
    async def decide(proposal_id: str, request: Request):
        body = await json_body(request)
        if not isinstance(body.get("approve"), bool):
            raise HTTPException(400, "Send approve: true or false.")
        note = body.get("note", "")
        if not isinstance(note, str):
            raise HTTPException(400, "The note must be text.")
        accepted = body.get("accepted")
        if accepted is not None and (not isinstance(accepted, list) or len(accepted) > 400):
            raise HTTPException(400, "accepted must be a list of change numbers.")
        return await run_in_threadpool(context.decide, proposal_id, body["approve"], note, accepted)

    # -- Plan versus actual, weekly totals ------------------------------------

    training = Training(store, context)
    app.state.training = training

    @app.get("/api/plan/adherence")
    def adherence():
        return training.adherence()

    @app.get("/api/plan/calendar.ics")
    def plan_ics(lang: str = "en"):
        plan = context.current("plan")
        if not plan or not plan["content"].get("sessions"):
            raise HTTPException(404, "There is no plan to export.")
        names = HEADINGS["it"]["sports"] if lang == "it" else {}
        names = {key: value.capitalize() for key, value in names.items()} or \
            {key: key.capitalize() for key in ["running", "cycling", "swimming", "walking", "hiking", "strength", "other"]}
        return Response(plan_calendar(plan, names), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="fit-studio-plan-v{plan["version"]}.ics"'})

    @app.get("/api/plan/workouts.zip")
    def plan_workouts(all: bool = False):
        plan = context.current("plan")
        today = datetime.now().date().isoformat()
        sessions = [s for s in (plan["content"].get("sessions", []) if plan else []) if all or s["date"] >= today]
        if not plan or not sessions:
            raise HTTPException(404, "There are no upcoming sessions in the plan.")
        return Response(workouts_zip(sessions), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="fit-studio-workouts-v{plan["version"]}.zip"'})

    @app.get("/api/summary/weekly")
    def weekly(weeks: int = 8):
        return training.weekly(weeks)

    # -- Records and efficiency ----------------------------------------------------

    @app.get("/api/records")
    async def get_records(months: int | None = None):
        if months is not None and not 1 <= months <= 120:
            raise HTTPException(400, "months must be between 1 and 120.")
        # The first call computes best efforts for every run and ride; keep the event loop free.
        return await run_in_threadpool(records, store, months)

    @app.get("/api/trends/efficiency")
    def get_efficiency(months: int = 12):
        return efficiency(store, months)

    @app.get("/api/trends/load")
    async def get_load(months: int = 6, basis: str = "effort"):
        if basis not in {"effort", "hr"} or not 1 <= months <= 24:
            raise HTTPException(400, "Choose basis effort or hr and 1 to 24 months.")
        return await run_in_threadpool(training_load, store, months, basis)

    @app.get("/api/recovery")
    def get_recovery(days: int = 56):
        if not 7 <= days <= 366:
            raise HTTPException(400, "Choose 7 to 366 days.")
        return recovery(store, days)

    @app.get("/api/heatmap")
    async def get_heatmap(sport: str | None = None, months: int | None = None, area: int = 0):
        if months is not None and not 1 <= months <= 120:
            raise HTTPException(400, "months must be between 1 and 120.")
        result = await run_in_threadpool(heatmap, store, sport or None, months, area)
        return {**result, "tiles": bool(store.setting("map_tiles", False))}

    # -- Backup and restore -------------------------------------------------------

    @app.get("/api/backup")
    def backup():
        handle, name = tempfile.mkstemp(prefix=".backup-", suffix=".sqlite3", dir=store.data_dir)
        os.close(handle)
        os.unlink(name)
        try:
            store.backup_to(name)
        except Exception:
            Path(name).unlink(missing_ok=True)
            raise
        return FileResponse(name, media_type="application/vnd.sqlite3",
                            filename=f"fit-studio-backup-{date.today().isoformat()}.sqlite3",
                            background=BackgroundTask(os.unlink, name))

    @app.post("/api/restore")
    async def restore(request: Request):
        handle, name = tempfile.mkstemp(prefix=".restore-", suffix=".sqlite3", dir=store.data_dir)
        try:
            size = 0
            with os.fdopen(handle, "wb") as upload:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_BACKUP_BYTES:
                        raise HTTPException(413, "The backup is larger than 2 GB.")
                    upload.write(chunk)
            if not size:
                raise HTTPException(400, "The file is empty.")
            try:
                return await run_in_threadpool(store.restore, name)
            except BackupProblem as error:
                raise HTTPException(422, str(error)) from None
        finally:
            Path(name).unlink(missing_ok=True)

    # -- Diary and comparable sessions --------------------------------------

    diary = Diary(store)

    @app.get("/api/context-pack")
    def context_pack(format: str = "md", weeks: int = 8, lang: str = "en", download: bool = False):
        if format not in {"md", "json"} or lang not in {"en", "it"}:
            raise HTTPException(400, "Invalid export options.")
        pack = build_pack(store, context, training, diary, weeks)
        stamp = datetime.now().strftime("%Y-%m-%d")
        headers = {"Content-Disposition": f'attachment; filename="fit-studio-context-{stamp}.{format}"'} if download else {}
        if format == "json":
            return JSONResponse(pack, headers=headers)
        return PlainTextResponse(to_markdown(pack, lang), media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/api/workouts/{workout_id}/comparable")
    def comparable(workout_id: str):
        return diary.comparable(workout_id)

    @app.get("/api/diary")
    def list_questions():
        return {"questions": diary.questions()}

    @app.post("/api/diary")
    async def create_question(request: Request):
        body = await json_body(request)
        return await run_in_threadpool(diary.save, None, 0, body)

    @app.put("/api/diary/{question_id}")
    async def update_question(question_id: str, request: Request):
        body = await json_body(request)
        expected = body.pop("expected_version", None)
        if not isinstance(expected, int) or expected < 1:
            raise HTTPException(400, "Send expected_version from the question you edited.")
        return await run_in_threadpool(diary.save, question_id, expected, body)

    @app.post("/api/diary/answers/{answer_id}")
    async def decide_answer(answer_id: str, request: Request):
        body = await json_body(request)
        if body.get("decision") not in {"keep", "dismiss"}:
            raise HTTPException(400, 'Send "decision": "keep" or "dismiss".')
        return await run_in_threadpool(diary.decide_answer, answer_id, body["decision"] == "keep")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
