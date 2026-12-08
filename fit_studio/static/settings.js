"use strict";

// Settings: the watched folder (inbox), shoes and bikes, maximum heart rate. Uses helpers from app.js and plan.js.

const settingsState = { watch: null, gear: [], editing: null, seq: 0 };
const GEAR_SPORTS = ["running", "cycling", "walking", "swimming", "other"];

async function loadSettings() {
  const sequence = ++settingsState.seq;
  try {
    const [watch, gear, heart] = await Promise.all([(await api("/api/watch")).json(), window.gearList(true), (await api("/api/settings")).json()]);
    if (sequence !== settingsState.seq) return;
    settingsState.watch = watch;
    settingsState.gear = gear;
    renderInbox();
    renderGear();
    renderHeart(heart);
  } catch (error) { toast(error.message, true); }
}
window.loadSettings = loadSettings;
$("#nav-settings").addEventListener("click", () => showView("settings"));

function renderInbox() {
  const w = settingsState.watch;
  const state = w.state;
  const status = w.enabled
    ? `<p class="inbox-status"><span class="note-dot live"></span>${escape(t("Watching"))} <code data-user>${escape(w.folder)}</code></p>`
    : `<p class="inbox-status"><span class="note-dot"></span>${escape(w.missing ? t("The saved folder is missing: choose it again or use the default.") : t("Not watching a folder."))}</p>`;
  const counts = state ? `<p class="muted-line">${escape(t("{n} imported automatically since FIT Studio started, {d} already in the library.", { n: state.imported, d: state.duplicates }))}${state.last_import ? ` ${escape(t("Last: {file}", { file: state.last_import.file }))}` : ""}${state.busy ? ` ${escape(t("Reading {file}…", { file: state.busy }))}` : ""}</p>` : "";
  const errors = state?.errors?.length ? `<details class="inbox-errors"><summary>${escape(t("{n} files not imported", { n: state.errors.length }))}</summary><ul>${state.errors.map((e) => `<li><strong data-user>${escape(e.file)}</strong>: ${escape(t(e.message))}</li>`).join("")}</ul></details>` : "";
  const fixed = w.fixed ? `<p class="option-note">${escape(t("Chosen with --watch when FIT Studio started; restart without it to change the folder here."))}</p>` : "";
  $("#inbox-panel").innerHTML = `<div class="section-row"><h2 id="inbox-title">${escape(t("Watched folder"))}</h2>${w.enabled && !w.fixed ? `<button class="text-button" data-watch-off>${escape(t("Stop watching"))}</button>` : ""}</div>
    ${status}${counts}${errors}
    <p class="option-note">${escape(t("Put new workout files here (FIT, GPX, TCX, JSON, a Strava or Apple Health export ZIP, or an unzipped Apple Health export folder) and they are imported within seconds, also after a restart. Files are read where they are; nothing is moved or deleted. Files already read are remembered."))}</p>
    <div class="inbox-actions">${w.fixed ? "" : `<button class="button ${w.enabled ? "button-dark" : "button-outline"}" data-watch-choose>${icon("folder")}${escape(t("Choose folder"))}</button>`}${w.enabled ? `<button class="button button-outline" data-watch-reveal>${escape(t("Open folder"))}</button><button class="button button-outline" data-watch-scan>${escape(t("Check now"))}</button>` : `<button class="button button-dark" data-watch-default>${escape(t("Watch the default folder"))}</button>`}${w.enabled && w.saved_folder && !w.fixed ? `<button class="text-button" type="button" data-watch-default>${escape(t("Back to the default folder"))}</button>` : ""}</div>
    ${w.fixed ? fixed : `<details class="inbox-path"${settingsState.typePath ? " open" : ""}><summary>${escape(t("Type a path instead"))}</summary><form class="inbox-form" id="inbox-form"><label>${escape(t("Another folder"))}<input id="inbox-path" placeholder="${escape(w.default_folder)}" value="${escape(w.saved_folder || "")}" spellcheck="false" autocomplete="off"></label><button class="button button-outline" type="submit">${escape(t("Watch this folder"))}</button></form></details>
    <p class="option-note">${escape(t("Default folder: {folder}", { folder: w.default_folder }))}</p>`}`;
}

// The dialog is the operating system's own, opened by FIT Studio on this computer: a web page cannot read a folder's full path.
async function chooseWatchFolder(button) {
  button.disabled = true;
  try {
    const { folder } = await (await api("/api/watch/choose", { method: "POST" })).json();
    if (folder) await saveWatch({ enabled: true, folder });
  } catch (error) {
    toast(error.message, true);
    settingsState.typePath = true;
    renderInbox();
    $("#inbox-path")?.focus();
    return;
  }
  button.disabled = false;
}

async function saveWatch(body) {
  try {
    settingsState.watch = await (await api("/api/watch", jsonOptions(body, "PUT"))).json();
    renderInbox();
    pollStatus();
    toast(body.enabled === false ? "Stopped watching the folder." : "Watching the folder.");
  } catch (error) { toast(error.message, true); }
}

$("#inbox-panel").addEventListener("click", async (event) => {
  if (event.target.closest("[data-watch-off]")) saveWatch({ enabled: false });
  if (event.target.closest("[data-watch-default]")) saveWatch({ enabled: true, folder: null });
  const choose = event.target.closest("[data-watch-choose]");
  if (choose) chooseWatchFolder(choose);
  if (event.target.closest("[data-watch-reveal]")) {
    try { await api("/api/watch/reveal", { method: "POST" }); } catch (error) { toast(error.message, true); }
  }
  const scan = event.target.closest("[data-watch-scan]");
  if (scan) {
    scan.disabled = true;
    try {
      const result = await (await api("/api/watch/scan", { method: "POST" })).json();
      settingsState.watch = result;
      renderInbox();
      if (result.added) await refresh();
      toast(result.added ? t(result.added === 1 ? "1 workout imported" : "{n} workouts imported", { n: result.added }) : "No new files.");
    } catch (error) { toast(error.message, true); scan.disabled = false; }
  }
});
$("#inbox-panel").addEventListener("submit", (event) => {
  if (event.target.id !== "inbox-form") return;
  event.preventDefault();
  const folder = $("#inbox-path").value.trim();
  saveWatch({ enabled: true, folder: folder || null });
});

// -- Gear -----------------------------------------------------------------------

function gearRow(g) {
  const bar = g.limit_km ? `<span class="gear-bar ${g.limit_pct >= 100 ? "over" : g.limit_pct >= 85 ? "near" : ""}" data-width="${Math.min(100, g.limit_pct)}"><i></i></span>` : "";
  const limit = g.limit_km ? t("{km} of {limit} km", { km: nf.format(g.km), limit: integer.format(g.limit_km) }) : t("{km} km", { km: nf.format(g.km) });
  const warn = g.limit_km && g.limit_pct >= 100 && !g.retired ? `<small class="gear-warn">${escape(t("Over your limit: time for a new pair?"))}</small>` : "";
  return `<tr class="${g.retired ? "retired" : ""}"><td><strong data-user>${escape(g.name)}</strong><small>${escape(t({ shoes: "Shoes", bike: "Bike", other: "Other" }[g.kind]))}${g.default_for ? ` · ${escape(t("default for {sport}", { sport: sportName(g.default_for) }))}` : ""}${g.retired ? ` · ${escape(t("retired"))}` : ""}</small></td>
    <td>${escape(limit)}${bar}${warn}</td><td>${integer.format(g.sessions)}</td><td>${g.last_used ? escape(formatDate(g.last_used, true)) : "—"}</td>
    <td class="gear-actions"><button class="text-button" data-gear-edit="${escape(g.id)}">${escape(t("Edit"))}</button></td></tr>`;
}

function gearForm(g) {
  const value = g || { name: "", kind: "shoes", default_for: "running", limit_km: 700, start_km: 0, retired: false, notes: "" };
  return `<form id="gear-form" class="edit-form gear-form" data-id="${escape(g?.id || "")}"><h3>${escape(t(g ? "Edit gear" : "New gear"))}</h3>
    <div class="form-row"><label>${escape(t("Name"))}<input name="name" required maxlength="80" value="${escape(value.name)}" placeholder="${escape(t("e.g. Road shoes, blue"))}"></label>
    <label>${escape(t("Kind"))}<select name="kind">${["shoes", "bike", "other"].map((k) => `<option value="${k}" ${k === value.kind ? "selected" : ""}>${escape(t({ shoes: "Shoes", bike: "Bike", other: "Other" }[k]))}</option>`).join("")}</select></label></div>
    <div class="form-row"><label>${escape(t("Replace after (km)"))}<input name="limit_km" type="number" min="1" max="100000" step="1" value="${value.limit_km ?? ""}" placeholder="${escape(t("No limit"))}"></label>
    <label>${escape(t("Already used before (km)"))}<input name="start_km" type="number" min="0" max="100000" step="1" value="${value.start_km ?? 0}"></label>
    <label>${escape(t("Use for new workouts of"))}<select name="default_for"><option value="">${escape(t("No sport"))}</option>${GEAR_SPORTS.map((s) => `<option value="${s}" ${s === value.default_for ? "selected" : ""}>${escape(sportName(s))}</option>`).join("")}</select></label></div>
    <label>${escape(t("Notes"))}<input name="notes" maxlength="500" value="${escape(value.notes || "")}"></label>
    <label class="check-filter"><input type="checkbox" name="retired" ${value.retired ? "checked" : ""}>${escape(t("Retired"))}</label>
    <div class="proposal-actions"><button class="button button-dark" type="submit">${escape(t("Save"))}</button><button class="button button-outline" type="button" data-gear-cancel>${escape(t("Cancel"))}</button>${g ? `<button class="remove-button" type="button" data-gear-delete="${escape(g.id)}">${escape(t("Delete"))}</button>` : ""}</div>
    <p class="option-note">${escape(t("New workouts of the chosen sport get this gear automatically; change it in any workout's detail."))}</p></form>`;
}

function renderGear() {
  const gear = settingsState.gear;
  const editing = settingsState.editing;
  const table = gear.length ? `<div class="table-wrap"><table class="change-table gear-table"><thead><tr><th>${escape(t("Gear"))}</th><th>${escape(t("Distance"))}</th><th>${escape(t("Sessions"))}</th><th>${escape(t("Last used"))}</th><th></th></tr></thead><tbody>${gear.map(gearRow).join("")}</tbody></table></div>` : `<p class="muted-line">${escape(t("No shoes or bikes yet."))}</p>`;
  const form = editing === "new" ? gearForm(null) : editing ? gearForm(gear.find((g) => g.id === editing)) : "";
  $("#gear-panel").innerHTML = `<div class="section-row"><h2 id="gear-title">${escape(t("Shoes and bikes"))}</h2>${editing ? "" : `<button class="text-button" data-gear-new>${icon("plus")}${escape(t("Add"))}</button>`}</div>${table}${form}`;
  for (const bar of document.querySelectorAll("#gear-panel .gear-bar")) bar.querySelector("i").style.width = `${bar.dataset.width}%`;
}

$("#gear-panel").addEventListener("click", async (event) => {
  if (event.target.closest("[data-gear-new]")) { settingsState.editing = "new"; renderGear(); $("#gear-form [name=name]").focus(); return; }
  const edit = event.target.closest("[data-gear-edit]");
  if (edit) { settingsState.editing = edit.dataset.gearEdit; renderGear(); return; }
  if (event.target.closest("[data-gear-cancel]")) { settingsState.editing = null; renderGear(); return; }
  const remove = event.target.closest("[data-gear-delete]");
  if (remove && confirm(t("Delete this gear? Workouts keep their data; only the link to this gear is removed."))) {
    try {
      await api(`/api/gear/${encodeURIComponent(remove.dataset.gearDelete)}`, { method: "DELETE" });
      settingsState.editing = null;
      settingsState.gear = await window.gearList(true);
      renderGear();
    } catch (error) { toast(error.message, true); }
  }
});

$("#gear-panel").addEventListener("submit", async (event) => {
  if (event.target.id !== "gear-form") return;
  event.preventDefault();
  const form = new FormData(event.target);
  const number = (key) => form.get(key) === "" ? null : Number(form.get(key));
  const body = { name: form.get("name").trim(), kind: form.get("kind"), default_for: form.get("default_for") || null,
    limit_km: number("limit_km"), start_km: number("start_km") ?? 0, notes: form.get("notes").trim(), retired: form.get("retired") === "on" };
  const id = event.target.dataset.id;
  try {
    await api(id ? `/api/gear/${encodeURIComponent(id)}` : "/api/gear", jsonOptions(body, id ? "PUT" : "POST"));
    settingsState.editing = null;
    settingsState.gear = await window.gearList(true);
    renderGear();
    toast("Saved.");
  } catch (error) { toast(error.message, true); }
});

// -- Maximum heart rate -------------------------------------------------------

function renderHeart(settings) {
  const value = settings.max_hr || "";
  $("#heart-panel").innerHTML = `<div class="section-row"><h2 id="heart-title">${escape(t("Maximum heart rate"))}</h2></div>
    <form class="zones-form" id="heart-form"><label>${escape(t("Your maximum heart rate"))} <input type="number" id="heart-max" min="120" max="230" step="1" value="${escape(String(value))}" placeholder="${escape(String(settings.highest_recorded_hr || ""))}"> bpm</label><button class="button button-outline button-small" type="submit">${escape(t("Save"))}</button></form>
    <p class="option-note">${escape(t("Used for heart-rate zones, easy-run efficiency and the heart-rate training load. A value from a maximal test is best."))}${settings.highest_recorded_hr ? ` ${escape(t("The highest value in your library is {n} bpm.", { n: settings.highest_recorded_hr }))}` : ""}</p>`;
}

$("#heart-panel").addEventListener("submit", async (event) => {
  if (event.target.id !== "heart-form") return;
  event.preventDefault();
  const raw = $("#heart-max").value;
  try {
    renderHeart(await (await api("/api/settings", jsonOptions({ max_hr: raw === "" ? null : Number(raw) }, "PUT"))).json());
    toast("Saved.");
  } catch (error) { toast(error.message, true); }
});
