"""A context pack: goal, plan, plan versus actual, weekly totals, recent sessions and the diary
in one document, to paste into an AI chat that is not connected over MCP.

Only summaries go in: no samples, GPS or device identifiers.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .context import steps_text
from .load import training_load
from .recovery import recovery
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
           "conclusion": "Conclusion", "answer": "Assistant's answer (kept)", "limits": "What the data cannot tell",
           "open": "open", "closed": "closed",
           "cols_plan": ["Date", "Sport", "Planned", "Description", "Status", "Actual"],
           "cols_week": ["Week from", "Sessions", "Minutes", "Planned min", "km", "Longest", "Effort load"],
           "cols_recent": ["Date", "Sport", "Minutes", "km", "Avg HR", "Pace /km", "Ascent m", "Effort 1-10", "Note"],
           "status": {"done": "done", "different": "different", "missed": "missed", "upcoming": "upcoming"},
           "unplanned": "Workouts not in the plan", "sports": {},
           "reps": "reps {done}/{planned}", "reps_target": "reps {done}/{planned}, {on}/{targets} on target by lap average",
           "load": "Training load",
           "load_line": "Fitness {fitness}, fatigue {fatigue}, form {form} (basis: {basis}; {with_load} of {workouts} workouts have a load).",
           "cols_load": ["Week from", "Load", "Avg of 4 weeks before", "Change %", "Sharp rise"], "yes": "yes",
           "recovery": "Sleep and recovery (Apple Health)",
           "recovery_line": ("Last 7 days against the 28 before: sleep {s7} vs {s28} h, resting HR {r7} vs {r28} bpm, "
                             "HRV (SDNN) {h7} vs {h28} ms. Latest day with values: {latest}."),
           "cols_recovery": ["Week from", "Days with data", "Sleep h", "Resting HR", "HRV SDNN ms"],
           "gear": "Gear", "cols_gear": ["Name", "Kind", "km", "Limit km", "Used %", "Last used"],
           "note": "Summaries only: no samples, GPS or device identifiers."},
    "it": {"title": "Il mio contesto di allenamento (FIT Studio)", "generated": "Generato", "intro":
           "Dati di allenamento esportati da FIT Studio perché tu li legga. I valori mancanti sono sconosciuti, non zero. "
           "Se suggerisci modifiche al piano, elencale per data così posso applicarle io.",
           "goal": "Obiettivo", "no_goal": "Nessun obiettivo.", "target_date": "Data obiettivo", "hours": "Ore a settimana",
           "plan": "Piano (versione {v})", "no_plan": "Nessun piano.", "adherence": "Piano e realtà",
           "rule": "Abbinati per sport e giorno locale; \"diverso\" significa durata lontana più del {pct}%.",
           "weeks": "Totali settimanali", "recent": "Sessioni recenti", "diary": "Domande del diario", "no_diary": "Nessuna domanda.",
           "conclusion": "Conclusione", "answer": "Risposta dell'assistente (tenuta)", "limits": "Cosa i dati non dicono",
           "open": "aperta", "closed": "chiusa",
           "cols_plan": ["Data", "Sport", "Previsto", "Descrizione", "Stato", "Fatto"],
           "cols_week": ["Settimana dal", "Sessioni", "Minuti", "Min previsti", "km", "Più lunga", "Carico fatica"],
           "cols_recent": ["Data", "Sport", "Minuti", "km", "FC media", "Passo /km", "Dislivello m", "Fatica 1-10", "Nota"],
           "status": {"done": "fatto", "different": "diverso", "missed": "saltato", "upcoming": "in programma"},
           "unplanned": "Allenamenti fuori piano",
           "reps": "ripetute {done}/{planned}", "reps_target": "ripetute {done}/{planned}, {on}/{targets} nel target per media del giro",
           "load": "Carico di allenamento",
           "load_line": ("Forma fisica {fitness}, fatica {fatigue}, forma del giorno {form} "
                         "(base: {basis}; {with_load} allenamenti su {workouts} hanno un carico)."),
           "cols_load": ["Settimana dal", "Carico", "Media 4 settimane prima", "Variazione %", "Aumento brusco"], "yes": "sì",
           "recovery": "Sonno e recupero (Apple Salute)",
           "recovery_line": ("Ultimi 7 giorni rispetto ai 28 precedenti: sonno {s7} contro {s28} h, "
                             "FC a riposo {r7} contro {r28} bpm, HRV (SDNN) {h7} contro {h28} ms. Ultimo giorno con valori: {latest}."),
           "cols_recovery": ["Settimana dal", "Giorni con dati", "Sonno h", "FC a riposo", "HRV SDNN ms"],
           "gear": "Attrezzatura", "cols_gear": ["Nome", "Tipo", "km", "Limite km", "Usato %", "Ultimo uso"],
           "sports": {"running": "corsa", "cycling": "ciclismo", "swimming": "nuoto", "walking": "camminata",
                      "hiking": "escursione", "strength": "forza", "other": "altro", "unknown": "sconosciuto"},
           "note": "Solo riepiloghi: niente campioni, GPS o identificativi dei dispositivi."},
}


def _reps_line(compared: dict | None, h: dict) -> str | None:
    if not compared or compared.get("reason"):
        return None
    values = {"done": min(compared["recorded_reps"], compared["planned_reps"]), "planned": compared["planned_reps"],
              "on": compared["on_target"], "targets": compared["with_target"]}
    return h["reps_target" if compared["with_target"] else "reps"].format(**values)


def _number(value, digits=0):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return round(value, digits) if digits else round(value)


def build_pack(store, context, training, diary, weeks: int = 8, today: date | None = None) -> dict:
    weeks = max(1, min(int(weeks), MAX_WEEKS))
    today = today or datetime.now(training.zone).date()
    since = today - timedelta(days=7 * weeks)
    recent = []
    for item in store.summaries(since, today, counted_only=True):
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
    basis = "hr" if store.setting("max_hr") else "effort"
    load = training_load(store, 3, basis, today=today, zone=training.zone)
    load = {"basis": basis, "current": load["current"], "coverage": load["coverage"], "weeks": load["weeks"][-6:]}
    gear = [g for g in store.gear_list() if not g["retired"]]
    rest = recovery(store, 42, today=today)
    return {"recovery": {k: rest[k] for k in ("weeks", "last_7_days", "previous_28_days", "latest_day")} if rest["latest_day"] else None,
            "generated_at": datetime.now().astimezone().isoformat(timespec="minutes"), "weeks": weeks,
            "load": load, "gear": gear,
            "goal": context.current("goal"), "plan": context.current("plan"), "adherence": adherence,
            "weekly": training.weekly(weeks, today=today), "recent_sessions": recent,
            "diary": diary.questions(True, answers=("kept",)), "note": "Summaries only: no samples, GPS or device identifiers."}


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
                                                  f"{round(workout['dist_m'] / 1000, 1)} km" if workout.get("dist_m") else None,
                                                  _reps_line(entry.get("reps"), h)]))
            described = " — ".join(filter(None, [planned.get("description"), steps_text(planned.get("steps") or [])]))
            rows.append([planned["date"], sport(planned["sport"]), f"{planned['minutes']} min", described,
                         h["status"].get(entry["status"], entry["status"]), actual])
        out += [_table(h["cols_plan"], rows), ""]
        if adherence.get("unplanned"):
            out += [f"{h['unplanned']}: " + ", ".join(f"{w['start'][:10]} {sport(w['sport'])}" for w in adherence["unplanned"]), ""]
    elif plan:
        out += [f"## {h['plan'].format(v=plan['version'])}", ""]
        out += [_table(h["cols_plan"][:4], [[s["date"], sport(s["sport"]), f"{s['minutes']} min",
                                            " — ".join(filter(None, [s.get("description"), steps_text(s.get("steps") or [])]))]
                                           for s in plan["content"].get("sessions", [])]), ""]
    else:
        out += [f"## {h['plan'].format(v=0)}", "", h["no_plan"], ""]
    weeks = pack["weekly"]["weeks"]
    while weeks and not weeks[0]["sessions"] and not weeks[0].get("planned_sessions"):
        weeks = weeks[1:]  # leave out the empty weeks before anything happened
    out += [f"## {h['weeks']}", "", _table(h["cols_week"], [[w["week_start"], w["sessions"], _number(w["minutes"]),
            w.get("planned_minutes"), w["dist_km"], _number(w.get("longest_minutes")), w.get("rpe_load")] for w in weeks]), ""]
    load = pack.get("load")
    if load and load.get("current") and load["coverage"]["with_load"]:
        current = load["current"]
        out += [f"## {h['load']}", "", h["load_line"].format(fitness=current["fitness"], fatigue=current["fatigue"],
                form=current["form"], basis=load["basis"], **load["coverage"]), "",
                _table(h["cols_load"], [[w["week_start"], w["load"], w["previous_4_weeks_avg"], w["change_pct"],
                       h["yes"] if w["sharp_rise"] else ""] for w in load["weeks"]]), ""]
    rest = pack.get("recovery")
    if rest and any(w["days_with_data"] for w in rest["weeks"]):  # an export older than the window says nothing new
        hours = lambda minutes: round(minutes / 60, 1) if minutes is not None else "—"
        last, before = rest["last_7_days"], rest["previous_28_days"]
        out += [f"## {h['recovery']}", "", h["recovery_line"].format(
                    s7=hours(last["sleep_min"]), s28=hours(before["sleep_min"]), r7=last["resting_hr"] or "—",
                    r28=before["resting_hr"] or "—", h7=last["hrv_sdnn_ms"] or "—", h28=before["hrv_sdnn_ms"] or "—",
                    latest=rest["latest_day"]), "",
                _table(h["cols_recovery"], [[w["week_start"], w["days_with_data"], hours(w["sleep_min"]), w["resting_hr"], w["hrv_sdnn_ms"]]
                                            for w in rest["weeks"] if w["days_with_data"]]), ""]
    if pack.get("gear"):
        out += [f"## {h['gear']}", "", _table(h["cols_gear"], [[g["name"], g["kind"], g["km"], g["limit_km"], g["limit_pct"],
                (g["last_used"] or "")[:10]] for g in pack["gear"]]), ""]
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
            for answer in question.get("answers", []):
                out += ["", f"**{h['answer']}:** {answer['answer']}"]
                if answer.get("limits"):
                    out += ["", f"_{h['limits']}:_ {answer['limits']}"]
    else:
        out += ["", h["no_diary"]]
    out += ["", f"_{h['note']}_", ""]
    return "\n".join(out)
