"""A scripted assistant for the sandbox: a real MCP client, with fixed rules instead of a language model.

It starts FIT Studio's MCP server over stdio, exactly as Claude Desktop or OpenCode would, reads
the goal, the plan, plan versus actual, the training load and the personal bests, and proposes a
change. Every step is returned as a transcript, so the tour can show what an assistant reads and
why it suggests what it does. The rules are deliberately simple and transparent:

* Threshold pace: best 5 km pace + 10 to 20 s/km. The next tempo run becomes structured
  intervals (warm-up, 4 x 6 min at threshold with 2 min easy, cool-down), sent to the watch.
* Form below -20 (fatigue well above fitness): the next long run is shortened by 15 %.
* Diary: the first open question without an answer gets one from the efficiency trend (speed per
  heartbeat on easy runs, the last 5 against the 5 before), with what that cannot tell.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date
from pathlib import Path
from typing import Any

from . import __version__
from .sandbox import EXAMPLE_CLIENT


def _clock(seconds: float) -> str:
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02}"


def plan_change(context: dict, load: dict, bests: dict, today: date) -> tuple[dict | None, str, list[str], list[str]]:
    """(new plan content or None, reason, evidence workout ids, notes for the transcript)."""
    plan = (context.get("plan") or {}).get("content") or {}
    sessions = [dict(s) for s in plan.get("sessions") or []]
    notes: list[str] = []
    evidence: list[str] = []
    upcoming = [s for s in sessions if s.get("date", "") >= today.isoformat()]
    if not upcoming:
        return None, "", [], ["No upcoming sessions in the plan: nothing to suggest."]
    five_k = next((r for r in bests.get("running", []) if r.get("distance_m") == 5000), None)
    best = (five_k or {}).get("efforts", [None])[0] if five_k and five_k.get("efforts") else None
    reasons = []
    tempo = next((s for s in upcoming if s.get("sport") == "running" and "tempo" in (s.get("description") or "").lower()), None)
    if best and tempo:
        pace = best["pace_s_km"]
        fast, slow = round(pace + 10), round(pace + 20)
        evidence.append(best["workout_id"])
        notes.append(f"Best 5 km: {_clock(best['seconds'])} ({_clock(pace)}/km) on {best['date']}. "
                     f"Threshold pace from it: {_clock(fast)}–{_clock(slow)}/km.")
        tempo.update(minutes=57, description="Threshold intervals 4 x 6 min", steps=[
            {"kind": "warmup", "minutes": 15},
            {"repeat": 4, "steps": [{"kind": "active", "minutes": 6, "target": {"type": "pace", "from": fast, "to": slow}},
                                    {"kind": "recovery", "minutes": 2}]},
            {"kind": "cooldown", "minutes": 10}])
        reasons.append(f"your best 5 km is now {_clock(best['seconds'])}, so the {tempo['date']} tempo becomes "
                       f"4 x 6 min at {_clock(fast)}–{_clock(slow)}/km, sent to your watch step by step")
    elif not best:
        notes.append("No 5 km best yet: the tempo session stays as it is.")
    current = load.get("current") or {}
    form = current.get("form")
    if form is not None:
        notes.append(f"Training load ({load.get('basis')}): fitness {current.get('fitness')}, fatigue {current.get('fatigue')}, form {form}.")
    long_run = next((s for s in upcoming if s.get("sport") == "running" and "long" in (s.get("description") or "").lower()), None)
    if form is not None and form < -20 and long_run and long_run.get("minutes"):
        shorter = round(long_run["minutes"] * 0.85 / 5) * 5
        reasons.append(f"form is {form:g} (fatigue well above fitness), so the long run goes from {long_run['minutes']} to {shorter} minutes")
        long_run["minutes"] = shorter
    if not reasons:
        return None, "", evidence, notes + ["Nothing to change by these rules."]
    reason = ("Example assistant (fixed rules, no AI): " + "; ".join(reasons) + ".")[:600]
    return {"sessions": sessions}, reason, evidence, notes


DIARY_LIMITS = ("Example assistant (fixed rules, no AI): it compares speed per heartbeat on runs of 20 minutes or more "
                "on flat ground. Heat, sleep, fatigue and shoes are not recorded, so it cannot say why it changed.")


def diary_answer(trend: dict) -> tuple[str, list[str]]:
    """(answer, evidence workout ids) from get_efficiency_trend."""
    points = trend.get("points") or []
    change = trend.get("change")
    if not change:
        return (f"Not enough easy runs to compare yet: {len(points)} found since {trend.get('since')}, 6 needed "
                "(the last 5 against the 5 before)."), [p["workout_id"] for p in points]
    direction = "faster" if change["pct"] > 0 else "slower" if change["pct"] < 0 else "the same"
    return (f"Speed per heartbeat went from {change['earlier_median']} to {change['recent_median']} m/min per bpm "
            f"({change['pct']:+g}%): at the same heart rate you ran {direction} on the last 5 easy runs than on the 5 before."
            ), [p["workout_id"] for p in points[-10:]]


async def _run(data_dir: Path) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import Implementation

    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(root), os.environ.get("PYTHONPATH")]))}
    env.pop("FIT_STUDIO_MCP_READ_ONLY", None)
    params = StdioServerParameters(command=sys.executable, args=["-m", "fit_studio", "--mcp", "--data-dir", str(data_dir)],
                                   env=env, cwd=str(root))
    transcript: list[dict[str, Any]] = []

    async with stdio_client(params) as (read, write), \
            ClientSession(read, write, client_info=Implementation(name=EXAMPLE_CLIENT, version=__version__)) as session:
        await session.initialize()

        async def call(tool: str, arguments: dict | None = None, said: str = "") -> dict:
            result = await session.call_tool(tool, arguments or {})
            text = next((getattr(part, "text", None) for part in result.content if getattr(part, "text", None)), None)
            data = json.loads(text) if text else {}
            transcript.append({"tool": tool, "arguments": arguments or {}, "said": said})
            return data

        context = await call("get_training_context", said="Reads the goal, the current plan and its version.")
        await call("get_plan_adherence", said="Checks which planned sessions were done, different or missed.")
        max_hr_known = True
        load = await call("get_training_load", {"months": 3, "basis": "hr"}, said="Reads fitness, fatigue and form from heart-rate zones.")
        if load.get("problem") == "no_max_hr":
            max_hr_known = False
            load = await call("get_training_load", {"months": 3, "basis": "effort"}, said="No maximum heart rate: uses effort ratings instead.")
        bests = await call("get_records", said="Reads personal bests to set paces.")
        content, reason, evidence, notes = plan_change(context, load, bests, date.today())
        proposal = None
        if content:
            version = (context.get("plan") or {}).get("version", 0)
            proposal = await call("propose_change", {"target": "plan", "base_version": version, "content": content,
                                                     "reason": reason, "evidence_workout_ids": evidence},
                                  said="Proposes the change. Nothing applies until you approve it.")
        diary = await call("list_diary_questions", {"include_closed": False}, said="Reads your open diary questions.")
        question = next((q for q in diary.get("questions", []) if not q.get("answers")), None)
        answer = None
        if question:
            trend = await call("get_efficiency_trend", {"months": 3}, said="Reads speed per heartbeat on easy runs.")
            text, cited = diary_answer(trend)
            notes.append(f"Diary: “{question['title']}” → {text}")
            answer = await call("answer_diary_question", {"question_id": question["id"], "answer": text, "limits": DIARY_LIMITS,
                                                          "evidence_workout_ids": cited},
                                said="Suggests an answer in the diary. You keep or dismiss it.")
        return {"transcript": transcript, "notes": notes, "reason": reason, "max_hr_known": max_hr_known,
                "proposal": {k: proposal.get(k) for k in ("id", "status", "message", "error")} if proposal else None,
                "diary_answer": {k: answer.get(k) for k in ("id", "status", "error")} if answer else None}


def run(data_dir: Path | str) -> dict[str, Any]:
    return asyncio.run(_run(Path(data_dir)))
