"""A context pack: goal, plan, plan versus actual, weekly totals, recent sessions and the diary
in one document, to paste into an AI chat that is not connected over MCP.

Only summaries go in: no samples, GPS or device identifiers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .training import local_day

MAX_WEEKS = 26
MAX_RECENT = 60

HEADINGS: dict[str, dict[str, Any]] = {
    "en": {"title": "My training context (FIT Studio)", "generated": "Generated", "intro":
           "Training data exported from FIT Studio for you to read. Missing values are unknown, not zero. "
           "If you suggest changes to the plan, list them per date so I can apply them myself.",
           "goal": "Goal", "no_goal": "No goal set.", "target_date": "Target date", "hours": "Hours per week",
           "plan": "Plan (version {v})", "no_plan": "No plan.", "adherence": "Plan versus actual",
           "rule": "Matched by sport and local day; \"different\" means the duration is more than {pct}% off.",
           "weeks": "Weekly totals", "recent": "Recent sessions", "diary": "Diary questions", "no_diary": "No questions.",
           "conclusion": "Conclusion", "open": "open", "closed": "closed",
           "cols_plan": ["Date", "Sport", "Planned", "Description", "Status", "Actual"],
           "cols_week": ["Week from", "Sessions", "Minutes", "Planned min", "km", "Longest", "Effort load"],
           "cols_recent": ["Date", "Sport", "Minutes", "km", "Avg HR", "Pace /km", "Ascent m", "Effort 1-10", "Note"],
           "status": {"done": "done", "different": "different", "missed": "missed", "upcoming": "upcoming"},
           "unplanned": "Workouts not in the plan", "sports": {},
           "note": "Summaries only: no samples, GPS or device identifiers."},
    "it": {"title": "Il mio contesto di allenamento (FIT Studio)", "generated": "Generato", "intro":
           "Dati di allenamento esportati da FIT Studio perché tu li legga. I valori mancanti sono sconosciuti, non zero. "
           "Se suggerisci modifiche al piano, elencale per data così posso applicarle io.",
           "goal": "Obiettivo", "no_goal": "Nessun obiettivo.", "target_date": "Data obiettivo", "hours": "Ore a settimana",
           "plan": "Piano (versione {v})", "no_plan": "Nessun piano.", "adherence": "Piano e realtà",
           "rule": "Abbinati per sport e giorno locale; \"diverso\" significa durata lontana più del {pct}%.",
           "weeks": "Totali settimanali", "recent": "Sessioni recenti", "diary": "Domande del diario", "no_diary": "Nessuna domanda.",
           "conclusion": "Conclusione", "open": "aperta", "closed": "chiusa",
           "cols_plan": ["Data", "Sport", "Previsto", "Descrizione", "Stato", "Fatto"],
           "cols_week": ["Settimana dal", "Sessioni", "Minuti", "Min previsti", "km", "Più lunga", "Carico fatica"],
           "cols_recent": ["Data", "Sport", "Minuti", "km", "FC media", "Passo /km", "Dislivello m", "Fatica 1-10", "Nota"],
           "status": {"done": "fatto", "different": "diverso", "missed": "saltato", "upcoming": "in programma"},
           "unplanned": "Allenamenti fuori piano",
           "sports": {"running": "corsa", "cycling": "ciclismo", "swimming": "nuoto", "walking": "camminata",
                      "hiking": "escursione", "strength": "forza", "other": "altro", "unknown": "sconosciuto"},
           "note": "Solo riepiloghi: niente campioni, GPS o identificativi dei dispositivi."},
}


def _number(value, digits=0):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return round(value, digits) if digits else round(value)


def build_pack(store, context, training, diary, weeks: int = 8, today: date | None = None) -> dict:
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    today = today or datetime.now(training.zone).date()
    since = today - timedelta(days=7 * weeks)
    recent = []
    for item in store.summaries(since, today):
        day = local_day(item["ts"], training.zone)
        if day < since or day > today:
            continue
        session = item.get("session") or {}
        dist = _number(session.get("dist_m"))
        recent.append({"date": day.isoformat(), "sport": item.get("sport"),
                       "minutes": _number((session.get("dur_s") or 0) / 60) if session.get("dur_s") else None,
                       "km": round(dist / 1000, 2) if dist else None, "fc_avg": _number(session.get("fc_avg")),
                       "pace": session.get("pace_avg") if item.get("sport") in {"running", "walking", "hiking"} else None,
                       "ascent_m": _number(session.get("asc_m")), "rpe": (item.get("feel") or {}).get("rpe"),
                       "note": (item.get("feel") or {}).get("note") or None, "id": item["id"]})
        if len(recent) >= MAX_RECENT:
            break
    adherence = training.adherence(today=today)
    adherence["sessions"] = [s for s in adherence["sessions"] if s["planned"]["date"] >= since.isoformat()]
    return {"generated_at": datetime.now().astimezone().isoformat(timespec="minutes"), "weeks": weeks,
            "goal": context.current("goal"), "plan": context.current("plan"), "adherence": adherence,
            "weekly": training.weekly(weeks, today=today), "recent_sessions": recent,
            "diary": diary.questions(True), "note": "Summaries only: no samples, GPS or device identifiers."}


def _table(columns, rows):
    clean = lambda value: "—" if value is None or value == "" else str(value).replace("|", "/").replace("\n", " ")
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(clean(value) for value in row) + " |" for row in rows]
    return "\n".join(lines)


def to_markdown(pack: dict, lang: str = "en") -> str:
    h = HEADINGS.get(lang, HEADINGS["en"])
    sport = lambda name: h["sports"].get(name, name)
    out = [f"# {h['title']}", "", f"{h['generated']}: {pack['generated_at']}", "", h["intro"], ""]
    goal = pack.get("goal")
    out.append(f"## {h['goal']}")
    if goal:
        g = goal["content"]
        out += ["", f"**{g.get('title')}**", ""]
        if g.get("target_date"):
            out.append(f"- {h['target_date']}: {g['target_date']}")
        if g.get("weekly_hours") is not None:
            out.append(f"- {h['hours']}: {g['weekly_hours']}")
        if g.get("notes"):
            out += ["", g["notes"]]
    else:
        out += ["", h["no_goal"]]
    out.append("")
    plan = pack.get("plan")
    adherence = pack["adherence"]
    if plan and adherence["sessions"]:
        out += [f"## {h['plan'].format(v=plan['version'])} — {h['adherence']}", "",
                h["rule"].format(pct=adherence["rule"]["duration_tolerance_pct"]), ""]
        rows = []
        for entry in adherence["sessions"]:
            planned, workout = entry["planned"], entry.get("workout")
            actual = None
            if workout:
                actual = " · ".join(filter(None, [f"{_number(workout.get('minutes'))} min" if workout.get("minutes") is not None else None,
                                                  f"{round(workout['dist_m'] / 1000, 1)} km" if workout.get("dist_m") else None]))
            rows.append([planned["date"], sport(planned["sport"]), f"{planned['minutes']} min", planned.get("description"),
                         h["status"].get(entry["status"], entry["status"]), actual])
        out += [_table(h["cols_plan"], rows), ""]
        if adherence.get("unplanned"):
            out += [f"{h['unplanned']}: " + ", ".join(f"{w['start'][:10]} {sport(w['sport'])}" for w in adherence["unplanned"]), ""]
    elif plan:
        out += [f"## {h['plan'].format(v=plan['version'])}", ""]
        out += [_table(h["cols_plan"][:4], [[s["date"], sport(s["sport"]), f"{s['minutes']} min", s.get("description")]
                                           for s in plan["content"].get("sessions", [])]), ""]
    else:
        out += [f"## {h['plan'].format(v=0)}", "", h["no_plan"], ""]
    weeks = pack["weekly"]["weeks"]
    while weeks and not weeks[0]["sessions"] and not weeks[0].get("planned_sessions"):
        weeks = weeks[1:]  # leave out the empty weeks before anything happened
    out += [f"## {h['weeks']}", "", _table(h["cols_week"], [[w["week_start"], w["sessions"], _number(w["minutes"]),
            w.get("planned_minutes"), w["dist_km"], _number(w.get("longest_minutes")), w.get("rpe_load")] for w in weeks]), ""]
    out += [f"## {h['recent']}", "", _table(h["cols_recent"], [[r["date"], sport(r["sport"]), r["minutes"], r["km"], r["fc_avg"],
            r["pace"], r["ascent_m"], r.get("rpe"), r.get("note")] for r in pack["recent_sessions"]]), ""]
    out.append(f"## {h['diary']}")
    if pack["diary"]:
        for question in pack["diary"]:
            out += ["", f"### {question['title']} ({h['closed'] if question['closed'] else h['open']})"]
            if question.get("notes"):
                out += ["", question["notes"]]
            if question.get("conclusion"):
                out += ["", f"**{h['conclusion']}:** {question['conclusion']}"]
    else:
        out += ["", h["no_diary"]]
    out += ["", f"_{h['note']}_", ""]
    return "\n".join(out)
