"use strict";

// Sandbox guided tour: the whole flow, step by step, on practice data. Uses helpers from app.js.

const tourState = { data: null, result: null, running: false, ticked: new Set(JSON.parse(localStorage.getItem("fit-studio-tour") || "[]")) };

const FLOW = [
  ["Your watch or phone", "exports a workout file (FIT, GPX, TCX, Apple Health)."],
  ["Inbox folder", "FIT Studio picks it up by itself, once, and keeps the original."],
  ["Library", "one file on this computer: workouts, how they felt, gear, goal, plan and every version, your diary."],
  ["Analysis", "best efforts, zones, cardiac drift, training load, measurement errors left out. Computed once, kept."],
  ["Assistant", "reads summaries over MCP (no GPS, identifiers or original files) and can only suggest: plan changes and diary answers."],
  ["You", "keep all of it, part of it or nothing, with a note the assistant can read with get_proposal."],
  ["Watch and calendar", "you download the approved plan as .fit workouts and .ics events; you put the next recorded workout in the inbox."],
];

const STEPS = [
  { id: "inbox", title: "Drop the sample files into the inbox",
    text: "Open both folders and drag the files from “Try these files” into “Inbox”. Within seconds they appear in the library, with a notice for the new bests.",
    actions: [["reveal:samples", "Open the sample files"], ["reveal:inbox", "Open the inbox"]] },
  { id: "duplicate_and_error", title: "See what happens to a duplicate and a broken file",
    text: "The same run twice is imported once. The broken file is reported, not guessed at: Settings lists what could not be read.",
    actions: [["view:settings", "Open Settings"]] },
  { id: "detail", manual: true, title: "Open the new tempo run",
    text: "Best efforts with their rank, the heart-rate spike and GPS jump left out of the analysis, the route. The Apple Health run shows cardiac drift.",
    actions: [["open:latest", "Open the newest workouts"]] },
  { id: "feel", title: "Say how it felt",
    text: "Rate the effort from 1 to 10 and add a note in the workout's detail.",
    actions: [["open:latest", "Open the newest workout"]] },
  { id: "gear", title: "Add your shoes",
    text: "In Settings, add a pair with a replacement limit and make it the default for running. New runs get it automatically.",
    actions: [["view:settings", "Open Settings"]] },
  { id: "progress", manual: true, title: "Look at your progress",
    text: "Personal bests, training load (fitness, fatigue, form), weeks that rose too fast, and the routes map.",
    actions: [["view:progress", "Open Progress"]] },
  { id: "assistant", title: "Run the example assistant",
    text: "A real MCP client with fixed rules instead of a language model: it reads what an AI assistant reads, proposes a plan change and answers a diary question, so you can see the mechanics.",
    actions: [["assistant", "Run the example assistant"]] },
  { id: "decision", title: "Decide on the suggestion",
    text: "In Plan, compare before and after, keep only the changes you want, write a note, approve. It becomes a new plan version; the old one stays.",
    actions: [["view:plan", "Open Plan"]] },
  { id: "export", manual: true, title: "Send the plan to your watch and calendar",
    text: "In Plan, download the .fit workouts (the threshold session has its steps and paces) and the .ics calendar.",
    actions: [["view:plan", "Open Plan"]] },
  { id: "own_assistant", title: "Connect your own assistant to this sandbox",
    text: "Claude, Codex, OpenCode, Gemini, LM Studio or ChatGPT: the Plan page shows the configuration for each. While the sandbox runs it points to this practice library. Ask it how your week went, then to suggest a change.",
    actions: [["view:plan", "Open the configurations"]] },
];

async function loadTour(quiet = false) {
  try {
    tourState.data = await (await api("/api/sandbox")).json();
    renderTour();
  } catch (error) { if (!quiet) $("#tour-panel").innerHTML = `<p class="option-note">${escape(error.message)}</p>`; }
}
window.loadTour = loadTour;

function isDone(step) {
  return step.manual ? tourState.ticked.has(step.id) : Boolean(tourState.data?.done?.[step.id]);
}

function transcript(result) {
  if (!result) return "";
  const calls = result.transcript.map((c) => `<li><code>${escape(c.tool)}</code> ${escape(t(c.said))}</li>`).join("");
  const notes = result.notes.map((n) => `<li>${escape(n)}</li>`).join("");
  const outcome = [result.proposal?.id ? t("Suggestion saved: review it in Plan.") : result.proposal?.error ? t(result.proposal.message || result.proposal.error) : t("No suggestion this time."),
    result.diary_answer?.id ? t("Diary answer saved: keep or dismiss it in Diary.") : ""].filter(Boolean).join(" ");
  return `<div class="tour-transcript"><h4>${escape(t("What it did"))}</h4><ol>${calls}</ol>${notes ? `<h4>${escape(t("What it found"))}</h4><ul>${notes}</ul>` : ""}<p><strong>${escape(outcome)}</strong></p></div>`;
}

function renderTour() {
  $("#flow-panel").innerHTML = `<h2 id="flow-title">${escape(t("How it works"))}</h2><ol class="flow-list">${FLOW.map(([who, what]) => `<li><strong>${escape(t(who))}</strong><span>${escape(t(what))}</span></li>`).join("")}</ol>
    <p class="option-note">${escape(t("Everything stays in one SQLite file. An assistant keeps nothing between chats: get_training_context gives it goal, plan, pending suggestions and your latest decisions each time."))}</p>`;
  const done = STEPS.filter(isDone).length;
  const items = STEPS.map((step, index) => {
    const complete = isDone(step);
    const buttons = step.actions.map(([action, label]) => `<button class="button ${action === "assistant" ? "button-dark" : "button-outline"}" data-tour="${action}" data-step="${step.id}" ${action === "assistant" && tourState.running ? "disabled" : ""}>${escape(t(action === "assistant" && tourState.running ? "Running…" : label))}</button>`).join("");
    const tick = step.manual ? `<label class="check-filter"><input type="checkbox" data-tick="${step.id}" ${complete ? "checked" : ""}>${escape(t("Done"))}</label>` : "";
    const extra = step.id === "inbox" && tourState.data ? `<p class="option-note">${escape(t("Imported {a} · duplicates {d} · not readable {e}", { a: tourState.data.inbox.imported || 0, d: tourState.data.inbox.duplicate || 0, e: tourState.data.inbox.error || 0 }))}</p>`
      : step.id === "assistant" ? transcript(tourState.result) : "";
    return `<li class="tour-step ${complete ? "done" : ""}"><span class="tour-number" aria-hidden="true">${complete ? "✓" : index + 1}</span><div><h3>${escape(t(step.title))}${complete ? ` <span class="sr-only">${escape(t("(done)"))}</span>` : ""}</h3><p>${escape(t(step.text))}</p><div class="proposal-actions">${buttons}${tick}</div>${extra}</div></li>`;
  }).join("");
  $("#tour-panel").innerHTML = `<div class="section-row"><h2 id="tour-title">${escape(t("Try the whole flow"))}</h2><span class="legend">${escape(t("{n} of {total} done", { n: done, total: STEPS.length }))}</span></div><ol class="tour-steps">${items}</ol>`;
}

$("#tour-panel").addEventListener("change", (event) => {
  const id = event.target.dataset?.tick;
  if (!id) return;
  if (event.target.checked) tourState.ticked.add(id); else tourState.ticked.delete(id);
  localStorage.setItem("fit-studio-tour", JSON.stringify([...tourState.ticked]));
  renderTour();
});

$("#tour-panel").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-tour]");
  if (!button) return;
  const [kind, value] = button.dataset.tour.split(":");
  const step = STEPS.find((s) => s.id === button.dataset.step);
  if (step?.manual) { tourState.ticked.add(step.id); localStorage.setItem("fit-studio-tour", JSON.stringify([...tourState.ticked])); }
  if (kind === "view") { showView(value); return; }
  if (kind === "open") {
    const newest = [...state.workouts].sort((a, b) => (b.ts || "").localeCompare(a.ts || ""))[0];
    showView("library");
    if (newest) openWorkout(newest.id);
    return;
  }
  if (kind === "reveal") {
    try { await api(`/api/sandbox/reveal/${value}`, { method: "POST" }); }
    catch (error) { toast(`${error.message} ${tourState.data?.folders?.[value] || ""}`, true); }
    return;
  }
  if (kind === "assistant") {
    tourState.running = true;
    renderTour();
    try {
      tourState.result = await (await api("/api/sandbox/assistant", { method: "POST" })).json();
      window.refreshPendingBadge?.();
    } catch (error) { toast(error.message, true); }
    tourState.running = false;
    await loadTour();
  }
});

$("#nav-tour").addEventListener("click", () => showView("tour"));
