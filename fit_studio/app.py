"""Loopback-only API over the persistent local library."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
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
from .demo import demo_workouts, seed_demo_context, seed_demo_feel
from .exports import build_export
from .formats import archive_members
from .importers import ImportProblem, parse_upload
from .pack import HEADINGS, build_pack, to_markdown
from .planexport import plan_calendar, workouts_zip
from .records import efficiency, fill_cache, records
from .splits import SplitProblem, custom_splits
from .store import MAX_WORKOUTS, BackupProblem, FeelProblem, LibraryFull, LibraryStore, default_data_dir
from .training import Training
from .watcher import FolderWatcher
from .zones import MAX_MAX_HR, MIN_MAX_HR, ZONE_BOUNDS_PCT, check_max_hr, time_in_zones

PACKAGE = Path(__file__).resolve().parent
STATIC = PACKAGE / "static"
RUN_SCRIPT = PACKAGE.parent / "run.py"  # present in a downloaded copy, absent when installed
IN_CHECKOUT = RUN_SCRIPT.is_file() and (PACKAGE.parent / "pyproject.toml").is_file()
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_BACKUP_BYTES = 2 * 1024 * 1024 * 1024
MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"]


def _quietly(function, *args):
    """Run a cache fill; a failure there must never fail an import or the startup."""
    try:
        return function(*args)
    except Exception:  # noqa: BLE001 - the cache is rebuilt on the next read
        return None


def create_app(data_dir: Path | str | None = None, watch: Path | str | None = None) -> FastAPI:
    app = FastAPI(title="FIT Studio", docs_url=None, redoc_url=None, openapi_url=None)
    store = LibraryStore(data_dir)
    app.state.store = store
    app.state.watcher = None
    if watch:
        app.state.watcher = FolderWatcher(store, watch)
        app.state.watcher.start()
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
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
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
                "mcp": {"command": sys.executable, "args": args},
                "watch": app.state.watcher.state if app.state.watcher else None}

    @app.get("/api/workouts")
    def workouts():
        return {"workouts": store.summaries()}

    @app.get("/api/workouts/{workout_id}")
    def workout(workout_id: str):
        item = store.get(workout_id)
        if item is None:
            raise HTTPException(404, "Workout not found.")
        # Full decoded sources are available only through the explicit detailed export.
        return {k: v for k, v in item.items() if k != "source_data"} | {"feel": store.feel(workout_id)}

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
                "zone_bounds_pct": ZONE_BOUNDS_PCT}

    @app.put("/api/settings")
    async def put_settings(request: Request):
        body = await json_body(request)
        if "max_hr" in body:
            try:
                store.set_setting("max_hr", check_max_hr(body["max_hr"]))
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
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

    def import_archive(path: str) -> dict:
        """Each supported file in the ZIP is imported on its own, with its own stored original."""
        added, duplicates, errors, files = [], 0, [], 0
        for name, raw, hint in archive_members(path):
            files += 1
            if isinstance(raw, ImportProblem):
                errors.append({"file": name, "message": str(raw)})
                continue
            try:
                result = store.add(parse_upload(raw, name, hint), (hashlib.sha256(raw).hexdigest(), name, raw))
            except (ImportProblem, LibraryFull) as error:
                errors.append({"file": name, "message": str(error)})
                if isinstance(error, LibraryFull):
                    break
                continue
            added += result["added"]
            duplicates += result["duplicates"]
        _quietly(fill_cache, store)
        return {"added": added, "duplicates": duplicates, "errors": errors[:200], "files": files}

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
                            raise HTTPException(413, "The archive is larger than 2 GB.")
                        upload.write(chunk)
                if not size:
                    raise HTTPException(400, "The file is empty.")
                try:
                    return await run_in_threadpool(import_archive, name)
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
            parsed = await run_in_threadpool(parse_upload, raw, filename)
            source = (hashlib.sha256(raw).hexdigest(), Path(filename).name, raw)
            result = await run_in_threadpool(store.add, parsed, source)
            await run_in_threadpool(_quietly, fill_cache, store)
            return result
        except (ImportProblem, LibraryFull) as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/demo")
    def demo():
        workouts = demo_workouts()
        result = store.add(workouts)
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
        return context.snapshot()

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

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
