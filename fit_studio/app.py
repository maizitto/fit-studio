"""Loopback-only API over the persistent local library."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .context import ContextError, TrainingContext
from .diary import Diary
from .demo import demo_workouts, seed_demo_context
from .exports import build_export
from .importers import ImportProblem, parse_upload
from .store import MAX_WORKOUTS, LibraryFull, LibraryStore, default_data_dir

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"]


def create_app(data_dir: Path | str | None = None) -> FastAPI:
    app = FastAPI(title="FIT Studio", docs_url=None, redoc_url=None, openapi_url=None)
    store = LibraryStore(data_dir)
    app.state.store = store
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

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
        args = [str(ROOT / "run.py"), "--mcp"]
        if store.data_dir != default_data_dir():
            args += ["--data-dir", str(store.data_dir)]
        return {"name": "FIT Studio", "version": __version__, "storage": "sqlite",
                "network": "loopback", "library": store.stats(), "data_dir": str(store.data_dir),
                "mcp": {"command": sys.executable, "args": args}}

    @app.get("/api/workouts")
    def workouts():
        return {"workouts": store.summaries()}

    @app.get("/api/workouts/{workout_id}")
    def workout(workout_id: str):
        item = store.get(workout_id)
        if item is None:
            raise HTTPException(404, "Workout not found.")
        # Full decoded sources are available only through the explicit detailed export.
        return {k: v for k, v in item.items() if k != "source_data"}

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
            return await run_in_threadpool(store.add, parsed, source)
        except (ImportProblem, LibraryFull) as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/demo")
    def demo():
        workouts = demo_workouts()
        result = store.add(workouts)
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

    @app.get("/api/context")
    def get_context():
        return context.snapshot()

    @app.get("/api/context/{target}/history")
    def context_history(target: str, limit: int = 20):
        return {"revisions": context.history(target, limit)}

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
        return await run_in_threadpool(context.decide, proposal_id, body["approve"], note)

    # -- Diary and comparable sessions --------------------------------------

    diary = Diary(store)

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
