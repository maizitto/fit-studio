"use strict";

// Workout detail extras: best efforts with their rank, aerobic decoupling, gear, values left out
// as measurement errors, and two workouts compared by distance. Uses helpers from app.js.

const insightState = { gear: null };
const ordinal = (n) => (window.FIT_LANG === "it" ? `${n}ª` : `${n}${n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th"}`);

async function gearList(force = false) {
  if (!insightState.gear || force) insightState.gear = (await (await api("/api/gear")).json()).gear;
  return insightState.gear;
}
window.gearList = gearList;

function recordChip(record) {
  const value = record.unit === "s" ? clockText(record.value) : `${integer.format(record.value)} W`;
  const best = record.rank === 1;
  const tag = best ? t("Personal best") : record.personal_best_when_set ? t("Best on the day") : t("{rank} of {n}", { rank: ordinal(record.rank), n: record.of });
  return `<li class="record-chip ${best ? "best" : ""}"><strong>${escape(t(record.label))}</strong><span>${escape(value)}</span><small>${escape(tag)}</small></li>`;
}

const paceOf = (mps) => { const seconds = Math.round(1000 / mps); return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`; };

// Reasons worth a line in the detail; the others (no heart rate, under 40 minutes...) stay silent here.
function driftReason(drift) {
  const reasons = drift.reasons || [];
  if (reasons.includes("structured_session")) return t("Aerobic decoupling not given: this is a structured session, and intervals change it.");
  if (reasons.includes("not_steady")) return t(drift.basis === "power" ? "Aerobic decoupling not given: average power changed by {pct}% between the two halves." : "Aerobic decoupling not given: average speed changed by {pct}% between the two halves.", { pct: nf.format(Math.abs(drift.output_change_pct)) });
  if (reasons.includes("low_coverage")) return t("Aerobic decoupling not given: one half has too few samples.");
  return null;
}

function driftLine(drift) {
  if (!drift.valid) {
    const reason = driftReason(drift);
    return reason ? `<p class="drift-reason">${escape(reason)}</p>` : "";
  }
  const show = (half) => drift.basis === "power" ? `${integer.format(half.power)} W` : `${paceOf(half.speed)}/km`;
  const level = drift.pct < 5 ? "good" : drift.pct < 10 ? "mid" : "high";
  return `<div class="drift-card ${level}"><div><small>${escape(t("Aerobic decoupling"))}</small><strong>${escape(nf.format(drift.pct))}%</strong></div>
    <p>${escape(t("First half {a} at {ha} bpm, second half {b} at {hb} bpm, over {n} minutes after a 10-minute warm-up.", { a: show(drift.first_half), ha: drift.first_half.bpm, b: show(drift.second_half), hb: drift.second_half.bpm, n: drift.analysed_minutes }))}
    ${escape(drift.pct < 5 ? t("Under 5%: heart rate stayed in step with the output.") : t("5% or more: heart rate rose for the same output. Heat, hills, fatigue or a pace too fast for the distance can cause it."))}</p></div>`;
}

function targetText(target) {
  if (!target) return "—";
  switch (target.type) {
    case "speed": return `${paceOf(target.high)}–${paceOf(target.low)}/km`;
    case "hr": return `${target.low}–${target.high} bpm`;
    case "power": return `${target.low}–${target.high} W`;
    case "hr_pct_max": return t("{low}–{high}% of max HR", target);
    case "power_pct_ftp": return t("{low}–{high}% of FTP", target);
    default: return target.zone ? t("Zone {n}", { n: target.zone }) : "—";
  }
}

function repsTable(workout, reps) {
  const power = workout.sport === "cycling";
  const rows = reps.reps.map((r) => `<tr><td>${r.rep}</td><td>${escape(distance(r.dist_m))}</td><td>${numeric(r.dur_s) ? escape(clockText(r.dur_s)) : "—"}</td>
    <td>${power ? (numeric(r.power_avg) ? `${integer.format(r.power_avg)} W` : "—") : numeric(r.speed_mps) ? `${paceOf(r.speed_mps)}/km` : "—"}</td>
    <td>${numeric(r.fc_avg) ? integer.format(r.fc_avg) : "—"}</td><td>${escape(targetText(r.target))}</td>
    <td>${numeric(r.in_target_pct) ? `<span class="in-target${r.in_target_pct >= 80 ? " good" : ""}">${r.in_target_pct}%</span>` : "—"}</td></tr>`).join("");
  const title = reps.name ? t("Structured workout: {name}", { name: reps.name }) : t("Structured workout");
  return `<div class="insight-block"><h3 class="detail-section-title">${escape(title)} · ${escape(t("{n} reps", { n: reps.reps.length }))}</h3>
    <div class="table-wrap"><table class="lap-table"><thead><tr><th>REP</th><th>${escape(t("DISTANCE"))}</th><th>TIME</th><th>${power ? "W" : "/KM"}</th><th>BPM</th><th>${escape(t("TARGET"))}</th><th>${escape(t("IN TARGET"))}</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="chart-note">${escape(t("Work steps as the watch recorded them. In target: share of the rep's active time inside the range."))}</p></div>`;
}

async function loadInsights(workout) {
  const sequence = state.detailSeq;
  const target = $("#detail-insights");
  if (!target) return;
  try {
    const [records, gear] = await Promise.all([
      (await api(`/api/workouts/${encodeURIComponent(workout.id)}/records`)).json(), gearList(true)]);
    if (sequence !== state.detailSeq) return;
    const parts = [];
    const notable = records.records.filter((r) => r.rank <= 3 || r.personal_best_when_set);
    if (notable.length) parts.push(`<div class="insight-block"><h3 class="detail-section-title">${escape(t("Best efforts in this workout"))}</h3><ul class="record-chips">${notable.map(recordChip).join("")}</ul></div>`);
    const reps = workout.analysis?.reps;
    if (reps?.reps?.length) parts.push(repsTable(workout, reps));
    const drift = workout.analysis?.drift;
    if (drift) parts.push(driftLine(drift));
    const clean = workout.analysis?.clean;
    if (clean && (clean.hr_spikes || clean.distance_jumps)) {
      const found = [
        clean.hr_spikes && t(clean.hr_spikes === 1 ? "1 heart-rate spike" : "{n} heart-rate spikes", { n: clean.hr_spikes }),
        clean.distance_jumps && t(clean.distance_jumps === 1 ? "1 GPS distance jump" : "{n} GPS distance jumps", { n: clean.distance_jumps })].filter(Boolean);
      parts.push(`<div class="quality-note">${icon("alert")}<span>${escape(t("Left out of zones, bests and drift as measurement errors: {list}. The stored data is unchanged.", { list: found.join(", ") }))}</span></div>`);
    }
    const usable = gear.filter((g) => !g.retired || g.id === workout.gear_id);
    parts.push(`<label class="gear-pick">${icon("shoe")}<span>${escape(t("Gear"))}</span><select id="workout-gear" aria-label="${escape(t("Gear used"))}"><option value="">${escape(t(gear.length ? "None" : "None (add shoes or bikes in Settings)"))}</option>${usable.map((g) => `<option value="${escape(g.id)}" ${g.id === workout.gear_id ? "selected" : ""}>${escape(g.name)}</option>`).join("")}</select></label>`);
    target.innerHTML = parts.join("");
  } catch (error) {
    if (sequence === state.detailSeq) target.innerHTML = "";
  }
}
window.loadInsights = loadInsights;

$("#detail-card").addEventListener("change", async (event) => {
  if (event.target.id !== "workout-gear" || !state.detail) return;
  const gearId = event.target.value || null;
  try {
    await api(`/api/workouts/${encodeURIComponent(state.detail.id)}/gear`, jsonOptions({ gear_id: gearId }, "PUT"));
    state.detail.gear_id = gearId;
    const entry = state.workouts.find((w) => w.id === state.detail.id);
    if (entry) { if (gearId) entry.gear_id = gearId; else delete entry.gear_id; }
    insightState.gear = null;
    toast(gearId ? "Saved." : "Removed.");
  } catch (error) { toast(error.message, true); }
});

// -- Two workouts side by side -----------------------------------------------

function gapChart(result) {
  const points = result.points;
  if (points.length < 2) return `<p class="muted-line">${escape(t("Not enough distance samples in both workouts to compare."))}</p>`;
  const width = 500, height = 196, left = 44, right = 12, top = 26, bottom = 150;
  const gaps = points.map((p) => p.gap_s);
  const extent = Math.max(5, ...gaps.map(Math.abs)) * 1.1;
  const x = (m) => left + m / result.common_m * (width - left - right);
  const y = (g) => top + (g + extent) / (2 * extent) * (bottom - top);
  const line = points.map((p) => `${x(p.m).toFixed(1)},${y(p.gap_s).toFixed(1)}`).join(" ");
  const labels = [-extent, 0, extent].map((g) => `<text class="overview-axis" x="${left - 6}" y="${y(g) + 3}" text-anchor="end">${g === 0 ? "0" : `${g < 0 ? "−" : "+"}${clockText(Math.abs(g))}`}</text>`).join("");
  const km = [0, .5, 1].map((f) => `<text class="overview-axis" x="${x(result.common_m * f)}" y="${height - 6}" text-anchor="${["start", "middle", "end"][f * 2]}">${nf.format(result.common_m * f / 1000)} km</text>`).join("");
  const last = points.at(-1).gap_s;
  return `<svg class="gap-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(t("Time gap by distance: at the end this workout is {gap}.", { gap: gapText(last) }))}">
    <line class="overview-grid" x1="${left}" x2="${width - right}" y1="${y(0)}" y2="${y(0)}"/>${labels}${km}
    <text class="gap-side" x="${width - right}" y="${top - 12}" text-anchor="end">${escape(t("this workout ahead"))} ↑</text><text class="gap-side" x="${width - right}" y="${bottom + 18}" text-anchor="end">${escape(t("this workout behind"))} ↓</text>
    <polyline class="gap-line" points="${line}"/></svg>`;
}

function gapText(seconds) {
  if (Math.abs(seconds) < 1) return t("level");
  return t(seconds < 0 ? "{t} ahead" : "{t} behind", { t: clockText(Math.abs(seconds)) });
}

function splitsCompare(result) {
  const [a, b] = result.splits;
  if (!a || !b || !result.split_fields) return "";
  const time = result.split_fields.indexOf("dur_s"), hr = result.split_fields.indexOf("fc_avg"), dist = result.split_fields.indexOf("dist_m");
  const rows = [];
  let reachedA = 0, reachedB = 0;
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const ra = a[i], rb = b[i];
    reachedA += ra ? Number(ra[dist]) || 0 : 0;
    reachedB += rb ? Number(rb[dist]) || 0 : 0;
    // Label each split by where it ends; when the two last splits differ, show both.
    const ends = [ra && reachedA, rb && reachedB].filter((m) => m);
    const km = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 2 });
    const label = ends.length === 2 && Math.abs(ends[0] - ends[1]) >= 10 ? ends.map((m) => km.format(m / 1000)).join(" / ") : km.format((ends[0] || 0) / 1000);
    const delta = ra && rb && numeric(ra[time]) && numeric(rb[time]) && Math.abs((ra[dist] || 0) - (rb[dist] || 0)) < 10 ? rb[time] - ra[time] : null;
    rows.push(`<tr><td>${label} km</td><td>${ra && numeric(ra[time]) ? clockText(ra[time]) : "—"}</td><td>${rb && numeric(rb[time]) ? clockText(rb[time]) : "—"}</td><td class="${delta === null ? "" : delta < 0 ? "faster" : "slower"}">${delta === null ? "—" : `${delta < 0 ? "−" : "+"}${clockText(Math.abs(delta))}`}</td><td>${ra && numeric(ra[hr]) ? integer.format(ra[hr]) : "—"} / ${rb && numeric(rb[hr]) ? integer.format(rb[hr]) : "—"}</td></tr>`);
  }
  return `<div class="table-wrap"><table class="lap-table compare-table"><thead><tr><th>${escape(t("Split"))}</th><th>${escape(formatDate(result.a.start))}</th><th>${escape(formatDate(result.b.start))}</th><th>Δ</th><th>${escape(t("HR"))}</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

async function openComparison(otherId) {
  const panel = $("#compare-panel");
  if (!panel || !state.detail) return;
  const sequence = state.detailSeq;
  panel.hidden = false;
  panel.innerHTML = `<p class="option-note">${escape(t("Comparing…"))}</p>`;
  try {
    // The earlier session is "first", the open one "second": the gap says how today went.
    const result = await (await api(`/api/compare?a=${encodeURIComponent(otherId)}&b=${encodeURIComponent(state.detail.id)}`)).json();
    if (sequence !== state.detailSeq) return;
    const route = result.same_route === true ? t("Same start and finish.") : result.same_route === false ? t("Different routes: compared by distance only.") : t("No GPS in one of them: compared by distance only.");
    const final = result.points.at(-1);
    panel.innerHTML = `<div class="section-row"><h3>${escape(t("Compared with {date}", { date: formatDate(result.a.start, true) }))}</h3><button class="text-button" data-close-compare>${escape(t("Close"))}</button></div>
      <p class="option-note">${escape(route)} ${final ? escape(t("At {km} km this workout is {gap}.", { km: nf.format(final.m / 1000), gap: gapText(final.gap_s) })) : ""}</p>
      ${gapChart(result)}${splitsCompare(result)}<p class="option-note">${escape(t(result.rule))}</p>`;
    panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } catch (error) { panel.innerHTML = `<p class="option-note">${escape(error.message)}</p>`; }
}

$("#detail-card").addEventListener("click", (event) => {
  const button = event.target.closest("[data-compare-with]");
  if (button) { openComparison(button.dataset.compareWith); return; }
  if (event.target.closest("[data-close-compare]")) { $("#compare-panel").hidden = true; $("#compare-panel").innerHTML = ""; }
});
