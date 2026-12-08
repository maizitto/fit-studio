"use strict";

const $ = (selector) => document.querySelector(selector);
const LOCALE = window.FIT_LANG === "it" ? "it-IT" : "en-GB";
const state = { workouts: [], selected: new Set(), activeId: null, detail: null, view: "library", metric: "fc", limit: 50, importing: false, detailSeq: 0, previewSeq: 0 };
const sportNames = { running: "Running", cycling: "Cycling", swimming: "Swimming", walking: "Walking", hiking: "Hiking", training: "Training", transition: "Transition", fitness_equipment: "Gym", unknown: "Other",
  generic: "Other", trail_running: "Trail running", mountain_biking: "Mountain biking", strength_training: "Strength", tennis: "Tennis", rowing: "Rowing",
  cross_country_skiing: "Cross-country skiing", alpine_skiing: "Skiing", paddling: "Paddling", kayaking: "Kayaking", stand_up_paddleboarding: "Stand-up paddling",
  surfing: "Surfing", boxing: "Boxing", rock_climbing: "Climbing", diving: "Diving", 53: "Diving" };
const nf = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const distanceFormat = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 });
const integer = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 0 });
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const numeric = (value) => typeof value === "number" && Number.isFinite(value);
const sportName = (sport) => t(sportNames[sport] || sport.replaceAll("_", " "));
const iconName = (sport) => ({ running: "run", cycling: "bike", swimming: "swim", walking: "run" })[sport] || "grid";
const icon = (name, cls = "") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const sportIcon = (sport) => `<span class="sport-icon ${escape(sport)}">${icon(iconName(sport))}</span>`;
const formatDate = (timestamp, long = false) => new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: long ? "long" : "short", ...(long ? { year: "numeric" } : {}) }).format(new Date(timestamp));
const formatTime = (timestamp) => new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit" }).format(new Date(timestamp));
const distance = (meters) => numeric(meters) ? `${distanceFormat.format(meters / 1000)} km` : "—";
const duration = (seconds) => { if (!numeric(seconds)) return "—"; const mins = Math.round(seconds / 60); return mins >= 60 ? `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, "0")}m` : `${mins} min`; };
const metricValue = (value, unit = "") => numeric(value) ? `${(unit === "km" ? distanceFormat : nf).format(value)}${unit ? `<span>${escape(unit)}</span>` : ""}` : "—";
const size = (bytes) => bytes >= 1024 * 1024 ? `${nf.format(bytes / 1024 / 1024)} MB` : `${nf.format(bytes / 1024)} KB`;
const warnings = (workout) => Array.isArray(workout?.quality?.warnings) ? workout.quality.warnings : [];
const hasWarning = (workout) => warnings(workout).some((warning) => warning.level !== "info");
const isDemo = (workout) => workout.quality?.synthetic === true;
let toastTimer, previewTimer;

function toast(message, error = false) {
  clearTimeout(toastTimer);
  $("#toast").textContent = t(message);
  $("#toast").classList.toggle("error", error);
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => { $("#toast").hidden = true; }, error ? 7000 : 4000);
}

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "X-Fit-Studio": "1", ...options.headers } });
  if (!response.ok) {
    let message = t("Request failed ({status}).", { status: response.status });
    try { const data = await response.json(); if (typeof data.detail === "string") message = t(data.detail); } catch (_) { /* Keep the HTTP error. */ }
    throw new Error(message);
  }
  return response;
}

function filteredWorkouts() {
  const query = $("#search-input").value.trim().toLocaleLowerCase();
  const sport = $("#sport-filter").value;
  const from = $("#date-from").value, to = $("#date-to").value;
  const kmMin = parseFloat($("#km-min").value), kmMax = parseFloat($("#km-max").value), feelOnly = $("#feel-only").checked;
  return state.workouts.filter((workout) => {
    const km = numeric(workout.session.dist_m) ? workout.session.dist_m / 1000 : null;
    if ((Number.isFinite(kmMin) && (km === null || km < kmMin)) || (Number.isFinite(kmMax) && (km === null || km > kmMax))) return false;
    if (feelOnly && !workout.feel) return false;
    const localDate = new Date(workout.ts);
    const day = `${localDate.getFullYear()}-${String(localDate.getMonth() + 1).padStart(2, "0")}-${String(localDate.getDate()).padStart(2, "0")}`;
    const haystack = `${sportName(workout.sport)} ${formatDate(workout.ts, true)} ${workout.provenance?.file || ""} ${workout.feel?.note || ""}`.toLocaleLowerCase();
    return (!sport || workout.sport === sport) && (!query || haystack.includes(query)) && (!from || day >= from) && (!to || day <= to);
  });
}

function dataBadge(workout) {
  if (hasWarning(workout)) return `<span class="data-badge warning">${icon("alert")}Check data</span>`;
  if (warnings(workout).length || !workout.sample_count) return `<span class="data-badge info">Summary</span>`;
  return `<span class="data-badge">${icon("check")}Available</span>`;
}

function renderStats() {
  const list = filteredWorkouts();
  const knownDistance = list.filter((w) => numeric(w.session.dist_m));
  const knownDuration = list.filter((w) => numeric(w.session.dur_s));
  $("#stat-count").textContent = list.length ? integer.format(list.length) : "—";
  $("#stat-count-note").textContent = list.length ? t(list.filter(isDemo).length ? "Includes example data · {n} in library" : "{n} in library", { n: state.workouts.length }) : t("Imported sessions");
  $("#stat-distance").innerHTML = knownDistance.length ? `${nf.format(knownDistance.reduce((sum, w) => sum + w.session.dist_m, 0) / 1000)}<span class="stat-unit">km</span>` : "—";
  $("#stat-distance-note").textContent = knownDistance.length && knownDistance.length < list.length ? t("{n} sessions with distance", { n: knownDistance.length }) : t("Recorded distances");
  $("#stat-time").textContent = knownDuration.length ? duration(knownDuration.reduce((sum, w) => sum + w.session.dur_s, 0)) : "—";
  $("#stat-time-note").textContent = knownDuration.length && knownDuration.length < list.length ? t("{n} sessions with duration", { n: knownDuration.length }) : t("Active time as reported by the source");
  const sports = [...new Set(list.map((w) => w.sport))];
  $("#stat-sports").textContent = sports.length || "—";
  $("#stat-sports-note").textContent = sports.length ? sports.map(sportName).join(" · ") : t("Imported sports");
  $("#drop-zone").classList.toggle("compact", state.workouts.length > 0);
}

function renderLibrary() {
  renderStats();
  const list = filteredWorkouts();
  renderOverviewCharts(list);
  $("#nav-count").textContent = state.workouts.length;
  $("#list-count").textContent = list.length;
  $("#selection-count").textContent = state.selected.size;
  $("#export-selection").disabled = state.selected.size === 0;
  $("#empty-library").hidden = state.workouts.length > 0;
  $("#empty-filter").hidden = !state.workouts.length || list.length > 0;
  $("#workout-table-wrap").hidden = list.length === 0;
  $("#list-subtitle").textContent = state.workouts.length ? t("Select the sessions to export.") : "";
  $("#workout-rows").innerHTML = list.slice(0, state.limit).map((workout) => `<tr class="${workout.id === state.activeId ? "active" : ""}">
    <td class="check-cell"><input type="checkbox" data-select="${escape(workout.id)}" ${state.selected.has(workout.id) ? "checked" : ""} aria-label="Select ${escape(sportName(workout.sport))} on ${escape(formatDate(workout.ts, true))}"></td>
    <td><button class="workout-open" data-open="${escape(workout.id)}">${sportIcon(workout.sport)}<span><strong>${escape(sportName(workout.sport))}${isDemo(workout) ? '<span class="example-tag">EXAMPLE</span>' : ""}${workout.possible_duplicates ? `<span class="duplicate-tag" title="${escape(t("Looks like a second recording of the same session: open it to check."))}">${escape(t("Duplicate?"))}</span>` : ""}${workout.not_counted_duplicate_of ? `<span class="duplicate-tag not-counted" title="${escape(t("Left out of the counts as a second recording."))}">${escape(t("Not counted"))}</span>` : ""}</strong><small>${escape(formatDate(workout.ts))} · ${escape(formatTime(workout.ts))}${workout.feel?.rpe ? ` · <span class="rpe-chip" title="${escape(t("Effort {n}/10", { n: workout.feel.rpe }))}">RPE ${workout.feel.rpe}</span>` : ""}${workout.feel?.note ? ` <span class="note-mark" title="${escape(workout.feel.note)}" data-user>✎</span>` : ""}</small></span></button></td>
    <td>${distance(workout.session.dist_m)}</td><td>${duration(workout.session.dur_s)}</td><td>${dataBadge(workout)}</td></tr>`).join("");
  const selectedVisible = list.filter((w) => state.selected.has(w.id)).length;
  $("#select-all").checked = list.length > 0 && selectedVisible === list.length;
  $("#select-all").indeterminate = selectedVisible > 0 && selectedVisible < list.length;
  $("#table-footer").textContent = state.workouts.length ? t("{shown} of {total} sessions · {selected} selected in library", { shown: Math.min(list.length, state.limit), total: list.length, selected: state.selected.size }) : t("Waiting for your first workout");
  $("#load-more").hidden = list.length <= state.limit;
}

function renderOverviewCharts(list) {
  $("#overview-charts").hidden = state.workouts.length === 0;
  const knownDistances = list.filter((w) => numeric(w.session.dist_m));
  const recent = knownDistances.slice(0, 8).reverse();
  const missingDistances = list.length - knownDistances.length;
  $("#distance-chart-note").textContent = `${knownDistances.length > 8 ? t("Last 8 · ") : ""}km${missingDistances ? t(" · {n} without distance", { n: missingDistances }) : ""}`;
  if (!recent.length) {
    $("#distance-chart").innerHTML = '<p class="overview-chart-empty">No distances available.</p>';
  } else {
    const maximum = Math.max(1, ...recent.map((w) => w.session.dist_m / 1000));
    const left = 34, plotWidth = 538, baseline = 125, plotHeight = 85;
    const slot = plotWidth / recent.length, barWidth = Math.min(46, slot * .6);
    const grid = [0, .5, 1].map((fraction) => {
      const y = baseline - fraction * plotHeight;
      return `<line class="overview-grid" x1="${left}" y1="${y}" x2="585" y2="${y}"/><text class="overview-axis" x="25" y="${y + 3}" text-anchor="end">${nf.format(maximum * fraction)}</text>`;
    }).join("");
    const bars = recent.map((w, index) => {
      const value = w.session.dist_m / 1000, height = value / maximum * plotHeight;
      const center = left + slot * (index + .5);
      const label = `${sportName(w.sport)}, ${formatDate(w.ts, true)}, ${formatTime(w.ts)}: ${distance(w.session.dist_m)}`;
      return `<g class="distance-column ${w.id === state.activeId ? "active" : ""}" data-chart-open="${escape(w.id)}" role="button" tabindex="0" aria-label="${escape(label)}"><title>${escape(label)}</title><rect class="chart-hitbox" x="${center - slot / 2}" y="12" width="${slot}" height="145"/><rect class="distance-bar" x="${center - barWidth / 2}" y="${baseline - height}" width="${barWidth}" height="${height}" rx="3"/><text class="overview-value" x="${center}" y="${baseline - height - 7}" text-anchor="middle">${nf.format(value)}</text><text class="overview-axis" x="${center}" y="148" text-anchor="middle">${escape(formatDate(w.ts))}</text></g>`;
    }).join("");
    $("#distance-chart").innerHTML = `<svg class="distance-overview-svg" viewBox="0 0 600 165" role="group" aria-label="Distances in kilometres, from oldest to newest session">${grid}${bars}</svg>`;
  }

  const times = new Map();
  let knownCount = 0;
  for (const w of list) {
    if (!numeric(w.session.dur_s)) continue;
    knownCount++;
    times.set(w.sport, (times.get(w.sport) || 0) + w.session.dur_s);
  }
  const total = [...times.values()].reduce((sum, value) => sum + value, 0);
  $("#sport-chart-total").textContent = knownCount ? `${duration(total)}${knownCount < list.length ? t(" · {n} without duration", { n: list.length - knownCount }) : ""}` : "";
  $("#sport-chart").innerHTML = times.size ? `<div class="sport-time-bars">${[...times].sort((a, b) => b[1] - a[1]).map(([sport, seconds]) => {
    const share = total > 0 ? seconds / total * 100 : 0;
    return `<button class="sport-time-row" data-chart-sport="${escape(sport)}" aria-label="${escape(t("Filter {sport}: {time}", { sport: sportName(sport), time: duration(seconds) }))}"><span class="sport-time-label">${icon(iconName(sport))}${escape(sportName(sport))}</span><span class="sport-time-track"><svg viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="sport-track" width="100" height="8" rx="4"/><rect class="sport-fill" width="${share}" height="8" rx="4"/></svg></span><span class="sport-time-duration">${escape(duration(seconds))}</span></button>`;
  }).join("")}</div>` : '<p class="overview-chart-empty">No durations available.</p>';
}

function renderSports() {
  const selected = $("#sport-filter").value;
  const sports = [...new Set(state.workouts.map((w) => w.sport))].sort();
  $("#sport-filter").innerHTML = '<option value="">All sports</option>' + sports.map((sport) => `<option value="${escape(sport)}">${escape(sportName(sport))}</option>`).join("");
  $("#sport-filter").value = sports.includes(selected) ? selected : "";
}

async function refresh(added = []) {
  const response = await api("/api/workouts");
  state.workouts = (await response.json()).workouts;
  const available = new Set(state.workouts.map((w) => w.id));
  state.selected = new Set([...state.selected, ...added].filter((id) => available.has(id)));
  if (!state.activeId || !available.has(state.activeId)) state.activeId = state.workouts[0]?.id || null;
  renderSports();
  renderLibrary();
  if (state.activeId) await openWorkout(state.activeId, false);
  if (state.view === "export") schedulePreview();
}

async function openWorkout(id, rerender = true) {
  const sequence = ++state.detailSeq;
  state.activeId = id;
  if (rerender) renderLibrary();
  const card = $("#detail-card");
  const changed = state.detail?.id !== id;
  card.setAttribute("aria-busy", "true");
  try {
    const detail = await (await api(`/api/workouts/${encodeURIComponent(id)}`)).json();
    if (sequence !== state.detailSeq) return;
    state.detail = detail;
    renderDetail();
    if (changed) card.scrollTop = 0;
    // One column: the detail sits under the list, so bring it into view.
    if (rerender && singleColumn()) card.scrollIntoView({ behavior: motion(), block: "start" });
  } catch (error) { toast(error.message, true); }
  finally { if (sequence === state.detailSeq) card.removeAttribute("aria-busy"); }
}

const singleColumn = () => window.matchMedia("(max-width: 980px)").matches;
const motion = () => (window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

function renderDetail() {
  const w = state.detail;
  if (!w) return;
  const session = w.session;
  const labelPace = w.sport === "cycling" ? "Speed" : "Pace";
  const listEntry = state.workouts.find((item) => item.id === w.id) || w;
  const issues = warnings(w);
  const duplicateNotes = (w.possible_duplicates || []).map((d) => `<div class="quality-note warning duplicate-note">${icon("alert")}<span>${escape(t("Possible duplicate: another recording of this sport starts {delta} s apart ({dist} · {time}{file}). Leave this one out of the counts, or open the other and remove it.", { delta: Math.abs(d.start_delta_s), dist: distance(d.dist_m), time: duration(d.dur_s), file: d.file ? ` · ${d.file}` : "" }))}
    <span class="duplicate-actions"><button type="button" class="link-button" data-exclude-duplicate="${escape(d.id)}">${escape(t("Don't count this one"))}</button><button type="button" class="link-button" data-open-duplicate="${escape(d.id)}">${escape(t("Open it"))}</button><button type="button" class="link-button" data-not-duplicate="${escape(d.id)}">${escape(t("Not a duplicate"))}</button></span></span></div>`).join("")
    + (w.not_counted_duplicate_of ? `<div class="quality-note duplicate-note">${icon("file")}<span>${escape(t("Not counted: marked as a second recording of another workout. It stays in the library but is left out of weekly totals, load, gear distance, records and trends."))}
    <span class="duplicate-actions"><button type="button" class="link-button" data-open-duplicate="${escape(w.not_counted_duplicate_of)}">${escape(t("Open the counted one"))}</button><button type="button" class="link-button" data-count-again>${escape(t("Count it again"))}</button></span></span></div>` : "");
  const qualityNotes = duplicateNotes + (issues.length ? issues.map((item) => `<div class="quality-note ${item.level === "info" ? "" : "warning"}">${icon(item.level === "info" ? "file" : "alert")}<span>${escape(t(item.message))}</span></div>`).join("") : (duplicateNotes ? "" : `<div class="quality-note">${icon("check")}<span>No issues reported.</span></div>`));
  $("#detail-card").innerHTML = `<button type="button" class="detail-back"><span aria-hidden="true">↑</span><span>Back to sessions</span></button><div class="detail-header">${sportIcon(w.sport)}<div><h2>${escape(sportName(w.sport))}${isDemo(w) ? ' <span class="example-tag">EXAMPLE</span>' : ""}</h2><small>${escape(formatDate(w.ts, true))} · ${escape(formatTime(w.ts))}</small></div>${dataBadge(listEntry)}</div>
    <div class="detail-stats"><div class="detail-stat"><small>Distance</small><strong>${metricValue(numeric(session.dist_m) ? session.dist_m / 1000 : null, "km")}</strong></div><div class="detail-stat"><small>Active time</small><strong>${escape(duration(session.dur_s))}</strong></div><div class="detail-stat"><small>Avg HR</small><strong>${metricValue(session.fc_avg, "bpm")}</strong></div></div>
    ${feelSection(w.feel || {})}
    <section class="insights-section" id="detail-insights" aria-live="polite"></section>
    <section class="chart-section"><div class="chart-toolbar"><h3>Chart</h3>${[["fc", "HR"], ["pace", labelPace], ["power", "Power"]].map(([value, label]) => `<button class="chart-tab ${state.metric === value ? "active" : ""}" data-metric="${value}" aria-pressed="${state.metric === value}">${label}</button>`).join("")}</div><p class="chart-note" id="chart-note"></p><div id="workout-chart"></div></section>
    ${routeSection(w)}
    <section class="zones-section" id="detail-zones" hidden></section>
    <section class="quality-section"><h3 class="detail-section-title">Data quality</h3>${qualityNotes}</section>
    ${lapTable(w)}
    <section class="compare-panel" id="compare-panel" aria-live="polite" hidden></section>
    <section class="compare-section" id="detail-extras" aria-live="polite"></section>
    <div class="detail-source"><span title="${escape(w.provenance?.file || "")}">${escape(w.provenance?.file || "Imported source")}</span>${isDemo(w) ? "" : `<a class="remove-button" href="/api/workouts/${encodeURIComponent(w.id)}/source" download>Original file</a>`}<button class="remove-button" id="remove-workout">Remove from library</button></div>`;
  renderChart();
  if (splitChoice()) loadSplits();
  loadZones();
  window.loadInsights?.(w);
  window.afterDetail?.(w);
}

// The GPS track drawn from the samples, with no map tiles: nothing leaves this computer.
function routeSection(w) {
  const fields = w.samples?.fields || [];
  const la = fields.indexOf("lat"), lo = fields.indexOf("lon"), di = fields.indexOf("distance_m");
  if (la < 0 || lo < 0) return "";
  const points = (w.samples.rows || []).filter((row) => numeric(row[la]) && numeric(row[lo]) && Math.abs(row[la]) <= 90 && Math.abs(row[lo]) <= 180);
  if (points.length < 10) return "";
  const step = Math.ceil(points.length / 900);
  const kept = points.filter((_, i) => i % step === 0 || i === points.length - 1);
  const midLat = kept.reduce((sum, row) => sum + row[la], 0) / kept.length;
  const scaleX = Math.cos(midLat * Math.PI / 180);
  const xs = kept.map((row) => row[lo] * scaleX), ys = kept.map((row) => -row[la]);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const span = Math.max(maxX - minX, maxY - minY) || 1e-6;
  const size = 300, pad = 14, unit = (size - 2 * pad) / span;
  const width = Math.max(120, (maxX - minX) * unit + 2 * pad), height = Math.max(120, (maxY - minY) * unit + 2 * pad);
  const px = (i) => (pad + (xs[i] - minX) * unit + (width - 2 * pad - (maxX - minX) * unit) / 2).toFixed(1);
  const py = (i) => (pad + (ys[i] - minY) * unit + (height - 2 * pad - (maxY - minY) * unit) / 2).toFixed(1);
  const path = kept.map((_, i) => `${i ? "L" : "M"}${px(i)} ${py(i)}`).join("");
  let markers = "";
  if (di >= 0) {
    let next = 1000;
    kept.forEach((row, i) => {
      if (numeric(row[di]) && row[di] >= next) {
        markers += `<g class="route-km"><circle cx="${px(i)}" cy="${py(i)}" r="7"/><text x="${px(i)}" y="${(+py(i) + 3).toFixed(1)}" text-anchor="middle">${next / 1000}</text></g>`;
        next += Math.max(1000, Math.ceil(row[di] / 1000 / 12) * 1000);
      }
    });
  }
  const last = kept.length - 1;
  return `<section class="route-section"><h3 class="detail-section-title">${escape(t("Route"))}</h3>
    <svg class="route-svg" viewBox="0 0 ${width.toFixed(0)} ${height.toFixed(0)}" role="img" aria-label="${escape(t("Route drawn from the GPS track"))}"><path class="route-line" d="${path}"/>${markers}<circle class="route-start" cx="${px(0)}" cy="${py(0)}" r="5"/><rect class="route-end" x="${(px(last) - 5).toFixed(1)}" y="${(py(last) - 5).toFixed(1)}" width="10" height="10" rx="2"/></svg>
    <p class="chart-note">${escape(t("Drawn from the GPS track on this computer, without map tiles. ● start ■ finish, numbers are kilometres. GPS stays out of exports unless you include it."))}</p></section>`;
}

const RPE_WORDS = { 1: "Very easy", 3: "Easy", 5: "Moderate", 7: "Hard", 9: "Very hard", 10: "Maximal" };

function feelSection(feel) {
  const options = [["", "–"], ...Array.from({ length: 10 }, (_, i) => [String(i + 1), String(i + 1)])].map(([value, label]) =>
    `<label class="rpe-option" title="${escape(value ? `${value}${RPE_WORDS[value] ? ` · ${t(RPE_WORDS[value])}` : ""}` : t("No rating"))}"><input type="radio" name="rpe" value="${value}" ${String(feel.rpe ?? "") === value ? "checked" : ""}><span>${label}</span></label>`).join("");
  return `<section class="feel-section"><h3 class="detail-section-title">${escape(t("How it felt"))}</h3>
    <form id="feel-form"><fieldset class="rpe-scale"><legend>${escape(t("Effort, 1 very easy · 10 maximal"))}</legend>${options}</fieldset>
    <textarea id="feel-note" data-user maxlength="1000" rows="2" placeholder="${escape(t("Legs, sleep, weather, pain, how the plan felt…"))}">${escape(feel.note || "")}</textarea>
    <div class="feel-actions"><small>${escape(t("Only you write this. Connected assistants can read it."))}</small><button class="button button-outline button-small" type="submit">${escape(t("Save"))}</button></div></form></section>`;
}

$("#detail-card").addEventListener("submit", async (event) => {
  if (event.target.id !== "feel-form") return;
  event.preventDefault();
  const form = event.target, id = state.detail?.id;
  const picked = form.querySelector("input[name=rpe]:checked")?.value;
  const body = { rpe: picked ? Number(picked) : null, note: form.querySelector("#feel-note").value };
  try {
    const saved = await (await api(`/api/workouts/${encodeURIComponent(id)}/feel`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
    const entry = state.workouts.find((w) => w.id === id);
    if (entry) { if (saved.rpe != null || saved.note) entry.feel = { rpe: saved.rpe, note: saved.note }; else delete entry.feel; }
    if (state.detail?.id === id) state.detail.feel = saved;
    renderLibrary();
    toast(saved.rpe != null || saved.note ? "Saved." : "Removed.");
  } catch (error) { toast(error.message, true); }
});

const SPLIT_CHOICES = [["", "Saved splits"], ["m:400", "400 m"], ["m:500", "500 m"], ["m:1609.344", "1 mile"], ["m:2000", "2 km"], ["m:5000", "5 km"],
  ["s:60", "1 min"], ["s:300", "5 min"], ["s:600", "10 min"], ["custom", "Custom…"]];
const splitChoice = () => localStorage.getItem("fit-studio-split") || "";

function lapRowsTable(fields, rows, firstLabel, showAll = false) {
  const columns = [["i", firstLabel], ["dist_m", "METRES"], ["dur_s", "TIME"], ["pace", "/KM"], ["fc_avg", "BPM"], ["power", "WATT"]];
  const present = columns.filter(([field]) => fields.includes(field) && (field !== "power" || rows.some((row) => numeric(row[fields.indexOf(field)]))));
  const cell = (row, field) => { const value = row[fields.indexOf(field)]; if (value === null || value === undefined) return "—"; if ((field === "dur_s" || field === "rest_s") && numeric(value)) { const seconds = Math.round(value); return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`; } return numeric(value) ? nf.format(value) : escape(value); };
  const renderRow = (row) => `<tr>${present.map(([field]) => `<td>${cell(row, field)}</td>`).join("")}</tr>`;
  const body = showAll || rows.length <= 12 ? rows.map(renderRow).join("") : rows.slice(0, 10).map(renderRow).join("") + `<tr><td colspan="${present.length}" class="lap-omitted">${escape(t("… {n} more in between …", { n: rows.length - 11 }))}</td></tr>` + renderRow(rows.at(-1));
  return `<div class="table-wrap${showAll && rows.length > 14 ? " tall" : ""}"><table class="lap-table"><thead><tr>${present.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function lapTable(workout) {
  const swim = Array.isArray(workout.swim_sets);
  const fields = swim ? workout.swim_set_fields : workout.lap_fields;
  const rows = swim ? workout.swim_sets : workout.laps;
  if (swim) {
    if (!fields?.length || !rows?.length) return "";
    const columns = [["i", "SET"], ["dist_m", "METRES"], ["dur_s", "TIME"], ["pace_100m", "/100 M"], ["swolf", "SWOLF"], ["fc_avg", "BPM"], ["rest_s", "REST"]];
    const present = columns.filter(([field]) => fields.includes(field));
    const cell = (row, field) => { const value = row[fields.indexOf(field)]; if (value === null || value === undefined) return "—"; if ((field === "dur_s" || field === "rest_s") && numeric(value)) { const seconds = Math.round(value); return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`; } return numeric(value) ? nf.format(value) : escape(value); };
    const tableRows = rows.map((row) => `<tr>${present.map(([field]) => `<td>${cell(row, field)}</td>`).join("")}</tr>`).join("");
    return `<section class="lap-section"><h3 class="detail-section-title">${t("Laps / sets from source")} · ${rows.length}</h3><div class="table-wrap"><table class="lap-table"><thead><tr>${present.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead><tbody>${tableRows}</tbody></table></div></section>`;
  }
  const hasDistance = numeric(workout.session?.dist_m) && workout.session.dist_m > 0;
  if ((!fields?.length || !rows?.length) && !hasDistance) return "";
  const kilometreSplits = workout.split_policy?.distance_m === 1000;
  const choice = hasDistance ? splitChoice() : "";
  const known = SPLIT_CHOICES.some(([value]) => value === choice);
  const custom = choice.startsWith("custom:") ? choice.slice(7) : "";
  const savedTitle = kilometreSplits ? "1 km splits" : "Laps from source";
  const picker = hasDistance ? `<label class="split-picker"><select id="split-choice" aria-label="${escape(t("Split length"))}">${SPLIT_CHOICES.map(([value, label]) => `<option value="${value}" ${(value === choice || (value === "custom" && custom)) ? "selected" : ""}>${escape(t(label))}</option>`).join("")}</select></label>
    <form class="split-custom" id="split-custom" ${custom ? "" : "hidden"}><input type="number" id="split-amount" min="0.1" step="any" value="${escape(custom.split(" ")[0] || "")}" aria-label="${escape(t("Length"))}"><select id="split-unit" aria-label="${escape(t("Unit"))}">${[["m", "m"], ["km", "km"], ["mi", "mi"], ["min", "min"]].map(([value, label]) => `<option value="${value}" ${custom.split(" ")[1] === value ? "selected" : ""}>${label}</option>`).join("")}</select><button class="button button-outline button-small" type="submit">${escape(t("Apply"))}</button></form>` : "";
  const savedTable = rows?.length ? lapRowsTable(fields, rows, kilometreSplits ? "SPLIT" : "LAP") + (rows.length > 12 ? `<p class="chart-note">${escape(t("First 10 and last shown. The export includes all of them."))}</p>` : "") : `<p class="chart-note">${escape(t("No saved splits for this workout."))}</p>`;
  const showSaved = !choice || (!known && !custom);
  return `<section class="lap-section"><div class="lap-toolbar"><h3 class="detail-section-title" id="split-title">${showSaved ? `${escape(t(savedTitle))} · ${rows?.length || 0}` : escape(t("Splits"))}</h3>${picker}</div><div id="split-body">${showSaved ? savedTable : `<p class="chart-note">${escape(t("Calculating…"))}</p>`}</div></section>`;
}

// -- Heart-rate zones -----------------------------------------------------------

async function loadZones(editing = false) {
  const w = state.detail;
  const target = $("#detail-zones");
  if (!w || !target) return;
  const sequence = state.detailSeq;
  try {
    const [result, settings] = await Promise.all([(await api(`/api/workouts/${encodeURIComponent(w.id)}/zones`)).json(), (await api("/api/settings")).json()]);
    if (sequence !== state.detailSeq) return;
    if (result.reason === "no_hr_samples" || (!numeric(w.session?.fc_avg) && !result.zones)) { target.hidden = true; return; }
    target.hidden = false;
    if (!result.zones || editing) {
      const suggested = settings.max_hr || settings.highest_recorded_hr || "";
      target.innerHTML = `<h3 class="detail-section-title">${escape(t("Heart-rate zones"))}</h3>
        <form class="zones-form" id="max-hr-form"><label>${escape(t("Your maximum heart rate"))} <input type="number" id="max-hr" min="120" max="230" step="1" value="${escape(String(suggested))}" required> bpm</label><button class="button button-outline button-small" type="submit">${escape(t("Show zones"))}</button>${editing ? `<button class="text-button" type="button" data-zones-cancel>${escape(t("Cancel"))}</button>` : ""}</form>
        <p class="chart-note">${escape(settings.highest_recorded_hr ? t("The highest value in your library is {n} bpm. A value from a maximal test is better; it is used for every workout.", { n: settings.highest_recorded_hr }) : t("Used for every workout. A value from a maximal test is best."))}</p>`;
      return;
    }
    const rows = result.zones.map((zone) => {
      const range = zone.to_bpm ? `${zone.from_bpm}–${zone.to_bpm - 1}` : `≥ ${zone.from_bpm}`;
      return `<div class="zone-row z${zone.zone}"><span class="zone-name">Z${zone.zone}</span><span class="zone-range">${range} bpm</span><span class="zone-bar"><i data-width="${Math.max(zone.pct, zone.seconds ? 1 : 0)}"></i></span><span class="zone-time">${escape(duration(zone.seconds))}</span><span class="zone-pct">${nf.format(zone.pct)}%</span></div>`;
    }).join("");
    target.innerHTML = `<div class="lap-toolbar"><h3 class="detail-section-title">${escape(t("Heart-rate zones"))} · ${escape(t("max {n} bpm", { n: result.max_hr }))}</h3><button class="text-button" data-zones-edit>${escape(t("Change"))}</button></div>${rows}
      <p class="chart-note">${escape(t("Share of maximum heart rate: under 65%, 65–80%, 80–88%, 88–95%, 95% and over. {basis}.", { basis: t(result.basis === "active time" ? "Active time only" : "Pauses unknown: recorded time") }))}</p>`;
    // The page's content security policy forbids inline style attributes; set widths through the CSSOM.
    for (const bar of target.querySelectorAll("[data-width]")) bar.style.width = `${bar.dataset.width}%`;
  } catch (error) { if (sequence === state.detailSeq) { target.hidden = false; target.innerHTML = `<p class="chart-note">${escape(error.message)}</p>`; } }
}

$("#detail-card").addEventListener("click", (event) => {
  if (!event.target.closest(".detail-back")) return;
  ($("#workout-rows tr.active") || $("#workout-table-wrap"))?.scrollIntoView({ behavior: motion(), block: "center" });
});

$("#detail-card").addEventListener("click", (event) => {
  if (event.target.closest("[data-zones-edit]")) loadZones(true);
  else if (event.target.closest("[data-zones-cancel]")) loadZones();
});

$("#detail-card").addEventListener("submit", async (event) => {
  if (event.target.id !== "max-hr-form") return;
  event.preventDefault();
  try {
    await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ max_hr: Number($("#max-hr").value) }) });
    toast(t("Maximum heart rate saved."));
    loadZones();
  } catch (error) { toast(error.message, true); }
});

function splitQuery(choice) {
  if (choice.startsWith("m:")) return { every_m: Number(choice.slice(2)) };
  if (choice.startsWith("s:")) return { every_s: Number(choice.slice(2)) };
  const match = /^custom:([\d.]+) (m|km|mi|min)$/.exec(choice);
  if (!match) return null;
  const amount = Number(match[1]);
  return { m: { every_m: amount }, km: { every_m: amount * 1000 }, mi: { every_m: amount * 1609.344 }, min: { every_s: amount * 60 } }[match[2]];
}

function splitLabel(choice) {
  const preset = SPLIT_CHOICES.find(([value]) => value === choice);
  if (preset) return t(preset[1]);
  const match = /^custom:([\d.]+) (\w+)$/.exec(choice);
  return match ? `${nf.format(Number(match[1]))} ${match[2]}` : "";
}

async function loadSplits() {
  const w = state.detail;
  const body = $("#split-body");
  if (!w || !body) return;
  const choice = splitChoice();
  const query = splitQuery(choice);
  if (!query) return;
  const sequence = state.detailSeq;
  const params = new URLSearchParams(Object.entries(query).map(([key, value]) => [key, String(value)]));
  try {
    const result = await (await api(`/api/workouts/${encodeURIComponent(w.id)}/splits?${params}`)).json();
    if (sequence !== state.detailSeq) return;
    $("#split-title").textContent = `${t("Splits every {length}", { length: splitLabel(choice) })} · ${result.rows.length}`;
    const notes = [result.estimated && t("Some values are estimated from the original laps."), result.missing_times && t("{n} splits have no time: not enough samples.", { n: result.missing_times })].filter(Boolean);
    body.innerHTML = lapRowsTable(result.fields, result.rows, "SPLIT", true) + `<p class="chart-note">${escape([t("Calculated from the recorded data; the saved splits and the export do not change."), ...notes].join(" "))}</p>`;
  } catch (error) {
    if (sequence === state.detailSeq) body.innerHTML = `<p class="chart-note">${escape(error.message)}</p>`;
  }
}

$("#detail-card").addEventListener("change", (event) => {
  if (event.target.id !== "split-choice") return;
  const value = event.target.value;
  if (value === "custom") { $("#split-custom").hidden = false; $("#split-amount").focus(); return; }
  localStorage.setItem("fit-studio-split", value);
  renderDetail();
});

$("#detail-card").addEventListener("submit", (event) => {
  if (event.target.id !== "split-custom") return;
  event.preventDefault();
  const amount = Number($("#split-amount").value);
  const unit = $("#split-unit").value;
  if (!(amount > 0)) { toast(t("Enter a length greater than zero."), true); return; }
  localStorage.setItem("fit-studio-split", `custom:${Number(amount.toFixed(3))} ${unit}`);
  renderDetail();
});

function parsePace(value) {
  if (typeof value !== "string" || !/^\d+:\d{2}$/.test(value)) return null;
  const [minutes, seconds] = value.split(":").map(Number);
  return seconds < 60 ? minutes * 60 + seconds : null;
}

function chartData() {
  const w = state.detail, metric = state.metric;
  const cycling = w.sport === "cycling", swim = w.sport === "swimming";
  const metricField = { fc: "fc", power: "power_w", pace: "speed_mps" }[metric];
  const units = metric === "fc" ? "bpm" : metric === "power" ? "W" : cycling ? "km/h" : swim ? "min/100m" : "min/km";
  const sample = w.samples;
  if (sample?.fields?.includes(metricField) && sample.fields.includes("t_s")) {
    const yi = sample.fields.indexOf(metricField), xi = sample.fields.indexOf("t_s");
    const spikes = metric === "fc" ? new Set(w.analysis?.hr_spike_times || []) : new Set();
    const points = sample.rows.map((row) => {
      let y = spikes.has(row[xi]) ? null : row[yi];
      if (metric === "pace") y = numeric(y) && y > 0 ? (cycling ? y * 3.6 : (swim ? 100 : 1000) / y) : null;
      return [numeric(row[xi]) ? row[xi] / 60 : null, y];
    }).filter(([x]) => numeric(x));
    if (points.some(([, y]) => numeric(y))) return { points, units, basis: spikes.size ? "Source samples · time in minutes · measurement spikes hidden" : "Source samples · time in minutes", xUnit: "min" };
  }
  const fields = swim ? w.swim_set_fields : w.lap_fields;
  const rows = swim ? w.swim_sets : w.laps;
  const field = metric === "fc" ? "fc_avg" : metric === "power" ? "power" : swim ? "pace_100m" : "pace";
  if (fields?.includes(field) && rows?.length) {
    const idx = fields.indexOf(field);
    const points = rows.map((row, i) => {
      let y = metric === "pace" ? parsePace(row[idx]) : row[idx];
      if (metric === "pace" && cycling) y = y > 0 ? 3600 / y : null;
      return [i + 1, y];
    });
    return { points, units, basis: "Lap averages from source · not instantaneous samples", xUnit: "lap" };
  }
  return { points: [], units, basis: "", xUnit: "" };
}

function renderChart() {
  const { points, units, basis, xUnit } = chartData();
  const valid = points.filter(([, y]) => numeric(y));
  $("#chart-note").textContent = t(basis);
  if (!valid.length) {
    $("#workout-chart").innerHTML = `<div class="chart-empty">No data series available.<br>This metric is not in the samples or laps.</div>`;
    return;
  }
  const width = 500, height = 195, left = 43, top = 19, right = 15, bottom = 30;
  const values = valid.map(([, y]) => y);
  let minY = values.reduce((a, b) => Math.min(a, b), Infinity), maxY = values.reduce((a, b) => Math.max(a, b), -Infinity);
  const observedMin = minY, observedMax = maxY;
  const padding = Math.max((maxY - minY) * .2, state.metric === "pace" ? 3 : 4);
  minY -= padding; maxY += padding;
  const minX = points[0][0], maxX = points.at(-1)[0] > minX ? points.at(-1)[0] : minX + 1;
  const x = (value) => left + (value - minX) / (maxX - minX) * (width - left - right);
  const y = (value) => height - bottom - (value - minY) / (maxY - minY) * (height - top - bottom);
  const tick = (value) => state.metric === "pace" && units !== "km/h" ? `${Math.floor(Math.round(value) / 60)}:${String(Math.round(value) % 60).padStart(2, "0")}` : integer.format(value);
  const grids = [0, .5, 1].map((t) => { const v = minY + t * (maxY - minY), sy = y(v); return `<line class="grid" x1="${left}" y1="${sy}" x2="${width - right}" y2="${sy}"/><text x="${left - 8}" y="${sy + 3}" text-anchor="end">${tick(v)}</text>`; }).join("");
  // Samples of one series can sit between rows of another (heart rate every 5 s, GPS every second):
  // join values of the same series unless more than 30 s apart. Laps are always joined.
  const maxGap = xUnit === "min" ? 0.5 : Infinity;
  const segments = []; let current = [];
  for (const point of valid) { if (current.length && point[0] - current.at(-1)[0] > maxGap) { segments.push(current); current = []; } current.push(point); }
  if (current.length) segments.push(current);
  const lines = segments.map((segment) => {
    const stride = Math.max(1, Math.ceil(segment.length / 300));
    const reduced = segment.filter((_, index) => index % stride === 0 || index === segment.length - 1);
    const coords = reduced.map(([a, b]) => `${x(a).toFixed(2)},${y(b).toFixed(2)}`).join(" ");
    if (reduced.length === 1) return `<circle cx="${x(reduced[0][0])}" cy="${y(reduced[0][1])}" r="3" fill="#88a667" stroke="none"/>`;
    return `<polygon class="area" points="${x(reduced[0][0])},${height - bottom} ${coords} ${x(reduced.at(-1)[0])},${height - bottom}"/><polyline class="curve" points="${coords}"/>`;
  }).join("");
  // First and last labels anchored inward so they stay inside the chart.
  const xLabels = [[minX, "start"], [(minX + maxX) / 2, "middle"], [maxX, "end"]].map(([v, anchor]) => `<text x="${x(v)}" y="${height - 8}" text-anchor="${anchor}">${nf.format(v)} ${xUnit}</text>`).join("");
  $("#workout-chart").innerHTML = `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(units)}: from ${escape(tick(observedMin))} to ${escape(tick(observedMax))}. ${escape(basis)}"><title>${escape(units)} · ${valid.length} values available</title>${grids}${lines}${xLabels}</svg>`;
}

async function importFiles(allFiles) {
  if (state.importing) { toast("Please wait for the current import to finish."); return; }
  const files = [...allFiles].filter((file) => /\.(fit|gpx|tcx|zip|json|jsonl|ndjson)(\.gz)?$/i.test(file.name) && !/\.zip\.gz$/i.test(file.name));
  const skipped = allFiles.length - files.length;
  if (!files.length) { toast("No FIT, GPX, TCX, ZIP or JSON files in the selection.", true); return; }
  state.importing = true;
  setImportBusy(true);
  let added = [], duplicates = 0, healthDays = 0; const errors = [], records = [];
  try {
    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      $("#import-progress-text").textContent = t("Importing {i} of {n} · {file}", { i: i + 1, n: files.length, file: file.name });
      try {
        const archive = /\.zip$/i.test(file.name);
        if (file.size > (archive ? 8192 : 32) * 1024 * 1024) throw new Error(archive ? t("The archive is larger than 8 GB.") : t("Exceeds the 32 MB per-file limit."));
        if (archive) $("#import-progress-text").textContent = t("Reading the archive {file}… large exports take a few minutes.", { file: file.name });
        const response = await api(`/api/import?filename=${encodeURIComponent(file.name)}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
        const result = await response.json();
        added.push(...result.added); duplicates += result.duplicates; healthDays += result.health_days || 0;
        records.push(...(result.records || []));
        for (const problem of result.errors || []) errors.push({ file: `${file.name} › ${problem.file}`, message: t(problem.message) });
      } catch (error) { errors.push({ file: file.name, message: error.message }); }
    }
    await refresh(added);
    const plural = (n, one, many) => t(n === 1 ? one : many, { n });
    const message = [plural(added.length, "1 workout imported", "{n} workouts imported"), duplicates && plural(duplicates, "1 duplicate skipped", "{n} duplicates skipped"),
      healthDays && plural(healthDays, "sleep and recovery for 1 day", "sleep and recovery for {n} days"),
      skipped && plural(skipped, "1 unsupported file ignored", "{n} unsupported files ignored"), errors.length && plural(errors.length, "1 file not imported", "{n} files not imported")].filter(Boolean).join(" · ");
    $("#import-report").innerHTML = `<div class="report-line"><span>${escape(message)}</span><button class="dismiss-report" aria-label="Close import summary">${icon("close")}</button></div>${recordsReport(records)}${errors.length ? `<details open><summary>Check the files that were not imported</summary><ul>${errors.map((error) => `<li><strong>${escape(error.file)}</strong>: ${escape(error.message)}</li>`).join("")}</ul></details>` : ""}`;
    $("#import-report").hidden = false;
  } catch (error) { toast(error.message, true); }
  finally { state.importing = false; setImportBusy(false); $("#file-input").value = ""; $("#folder-input").value = ""; }
}

// New personal bests found by an import (records.new_records), shown with the import summary.
function recordText(record) {
  const value = record.unit === "s" ? clockText(record.value) : `${integer.format(record.value)} W`;
  return t("New best: {label} {value}", { label: t(record.label), value });
}
function clockText(seconds) {
  const total = Math.round(seconds), h = Math.floor(total / 3600), m = Math.floor(total % 3600 / 60), s = total % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
function recordsReport(records) {
  if (!records.length) return "";
  return `<ul class="records-report">${records.slice(0, 8).map((r) => `<li><button class="link-button" data-open-record="${escape(r.workout_id)}">${icon("trend")}${escape(recordText(r))}</button></li>`).join("")}</ul>`;
}

function setImportBusy(busy) {
  $("#import-progress").hidden = !busy;
  for (const selector of ["#import-button", "#folder-button", "#demo-button", "#empty-demo"]) $(selector).disabled = busy;
}

async function loadDemo() {
  if (state.importing) return;
  setImportBusy(true);
  state.importing = true;
  $("#import-progress-text").textContent = "Preparing example data…";
  try {
    const result = await (await api("/api/demo", { method: "POST" })).json();
    await refresh(result.added);
    toast(result.added.length ? t("{n} synthetic sessions added. No personal data.", { n: result.added.length }) : "The example sessions are already in your library.");
  } catch (error) { toast(error.message, true); }
  finally { state.importing = false; setImportBusy(false); }
}

function showView(view) {
  state.view = view;
  for (const name of ["library", "plan", "diary", "progress", "export", "settings", "tour"]) {
    $(`#${name}-view`).hidden = view !== name;
    $(`#nav-${name}`).classList.toggle("active", view === name);
    if (view === name) $(`#nav-${name}`).setAttribute("aria-current", "page"); else $(`#nav-${name}`).removeAttribute("aria-current");
  }
  $("#breadcrumb-page").textContent = t({ library: "Library", plan: "Plan", diary: "Diary", progress: "Progress", export: "Export", settings: "Settings", tour: "Guided tour" }[view]);
  if (view === "export") schedulePreview();
  if (view === "plan") window.loadPlan?.();
  if (view === "diary") window.loadDiary?.();
  if (view === "progress") window.loadProgress?.();
  if (view === "settings") window.loadSettings?.();
  if (view === "tour") window.loadTour?.();
  history.replaceState(null, "", view === "library" ? location.pathname : `#${view}`);
  window.scrollTo({ top: 0, behavior: "instant" });
}

function exportOptions() {
  return { ids: state.workouts.filter((w) => state.selected.has(w.id)).map((w) => w.id), profile: $('input[name="profile"]:checked').value,
    format: $('input[name="format"]:checked').value, include_gps: $("#include-gps").checked, include_identifiers: $("#include-identifiers").checked };
}

function schedulePreview() {
  clearTimeout(previewTimer);
  ++state.previewSeq;
  $("#download-button").disabled = true;
  previewTimer = setTimeout(updatePreview, 120);
}

async function updatePreview() {
  const sequence = ++state.previewSeq;
  const options = exportOptions();
  const selected = state.workouts.filter((w) => state.selected.has(w.id));
  $("#export-summary").textContent = selected.length ? t("{n} sessions · {distance} recorded", { n: selected.length, distance: distance(selected.filter((w) => numeric(w.session.dist_m)).reduce((sum, w) => sum + w.session.dist_m, 0)) }) + (selected.some(isDemo) ? t(" · includes synthetic examples") : "") : t("Select workouts in the library.");
  $("#export-count").textContent = t(selected.length === 1 ? "1 workout" : "{n} workouts", { n: selected.length });
  const sports = [...new Set(selected.map((w) => w.sport))];
  $("#export-sport-summary").innerHTML = sports.map((sport) => `<span class="sport-chip">${icon(iconName(sport))}${escape(sportName(sport))} · ${selected.filter((w) => w.sport === sport).length}</span>`).join("");
  $("#export-filename").textContent = `fit-studio-${options.profile}.${options.format}`;
  $("#preview-truncated").hidden = true;
  if (!selected.length) {
    $("#json-preview").textContent = t("Select at least one session in the library.");
    $("#preview-status").textContent = t("No sessions selected");
    $("#export-size").textContent = "—";
    return;
  }
  $("#preview-status").textContent = t("Preparing preview…");
  try {
    const result = await (await api("/api/export/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options) })).json();
    if (sequence !== state.previewSeq) return;
    $("#json-preview").textContent = result.preview;
    $("#export-size").textContent = size(result.bytes);
    $("#preview-status").textContent = t("{n} sessions · {profile} · UTF-8", { n: result.count, profile: t(options.profile === "compact" ? "compact summary" : "detailed data") });
    $("#preview-truncated").hidden = !result.truncated;
    $("#download-button").disabled = false;
  } catch (error) { if (sequence === state.previewSeq) { $("#preview-status").textContent = error.message; $("#json-preview").textContent = t("Preview unavailable. Try again or check the selection."); toast(error.message, true); } }
}

async function downloadExport() {
  $("#download-button").disabled = true;
  try {
    const options = exportOptions();
    const response = await api("/api/export", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options) });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url; link.download = `fit-studio-${options.profile}.${options.format}`;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    toast("Export ready. The download has started.");
  } catch (error) { toast(error.message, true); }
  finally { $("#download-button").disabled = state.selected.size === 0; }
}

async function readEntry(entry) {
  if (entry.isFile) return [await new Promise((resolve, reject) => entry.file(resolve, reject))];
  if (!entry.isDirectory) return [];
  const reader = entry.createReader(), files = [];
  while (true) {
    const entries = await new Promise((resolve, reject) => reader.readEntries(resolve, reject));
    if (!entries.length) break;
    for (const child of entries) files.push(...await readEntry(child));
  }
  return files;
}

$("#import-button").addEventListener("click", () => $("#file-input").click());
$("#folder-button").addEventListener("click", () => $("#folder-input").click());
$("#file-input").addEventListener("change", (event) => importFiles([...event.target.files]));
$("#folder-input").addEventListener("change", (event) => importFiles([...event.target.files]));
$("#demo-button").addEventListener("click", loadDemo);
$("#empty-demo").addEventListener("click", loadDemo);
$("#nav-library").addEventListener("click", () => showView("library"));
$("#nav-export").addEventListener("click", () => showView("export"));
$("#back-library").addEventListener("click", () => showView("library"));
$("#change-selection").addEventListener("click", () => showView("library"));
$("#export-selection").addEventListener("click", () => showView("export"));
$("#download-button").addEventListener("click", downloadExport);
for (const selector of ["#search-input", "#sport-filter", "#date-from", "#date-to", "#km-min", "#km-max", "#feel-only"]) $(selector).addEventListener("input", () => { state.limit = 50; renderLibrary(); });
$("#date-toggle").addEventListener("click", () => { const hidden = !$("#date-filters").hidden; $("#date-filters").hidden = hidden; $("#date-toggle").setAttribute("aria-expanded", String(!hidden)); });
$("#clear-filters").addEventListener("click", () => { for (const s of ["#search-input", "#sport-filter", "#date-from", "#date-to", "#km-min", "#km-max"]) $(s).value = ""; $("#feel-only").checked = false; renderLibrary(); });
$("#load-more").addEventListener("click", () => { state.limit += 50; renderLibrary(); });
$("#select-all").addEventListener("change", (event) => { for (const w of filteredWorkouts()) { if (event.target.checked) state.selected.add(w.id); else state.selected.delete(w.id); } renderLibrary(); });
$("#workout-rows").addEventListener("click", (event) => { const button = event.target.closest("[data-open]"); if (button) openWorkout(button.dataset.open); });
$("#workout-rows").addEventListener("change", (event) => { if (!event.target.dataset.select) return; const id = event.target.dataset.select; if (event.target.checked) state.selected.add(id); else state.selected.delete(id); renderLibrary(); });
$("#overview-charts").addEventListener("click", (event) => {
  const session = event.target.closest("[data-chart-open]");
  if (session) { openWorkout(session.dataset.chartOpen); return; }
  const sport = event.target.closest("[data-chart-sport]");
  if (sport) {
    $("#sport-filter").value = $("#sport-filter").value === sport.dataset.chartSport ? "" : sport.dataset.chartSport;
    state.limit = 50;
    renderLibrary();
  }
});
$("#overview-charts").addEventListener("keydown", (event) => {
  const session = event.target.closest("[data-chart-open]");
  if (session && ["Enter", " "].includes(event.key)) { event.preventDefault(); openWorkout(session.dataset.chartOpen); }
});
$("#detail-card").addEventListener("click", async (event) => {
  const metric = event.target.closest("[data-metric]");
  if (metric) { state.metric = metric.dataset.metric; renderDetail(); return; }
  const twin = event.target.closest("[data-open-duplicate]");
  if (twin) { openWorkout(twin.dataset.openDuplicate); return; }
  const leaveOut = event.target.closest("[data-exclude-duplicate]"), countAgain = event.target.closest("[data-count-again]");
  if (leaveOut || countAgain) {
    try {
      const id = state.activeId;
      if (leaveOut) await api(`/api/workouts/${encodeURIComponent(id)}/duplicate`, jsonOptions({ other_id: leaveOut.dataset.excludeDuplicate }));
      else await api(`/api/workouts/${encodeURIComponent(id)}/count-again`, { method: "POST" });
      await refresh();
      await openWorkout(id);
      toast(leaveOut ? "Saved: this recording is no longer counted." : "Saved: counted again.");
    } catch (error) { toast(error.message, true); }
    return;
  }
  const notTwin = event.target.closest("[data-not-duplicate]");
  if (notTwin) {
    try {
      const id = state.activeId;
      await api(`/api/workouts/${encodeURIComponent(id)}/not-duplicate`, jsonOptions({ other_id: notTwin.dataset.notDuplicate }));
      await refresh();
      await openWorkout(id);
      toast("Saved: not a duplicate.");
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (event.target.closest("#remove-workout")) {
    try {
      const id = state.activeId;
      await api(`/api/workouts/${encodeURIComponent(id)}`, { method: "DELETE" });
      state.activeId = null; state.detail = null;
      await refresh();
      if (!state.workouts.length) $("#detail-card").innerHTML = '<div class="detail-placeholder"><h3>Workout removed.</h3><p>You can import more files. Your original files are unchanged.</p></div>';
      toast("Workout removed from your local library.");
    } catch (error) { toast(error.message, true); }
  }
});
$("#import-report").addEventListener("click", (event) => { if (event.target.closest(".dismiss-report")) $("#import-report").hidden = true; });
$("#export-view").addEventListener("change", schedulePreview);
for (const type of ["dragenter", "dragover"]) $("#drop-zone").addEventListener(type, (event) => { event.preventDefault(); $("#drop-zone").classList.add("drag-over"); });
$("#drop-zone").addEventListener("dragleave", (event) => { if (!$("#drop-zone").contains(event.relatedTarget)) $("#drop-zone").classList.remove("drag-over"); });
$("#drop-zone").addEventListener("drop", async (event) => {
  event.preventDefault(); $("#drop-zone").classList.remove("drag-over");
  try {
    // Entries must be captured before yielding; the browser clears the drag store.
    const entries = [...event.dataTransfer.items].map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
    const fallback = [...event.dataTransfer.files];
    const files = entries.length ? (await Promise.all(entries.map(readEntry))).flat() : fallback;
    await importFiles(files);
  } catch (error) { toast(t("Could not read folder: {message}", { message: error.message }), true); }
});
// Prevent a file dropped outside the import target from navigating away.
window.addEventListener("dragover", (event) => { if ([...event.dataTransfer.types].includes("Files")) event.preventDefault(); });
window.addEventListener("drop", (event) => event.preventDefault());
window.addEventListener("hashchange", () => {
  const linked = location.hash.slice(1) || "library";
  if (["library", "plan", "diary", "progress", "export", "settings", "tour"].includes(linked) && linked !== state.view) showView(linked);
});

// -- Context pack --------------------------------------------------------------

const packUrl = (format, download = false) => `/api/context-pack?${new URLSearchParams({ format, weeks: $("#pack-weeks").value, lang: window.FIT_LANG || "en", ...(download ? { download: "1" } : {}) })}`;
$("#pack-copy").addEventListener("click", async () => {
  let text;
  try { text = await (await api(packUrl("md"))).text(); }
  catch (error) { toast(error.message, true); return; }
  const box = $("#pack-text");
  try {
    await navigator.clipboard.writeText(text);
    box.hidden = true;
    toast(t("Context pack copied: {n} characters. Paste it into your AI chat.", { n: integer.format(text.length) }));
  } catch (_) {
    // No clipboard access (for example an unfocused window): show the text, selected, to copy by hand.
    box.value = text;
    box.hidden = false;
    box.focus();
    box.select();
    toast(t("Select the text and copy it manually."), true);
  }
});
for (const [id, format] of [["#pack-md", "md"], ["#pack-json", "json"]]) {
  $(id).addEventListener("click", () => { const link = document.createElement("a"); link.href = packUrl(format, true); link.download = ""; document.body.append(link); link.click(); link.remove(); });
}

// -- Backup, restore and the watched folder -----------------------------------

$("#restore-button").addEventListener("click", () => $("#restore-input").click());
$("#restore-input").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  if (!confirm(t("Replace your library with “{file}”? The current library is saved first in the backups folder.", { file: file.name }))) return;
  try {
    const result = await (await api("/api/restore", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file })).json();
    state.selected = new Set();
    await refresh();
    toast(t("Backup restored: {n} workouts. The previous library was saved.", { n: result.workouts }));
  } catch (error) { toast(error.message, true); }
});

let knownCount = null;
let seenRecords = null;
async function pollStatus() {
  try {
    const status = await (await api("/api/status")).json();
    $("#app-version").textContent = `FIT Studio · v${status.version}${status.sandbox ? ` · ${t("sandbox")}` : ""}`;
    $("#nav-tour").hidden = !status.sandbox;
    if (status.sandbox && state.view === "tour") window.loadTour?.(true);
    const watch = status.watch;
    if (watch) {
      const name = watch.folder.split(/[\\/]/).filter(Boolean).pop();
      const last = watch.busy ? t("Reading {file}…", { file: watch.busy }) : watch.last_import ? t("Last: {file}", { file: watch.last_import.file }) : t("Waiting for new files.");
      const problem = watch.errors[0] ? t(" · {n} not imported", { n: watch.errors.length }) : "";
      $("#sidebar-note").innerHTML = `<span class="note-dot live"></span><strong>${escape(t("Watching “{name}”", { name }))}</strong><p title="${escape(watch.folder)}">${escape(t("{n} imported automatically. ", { n: watch.imported }))}${escape(last)}${escape(problem)}</p><button class="link-button" data-goto-settings>${escape(t("Folder settings"))}</button>`;
      // Personal bests from files that arrived in the folder: tell once.
      const keys = (watch.records || []).map((r) => `${r.workout_id}:${r.kind}:${r.key}`);
      if (seenRecords && keys.some((key) => !seenRecords.has(key))) {
        const fresh = watch.records.find((r) => !seenRecords.has(`${r.workout_id}:${r.kind}:${r.key}`));
        toast(recordText(fresh));
      }
      seenRecords = new Set(keys);
    } else {
      $("#sidebar-note").innerHTML = `<span class="note-dot"></span><strong>${escape(t("Saved locally"))}</strong><p>${escape(t("Your library is stored on this computer and kept between restarts."))}</p><button class="link-button" data-goto-settings>${escape(t("Watch a folder"))}</button>`;
    }
    if (knownCount !== null && status.library.workouts !== knownCount && !state.importing) await refresh();
    knownCount = status.library.workouts;
  } catch (_) { /* Reported by the library view. */ }
  clearTimeout(pollStatus.timer);
  pollStatus.timer = setTimeout(pollStatus, 8000);
}
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-goto-settings]")) showView("settings");
  const record = event.target.closest("[data-open-record]");
  if (record && event.target.closest("#import-report")) { showView("library"); openWorkout(record.dataset.openRecord); }
});

refresh().then(() => {
  // Reopening the page restores the library stored locally on this computer.
  if (!state.selected.size) state.selected = new Set(state.workouts.map((w) => w.id));
  renderLibrary();
  // Links such as http://127.0.0.1:8765/#plan open a page directly.
  const linked = location.hash.slice(1);
  if (["plan", "diary", "progress", "export", "settings", "tour"].includes(linked)) showView(linked);
  pollStatus();
}).catch(() => toast("Local server not reachable. Start FIT Studio and reload the page.", true));
