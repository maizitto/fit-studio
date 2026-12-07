"use strict";
// Goal, plan and assistant suggestions. Uses helpers defined in app.js ($, api, escape, toast).

// draftBase: the version the open editor started from. Saving sends it, so a change made
// meanwhile (an approved suggestion, another tab) is never silently overwritten.
const planState = { context: null, proposals: [], editing: null, draft: null, draftBase: 0 };
const sportChoices = ["running", "cycling", "swimming", "walking", "strength", "other"];
const longDate = (iso) => new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" }).format(new Date(`${iso}T12:00:00`));
const when = (iso) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
const jsonOptions = (body, method = "POST") => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

async function loadPlan() {
  captureDraft();
  try {
    const [context, proposals] = await Promise.all([
      (await api("/api/context")).json(),
      (await api("/api/proposals")).json(),
    ]);
    planState.context = context;
    planState.proposals = proposals.proposals;
    renderPlanPage();
  } catch (error) { toast(`Could not load the plan: ${error.message}`, true); }
}
window.loadPlan = loadPlan;

async function refreshPendingBadge() {
  try {
    const context = await (await api("/api/context")).json();
    const badge = $("#nav-pending");
    badge.textContent = context.pending_proposals;
    badge.hidden = context.pending_proposals === 0;
    badge.setAttribute("aria-label", `${context.pending_proposals} suggestions to review`);
  } catch (_) { /* The library view reports connection problems. */ }
}

function renderPlanPage() {
  const pending = planState.proposals.filter((p) => p.status === "pending");
  const decided = planState.proposals.filter((p) => p.status !== "pending");
  $("#proposal-list").innerHTML = pending.length ? pending.map(proposalCard).join("")
    : `<p class="muted-line">No suggestions waiting. When an assistant proposes a change over MCP, it appears here for you to approve or reject.</p>`;
  $("#proposal-history").hidden = decided.length === 0;
  $("#proposal-history-list").innerHTML = decided.slice(0, 20).map(decidedLine).join("");
  $("#goal-panel").innerHTML = planState.editing === "goal" ? goalForm() : goalView();
  $("#training-plan-panel").innerHTML = planState.editing === "plan" ? planForm() : planView();
  refreshPendingBadge();
}

function proposalCard(p) {
  const rows = p.changes.map((c) => p.target === "goal" ? goalChangeRow(c) : planChangeRow(c)).join("");
  const evidence = p.evidence?.length ? `<span>Based on ${p.evidence.length} workout${p.evidence.length > 1 ? "s" : ""}</span>` : "";
  return `<article class="proposal-card" data-proposal="${escape(p.id)}">
    <div class="proposal-meta"><span class="proposal-target">${p.target === "goal" ? "Goal" : "Plan"}</span><span>${escape(p.author)}</span><span>${when(p.created_at)}</span>${evidence}<span>Expires ${when(p.expires_at)}</span></div>
    <p class="proposal-reason">“${escape(p.reason)}”</p>
    <table class="change-table"><thead><tr><th>${p.target === "goal" ? "Field" : "Session"}</th><th>Now</th><th>Suggested</th></tr></thead><tbody>${rows}</tbody></table>
    <label class="review-check"><input type="checkbox" data-review> I have reviewed these changes</label>
    <div class="proposal-actions"><button class="button button-dark" data-decide="approve" disabled>Approve</button><button class="button button-outline" data-decide="reject">Reject</button></div>
  </article>`;
}

function sessionText(s) {
  return s ? `${escape(sportName(s.sport))} · ${s.minutes} min${s.description ? ` · ${escape(s.description)}` : ""}` : "—";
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
  return `<div class="decided-line"><span class="status-pill ${p.status}">${labels[p.status] || p.status}</span><span>${p.target === "goal" ? "Goal" : "Plan"} · ${escape(p.reason)}</span><small>${p.decided_at ? when(p.decided_at) : ""}${p.decision_note ? ` · ${escape(p.decision_note)}` : ""}</small></div>`;
}

function revisionNote(revision) {
  if (!revision) return "";
  const by = revision.author === "owner" ? "changed by you" : `suggested by ${escape(revision.author)}, approved by you`;
  return `<p class="option-note">Version ${revision.version} · ${by} on ${when(revision.created_at)}</p>`;
}

function goalView() {
  const goal = planState.context?.goal;
  const g = goal?.content;
  const body = g ? `<p class="goal-title">${escape(g.title)}</p><dl class="goal-facts">
      <div><dt>Target date</dt><dd>${g.target_date ? longDate(g.target_date) : "—"}</dd></div>
      <div><dt>Hours per week</dt><dd>${g.weekly_hours ?? "—"}</dd></div></dl>${g.notes ? `<p>${escape(g.notes)}</p>` : ""}${revisionNote(goal)}`
    : `<p class="muted-line">No goal yet.</p>`;
  return `<div class="section-row"><h2 id="goal-title">Goal</h2><button class="text-button" data-edit="goal">${g ? "Edit" : "Add goal"}</button></div>${body}`;
}

function planView() {
  const plan = planState.context?.plan;
  const sessions = plan?.content.sessions || [];
  const rows = sessions.map((s) => `<tr><td>${longDate(s.date)}</td><td>${escape(sportName(s.sport))}</td><td>${s.minutes} min</td><td>${escape(s.description)}</td></tr>`).join("");
  const body = sessions.length ? `<table class="change-table plan-table"><thead><tr><th>Date</th><th>Sport</th><th>Time</th><th>Notes</th></tr></thead><tbody>${rows}</tbody></table>${revisionNote(plan)}`
    : `<p class="muted-line">No planned sessions yet.</p>${revisionNote(plan)}`;
  return `<div class="section-row"><h2 id="plan-title">Plan</h2><button class="text-button" data-edit="plan">${sessions.length ? "Edit" : "Add sessions"}</button></div>${body}`;
}

function outdatedNote(target) {
  const now = planState.context?.[target]?.version || 0;
  return now === planState.draftBase ? "" : `<p class="form-warning" role="alert">${icon("alert")}The ${target} changed while you were editing (now version ${now}). Saving is blocked so that change is not lost: cancel to see it, then edit again.</p>`;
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
      <button type="button" class="remove-button" data-remove="${i}" aria-label="Remove session">${icon("close")}</button></div>`).join("");
  return `<form id="plan-form" class="edit-form"><h2 id="plan-title">Edit plan</h2>${outdatedNote("plan")}${rows || `<p class="muted-line">No sessions.</p>`}
    <button type="button" class="text-button" data-add-session>${icon("plus")}Add session</button>
    <div class="proposal-actions"><button class="button button-dark" type="submit">Save plan</button><button class="button button-outline" type="button" data-cancel>Cancel</button></div></form>`;
}

function readPlanForm() {
  return [...document.querySelectorAll("#plan-form .session-row")].map((row) => ({
    date: row.querySelector("[name=date]").value,
    sport: row.querySelector("[name=sport]").value,
    minutes: Number(row.querySelector("[name=minutes]").value),
    description: row.querySelector("[name=description]").value.trim(),
  }));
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
    toast(changed ? `The ${target} changed while you were editing. Your draft is still open: cancel to see the current version, then edit again.` : error.message, true);
  }
  await loadPlan();
}

$("#plan-view").addEventListener("click", async (event) => {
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
    planState.draft.sessions.push({ date: next.toISOString().slice(0, 10), sport: last?.sport || "running", minutes: 45, description: "" });
    renderPlanPage();
    return;
  }
  const remove = event.target.closest("[data-remove]");
  if (remove) {
    planState.draft.sessions = readPlanForm().filter((_, i) => i !== Number(remove.dataset.remove));
    renderPlanPage();
    return;
  }
  if (event.target.closest("#refresh-plan")) { loadPlan(); return; }
  const decide = event.target.closest("[data-decide]");
  if (decide) {
    const card = decide.closest("[data-proposal]");
    const approve = decide.dataset.decide === "approve";
    decide.disabled = true;
    try {
      await api(`/api/proposals/${encodeURIComponent(card.dataset.proposal)}/decision`, jsonOptions({ approve }));
      toast(approve ? "Approved. The change is now current." : "Rejected. Nothing changed.");
    } catch (error) { toast(error.message, true); }
    await loadPlan();
  }
});

$("#plan-view").addEventListener("change", (event) => {
  const review = event.target.closest("[data-review]");
  if (review) review.closest("[data-proposal]").querySelector("[data-decide=approve]").disabled = !review.checked;
});

$("#plan-view").addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.id === "goal-form") {
    save("goal", goalFromForm(event.target));
  } else if (event.target.id === "plan-form") {
    save("plan", { sessions: readPlanForm() });
  }
});

$("#nav-plan").addEventListener("click", () => showView("plan"));
$("#copy-mcp").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("#mcp-config").textContent); toast("Configuration copied."); }
  catch (_) { toast("Select the text and copy it manually.", true); }
});

api("/api/status").then((r) => r.json()).then((status) => {
  const config = { mcpServers: { "fit-studio": { command: status.mcp.command, args: status.mcp.args } } };
  $("#mcp-config").textContent = JSON.stringify(config, null, 2);
}).catch(() => {});
refreshPendingBadge();
