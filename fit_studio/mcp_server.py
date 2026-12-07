"""MCP server (stdio) over the local library.

An assistant can read workouts, the goal and the plan, and *propose* changes.
It cannot apply them: proposals wait for the owner's decision in the dashboard.
GPS coordinates and known identifiers are removed from workout data, as in the
default export. This is a trusted local process: it opens the same library file
as the dashboard, so only connect clients you trust with your training data.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from mcp.server.fastmcp import Context, FastMCP

from .context import ContextError, TrainingContext
from .diary import Diary
from .exports import IDENTIFIERS, is_location
from .importers import LAP_FIELDS, SWIM_FIELDS
from .store import LibraryStore

INSTRUCTIONS = """FIT Studio holds the athlete's imported workouts, current goal and training plan.
Read before you advise: call get_training_context, list_workouts and list_diary_questions first.
To compare a session with similar earlier ones, use get_comparable_workouts and quote its reasons.
You cannot change the goal or plan. Use propose_change with the base_version you read;
the athlete reviews and approves or rejects it in FIT Studio. Cite workout ids as evidence.
Missing values are null and mean unknown, never zero. This is not medical advice."""


def build_server(data_dir: Path | str | None = None, read_only: bool | None = None) -> FastMCP:
    store = LibraryStore(data_dir)
    context = TrainingContext(store)
    diary = Diary(store)
    if read_only is None:
        read_only = os.environ.get("FIT_STUDIO_MCP_READ_ONLY") == "1"
    server = FastMCP("fit-studio", instructions=INSTRUCTIONS, log_level="WARNING")

    @server.tool()
    def list_workouts(sport: str | None = None, start: str | None = None, end: str | None = None,
                      limit: int = 50, offset: int = 0) -> dict:
        """List imported workouts, newest first. Optional filters: sport (e.g. "running"),
        start/end as ISO dates (start inclusive, end exclusive). Use offset to page."""
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        items = [w for w in store.summaries()
                 if (not sport or w.get("sport") == sport)
                 and (not start or w["ts"] >= start) and (not end or w["ts"] < end)]
        page = items[offset:offset + limit]
        return {"total": len(items), "offset": offset, "has_more": offset + limit < len(items),
                "workouts": [_brief(w) for w in page]}

    @server.tool()
    def get_workout(workout_id: str) -> dict:
        """One workout with session totals, splits or swim sets, units and data-quality notes.
        Samples, GPS and identifiers are not included."""
        workout = store.get(workout_id)
        if workout is None:
            return {"error": "not_found", "message": "No workout with this id."}
        return {"workout_id": workout_id, **assistant_view(workout)}

    @server.tool()
    def get_training_context() -> dict:
        """Current goal and plan (with their version numbers) and proposals awaiting the athlete."""
        snapshot = context.snapshot()
        snapshot["pending"] = [_proposal_brief(p) for p in context.proposals("pending", limit=20)]
        return snapshot

    @server.tool()
    def get_proposal(proposal_id: str) -> dict:
        """Status of a proposal you made: pending, approved, rejected, stale or expired."""
        try:
            return _proposal_brief(context.proposal(proposal_id))
        except ContextError as error:
            return {"error": error.code, "message": str(error)}

    @server.tool()
    def get_comparable_workouts(workout_id: str) -> dict:
        """Up to five earlier workouts of the same sport with a distance within 15%,
        each with the reason it was chosen and pace/heart-rate differences."""
        try:
            return diary.comparable(workout_id)
        except ContextError as error:
            return {"error": error.code, "message": str(error)}

    @server.tool()
    def list_diary_questions(include_closed: bool = True) -> dict:
        """The athlete's own diary: open questions, the workouts used as evidence and conclusions.
        Read-only: the athlete writes the diary in FIT Studio."""
        return {"questions": diary.questions(include_closed)}

    if not read_only:
        @server.tool()
        def propose_change(target: str, base_version: int, content: dict, reason: str,
                           evidence_workout_ids: list[str] | None = None, request_key: str | None = None,
                           ctx: Context | None = None) -> dict:
            """Propose a new goal or plan. Nothing changes until the athlete approves it in FIT Studio.

            target: "goal" or "plan". base_version: the version you read (0 if none exists).
            content for goal: {"title", "target_date"?, "weekly_hours"?, "notes"?}.
            content for plan: {"sessions": [{"date": "YYYY-MM-DD", "sport", "minutes", "description"?}]}
            (send the complete plan, not only the changed sessions).
            reason: one or two sentences the athlete will read. request_key: optional id for safe retries.
            """
            try:
                proposal = context.propose(target, base_version, content, reason, _author(ctx),
                                           evidence_workout_ids, request_key)
            except ContextError as error:
                return {"error": error.code, "message": str(error)}
            return {**_proposal_brief(proposal),
                    "message": "Proposal saved. The athlete must approve it in FIT Studio before it applies."}

    return server


_SHORT_TEXT = re.compile(r"^[\w:./%\- ]{0,24}$")
_TIME_TEXT = re.compile(r"^\d{1,3}:\d{2}(:\d{2})?$")
_QUALITY_KEYS = {"segmentation_source", "history_coverage", "synthetic"}


def _scalar(value):
    """Numbers, booleans, None and short unit-like text ("5:18", "min/km"); anything else is dropped."""
    if value is None or isinstance(value, (bool, int, float)):
        return True
    return isinstance(value, str) and bool(_SHORT_TEXT.match(value))


def _scalars(block, numbers_only: bool = False) -> dict:
    """Scalar entries of a block. numbers_only also drops free text, keeping times such as "5:18"."""
    if not isinstance(block, dict):
        return {}
    return {key: value for key, value in block.items()
            if isinstance(key, str) and not is_location(key) and key.lower() not in IDENTIFIERS and _scalar(value)
            and (not numbers_only or not isinstance(value, str) or _TIME_TEXT.match(value))}


def _table(workout: dict, fields_key: str, rows_key: str, allowed: list[str]):
    fields, rows = workout.get(fields_key), workout.get(rows_key)
    if not isinstance(fields, list) or not isinstance(rows, list):
        return {}
    keep = [i for i, field in enumerate(fields) if field in allowed]
    clean = [[row[i] if _scalar(row[i]) else None for i in keep]
             for row in rows if isinstance(row, list) and len(row) == len(fields)]
    return {fields_key: [fields[i] for i in keep], rows_key: clean}


def assistant_view(workout: dict) -> dict:
    """What an assistant may see of a workout, built from an allowlist.

    Imported files can carry arbitrary extra keys (routes, place names, device serials);
    none of them pass unless listed here. No samples, no GPS, no identifiers.
    """
    quality = workout.get("quality") if isinstance(workout.get("quality"), dict) else {}
    warnings = [{"code": w.get("code"), "level": w.get("level"), "message": str(w.get("message", ""))[:300]}
                for w in quality.get("warnings", []) if isinstance(w, dict)]
    view = {"sport": workout.get("sport") if _scalar(workout.get("sport")) else None,
            "start": workout.get("ts") if _scalar(workout.get("ts")) else None,
            "session": _scalars(workout.get("session"), numbers_only=True),
            "metric_units": _scalars(workout.get("metric_units")),
            "split_policy": _scalars(workout.get("split_policy")),
            "split_quality": _scalars(workout.get("split_quality")) or None,
            "data_quality": {"warnings": warnings,
                             **{k: v for k, v in _scalars(quality).items() if k in _QUALITY_KEYS}},
            **_table(workout, "lap_fields", "laps", LAP_FIELDS),
            **_table(workout, "swim_set_fields", "swim_sets", SWIM_FIELDS)}
    if _scalar(workout.get("swim_pool_m")) and workout.get("swim_pool_m") is not None:
        view["swim_pool_m"] = workout["swim_pool_m"]
    view["conventions"] = "null means not measured, never zero"
    return view


def _brief(summary: dict) -> dict:
    session = summary.get("session") or {}
    keys = ["dist_m", "dur_s", "elapsed_s", "fc_avg", "fc_max", "pace_avg", "power_avg", "asc_m"]
    return {"id": summary["id"], "sport": summary.get("sport"), "start": summary.get("ts"),
            **{key: session.get(key) for key in keys},
            "laps": summary.get("lap_count"),
            "warnings": [w.get("code") for w in (summary.get("quality") or {}).get("warnings", [])]}


def _proposal_brief(proposal: dict) -> dict:
    keys = ["id", "target", "base_version", "status", "reason", "changes", "created_at", "expires_at",
            "decided_at", "decision_note"]
    return {key: proposal.get(key) for key in keys}


def _author(ctx: Context | None) -> str:
    try:
        client = ctx.session.client_params.clientInfo.name  # type: ignore[union-attr]
    except AttributeError:
        client = None
    return f"assistant via MCP ({client})" if client else "assistant via MCP"


def main(data_dir: Path | str | None = None):
    build_server(data_dir).run()  # stdio
