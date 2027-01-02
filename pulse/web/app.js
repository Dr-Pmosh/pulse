"use strict";
/* Pulse UI. Plain JavaScript, no libraries, no network access except the local Pulse API. */

const HASH = new URLSearchParams(location.hash.slice(1));
const TOKEN = HASH.get("t") || "";
const SCAN_PATH = HASH.get("scan");
const START_VIEW = HASH.get("view");
history.replaceState(null, "", location.pathname);
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...kids) {
  const n = tag.startsWith("svg:") ? document.createElementNS(NS, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") n.textContent = v;
    else if (k === "html") n.innerHTML = v; // static markup only, never data
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c != null) n.append(c.nodeType ? c : document.createTextNode(c));
  return n;
}

async function api(path, body) {
  const opts = { headers: { "X-Pulse-Token": TOKEN } };
  if (body !== undefined) { opts.method = "POST"; opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
  return r.json();
}

function toast(msg, ms = 3500) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), ms);
}

/* ---------- formatting ---------- */
const fmtBytes = (n) => {
  if (n == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
  while (Math.abs(n) >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return (i < 2 ? Math.round(n) : n >= 100 ? n.toFixed(0) : n.toFixed(1)) + " " + u[i];
};
const splitBytes = (n) => { const s = fmtBytes(n).split(" "); return [s[0], s[1]]; };
const num = (v, d = 0) => (v == null ? "–" : Number(v).toFixed(d));
const ago = (ts) => {
  const s = Date.now() / 1000 - ts;
  if (s < 90) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 86400) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
};
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const pad = (n) => String(n).padStart(2, "0");
function fmtTime(ts, unit, long) {
  const d = new Date(ts * 1000), hm = pad(d.getHours()) + ":" + pad(d.getMinutes());
  if (unit === "minute") return long ? `${d.getDate()} ${MON[d.getMonth()]} ${hm}` : hm;
  if (unit === "hour") return long ? `${DAY[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]}, ${hm}` : hm;
  if (unit === "day") return long ? `${DAY[d.getDay()]} ${d.getDate()} ${MON[d.getMonth()]} ${d.getFullYear()}` : `${d.getDate()} ${MON[d.getMonth()]}`;
  if (unit === "month") return long ? `${MON[d.getMonth()]} ${d.getFullYear()}` : MON[d.getMonth()] + (d.getMonth() === 0 ? " " + d.getFullYear() : "");
  return `${d.getDate()} ${MON[d.getMonth()]} ${hm}`;
}

/* ---------- status icons (always paired with a text label) ---------- */
const ICON = {
  ok: '<svg viewBox="0 0 20 20" class="sicon"><circle cx="10" cy="10" r="9" fill="var(--good)"/><path d="m6 10.3 2.6 2.6L14 7.5" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  info: '<svg viewBox="0 0 20 20" class="sicon"><circle cx="10" cy="10" r="9" fill="var(--info)"/><path d="M10 9v5" stroke="#fff" stroke-width="2" stroke-linecap="round"/><circle cx="10" cy="6" r="1.2" fill="#fff"/></svg>',
  warn: '<svg viewBox="0 0 20 20" class="sicon"><path d="M10 1.8 19 17.5H1z" fill="var(--warn)" stroke="var(--warn)" stroke-width="1.5" stroke-linejoin="round"/><path d="M10 7.5v4.5" stroke="#0b0b0b" stroke-width="2" stroke-linecap="round"/><circle cx="10" cy="14.6" r="1.1" fill="#0b0b0b"/></svg>',
  bad: '<svg viewBox="0 0 20 20" class="sicon"><path d="M6.3 1h7.4L19 6.3v7.4L13.7 19H6.3L1 13.7V6.3z" fill="var(--bad)"/><path d="m7 7 6 6M13 7l-6 6" stroke="#fff" stroke-width="2" stroke-linecap="round"/></svg>',
};
const LEVEL_TEXT = { ok: "Passed", info: "Suggestion", warn: "Attention", bad: "Problem" };
const icon = (lvl) => el("span", { html: ICON[lvl], title: LEVEL_TEXT[lvl], "aria-label": LEVEL_TEXT[lvl], role: "img" });
const RANK = { bad: 0, warn: 1, info: 2, ok: 3 };

/* ---------- state ---------- */
const state = { summary: null, view: "home", now: false, metric: "net", range: "day", unit: "hour", table: false };

/* ---------- navigation ---------- */
/* Old names still work: Live is now part of Usage, Laptop part of Checks. */
const ALIASES = { live: "usage", history: "usage", laptop: "checks" };
function go(view) {
  if (view === "live" || view === "history") state.now = view === "live";
  view = ALIASES[view] || view;
  state.view = view;
  $$("#nav button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("on", v.id === "v-" + view));
  try { localStorage.setItem("pulse.view", view); } catch (e) {}
  ({ home: renderHome, fix: loadFix, usage: showUsage, time: loadTime, cleanup: loadDupes, checks: showChecks, network: loadNetwork, server: loadServer,
     toolbox: loadToolbox, settings: renderSettings })[view]();
  window.scrollTo(0, 0);
}
$$("#nav button").forEach((b) => b.addEventListener("click", () => go(b.dataset.view)));
$$("[data-go]").forEach((b) => b.addEventListener("click", () => go(b.dataset.go)));

function showUsage() {
  $$("#usage-mode .chip").forEach((b) => {
    const on = (b.dataset.mode === "now") === state.now;
    b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on));
  });
  $("#usage-now").hidden = !state.now; $("#usage-past").hidden = state.now;
  if (state.now) loadLive(); else { clearTimeout(liveSt.timer); loadUsage(); }
}
$$("#usage-mode .chip").forEach((b) => b.addEventListener("click", () => go(b.dataset.mode === "now" ? "live" : "history")));
function showChecks() { renderChecks(); loadLaptop(); }

/* ---------- what computer this is ---------- */
function adapt(m) {
  $("#machine-name").textContent = $("#hw-name").textContent = m.name;
  document.body.classList.toggle("no-battery", !m.battery);
  document.body.classList.toggle("no-charge-limit", !m.charge_limit);
}

/* ---------- summary ---------- */
async function loadSummary() {
  try {
    state.summary = await api("/api/summary");
  } catch (e) { toast("Couldn't reach Pulse: " + e.message); return; }
  $("#full-banner").hidden = !state.summary.lite;
  document.body.classList.toggle("advanced", !!state.summary.settings.advanced);
  $("#advanced").checked = !!state.summary.settings.advanced;
  applyTheme(state.summary.settings.theme);
  showThemes(state.summary.settings.themes_open);
  if (state.summary.machine) adapt(state.summary.machine);
  if (state.view === "home") renderHome();
  if (state.view === "checks") renderChecks();
  if (state.summary.checking) setTimeout(loadSummary, 4000);
}

const allFindings = () => (state.summary && state.summary.findings ? state.summary.findings.items : []);
/* "On hold": hidden until it gets worse than when you hid it. */
const isHeld = (f) => { const a = state.summary && state.summary.ack && state.summary.ack[f.id]; return !!a && f.level !== "ok" && RANK[f.level] >= RANK[a]; };
const findings = () => allFindings().filter((f) => !isHeld(f));
const heldFindings = () => allFindings().filter(isHeld);
const safeFixes = () => findings().filter((f) => f.fix && f.fix.safe && f.level !== "ok");
async function setHold(f, on) {
  try { state.summary.ack = await api("/api/ack", { id: f.id, level: on ? f.level : null }); } catch (e) { toast(e.message); return; }
  toast(on ? "Put on hold. It comes back only if it gets worse." : "Back on the list.");
  renderHome(); if (state.view === "checks") renderChecks();
}

/* ---------- Home: updates and clean-up ---------- */
const UPDATE_IDS = ["updates", "firmware"];
const homeSrv = { data: null, ts: 0 };

function updateRow(level, text, button) {
  return el("div", { class: "kdc-row" }, icon(level), el("span", { style: "flex:1;min-width:0", text }), button || null);
}

/* The computer's own updates come from the checks; the home server's from Home Assistant. */
function renderUpdates() {
  const rows = [];
  for (const f of UPDATE_IDS.map((id) => allFindings().find((x) => x.id === id)).filter(Boolean)) {
    let b = null;
    if (f.fix && f.level !== "ok") { b = el("button", { class: "btn small", text: f.fix.label }); b.addEventListener("click", () => runFix([f.fix.action], b)); }
    rows.push(updateRow(f.level, f.title, b));
  }
  const d = homeSrv.data;
  if (d && d.has_token && !d.connected) rows.push(updateRow("info", "The home server couldn't be reached"));
  else if (d && d.has_token && !d.updates.length) rows.push(updateRow("ok", "The home server is up to date"));
  else if (d && d.has_token) for (const u of d.updates) {
    rows.push(updateRow("warn", `Server: ${u.name} ${u.from || "?"} → ${u.to || "?"}`,
      u.busy ? el("span", { class: "muted", text: "Installing…" }) :
        el("button", { class: "btn small", onclick: (e) => srvCall("update", "install", u.id, e.currentTarget, `Install the ${u.name} update now?`) }, "Install")));
  }
  $("#home-updates").replaceChildren(...(rows.length ? rows : [el("p", { class: "muted small", text: "Checking…" })]));
}

async function loadServerUpdates(force) {
  if (!force && Date.now() - homeSrv.ts < 300000) return;  // ask the server at most every 5 minutes
  homeSrv.ts = Date.now();
  try { homeSrv.data = await api("/api/server"); } catch (e) { return; }
  if (state.view === "home") renderUpdates();
}

$("#home-recheck").addEventListener("click", async (e) => {
  const b = e.currentTarget; b.disabled = true; b.textContent = "Checking…";
  try { await api("/api/checks/run", {}); } catch (err) { toast(err.message); }
  await Promise.all([loadSummary(), loadServerUpdates(true)]);
  b.disabled = false; b.textContent = "Check again";
});

const freeSpace = async () => { try { return (await api("/api/summary")).now.disk.free || 0; } catch (e) { return 0; } };

$("#home-clean").addEventListener("click", async (e) => {
  const b = e.currentTarget, st = $("#home-clean-status");
  st.textContent = "Cleaning…";
  const before = await freeSpace();
  const res = await runFix(["apt_clean", "vacuum_journal", "clear_thumbnails"], b, true);
  if (!res.length || res.some((r) => !r.ok)) { st.textContent = "Not all of it was cleaned."; return; }
  b.disabled = true;
  let note = "";
  try {
    let c = await api("/api/caches", { clean: true });
    while (c.running) { await new Promise((ok) => setTimeout(ok, 1500)); c = await api("/api/caches"); }
    if (c.error) note = ` App caches were skipped: ${c.error}`;
  } catch (err) { note = ` App caches were skipped: ${err.message}`; }
  const gained = (await freeSpace()) - before;
  st.textContent = (gained > 1e6 ? `Done: ${fmtBytes(gained)} more free space.` : "Done.") + note;
  b.disabled = false;
});

function tile(k, v, unit, sub) {
  return el("div", { class: "tile" }, el("div", { class: "k", text: k }),
    el("div", { class: "v" }, v, unit ? el("small", { text: unit }) : null),
    sub ? el("div", { class: "s" }, sub) : null);
}

function renderHome() {
  const s = state.summary; if (!s) return;
  const items = findings();
  const issues = items.filter((f) => f.level === "bad" || f.level === "warn");
  const hero = $("#hero-icon");
  if (!s.findings) {
    $("#hero-title").textContent = "Checking your computer…"; hero.innerHTML = ""; $("#hero-sub").textContent = "This takes a few seconds the first time.";
  } else if (!issues.length) {
    $("#hero-title").textContent = "All good"; hero.innerHTML = ICON.ok;
    $("#hero-sub").textContent = `Last checked ${ago(s.findings.ts)}` + (items.some((f) => f.level === "info") ? " · a few optional suggestions below" : "");
  } else {
    const bad = issues.some((f) => f.level === "bad");
    $("#hero-title").textContent = issues.length === 1 ? "1 thing needs attention" : `${issues.length} things need attention`;
    hero.innerHTML = bad ? ICON.bad : ICON.warn;
    $("#hero-sub").textContent = `Last checked ${ago(s.findings.ts)}`;
  }
  setFixSafe($("#fix-safe"));

  const n = s.now, u = s.usage, t = $("#home-tiles");
  t.replaceChildren();
  const [tv, tu] = splitBytes(u.today.rx + u.today.tx), [mv, mu] = splitBytes(u.month.rx + u.month.tx);
  t.append(tile("Internet today", tv, tu, `↓ ${fmtBytes(u.today.rx)}  ↑ ${fmtBytes(u.today.tx)}`));
  t.append(tile("This month", mv, mu, `↓ ${fmtBytes(u.month.rx)}  ↑ ${fmtBytes(u.month.tx)}`));
  if (s.speed && !s.speed.error) t.append(tile("Internet speed", num(s.speed.down), "Mbps", `↑ ${num(s.speed.up)} · ${num(s.speed.ping)} ms · ${ago(s.speed.ts)}`));
  else t.append(tile("Internet speed", "–", "", s.speed && s.speed.error ? "Last test failed" : "First test runs soon"));
  if (n.batteries.length) {
    const health = n.batteries.map((b) => num(100 - (b.wear_pct || 0)) + "%").join(" / ");
    t.append(tile("Battery", num(n.bat_pct), "%", `${n.on_ac ? "Plugged in" : "On battery"} · health ${health}`));
  }
  if (n.cpu_temp != null) t.append(tile("Temperature", num(n.cpu_temp), "°C", n.fan != null ? `Fan ${n.fan} rpm` : ""));
  if (n.disk.total) { const [dv, du] = splitBytes(n.disk.free); t.append(tile("Disk free", dv, du, `of ${fmtBytes(n.disk.total)}`)); }

  renderUpdates();
  loadServerUpdates();

  const list = $("#home-findings"); list.replaceChildren();
  const heldN = heldFindings().length;
  if (heldN) $("#hero-sub").textContent += ` · ${heldN} on hold`;
  const open = items.filter((f) => f.level !== "ok");  // updates have their own card
  const shown = open.filter((f) => !UPDATE_IDS.includes(f.id)).sort((a, b) => RANK[a.level] - RANK[b.level]).slice(0, 6);
  if (!shown.length) list.append(el("li", { class: "finding empty", text: !s.findings ? "Running first checks…"
    : open.length ? "Only updates, listed above." : "Nothing to do. Pulse keeps watching in the background." }));
  shown.forEach((f) => list.append(findingRow(f)));

  const note = $("#collector-note");
  note.hidden = s.collector_age != null && s.collector_age < 300;
  note.textContent = s.collector_age == null
    ? "Background recording hasn't started yet. It starts automatically after installing; graphs fill in from then on."
    : "Background recording seems paused (last reading " + ago(Date.now() / 1000 - s.collector_age) + "). It resumes by itself after waking up the computer.";

  const end = Math.floor(Date.now() / 1000), start = startOfDay(end) - 6 * 86400;
  api(`/api/series?metric=net&unit=day&start=${start}&end=${end}`).then((d) => {
    legend($("#home-legend"), NET_SERIES);
    barChart($("#home-chart"), d.points, { unit: "day", series: NET_SERIES, fmt: fmtBytes });
  }).catch(() => {});
}

function setFixSafe(btn) {
  const fx = safeFixes();
  btn.hidden = !fx.length;
  if (!fx.length) return;
  const root = fx.some((f) => f.fix.root);
  btn.replaceChildren(`Fix ${fx.length} safe thing${fx.length > 1 ? "s" : ""}`, root ? " " : "", root ? el("span", { class: "tag", text: "password" }) : null);
  btn.onclick = () => runFix(fx.map((f) => f.fix.action), btn);
}

function findingRow(f, held) {
  const li = el("li", { class: "finding" }, icon(f.level), el("div", { class: "t", text: f.title }));
  if (f.detail) li.append(el("div", { class: "d", text: f.detail }));
  if (f.level !== "ok") {
    li.append(el("button", { class: "link hold", text: held ? "Show again" : "Hide (on hold)", title: held ? "" : "I know about this. Hide it unless it gets worse.",
      onclick: () => setHold(f, !held) }));
  }
  if (held) return li;
  if (f.fix && (f.level !== "ok" || document.body.classList.contains("advanced"))) {
    const b = el("button", { class: "btn small act" }, f.fix.label, f.fix.root ? " " : "", f.fix.root ? el("span", { class: "tag", text: "password" }) : null);
    b.addEventListener("click", () => runFix([f.fix.action], b));
    li.append(b);
  }
  return li;
}

async function runFix(actions, btn, quiet) {
  const label = btn.innerHTML; // our own static markup
  btn.disabled = true;
  refreshJobs(500);
  if (actions.some((a) => !a.startsWith("open:") && !a.startsWith("terminal:") && a !== "clear_thumbnails" && !["restart_sound", "empty_trash"].includes(a))) toast("Enter your password in the window that appears…", 6000);
  let res = [];
  try {
    res = await api("/api/fix", { actions });
    const bad = res.filter((r) => !r.ok);
    if (bad.length) toast("Not done: " + bad.map((r) => r.detail).join("; ").slice(0, 300));
    else if (!quiet) toast(res.length > 1 ? `Done (${res.length} changes)` : (res[0].detail || "Done").slice(0, 200));
  } catch (e) { toast("Something went wrong: " + e.message); }
  btn.disabled = false; btn.innerHTML = label;
  setTimeout(loadSummary, 1500);
  return res;
}

/* ---------- checks view ---------- */
const AREAS = ["Battery", "Temperature", "Drive", "Internet", "Updates", "Security", "Clean-up", "Tune-up", "Pulse"];
function renderChecks() {
  setFixSafe($("#fix-safe-2"));
  const box = $("#check-groups"); box.replaceChildren();
  const items = findings();
  if (!items.length) { box.append(el("div", { class: "card muted", text: "Running checks…" })); return; }
  const adv = document.body.classList.contains("advanced");
  for (const area of AREAS) {
    const fs = items.filter((f) => f.area === area);
    if (!fs.length) continue;
    const open = fs.filter((f) => f.level !== "ok").sort((a, b) => RANK[a.level] - RANK[b.level]);
    const ok = fs.filter((f) => f.level === "ok");
    const card = el("div", { class: "card group" },
      el("h2", {}, area, el("span", { class: "count", text: open.length ? `${open.length} to look at` : "all good" })));
    const ul = el("ul", { class: "findings" }); open.forEach((f) => ul.append(findingRow(f))); card.append(ul);
    if (ok.length) {
      const d = el("details", { class: "passed" }, el("summary", { text: `${ok.length} passed` }));
      if (adv || !open.length) d.open = true;
      const ul2 = el("ul", { class: "findings" }); ok.forEach((f) => ul2.append(findingRow(f))); d.append(ul2); card.append(d);
    }
    box.append(card);
  }
  const held = heldFindings();
  if (held.length) {
    const d = el("details", { class: "card group held" }, el("summary", {}, el("h2", {}, "On hold", el("span", { class: "count", text: `${held.length} hidden by you` }))));
    const ul = el("ul", { class: "findings" }); held.forEach((f) => ul.append(findingRow(f, true))); d.append(ul);
    box.append(d);
  }
  if (adv) api("/api/history").then((h) => {
    const ul = $("#history"); ul.replaceChildren();
    if (!h.length) ul.append(el("li", { class: "muted", text: "No changes yet." }));
    h.forEach((x) => ul.append(el("li", {}, el("time", { text: fmtTime(x.ts, "x") }), icon(x.ok ? "ok" : "bad"), el("span", { text: `${x.action}: ${x.detail}` }))));
  });
}
$("#rerun").addEventListener("click", async (e) => {
  const b = e.currentTarget; b.disabled = true; b.textContent = "Checking…";
  try { await api("/api/checks/run", {}); } catch (err) { toast(err.message); }
  b.disabled = false; b.textContent = "Run checks again"; loadSummary();
});

/* ---------- usage view ---------- */
const NET_SERIES = [{ key: "a", name: "Download", color: "var(--s1)" }, { key: "b", name: "Upload", color: "var(--s2)" }];
const METRICS = {
  net: { label: "Internet", title: "Data used", kind: "bar", series: NET_SERIES, fmt: fmtBytes },
  speed: { label: "Speed", title: "Internet speed (Mbps)", kind: "speed" },
  cpu_temp: { label: "Temperature", title: "Processor temperature (°C)", kind: "line", fmt: (v) => num(v) + " °C", fixedMax: 100,
    series: [{ key: "avg", name: "Average", color: "var(--s1)" }, { key: "max", name: "Peak", color: "var(--s2)" }] },
  bat_pct: { label: "Battery", title: "Battery charge (%)", kind: "line", fmt: (v) => num(v) + "%", fixedMax: 100,
    series: [{ key: "avg", name: "Charge", color: "var(--s1)" }] },
  power_w: { label: "Power use", title: "Power use on battery (W)", kind: "line", fmt: (v) => num(v, 1) + " W",
    series: [{ key: "avg", name: "Power", color: "var(--s1)" }], note: "Only measured while running on battery." },
  cpu_pct: { label: "Processor", title: "Processor busy (%)", kind: "line", fmt: (v) => num(v) + "%", fixedMax: 100,
    series: [{ key: "avg", name: "Average", color: "var(--s1)" }, { key: "max", name: "Peak", color: "var(--s2)" }] },
  mem_pct: { label: "Memory", title: "Memory in use (%)", kind: "line", fmt: (v) => num(v) + "%", fixedMax: 100,
    series: [{ key: "avg", name: "Memory", color: "var(--s1)" }] },
  fan: { label: "Fan", title: "Fan speed (rpm)", kind: "line", fmt: (v) => num(v) + " rpm", adv: true,
    series: [{ key: "avg", name: "Average", color: "var(--s1)" }, { key: "max", name: "Peak", color: "var(--s2)" }] },
  disk: { label: "Disk", title: "Disk space used", kind: "disk", fmt: fmtBytes, series: [{ key: "a", name: "Used", color: "var(--s1)" }] },
};
const RANGES = { hour: ["Last hour", 3600, "minute"], day: ["24 hours", 86400, "hour"], week: ["7 days", 7 * 86400, "hour"],
  month: ["30 days", 30 * 86400, "day"], year: ["12 months", 365 * 86400, "month"], custom: ["Custom…", 0, null] };
const UNIT_NAMES = { minute: "minute", hour: "hour", day: "day", month: "month" };

function startOfDay(ts) { const d = new Date(ts * 1000); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; }
function rangeBounds() {
  const now = Math.floor(Date.now() / 1000);
  if (state.range === "custom") {
    const f = $("#from").valueAsDate, t = $("#to").valueAsDate;
    const s = f ? startOfDay(f.getTime() / 1000 + f.getTimezoneOffset() * 60) : now - 7 * 86400;
    const e = t ? startOfDay(t.getTime() / 1000 + t.getTimezoneOffset() * 60) + 86400 : now;
    return [s, Math.min(e, now + 60)];
  }
  if (state.range === "year") { const d = new Date(); d.setDate(1); d.setHours(0, 0, 0, 0); d.setMonth(d.getMonth() - 11); return [d.getTime() / 1000, now]; }
  if (state.range === "week" || state.range === "month") return [startOfDay(now) - (RANGES[state.range][1] - 86400), now];
  return [now - RANGES[state.range][1], now];
}
function validUnits(span) {
  return Object.keys(UNIT_NAMES).filter((u) => (u === "minute" ? span <= 6 * 3600 : u === "hour" ? span <= 31 * 86400 : u === "day" ? span <= 1100 * 86400 && span > 86400 : span > 40 * 86400));
}

function buildUsageControls() {
  const mc = $("#metric-chips"); mc.replaceChildren();
  const adv = document.body.classList.contains("advanced");
  for (const [k, m] of Object.entries(METRICS)) {
    if (m.adv && !adv) continue;
    mc.append(el("button", { class: "chip" + (k === state.metric ? " on" : ""), text: m.label, "aria-pressed": String(k === state.metric),
      onclick: () => { state.metric = k; buildUsageControls(); loadUsage(); } }));
  }
  const rc = $("#range-chips"); rc.replaceChildren();
  for (const [k, [label]] of Object.entries(RANGES)) {
    rc.append(el("button", { class: "chip" + (k === state.range ? " on" : ""), text: label, "aria-pressed": String(k === state.range),
      onclick: () => { state.range = k; state.unit = RANGES[k][2] || state.unit; buildUsageControls(); loadUsage(); } }));
  }
  $("#custom-range").hidden = state.range !== "custom";
  const [s, e] = rangeBounds(), units = validUnits(e - s);
  if (!units.includes(state.unit)) state.unit = units.includes("day") ? "day" : units[0];
  const sel = $("#unit"); sel.replaceChildren(...units.map((u) => el("option", { value: u, text: UNIT_NAMES[u], selected: u === state.unit })));
  $(".per").hidden = ["speed", "disk"].includes(state.metric);
}
$("#unit").addEventListener("change", (e) => { state.unit = e.target.value; loadUsage(); });
["#from", "#to"].forEach((s) => $(s).addEventListener("change", () => { buildUsageControls(); loadUsage(); }));
$("#toggle-table").addEventListener("click", () => {
  state.table = !state.table; $("#usage-table").hidden = !state.table; $("#usage-chart").hidden = state.table;
  $("#toggle-table").textContent = state.table ? "Show as chart" : "Show as table";
});
$("#run-speed").addEventListener("click", async (e) => {
  const b = e.currentTarget; b.disabled = true; b.textContent = "Testing…";
  try {
    const j = await api("/api/speedtest", {});
    const done = await waitJob(j.id, (x) => (b.textContent = x.detail || "Testing…"));
    const r = done && done.result;
    if (!r) toast(done && done.error ? "Speed test failed: " + done.error : "Speed test stopped");
    else toast(r.error ? "Speed test failed: " + r.error : `${num(r.down_mbps)} Mbps down · ${num(r.up_mbps)} up · ${num(r.ping_ms)} ms ping · ${num(r.loaded_ms)} ms when busy`, 7000);
  } catch (err) { toast(err.message); }
  b.disabled = false; b.textContent = "Test speed now"; if (state.view === "usage") loadUsage(); loadSummary();
});

let usageSeq = 0;
async function loadUsage() {
  const seq = ++usageSeq;
  if (!$("#metric-chips").children.length) buildUsageControls();
  const m = METRICS[state.metric], [start, end] = rangeBounds(), unit = state.unit;
  $("#chart-title").textContent = m.title;
  $("#run-speed").hidden = state.metric !== "speed";
  $("#usage-note").textContent = m.note || (state.metric === "net" ? "Includes everything this computer downloaded and uploaded, including Pulse's own speed tests. Gaps are when the computer was off or asleep." : "Gaps are when the computer was off or asleep.");
  let d;
  $("#usage-chart").style.opacity = ".45";
  try { d = await api(`/api/series?metric=${state.metric === "disk" ? "disk" : state.metric}&unit=${unit}&start=${Math.floor(start)}&end=${Math.floor(end)}`); }
  catch (e) { toast(e.message); return; }
  if (seq !== usageSeq) return; // a newer request replaced this one
  $("#usage-chart").style.opacity = "";
  const chart = $("#usage-chart"), tiles = $("#usage-tiles"), tbl = $("#usage-table");
  tiles.replaceChildren(); $("#iface-card").hidden = true; $("#apps-card").hidden = true;
  let rows = [], cols = [];

  if (m.kind === "bar") {
    const rx = d.points.reduce((a, p) => a + p.a, 0), tx = d.points.reduce((a, p) => a + p.b, 0);
    const busiest = d.points.reduce((a, p) => (p.a + p.b > a.a + a.b ? p : a), { a: 0, b: 0 });
    const [tv, tu] = splitBytes(rx + tx), [dv, du] = splitBytes(rx), [uv, uu] = splitBytes(tx);
    tiles.append(tile("Total", tv, tu), tile("Downloaded", dv, du), tile("Uploaded", uv, uu),
      tile(`Busiest ${UNIT_NAMES[unit]}`, fmtBytes(busiest.a + busiest.b), "", busiest.t ? fmtTime(busiest.t, unit, true) : ""));
    legend($("#usage-legend"), m.series);
    barChart(chart, d.points, { unit, series: m.series, fmt: m.fmt });
    cols = ["Time", "Download", "Upload", "Total"];
    rows = d.points.filter((p) => p.a || p.b).map((p) => [fmtTime(p.t, unit, true), fmtBytes(p.a), fmtBytes(p.b), fmtBytes(p.a + p.b)]);
    if (d.by_iface.length) {
      $("#iface-card").hidden = false;
      const max = Math.max(...d.by_iface.map((i) => i.rx + i.tx)) || 1;
      $("#iface-list").replaceChildren(...d.by_iface.map((i) => el("div", { class: "bar-row" }, el("span", { text: i.name }),
        el("div", { class: "track" }, el("div", { class: "fill", style: `width:${(100 * (i.rx + i.tx)) / max}%` })),
        el("span", { class: "n", text: fmtBytes(i.rx + i.tx) }))));
    }
    loadApps(start, end, seq);
  } else if (m.kind === "speed") {
    const ok = d.tests.filter((t) => t.down != null);
    const avg = (k) => (ok.length ? ok.reduce((a, t) => a + (t[k] || 0), 0) / ok.length : null);
    const last = ok[ok.length - 1] || {};
    const lag = last.loaded != null && last.ping != null ? last.loaded - last.ping : null;
    tiles.append(tile("Average download", num(avg("down")), "Mbps"), tile("Average upload", num(avg("up")), "Mbps"),
      tile("Average ping", num(avg("ping")), "ms", "Lower is better"),
      tile("Jitter (last test)", num(last.jitter, 1), last.jitter == null ? "" : "ms", last.jitter == null ? "Measured from 1.8" : last.jitter < 5 ? "Steady" : "Unsteady: calls may stutter"),
      tile("Lag when busy", lag == null ? "–" : "+" + num(lag), lag == null ? "" : "ms", lag == null ? "Measured from 1.8" : lag < 30 ? "Good" : lag < 100 ? "Some lag when downloading" : "Calls/games lag during downloads"),
      tile("Tests", String(ok.length), "", d.tests.length - ok.length ? `${d.tests.length - ok.length} failed` : ""));
    const series = [{ key: "down", name: "Download", color: "var(--s1)" }, { key: "up", name: "Upload", color: "var(--s2)" }];
    legend($("#usage-legend"), series);
    lineChart(chart, ok, { start, end, unit: "x", series, fmt: (v) => num(v) + " Mbps", dots: true,
      extra: (p) => [["Ping", num(p.ping) + " ms"], ["Jitter", p.jitter == null ? "–" : num(p.jitter, 1) + " ms"],
        ["Ping when busy", p.loaded == null ? "–" : num(p.loaded) + " ms"], ["Connection", p.iface || "–"]] });
    cols = ["Time", "Download", "Upload", "Ping", "Connection"];
    rows = d.tests.map((t) => [fmtTime(t.t, "x"), t.error ? "failed" : num(t.down) + " Mbps", t.error ? "" : num(t.up) + " Mbps", t.error ? "" : num(t.ping) + " ms", t.iface || ""]);
  } else if (m.kind === "disk") {
    const last = d.points[d.points.length - 1];
    if (last) tiles.append(tile("Used now", ...splitBytes(last.a)), tile("Disk size", ...splitBytes(last.b)));
    legend($("#usage-legend"), []);
    lineChart(chart, d.points, { start, end, unit: "x", series: m.series, fmt: fmtBytes, dots: d.points.length < 40 });
    cols = ["Time", "Used", "Size"]; rows = d.points.map((p) => [fmtTime(p.t, "x"), fmtBytes(p.a), fmtBytes(p.b)]);
  } else {
    const vals = d.points.filter((p) => p.avg != null);
    const mean = vals.length ? vals.reduce((a, p) => a + p.avg, 0) / vals.length : null;
    const peak = vals.length ? Math.max(...vals.map((p) => p.max)) : null;
    const low = vals.length ? Math.min(...vals.map((p) => p.min)) : null;
    tiles.append(tile("Average", m.fmt(mean)), tile("Highest", m.fmt(peak)), tile("Lowest", m.fmt(low)));
    legend($("#usage-legend"), m.series.length > 1 ? m.series : []);
    lineChart(chart, d.points, { start, end, unit, series: m.series, fmt: m.fmt, fixedMax: m.fixedMax, band: true });
    cols = ["Time", ...m.series.map((s) => s.name)];
    rows = vals.map((p) => [fmtTime(p.t, unit, true), ...m.series.map((s) => m.fmt(p[s.key]))]);
  }
  tbl.replaceChildren(el("table", {}, el("thead", {}, el("tr", {}, cols.map((c) => el("th", { text: c })))),
    el("tbody", {}, rows.length ? rows.map((r) => el("tr", {}, r.map((c) => el("td", { text: c })))) : el("tr", {}, el("td", { text: "No data in this period yet." })))));
}

/* ---------- charts ---------- */
function legend(box, series) {
  box.replaceChildren(...series.map((s) => el("span", {}, el("i", { style: `background:${s.color}` }), s.name)));
}
function niceMax(v) {
  if (!v || v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v))), f = v / p;
  return [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((x) => f <= x + 1e-9) * p;
}
function frame(box) {
  box.replaceChildren();
  const W = box.clientWidth || 600, H = box.clientHeight || 220;
  const svg = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, role: "img" });
  box.append(svg);
  return { svg, W, H, L: 58, R: 8, T: 8, B: 24 };
}
function yAxis(f, max, fmt) {
  const g = el("svg:g", { class: "grid" });
  for (let i = 0; i <= 4; i++) {
    const v = (max * i) / 4, y = f.T + (f.H - f.T - f.B) * (1 - i / 4);
    if (i) g.append(el("svg:line", { x1: f.L, x2: f.W - f.R, y1: y, y2: y }));
    g.append(el("svg:text", { x: f.L - 8, y: y + 4, "text-anchor": "end", text: fmt(v) }));
  }
  f.svg.append(g, el("svg:line", { class: "base", x1: f.L, x2: f.W - f.R, y1: f.H - f.B, y2: f.H - f.B }));
}
function xLabels(f, items, xOf, unit) {
  const n = Math.max(2, Math.floor((f.W - f.L) / 90)), step = Math.max(1, Math.ceil(items.length / n));
  items.forEach((t, i) => {
    if (i % step) return;
    f.svg.append(el("svg:text", { x: xOf(t, i), y: f.H - 6, "text-anchor": "middle", text: fmtTime(t, unit) }));
  });
}
/* Ticks on round time boundaries: hours, days or months depending on the span. */
function timeTicks(start, end, max) {
  const span = end - start, out = [];
  if (span <= 2.5 * 86400) {
    const step = [1, 2, 3, 4, 6, 12, 24].map((h) => h * 3600).find((st) => span / st <= max) || 86400;
    const d = new Date(start * 1000); d.setMinutes(0, 0, 0);
    for (let t = d.getTime() / 1000; t <= end; t += 3600) {
      const h = new Date(t * 1000).getHours();
      if (t >= start && (h * 3600) % step === 0) out.push({ t, label: pad(h) + ":00" });
    }
    if (span <= 3 * 3600) { // short ranges: every 10-30 minutes
      out.length = 0; const st = [5, 10, 15, 30].map((m) => m * 60).find((x) => span / x <= max) || 3600;
      for (let t = Math.ceil(start / st) * st; t <= end; t += st) out.push({ t, label: fmtTime(t, "minute") });
    }
  } else if (span <= 75 * 86400) {
    const days = Math.ceil(span / 86400), k = [1, 2, 3, 7, 14].find((x) => days / x <= max) || 14;
    const d = new Date(start * 1000); d.setHours(0, 0, 0, 0); if (d.getTime() / 1000 < start) d.setDate(d.getDate() + 1);
    for (let i = 0; d.getTime() / 1000 <= end; i++, d.setDate(d.getDate() + 1)) if (i % k === 0) out.push({ t: d.getTime() / 1000, label: fmtTime(d.getTime() / 1000, "day") });
  } else {
    const d = new Date(start * 1000); d.setDate(1); d.setHours(0, 0, 0, 0); if (d.getTime() / 1000 < start) d.setMonth(d.getMonth() + 1);
    const months = Math.ceil(span / (30.4 * 86400)), k = [1, 2, 3, 6, 12].find((x) => months / x <= max) || 12;
    for (let i = 0; d.getTime() / 1000 <= end; i++, d.setMonth(d.getMonth() + 1)) if (i % k === 0) out.push({ t: d.getTime() / 1000, label: fmtTime(d.getTime() / 1000, "month") });
  }
  return out;
}
function emptyMsg(f, msg) { f.svg.append(el("svg:text", { class: "empty-msg", x: (f.W + f.L) / 2, y: (f.H - f.B) / 2, "text-anchor": "middle", text: msg })); }

function showTip(evt, head, rows) {
  const tip = $("#tip");
  tip.replaceChildren(el("div", { class: "h", text: head }), ...rows.map(([name, val, color]) =>
    el("div", { class: "r" }, el("span", {}, color ? el("i", { style: `background:${color}` }) : null, name), el("b", { text: val }))));
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let x = evt.clientX + 14, y = evt.clientY + 14;
  if (x + r.width > innerWidth - 8) x = evt.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = evt.clientY - r.height - 14;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
const hideTip = () => ($("#tip").hidden = true);

function topRounded(x, y, w, h, r) {
  r = Math.min(r, w / 2, h);
  if (r < 1) return `M${x},${y + h}V${y}H${x + w}V${y + h}Z`;
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function barChart(box, pts, o) {
  const f = frame(box), total = (p) => o.series.reduce((a, s) => a + (p[s.key] || 0), 0);
  const max = niceMax(Math.max(0, ...pts.map(total)));
  yAxis(f, max, (v) => (v ? o.fmt(v).replace(/\.0(?= )/, "") : "0"));
  if (!pts.some(total)) emptyMsg(f, "No data yet for this period");
  const band = (f.W - f.L - f.R) / Math.max(1, pts.length), bw = Math.max(1, Math.min(42, band * 0.72));
  const ph = f.H - f.T - f.B, gap = bw >= 6 ? 2 : 0;
  pts.forEach((p, i) => {
    const x = f.L + band * i + (band - bw) / 2;
    let y = f.H - f.B;
    const tot = total(p);
    o.series.forEach((s, si) => {
      const v = p[s.key] || 0; if (!v) return;
      const h = Math.max(1, (v / max) * ph);
      const isTop = o.series.slice(si + 1).every((s2) => !p[s2.key]);
      const hh = Math.max(1, h - (isTop ? 0 : gap));
      f.svg.append(el("svg:path", { d: isTop ? topRounded(x, y - h, bw, hh, bw >= 6 ? 4 : 0) : `M${x},${y - h + gap}h${bw}v${hh}h${-bw}z`, fill: s.color }));
      y -= h;
    });
    const hit = el("svg:rect", { x: f.L + band * i, y: f.T, width: band, height: ph, fill: "transparent", tabindex: tot ? 0 : null });
    const tipIt = (e) => showTip(e, fmtTime(p.t, o.unit, true), [...o.series.map((s) => [s.name, o.fmt(p[s.key] || 0), s.color]), ["Total", o.fmt(tot)]]);
    hit.addEventListener("pointermove", tipIt); hit.addEventListener("pointerleave", hideTip);
    hit.addEventListener("focus", () => { const r = hit.getBoundingClientRect(); tipIt({ clientX: r.left + r.width / 2, clientY: r.top + 40 }); });
    hit.addEventListener("blur", hideTip);
    f.svg.append(hit);
  });
  xLabels(f, pts.map((p) => p.t), (t, i) => f.L + band * i + band / 2, o.unit);
}

function lineChart(box, pts, o) {
  const f = frame(box);
  const vals = pts.flatMap((p) => o.series.map((s) => p[s.key])).filter((v) => v != null);
  const top = Math.max(0, ...vals), max = o.fixedMax && top <= o.fixedMax ? o.fixedMax : niceMax(top * 1.08);
  yAxis(f, max, (v) => o.fmt(v).replace(/\.0(?= |$)/, ""));
  if (!vals.length) { emptyMsg(f, "No data yet for this period"); return; }
  const span = (o.end - o.start) || 1;
  const X = (t) => f.L + ((t - o.start) / span) * (f.W - f.L - f.R);
  const Y = (v) => f.T + (f.H - f.T - f.B) * (1 - v / max);
  const step = pts.length > 1 ? Math.min(...pts.slice(1).map((p, i) => p.t - pts[i].t).filter((d) => d > 0)) : span;
  o.series.forEach((s) => {
    let d = "", prev = null;
    pts.forEach((p) => {
      const v = p[s.key];
      if (v == null) { prev = null; return; }
      const gapBreak = prev && !o.dots && p.t - prev.t > step * 1.5;
      d += (prev && !gapBreak ? "L" : "M") + X(p.t).toFixed(1) + "," + Y(v).toFixed(1);
      prev = p;
    });
    f.svg.append(el("svg:path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    if (o.dots || pts.filter((p) => p[s.key] != null).length < 3)
      pts.forEach((p) => p[s.key] != null && f.svg.append(el("svg:circle", { cx: X(p.t), cy: Y(p[s.key]), r: 4, fill: s.color, stroke: "var(--surface)", "stroke-width": 2 })));
  });
  for (const t of timeTicks(o.start, o.end, Math.max(2, Math.floor((f.W - f.L) / 95)))) {
    f.svg.append(el("svg:text", { x: X(t.t), y: f.H - 6, "text-anchor": "middle", text: t.label }));
  }
  const cross = el("svg:line", { class: "cross", y1: f.T, y2: f.H - f.B, visibility: "hidden" });
  const hit = el("svg:rect", { x: f.L, y: f.T, width: f.W - f.L - f.R, height: f.H - f.T - f.B, fill: "transparent" });
  f.svg.append(cross, hit);
  const withData = pts.filter((p) => o.series.some((s) => p[s.key] != null));
  hit.addEventListener("pointermove", (e) => {
    const r = f.svg.getBoundingClientRect(), x = ((e.clientX - r.left) / r.width) * f.W;
    let best = null, bd = Infinity;
    for (const p of withData) { const dd = Math.abs(X(p.t) - x); if (dd < bd) { bd = dd; best = p; } }
    if (!best) return;
    cross.setAttribute("x1", X(best.t)); cross.setAttribute("x2", X(best.t)); cross.setAttribute("visibility", "visible");
    showTip(e, fmtTime(best.t, o.unit === "x" ? "x" : o.unit, true),
      [...o.series.map((s) => [s.name, o.fmt(best[s.key]), s.color]), ...(o.extra ? o.extra(best) : [])]);
  });
  hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
}

/* ---------- hardware (on the Checks page) ---------- */
async function loadLaptop() {
  const box = $("#hw");
  let h; try { h = await api("/api/hardware"); } catch (e) { toast(e.message); return; }
  const kv = (pairs) => el("dl", { class: "kv" }, pairs.filter((p) => p[1] != null && p[1] !== "").flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)]));
  const cards = [el("div", { class: "card" }, el("h2", { text: "System" }), kv([["Model", h.model], ["Processor", h.cpu], ["Graphics", h.graphics.join(", ")], ["Memory", h.ram_gb + " GB"],
    ["System", h.os], ["Kernel", h.kernel], ["BIOS", h.bios], ...(h.thunderbolt_nvm.length ? [["Thunderbolt firmware", h.thunderbolt_nvm.join(", ")]] : [])]))];
  for (const b of h.batteries) {
    const health = b.wear_pct != null ? 100 - b.wear_pct : null;
    const meter = health != null ? el("div", {}, `${num(health)}% of original`, el("div", { class: "meter" },
      el("div", { style: `width:${health}%;background:${health < 65 ? "var(--bad)" : health < 80 ? "var(--warn)" : "var(--good)"}` }))) : "–";
    cards.push(el("div", { class: "card" }, el("h2", { text: b.label }), kv([["Charge", `${num(b.percent)}% · ${b.status}`], ["Health", meter],
      ["Capacity", `${b.full_wh} Wh (new: ${b.design_wh} Wh)`], ["Charge cycles", b.cycles], ["Charging stops at", b.limit_end != null ? b.limit_end + "%" : null],
      ["Power now", b.power_w ? b.power_w + " W" : null], ["Model", [b.maker, b.model].filter(Boolean).join(" ")]])));
  }
  for (const d of h.disks) {
    const ssd = !(d.rota === true || d.rota === "1" || d.rota === 1);
    cards.push(el("div", { class: "card" }, el("h2", { text: "Drive " + d.name }), kv([["Model", d.model || "–"], ["Size", d.size],
      ["Type", ssd ? "SSD (solid-state)" : "Hard disk (spinning)"], ["Connection", (d.tran || "").toUpperCase() || null]])));
  }
  box.replaceChildren(...cards);
  loadPower(); loadDrives();
}
$("#copy-report").addEventListener("click", async () => {
  const { text } = await api("/api/report");
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const t = el("textarea", {}, text); document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); }
  toast("Report copied. Paste it into a chat with Claude.");
});

/* ---------- settings ---------- */
function renderSettings() {
  const s = state.summary && state.summary.settings; if (!s) return;
  loadUpdate();
  $$("[data-set]").forEach((inp) => {
    const k = inp.dataset.set;
    if (inp.type === "checkbox") inp.checked = !!s[k]; else inp.value = String(s[k]);
  });
}
$$("[data-set]").forEach((inp) => inp.addEventListener("change", async () => {
  const k = inp.dataset.set, v = inp.type === "checkbox" ? inp.checked : "num" in inp.dataset ? Number(inp.value) : inp.value;
  try { state.summary.settings = await api("/api/settings", { [k]: v }); toast("Saved"); } catch (e) { toast(e.message); }
}));
$("#apply-limit").addEventListener("click", (e) => runFix(["battery_limit:" + $("[data-set=battery_limit]").value], e.currentTarget));
$("#themes-t").addEventListener("click", async () => {
  const open = $("#themes").hidden;
  showThemes(open);
  try { state.summary.settings = await api("/api/settings", { themes_open: open }); } catch (err) {}
});
$("#advanced").addEventListener("change", async (e) => {
  document.body.classList.toggle("advanced", e.target.checked);
  try { state.summary.settings = await api("/api/settings", { advanced: e.target.checked }); } catch (err) {}
  if (state.view === "usage") buildUsageControls();
  go(state.view);
});

/* ---------- internet per app ---------- */
async function loadApps(start, end, seq) {
  let d; try { d = await api(`/api/apps?start=${Math.floor(start)}&end=${Math.floor(end)}`); } catch (e) { return; }
  if (seq !== usageSeq) return;
  const card = $("#apps-card");
  card.hidden = false;
  setupAccurate(d);
  if (!d.items.length) {
    $("#apps-list").replaceChildren(el("p", { class: "muted", text: "No per-app data for this period yet. It is recorded from now on." }));
    $("#apps-note").textContent = ""; return;
  }
  const max = Math.max(...d.items.map((i) => i.rx + i.tx)) || 1;
  $("#apps-list").replaceChildren(...d.items.map((i) => el("div", { class: "bar-row" + (i.other ? " dim" : "") },
    el("span", { text: i.app, title: i.app }),
    el("div", { class: "track" }, el("div", { class: "fill", style: `width:${(100 * (i.rx + i.tx)) / max}%` })),
    el("span", { class: "n", text: fmtBytes(i.rx + i.tx), title: `${fmtBytes(i.rx)} down · ${fmtBytes(i.tx)} up` }))));
  $("#apps-note").textContent = (d.accurate ? "Counted exactly with NetHogs. “System:” entries are background services." :
    "“Not linked to an app” is mostly video calls, some streaming and system services. Press “Make accurate” to count those too.") +
    (d.since && d.since > start ? ` Recorded since ${fmtTime(d.since, "day", true)}.` : "");
}

/* ---------- clean-up (duplicates) ---------- */
const dupe = { sel: new Set(), timer: null, data: null };
const home = (p) => p.replace(/^\/(home\/[^/]+|root)(?=\/)/, "~");
const fname = (p) => p.slice(p.lastIndexOf("/") + 1);
async function loadDupes() {
  loadCaches();
  let d; try { d = await api("/api/dupes"); } catch (e) { toast(e.message); return; }
  renderDupes(d);
}
function renderDupes(d) {
  const running = !!d.running;
  $("#dupe-start").hidden = running; $("#dupe-stop").hidden = !running;
  $("#dupe-progress").hidden = !running;
  if (running) {
    const pct = d.to_hash ? Math.min(100, (100 * d.hashed) / d.to_hash) : 3;
    $("#dupe-bar").style.width = pct + "%";
    $("#dupe-bar").style.background = "var(--accent)";
    $("#dupe-stage").textContent = `${d.stage}… ${d.files.toLocaleString()} files looked at` +
      (d.stage === "Comparing photos" && d.img_total ? ` · ${d.img_done} of ${d.img_total} photos` : d.to_hash ? ` · ${Math.round(pct)}%` : "");
    refreshJobs(300);
    clearTimeout(dupe.timer); dupe.timer = setTimeout(() => state.view === "cleanup" && loadDupes(), 1000);
  }
  if (running || !d.groups) { if (!d.groups) { $("#dupe-card").hidden = $("#big-card").hidden = $("#cold-card").hidden = $("#sim-card").hidden = $("#junk-card").hidden = true; $("#dupe-tiles").replaceChildren(); } return; }
  if (dupe.data !== d.finished) { dupe.data = d.finished; autoSelect(d); }
  dupe.last = d;
  if (d.error) toast(d.error);
  const [wv, wu] = splitBytes(d.wasted || 0);
  $("#dupe-tiles").replaceChildren(tile("Space used by copies", wv, wu), tile("Files with copies", String(d.groups.length)),
    tile("Similar photos", String((d.similar || []).length), "", d.photos ? "groups" : "Photo check needs python3-pil"),
    tile("Files looked at", d.files.toLocaleString(), "", (d.took != null ? `in ${d.took} s · ` : "") + (d.finished ? ago(d.finished) : "")));
  $("#dupe-card").hidden = false;
  const box = $("#dupe-groups");
  const shown = d.groups.slice(0, 300);
  box.replaceChildren(...(shown.length ? shown.map((g) => el("div", { class: "dgroup" },
    el("div", { class: "dhead" }, el("b", { text: fname(g.files[0].path) }),
      el("span", { class: "muted small", text: `${g.files.length} copies · ${fmtBytes(g.size)} each` })),
    ...g.files.map((f, i) => {
      const cb = el("input", { type: "checkbox", "aria-label": "Select " + f.path });
      cb.checked = dupe.sel.has(f.path);
      cb.addEventListener("change", () => {
        if (cb.checked && g.files.every((x) => x.path === f.path || dupe.sel.has(x.path))) {
          cb.checked = false; toast("Keep at least one copy."); return;
        }
        cb.checked ? dupe.sel.add(f.path) : dupe.sel.delete(f.path); updateTrash();
      });
      return el("label", { class: "drow" }, cb, el("span", { class: "path", text: home(f.path), title: f.path }),
        el("span", { class: "muted small", text: fmtTime(f.mtime, "day", true) + (i === 0 ? " · oldest" : "") }), reveal(f.path));
    }))) : [el("p", { class: "muted", text: "No copies found. Nice and tidy." })]),
    ...(d.groups.length > 300 ? [el("p", { class: "muted small", text: `Showing the 300 biggest of ${d.groups.length}.` })] : []));
  renderSimilar(d);
  const cold = d.cold || [];
  $("#cold-card").hidden = !cold.length;
  $("#cold-total").textContent = cold.length ? `${fmtBytes(cold.reduce((a, c) => a + c.size, 0))} in ${cold.length} files` : "";
  $("#cold-list").replaceChildren(...cold.map((f) => {
    const cb = el("input", { type: "checkbox", "aria-label": "Select " + f.path }); cb.checked = moveSel.cold.has(f.path);
    cb.addEventListener("change", () => { cb.checked ? moveSel.cold.add(f.path) : moveSel.cold.delete(f.path); renderMoveBars(); });
    return el("label", { class: "drow cold" }, cb, el("span", { class: "path", text: home(f.path), title: f.path }),
      el("span", { class: "muted small", text: "last used " + fmtTime(f.used, "month", true) }), el("span", { class: "n", text: fmtBytes(f.size) }), reveal(f.path));
  }));
  const allBig = d.big || [];
  $("#big-card").hidden = !allBig.length;
  if (allBig.length) {
    const top = allBig[0], tiers = [["all", "All"], ["huge", "Huge"], ["very", "Very big"], ["big", "Big"]];
    $("#big-note").textContent = `Sized against your biggest file (${fmtBytes(top.size)}): Huge = over half its size, Very big = over a fifth, Big = over 5%. ` +
      `This adjusts by itself as your files change. ${allBig.length} files, ${fmtBytes(allBig.reduce((a, f) => a + f.size, 0))} in total.`;
    $("#big-chips").replaceChildren(...tiers.map(([k, name]) => {
      const n = k === "all" ? allBig.length : allBig.filter((f) => f.tier === k).length;
      return el("button", { class: "chip" + ((dupe.tier || "all") === k ? " on" : ""), text: `${name} (${n})`, disabled: !n,
        onclick: () => { dupe.tier = k; renderDupes(dupe.last); } });
    }));
  }
  const big = allBig.filter((f) => !dupe.tier || dupe.tier === "all" || f.tier === dupe.tier);
  $("#big-list").replaceChildren(...big.map((f) => {
    const cb = el("input", { type: "checkbox", "aria-label": "Select " + f.path });
    cb.checked = dupe.sel.has(f.path);
    cb.addEventListener("change", () => { cb.checked ? dupe.sel.add(f.path) : dupe.sel.delete(f.path); updateTrash(); });
    return el("label", { class: "brow" }, cb,
      el("span", { class: "bpath" }, el("span", { class: "path", text: home(f.path), title: f.path }),
        el("span", { class: "muted small", text: `${f.kind} · last used ${fmtTime(f.used, "month", true)}` })),
      el("span", { class: "rel", title: `${Math.round(f.rel * 100)}% of your biggest file` },
        el("span", { class: "relbar " + f.tier, style: `width:${Math.max(3, f.rel * 100)}%` })),
      el("span", { class: "tag tier-" + f.tier, text: f.tier_name }),
      el("span", { class: "n", text: fmtBytes(f.size) }), reveal(f.path));
  }));
  updateTrash();
  renderMoveBars();
}

/* move to another drive */
const moveSel = { cold: new Set() };
let driveList = null;
async function renderMoveBars() {
  if (driveList === null) { try { driveList = await api("/api/drives"); } catch (e) { driveList = []; } setTimeout(() => (driveList = null), 15000); }
  const d = dupe.last || {};
  const sizes = new Map([...(d.big || []), ...(d.cold || [])].map((f) => [f.path, f.size]));
  for (const bar of $$(".movebar")) {
    const which = bar.dataset.list;
    const sel = which === "cold" ? [...moveSel.cold] : [...dupe.sel].filter((p) => (d.big || []).some((f) => f.path === p));
    const usable = (driveList || []).filter((x) => x.writable);
    const extra = [];
    if (which === "cold") {
      const tb = el("button", { class: "btn small", disabled: !sel.length, text: sel.length ? `Move ${sel.length} to Trash` : "Move to Trash" });
      tb.addEventListener("click", async () => {
        tb.disabled = true;
        let r; try { r = await api("/api/dupes/trash", { paths: sel }); } catch (e) { toast(e.message); tb.disabled = false; return; }
        if (r.error) { toast(r.error); tb.disabled = false; return; }
        sel.forEach((p) => moveSel.cold.delete(p));
        toast(`${r.trashed} files moved to Trash · ${fmtBytes(r.freed)} freed`, 6000);
        renderDupes(r.status);
      });
      extra.push(tb);
    }
    if (!usable.length) {
      bar.replaceChildren(el("span", { class: "muted small", text: "Plug in or open your other drive (click it once in Files) to move files there." }),
        el("button", { class: "link small", text: "Look again", onclick: () => { driveList = null; renderMoveBars(); } }), ...extra);
      continue;
    }
    const pick = el("select", { "aria-label": "Drive" }, ...usable.map((x) => el("option", { value: x.path, text: `${x.name} (${fmtBytes(x.free)} free)` })));
    try { const last = localStorage.getItem("pulse.moveDest"); if (last && usable.some((x) => x.path === last)) pick.value = last; } catch (e) {}
    const total = sel.reduce((a, p) => a + (sizes.get(p) || 0), 0);
    const btn = el("button", { class: "btn small primary", disabled: !sel.length,
      text: sel.length ? `Move ${sel.length} (${fmtBytes(total)})` : "Move selected" });
    btn.addEventListener("click", async () => {
      try { localStorage.setItem("pulse.moveDest", pick.value); } catch (e) {}
      btn.disabled = true; btn.textContent = "Moving…";
      const j = await api("/api/dupes/move", { paths: sel, dest: pick.value });
      refreshJobs(300);
      const done = await waitJob(j.id, (x) => (btn.textContent = x.detail ? x.detail.slice(0, 40) : "Moving…"));
      const r = done && done.result;
      if (!r) toast(done && done.error ? "Not moved: " + done.error : "Move stopped");
      else toast(`${r.moved} file(s) moved · ${fmtBytes(r.bytes)} freed on the computer` + (r.failed ? ` · ${r.failed} failed` : "") + ". They're in “From laptop” on the drive.", 8000);
      sel.forEach((p) => { moveSel.cold.delete(p); dupe.sel.delete(p); });
      driveList = null; loadDupes();
    });
    bar.replaceChildren(el("span", { class: "muted small", text: "Move to" }), pick, btn, ...extra);
  }
}
const thumbCache = new Map();
async function thumbInto(img, path) {
  if (thumbCache.has(path)) { img.src = thumbCache.get(path); return; }
  try {
    const r = await fetch("/api/dupes/thumb?path=" + encodeURIComponent(path), { headers: { "X-Pulse-Token": TOKEN } });
    if (!r.ok) return;
    const u = URL.createObjectURL(await r.blob()); thumbCache.set(path, u); img.src = u;
  } catch (e) {}
}
const simSel = new Set();
function renderSimilar(d) {
  const sim = d.similar || [];
  $("#sim-card").hidden = !sim.length;
  $("#sim-groups").replaceChildren(...sim.slice(0, 150).map((g) => el("div", { class: "sgroup" }, ...g.files.map((f, i) => {
    const img = el("img", { alt: "", loading: "lazy", width: "120", height: "90" }); thumbInto(img, f.path);
    const cb = el("input", { type: "checkbox", "aria-label": "Select " + f.path }); cb.checked = simSel.has(f.path);
    cb.addEventListener("change", () => {
      if (cb.checked && g.files.every((x) => x.path === f.path || simSel.has(x.path))) { cb.checked = false; toast("Keep at least one."); return; }
      cb.checked ? simSel.add(f.path) : simSel.delete(f.path); updateSim(d);
    });
    return el("label", { class: "sitem" + (i === 0 ? " best" : "") }, img, el("span", { class: "sline" }, cb, el("span", { class: "small", text: fname(f.path), title: f.path })),
      el("span", { class: "muted small", text: `${f.dims} · ${fmtBytes(f.size)}` + (i === 0 ? " · best" : "") }), reveal(f.path));
  }))));
  const junk = [...(d.empty || []).map((p) => [p, "Empty folder"]), ...(d.broken || []).map((p) => [p, "Broken shortcut"])];
  $("#junk-card").hidden = !junk.length;
  $("#junk-list").replaceChildren(...junk.slice(0, 300).map(([p, kind]) => {
    const cb = el("input", { type: "checkbox", "aria-label": "Select " + p }); cb.checked = simSel.has(p);
    cb.addEventListener("change", () => { cb.checked ? simSel.add(p) : simSel.delete(p); updateSim(d); });
    return el("label", { class: "drow" }, cb, el("span", { class: "path", text: home(p), title: p }), el("span", { class: "muted small", text: kind }));
  }));
  updateSim(d);
}
function updateSim(d) {
  const simPaths = new Set((d.similar || []).flatMap((g) => g.files.map((f) => f.path)));
  const s = [...simSel].filter((p) => simPaths.has(p)), j = [...simSel].filter((p) => !simPaths.has(p));
  const sizes = new Map((d.similar || []).flatMap((g) => g.files.map((f) => [f.path, f.size])));
  $("#sim-trash").disabled = !s.length; $("#sim-trash").textContent = s.length ? `Move ${s.length} to Trash (frees ${fmtBytes(s.reduce((a, p) => a + (sizes.get(p) || 0), 0))})` : "Move to Trash";
  $("#junk-trash").disabled = !j.length; $("#junk-trash").textContent = j.length ? `Move ${j.length} to Trash` : "Move to Trash";
}
async function trashSim(paths, btn) {
  if (!paths.length) return; btn.disabled = true;
  const r = await api("/api/dupes/trash", { paths });
  if (r.error) { toast(r.error); btn.disabled = false; return; }
  paths.forEach((p) => simSel.delete(p)); toast(`${r.trashed} moved to Trash` + (r.freed ? ` · ${fmtBytes(r.freed)} freed` : ""));
  renderDupes(r.status);
}
$("#sim-auto").addEventListener("click", () => { (dupe.last.similar || []).forEach((g) => g.files.slice(1).forEach((f) => simSel.add(f.path))); renderSimilar(dupe.last); });
$("#sim-trash").addEventListener("click", (e) => { const sp = new Set((dupe.last.similar || []).flatMap((g) => g.files.map((f) => f.path))); trashSim([...simSel].filter((p) => sp.has(p)), e.currentTarget); });
$("#junk-trash").addEventListener("click", (e) => { const sp = new Set((dupe.last.similar || []).flatMap((g) => g.files.map((f) => f.path))); trashSim([...simSel].filter((p) => !sp.has(p)), e.currentTarget); });
function reveal(path) {
  return el("button", { class: "link small", text: "Show in folder", onclick: (e) => {
    e.preventDefault(); api("/api/dupes/reveal", { path }).catch((err) => toast(err.message)); } });
}
async function startScan(path) {
  dupe.sel.clear(); simSel.clear(); dupe.data = null;
  const r = await api("/api/dupes/scan", { path, min_size: Number($("#dupe-min").value), hidden: $("#dupe-hidden").checked });
  if (r.error) toast(r.error);
  renderDupes(r);
}
function autoSelect(d) {
  dupe.sel.clear();
  for (const g of d.groups || []) g.files.slice(1).forEach((f) => dupe.sel.add(f.path));
}
function selSize(paths) {
  const d = dupe.last || {}; let n = 0;
  const sizes = new Map(); (d.groups || []).forEach((g) => g.files.forEach((f) => sizes.set(f.path, g.size)));
  (d.big || []).forEach((f) => sizes.set(f.path, f.size));
  paths.forEach((p) => (n += sizes.get(p) || 0));
  return n;
}
function updateTrash() {
  setTimeout(renderMoveBars, 0);
  const d = dupe.last || {};
  const inGroups = new Set((d.groups || []).flatMap((g) => g.files.map((f) => f.path)));
  const g = [...dupe.sel].filter((p) => inGroups.has(p)), b = [...dupe.sel].filter((p) => !inGroups.has(p));
  const btn = $("#dupe-trash"), bb = $("#big-trash");
  btn.disabled = !g.length; btn.textContent = g.length ? `Move ${g.length} to Trash (frees ${fmtBytes(selSize(g))})` : "Move to Trash";
  bb.disabled = !b.length; bb.textContent = b.length ? `Move ${b.length} to Trash (frees ${fmtBytes(selSize(b))})` : "Move to Trash";
}
async function trashSel(paths, btn) {
  if (!paths.length) return;
  btn.disabled = true;
  let r; try { r = await api("/api/dupes/trash", { paths }); } catch (e) { toast(e.message); btn.disabled = false; return; }
  if (r.error) { toast(r.error); btn.disabled = false; return; }
  paths.forEach((p) => dupe.sel.delete(p));
  toast(`${r.trashed} files moved to Trash · ${fmtBytes(r.freed)} freed` + (r.failed ? ` · ${r.failed} couldn't be moved` : ""), 6000);
  renderDupes(r.status);
}
$("#dupe-start").addEventListener("click", () => startScan($("#dupe-root").value));
$("#dupe-stop").addEventListener("click", async () => renderDupes(await api("/api/dupes/cancel", {})));
$("#dupe-trash").addEventListener("click", (e) => {
  const inGroups = new Set((dupe.last.groups || []).flatMap((g) => g.files.map((f) => f.path)));
  trashSel([...dupe.sel].filter((p) => inGroups.has(p)), e.currentTarget);
});
$("#big-trash").addEventListener("click", (e) => {
  const inGroups = new Set((dupe.last.groups || []).flatMap((g) => g.files.map((f) => f.path)));
  trashSel([...dupe.sel].filter((p) => !inGroups.has(p)), e.currentTarget);
});
$("#dupe-none").addEventListener("click", () => { dupe.sel.clear(); renderDupes(dupe.last); });
$("#dupe-auto").addEventListener("click", () => { autoSelect(dupe.last); renderDupes(dupe.last); });

/* ---------- network ---------- */
async function loadNetwork() {
  let d; try { d = await api("/api/network"); } catch (e) { toast(e.message); return; }
  const t = $("#net-tiles"); t.replaceChildren();
  if (!d.route) { t.append(tile("Connection", "Offline")); }
  else {
    t.append(tile("Connection", d.route.kind));
    if (d.wifi) t.append(tile("Wi-Fi signal", num(d.wifi.signal), "%", [d.wifi.band, d.wifi.signal < 40 ? "Weak: move closer" : d.wifi.signal < 60 ? "OK" : "Good"].filter(Boolean).join(" · ")));
    t.append(tile("Router reply", d.route.ping != null ? num(d.route.ping, 1) : "No reply", d.route.ping != null ? "ms" : "", d.route.ping != null ? (d.route.ping < 10 ? "Good" : "Slow") : ""));
    $("#router-open").hidden = false;
    $("#router-open").onclick = () => api("/api/open", { url: "http://" + d.route.gateway }).catch((e) => toast(e.message));
  }
  loadConnections();
  const online = d.devices.filter((x) => x.online);
  if (d.last_scan) t.append(tile("Devices online", String(online.length), "", `${d.devices.filter((x) => x.new).length || "No"} new this week`));
  $("#net-last").textContent = d.last_scan ? "Checked " + ago(d.last_scan) + (d.home ? " · auto-checks on" : "") : "";
  const box = $("#net-devices");
  if (!d.devices.length) { box.replaceChildren(el("p", { class: "muted", text: "Press “Check who's connected” to see the devices on your network." })); return; }
  box.replaceChildren(el("div", { class: "table-wrap" }, el("table", { class: "devs" },
    el("thead", {}, el("tr", {}, ["", "Name", "Maker", "Address", "Last seen", ""].map((c) => el("th", { text: c })))),
    el("tbody", {}, d.devices.map((x) => {
      const name = x.label || x.name || (x.router ? "Router" : x.this ? "This computer" : "Unknown device");
      const nameCell = el("td", {}, el("b", { text: name }), x.new ? el("span", { class: "tag new", text: "new" }) : null,
        x.router ? el("span", { class: "tag", text: "router" }) : null, x.this ? el("span", { class: "tag", text: "this computer" }) : null);
      const ren = el("button", { class: "link", text: "Rename", onclick: () => {
        const inp = el("input", { type: "text", value: x.label || "", placeholder: name, maxlength: "60" });
        const save = async () => { await api("/api/network/label", { mac: x.mac, label: inp.value }); loadNetwork(); };
        inp.addEventListener("keydown", (e) => e.key === "Enter" && save());
        nameCell.replaceChildren(inp, el("button", { class: "link", text: "Save", onclick: save })); inp.focus();
      } });
      return el("tr", { class: x.online ? "" : "off" },
        el("td", {}, el("span", { class: "dot " + (x.online ? "on" : ""), title: x.online ? "Online" : "Offline" })),
        nameCell, el("td", { class: "muted", text: x.vendor || "–" }),
        el("td", { class: "mono", text: x.ip + (document.body.classList.contains("advanced") ? "  " + x.mac : "") }),
        el("td", { class: "muted", text: x.online ? "now" : ago(x.last_seen) }), el("td", {}, ren));
    })))));
}
async function loadConnections() {
  let d; try { d = await api("/api/connections"); } catch (e) { return; }
  const o = d.opensnitch, btns = $("#osn-btns"), txt = $("#osn-text");
  const pw = (label, action, cls = "btn small") => { const b = el("button", { class: cls }, label + " ", el("span", { class: "tag", text: "password" }));
    b.addEventListener("click", async () => { await runFix([action], b); loadConnections(); }); return b; };
  if (!o.installed) {
    btns.replaceChildren(pw("Install OpenSnitch", "install_opensnitch", "btn small primary"));
    txt.textContent = "Pulse lists which internet services each app talks to. To also block an app, install OpenSnitch (open-source app firewall). It starts in quiet mode: everything is allowed, no pop-ups.";
  } else {
    btns.replaceChildren(el("button", { class: "btn small primary", text: "Open OpenSnitch", onclick: async () => { const r = await api("/api/opensnitch/open", {}); toast(r.detail); } }),
      o.running ? pw("Turn off", "opensnitch_off") : pw("Turn on", "opensnitch_on"));
    txt.textContent = (o.running ? "OpenSnitch is on (quiet mode). " : "OpenSnitch is off. ") +
      "To block an app, open OpenSnitch and add a Deny rule for it. While its window is open it asks about new connections; if you don't answer, the connection is allowed.";
  }
  const box = $("#conn-list");
  if (!d.apps.length) { box.replaceChildren(el("p", { class: "muted", text: "Nothing recorded yet. This fills in as you use the internet." })); return; }
  box.replaceChildren(...d.apps.map((a) => el("details", { class: "conn" },
    el("summary", {}, el("b", { text: a.app }), a.new_app ? el("span", { class: "tag new", text: "new app" }) : null,
      el("span", { class: "muted small", text: `${a.places.length} ${a.places.length === 1 ? "service" : "services"}` })),
    el("div", { class: "places" }, ...a.places.map((p) => el("span", { class: "place", title: `${p.count} address${p.count > 1 ? "es" : ""}` },
      p.name, p.owner ? el("span", { class: "muted", text: " · " + p.owner }) : null, p.new ? el("span", { class: "tag new", text: "new" }) : null))))));
}

$("#net-scan").addEventListener("click", async (e) => {
  const b = e.currentTarget; b.disabled = true; b.textContent = "Checking… (about 10 s)";
  try {
    const j = await api("/api/network/scan", {}); const done = await waitJob(j.id); const r = (done && done.result) || {};
    if (r.error || (done && done.error)) toast(r.error || done.error); else toast(`Found ${r.found} devices`);
  } catch (err) { toast(err.message); }
  b.disabled = false; b.textContent = "Check who's connected"; loadNetwork();
});

/* ---------- home server ---------- */
const SRV_KINDS = [["light", "Lights"], ["switch", "Switches"], ["input_boolean", "Switches"], ["fan", "Fans"],
  ["cover", "Blinds & doors"], ["lock", "Locks"], ["media_player", "Speakers & TVs"], ["scene", "Scenes"],
  ["script", "Scripts"], ["automation", "Automations"], ["button", "Buttons"], ["input_button", "Buttons"]];
const srvKind = (d) => (SRV_KINDS.find((k) => k[0] === d) || [d, d])[1];
const srv = { data: null, kind: "All" };

async function loadServer() {
  const s = state.summary.settings;
  $("#srv-host").value = s.server_host || "";
  $("#srv-photos-url").value = s.photos_url || "";
  $("#srv-photos").hidden = !s.photos_url;
  $("#srv-photos").onclick = () => api("/api/open", { url: s.photos_url }).catch((e) => toast(e.message));
  const box = $("#srv-status");
  box.replaceChildren(el("span", { class: "muted", text: "Checking…" }));
  const [net, d] = await Promise.all([api("/api/network").then((x) => x.server).catch(() => null), api("/api/server").catch((e) => ({ error: e.message }))]);
  if (net) {
    $("#srv-open").hidden = !net.online;
    $("#srv-open").onclick = () => api("/api/open", { url: net.url }).catch((e) => toast(e.message));
    box.replaceChildren(!net.configured ? el("span", { class: "muted", text: "Add your server's address below." }) :
      net.online ? el("span", {}, icon("ok"), ` Online · answered in ${num(net.ms)} ms` + (d && d.name ? ` · ${d.name}` : "")) :
        el("span", {}, icon("info"), " Not found (switched off, or you're away from home without Tailscale)"));
  }
  srv.data = d;
  $("#srv-connect").hidden = !!(d && d.has_token);
  const err = $("#srv-error");
  err.hidden = !(d && d.has_token && d.error);
  if (!err.hidden) err.replaceChildren(el("p", { style: "margin:0" }, icon("warn"), " " + d.error));
  $("#srv-body").hidden = !(d && d.connected);
  if (d && d.connected) renderServer();
}

function renderServer() {
  const d = srv.data, h = d.health;
  const pct = (v) => (v == null ? "–" : num(v));
  const tiles = [];
  if (h.monitor) {
    tiles.push(tile("Processor", pct(h.cpu), "%"), tile("Memory", pct(h.mem), "%"),
      tile("Disk", pct(h.disk), "%", h.free && h.free.value != null ? `${num(h.free.value, 1)} ${h.free.unit} free` : null));
    if (h.temp != null) tiles.push(tile("Temperature", num(h.temp), "°C"));
  }
  if (h.boot) { const t = Date.parse(h.boot) / 1000; if (t) tiles.push(tile("Up for", ago(t).replace(" ago", ""), null, "since the last restart")); }
  tiles.push(tile("Home Assistant", d.version || "–", null, d.updates.length ? `${d.updates.length} update(s) waiting` : "up to date"));
  $("#srv-tiles").replaceChildren(...tiles);
  $("#srv-monitor-tip").hidden = h.monitor;
  $("#srv-backup").hidden = !d.hassio;

  $("#srv-updates-card").hidden = !d.updates.length;
  $("#srv-updates").replaceChildren(...d.updates.map((u) => el("div", { class: "kdc-row" },
    el("span", { style: "flex:1" }, el("b", { text: u.name }), el("span", { class: "muted", text: ` ${u.from || "?"} → ${u.to || "?"}` })),
    u.busy ? el("span", { class: "muted", text: "Installing…" }) :
      el("button", { class: "btn small", onclick: (e) => srvCall("update", "install", u.id, e.currentTarget, `Install the ${u.name} update now?`) }, "Install"))));

  const kinds = ["All", ...new Set(d.controls.map((c) => srvKind(c.domain)))];
  if (!kinds.includes(srv.kind)) srv.kind = "All";
  $("#srv-kinds").replaceChildren(...kinds.map((k) => el("button", { class: "chip" + (k === srv.kind ? " on" : ""), onclick: () => { srv.kind = k; renderServer(); } }, k)));
  renderControls();
  $("#srv-count").textContent = d.controls.length ? `${d.controls.length} switches and buttons` : "none yet";

  $("#srv-sensors-card").hidden = !d.sensors.length;
  $("#srv-sensors").replaceChildren(...d.sensors.map((x) => {
    const n = Number(x.state);
    const v = x.state === "unknown" ? "–" : isFinite(n) && x.state !== "" ? num(n, Math.abs(n) < 10 && n % 1 ? 1 : 0) : x.state;
    const t = tile(x.name, v, x.unit || null);
    if (x.alert) t.style.borderColor = "var(--bad)";
    return t;
  }));
}

function renderControls() {
  const q = $("#srv-search").value.trim().toLowerCase();
  const list = srv.data.controls.filter((c) => (srv.kind === "All" || srvKind(c.domain) === srv.kind) && (!q || c.name.toLowerCase().includes(q)));
  const box = $("#srv-controls");
  if (!srv.data.controls.length) { box.replaceChildren(el("p", { class: "muted", text: "No devices yet. Add some in Home Assistant and they show up here." })); return; }
  if (!list.length) { box.replaceChildren(el("p", { class: "muted", text: "Nothing matches." })); return; }
  box.replaceChildren(...list.slice(0, 200).map(controlRow));
  if (list.length > 200) box.append(el("p", { class: "muted small", text: `Showing 200 of ${list.length}. Type to find the rest.` }));
}

function controlRow(c) {
  const on = ["on", "open", "unlocked", "playing"].includes(c.state);
  const b = (label, svc, ask) => el("button", { class: "btn small", onclick: (e) => srvCall(c.domain, svc, c.id, e.currentTarget, ask) }, label);
  let stateText = { on: "On", off: "Off", open: "Open", closed: "Closed", opening: "Opening…", closing: "Closing…",
    locked: "Locked", unlocked: "Unlocked", playing: "Playing", paused: "Paused", idle: "Idle", unknown: "" }[c.state];
  if (stateText === undefined) stateText = c.state;
  const acts = [];
  switch (c.domain) {
    case "light": case "switch": case "input_boolean": case "fan":
      acts.push(b(on ? "Turn off" : "Turn on", on ? "turn_off" : "turn_on")); break;
    case "automation":
      stateText = on ? "Active" : "Paused";
      acts.push(b("Run now", "trigger"), b(on ? "Pause" : "Resume", on ? "turn_off" : "turn_on")); break;
    case "scene": case "script": stateText = ""; acts.push(b("Run", "turn_on")); break;
    case "button": case "input_button": stateText = ""; acts.push(b("Press", "press")); break;
    case "cover": acts.push(b("Open", "open_cover"), b("Stop", "stop_cover"), b("Close", "close_cover")); break;
    case "lock": acts.push(c.state === "locked" ? b("Unlock", "unlock", `Unlock ${c.name}?`) : b("Lock", "lock")); break;
    case "media_player":
      acts.push(b(c.state === "playing" ? "Pause" : "Play", "media_play_pause"), b(c.state === "off" ? "Turn on" : "Turn off", c.state === "off" ? "turn_on" : "turn_off")); break;
  }
  const hasDot = !["scene", "script", "button", "input_button"].includes(c.domain);
  return el("div", { class: "kdc-row" },
    hasDot ? el("span", { class: "dot" + (on ? " on" : "") }) : null,
    el("span", { style: "flex:1;min-width:0" }, c.name, srv.kind === "All" ? el("span", { class: "muted small", text: "  " + srvKind(c.domain) }) : null),
    stateText ? el("span", { class: "muted", text: stateText }) : null,
    el("span", { class: "btns", style: "margin:0" }, ...acts));
}

async function srvCall(domain, service, entity, btn, ask) {
  if (ask && !confirm(ask)) return;
  if (btn) btn.disabled = true;
  try {
    const r = await api("/api/server/call", entity ? { domain, service, entity_id: entity } : { domain, service });
    toast(r.ok ? (r.detail === "Done" ? "Done" : r.detail) : r.detail);
  } catch (e) { toast(e.message); }
  if (btn) btn.disabled = false;
  setTimeout(async () => {
    try {
      const d = await api("/api/server");
      if (!d.connected) return;
      srv.data = homeSrv.data = d;
      if (state.view === "server") renderServer();
      if (state.view === "home") renderUpdates();
    } catch (e) {}
  }, 900);
}

$("#srv-search").addEventListener("input", () => srv.data && srv.data.connected && renderControls());
$("#srv-refresh").addEventListener("click", loadServer);
$("#srv-token-save").addEventListener("click", async (e) => {
  const b = e.currentTarget; b.disabled = true;
  try {
    const r = await api("/api/server/connect", { token: $("#srv-token").value });
    toast(r.detail); if (r.ok) { $("#srv-token").value = ""; loadServer(); }
  } catch (err) { toast(err.message); }
  b.disabled = false;
});
$("#srv-restart").addEventListener("click", (e) => srvCall("homeassistant", "restart", null, e.currentTarget,
  "Restart Home Assistant? Your devices keep working, but automations pause for a minute or two."));
$("#srv-backup").addEventListener("click", (e) => srvCall("hassio", "backup_full", null, e.currentTarget,
  "Make a full backup now? It takes a few minutes and is saved on the server."));
$("#srv-forget").addEventListener("click", async () => {
  if (!confirm("Remove Pulse's key? You can paste a new one any time.")) return;
  try { await api("/api/server/disconnect", {}); toast("Disconnected"); loadServer(); } catch (e) { toast(e.message); }
});
$("#srv-host").addEventListener("change", async (e) => {
  try { state.summary.settings = await api("/api/settings", { server_host: e.target.value.trim() }); loadServer(); } catch (err) { toast(err.message); }
});
$("#srv-photos-url").addEventListener("change", async (e) => {
  const v = e.target.value.trim();
  if (v && !/^https?:\/\//.test(v)) { toast("Start the address with http:// or https://"); return; }
  try { state.summary.settings = await api("/api/settings", { photos_url: v }); toast("Saved"); loadServer(); } catch (err) { toast(err.message); }
});

/* ---------- toolbox ---------- */
async function loadToolbox() {
  const ph = $("#tb-phones");
  ph.replaceChildren(el("p", { class: "muted", text: "Looking for phones…" }));
  let d; try { d = await api("/api/toolbox"); } catch (e) { toast(e.message); return; }
  const inst = $("#tb-install"); inst.replaceChildren();
  if (!d.tools.adb || !d.tools.iphone || !d.tools.scrcpy) {
    const b = el("button", { class: "btn primary" }, "Install phone tools ", el("span", { class: "tag", text: "password" }));
    b.addEventListener("click", async () => { await runFix(["install_phone_tools"], b); loadToolbox(); });
    inst.append(el("div", { class: "card banner" }, el("div", {}, el("b", { text: "One-time setup" }),
      el("p", { class: "muted small", text: "Installs the open-source tools for Android (adb, scrcpy) and iPhone (libimobiledevice). About 20 MB." })), b));
  }
  const cards = [];
  for (const p of d.android) {
    const act = (a, label, cls = "btn small") => el("button", { class: cls, text: label, onclick: async (e) => {
      if (a.startsWith("reboot") && !confirm("Restart the phone?")) return;
      const r = await api("/api/toolbox/action", { kind: "android", id: p.serial, action: a }); toast(r.detail);
    } });
    if (p.state !== "device") {
      cards.push(el("div", { class: "card" }, el("h2", { text: p.model }), el("p", {}, icon("info"),
        p.state === "unauthorized" ? " Unlock the phone and tap “Allow” on “Allow USB debugging?”, then press Look again." : ` Phone is in ${p.state} mode.`)));
      continue;
    }
    const kv = [["Android", [p.android, p.rom].filter(Boolean).join(" · ")], ["Battery", p.battery != null ? `${p.battery}%` + (p.battery_temp ? ` · ${num(p.battery_temp)} °C` : "") : null],
      ["Free space", p.storage_free ? `${fmtBytes(p.storage_free)} of ${fmtBytes(p.storage_total)}` : null], ["TV remote (IR)", p.ir_blaster ? "Yes" : "No"]];
    cards.push(el("div", { class: "card" }, el("div", { class: "card-h" }, el("h2", { text: `${p.maker || ""} ${p.model}`.trim() })),
      el("dl", { class: "kv" }, kv.filter((x) => x[1]).flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })])),
      el("div", { class: "btns" }, act("mirror", "Show phone screen here", "btn small primary"), act("backup_photos", "Copy photos here"),
        el("span", { class: "adv-only btns" }, act("reboot", "Restart"), act("reboot_recovery", "Restart to recovery"), act("reboot_bootloader", "Restart to bootloader")))));
  }
  for (const p of d.iphones) {
    cards.push(el("div", { class: "card" }, el("h2", { text: p.model || "iPhone" }),
      p.state !== "ok" ? el("p", {}, icon("info"), " Unlock the iPhone and tap “Trust”, then press Look again.") :
        el("div", {}, el("dl", { class: "kv" }, el("dt", { text: "iOS" }), el("dd", { text: p.ios || "–" }), el("dt", { text: "Battery" }), el("dd", { text: p.battery != null ? p.battery + "%" : "–" })),
          el("div", { class: "btns" }, el("button", { class: "btn small primary", text: "Back up iPhone here", onclick: async () => {
            const r = await api("/api/toolbox/action", { kind: "iphone", id: p.udid, action: "backup" }); toast(r.detail); } })))));
  }
  if (!cards.length) cards.push(el("div", { class: "card" }, el("h2", { text: "No phone connected" }), el("ol", { class: "steps" },
    el("li", { text: "Android: Settings → About phone → tap “Build number” 7 times." }),
    el("li", { text: "Then Settings → System → Developer options → turn on “USB debugging”." }),
    el("li", { text: "Plug the phone in with a USB cable that carries data, unlock it, and tap “Allow”." }),
    el("li", { text: "iPhone: plug it in, unlock it and tap “Trust”." }))));
  ph.replaceChildren(...cards);
  loadKdc();
  const irPhones = d.android.filter((p) => p.ir_blaster);
  $("#tb-ir").textContent = irPhones.length ? `Connected phone with IR: ${irPhones.map((p) => p.model).join(", ")}` : "";
  const adv = document.body.classList.contains("advanced");
  const usb = d.usb.filter((u) => adv || !u.builtin);
  $("#tb-usb").replaceChildren(...(usb.length ? usb.map((u) => el("div", { class: "drow" }, el("span", { text: u.name }),
    adv ? el("span", { class: "muted small mono", text: u.id }) : null)) : [el("p", { class: "muted", text: "Nothing extra plugged in." })]));
}
$("#tb-refresh").addEventListener("click", loadToolbox);

/* ---------- KDE Connect ---------- */
async function loadKdc() {
  let d; try { d = await api("/api/kdeconnect"); } catch (e) { return; }
  const btns = $("#kdc-btns"), body = $("#kdc-body");
  if (!d.installed) {
    const b = el("button", { class: "btn primary" }, "Install KDE Connect ", el("span", { class: "tag", text: "password" }));
    b.addEventListener("click", async () => { toast("Installing… this can take a few minutes.", 8000); await runFix(["install_kdeconnect"], b); loadKdc(); });
    btns.replaceChildren(b);
    body.replaceChildren(el("p", { class: "muted small", text: "Then install KDE Connect on the phone (F-Droid or Play Store). About 150 MB on the computer." }));
    return;
  }
  const kact = (id, action) => async () => { const r = await api("/api/kdeconnect", { id, action }); toast(r.detail); };
  btns.replaceChildren(el("button", { class: "btn small", text: "Open KDE Connect", onclick: kact("", "open") }));
  if (!d.devices.length) {
    body.replaceChildren(el("ol", { class: "steps" }, el("li", { text: "Install KDE Connect on the phone (F-Droid or Play Store) and open it." }),
      el("li", { text: "Make sure phone and computer are on the same Wi-Fi." }), el("li", { text: "Press “Look again” above. The phone shows up here." })));
    return;
  }
  body.replaceChildren(...d.devices.map((x) => el("div", { class: "kdc-row" }, el("span", { class: "dot " + (x.online ? "on" : ""), title: x.online ? "Reachable" : "Not reachable" }),
    el("b", { text: x.name }), el("span", { class: "muted small", text: !x.online ? "not reachable" : x.paired ? "connected" : "not paired" }),
    el("div", { class: "right" }, ...(x.online && x.paired ? [el("button", { class: "btn small", text: "Ring phone", onclick: kact(x.id, "ring") }),
      el("button", { class: "btn small", text: "Send a message", onclick: kact(x.id, "ping") })] :
      x.online ? [el("button", { class: "btn small primary", text: "Pair", onclick: kact(x.id, "pair") })] : [])))));
}

/* ---------- app caches (BleachBit) ---------- */
async function loadCaches() {
  let d; try { d = await api("/api/caches"); } catch (e) { return; }
  const btns = $("#cache-btns"), st = $("#cache-status");
  if (!d.installed) {
    const b = el("button", { class: "btn" }, "Install BleachBit ", el("span", { class: "tag", text: "password" }));
    b.addEventListener("click", async () => { await runFix(["install_bleachbit"], b); loadCaches(); });
    btns.replaceChildren(b); st.textContent = ""; return;
  }
  const run = (clean) => async () => { const r = await api("/api/caches", { clean }); if (r.error) toast(r.error, 6000); loadCaches(); };
  btns.replaceChildren(el("button", { class: "btn", text: "Check size", onclick: run(false), disabled: d.running }),
    el("button", { class: "btn primary", text: "Clear caches", onclick: run(true), disabled: d.running }));
  if (d.running) { st.textContent = d.mode === "clean" ? "Clearing…" : "Measuring…"; setTimeout(() => state.view === "cleanup" && loadCaches(), 1500); return; }
  const parts = [];
  if (d.error) parts.push("BleachBit reported a problem: " + d.error);
  else if (d.freed != null) parts.push(`Done: ${fmtBytes(d.freed)} freed.`);
  else if (d.size != null) parts.push(`${fmtBytes(d.size)} can be freed.`);
  if (d.browsers_open && d.browsers_open.length) parts.push(`Close ${d.browsers_open.join(", ")} before clearing.`);
  st.textContent = parts.join(" ");
}
$("#baobab-btn").addEventListener("click", (e) => runFix(["open:baobab-home"], e.currentTarget));


/* ---------- running jobs (multitasking) ---------- */
let jobsTimer;
async function refreshJobs(delay) {
  clearTimeout(jobsTimer);
  if (delay) { jobsTimer = setTimeout(() => refreshJobs(), delay); return; }
  let list = [];
  try { list = await api("/api/jobs"); } catch (e) {}
  const box = $("#jobs"), running = list.filter((j) => j.state === "running");
  box.hidden = !list.length;
  $("#jobs-list").replaceChildren(...list.map((j) => el("div", { class: "job " + j.state },
    el("div", { class: "job-t" }, el("span", { text: j.label }),
      j.state === "running" && (typeof j.id === "number" || j.cancel) ? el("button", { class: "link small", text: "Stop", onclick: async () => {
        await api(j.cancel || "/api/jobs/cancel", { id: j.id }); refreshJobs(300); } }) :
        el("span", { class: "muted small", text: j.state === "done" ? "done" : j.state === "running" ? "" : j.state })),
    j.state === "running" ? el("div", { class: "jbar" + (j.progress == null ? " ind" : "") }, el("div", { style: `width:${j.progress == null ? 35 : Math.round(j.progress * 100)}%` })) : null,
    j.detail && j.state === "running" ? el("div", { class: "muted small job-d", text: j.detail }) : null)));
  jobsTimer = setTimeout(() => refreshJobs(), running.length ? 1500 : 10000);
}
async function waitJob(id, onTick) {
  for (;;) {
    await new Promise((r) => setTimeout(r, 700));
    let list; try { list = await api("/api/jobs"); } catch (e) { continue; }
    const j = list.find((x) => x.id === id);
    if (!j) return null;
    if (onTick) onTick(j);
    if (j.state !== "running") { refreshJobs(200); return j; }
  }
}

/* ---------- live view ---------- */
const liveHist = { cpu: [], mem: [], rx: [], tx: [], rd: [], wr: [] };
const liveSt = { paused: false, sort: "cpu", timer: null, last: null };
function spark(vals, max, color) {
  const W = 120, H = 30, n = 60;
  const m = max || Math.max(1, ...vals);
  const pts = vals.map((v, i) => `${(W * (n - vals.length + i)) / (n - 1)},${H - 1 - (H - 2) * Math.min(1, v / m)}`).join(" ");
  return el("svg:svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", preserveAspectRatio: "none" },
    el("svg:polyline", { points: pts, fill: "none", stroke: color, "stroke-width": "1.6", "vector-effect": "non-scaling-stroke" }));
}
const rate = (b) => fmtBytes(b) + "/s";
function liveTile(k, v, sub, sparkEl) {
  return el("div", { class: "tile live" }, el("div", { class: "k", text: k }), el("div", { class: "v", text: v }),
    sub ? el("div", { class: "s", text: sub }) : null, sparkEl || null);
}
async function loadLive() {
  clearTimeout(liveSt.timer);
  if (state.view !== "usage" || !state.now) return;
  if (!liveSt.paused && document.visibilityState === "visible") {
    let d; try { d = await api("/api/live"); } catch (e) { liveSt.timer = setTimeout(loadLive, 2000); return; }
    liveSt.last = d;
    const push = (k, v) => { liveHist[k].push(v); if (liveHist[k].length > 60) liveHist[k].shift(); };
    push("cpu", d.cpu.total); push("mem", d.mem.total ? (100 * d.mem.used) / d.mem.total : 0);
    push("rx", d.net.rx); push("tx", d.net.tx); push("rd", d.disk.read); push("wr", d.disk.write);
    renderLive();
  }
  liveSt.timer = setTimeout(loadLive, 1000);
}
function renderLive() {
  const d = liveSt.last; if (!d) return;
  const netMax = Math.max(1, ...liveHist.rx, ...liveHist.tx), dMax = Math.max(1, ...liveHist.rd, ...liveHist.wr);
  const dual = (a, b, max) => { const s = spark(a, max, "var(--s1)"); s.append(spark(b, max, "var(--s2)").firstChild); return s; };
  $("#live-tiles").replaceChildren(
    liveTile("Processor", num(d.cpu.total) + "%", `${d.cpu.cores.length} cores`, spark(liveHist.cpu, 100, "var(--accent)")),
    liveTile("Memory", fmtBytes(d.mem.used), `of ${fmtBytes(d.mem.total)}` + (d.mem.swap_used > 50e6 ? ` · swap ${fmtBytes(d.mem.swap_used)}` : ""), spark(liveHist.mem, 100, "var(--accent)")),
    liveTile("Internet", "↓ " + rate(d.net.rx), "↑ " + rate(d.net.tx), dual(liveHist.rx, liveHist.tx, netMax)),
    liveTile("Drive", "R " + rate(d.disk.read), "W " + rate(d.disk.write), dual(liveHist.rd, liveHist.wr, dMax)),
    liveTile("Temperature", d.cpu_temp != null ? num(d.cpu_temp) + " °C" : "–", d.fan != null ? `Fan ${d.fan} rpm` : ""),
    liveTile("Graphics", d.gpu ? d.gpu.pct + "%" : "–", d.gpu ? `${d.gpu.mhz} of ${d.gpu.max_mhz} MHz` : "Not available"),
    liveTile("Power", d.on_ac ? "Charger" : d.power_w != null ? num(d.power_w, 1) + " W" : "–", d.bat_pct != null ? `Battery ${num(d.bat_pct)}%` : ""));
  $("#live-cpu-sub").textContent = d.cpu.cores.some((c) => c.mhz) ? "speed in MHz" : "";
  $("#live-cores").replaceChildren(...d.cpu.cores.map((c, i) => el("div", { class: "bar-row core" }, el("span", { text: `Core ${i + 1}` }),
    el("div", { class: "track" }, el("div", { class: "fill", style: `width:${c.pct}%;background:var(--accent)` })),
    el("span", { class: "n", text: `${num(c.pct)}%` + (c.mhz ? ` · ${c.mhz}` : "") }))));
  $("#live-fan").textContent = d.fan != null ? `Fan ${d.fan} rpm` : "";
  $("#live-temps").replaceChildren(...d.temps.map((t) => el("div", { class: "bar-row core" }, el("span", { text: t.name, title: t.src }),
    el("div", { class: "track" }, el("div", { class: "fill", style: `width:${Math.min(100, t.c)}%;background:${t.c >= 90 ? "var(--bad)" : t.c >= 80 ? "var(--warn)" : "var(--good)"}` })),
    el("span", { class: "n", text: `${num(t.c)} °C` }))));
  const mine = $("#live-mine").checked, f = $("#live-filter").value.toLowerCase(), adv = document.body.classList.contains("advanced");
  let ps = d.procs.filter((p) => (!mine || p.mine) && (!f || p.name.toLowerCase().includes(f)));
  const k = liveSt.sort; ps = ps.sort((a, b) => (k === "name" ? a.name.localeCompare(b.name) : b[k] - a[k]));
  $("#live-procs").replaceChildren(...ps.slice(0, 40).map((p) => el("tr", {}, el("td", { text: p.name }),
    el("td", { class: "num", text: num(p.cpu, 1) + "%" }), el("td", { class: "num", text: fmtBytes(p.mem) }),
    el("td", { class: "num muted adv-col", text: String(p.pid) }),
    el("td", { class: "num" }, p.mine ? el("button", { class: "link small", text: "End", onclick: async () => {
      if (!confirm(`End “${p.name}”? Unsaved work in it may be lost.`)) return;
      const r = await api("/api/live/end", { pid: p.pid, force: adv && confirm("Force it (for frozen programs)? Cancel = ask nicely.") }); toast(r.detail);
    } }) : null))));
  $("#live-nprocs").textContent = `${d.nprocs} programs running in total` + (mine ? " · showing yours (system ones can't be ended here)" : "");
}
$$(".procs th[data-sort]").forEach((th) => th.addEventListener("click", () => { liveSt.sort = th.dataset.sort; renderLive(); }));
$("#live-mine").addEventListener("change", renderLive);
$("#live-filter").addEventListener("input", renderLive);
$("#live-pause").addEventListener("click", (e) => { liveSt.paused = !liveSt.paused; e.currentTarget.textContent = liveSt.paused ? "Resume" : "Pause";
  $("#live-status").textContent = liveSt.paused ? "Paused" : "Updates every second"; });

/* ---------- drive health details + self-tests ---------- */
async function loadDrives() {
  const box = $("#drive-details");
  let d; try { d = await api("/api/smart"); } catch (e) { return; }
  const pwBtn = (label, actions, cls = "btn small") => { const b = el("button", { class: cls }, label + " ", el("span", { class: "tag", text: "password" }));
    b.addEventListener("click", async () => { await runFix(actions, b); setTimeout(loadDrives, 1500); refreshJobs(1000); }); return b; };
  if (!d.disks.length) {
    box.replaceChildren(el("div", { class: "card" }, el("div", { class: "card-h" }, el("h2", { text: "Drive health details" }), pwBtn("Read drive health", ["smart_dump"])),
      el("p", { class: "muted small", text: "Reads the drive's own health report: wear, errors, temperature, test history." })));
    return;
  }
  box.replaceChildren(...d.disks.map((x) => {
    const t = x.test;
    const testBox = el("div", { class: "selftest" });
    if (!t.supported) testBox.append(el("p", { class: "muted small", text: "This drive doesn't report self-tests." }));
    else if (t.running) {
      testBox.append(el("p", {}, `Test running: ${t.kind || ""} ${t.percent != null ? "· " + t.percent + "% done" : ""}`),
        el("div", { class: "meter wide" }, el("div", { style: `width:${t.percent || 3}%;background:var(--accent)` })),
        el("p", { class: "muted small", text: "You can keep using the computer. Progress updates by itself." }), pwBtn("Stop test", ["smart_abort:" + x.dev]));
      setTimeout(() => state.view === "checks" && loadDrives(), 30000);
    } else {
      testBox.append(el("div", { class: "btns" }, pwBtn(`Quick test${t.short_min ? ` (~${t.short_min} min)` : ""}`, [`smart_test:short:${x.dev}`]),
        pwBtn(`Full test${t.long_min ? ` (~${t.long_min} min)` : ""}`, [`smart_test:long:${x.dev}`])),
        el("p", { class: "muted small", text: "The drive tests itself. Safe: no data changes. You can keep working." }));
    }
    if (t.log && t.log.length) testBox.append(el("table", { class: "mini" }, el("tbody", {}, t.log.map((e) => el("tr", {},
      el("td", { text: e.type }), el("td", { class: e.ok ? "" : "bad-t", text: e.result }), el("td", { class: "muted", text: e.hours != null ? `at ${e.hours.toLocaleString()} h` : "" }))))));
    const flagged = x.rows.filter((r) => r.flag);
    return el("div", { class: "card" }, el("div", { class: "card-h" }, el("h2", { text: `Drive health details · ${x.model || x.dev}` }),
      el("div", { class: "right" }, el("span", { class: "muted small", text: d.ts ? "read " + ago(d.ts) : "" }), pwBtn("Read again", ["smart_dump"]))),
      el("p", {}, x.passed === false ? icon("bad") : flagged.length ? icon("warn") : icon("ok"),
        x.passed === false ? " The drive reports it is failing. Back up now." : flagged.length ? ` ${flagged.length} value(s) worth watching.` : " All health values look normal.",
        x.errors ? ` · ${x.errors} logged error(s)` : ""),
      el("h3", { text: "Self-test" }), testBox,
      el("details", { class: "all-vals" }, el("summary", { text: `All health values (${x.rows.length})` }),
        el("table", { class: "mini" }, el("tbody", {}, x.rows.map((r) => el("tr", { class: r.flag ? "flag-" + r.flag : "" },
          el("td", { text: r.name }), el("td", { text: r.value })))))),
      el("p", { class: "muted small", text: `Firmware ${x.firmware || "?"}` + (d.auto ? " · re-read automatically every day" : "") }));
  }));
}

/* ---------- battery modes (TLP) ---------- */
const MODES = [["saver", "Saver", "Longest battery, coolest, quietest"], ["balanced", "Balanced", "Good battery, normal speed"],
  ["performance", "Performance", "Fastest, more heat and fan"]];
async function loadPower() {
  let p; try { p = await api("/api/power"); } catch (e) { return; }
  $("#modes").replaceChildren(...MODES.map(([k, name, sub]) => {
    const b = el("button", { class: "mode" + (p.mode === k ? " on" : ""), "aria-pressed": String(p.mode === k) },
      el("b", { text: name }), el("span", { class: "muted small", text: sub }), p.mode !== k ? el("span", { class: "tag", text: "password" }) : null);
    b.addEventListener("click", async () => { if (p.mode === k) return; await runFix([`tlp_mode:${k}`], b); loadPower(); });
    return b;
  }));
  $("#tlp-report").hidden = !p.tlp;
}
$("#tlp-report").addEventListener("click", async (e) => {
  const res = await runFix(["tlp_report"], e.currentTarget, true);
  if (res[0] && res[0].ok) { const o = $("#tlp-out"); o.textContent = res[0].detail; o.hidden = false; }
});

/* ---------- accurate app tracking (NetHogs) ---------- */
async function setupAccurate(d) {
  let p; try { p = await api("/api/power"); } catch (e) { return; }
  const b = $("#accurate-btn"); b.hidden = false;
  $("#apps-mode").textContent = d.accurate ? "Accurate (NetHogs)" : "Estimate";
  b.innerHTML = p.accurate_installed ? 'Use estimate <span class="tag">password</span>' : 'Make accurate <span class="tag">password</span>';
  b.title = p.accurate_installed ? "" : "Counts everything (video calls too) using NetHogs. Uses a little processor when downloading a lot.";
  b.onclick = async () => { await runFix([`accurate_net:${p.accurate_installed ? "off" : "on"}`], b); loadUsage(); };
}


/* ---------- Fix it (Laptop Fixer) ---------- */
const FX_SYMPTOMS = [["internet", "No internet"], ["slownet", "Slow internet"], ["wifi", "Wi-Fi"], ["slow", "Slow / freezing"], ["disk", "Disk full"],
  ["updates", "Updates stuck"], ["battery", "Battery"], ["sound", "No sound"], ["bluetooth", "Bluetooth"], ["printer", "Printer"],
  ["frozen", "Program frozen"]];
const fx = { diag: null, symptom: null, loading: false };
const AUTO = ["restart_network", "wifi_on", "fix_dns", "fix_vpn_dns"];
const NO_PASSWORD = ["open_login", "restart_sound", "empty_trash"];

function fxRow(i) {
  const li = el("li", { class: "finding" }, icon(i.level), el("div", { class: "t", text: i.title }));
  const more = [i.detail, i.level !== "ok" ? i.explain : ""].filter(Boolean).join(" ");
  if (more) li.append(el("div", { class: "d", text: more }));
  if (i.fix && i.level !== "ok") {
    const pw = !NO_PASSWORD.includes(i.fix);
    const b = el("button", { class: "btn small act" }, i.fix_label || "Fix", pw ? " " : "", pw ? el("span", { class: "tag", text: "password" }) : null);
    b.addEventListener("click", async () => {
      if (i.fix === "timeshift_drop_oldest" && !confirm("Delete the oldest Timeshift snapshot for good? Newer snapshots stay.")) return;
      await runFix([i.fix], b); loadFix(true);
    });
    li.append(b);
  }
  return li;
}

async function loadFix(recheck) {
  if (!$("#fx-symptoms").childElementCount) {
    $("#fx-symptoms").replaceChildren(...FX_SYMPTOMS.map(([k, n]) => el("button", { class: "chip", "data-k": k, onclick: () => fxSolve(k) }, n)));
  }
  loadFixSide();
  if (fx.loading || (fx.diag && !recheck && Date.now() / 1000 - fx.diag.ts < 60)) return renderDiag();
  fx.loading = true;
  $("#fx-check").disabled = true; $("#fx-check").textContent = "Checking…";
  try { fx.diag = await api("/api/fixer/diagnose"); } catch (e) { fx.diag = { error: e.message }; }
  fx.loading = false;
  $("#fx-check").disabled = false; $("#fx-check").textContent = "Check again";
  renderDiag();
}

function renderDiag() {
  const d = fx.diag; if (!d) return;
  const box = $("#fx-items");
  if (d.error) { box.replaceChildren(el("li", { class: "finding" }, icon("warn"), el("div", { class: "t", text: d.error }))); return; }
  $("#fx-icon").innerHTML = ICON[d.level === "ok" ? "ok" : d.level];
  $("#fx-title").textContent = d.verdict;
  $("#fx-when").textContent = "Checked " + ago(d.ts);
  const autoFixable = d.items.some((i) => i.level === "bad" && AUTO.includes(i.fix));
  $("#fx-auto").hidden = !autoFixable;
  $("#fx-sub").textContent = autoFixable ? "Press Fix it: Pulse repairs this step by step and backs up every setting it changes." :
    d.level === "ok" ? "Nothing wrong found. If something still misbehaves, pick it below." : "See the list below; each problem has its own button.";
  const bad = d.items.filter((i) => i.level !== "ok"), ok = d.items.filter((i) => i.level === "ok");
  box.replaceChildren(...bad.map(fxRow));
  if (ok.length) {
    const det = el("details", { class: "passed" }, el("summary", { text: `${ok.length} passed` }), el("ul", { class: "findings" }, ...ok.map(fxRow)));
    if (!bad.length) det.open = true;
    box.append(el("li", {}, det));
  }
}
$("#fx-check").addEventListener("click", () => loadFix(true));
$("#full-b-go").addEventListener("click", async (e) => { await runFix(["make_room"], e.currentTarget); await loadSummary(); if (state.view === "fix") loadFix(true); });
$("#fx-auto").addEventListener("click", async (e) => { await runFix(["auto_fix"], e.currentTarget); loadFix(true); });

async function fxSolve(symptom) {
  fx.symptom = symptom || null;
  $$("#fx-symptoms .chip").forEach((c) => c.classList.toggle("on", c.dataset.k === symptom));
  const out = $("#fx-solution"); out.hidden = false;
  out.replaceChildren(el("p", { class: "muted", text: "Looking into it…" }));
  let r; try { r = await api("/api/fixer/solve", { symptom: symptom || "", text: $("#fx-text").value }); } catch (e) { out.replaceChildren(el("p", { text: e.message })); return; }
  if (r.error) { out.replaceChildren(el("p", {}, icon("warn"), " " + r.error)); return; }
  fx.diag = r.report; renderDiag();
  const kids = [el("h3", {}, icon(r.level === "ok" ? "ok" : r.level), " " + r.verdict)];
  if (r.problems.length) kids.push(el("ul", { class: "findings" }, ...r.problems.map(fxRow)));
  const x = r.extra || {};
  if (x.site) kids.push(el("p", {}, icon(x.site.found && x.site.answers ? "ok" : "warn"), " " + x.site.verdict));
  if (x.ladder) {
    const SYMB = { ok: "ok", bad: "bad", skip: "info" };
    kids.push(el("h3", { class: "small muted", text: "Step by step, from this computer to the internet" }),
      el("ol", { class: "ladder" }, ...x.ladder.map((l) => el("li", { class: l.state }, icon(SYMB[l.state]), " " + l.step +
        (l.state === "skip" ? " (not checked: an earlier step failed)" : "")))));
  }
  if (x.wifi) kids.push(el("p", { class: "muted small", text: `Wi-Fi: signal ${x.wifi.signal ?? "?"}% · ${x.wifi.band || ""} · ${x.wifi.rate || ""}` }));
  if (x.speed) {
    const sp = x.speed, b = el("button", { class: "btn small" }, "Run a speed test");
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        const j = await api("/api/speedtest", {}); refreshJobs(300); const done = await waitJob(j.id);
        const res = done && done.result;
        toast(res && res.down_mbps ? `${res.down_mbps} Mbps down, ${res.up_mbps} up` : "Speed test finished", 7000);
      } catch (e) { toast(e.message); }
      b.disabled = false;
    });
    kids.push(el("p", { class: "muted small", text: sp.last ? `Last speed test ${ago(sp.last.ts)}: ${num(sp.last.down)} Mbps down (usually about ${num(sp.usual)}).` : "No speed tests yet." }),
      el("div", { class: "btns" }, b));
  }
  for (const g of r.guides) {
    kids.push(el("h3", { class: "small muted", text: g.name }));
    kids.push(el("ol", { class: "steps" }, ...g.steps.map((t) => el("li", { text: t }))));
    const btns = g.fixes.map((f) => {
      const b = el("button", { class: "btn small" }, f.label, f.root ? " " : "", f.root ? el("span", { class: "tag", text: "password" }) : null);
      b.addEventListener("click", async () => {
        if (f.action === "empty_trash" && !confirm("Delete everything in the Trash for good? This can't be undone.")) return;
        await runFix([f.action], b); loadFix(true);
      });
      return b;
    });
    if (g.go) btns.push(el("button", { class: "btn small", onclick: () => go(g.go) }, "Open " + ({ live: "Usage", history: "Usage", cleanup: "Clean-up" }[g.go] || g.go[0].toUpperCase() + g.go.slice(1))));
    if (btns.length) kids.push(el("div", { class: "btns" }, ...btns));
  }
  kids.push(el("p", { class: "muted small", text: "Still not fixed? AI help and the rescue tools are under Advanced (bottom left)." }));
  out.replaceChildren(...kids);
}
$("#fx-solve").addEventListener("click", () => fxSolve(null));
$("#fx-text").addEventListener("keydown", (e) => { if (e.key === "Enter") fxSolve(null); });

async function loadFixSide() {
  let o; try { o = await api("/api/fixer"); } catch (e) { return; }
  const wd = o.watchdog;
  $("#fx-wd-state").textContent = wd.on ? "On" : "Off";
  const t = $("#fx-wd-toggle");
  t.replaceChildren(wd.on ? "Turn off" : "Turn on", " ", el("span", { class: "tag", text: "password" }));
  t.onclick = async () => { await runFix(["watchdog_set:" + (wd.on ? "off" : "on")], t); loadFixSide(); };
  const EV = { repaired: "ok", ok: "ok", failed: "bad", problem: "warn", paused: "warn", on: "info", off: "info" };
  $("#fx-wd-log").replaceChildren(...(wd.events.length ? wd.events.slice(0, 8).map((x) => el("li", {}, icon(EV[x.event] || "info"), ` ${fmtTime(x.ts, "x")} · ${x.detail}`)) :
    [el("li", { class: "muted", text: wd.on ? "Nothing has gone wrong yet." : "" })]));
  const bk = o.backups;
  $("#fx-backups").replaceChildren(...(bk.length ? bk.slice(0, 8).map((b) => el("div", { class: "kdc-row" },
    el("span", { style: "flex:1;min-width:0" }, b.label, el("span", { class: "muted small", text: "  " + fmtTime(b.ts, "x") + (b.files.length ? " · " + b.files.join(", ") : "") })),
    b.undone ? el("span", { class: "muted small", text: "undone" }) :
      el("button", { class: "btn small", onclick: async (e) => { await runFix(["undo:" + b.id], e.currentTarget); loadFixSide(); loadFix(true); } }, "Undo"))) :
    [el("p", { class: "muted small", text: "No changes yet." })]));
  const rs = o.rescue;
  $("#fx-peer-user").placeholder = rs.user || "user name";
  $("#fx-rescue-state").textContent = rs.allowed ? (rs.mode === "tailscale" ? "On: your Tailscale devices can rescue this computer (no open ports)." :
    "On: laptops on your home network or Tailscale can rescue this one (asks for the password).") : "Off. Turn it on now, while everything works, so it's ready when something breaks.";
  const rt = $("#fx-rescue-toggle");
  rt.replaceChildren(rs.allowed ? "Turn off" : "Turn on", " ", el("span", { class: "tag", text: "password" }));
  rt.onclick = async () => { await runFix(["rescue_access:" + (rs.allowed ? "off" : "on")], rt); loadFixSide(); };
  $("#fx-key").hidden = !rs.ssh;
  $("#fx-peers-card").classList.toggle("adv-only", !rs.allowed);
  fx.rescue = rs;
  const st = state.summary && state.summary.settings;
  if (st) $$("#v-fix [data-set]").forEach((inp) => { const k = inp.dataset.set; if (inp.type === "checkbox") inp.checked = !!st[k]; else inp.value = String(st[k] ?? ""); });
  loadPeers();
  loadAi();
  loadPhone();
  loadKit();
  loadHistory();
}

async function loadPhone() {
  let p; try { p = await api("/api/fixer/phone"); } catch (e) { return; }
  $("#fx-ph-state").textContent = p.on ? "On" : "Off";
  $("#fx-phone-card").classList.toggle("adv-only", !p.on);
  const box = $("#fx-phone"), kids = [];
  if (!p.tailscale) {
    kids.push(el("p", { class: "muted small", text: "Needs Tailscale on this computer and on your phone (same account): tailscale.com/download." }));
  } else {
    const t = el("button", { class: "btn small" }, p.on ? "Turn off phone page" : "Turn on phone page");
    t.addEventListener("click", async () => { const r = await api("/api/fixer/phone", { on: !p.on }); toast(r.detail); loadPhone(); });
    kids.push(el("div", { class: "btns", style: "margin-top:0" }, t));
    if (p.on && p.url) kids.push(el("p", {}, "On your phone, open ", el("b", { text: p.url }), el("span", { class: "muted small", text: " (Tailscale app on). Bookmark it." })));
    else if (p.on && !p.up) kids.push(el("p", { class: "muted small", text: "Waiting for Tailscale to connect on this computer." }));
  }
  kids.push(el("details", { class: "passed" }, el("summary", { text: "SSH from your phone" }),
    el("ol", { class: "steps small" },
      el("li", { text: "Turn on rescue below (Let other computers rescue this one). With Tailscale, that's Tailscale SSH: no open ports." }),
      el("li", { text: "Install Termius (iPhone/Android) or JuiceSSH (Android). Keep the Tailscale app on." }),
      el("li", {}, "New host: ", el("b", { text: p.ssh_name || "this computer's Tailscale name" }), ", user ", el("b", { text: p.user || "your user name" }), "."),
      el("li", {}, "Connected? Type ", el("code", { text: "sudo pulse-rescue" }), " and your password. It checks, fixes and asks before anything else."))));
  box.replaceChildren(...kids);
}

async function loadKit() {
  let ts; try { ts = await api("/api/fixer/kit"); } catch (e) { return; }
  const box = $("#fx-kit");
  box.replaceChildren(...ts.map((t) => el("div", { class: "kdc-row" },
    el("span", { style: "flex:1;min-width:0", text: t.home ? t.name : `${t.name}  (${fmtBytes(t.free)} free)` }),
    el("button", { class: "btn small", onclick: async (e) => {
      const b = e.currentTarget; b.disabled = true;
      try { const r = await api("/api/fixer/kit", { path: t.path }); toast(r.detail, 8000); } catch (err) { toast(err.message); }
      b.disabled = false; } }, t.home ? "Save copy" : "Make rescue USB"))),
    ...(ts.length < 2 ? [el("p", { class: "muted small", text: "Plug in a USB stick to make a rescue USB (about 1 MB; nothing on the stick is deleted)." })] : []));
}

async function loadHistory() {
  let h; try { h = await api("/api/fixer/history"); } catch (e) { return; }
  const box = $("#fx-history");
  if (!h.connected) { box.replaceChildren(el("p", { class: "muted small", text: "Connect Pulse to Home Assistant (Server tab) to keep a shared fix history." })); return; }
  if (h.error) { box.replaceChildren(el("p", { class: "muted small", text: h.error })); return; }
  if (!h.items.length) { box.replaceChildren(el("p", { class: "muted small", text: "Nothing has needed fixing in the last 30 days." })); return; }
  const KIND = { repaired: "ok", failed: "bad", paused: "warn", problem: "warn" };
  const hosts = new Set(h.items.map((i) => i.host));
  box.replaceChildren(el("ul", { class: "plain small hist" }, ...h.items.slice(0, 40).map((i) => el("li", {}, icon(KIND[i.kind] || "info"),
    ` ${fmtTime(i.ts, "x")} · `, hosts.size > 1 ? el("b", { text: i.host + " · " }) : null, i.text,
    el("span", { class: "muted", text: i.by ? `  (${i.by})` : "" })))));
}
$("#fx-hist-refresh").addEventListener("click", loadHistory);

async function loadPeers() {
  let ps; try { ps = await api("/api/fixer/peers"); } catch (e) { ps = []; }
  const box = $("#fx-peers");
  box.replaceChildren(...(ps.length ? ps.slice(0, 12).map((p) => el("div", { class: "kdc-row" },
    el("span", { class: "dot" + (p.online ? " on" : "") }),
    el("span", { style: "flex:1;min-width:0" }, p.name, el("span", { class: "muted small", text: `  ${p.via} · ${p.host}` })),
    el("button", { class: "btn small", onclick: () => { $("#fx-peer-host").value = p.host; peerAct("check"); } }, "Check it"),
    el("button", { class: "btn small", onclick: () => { $("#fx-peer-host").value = p.host; peerAct("fix"); } }, "Fix it"))) :
    [el("p", { class: "muted small", text: "No other computers found yet. Type a name or address below, or use Network → Look for devices." })]));
}
$("#fx-peers-refresh").addEventListener("click", loadPeers);

async function peerAct(action) {
  const user = $("#fx-peer-user").value.trim() || (fx.rescue && fx.rescue.user) || "", host = $("#fx-peer-host").value.trim();
  if (!host) { toast("Pick a computer or type its name"); return; }
  const out = $("#fx-remote"); out.hidden = false;
  if (action === "check") out.replaceChildren(el("p", { class: "muted", text: `Checking ${host}…` }));
  let r; try { r = await api("/api/fixer/remote", { action, user, host }); } catch (e) { toast(e.message); return; }
  if (action !== "check") { toast(r.detail, 6000); return; }
  if (!r.ok) { out.replaceChildren(el("p", {}, icon("warn"), " " + r.detail)); return; }
  const d = r.report, bad = d.items.filter((i) => i.level !== "ok");
  out.replaceChildren(el("h3", {}, icon(d.level === "ok" ? "ok" : d.level), ` ${d.host}: ${d.verdict}`),
    el("ul", { class: "findings" }, ...bad.map((i) => el("li", { class: "finding" }, icon(i.level), el("div", { class: "t", text: i.title }),
      i.detail ? el("div", { class: "d", text: i.detail }) : null))),
    bad.length ? el("div", { class: "btns" }, el("button", { class: "btn primary small", onclick: () => peerAct("fix") }, "Fix it")) : null);
}
$("#fx-peer-check").addEventListener("click", () => peerAct("check"));
$("#fx-peer-fix").addEventListener("click", () => peerAct("fix"));
$("#fx-key").addEventListener("click", () => { if (!$("#fx-peer-host").value.trim()) { toast("Type the other computer's name first (in Rescue another computer)"); return; } peerAct("key"); });

async function loadAi() {
  let a; try { a = await api("/api/ai"); } catch (e) { return; }
  $("#fx-ask").hidden = !(a.has_key && a.ready);
  $("#fx-ai").classList.toggle("adv-only", !a.has_key);
  const box = $("#fx-ai-setup");
  if (a.has_key && a.ready) {
    box.replaceChildren(el("button", { class: "link small", onclick: async () => { await api("/api/ai/key", { key: "" }); loadAi(); } }, "Remove AI key"));
    return;
  }
  const kids = [];
  if (!a.ready) {
    const b = el("button", { class: "btn small" }, "Set up AI help");
    b.addEventListener("click", async () => {
      if (!a.can_setup) { await runFix(["install_ai_tools"], b); }
      const j = await api("/api/ai/setup", {}); refreshJobs(300);
      const done = await waitJob(j.id);
      toast(done && done.state === "done" ? "AI help is set up" : "Setup failed: " + ((done && done.error) || "unknown"), 7000);
      loadAi();
    });
    kids.push(el("div", { class: "btns" }, b, el("span", { class: "muted small", text: "Downloads the official Anthropic library into Pulse's own folder (needs internet once)." })));
  }
  if (!a.has_key) {
    const inp = el("input", { type: "password", spellcheck: "false", autocomplete: "off", placeholder: "Anthropic API key (sk-ant-…)" });
    const save = el("button", { class: "btn small", onclick: async () => { const r = await api("/api/ai/key", { key: inp.value }); toast(r.detail); loadAi(); } }, "Save");
    kids.push(el("div", { class: "form-row" }, inp, save),
      el("p", { class: "muted small", text: "Get a key at console.anthropic.com → API keys. It stays on this computer, readable only by you. Questions cost a few cents each." }));
  }
  box.replaceChildren(...kids);
}
$("#fx-ask").addEventListener("click", async (e) => {
  const b = e.currentTarget, out = $("#fx-ai-answer");
  b.disabled = true; out.hidden = false; out.textContent = "Asking…";
  const text = [fx.symptom ? (FX_SYMPTOMS.find((x) => x[0] === fx.symptom) || [])[1] : "", $("#fx-text").value].filter(Boolean).join(": ");
  try { const r = await api("/api/ai/ask", { text }); out.textContent = r.text; } catch (err) { out.textContent = err.message; }
  b.disabled = false;
});
$("#fx-copy").addEventListener("click", async () => {
  const text = [fx.symptom ? (FX_SYMPTOMS.find((x) => x[0] === fx.symptom) || [])[1] : "", $("#fx-text").value].filter(Boolean).join(": ");
  try {
    const r = await api("/api/fixer/report", { text });
    await navigator.clipboard.writeText(r.text);
    toast("Copied. Paste it into any AI chat (personal details left out).");
  } catch (e) { toast("Couldn't copy: " + e.message); }
});

/* ---------- updates ---------- */
const upd = { d: null };
function updSkipped(v) { try { return localStorage.getItem("pulse.updLater") === v + "@" + new Date().toDateString(); } catch (e) { return false; } }
function showUpdate(d) {
  upd.d = d;
  const u = d.update;
  $("#upd-text").textContent = u ? `Pulse ${d.version} · version ${u.version} is ready` + (u.source === "downloads" ? " in Downloads" : "")
    : `Pulse ${d.version} · up to date` + (d.error && d.auto ? " (couldn't reach GitHub)" : d.checked ? ` · checked ${ago(d.checked)}` : "");
  $("#upd-btn").hidden = !u;
  const b = $("#upd-banner");
  b.hidden = !u || updSkipped(u.version);
  if (u) {
    $("#upd-b-title").textContent = `Pulse ${u.version} is ready`;
    $("#upd-b-sub").textContent = `You have ${d.version}. Updating takes about a minute and keeps all your history and settings.`;
    $("#upd-b-notes").hidden = !u.notes;
  }
}
async function loadUpdate() {
  try { showUpdate(await api("/api/update")); } catch (e) {}
}
async function installUpdate(btn) {
  btn.disabled = true;
  toast("Getting the new version…", 8000);
  try { const r = await api("/api/update", {}); toast(r.detail, 10000); } catch (e) { toast(e.message); }
  btn.disabled = false;
}
$("#upd-btn").addEventListener("click", (e) => installUpdate(e.currentTarget));
$("#upd-b-go").addEventListener("click", (e) => installUpdate(e.currentTarget));
$("#upd-b-later").addEventListener("click", () => {
  try { localStorage.setItem("pulse.updLater", upd.d.update.version + "@" + new Date().toDateString()); } catch (e) {}
  $("#upd-banner").hidden = true;
});
$("#upd-b-notes").addEventListener("click", () => toast(upd.d.update.notes, 15000));
$("#open-github").addEventListener("click", (e) => runFix(["open:github"], e.currentTarget));
$("#upd-check").addEventListener("click", async (e) => {
  e.currentTarget.disabled = true;
  try { const d = await api("/api/update/check", {}); showUpdate(d); toast(d.update ? `Pulse ${d.update.version} is available` : d.error ? "Couldn't reach GitHub" : "Pulse is up to date"); }
  catch (err) { toast(err.message); }
  e.currentTarget.disabled = false;
});

/* ---------- start ---------- */
let resizeT;
addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (state.view === "usage" && !state.now) loadUsage(); if (state.view === "home") renderHome(); }, 200); });
(async () => {
  await loadSummary();
  let v = "home"; try { v = localStorage.getItem("pulse.view") || "home"; } catch (e) {}
  if (SCAN_PATH) {
    const sel = $("#dupe-root");
    sel.prepend(el("option", { value: SCAN_PATH, text: home(SCAN_PATH) }));
    sel.value = SCAN_PATH;
    go("cleanup"); startScan(SCAN_PATH);
  } else if (START_VIEW && ($("#v-" + START_VIEW) || ALIASES[START_VIEW])) go(START_VIEW);
  else go($("#v-" + v) || ALIASES[v] ? v : "home");
  setInterval(() => { if (document.visibilityState === "visible" && state.view === "home") loadSummary(); }, 60000);
  refreshJobs();
  loadUpdate();
  setInterval(loadUpdate, 3 * 3600 * 1000);
})();
