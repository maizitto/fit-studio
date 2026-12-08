"use strict";
// Goal, plan and assistant suggestions. Uses helpers defined in app.js ($, api, escape, toast).

// draftBase: the version the open editor started from. Saving sends it, so a change made
// meanwhile (an approved suggestion, another tab) is never silently overwritten.
const planState = { context: null, proposals: [], adherence: null, weekly: null, editing: null, draft: null, draftBase: 0, history: {}, historyOpen: {} };
const sportChoices = ["running", "cycling", "swimming", "walking", "strength", "other"];
const longDate = (iso) => new Intl.DateTimeFormat(LOCALE, { weekday: "short", day: "numeric", month: "short" }).format(new Date(`${iso}T12:00:00`));
const when = (iso) => new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
const jsonOptions = (body, method = "POST") => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function loadPlan() {
  captureDraft();
  try {
    const [context, proposals, adherence, weekly] = await Promise.all([
      (await api("/api/context")).json(),
      (await api("/api/proposals")).json(),
      (await api("/api/plan/adherence")).json(),
      (await api("/api/summary/weekly?weeks=8")).json(),
    ]);
    planState.context = context;
    planState.proposals = proposals.proposals;
    planState.adherence = adherence;
    planState.weekly = weekly;
    renderPlanPage();
    loadActivity();
  } catch (error) { toast(t("Could not load the plan: {message}", { message: error.message }), true); }
}
window.loadPlan = loadPlan;

async function refreshPendingBadge() {
  try {
    const context = await (await api("/api/context")).json();
    const badge = $("#nav-pending");
    badge.textContent = context.pending_proposals;
    badge.hidden = context.pending_proposals === 0;
    badge.setAttribute("aria-label", t("Suggestions to review: {n}", { n: context.pending_proposals }));
    const answers = $("#nav-diary-pending");
    answers.textContent = context.pending_diary_answers;
    answers.hidden = !context.pending_diary_answers;
    answers.setAttribute("aria-label", t("Answers to review: {n}", { n: context.pending_diary_answers }));
  } catch (_) { /* The library view reports connection problems. */ }
}

// An assistant can add suggestions or diary answers while the page is open: check now and then.
setInterval(() => { if (!document.hidden) refreshPendingBadge(); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshPendingBadge(); });

function renderPlanPage() {
  const pending = planState.proposals.filter((p) => p.status === "pending");
  const decided = planState.proposals.filter((p) => p.status !== "pending");
  $("#proposal-list").innerHTML = pending.length ? pending.map(proposalCard).join("")
    : `<p class="muted-line">No suggestions waiting. When an assistant proposes a change over MCP, it appears here for you to approve or reject.</p>`;
  $("#proposal-history").hidden = decided.length === 0;
  $("#proposal-history-list").innerHTML = decided.slice(0, 20).map(decidedLine).join("");
  $("#goal-panel").innerHTML = planState.editing === "goal" ? goalForm() : goalView();
  $("#training-plan-panel").innerHTML = planState.editing === "plan" ? planForm() : planView();
  $("#weekly-panel").innerHTML = weeklyView();
  refreshPendingBadge();
}

function proposalCard(p) {
  const selectable = p.changes.length > 1;
  const pick = (i) => selectable ? `<td class="pick-cell"><input type="checkbox" data-accept="${i}" checked aria-label="Keep change ${i + 1}"></td>` : "";
  const rows = p.changes.map((c, i) => (p.target === "goal" ? goalChangeRow(c) : planChangeRow(c)).replace("<tr", `<tr data-change="${i}"`).replace(/^(<tr[^>]*>)/, `$1${pick(i)}`)).join("");
  const evidence = p.evidence?.length ? `<span>${escape(t(p.evidence.length > 1 ? "Based on {n} workouts" : "Based on 1 workout", { n: p.evidence.length }))}</span>` : "";
  return `<article class="proposal-card" data-proposal="${escape(p.id)}">
    <div class="proposal-meta"><span class="proposal-target">${p.target === "goal" ? "Goal" : "Plan"}</span><span>${escape(p.author)}</span><span>${when(p.created_at)}</span>${evidence}<span>${escape(t("Expires {when}", { when: when(p.expires_at) }))}</span></div>
    <p class="proposal-reason" data-user>“${escape(p.reason)}”</p>
    <div class="table-wrap"><table class="change-table"><thead><tr>${selectable ? '<th class="pick-cell">Keep</th>' : ""}<th>${p.target === "goal" ? "Field" : "Session"}</th><th>Now</th><th>Suggested</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${selectable ? '<p class="option-note">Untick a change to approve only the others.</p>' : ""}
    <label class="decision-note">Note for the assistant <small>(optional, it can read it)</small><textarea data-note maxlength="500" rows="2" placeholder="e.g. Keep the long run on Sunday."></textarea></label>
    <label class="review-check"><input type="checkbox" data-review> I have reviewed these changes</label>
    <div class="proposal-actions"><button class="button button-dark" data-decide="approve" disabled>Approve</button><button class="button button-outline" data-decide="reject">Reject</button></div>
  </article>`;
}

// Steps of a structured session, as in context.steps_text: "10 min warm-up · 5 × (3 min @ 4:10–4:25/km + 2 min recovery)".
const KIND_TEXT = { warmup: "warm-up", active: "", recovery: "recovery", rest: "rest", cooldown: "cool-down" };
const mmss = (seconds) => `${Math.floor(Math.round(seconds) / 60)}:${String(Math.round(seconds) % 60).padStart(2, "0")}`;
function stepText(step) {
  if (step.repeat) return `${step.repeat} × (${step.steps.map(stepText).join(" + ")})`;
  const length = step.minutes != null ? (step.minutes >= 1 ? `${nf.format(step.minutes)} min` : `${Math.round(step.minutes * 60)} s`)
    : step.distance_m != null ? (step.distance_m >= 1000 ? `${nf.format(step.distance_m / 1000)} km` : `${step.distance_m} m`) : t("until lap");
  let text = [length, t(KIND_TEXT[step.kind || "active"] || "")].filter(Boolean).join(" ");
  const target = step.target;
  if (target) text += target.type === "pace" ? ` @ ${mmss(target.from)}–${mmss(target.to)}/km` : ` @ ${integer.format(target.from)}–${integer.format(target.to)} ${target.type === "hr" ? "bpm" : "W"}`;
  if (step.note) text += ` (${step.note})`;
  return text;
}
const stepsText = (steps) => (steps || []).map(stepText).join(" · ");
window.stepsText = stepsText;

function sessionText(s) {
  return s ? `${escape(sportName(s.sport))} · ${s.minutes} min${s.description ? ` · <span data-user>${escape(s.description)}</span>` : ""}${s.steps?.length ? `<small class="steps-line" data-user>${escape(stepsText(s.steps))}</small>` : ""}` : "—";
}

function planChangeRow(c) {
  const label = { added: "New", removed: "Removed", changed: "Changed" }[c.change];
  return `<tr class="change-${c.change}"><td><strong>${longDate(c.date)}</strong><small>${label}</small></td><td>${sessionText(c.before)}</td><td>${sessionText(c.after)}</td></tr>`;
}

function goalChangeRow(c) {
  const show = (v) => v === null || v === undefined || v === "" ? "—" : escape(v);
  const names = { title: "Goal", target_date: "Target date", weekly_hours: "Hours per week", notes: "Notes" };
  return `<tr class="change-changed"><td><strong>${names[c.field] || escape(c.field)}</strong></td><td>${show(c.before)}</td><td>${show(c.after)}</td></tr>`;
}

function decidedLine(p) {
  const labels = { approved: "Approved", rejected: "Rejected", stale: "Out of date", expired: "Expired" };
  return `<div class="decided-line"><span class="status-pill ${p.status}">${labels[p.status] || p.status}</span><span>${t(p.target === "goal" ? "Goal" : "Plan")} · <span data-user>${escape(p.reason)}</span></span><small>${p.decided_at ? when(p.decided_at) : ""}${p.decision_note ? ` · ${escape(p.decision_note)}` : ""}</small></div>`;
}

function revisionNote(revision, target) {
  if (!revision) return "";
  const text = revision.author === "owner" ? t("Version {v} · changed by you on {when}", { v: revision.version, when: when(revision.created_at) })
    : t("Version {v} · suggested by {author}, approved by you on {when}", { v: revision.version, author: revision.author, when: when(revision.created_at) });
  const open = planState.historyOpen[target];
  const toggle = revision.version > 1 ? ` <button class="link-button" data-history="${target}" aria-expanded="${open ? "true" : "false"}">${escape(t(open ? "Hide earlier versions" : "Earlier versions"))}</button>` : "";
  return `<p class="option-note">${escape(text)}${toggle}</p>${open ? historyList(target, revision.version) : ""}`;
}

function revisionSummary(target, content) {
  if (target === "goal") return [content.title, content.target_date && longDate(content.target_date), numeric(content.weekly_hours) && t("{n} h/week", { n: content.weekly_hours })].filter(Boolean).join(" · ");
  const sessions = content.sessions || [];
  if (!sessions.length) return t("No sessions");
  const dates = sessions.map((s) => s.date).sort();
  const minutes = sessions.reduce((sum, s) => sum + (s.minutes || 0), 0);
  return t("{n} sessions · {from} – {to} · {minutes} min", { n: sessions.length, from: longDate(dates[0]), to: longDate(dates.at(-1)), minutes: integer.format(minutes) });
}

function historyList(target, current) {
  const revisions = planState.history[target];
  if (!revisions) return `<p class="option-note">${escape(t("Loading…"))}</p>`;
  return `<ol class="revision-list">${revisions.map((r) => `<li class="${r.version === current ? "current" : ""}"><div><strong>${escape(t("Version {v}", { v: r.version }))}</strong> <small>${escape(when(r.created_at))} · ${escape(r.author === "owner" ? t("you") : r.author)}</small></div>
    <div class="revision-summary" data-user>${escape(revisionSummary(target, r.content))}</div><small data-user>${escape(t(r.reason))}</small>
    ${r.version === current ? `<span class="status-pill done">${escape(t("Current"))}</span>` : `<button class="button button-outline button-small" data-restore="${target}" data-version="${r.version}">${escape(t("Restore"))}</button>`}</li>`).join("")}</ol>`;
}

async function loadHistory(target) {
  try {
    planState.history[target] = (await (await api(`/api/context/${target}/history?limit=30`)).json()).revisions;
  } catch (error) { planState.historyOpen[target] = false; toast(error.message, true); }
  renderPlanPage();
}

function goalView() {
  const goal = planState.context?.goal;
  const g = goal?.content;
  const body = g ? `<p class="goal-title">${escape(g.title)}</p><dl class="goal-facts">
      <div><dt>Target date</dt><dd>${g.target_date ? longDate(g.target_date) : "—"}</dd></div>
      <div><dt>Hours per week</dt><dd>${g.weekly_hours ?? "—"}</dd></div></dl>${g.notes ? `<p>${escape(g.notes)}</p>` : ""}${revisionNote(goal, "goal")}`
    : `<p class="muted-line">No goal yet.</p>`;
  return `<div class="section-row"><h2 id="goal-title">Goal</h2><button class="text-button" data-edit="goal">${g ? "Edit" : "Add goal"}</button></div>${body}`;
}

const statusLabels = { done: "Done", different: "Different", missed: "Missed", upcoming: "Upcoming" };

function actualCell(entry) {
  if (!entry) return "";
  const w = entry.workout;
  const label = `<span class="status-pill ${entry.status}">${statusLabels[entry.status]}</span>`;
  if (!w) return label;
  const what = [numeric(w.minutes) ? `${integer.format(w.minutes)} min` : null, numeric(w.dist_m) ? distance(w.dist_m) : null].filter(Boolean).join(" · ");
  const delta = entry.minutes_delta;
  const note = entry.status === "different" && numeric(delta) ? t(delta > 0 ? "Longer than planned by {n} min." : "Shorter than planned by {n} min.", { n: Math.abs(Math.round(delta)) }) : entry.note ? t(entry.note) : "";
  return `${label}<button class="link-button" data-open-actual="${escape(w.id)}">${escape(what || t("Open"))}</button>${note ? `<small>${escape(note)}</small>` : ""}${repsCompare(entry.reps)}`;
}

// Planned work steps next to the reps the watch recorded, in order.
function repsCompare(c) {
  if (!c) return "";
  if (c.reason) return `<small>${escape(t("Reps not compared: the workout has no structured laps."))}</small>`;
  const head = c.with_target
    ? t("Reps {done} of {planned} · {on} of {targets} on target", { done: Math.min(c.recorded_reps, c.planned_reps), planned: c.planned_reps, on: c.on_target, targets: c.with_target })
    : t("Reps {done} of {planned}", { done: Math.min(c.recorded_reps, c.planned_reps), planned: c.planned_reps });
  const value = (r) => {
    if (!numeric(r.actual)) return "—";
    return r.target.type === "pace" ? `${clockText(r.actual)}/km` : `${integer.format(r.actual)} ${r.target.type === "hr" ? "bpm" : "W"}`;
  };
  const rows = c.reps.map((r) => `<tr><td>${r.rep}</td><td>${escape(stepText(r.step))}</td>
    <td>${r.lap ? escape([numeric(r.dur_s) ? clockText(r.dur_s) : null, numeric(r.dist_m) ? distance(r.dist_m) : null].filter(Boolean).join(" · ")) : escape(t("not recorded"))}</td>
    <td>${numeric(r.length_delta_pct) ? `${r.length_delta_pct > 0 ? "+" : ""}${r.length_delta_pct}%` : "—"}</td>
    <td>${r.target ? `<span class="in-target${r.on_target ? " good" : ""}">${escape(value(r))}${r.on_target === null ? "" : r.on_target ? " ✓" : " ✗"}</span>` : "—"}</td></tr>`).join("");
  return `<details class="reps-compare"><summary>${escape(head)}</summary><div class="table-wrap"><table class="lap-table"><thead><tr><th>REP</th><th>${escape(t("PLANNED"))}</th><th>${escape(t("RECORDED"))}</th><th>±</th><th>${escape(t("AVERAGE"))}</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="chart-note">${escape(t("Paired in order, first with first. Average: the whole lap's average against the planned target (✓ inside, ✗ outside); a rep can be inside on average and still drift."))}</p></details>`;
}

function adherenceSummary(a) {
  const t = a.totals;
  if (t.completion_pct === null) return "";
  const done = t.done + t.different, past = done + t.missed;
  const [head, rest] = window.t("{done} of {past}|past sessions done ({pct}%) · planned {planned} min, recorded {actual} min", { done, past, pct: t.completion_pct,
    planned: integer.format(t.planned_minutes_past), actual: integer.format(t.actual_minutes_past) }).split("|");
  const off = t.different ? window.t(" · {n} off by more than {pct}%", { n: t.different, pct: a.rule.duration_tolerance_pct }) : "";
  return `<p class="adherence-line"><strong>${escape(head)}</strong> ${escape(rest)}${escape(off)}</p>`;
}

function planExports(sessions) {
  const today = new Date(), iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  const upcoming = sessions.filter((s) => s.date >= iso).length;
  return `<div class="plan-exports"><a class="button button-outline button-small" href="/api/plan/calendar.ics?lang=${window.FIT_LANG || "en"}" download>${icon("calendar")}${escape(t("Add to calendar (.ics)"))}</a>
    ${upcoming ? `<a class="button button-outline button-small" href="/api/plan/workouts.zip" download>${icon("export")}${escape(t("Workouts for the watch ({n} .fit)", { n: upcoming }))}</a>` : ""}
    <p class="option-note">${escape(t("The calendar file updates the same events when you import it again. Each .fit workout has the session's steps (warm-up, repeats, targets) or, without steps, one timed step named after the session; many Garmin watches load them from GARMIN/NewFiles over USB."))}</p></div>`;
}

function planView() {
  const plan = planState.context?.plan;
  const sessions = plan?.content.sessions || [];
  const a = planState.adherence;
  const entries = a?.plan_version === plan?.version ? a.sessions : [];
  const rows = sessions.map((s, i) => `<tr class="${entries[i]?.status || ""}"><td>${longDate(s.date)}</td><td>${escape(sportName(s.sport))}</td><td>${s.minutes} min</td><td data-user>${escape(s.description)}${s.steps?.length ? `<small class="steps-line">${icon("spark")}${escape(stepsText(s.steps))}</small>` : ""}</td><td class="actual-cell">${actualCell(entries[i])}</td></tr>`).join("");
  const unplanned = a?.unplanned?.length ? `<p class="option-note">${t("Not in the plan:")} ${a.unplanned.map((w) => `<button class="link-button" data-open-actual="${escape(w.id)}">${escape(sportName(w.sport))} ${escape(formatDate(w.start))}</button>`).join(", ")}</p>` : "";
  const body = sessions.length ? `${a ? adherenceSummary(a) : ""}<div class="table-wrap"><table class="change-table plan-table"><thead><tr><th>Date</th><th>Sport</th><th>Time</th><th>Notes</th><th>Actual</th></tr></thead><tbody>${rows}</tbody></table></div>${unplanned}
    <p class="option-note">${escape(t("Matched by sport and day. “Different” means the duration is more than {pct}% away from the plan.", { pct: a?.rule.duration_tolerance_pct ?? 25 }))}</p>${planExports(sessions)}${revisionNote(plan, "plan")}`
    : `<p class="muted-line">No planned sessions yet.</p>${revisionNote(plan, "plan")}`;
  return `<div class="section-row"><h2 id="plan-title">Plan</h2><button class="text-button" data-edit="plan">${sessions.length ? "Edit" : "Add sessions"}</button></div>${body}`;
}

function weeklyView() {
  const weeks = planState.weekly?.weeks || [];
  if (!weeks.some((w) => w.sessions || w.planned_minutes)) return `<div class="section-row"><h2>Weeks</h2></div><p class="muted-line">No workouts or planned sessions in the last 8 weeks.</p>`;
  const max = Math.max(60, ...weeks.map((w) => Math.max(w.minutes, w.planned_minutes)));
  const width = 600, height = 186, base = 135, plot = 110, slot = (width - 20) / weeks.length, bar = Math.min(38, slot * .5);
  const bars = weeks.map((w, i) => {
    const x = 10 + slot * (i + .5);
    const done = w.minutes / max * plot, planned = w.planned_minutes / max * plot;
    const label = `Week of ${longDate(w.week_start)}: ${integer.format(w.minutes)} min recorded in ${w.sessions} sessions${w.planned_minutes ? `, ${w.planned_minutes} min planned` : ""}${w.rpe_load ? t(", effort load {n} from {k} rated", { n: integer.format(w.rpe_load), k: w.rated_sessions }) : ""}`;
    return `<g role="img" aria-label="${escape(label)}"><title>${escape(label)}</title>
      ${planned ? `<rect class="week-planned" x="${x - bar / 2 - 4}" y="${base - planned}" width="${bar + 8}" height="${planned}" rx="3"/>` : ""}
      ${done ? `<rect class="week-done" x="${x - bar / 2}" y="${base - done}" width="${bar}" height="${done}" rx="2"/>` : ""}
      <text class="overview-value" x="${x}" y="${base - Math.max(done, planned) - 6}" text-anchor="middle">${w.minutes ? integer.format(w.minutes) : ""}</text>
      <text class="overview-axis" x="${x}" y="${base + 16}" text-anchor="middle">${escape(new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short" }).format(new Date(`${w.week_start}T12:00:00`)))}</text>
      ${w.rpe_load ? `<text class="overview-axis week-load" x="${x}" y="${base + 32}" text-anchor="middle">${escape(t("load {n}", { n: integer.format(w.rpe_load) }))}</text>` : ""}</g>`;
  }).join("");
  return `<div class="section-row"><h2>Weeks</h2><span class="legend"><span class="legend-done"></span>Recorded min <span class="legend-planned"></span>Planned min</span></div>
    <svg class="weekly-svg" viewBox="0 0 ${width} ${height}" role="group" aria-label="Minutes per week, recorded and planned"><line class="overview-grid" x1="0" y1="${base}" x2="${width}" y2="${base}"/>${bars}</svg>
    <p class="option-note">${escape(t(planState.weekly.note))}${escape(t(" The assistant reads the same totals with get_weekly_summary."))}</p>`;
}

function outdatedNote(target) {
  const now = planState.context?.[target]?.version || 0;
  return now === planState.draftBase ? "" : `<p class="form-warning" role="alert">${icon("alert")}${escape(t("The {target} changed while you were editing (now version {v}). Saving is blocked so that change is not lost: cancel to see it, then edit again.", { target: t(target), v: now }))}</p>`;
}

function goalForm() {
  const g = planState.draft;
  return `<form id="goal-form" class="edit-form"><h2 id="goal-title">Edit goal</h2>${outdatedNote("goal")}
    <label>Goal<input name="title" required maxlength="200" value="${escape(g.title)}" placeholder="e.g. Run a 10K under 50 minutes"></label>
    <div class="form-row"><label>Target date<input type="date" name="target_date" value="${escape(g.target_date || "")}"></label>
    <label>Hours per week<input type="number" name="weekly_hours" min="0" max="40" step="0.5" value="${g.weekly_hours ?? ""}"></label></div>
    <label>Notes<textarea name="notes" maxlength="2000" rows="3">${escape(g.notes || "")}</textarea></label>
    <div class="proposal-actions"><button class="button button-dark" type="submit">Save goal</button><button class="button button-outline" type="button" data-cancel>Cancel</button></div></form>`;
}

function planForm() {
  const rows = planState.draft.sessions.map((s, i) => `<div class="session-row" data-row="${i}">
      <input type="date" name="date" required value="${escape(s.date)}" aria-label="Date">
      <select name="sport" aria-label="Sport">${[...new Set([...sportChoices, s.sport])].map((v) => `<option value="${escape(v)}" ${v === s.sport ? "selected" : ""}>${escape(sportName(v))}</option>`).join("")}</select>
      <input type="number" name="minutes" min="1" max="600" required value="${s.minutes}" aria-label="Minutes">
      <input name="description" maxlength="500" value="${escape(s.description)}" placeholder="Notes" aria-label="Notes">
      <button type="button" class="remove-button" data-remove="${i}" aria-label="Remove session">${icon("close")}</button>
      ${s.steps?.length ? `<p class="steps-kept">${escape(t("Steps for the watch: {steps}", { steps: stepsText(s.steps) }))} <button type="button" class="link-button" data-drop-steps="${i}">${escape(t("Remove steps"))}</button></p>` : ""}</div>`).join("");
  return `<form id="plan-form" class="edit-form"><h2 id="plan-title">Edit plan</h2>${outdatedNote("plan")}${rows || `<p class="muted-line">No sessions.</p>`}
    <button type="button" class="text-button" data-add-session>${icon("plus")}Add session</button>
    <div class="proposal-actions"><button class="button button-dark" type="submit">Save plan</button><button class="button button-outline" type="button" data-cancel>Cancel</button></div></form>`;
}

// Steps are not edited in the form (they come from an assistant's suggestion); they are kept as they are.
function readPlanForm() {
  return [...document.querySelectorAll("#plan-form .session-row")].map((row) => {
    const steps = planState.draft.sessions[Number(row.dataset.row)]?.steps;
    return {
      date: row.querySelector("[name=date]").value,
      sport: row.querySelector("[name=sport]").value,
      minutes: Number(row.querySelector("[name=minutes]").value),
      description: row.querySelector("[name=description]").value.trim(),
      ...(steps?.length ? { steps } : {}),
    };
  });
}

function goalFromForm(form) {
  const data = new FormData(form);
  const hours = data.get("weekly_hours");
  return { title: data.get("title").trim(), target_date: data.get("target_date") || null,
           weekly_hours: hours === "" ? null : Number(hours), notes: data.get("notes").trim() };
}

// Keep what was typed when the page re-renders around an open editor.
function captureDraft() {
  if (planState.editing === "plan" && $("#plan-form")) planState.draft.sessions = readPlanForm();
  if (planState.editing === "goal" && $("#goal-form")) planState.draft = goalFromForm($("#goal-form"));
}

async function save(target, content) {
  planState.draft = content;
  try {
    await api(`/api/context/${target}`, jsonOptions({ base_version: planState.draftBase, content }, "PUT"));
    planState.editing = null;
    toast(target === "goal" ? "Goal saved." : "Plan saved.");
  } catch (error) {
    const changed = (planState.context?.[target]?.version || 0) !== planState.draftBase || /now at version/.test(error.message);
    toast(changed ? t("The {target} changed while you were editing. Your draft is still open: cancel to see the current version, then edit again.", { target: t(target) }) : error.message, true);
  }
  await loadPlan();
}

$("#plan-view").addEventListener("click", async (event) => {
  const historyButton = event.target.closest("[data-history]");
  if (historyButton) {
    const target = historyButton.dataset.history;
    planState.historyOpen[target] = !planState.historyOpen[target];
    if (planState.historyOpen[target]) { planState.history[target] = null; renderPlanPage(); loadHistory(target); }
    else renderPlanPage();
    return;
  }
  const restore = event.target.closest("[data-restore]");
  if (restore) {
    const target = restore.dataset.restore, version = Number(restore.dataset.version);
    const base = planState.context?.[target]?.version || 0;
    if (!confirm(t("Bring back version {v}? It becomes the current {target} as a new version; nothing is deleted.", { v: version, target: t(target) }))) return;
    restore.disabled = true;
    try {
      const result = await (await api(`/api/context/${target}/restore`, jsonOptions({ version, base_version: base }))).json();
      toast(t("Version {v} restored as version {new}.", { v: version, new: result.version }));
      planState.history[target] = null;
      await loadPlan();
      loadHistory(target);
      refreshPendingBadge();
    } catch (error) { restore.disabled = false; toast(error.message, true); }
    return;
  }
  const edit = event.target.closest("[data-edit]");
  if (edit) {
    const target = edit.dataset.edit;
    const content = planState.context?.[target]?.content;
    planState.editing = target;
    planState.draftBase = planState.context?.[target]?.version || 0;
    planState.draft = structuredClone(content || (target === "goal" ? { title: "", target_date: null, weekly_hours: null, notes: "" } : { sessions: [] }));
    renderPlanPage();
    return;
  }
  if (event.target.closest("[data-cancel]")) { planState.editing = null; renderPlanPage(); return; }
  if (event.target.closest("[data-add-session]")) {
    planState.draft.sessions = readPlanForm();
    const last = planState.draft.sessions.at(-1);
    const next = last ? new Date(`${last.date}T12:00:00`) : new Date();
    if (last) next.setDate(next.getDate() + 1);
    const day = `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, "0")}-${String(next.getDate()).padStart(2, "0")}`;
    planState.draft.sessions.push({ date: day, sport: last?.sport || "running", minutes: 45, description: "" });
    renderPlanPage();
    return;
  }
  const remove = event.target.closest("[data-remove]");
  if (remove) {
    planState.draft.sessions = readPlanForm().filter((_, i) => i !== Number(remove.dataset.remove));
    renderPlanPage();
    return;
  }
  const drop = event.target.closest("[data-drop-steps]");
  if (drop) {
    planState.draft.sessions = readPlanForm().map((session, i) => {
      if (i !== Number(drop.dataset.dropSteps)) return session;
      const { steps, ...rest } = session;
      return rest;
    });
    renderPlanPage();
    return;
  }
  if (event.target.closest("#refresh-plan")) { loadPlan(); return; }
  const actual = event.target.closest("[data-open-actual]");
  if (actual) { showView("library"); openWorkout(actual.dataset.openActual); return; }
  const decide = event.target.closest("[data-decide]");
  if (decide) {
    const card = decide.closest("[data-proposal]");
    const approve = decide.dataset.decide === "approve";
    const boxes = [...card.querySelectorAll("[data-accept]")];
    const accepted = boxes.length ? boxes.filter((b) => b.checked).map((b) => Number(b.dataset.accept)) : null;
    if (approve && accepted && !accepted.length) { toast("Keep at least one change, or reject the suggestion.", true); return; }
    decide.disabled = true;
    try {
      const body = { approve, note: card.querySelector("[data-note]").value.trim() };
      if (approve && accepted && accepted.length < boxes.length) body.accepted = accepted;
      await api(`/api/proposals/${encodeURIComponent(card.dataset.proposal)}/decision`, jsonOptions(body));
      toast(approve ? (body.accepted ? t("Approved {kept} of {n} changes.", { kept: accepted.length, n: boxes.length }) : "Approved. The change is now current.") : "Rejected. Nothing changed.");
    } catch (error) { toast(error.message, true); }
    await loadPlan();
  }
});

$("#plan-view").addEventListener("change", (event) => {
  const card = event.target.closest("[data-proposal]");
  if (!card) return;
  const review = card.querySelector("[data-review]");
  const approve = card.querySelector("[data-decide=approve]");
  const boxes = [...card.querySelectorAll("[data-accept]")];
  const kept = boxes.filter((b) => b.checked).length;
  approve.disabled = !review.checked || (boxes.length > 0 && kept === 0);
  approve.textContent = boxes.length && kept < boxes.length ? t("Approve {kept} of {n}", { kept, n: boxes.length }) : t("Approve");
  for (const box of boxes) box.closest("tr").classList.toggle("dropped", !box.checked);
});

$("#plan-view").addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.id === "goal-form") {
    save("goal", goalFromForm(event.target));
  } else if (event.target.id === "plan-form") {
    save("plan", { sessions: readPlanForm() });
  }
});

const TOOL_LABELS = {
  list_workouts: "Listed workouts", get_workout: "Opened a workout", get_splits: "Asked for splits",
  get_training_context: "Read goal and plan", get_plan_adherence: "Read plan versus actual", get_weekly_summary: "Read weekly totals",
  get_training_load: "Read the training load", compare_workouts: "Compared two workouts side by side", get_gear: "Read the gear",
  get_proposal: "Checked a suggestion", get_comparable_workouts: "Compared workouts", list_diary_questions: "Read the diary",
  propose_change: "Proposed a change", answer_diary_question: "Suggested a diary answer", get_records: "Read personal bests", get_efficiency_trend: "Read the efficiency trend",
};

async function loadActivity() {
  const target = $("#assistant-activity");
  try {
    const activity = await (await api("/api/assistant/activity?limit=12")).json();
    if (!activity.items.length) {
      target.innerHTML = `<h3 class="detail-section-title">${escape(t("Assistant activity"))}</h3><p class="muted-line">${escape(t("No assistant has connected yet."))}</p>`;
      return;
    }
    const line = (item) => `<li><small>${escape(when(item.at))}</small><span>${escape(t(TOOL_LABELS[item.tool] || item.tool))}</span>${item.summary ? `<code data-user>${escape(item.summary)}</code>` : ""}</li>`;
    target.innerHTML = `<h3 class="detail-section-title">${escape(t("Assistant activity"))}</h3>
      <p class="activity-seen">${escape(t("Last call {when} from {client}", { when: when(activity.last_seen), client: activity.items[0].client }))}</p>
      <ol class="activity-list">${activity.items.map(line).join("")}</ol>
      <p class="option-note">${escape(t("FIT Studio records which tools were called and with which arguments, not what the assistant received. The last {n} calls are kept.", { n: integer.format(activity.kept) }))}</p>`;
  } catch (_) { target.innerHTML = ""; }
}

$("#nav-plan").addEventListener("click", () => showView("plan"));
refreshPendingBadge();
