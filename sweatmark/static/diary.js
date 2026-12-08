"use strict";
// Diary questions and comparable sessions. Uses helpers from app.js and plan.js.

const diaryState = { questions: [], loaded: false };
const signed = (value, digits = 0) => `${value > 0 ? "+" : value < 0 ? "−" : "±"}${Math.abs(value).toFixed(digits)}`;
const paceDelta = (seconds, sport) => numeric(seconds) ? `${signed(seconds)} s/${sport === "swimming" ? "100 m" : "km"}` : null;
const workoutById = (id) => state.workouts.find((w) => w.id === id);

async function fetchQuestions() {
  diaryState.questions = (await (await api("/api/diary")).json()).questions;
  diaryState.loaded = true;
  return diaryState.questions;
}

async function loadDiary() {
  // Refresh the library too: another tab may have imported or removed workouts used as evidence.
  try { await Promise.all([fetchQuestions(), refresh()]); renderDiary(); }
  catch (error) { toast(t("Could not load the diary: {message}", { message: error.message }), true); }
}
window.loadDiary = loadDiary;

// -- Workout detail: comparable sessions and diary links -----------------------

async function afterDetail(workout) {
  const sequence = state.detailSeq;
  const target = $("#detail-extras");
  if (!target) return;
  target.innerHTML = `<p class="option-note">Looking for comparable sessions…</p>`;
  try {
    const [comparable, questions] = await Promise.all([
      (await api(`/api/workouts/${encodeURIComponent(workout.id)}/comparable`)).json(),
      fetchQuestions(),
    ]);
    if (sequence !== state.detailSeq) return;
    target.innerHTML = comparableSection(workout, comparable) + diaryLinkSection(workout, questions);
  } catch (error) {
    if (sequence === state.detailSeq) target.innerHTML = `<p class="option-note">${escape(t("Comparable sessions unavailable: {message}", { message: error.message }))}</p>`;
  }
}
window.afterDetail = afterDetail;

function comparableSection(workout, data) {
  const rule = t("Same sport, earlier, distance within ±{pct}%.", { pct: integer.format(data.rule.distance_tolerance_pct) });
  if (!data.matches.length) {
    return `<div class="compare-block"><h3>Comparable sessions</h3><p class="option-note">${escape(data.note && !data.matches.length && data.note.includes("no distance") ? t(data.note) : t("No earlier session matches. Rule: {rule}", { rule }))}</p></div>`;
  }
  const rows = data.matches.map((m) => {
    const deltas = [paceDelta(m.pace_delta_s, workout.sport) && t("pace {value}", { value: paceDelta(m.pace_delta_s, workout.sport) }),
      numeric(m.hr_delta) && t("HR {value} bpm", { value: signed(m.hr_delta) })].filter(Boolean).join(" · ");
    return `<li><button class="compare-open" data-open-compare="${escape(m.id)}"><strong>${escape(formatDate(m.start, true))}</strong><span>${escape(distance(m.dist_m))} · ${escape(duration(m.dur_s))}${numeric(m.fc_avg) ? ` · ${integer.format(m.fc_avg)} bpm` : ""}</span></button>
      <small class="compare-reason">${escape(m.reason)}</small>${deltas ? `<small class="compare-delta">${escape(deltas)}</small>` : ""}<button class="link-button compare-with" data-compare-with="${escape(m.id)}">${escape(t("Compare side by side"))}</button></li>`;
  }).join("");
  return `<div class="compare-block"><h3>Comparable sessions</h3><p class="option-note">${escape(rule)} ${escape(t(data.note))}</p><ul class="compare-list">${rows}</ul></div>`;
}

function diaryLinkSection(workout, questions) {
  const linked = questions.filter((q) => q.evidence.includes(workout.id));
  const open = questions.filter((q) => !q.closed && !q.evidence.includes(workout.id));
  const linkedList = linked.length ? `<ul class="diary-linked">${linked.map((q) => `<li>${icon("file")}${escape(q.title)}${q.closed ? ' <span class="status-pill">closed</span>' : ""}</li>`).join("")}</ul>` : "";
  const picker = open.length
    ? `<div class="diary-attach"><select id="attach-question" aria-label="Diary question">${open.map((q) => `<option value="${escape(q.id)}">${escape(q.title)}</option>`).join("")}</select><button class="button" data-attach="${escape(workout.id)}">Add as evidence</button></div>`
    : `<p class="option-note">${questions.length ? "No open question left to add this workout to." : "No diary questions yet."} <button class="link-button" data-goto-diary>Open the diary</button></p>`;
  return `<div class="compare-block"><h3>Diary</h3>${linkedList}${picker}</div>`;
}

async function saveQuestion(question, changes) {
  const fields = { title: question.title, sport: question.sport || null, notes: question.notes, conclusion: question.conclusion,
    closed: question.closed, evidence: question.evidence, ...changes };
  const saved = await (await api(`/api/diary/${encodeURIComponent(question.id)}`, jsonOptions({ expected_version: question.version, ...fields }, "PUT"))).json();
  diaryState.questions = diaryState.questions.map((q) => q.id === saved.id ? saved : q);
  return saved;
}

$("#detail-card").addEventListener("click", async (event) => {
  const compare = event.target.closest("[data-open-compare]");
  if (compare) { openWorkout(compare.dataset.openCompare); return; }
  if (event.target.closest("[data-goto-diary]")) { showView("diary"); return; }
  const attach = event.target.closest("[data-attach]");
  if (!attach) return;
  const question = diaryState.questions.find((q) => q.id === $("#attach-question").value);
  if (!question) return;
  attach.disabled = true;
  try {
    await saveQuestion(question, { evidence: [...question.evidence, attach.dataset.attach] });
    toast("Added to the diary question.");
    if (state.detail) afterDetail(state.detail);
  } catch (error) { toast(error.message, true); attach.disabled = false; }
});

// -- Diary page ----------------------------------------------------------------

function evidenceItem(question, id, cited = false) {
  const workout = workoutById(id);
  if (!workout && cited) return `<li class="evidence-missing">Workout removed from the library</li>`;
  if (!workout) return `<li class="evidence-missing">Workout removed from the library <small>(removed from the evidence on the next save)</small></li>`;
  const session = workout.session || {};
  return `<li><button class="compare-open" data-open-evidence="${escape(id)}">${sportIcon(workout.sport)}<span><strong>${escape(formatDate(workout.ts, true))}</strong><small>${escape(distance(session.dist_m))} · ${escape(duration(session.dur_s))}${numeric(session.fc_avg) ? ` · ${integer.format(session.fc_avg)} bpm` : ""}</small></span></button>${question.closed ? "" : `<button class="remove-button" data-unlink="${escape(id)}">Remove</button>`}</li>`;
}

function answerItem(question, answer) {
  const pending = answer.status === "pending";
  const cited = answer.evidence.length
    ? `<ul class="evidence-list">${answer.evidence.map((id) => evidenceItem({ ...question, closed: true }, id, true)).join("")}</ul>` : "";
  const actions = pending
    ? `<div class="proposal-actions"><button class="button button-dark" data-keep-answer="${escape(answer.id)}">Keep</button><button class="button" data-dismiss-answer="${escape(answer.id)}">Dismiss</button></div>`
    : question.closed ? "" : `<div class="proposal-actions"><button class="link-button" data-copy-answer="${escape(answer.id)}">Copy into your conclusion</button></div>`;
  return `<div class="answer-block${pending ? " pending" : ""}">
    <p class="decided-line"><span class="status-pill ${pending ? "pending" : "approved"}">${pending ? "To review" : "Kept"}</span><span>${escape(answer.author)} · ${escape(when(answer.created_at))}</span></p>
    <p class="answer-text" data-user>${escape(answer.answer)}</p>
    ${answer.limits ? `<p class="answer-limits"><strong>What the data cannot tell</strong><span data-user>${escape(answer.limits)}</span></p>` : ""}
    ${cited}${actions}
  </div>`;
}

function questionCard(question) {
  const evidence = question.evidence.length
    ? `<ul class="evidence-list">${question.evidence.map((id) => evidenceItem(question, id)).join("")}</ul>`
    : `<p class="option-note">No workouts yet. Open a workout in the Library and choose “Add as evidence”.</p>`;
  return `<article class="panel question-card${question.closed ? " closed" : ""}" data-question="${escape(question.id)}">
    <header><h2 data-user>${escape(question.title)}</h2><span class="status-pill ${question.closed ? "approved" : "pending"}">${question.closed ? "Closed" : "Open"}</span></header>
    <p class="decided-line">${escape(t("{sport}version {v} · updated {when}", { sport: question.sport ? `${sportName(question.sport)} · ` : "", v: question.version, when: when(question.updated_at) }))}</p>
    ${question.notes ? `<p class="question-notes" data-user>${escape(question.notes)}</p>` : ""}
    <h3>${escape(t("Evidence ({n})", { n: question.evidence.length }))}</h3>${evidence}
    ${question.answers?.length ? `<h3>${escape(t("Assistant's answers ({n})", { n: question.answers.length }))}</h3>${question.answers.map((a) => answerItem(question, a)).join("")}` : ""}
    <label class="conclusion">Your conclusion<textarea name="conclusion" maxlength="4000" rows="3" ${question.closed ? "readonly" : ""} placeholder="What do these workouts tell you?">${escape(question.conclusion)}</textarea></label>
    <div class="proposal-actions">${question.closed
      ? `<button class="button" data-reopen>Reopen</button>`
      : `<button class="button" data-save-conclusion>Save conclusion</button><button class="button button-dark" data-close>Save and close</button>`}</div>
  </article>`;
}

function renderDiary() {
  const list = $("#question-list");
  list.innerHTML = diaryState.questions.length
    ? diaryState.questions.map(questionCard).join("")
    : `<div class="panel empty-note"><p>No questions yet. Ask something you want your workouts to answer, then collect the sessions that answer it.</p></div>`;
}

$("#question-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const data = Object.fromEntries(new FormData(form));
  try {
    await api("/api/diary", jsonOptions({ title: data.title, sport: data.sport || null, notes: data.notes }));
    form.reset();
    toast("Question added.");
    loadDiary();
  } catch (error) { toast(error.message, true); }
});

$("#question-list").addEventListener("click", async (event) => {
  const card = event.target.closest("[data-question]");
  if (!card) return;
  const evidence = event.target.closest("[data-open-evidence]");
  if (evidence) { showView("library"); openWorkout(evidence.dataset.openEvidence); return; }
  const question = diaryState.questions.find((q) => q.id === card.dataset.question);
  const textarea = card.querySelector("textarea[name=conclusion]");
  const decide = event.target.closest("[data-keep-answer], [data-dismiss-answer]");
  if (decide) {
    const keep = Boolean(decide.dataset.keepAnswer);
    decide.disabled = true;
    try {
      await api(`/api/diary/answers/${encodeURIComponent(decide.dataset.keepAnswer || decide.dataset.dismissAnswer)}`, jsonOptions({ decision: keep ? "keep" : "dismiss" }));
      toast(keep ? "Answer kept." : "Answer dismissed.");
      const draft = textarea.value;
      await fetchQuestions();
      renderDiary();
      const fresh = $(`[data-question="${CSS.escape(question.id)}"] textarea[name=conclusion]`);
      if (fresh && !fresh.readOnly) fresh.value = draft;
      window.refreshPendingBadge?.();
    } catch (error) { toast(error.message, true); decide.disabled = false; }
    return;
  }
  const copy = event.target.closest("[data-copy-answer]");
  if (copy) {
    const answer = question.answers.find((a) => a.id === copy.dataset.copyAnswer);
    if (answer) {
      textarea.value = textarea.value.trim() ? `${textarea.value.trim()}\n\n${answer.answer}` : answer.answer;
      textarea.focus();
    }
    return;
  }
  const conclusion = textarea.value;
  let changes = null;
  const unlink = event.target.closest("[data-unlink]");
  if (unlink) changes = { evidence: question.evidence.filter((id) => id !== unlink.dataset.unlink), conclusion };
  else if (event.target.closest("[data-save-conclusion]")) changes = { conclusion };
  else if (event.target.closest("[data-close]")) changes = { conclusion, closed: true };
  else if (event.target.closest("[data-reopen]")) changes = { closed: false };
  if (!changes) return;
  try {
    await saveQuestion(question, changes);
    renderDiary();
  } catch (error) {
    toast(error.message, true);
    if (/changed in the meantime/.test(error.message)) loadDiary();
  }
});

$("#nav-diary").addEventListener("click", () => showView("diary"));
