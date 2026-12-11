"""MCP server (stdio) over the local library.

An assistant can read workouts, the goal, the plan and the diary, *propose* changes
and suggest answers to diary questions. It cannot apply them: both wait for the
owner's decision in the dashboard.
GPS coordinates and known identifiers are removed from workout data, as in the
default export. This is a trusted local process: it opens the same library file
as the dashboard, so only connect clients you trust with your training data.
"""
from __future__ import annotations

import contextvars
import functools
import os
import re
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .context import ContextError, TrainingContext
from .diary import ANSWER_STATUSES, Diary
from .duplicates import duplicates_of, flagged
from .exports import IDENTIFIERS, is_location
from .importers import LAP_FIELDS, SWIM_FIELDS
from .compare import compare
from .load import training_load
from .recovery import recovery
from .records import cached, efficiency, records, workout_records
from .splits import SplitProblem, custom_splits
from .store import LibraryStore
from .training import Training
from .zones import time_in_zones

INSTRUCTIONS = """Sweatmark holds the athlete's imported workouts, current goal and training plan.
Read before you advise: call get_training_context, get_plan_adherence, get_weekly_summary and
list_diary_questions first; get_records, get_efficiency_trend and get_training_load show progress
and fatigue over time; open single workouts with get_workout only when you need their splits,
and use get_splits for other split lengths (400 m, a mile, every 5 minutes). compare_workouts puts
two sessions side by side by distance. get_gear lists shoes and bikes with their distance.
get_recovery gives sleep, resting heart rate and HRV per day when the athlete imported an Apple
Health export: compare them only with the athlete's own earlier values.
Plan sessions may carry steps (warm-up, repeats, pace/heart-rate/power targets): they go to the
athlete's watch as written, so propose targets only from the athlete's own data.
The athlete may rate effort (rpe 1-10) and add a note to a workout: read them as how it felt.
To compare a session with similar earlier ones, use get_comparable_workouts and quote its reasons.
You cannot change the goal or plan. Use propose_change with the base_version you read;
the athlete reviews it in Sweatmark and may approve all of it, only some changes, or reject it.
Check get_proposal afterwards (get_training_context lists the latest decisions too): decision_note is the athlete's answer to you, and "applied" says
which changes were kept. Cite workout ids as evidence.
When the athlete asks you to answer the diary, use answer_diary_question on open questions:
base the answer on numbers from the tools, cite the workouts, and say in limits what the data
cannot tell (causes such as stress, too few comparable sessions, gaps in the data; sleep too
when get_recovery has no values for those days).
The athlete keeps or dismisses it and writes the conclusion. Do not repeat a dismissed answer.
Missing values are null and mean unknown, never zero. This is not medical advice."""


def build_server(data_dir: Path | str | None = None, read_only: bool | None = None) -> MCPServer:
    store = LibraryStore(data_dir)
    context = TrainingContext(store)
    diary = Diary(store)
    training = Training(store, context)
    if read_only is None:
        read_only = os.environ.get("SWEATMARK_MCP_READ_ONLY") == "1"
    server = MCPServer("sweatmark", instructions=INSTRUCTIONS, log_level="WARNING", middleware=[_remember_client])
    server._fit_store = store  # type: ignore[attr-defined]  # for the HTTP transport (mcp_http.py)

    def tool(function):
        """Register a tool and record each call (name and arguments, not results) for the dashboard.

        mcp 2 shows the model only "Error executing tool" for exceptions other than
        ToolError, so anticipated failures (ValueError, LookupError, PermissionError)
        become ToolError and keep their message. mcp 2 also runs sync tools on worker
        threads: the store lock serves one call at a time, as mcp 1 did on the event loop.
        """
        @functools.wraps(function)
        def logged(*args, **kwargs):
            with store.lock:
                try:
                    return function(*args, **kwargs)
                except ToolError:
                    raise
                except (ValueError, LookupError, PermissionError) as error:
                    raise ToolError(str(error)) from error
                finally:
                    store.log_activity(_CLIENT.get(), function.__name__, _describe(kwargs))
        return server.tool()(logged)

    @tool
    def list_workouts(sport: str | None = None, start: str | None = None, end: str | None = None,
                      limit: int = 50, offset: int = 0) -> dict:
        """List imported workouts, newest first. Optional filters: sport (e.g. "running"),
        start/end as ISO dates (start inclusive, end exclusive). Use offset to page.
        possible_duplicate_of lists workouts that look like a second recording of the same session
        (same sport, start within 2 minutes, similar distance and duration): count such a session once.
        not_counted_duplicate_of: the athlete marked this workout as a second recording of that one;
        it is already left out of weekly totals, load, gear distance, records and trends."""
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        items = [w for w in store.summaries()
                 if (not sport or w.get("sport") == sport)
                 and (not start or w["ts"] >= start) and (not end or w["ts"] < end)]
        page = items[offset:offset + limit]
        twins, excluded = flagged(store), store.excluded_duplicates()
        return {"total": len(items), "offset": offset, "has_more": offset + limit < len(items),
                "workouts": [_brief(w) | ({"possible_duplicate_of": twins[w["id"]]} if w["id"] in twins else {})
                             | ({"not_counted_duplicate_of": excluded[w["id"]]} if w["id"] in excluded else {})
                             for w in page]}

    @tool
    def get_workout(workout_id: str) -> dict:
        """One workout with session totals, splits or swim sets, units and data-quality notes.
        hr_zones (time in five heart-rate zones) is included when the athlete set a maximum heart rate.
        athlete_feel is the athlete's own effort rating (1-10) and note, or null.
        aerobic_decoupling: how much lower efficiency (speed or power per heartbeat) was in the second
        half than in the first, after a 10-minute warm-up, for runs and rides of 40+ minutes; under 5%
        usually means steady and aerobic. Use pct only when valid is true; otherwise reasons says why
        (no_heart_rate, no_speed, no_power, under_40_minutes, low_coverage, not_steady, structured_session).
        possible_duplicates: other recordings that look like the same session; count it once.
        not_counted_duplicate_of: set when the athlete left this workout out of every count as a
        second recording of that workout.
        structured_reps: for a structured workout run on the watch, each work rep with its target and
        in_target_pct (share of the rep's active time inside the target; null when it cannot be measured).
        best_efforts: this workout's best efforts with all-time rank.
        Samples, GPS and identifiers are not included."""
        workout = store.get(workout_id)
        if workout is None:
            return {"error": "not_found", "message": "No workout with this id."}
        view = {"workout_id": workout_id, **assistant_view(workout)}
        feel = store.feel(workout_id)
        view["athlete_feel"] = ({"rpe": feel.get("rpe"), "note": feel.get("note") or None,
                                 "scale": "rpe 1 = very easy, 10 = maximal; written by the athlete"} if feel else None)
        max_hr = store.setting("max_hr")
        if max_hr is not None:
            view["hr_zones"] = time_in_zones(workout, max_hr)  # None when there are no heart-rate samples
        analysis = next(iter(cached(store, [workout_id])), {}).get("bests", {})
        view["aerobic_decoupling"] = analysis.get("drift")
        view["structured_reps"] = analysis.get("reps")
        view["possible_duplicates"] = [{k: d[k] for k in ("id", "start", "start_delta_s", "dist_m", "dur_s")}
                                       for d in duplicates_of(store, workout_id)]
        view["not_counted_duplicate_of"] = store.excluded_duplicates().get(workout_id)
        view["left_out_as_measurement_errors"] = analysis.get("clean")
        view["best_efforts"] = [{k: r[k] for k in ["label", "value", "unit", "rank", "of", "personal_best_when_set"]}
                                for r in workout_records(store, workout_id)]
        gear_id = store.workout_gear(workout_id)
        view["gear"] = next((g["name"] for g in store.gear_list() if g["id"] == gear_id), None) if gear_id else None
        return view

    @tool
    def get_splits(workout_id: str, every_m: float | None = None, every_s: float | None = None) -> dict:
        """Splits of a chosen length, computed from the workout's samples: every_m metres (100 to
        100000, e.g. 400 or 1609.344 for a mile) or every_s seconds of active time (30 to 7200).
        Give one of the two. The saved 1 km splits are not changed. Not for swimming."""
        workout = store.get(workout_id)
        if workout is None:
            return {"error": "not_found", "message": "No workout with this id."}
        try:
            return {"workout_id": workout_id, **custom_splits(workout, every_m=every_m, every_s=every_s)}
        except SplitProblem as error:
            return {"error": "invalid_split", "message": str(error)}

    @tool
    def get_training_context() -> dict:
        """Current goal and plan (with their version numbers), proposals awaiting the athlete, and the
        athlete's three latest decisions on proposals: status, decision_note (the athlete's answer to
        you) and applied (which changes were kept)."""
        snapshot = context.snapshot()
        snapshot["pending"] = [_proposal_brief(p) for p in context.proposals("pending", limit=20)]
        decided = [p for p in context.proposals(limit=50) if p.get("decided_at")]
        decided.sort(key=lambda p: p["decided_at"], reverse=True)
        snapshot["recent_decisions"] = [_proposal_brief(p) for p in decided[:3]]
        return snapshot

    @tool
    def get_plan_adherence() -> dict:
        """Each planned session with what was actually done: done, different (duration off by more
        than 25%), missed or upcoming, plus workouts that were not in the plan. Rule: same sport,
        same local day. For a session with steps, "reps" pairs each planned work step with the
        rep the watch recorded, in order: length_delta_pct, and on_target from the whole lap's
        average (pace, heart rate or power) against the planned target. reason
        "no_structured_laps" means the workout was not run as a structured workout."""
        return training.adherence()

    @tool
    def get_weekly_summary(weeks: int = 8) -> dict:
        """Totals per Monday-to-Sunday week (up to 52): sessions, minutes, distance, per sport,
        longest session, planned minutes for the same week, and effort load (the athlete's
        effort rating 1-10 x minutes, over rated sessions only)."""
        return training.weekly(weeks)

    @tool
    def get_records(months: int | None = None) -> dict:
        """Personal bests: fastest 1 km, mile, 5 km, 10 km, half and full marathon found inside any run
        (elapsed time, from distance samples), and best average cycling power over 5 s to 60 min.
        Top 3 each, with workout ids. months limits to recent workouts (e.g. 12); omit for all time."""
        if months is not None and not 1 <= months <= 120:
            return {"error": "invalid_months", "message": "months must be between 1 and 120."}
        return records(store, months)

    @tool
    def get_efficiency_trend(months: int = 12) -> dict:
        """Aerobic efficiency of runs over time: speed (m/min) divided by average heart rate, with a
        rolling median of 5 runs. Only steady runs of 20+ minutes, not hilly, and easy runs only when
        the athlete set a maximum heart rate. A trend affected by heat, hills and fatigue, not a test."""
        return efficiency(store, months)

    @tool
    def get_training_load(months: int = 6, basis: str = "effort") -> dict:
        """Daily training load with fitness (42-day average), fatigue (7-day) and form (fitness minus
        fatigue), and weekly loads marked sharp_rise when more than 30% above the 4 weeks before.
        basis "effort": effort rating x minutes (unrated workouts count 0); "hr": minutes in each
        heart-rate zone x zone number (needs the athlete's maximum heart rate). Check coverage."""
        if basis not in {"effort", "hr"} or not 1 <= months <= 24:
            return {"error": "invalid_arguments", "message": "basis is effort or hr; months 1 to 24."}
        result = training_load(store, months, basis)
        result["days"] = result["days"][-120:]  # the full series is long; recent days are enough to advise
        return result

    @tool
    def get_recovery(days: int = 56) -> dict:
        """Sleep (minutes asleep), resting heart rate and HRV per day from the athlete's Apple Health
        export, weekly means, and the last 7 days next to the 28 days before them. HRV is SDNN in ms,
        not RMSSD: compare it only with the athlete's own values, never with RMSSD norms. A night
        counts for the day it ends. Missing days are unknown, not zero; check latest_day, since the
        values are as fresh as the last export. days: 7 to 366."""
        if not 7 <= days <= 366:
            return {"error": "invalid_arguments", "message": "days is 7 to 366."}
        return recovery(store, days)

    @tool
    def compare_workouts(first_workout_id: str, second_workout_id: str) -> dict:
        """Two workouts aligned by distance: elapsed-time gap and heart rate every 100 m (or more for
        long sessions), 1 km splits of each, session totals, and whether they share start and finish."""
        items = store.get_many([first_workout_id, second_workout_id]) if first_workout_id != second_workout_id else None
        if items is None:
            return {"error": "not_found", "message": "Give two different workout ids from the library."}
        result = compare(items[0], items[1])
        step = max(1, len(result["points"]) // 100)
        result["points"] = result["points"][::step]
        return result

    @tool
    def get_gear() -> dict:
        """Shoes, bikes and other gear with distance and hours so far, the athlete's replacement limit
        and how much of it is used, sessions and last use. Read-only."""
        return {"gear": [{k: g[k] for k in ["name", "kind", "km", "hours", "sessions", "limit_km", "limit_pct",
                                             "retired", "last_used", "default_for"]} for g in store.gear_list()]}

    @tool
    def get_proposal(proposal_id: str) -> dict:
        """Status of a proposal you made: pending, approved, rejected, stale or expired.
        decision_note is the athlete's note to you; applied lists changes that were not kept."""
        try:
            return _proposal_brief(context.proposal(proposal_id))
        except ContextError as error:
            return {"error": error.code, "message": str(error)}

    @tool
    def get_comparable_workouts(workout_id: str) -> dict:
        """Up to five earlier workouts of the same sport with a distance within 15%,
        each with the reason it was chosen and pace/heart-rate differences."""
        try:
            return diary.comparable(workout_id)
        except ContextError as error:
            return {"error": error.code, "message": str(error)}

    @tool
    def list_diary_questions(include_closed: bool = True) -> dict:
        """The athlete's own diary: questions, the workouts used as evidence, conclusions, and the
        answers assistants suggested with their status (pending, kept, dismissed). The athlete
        writes questions and conclusions in Sweatmark."""
        return {"questions": diary.questions(include_closed, answers=ANSWER_STATUSES)}

    if not read_only:
        @tool
        def propose_change(target: str, base_version: int, content: dict, reason: str,
                           evidence_workout_ids: list[str] | None = None, request_key: str | None = None,
                           ctx: Context | None = None) -> dict:
            """Propose a new goal or plan. Nothing changes until the athlete approves it in Sweatmark.

            target: "goal" or "plan". base_version: the version you read (0 if none exists).
            content for goal: {"title", "target_date"?, "weekly_hours"?, "notes"?}.
            content for plan: {"sessions": [{"date": "YYYY-MM-DD", "sport", "minutes", "description"?, "steps"?}]}
            (send the complete plan, not only the changed sessions, and keep the steps you do not change).
            steps (optional, sent to the athlete's watch): a list of
              {"kind": "warmup"|"active"|"recovery"|"rest"|"cooldown", "minutes"? or "distance_m"?,
               "target"?: {"type": "pace", "from": s/km faster, "to": s/km slower} | {"type": "hr", "from", "to"} (bpm)
                          | {"type": "power", "from", "to"} (watts), "note"?}
              or {"repeat": 2-50, "steps": [...]}. A step with neither minutes nor distance lasts until the lap button.
            reason: one or two sentences the athlete will read. request_key: optional id for safe retries.
            """
            try:
                proposal = context.propose(target, base_version, content, reason, _author(ctx),
                                           evidence_workout_ids, request_key)
            except ContextError as error:
                return {"error": error.code, "message": str(error)}
            return {**_proposal_brief(proposal),
                    "message": "Proposal saved. The athlete must approve it in Sweatmark before it applies."}

        @tool
        def answer_diary_question(question_id: str, answer: str, limits: str = "",
                                  evidence_workout_ids: list[str] | None = None, request_key: str | None = None,
                                  ctx: Context | None = None) -> dict:
            """Suggest an answer to an open diary question. It waits for the athlete to keep or dismiss it;
            the athlete's own conclusion is never changed.

            answer: what the workouts show, with the numbers (up to 4000 characters).
            limits: what the data cannot tell, e.g. causes, too few comparable sessions, data gaps.
            evidence_workout_ids: the workouts the answer is based on.
            request_key: optional id for safe retries. At most 3 answers per question wait at a time.
            """
            try:
                saved = diary.propose_answer(question_id, {"answer": answer, "limits": limits,
                                                           "evidence": evidence_workout_ids or []},
                                             _author(ctx), request_key)
            except ContextError as error:
                return {"error": error.code, "message": str(error)}
            return {"id": saved["id"], "question_id": saved["question_id"], "status": saved["status"],
                    "message": "Answer saved. The athlete keeps or dismisses it in Sweatmark."}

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
    quality = workout.get("quality")
    quality = quality if isinstance(quality, dict) else {}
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
            "rpe": (summary.get("feel") or {}).get("rpe"),
            "note": ((summary.get("feel") or {}).get("note") or None),
            "warnings": [w.get("code") for w in (summary.get("quality") or {}).get("warnings", [])]}


def _proposal_brief(proposal: dict) -> dict:
    keys = ["id", "target", "base_version", "status", "reason", "changes", "created_at", "expires_at",
            "decided_at", "decision_note", "applied"]
    return {key: proposal.get(key) for key in keys}


_CLIENT: contextvars.ContextVar[str] = contextvars.ContextVar("sweatmark_mcp_client", default="unknown client")


def _client_name(request_context) -> str | None:
    """The name the client gave: at initialize (2025-11-25) or in each request's _meta (2026-07-28)."""
    try:
        return request_context.session.client_params.client_info.name or None
    except (AttributeError, LookupError, ValueError):
        return None


async def _remember_client(ctx, call_next):
    """Middleware: keep the calling client's name for the activity log of this request."""
    token = _CLIENT.set(_client_name(ctx) or "unknown client")
    try:
        return await call_next(ctx)
    finally:
        _CLIENT.reset(token)


def _describe(arguments: dict) -> str:
    """A short, readable line of the arguments: long text is cut, plans are counted."""
    parts = []
    for key, value in arguments.items():
        if key == "ctx" or value is None:
            continue
        if isinstance(value, dict):
            sessions = value.get("sessions")
            value = f"{len(sessions)} sessions" if isinstance(sessions, list) else value.get("title", f"{len(value)} fields")
        elif isinstance(value, list):
            value = f"{len(value)} items"
        text = str(value)
        parts.append(f"{key}={text[:60] + '…' if len(text) > 60 else text}")
    return ", ".join(parts)


def _author(ctx: Context | None) -> str:
    try:
        client = _client_name(ctx.request_context) if ctx is not None else None
    except (AttributeError, LookupError, ValueError, RuntimeError):  # no client, or called outside a request
        client = None
    return f"assistant via MCP ({client})" if client else "assistant via MCP"


def main(data_dir: Path | str | None = None, read_only: bool | None = None):
    build_server(data_dir, read_only=read_only).run()  # stdio
