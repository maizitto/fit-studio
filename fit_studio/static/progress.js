"use strict";

// Progress: personal bests and aerobic efficiency (records.py). Uses helpers from app.js.

const progressState = { months: localStorage.getItem("fit-studio-records-range") ?? "12", seq: 0,
  basis: localStorage.getItem("fit-studio-load-basis") || "effort", mapSport: localStorage.getItem("fit-studio-map-sport") ?? "running", mapArea: 0, map: null };

const clock = (seconds) => {
  const total = Math.round(seconds), h = Math.floor(total / 3600), m = Math.floor(total % 3600 / 60), s = total % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
};
const shortDay = (iso) => new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "2-digit" }).format(new Date(`${iso}T12:00:00`));

function effortCell(effort, main, extra) {
  if (!effort) return `<td class="record-empty">—</td>`;
  return `<td><button class="record-effort" data-open-record="${escape(effort.workout_id)}" title="${escape(t("Open the workout"))}"><strong>${escape(main)}</strong><small>${escape(extra)} · ${escape(shortDay(effort.date))}</small></button></td>`;
}

function recordsTable(rows, firstLabel, cell) {
  const usable = rows.filter((row) => row.efforts.length);
  if (!usable.length) return "";
  return `<div class="table-wrap"><table class="records-table"><thead><tr><th>${escape(t(firstLabel))}</th><th>${escape(t("Best"))}</th><th>2</th><th>3</th></tr></thead><tbody>${usable.map((row) =>
    `<tr><th scope="row">${escape(t(row.label))}</th>${[0, 1, 2].map((i) => cell(row.efforts[i])).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function renderRecords(result) {
  const running = recordsTable(result.running, "Distance", (e) => e ? effortCell(e, clock(e.seconds), `${clock(e.pace_s_km)} /km`) : effortCell(null));
  $("#records-panel").innerHTML = `<div class="section-row"><h2>${escape(t("Running bests"))}</h2><span class="legend">${escape(t("{n} runs and rides checked", { n: result.workouts_checked }))}</span></div>
    ${running || `<p class="muted-line">${escape(t("No run with distance samples in this period."))}</p>`}
    <p class="option-note">${escape(t("The fastest stretch of each distance inside any run, in elapsed time, so pauses count. Results faster than the world record are left out as GPS errors."))}</p>`;
  const power = recordsTable(result.cycling_power, "Duration", (e) => e ? effortCell(e, `${integer.format(e.watts)} W`, sportName(e.sport)) : effortCell(null));
  $("#power-panel").hidden = !power;
  $("#power-panel").innerHTML = power ? `<div class="section-row"><h2>${escape(t("Cycling power"))}</h2></div>${power}
    <p class="option-note">${escape(t("Highest average power over each duration. Gaps of more than 30 seconds between samples count as zero."))}</p>` : "";
}

function renderEfficiency(result) {
  const points = result.points;
  const head = `<div class="section-row"><h2>${escape(t("Aerobic efficiency"))}</h2>${result.change ? `<span class="trend-pill ${result.change.pct >= 0 ? "up" : "down"}">${escape(t("Last 5 runs {sign}{pct}% vs the 5 before", { sign: result.change.pct > 0 ? "+" : "", pct: nf.format(result.change.pct) }))}</span>` : ""}</div>`;
  const note = `<p class="option-note">${escape(t(result.rule))}${escape(t(" Assistants read it with get_efficiency_trend."))}</p>`;
  if (points.length < 2) {
    $("#efficiency-panel").innerHTML = `${head}<p class="muted-line">${escape(t("At least two steady runs are needed in the last {n} months.", { n: Math.round((Date.now() - new Date(result.since)) / 2.63e9) }))}</p>${note}`;
    return;
  }
  const width = 1000, height = 250, left = 52, right = 16, top = 14, bottom = 216;
  // From two weeks before the first run shown (not the start of the period), so a short history is not squeezed.
  const start = Math.max(new Date(`${result.since}T12:00:00`).getTime(), new Date(`${points[0].date}T12:00:00`).getTime() - 14 * 864e5);
  const end = Date.now();
  const values = points.map((p) => p.ef);
  const low = Math.min(...values) * .97, high = Math.max(...values) * 1.03;
  const x = (iso) => left + (new Date(`${iso}T12:00:00`).getTime() - start) / Math.max(1, end - start) * (width - left - right);
  const y = (value) => bottom - (value - low) / Math.max(1e-6, high - low) * (bottom - top);
  const grid = [0, .5, 1].map((f) => { const v = low + (high - low) * f; return `<line class="overview-grid" x1="${left}" x2="${width - right}" y1="${y(v)}" y2="${y(v)}"/><text class="overview-axis" x="${left - 6}" y="${y(v) + 3}" text-anchor="end">${v.toFixed(2)}</text>`; }).join("");
  const months = [];
  for (let d = new Date(start); d.getTime() <= end; d.setMonth(d.getMonth() + 1, 1)) months.push(new Date(d.getFullYear(), d.getMonth(), 1));
  if (months.length < 3) {  // under three months: weekly ticks instead
    months.length = 0;
    for (let d = new Date(start); d.getTime() <= end; d.setDate(d.getDate() + 7)) months.push(new Date(d));
  }
  const step = Math.ceil(months.length / 8);
  const ticks = months.filter((m, i) => i % step === 0 && m.getTime() >= start).map((m) => {
    const iso = `${m.getFullYear()}-${String(m.getMonth() + 1).padStart(2, "0")}-${String(m.getDate()).padStart(2, "0")}`;
    const label = months.length && (months[1]?.getTime() - months[0]?.getTime()) < 20 * 864e5
      ? new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short" }).format(m) : new Intl.DateTimeFormat(LOCALE, { month: "short" }).format(m);
    return `<text class="overview-axis" x="${x(iso)}" y="${bottom + 22}" text-anchor="middle">${escape(label)}</text>`;
  }).join("");
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)} ${y(p.rolling_median).toFixed(1)}`).join(" ");
  const dots = points.map((p) => {
    const label = t("{date}: {ef} m/min per bpm · {pace} /km at {hr} bpm, {min} min", { date: shortDay(p.date), ef: p.ef.toFixed(2), pace: clock(p.pace_s_km), hr: p.fc_avg, min: p.minutes });
    return `<circle class="ef-dot" cx="${x(p.date).toFixed(1)}" cy="${y(p.ef).toFixed(1)}" r="6" data-open-record="${escape(p.workout_id)}" tabindex="0" role="button" aria-label="${escape(label)}"><title>${escape(label)}</title></circle>`;
  }).join("");
  $("#efficiency-panel").innerHTML = `${head}<span class="legend"><span class="legend-dot"></span>${escape(t("One run"))} <span class="legend-line"></span>${escape(t("Median of 5"))}</span>
    <svg class="weekly-svg efficiency-svg" viewBox="0 0 ${width} ${height}" role="group" aria-label="${escape(t("Efficiency per run over time"))}">${grid}${ticks}<path class="ef-line" d="${line}"/>${dots}</svg>${note}`;
}

// -- Training load: fitness, fatigue, form (load.py) ------------------------------

function renderLoad(result) {
  const switcher = `<div class="range-switch" role="group" aria-label="${escape(t("Load basis"))}">${[["effort", "Effort × minutes"], ["hr", "Heart-rate zones"]].map(([value, label]) =>
    `<button class="chip-button" data-basis="${value}" aria-pressed="${value === result.basis}">${escape(t(label))}</button>`).join("")}</div>`;
  const head = (pills) => `<div class="section-row"><h2>${escape(t("Training load"))}</h2>${switcher}</div>${pills}`;
  const note = `<p class="option-note">${escape(t(result.rule))}${escape(t(" Assistants read it with get_training_load."))}</p>`;
  if (result.problem === "no_max_hr") {
    $("#load-panel").innerHTML = `${head("")}<p class="muted-line">${escape(t("Set your maximum heart rate in Settings to use heart-rate zones."))} <button class="link-button" data-goto-settings>${escape(t("Open Settings"))}</button></p>${note}`;
    return;
  }
  if (!result.coverage.with_load) {
    $("#load-panel").innerHTML = `${head("")}<p class="muted-line">${escape(t(result.basis === "effort" ? "No rated workouts in this period: rate effort in a workout's detail, or switch to heart-rate zones." : "No workouts with heart-rate samples in this period."))}</p>${note}`;
    return;
  }
  const c = result.current;
  const pills = `<div class="load-pills"><span><small>${escape(t("Fitness"))}</small><strong>${integer.format(c.fitness)}</strong></span><span><small>${escape(t("Fatigue"))}</small><strong>${integer.format(c.fatigue)}</strong></span><span class="${c.form < -10 ? "low" : c.form > 5 ? "high" : ""}"><small>${escape(t("Form"))}</small><strong>${c.form > 0 ? "+" : ""}${integer.format(c.form)}</strong></span><span><small>${escape(t("Workouts with a load"))}</small><strong>${result.coverage.with_load}/${result.coverage.workouts}</strong></span></div>`;
  const days = result.days;
  const width = 1000, height = 240, left = 44, right = 12, top = 12, bottom = 206;
  const high = Math.max(10, ...days.map((d) => Math.max(d.load, d.fitness, d.fatigue))) * 1.08;
  const x = (i) => left + i / Math.max(1, days.length - 1) * (width - left - right);
  const y = (v) => bottom - v / high * (bottom - top);
  const barWidth = Math.max(1, (width - left - right) / days.length - 1);
  const bars = days.map((d, i) => d.load ? `<rect class="load-bar" x="${(x(i) - barWidth / 2).toFixed(1)}" y="${y(d.load).toFixed(1)}" width="${barWidth.toFixed(1)}" height="${(bottom - y(d.load)).toFixed(1)}"><title>${escape(`${shortDay(d.date)}: ${integer.format(d.load)}`)}</title></rect>` : "").join("");
  const path = (key) => days.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(d[key]).toFixed(1)}`).join(" ");
  const grid = [0, .5, 1].map((f) => `<line class="overview-grid" x1="${left}" x2="${width - right}" y1="${y(high * f)}" y2="${y(high * f)}"/><text class="overview-axis" x="${left - 6}" y="${y(high * f) + 3}" text-anchor="end">${integer.format(high * f)}</text>`).join("");
  const step = Math.ceil(days.length / 8);
  const ticks = days.map((d, i) => i % step === 0 ? `<text class="overview-axis" x="${x(i)}" y="${bottom + 22}" text-anchor="middle">${escape(shortDay(d.date))}</text>` : "").join("");
  const rises = result.weeks.filter((w) => w.sharp_rise);
  const weekRows = result.weeks.slice(-8).map((w) => `<tr class="${w.sharp_rise ? "rise" : ""}"><td>${escape(shortDay(w.week_start))}${w.in_progress ? ` <small>${escape(t("in progress"))}</small>` : ""}</td><td>${integer.format(w.load)}</td><td>${w.previous_4_weeks_avg == null ? "—" : integer.format(w.previous_4_weeks_avg)}</td><td>${w.change_pct == null ? "—" : `${w.change_pct > 0 ? "+" : ""}${w.change_pct}%`}${w.sharp_rise ? ` <span class="status-pill">${escape(t("sharp rise"))}</span>` : ""}</td></tr>`).join("");
  $("#load-panel").innerHTML = `${head(pills)}<span class="legend"><span class="legend-bar"></span>${escape(t("Daily load"))} <span class="legend-line"></span>${escape(t("Fitness (42 days)"))} <span class="legend-line dashed"></span>${escape(t("Fatigue (7 days)"))}</span>
    <svg class="weekly-svg load-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(t("Fitness {f}, fatigue {g}, form {h}.", { f: integer.format(c.fitness), g: integer.format(c.fatigue), h: integer.format(c.form) }))}">${grid}${ticks}${bars}<path class="fitness-line" d="${path("fitness")}"/><path class="fatigue-line" d="${path("fatigue")}"/></svg>
    ${rises.length ? `<p class="load-warning">${icon("alert")}${escape(t(rises.length === 1 ? "1 week rose more than 30% above the 4 weeks before." : "{n} weeks rose more than 30% above the 4 weeks before.", { n: rises.length }))}</p>` : ""}
    <div class="table-wrap"><table class="change-table load-table"><thead><tr><th>${escape(t("Week from"))}</th><th>${escape(t("Load"))}</th><th>${escape(t("Avg of 4 weeks before"))}</th><th>${escape(t("Change"))}</th></tr></thead><tbody>${weekRows}</tbody></table></div>${note}`;
}

// Sleep, resting heart rate and HRV from an Apple Health export (recovery.py).
function renderRecovery(result) {
  const head = `<div class="section-row"><h2>${escape(t("Sleep and recovery"))}</h2></div>`;
  const note = `<p class="option-note">${escape(t(result.rule))}${escape(t(" Assistants read it with get_recovery."))}</p>`;
  if (!result.latest_day) {
    $("#recovery-panel").innerHTML = `${head}<p class="muted-line">${escape(t(result.note))}</p>`;
    return;
  }
  const hours = (minutes) => numeric(minutes) ? `${(minutes / 60).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} h` : "—";
  const value = (v, unit) => numeric(v) ? `${v.toLocaleString(LOCALE, { maximumFractionDigits: 1 })} ${unit}` : "—";
  const last = result.last_7_days, before = result.previous_28_days;
  const pill = (label, now, then) => `<span><small>${escape(label)}</small><strong>${escape(now)}</strong><small>${escape(t("28 days before: {v}", { v: then }))}</small></span>`;
  const pills = `<div class="load-pills recovery-pills">${pill(t("Sleep, last 7 days"), hours(last.sleep_min), hours(before.sleep_min))}${pill(t("Resting HR"), value(last.resting_hr, "bpm"), value(before.resting_hr, "bpm"))}${pill(t("HRV (SDNN)"), value(last.hrv_sdnn_ms, "ms"), value(before.hrv_sdnn_ms, "ms"))}</div>`;
  const rows = result.weeks.filter((w) => w.days_with_data).slice(-8).map((w) => `<tr><td>${escape(shortDay(w.week_start))}</td><td>${w.days_with_data}</td><td>${hours(w.sleep_min)}</td><td>${value(w.resting_hr, "bpm")}</td><td>${value(w.hrv_sdnn_ms, "ms")}</td></tr>`).join("");
  const stale = `<p class="option-note">${escape(t("Latest day with values: {day}. Import a newer Apple Health export to update.", { day: shortDay(result.latest_day) }))}</p>`;
  $("#recovery-panel").innerHTML = `${head}${pills}${rows ? `<div class="table-wrap"><table class="change-table load-table"><thead><tr><th>${escape(t("Week from"))}</th><th>${escape(t("Days"))}</th><th>${escape(t("Sleep"))}</th><th>${escape(t("Resting HR"))}</th><th>HRV</th></tr></thead><tbody>${rows}</tbody></table></div>` : ""}${stale}${note}`;
}

// -- All routes of one area (heatmap.py), drawn by routemap.js ------------------

function renderHeatmap(result) {
  progressState.map = result;
  const sports = [["running", "Running"], ["cycling", "Cycling"], ["walking", "Walking"], ["", "All sports"]];
  const sportPick = `<div class="range-switch" role="group" aria-label="${escape(t("Sport"))}">${sports.map(([v, l]) => `<button type="button" class="chip-button" data-map-sport="${v}" aria-pressed="${v === progressState.mapSport}">${escape(t(l))}</button>`).join("")}</div>`;
  // Areas as chips: the most used first, each with its number of routes.
  const areaPick = result.areas.length > 1 ? `<div class="area-chips" role="group" aria-label="${escape(t("Area"))}">${result.areas.slice(0, 20).map((a) => {
    const full = t(a.workouts === 1 ? "Area {i}: 1 route, last {date}" : "Area {i}: {n} routes, last {date}", { i: a.index + 1, n: a.workouts, date: shortDay(a.last) });
    return `<button type="button" class="chip-button" data-map-area="${a.index}" aria-pressed="${a.index === result.area}" title="${escape(full)}" aria-label="${escape(full)}">${escape(t("Area {i}", { i: a.index + 1 }))} <small>${integer.format(a.workouts)}</small></button>`;
  }).join("")}</div>` : "";
  const body = result.tracks.length
    ? `<div id="routes-map" class="routes-map" role="img" aria-label="${escape(t("{n} routes drawn on top of each other", { n: result.tracks.length }))}"></div>`
    : `<p class="muted-line">${escape(t("No workouts with GPS in this period."))}</p>`;
  $("#heatmap-panel").innerHTML = `<div class="section-row"><h2>${icon("map")}${escape(t("Your routes"))}</h2>${sportPick}</div>${areaPick}${body}
    ${result.tracks.length ? `<div class="map-footer"><label class="check-filter"><input type="checkbox" data-map-tiles ${result.tiles ? "checked" : ""}>${escape(t("Base map"))}</label>
    <span class="option-note">${escape(t(result.tiles ? "Map tiles come from the OpenStreetMap servers: they see your IP address and the areas on screen, not your routes." : "Off: nothing is loaded from the internet."))}</span></div>` : ""}
    <p class="option-note">${escape(t(result.rule))}${escape(t(" Darker lines are routes you ran more often. Never sent to assistants."))}</p>`;
  const root = $("#routes-map");
  progressState.routeMap = root ? new window.RouteMap(root, result.tracks, Boolean(result.tiles)) : null;
}

async function loadHeatmap() {
  const query = new URLSearchParams({ area: progressState.mapArea });
  if (progressState.mapSport) query.set("sport", progressState.mapSport);
  if (progressState.months) query.set("months", progressState.months);
  renderHeatmap(await (await api(`/api/heatmap?${query}`)).json());
}

async function loadProgress() {
  const sequence = ++progressState.seq;
  for (const button of document.querySelectorAll("[data-range]")) button.setAttribute("aria-pressed", String(button.dataset.range === progressState.months));
  if (!$("#records-panel").innerHTML) $("#records-panel").innerHTML = `<p class="muted-line">${escape(t("Calculating…"))}</p>`;
  try {
    const query = progressState.months ? `?months=${progressState.months}` : "";
    const loadMonths = Math.min(24, Number(progressState.months) || 12);
    const [records, trend, load, rest] = await Promise.all([
      (await api(`/api/records${query}`)).json(),
      (await api(`/api/trends/efficiency?months=${progressState.months || 60}`)).json(),
      (await api(`/api/trends/load?months=${loadMonths}&basis=${progressState.basis}`)).json(),
      (await api("/api/recovery?days=56")).json(),
    ]);
    if (sequence !== progressState.seq) return;
    renderLoad(load);
    renderRecovery(rest);
    renderRecords(records);
    renderEfficiency(trend);
    await loadHeatmap();
  } catch (error) { toast(error.message, true); }
}
window.loadProgress = loadProgress;

$("#nav-progress").addEventListener("click", () => showView("progress"));
$("#progress-view").addEventListener("click", (event) => {
  const range = event.target.closest("[data-range]");
  if (range) {
    progressState.months = range.dataset.range;
    localStorage.setItem("fit-studio-records-range", progressState.months);
    loadProgress();
    return;
  }
  const basis = event.target.closest("[data-basis]");
  if (basis) {
    progressState.basis = basis.dataset.basis;
    localStorage.setItem("fit-studio-load-basis", progressState.basis);
    loadProgress();
    return;
  }
  const open = event.target.closest("[data-open-record]");
  if (open) { showView("library"); openWorkout(open.dataset.openRecord); }
});
$("#progress-view").addEventListener("click", (event) => {
  const sport = event.target.closest("[data-map-sport]");
  const area = event.target.closest("[data-map-area]");
  if (!sport && !area) return;
  if (sport) {
    progressState.mapSport = sport.dataset.mapSport; progressState.mapArea = 0;
    localStorage.setItem("fit-studio-map-sport", progressState.mapSport);
  } else progressState.mapArea = Number(area.dataset.mapArea);
  loadHeatmap().catch((error) => toast(error.message, true));
});
window.addEventListener("resize", () => { if (state.view === "progress") progressState.routeMap?.resize(); });
$("#progress-view").addEventListener("change", async (event) => {
  if (!event.target.matches("[data-map-tiles]")) return;
  try {
    await api("/api/settings", jsonOptions({ map_tiles: event.target.checked }, "PUT"));
    await loadHeatmap();
  } catch (error) { toast(error.message, true); }
});
$("#progress-view").addEventListener("keydown", (event) => {
  const open = event.target.closest("[data-open-record]");
  if (open && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); showView("library"); openWorkout(open.dataset.openRecord); }
});
