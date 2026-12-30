/* Dashboard MC Playtime Tracker — tout est local (Chart.js embarqué). */
"use strict";

const $ = (id) => document.getElementById(id);
const pageLang = () => document.documentElement.lang || "fr";
const isEn = () => StatsI18n.pick(pageLang()) === "en";
const S = (key, params) => StatsI18n.text(pageLang(), key, params);      // textes de la page (statsi18n.js), à échapper comme le reste
const DATES = () => StatsI18n.dates(pageLang());
// Bleu, orange, vert et gris ont déjà un sens (solo, multi, file, AFK/Autres) : les serveurs
// ont leurs propres teintes, au plus 3 (voir SERVER_COLORS dans web/data.py).
const SERVER_SLOTS = ["--srv1", "--srv2", "--srv3"];

let state = { days: "30", since: "", until: "", instance: "", server: "", include_afk: null };
let last = null;
const charts = {};

function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
// Format du temps (réglage « Format du temps ») : tuiles, tableaux, info-bulles. Les graphes restent en heures.
let timeFormat = "hours";
function fmt(sec) { return TimeFmt.fmt(sec, timeFormat, pageLang()); }
function fmtShort(sec) {
  const h = (sec || 0) / 3600;
  if (h >= 10) return `${Math.round(h)} h`;
  if (h >= 1) return `${isEn() ? h.toFixed(1) : h.toFixed(1).replace(".", ",")} h`;
  return `${Math.round((sec || 0) / 60)} min`;
}
function pct(a, b) { return b ? `${Math.round((a / b) * 100)}${isEn() ? "" : " "}%` : "–"; }
function parseDay(iso) { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); }
const pad2 = (n) => String(n).padStart(2, "0");
function dayMonth(d) { const m = DATES().months[d.getMonth()]; return isEn() ? `${m} ${d.getDate()}` : `${d.getDate()} ${m}`; }
function dayLabel(iso, gran) {
  const d = parseDay(iso);
  if (gran === "month") return `${DATES().months[d.getMonth()]} ${d.getFullYear()}`;
  if (gran === "week") return S("week_of", { date: dayMonth(d) });
  const wd = DATES().days[(d.getDay() + 6) % 7];
  return isEn() ? `${wd} ${dayMonth(d)}` : `${wd} ${d.getDate()}/${pad2(d.getMonth() + 1)}`;
}
function longDay(iso) {
  const d = parseDay(iso);
  return `${DATES().longDays[(d.getDay() + 6) % 7]}${isEn() ? "," : ""} ${dayMonth(d)}${isEn() ? "," : ""} ${d.getFullYear()}`;
}
function clock(ts) { const d = new Date(ts * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; }
function dateTime(ts) {
  const d = new Date(ts * 1000);
  return `${isEn() ? dayMonth(d) : `${pad2(d.getDate())}/${pad2(d.getMonth() + 1)}`} ${clock(ts)}`;
}
// Noms fabriqués côté Python (pas des noms de l'utilisateur) : traduits à l'affichage
function madeUp(name) { return name === "Autres" ? S("others") : name === "(monde inconnu)" ? S("unknown_world") : name === "Instance inconnue" ? S("unknown_instance") : name; }
/* Textes fixes de index.html : data-i18n (texte) et data-i18n-aria (aria-label). */
function translatePage() {
  for (const el of document.querySelectorAll("[data-i18n]")) el.textContent = S(el.dataset.i18n);
  for (const el of document.querySelectorAll("[data-i18n-aria]")) el.setAttribute("aria-label", S(el.dataset.i18nAria));
}
function serverColor(idx) { return idx == null || idx >= SERVER_SLOTS.length ? css("--neutral") : css(SERVER_SLOTS[idx]); }
function sw(color) { return `<span class="sw" style="background:${color}"></span>`; }
// AFK : « – » = aucun, « ? » = inconnu (session reconstituée depuis le log, ou importée)
function afkCell(known, unknown) {
  const u = unknown >= 60;
  if (!known && !u) return "–";
  const title = u ? ` title="${esc(S("afk_unknown_title", { time: fmt(unknown) }))}"` : "";
  const text = known && u ? `${fmt(known)} + ?` : known ? fmt(known) : "?";
  return `<span${title}>${text}</span>`;
}

/* --- état <-> URL ------------------------------------------------------------------- */
function readUrl() {
  const p = new URLSearchParams(location.search);
  for (const k of ["days", "since", "until", "instance", "server"]) if (p.has(k)) state[k] = p.get(k);
  if (p.has("include_afk")) state.include_afk = p.get("include_afk") === "1";
}
function writeUrl() {
  const p = new URLSearchParams();
  if (state.days === "custom") { p.set("days", "custom"); if (state.since) p.set("since", state.since); if (state.until) p.set("until", state.until); }
  else p.set("days", state.days);
  if (state.instance) p.set("instance", state.instance);
  if (state.server) p.set("server", state.server);
  if (state.include_afk !== null) p.set("include_afk", state.include_afk ? "1" : "0");
  try { history.replaceState(null, "", "?" + p.toString()); } catch (e) { /* file:// : pas grave */ }
}
function apiQuery() {
  const p = new URLSearchParams();
  if (state.days === "custom") { if (state.since) p.set("since", state.since); if (state.until) p.set("until", state.until); }
  else if (state.days) p.set("days", state.days);
  if (state.instance) p.set("instance", state.instance);
  if (state.server) p.set("server", state.server);
  if (state.include_afk !== null) p.set("include_afk", state.include_afk ? "1" : "0");
  return p.toString();
}

/* Dans la fenêtre de l'appli : API Python (pywebview) ; sinon (`mctime dashboard`) : HTTP. */
function pyApi() { const a = window.pywebview && window.pywebview.api; return a && typeof a.dashboard === "function" ? a : null; }
function waitPyApi() {   // fenêtre de l'appli : l'API Python arrive après le chargement de la page
  return new Promise((resolve, reject) => {
    if (pyApi()) return resolve(pyApi());
    window.addEventListener("pywebviewready", () => resolve(pyApi()));
    setTimeout(() => reject(new Error(S("api_missing"))), 8000);
  });
}
async function fetchDashboard(query) {
  const call = (api) => api.dashboard(Object.fromEntries(new URLSearchParams(query)));
  if (pyApi()) return await call(pyApi());
  const res = await fetch("api/dashboard?" + query);
  if (!(res.headers.get("content-type") || "").includes("json")) return await call(await waitPyApi());
  const data = await res.json();
  if (!res.ok) throw new Error(data.code ? S(data.code) : data.error || res.statusText);
  return data;
}
window.reloadStats = () => {
  // réglage « Compter l'AFK » changé dans Réglages : l'interrupteur de Stats repart de la nouvelle valeur
  if (window.statsDefaultsChanged) { window.statsDefaultsChanged = false; state.include_afk = null; }
  return load();
};

/* --- chargement ----------------------------------------------------------------------- */
let loadSeq = 0;   // seule la réponse du dernier chargement est affichée (un clic peut doubler une requête en cours)
async function load() {
  writeUrl();
  translatePage();
  syncControls();
  const seq = ++loadSeq;
  try {
    const data = await fetchDashboard(apiQuery());
    if (seq !== loadSeq) return;
    if (data.error) throw new Error(data.code ? S(data.code) : data.error);
    $("error").hidden = true;
    last = data;
    timeFormat = data.time_format === "days" ? "days" : "hours";
    // L'interrupteur montre l'état réellement appliqué (défaut des Réglages, ou choix fait ici)
    if (state.include_afk === null) { state.include_afk = !!data.include_afk; writeUrl(); }
    $("include-afk").checked = !!data.include_afk;
    render(data);
  } catch (e) {
    if (seq !== loadSeq) return;
    $("error").hidden = false;
    $("error").textContent = e.message;
  }
}

function syncControls() {
  for (const b of $("period").querySelectorAll("button")) b.setAttribute("aria-checked", String(b.dataset.days === state.days));
  $("custom").hidden = state.days !== "custom";
  $("since").value = state.since; $("until").value = state.until;
  if (state.include_afk !== null) $("include-afk").checked = state.include_afk;
}

function fillSelect(sel, items, current, allLabel) {
  const opts = [`<option value="">${allLabel}</option>`].concat(items.map((it) =>
    `<option value="${esc(it.value)}"${it.value === current ? " selected" : ""}>${esc(it.label)}</option>`));
  if (current && !items.some((it) => it.value === current)) opts.push(`<option value="${esc(current)}" selected>${esc(current)}</option>`);
  sel.innerHTML = opts.join("");
}

/* --- rendu ------------------------------------------------------------------------------ */
function render(d) {
  const t = d.totals;
  document.documentElement.dataset.demo = d.demo ? "1" : "";
  $("demo-badge").hidden = !d.demo;
  $("demo-banner").hidden = !d.demo;
  const range = d.range.first === d.range.last ? longDay(d.range.first) : S("range", { first: longDay(d.range.first), last: longDay(d.range.last) });
  const parts = [range[0].toUpperCase() + range.slice(1)];
  if (d.filters.instance) parts.push(S("f_instance", { name: d.filters.instance }));
  if (d.filters.server) parts.push(S("f_server", { name: d.filters.server }));
  parts.push(S(d.include_afk ? "afk_counted" : "afk_not_counted"));
  $("subtitle").textContent = parts.join(" · ");

  const live = d.live[0];
  $("live").hidden = !live;
  if (live) {
    const where = [S(live.state), live.server || live.world].filter(Boolean).join(" ");
    $("live").textContent = `${S("live", { instance: madeUp(live.instance), where })}${live.afk ? " (AFK)" : ""}` + (d.live.length > 1 ? ` +${d.live.length - 1}` : "");
  }

  fillSelect($("instance"), d.options.instances.map((i) => ({ value: i.name, label: `${madeUp(i.name)}${i.launcher ? ` (${i.launcher})` : ""}` })), state.instance, S("all_instances"));
  fillSelect($("server"), d.options.servers.map((s) => ({ value: s, label: s })), state.server, S("all_servers"));

  renderKpis(d);
  renderTimeline(d);
  renderSplit(t);
  renderCalendar(d);
  renderHours(d);
  renderServers(d);
  renderHbars($("by-instance"), d.by_instance.filter((x) => x.play > 0).map((x) => ({ name: madeUp(x.name), sub: x.launcher, value: x.play })), S("no_instance"));
  renderHbars($("by-world"), d.by_world.filter((x) => x.play > 0).map((x) => ({ name: madeUp(x.name), value: x.play })), S("no_world"));
  renderSessions(d);
  $("foot").textContent = `${S("updated", { time: clock(d.now) })} · ${S(d.demo ? "updated_demo" : "updated_auto")}`;
}

function kpi(label, value, detail, main) {
  return `<div class="kpi${main ? " main" : ""}"><div class="label">${label}</div><div class="value">${value}</div>${detail ? `<div class="detail">${detail}</div>` : ""}</div>`;
}

function renderKpis(d) {
  const t = d.totals;
  const perDay = t.played_days ? t.play / t.played_days : 0;
  const unknown = t.unknown_afk >= 60
    ? `<div class="note" title="${esc(S("unknown_title"))}">${S("unknown_note", { time: fmt(t.unknown_afk) })}</div>`
    : "";
  const equiv = TimeFmt.equivalent(t.play, timeFormat, pageLang());
  const tiles = [
    kpi(S("playtime"), fmt(t.play), `${equiv ? `<div class="note equiv">${esc(equiv)}</div>` : ""}${S("k_solo_multi", { solo: fmt(t.solo), multi: fmt(t.multi) })}${t.other >= 60 ? ` · <span title="${esc(S("k_other_title"))}">${S("k_other", { time: fmt(t.other) })}</span>` : ""}${unknown}`, true),
    kpi(S(d.include_afk ? "k_afk_counted" : "k_afk_not"), fmt(t.afk), t.afk ? S("k_afk_share", { pct: pct(t.afk, t.afk + t.play - (d.include_afk ? t.afk : 0)) }) : S("k_afk_none")),
    kpi(S("k_queue"), fmt(t.queue), S(t.queue ? "k_queue_apart" : "k_queue_none")),
    kpi(S("days_played"), `${t.played_days}<span class="hint"> / ${t.range_days}</span>`, S("k_per_day", { time: fmt(perDay) })),
    kpi(S("sessions"), String(t.sessions), S(t.connections > 1 ? "k_conn_many" : "k_conn_one", { n: t.connections })),
    kpi(S("k_streak"), S("k_streak_value", { n: d.streak.current }), S("k_streak_best", { n: d.streak.longest })),
  ];
  $("kpis").innerHTML = tiles.join("");
}

function baseOptions(stacked) {
  const grid = css("--grid"), ink = css("--text-muted");
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: css("--surface-1"), titleColor: css("--text-primary"), bodyColor: css("--text-secondary"),
        borderColor: css("--border"), borderWidth: 1, padding: 10, boxPadding: 4, usePointStyle: true,
        callbacks: {
          label: (c) => ` ${S("chart_label", { name: c.dataset.label, time: fmt(c.raw * 3600) })}`,
          footer: (items) => stacked && items.length > 1 ? S("chart_total", { time: fmt(items.reduce((a, c) => a + c.raw, 0) * 3600) }) : "",
        },
        filter: (c) => c.raw > 0,
      },
    },
    scales: {
      x: { stacked, grid: { display: false }, border: { color: grid }, ticks: { color: ink, maxRotation: 0, autoSkipPadding: 12 } },
      y: { stacked, grid: { color: grid }, border: { display: false }, beginAtZero: true,
           ticks: { color: ink, callback: (v) => `${v} h`, maxTicksLimit: 6 } },
    },
  };
}

function bar(label, values, color) {
  return { label, data: values.map((v) => v / 3600), backgroundColor: color, borderRadius: 4, borderSkipped: "bottom",
           maxBarThickness: 24, borderWidth: 0, categoryPercentage: 0.8, barPercentage: 0.9 };
}

function stackRadius(datasets) {
  // Arrondi uniquement en haut de la pile : chaque barre arrondit sa partie supérieure seulement
  // si aucune série au-dessus n'a de valeur à cet index. Écart de 2 px (bordure couleur surface).
  const surface = css("--surface-1");
  datasets.forEach((ds, i) => {
    ds.borderColor = surface; ds.borderWidth = { top: 2, bottom: 0, left: 0, right: 0 };
    ds.borderRadius = (ctx) => {
      const j = ctx.dataIndex;
      const above = datasets.slice(i + 1).some((o) => o.data[j] > 0);
      return above ? 0 : { topLeft: 4, topRight: 4 };
    };
    ds.borderSkipped = "bottom";
  });
  return datasets;
}

function drawChart(id, config) {
  if (charts[id]) charts[id].destroy();
  charts[id] = new Chart($(id), config);
}

function renderTimeline(d) {
  const tl = d.timeline;
  const labels = tl.labels.map((l) => dayLabel(l, tl.granularity));
  const sets = [bar(S("solo"), tl.solo, css("--s1")), bar(S("multi"), tl.multi, css("--s2"))];
  const keys = [[S("solo"), css("--s1")], [S("multi"), css("--s2")]];
  if (tl.other.some((v) => v > 0)) {
    sets.push(bar(S("other"), tl.other, css("--s4")));
    keys.push([S("other"), css("--s4")]);
  }
  if (!d.include_afk && tl.afk.some((v) => v > 0)) {
    sets.push(bar(S("k_afk_not"), tl.afk, css("--afk")));
    keys.push([S("k_afk_not"), css("--afk")]);
  }
  stackRadius(sets);
  $("timeline-legend").innerHTML = keys.map(([n, c]) => `<span class="key">${sw(c)}${n}</span>`).join("");
  $("timeline-hint").textContent = `${S(`by_${tl.granularity}`)} · ${S(d.include_afk ? "hint_afk_in" : "hint_afk_out")}`;
  drawChart("timeline", { type: "bar", data: { labels, datasets: sets }, options: baseOptions(true) });

  const rows = tl.labels.map((l, i) => `<tr><td>${dayLabel(l, tl.granularity)}</td><td class="r">${fmt(tl.solo[i])}</td><td class="r">${fmt(tl.multi[i])}</td><td class="r">${fmt(tl.afk[i])}</td><td class="r">${fmt(tl.queue[i])}</td></tr>`);
  $("timeline-table").innerHTML = `<div class="table-wrap"><table class="table"><thead><tr><th>${S("period")}</th><th class="r">${S("solo")}</th><th class="r">${S("multi")}</th><th class="r">${S(d.include_afk ? "th_afk_in" : "th_afk_out")}</th><th class="r">${S("queue")}</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function renderSplit(t) {
  const soloNet = t.solo - (last.include_afk ? t.afk_solo : 0);
  const multiNet = t.multi - (last.include_afk ? t.afk_multi : 0);
  const parts = [
    [S("solo"), soloNet, css("--s1")],
    [S("multi"), multiNet, css("--s2")],
    [S("other"), t.other - (last.include_afk ? t.afk_other : 0), css("--s4")],
    [S("afk_in_game"), t.afk, css("--afk")],
    [S("k_queue"), t.queue, css("--s3")],
    [S("menus"), t.menu, css("--menu")],
  ];
  const known = parts.reduce((a, p) => a + p[1], 0);
  if (!t.total) { $("split").innerHTML = `<p class="empty">${S("nothing")}</p>`; return; }
  const bar = parts.filter((p) => p[1] > 0).map((p) => `<span style="flex:${p[1]};background:${p[2]}" data-tip="<b>${p[0]}</b><br>${fmt(p[1])} · ${pct(p[1], known)}"></span>`).join("");
  const rows = parts.map((p) => `<div class="row">${sw(p[2])}<span><span class="name">${p[0]}</span><br><span class="val">${fmt(p[1])}</span> <span class="pct">${pct(p[1], known)}</span></span></div>`).join("");
  $("split").innerHTML = `<div class="split-bar" role="img" aria-label="${esc(S("split_aria"))}">${bar}</div><div class="split-rows">${rows}<div class="row"><span><span class="name">${S("launched")}</span><br><span class="val">${fmt(t.total)}</span></span></div></div>`;
}

function seqColor(v, max) {
  if (!v || !max) return css("--seq-0");
  const step = Math.min(6, 1 + Math.floor((v / max) * 5.999));
  return css(`--seq-${step}`);
}
function scaleLegend(max) {
  const steps = [0, 1, 2, 3, 4, 5, 6].map((i) => `<span class="cell" style="background:${css(`--seq-${i}`)}"></span>`).join("");
  return `<div class="scale">0 ${steps} ${fmtShort(max)}</div>`;
}

function renderCalendar(d) {
  const cal = d.calendar;
  if (!cal.length) { $("calendar").innerHTML = ""; return; }
  const shown = cal.length > 371 ? cal.slice(-371) : cal;   // au plus ~53 semaines
  const max = Math.max(...shown.map((c) => c.play));
  const start = parseDay(shown[0].date);
  const lead = (start.getDay() + 6) % 7;
  const cells = [];
  // colonne des jours de semaine
  cells.push(`<span></span>`);
  DATES().days.map((w, i) => (i % 2 ? "" : w)).forEach((w) => cells.push(`<span class="wd">${w}</span>`));
  let shownMonth = -1;
  const all = Array(lead).fill(null).concat(shown);
  for (let w = 0; w < all.length; w += 7) {
    const week = all.slice(w, w + 7);
    const firstReal = week.find(Boolean);
    const dd = firstReal && parseDay(firstReal.date);
    const showMonth = dd && dd.getMonth() !== shownMonth && (w === 0 || dd.getDate() <= 7);
    if (showMonth) shownMonth = dd.getMonth();
    cells.push(`<span class="mo">${showMonth ? DATES().months[dd.getMonth()] : ""}</span>`);
    for (let i = 0; i < 7; i++) {
      const c = week[i];
      if (!c) { cells.push(`<span class="cell out"></span>`); continue; }
      cells.push(`<span class="cell" style="background:${seqColor(c.play, max)}" data-tip="<b>${longDay(c.date)}</b><br>${c.play ? S("cal_played", { time: fmt(c.play) }) : S("cal_none")}"></span>`);
    }
  }
  const played = shown.filter((c) => c.play > 0).length;
  $("cal-hint").textContent = S(played > 1 ? "cal_many" : "cal_one", { n: played, total: shown.length });
  $("calendar").innerHTML = `<div class="cal-grid" role="img" aria-label="${esc(S("cal_aria"))}">${cells.join("")}</div>${scaleLegend(max)}`;
}

function renderHours(d) {
  const h = d.hours;
  const max = Math.max(...h.flat());
  const cells = [`<span></span>`];
  for (let i = 0; i < 24; i++) cells.push(`<span class="h">${i % 3 === 0 ? i : ""}</span>`);
  h.forEach((row, wd) => {
    cells.push(`<span class="wd">${DATES().days[wd]}</span>`);
    row.forEach((v, hr) => cells.push(`<span class="cell" style="background:${seqColor(v, max)}" data-tip="<b>${S("hour_range", { day: DATES().days[wd], from: hr, to: hr + 1 })}</b><br>${v ? S("hour_total", { time: fmt(v) }) : S("never")}"></span>`));
  });
  $("hours").innerHTML = max ? `<div class="hours-grid" role="img" aria-label="${esc(S("hours_aria"))}">${cells.join("")}</div>${scaleLegend(max)}`
    : `<p class="empty">${S("nothing")}</p>`;
}

function renderServers(d) {
  const ev = d.server_evolution;
  const card = $("servers-card");
  if (!d.servers.length) {
    $("servers-legend").innerHTML = "";
    if (charts["server-evolution"]) { charts["server-evolution"].destroy(); delete charts["server-evolution"]; }
    $("servers-table").innerHTML = `<tbody><tr><td class="empty">${S("no_server")}</td></tr></tbody>`;
    card.querySelector(".chart").hidden = true;
    return;
  }
  card.querySelector(".chart").hidden = false;
  const colorOf = (s) => (s.name === "Autres" ? css("--neutral") : serverColor(s.color));
  const sets = stackRadius(ev.series.map((s) => bar(madeUp(s.name), s.values, colorOf(s))));
  $("servers-legend").innerHTML = ev.series.map((s) => `<span class="key">${sw(colorOf(s))}${esc(madeUp(s.name))}</span>`).join("") +
    `<span class="key hint">${S(d.include_afk ? "srv_time_in" : "srv_time_out")}</span>`;
  drawChart("server-evolution", { type: "bar", data: { labels: ev.labels.map((l) => dayLabel(l, ev.granularity)), datasets: sets }, options: baseOptions(true) });

  const head = `<thead><tr><th>${S("server")}</th><th class="r">${S("playtime")}</th><th class="r">AFK</th><th class="r">${S("queue")}</th><th class="r">${S("connections")}</th><th class="r">${S("avg_time")}</th><th class="r">${S("avg_queue")}</th><th class="r">${S("days")}</th><th class="r">${S("last_time")}</th></tr></thead>`;
  const rows = d.servers.map((s) => `<tr class="click${s.name === state.server ? " selected" : ""}" data-server="${esc(s.name)}" tabindex="0">
    <td>${sw(serverColor(s.color))} ${esc(s.name)}</td><td class="r"><b>${fmt(s.play)}</b></td><td class="r">${afkCell(s.afk, s.unknown_afk)}</td>
    <td class="r">${s.queue ? fmt(s.queue) : "–"}</td><td class="r">${s.connections}</td><td class="r">${fmt(s.avg_connection)}</td>
    <td class="r">${s.avg_queue ? fmt(s.avg_queue) : "–"}</td><td class="r">${s.days}</td><td class="r">${dateTime(s.last)}</td></tr>`).join("");
  $("servers-table").innerHTML = head + `<tbody>${rows}</tbody>`;
}

function renderHbars(el, items, empty) {
  if (!items.length) { el.innerHTML = `<p class="empty">${empty}</p>`; return; }
  const max = Math.max(...items.map((i) => i.value));
  const color = css("--s1");
  el.innerHTML = items.slice(0, 12).map((i) => `<div class="hbar"><span class="name" title="${esc(i.name)}">${esc(i.name)}${i.sub ? ` <small>${esc(i.sub)}</small>` : ""}</span>
    <span class="bar"><span style="width:${(i.value / max) * 100}%;background:${color}"></span></span><span class="val">${fmt(i.value)}</span></div>`).join("") +
    (items.length > 12 ? `<p class="hint">${S("more", { n: items.length - 12 })}</p>` : "");
}

function renderSessions(d) {
  const ss = d.sessions;
  $("sessions-hint").textContent = ss.length ? S("sessions_hint", { n: ss.length }) : "";
  if (!ss.length) { $("sessions-table").innerHTML = `<tbody><tr><td class="empty">${S("no_session")}</td></tr></tbody>`; return; }
  const head = `<thead><tr><th>${S("start")}</th><th>${S("instance")}</th><th>${S("where")}</th><th class="r">${S("play")}</th><th class="r">AFK</th><th class="r">${S("queue")}</th><th class="r">${S("total")}</th></tr></thead>`;
  const rows = ss.map((s) => `<tr><td class="num">${dateTime(s.start)}</td>
    <td>${esc(madeUp(s.instance))}${s.source === "import" ? `<span class="tag">${S("imported")}</span>` : ""}</td>
    <td>${s.places.length ? s.places.map((p) => esc(madeUp(p))).join(", ") : `<span class="muted">${S("MENU")}</span>`}</td>
    <td class="r"><b>${fmt(s.play)}</b></td><td class="r">${afkCell(s.afk, s.unknown_afk)}</td><td class="r">${s.queue ? fmt(s.queue) : "–"}</td>
    <td class="r muted">${fmt(s.total)}</td></tr>`).join("");
  $("sessions-table").innerHTML = head + `<tbody>${rows}</tbody>`;
}

/* --- infobulles des cartes HTML --------------------------------------------------------- */
function setupTips() {
  const tip = $("tip");
  document.addEventListener("mousemove", (e) => {
    const el = e.target.closest("[data-tip]");
    if (!el) { tip.hidden = true; return; }
    tip.innerHTML = el.dataset.tip;
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    let x = e.clientX + 12, y = e.clientY + 12;
    if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 12;
    if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 12;
    tip.style.left = `${x}px`; tip.style.top = `${y}px`;
  });
  document.addEventListener("mouseleave", () => (tip.hidden = true));
}

/* --- contrôles -------------------------------------------------------------------------- */
function setup() {
  readUrl();
  $("period").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    state.days = b.dataset.days;
    if (state.days === "custom" && !state.since && last) { state.since = last.range.first; state.until = last.range.last; }
    load();
  });
  $("since").addEventListener("change", (e) => { state.since = e.target.value; load(); });
  $("until").addEventListener("change", (e) => { state.until = e.target.value; load(); });
  $("instance").addEventListener("change", (e) => { state.instance = e.target.value; load(); });
  $("server").addEventListener("change", (e) => { state.server = e.target.value; load(); });
  $("include-afk").addEventListener("change", (e) => { state.include_afk = e.target.checked; load(); });
  const pickServer = (row) => { state.server = state.server === row.dataset.server ? "" : row.dataset.server; load(); };
  $("servers-table").addEventListener("click", (e) => { const row = e.target.closest("tr[data-server]"); if (row) pickServer(row); });
  $("servers-table").addEventListener("keydown", (e) => {
    const row = e.target.closest("tr[data-server]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); pickServer(row); }
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => last && render(last));
  setupTips();
  load();
  setInterval(() => { if (!document.hidden && last && !last.demo) load(); }, 60000);
}

Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
Chart.defaults.font.size = 12;
setup();

// pas de gestionnaire inline (la CSP interdit les scripts en ligne)
document.addEventListener("DOMContentLoaded", () => { const f = document.getElementById("filters"); if (f) f.addEventListener("submit", (ev) => ev.preventDefault()); });
