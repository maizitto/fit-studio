"use strict";

// Progress: personal bests and aerobic efficiency (records.py). Uses helpers from app.js.

const progressState = { months: localStorage.getItem("fit-studio-records-range") ?? "12", seq: 0 };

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

async function loadProgress() {
  const sequence = ++progressState.seq;
  for (const button of document.querySelectorAll("[data-range]")) button.setAttribute("aria-pressed", String(button.dataset.range === progressState.months));
  if (!$("#records-panel").innerHTML) $("#records-panel").innerHTML = `<p class="muted-line">${escape(t("Calculating…"))}</p>`;
  try {
    const query = progressState.months ? `?months=${progressState.months}` : "";
    const [records, trend] = await Promise.all([
      (await api(`/api/records${query}`)).json(),
      (await api(`/api/trends/efficiency?months=${progressState.months || 60}`)).json(),
    ]);
    if (sequence !== progressState.seq) return;
    renderRecords(records);
    renderEfficiency(trend);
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
  const open = event.target.closest("[data-open-record]");
  if (open) { showView("library"); openWorkout(open.dataset.openRecord); }
});
$("#progress-view").addEventListener("keydown", (event) => {
  const open = event.target.closest("[data-open-record]");
  if (open && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); showView("library"); openWorkout(open.dataset.openRecord); }
});
