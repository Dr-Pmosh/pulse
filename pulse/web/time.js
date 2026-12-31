"use strict";
/* The Time tab and the colour themes. Loaded before app.js, so only functions here; they use app.js's
   el(), api(), $, tile(), toast(), showTip() when called. Window titles are untrusted: text nodes only. */

const THEMES = [
  ["midnight", "Midnight", "#9b8bff", "#16151c"], ["ocean", "Ocean", "#2fc4d6", "#0e1c29"],
  ["forest", "Forest", "#7fd88a", "#111c16"], ["ember", "Ember", "#ffa04d", "#1e1510"],
  ["synthwave", "Synthwave", "#ff5fb0", "#1c0f28"], ["black", "Black & gold", "#e8c547", "#0d0d0f"],
  ["grape", "Grape & tomato", "#f23b2f", "#5a1f86"],
  ["aubergine", "Aubergine & coral", "#ff6b57", "#3f1642"],
  ["wine", "Wine & magenta", "#e5278c", "#4e0f2b"],
  ["indigo", "Indigo & hot pink", "#ff5fa8", "#2c1f7a"],
  ["oxblood", "Oxblood & apricot", "#ff9a5c", "#5b1418"],
  ["maroon", "Maroon & coral", "#ff6b57", "#6e1130"],
  ["purple", "Purple & hot pink", "#ff5fa8", "#56208f"],
  ["blue", "Blue & neon orange", "#ff6416", "#1636a6"],
  ["lagoon", "Teal & neon orange", "#ff6d1f", "#0b4b55"],
  ["navy", "Navy & neon yellow", "#dcff2e", "#17226e"],
];

function applyTheme(name) {
  const k = THEMES.some((t) => t[0] === name) ? name : "midnight";
  document.documentElement.dataset.theme = k;
  const box = document.getElementById("themes");
  const [, label, accent, bg] = THEMES.find((t) => t[0] === k), now = document.getElementById("theme-now");
  now.style.background = `linear-gradient(135deg, ${bg} 50%, ${accent} 50%)`; now.title = label;
  box.replaceChildren(...THEMES.map(([key, label, accent, bg]) => {
    const b = document.createElement("button");
    b.className = "swatch" + (key === k ? " on" : "");
    b.style.background = `linear-gradient(135deg, ${bg} 50%, ${accent} 50%)`;
    b.title = label; b.setAttribute("aria-label", "Colours: " + label); b.setAttribute("aria-pressed", String(key === k));
    b.addEventListener("click", async () => {
      applyTheme(key);
      try { const s = await api("/api/settings", { theme: key }); if (state.summary) state.summary.settings = s; toast(label); }
      catch (e) { toast(e.message); }
    });
    return b;
  }));
}

/* The colour dots stay folded away until you open them. */
function showThemes(open) {
  document.getElementById("themes").hidden = !open;
  document.getElementById("themes-t").setAttribute("aria-expanded", String(!!open));
}

/* ---------- Time tab ---------- */
const TM = { range: "today", device: "all", d: null, seq: 0, timer: null };
const TM_RANGES = [["today", "Today"], ["yesterday", "Yesterday"], ["week", "7 days"], ["month", "30 days"]];

const fmtDur = (s) => {
  s = Math.round(s || 0);
  if (s < 60) return s + " s";
  if (s < 3600) return Math.floor(s / 60) + " m " + (s < 600 && s % 60 ? (s % 60) + " s" : "").trim();
  return Math.floor(s / 3600) + " h " + Math.round((s % 3600) / 60) + " m";
};
const themeColor = (name) => {
  const i = TM.d.theme_order.indexOf(name);
  return name === "Other" || i < 0 || i > 7 ? "var(--c-other)" : `var(--c${i + 1})`;
};
const dot = (color) => el("i", { class: "dot", style: `background:${color}` });
const card = (title, ...kids) => el("div", { class: "card" }, el("div", { class: "card-h" }, el("h2", { text: title })), ...kids);
const none = (text) => el("p", { class: "muted small", text });
const svgFor = (box, W, H) => { const s = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img" }); box.append(s); return s; };
const hover = (node, head, rows) => {
  node.addEventListener("pointermove", (e) => showTip(e, head, rows));
  node.addEventListener("pointerleave", hideTip);
  return node;
};

async function loadTime() {
  const seq = ++TM.seq;
  clearTimeout(TM.timer);
  let d;
  try { d = await api(`/api/time?range=${TM.range}&device=${TM.device}`); } catch (e) { toast(e.message); return; }
  if (seq !== TM.seq || state.view !== "time") return;
  TM.d = d;
  renderTime();
  TM.timer = setTimeout(() => {
    const busy = document.activeElement && document.activeElement.closest("#tm input, #tm textarea");
    if (state.view === "time" && !busy && !document.querySelector("#tm details[open]")) loadTime();
  }, 60000);
}

function renderTime() {
  const d = TM.d, t = d.totals, box = document.getElementById("tm");
  const chips = (items, cur, pick) => el("div", { class: "chips" }, items.map(([k, label]) =>
    el("button", { class: "chip" + (k === cur ? " on" : ""), text: label, "aria-pressed": String(k === cur), onclick: () => pick(k) })));
  const kids = [trackerCard(d), phoneNote(d),
    el("div", { class: "filters" }, chips(TM_RANGES, TM.range, (k) => { TM.range = k; loadTime(); }),
      d.phone_seen || TM.device !== "all" ? chips([["all", "Both"], ["laptop", "Computer"], ["phone", "Phone"]], TM.device, (k) => { TM.device = k; loadTime(); }) : null)];

  const pickups = t.pickups.laptop + t.pickups.phone;
  kids.push(el("div", { class: "tiles hero-tiles" },
    tile("Screen time", fmtDur(t.seconds)), tile("Visits", String(t.visits), "", "Times you went to an app or site"),
    tile("Clicks", String(t.clicks), "", "Mouse and touchpad"),
    tile("Boredom loops", String(t.loops), "", t.loops ? fmtDur(d.loops.seconds) + " going round" : "Quick hops between the same places"),
    tile("Longest focus", fmtDur(t.longest)),
    tile("Pickups", String(pickups), "", d.phone_seen ? `${t.pickups.phone} phone · ${t.pickups.laptop} computer` : "Times you came back to the computer")));

  if (!t.seconds) kids.push(card("Nothing recorded yet", none(d.tracker.on ? "Use the computer for a minute, then come back." : "Turn on time tracking above and this page fills up.")));
  else {
    kids.push(d.timeline ? timelineCard(d) : daysCard(d));
    kids.push(el("div", { class: "grid2" }, themesCard(d), focusCard(d)));
    if (d.videos.kinds.length) kids.push(videoCard(d));
    kids.push(tableCard("Where the time goes", "App or site", d.places));
    kids.push(tableCard("What you looked at", "Page, video, picture or window", d.titles));
    kids.push(el("div", { class: "grid2" }, loopsCard(d), heatCard(d)));
  }
  const notes = d.notifications.map((n) => [n.app, String(n.count), String(n.pulled)]);
  const moods = d.moods.map((m) => [m.mood, String(m.tags), fmtDur(m.seconds), String(m.loops)]);
  kids.push(el("div", { class: "grid2" },
    card("Notifications", notes.length ? simpleTable(["From", "Received", "Pulled you in"], notes) : none("None recorded on this computer in this period.")),
    card("Moods", moods.length ? simpleTable(["Mood", "Taps", "Screen time", "Loops"], moods) : none("Tap a mood at the top. It counts for the next hour."))));
  kids.push(card("What you use in Pulse", d.pulse_use.length ? simpleTable(["Tab or button", "Clicks"], d.pulse_use.map((u) => [u.what, String(u.count)]))
    : none("Counted while time tracking is on. After a few weeks this shows what's worth keeping.")));
  kids.push(timeSettings());
  box.replaceChildren(...kids.filter(Boolean));
}

/* ActivityWatch can stop syncing without telling anyone. */
function phoneNote(d) {
  if (!d.phone_last) return null;
  const when = fmtTime(d.phone_last, "hour", true);
  if (!d.phone_stale) return el("p", { class: "muted small", text: "Phone data up to " + when });
  return el("div", { class: "card stale" }, el("div", { class: "card-h" }, el("h2", {}, dot("var(--warn)"), "Your phone's data has stopped arriving")),
    el("p", { class: "small", text: `The newest is from ${when}. On the phone, open ActivityWatch, go to Sync Settings and turn sync off and on. If that doesn't help, check Syncthing is running on the phone and here.` }));
}

function videoCard(d) {
  const v = d.videos, max = Math.max(...v.kinds.map((k) => k.seconds));
  return card("Kinds of video", ...v.kinds.map((k) => barRow(k.name, k.seconds, max, fmtDur(k.seconds))),
    v.top.length ? simpleTable(["Video", "Kind", "Time"], v.top.map((x) =>
      [el("span", { class: "clip", text: x.name, title: x.name }), el("span", { class: "nowrap", text: x.kind }), el("span", { class: "nowrap", text: fmtDur(x.seconds) })])) : null,
    el("p", { class: "muted small", text: "Sorted by the words in the title. Add your own words under “Themes, privacy and phone” below." }));
}

function trackerCard(d) {
  const tr = d.tracker, on = tr.on;
  const toggle = el("button", { class: "btn small" + (on ? "" : " primary"), text: on ? "Pause tracking" : "Turn on time tracking",
    onclick: async (e) => {
      e.currentTarget.disabled = true;
      try { toast((await api("/api/time/on", { on: !on })).detail); } catch (err) { toast(err.message); }
      loadTime();
    } });
  const line = tr.wayland ? "This needs Mint's normal session (X11). In a Wayland session most windows can't be seen."
    : on && !tr.running ? "Turned on, but the recorder isn't running. Log out and back in, or run: systemctl --user status pulse-activity"
    : on ? "Recording: apps, window titles, time and clicks. Never what you type."
    : "Off. When on, Pulse records apps, window titles, time and clicks, on this computer only. Never what you type.";
  return el("div", { class: "card tracker" },
    el("div", { class: "card-h" }, el("h2", {}, dot(on && tr.running ? "var(--good)" : "var(--c-other)"), line), el("div", { class: "right" }, toggle)),
    el("div", { class: "chips" }, el("span", { class: "muted small", text: "Right now I'm" }),
      [["bored", "Bored"], ["working", "Working"], ["relaxing", "Relaxing"]].map(([k, label]) =>
        el("button", { class: "chip" + (d.mood === k ? " on" : ""), text: label,
          onclick: async () => { try { await api("/api/time/mood", { mood: k }); toast("Noted: " + label.toLowerCase()); } catch (e) { toast(e.message); } loadTime(); } }))),
    nudgeToggle());
}

function nudgeToggle() {
  const box = el("input", { type: "checkbox" });
  box.checked = !!(state.summary && state.summary.settings.track_nudge);
  box.addEventListener("change", async () => {
    try { state.summary.settings = await api("/api/settings", { track_nudge: box.checked }); toast("Saved"); } catch (e) { toast(e.message); }
  });
  return el("label", { class: "chk small nudge" }, box, " Nudge me when I keep hopping round the same places (this computer)");
}

const themeLegend = (names) => el("div", { class: "legend wrap" }, names.map((n) => el("span", {}, dot(themeColor(n)), n)));

function timelineCard(d) {
  const lanes = ["laptop", "phone"].filter((k) => d.timeline.some((v) => v.device === k));
  const first = Math.min(...d.timeline.map((v) => v.ts)), last = Math.max(...d.timeline.map((v) => v.ts + v.dur));
  const from = d.start + Math.floor((first - d.start) / 3600) * 3600, to = d.start + Math.ceil((last - d.start) / 3600) * 3600;
  const box = el("div"), W = 1000, L = 56, H = lanes.length * 40 + 20, x = (ts) => L + ((ts - from) / (to - from || 1)) * (W - L - 22);
  const svg = svgFor(box, W, H);
  lanes.forEach((lane, i) => {
    svg.append(el("svg:text", { class: "axis", x: 0, y: i * 40 + 22, text: lane === "phone" ? "Phone" : "Computer" }),
      el("svg:rect", { x: L, y: i * 40 + 4, width: W - L - 22, height: 28, rx: 5, fill: "var(--surface-2)" }));
    d.timeline.filter((v) => v.device === lane).forEach((v) => svg.append(hover(el("svg:rect", {
      x: x(v.ts), y: i * 40 + 4, width: Math.max(1, x(v.ts + v.dur) - x(v.ts)), height: 28, fill: themeColor(v.theme) }),
      v.place, [["From", fmtTime(v.ts, "minute")], ["For", fmtDur(v.dur)], ["Theme", v.theme]])));
  });
  const step = Math.max(1, Math.ceil((to - from) / 3600 / 12)) * 3600;
  for (let h = from; h <= to; h += step) svg.append(el("svg:text", { class: "axis", x: x(h), y: H - 4, "text-anchor": "middle", text: fmtTime(h, "minute") }));
  return card("Your day", themeLegend(d.themes.map((r) => r.name)), box);
}

function daysCard(d) {
  const box = el("div"), W = 1000, H = 220, L = 56, B = 22;
  const svg = svgFor(box, W, H);
  const totals = d.days.map((x) => Object.values(x.themes).reduce((a, b) => a + b, 0));
  const max = Math.max(3600, Math.ceil(Math.max(...totals) / 3600) * 3600);
  for (let i = 0; i <= 4; i++) {
    const y = 8 + (H - 8 - B) * (1 - i / 4);
    svg.append(el("svg:line", { x1: L, x2: W, y1: y, y2: y, stroke: "var(--line)" }),
      el("svg:text", { class: "axis", x: L - 8, y: y + 4, "text-anchor": "end", text: fmtDur((max * i) / 4) }));
  }
  const slot = (W - L) / d.days.length, w = Math.min(46, slot * 0.7);
  d.days.forEach((day, i) => {
    let y = H - B;
    const x = L + slot * i + (slot - w) / 2, label = day.day.slice(8) + " " + MON[Number(day.day.slice(5, 7)) - 1];
    const rows = d.theme_order.filter((n) => day.themes[n]).map((n) => [n, fmtDur(day.themes[n]), themeColor(n)]);
    for (const n of d.theme_order) {
      if (!day.themes[n]) continue;
      const h = (day.themes[n] / max) * (H - 8 - B);
      y -= h;
      svg.append(el("svg:rect", { x, y, width: w, height: h > 3 ? h - 2 : h, rx: 2, fill: themeColor(n) }));
    }
    svg.append(hover(el("svg:rect", { x: L + slot * i, y: 8, width: slot, height: H - 8 - B, fill: "transparent" }),
      `${label} · ${fmtDur(totals[i])}`, rows));
    if (i % Math.ceil(d.days.length / 10) === 0) svg.append(el("svg:text", { class: "axis", x: x + w / 2, y: H - 4, "text-anchor": "middle", text: label }));
  });
  return card("Day by day", themeLegend(d.themes.map((r) => r.name)), box);
}

function themesCard(d) {
  const total = d.themes.reduce((a, r) => a + r.seconds, 0) || 1;
  const box = el("div", { class: "donut" }), svg = svgFor(box, 120, 120);
  const C = 2 * Math.PI * 48;
  let at = 0;
  for (const r of d.themes) {
    const len = (r.seconds / total) * C;
    svg.append(hover(el("svg:circle", { cx: 60, cy: 60, r: 48, fill: "none", stroke: themeColor(r.name), "stroke-width": 16,
      "stroke-dasharray": `${Math.max(0.5, len - 1.5)} ${C}`, "stroke-dashoffset": -at, transform: "rotate(-90 60 60)" }),
      r.name, [["Time", fmtDur(r.seconds)], ["Share", Math.round((100 * r.seconds) / total) + "%"], ["Visits", String(r.visits)]]));
    at += len;
  }
  svg.append(el("svg:text", { class: "donut-n", x: 60, y: 65, "text-anchor": "middle", text: fmtDur(total) }));
  return card("Themes", el("div", { class: "donut-row" }, box,
    simpleTable(["Theme", "Time", "Share"], d.themes.map((r) => [el("span", {}, dot(themeColor(r.name)), r.name), fmtDur(r.seconds), Math.round((100 * r.seconds) / total) + "%"]))));
}

const barRow = (label, value, max, text) => el("div", { class: "bar-row" }, el("span", { text: label, title: label }),
  el("div", { class: "track" }, el("div", { class: "fill", style: `width:${(100 * value) / (max || 1)}%` })), el("span", { class: "n", text }));

function focusCard(d) {
  const max = Math.max(...d.focus.map((f) => f.seconds));
  return card("How long you stay on one thing", ...d.focus.map((f) => barRow(f.name, f.seconds, max, `${f.count}× · ${fmtDur(f.seconds)}`)));
}

function simpleTable(head, rows) {
  return el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, el("tr", {}, head.map((h) => el("th", { text: h })))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => el("td", {}, c)))))));
}

function tableCard(title, what, rows) {
  if (!rows.length) return card(title, none("No window titles in this period."));
  return card(title, simpleTable([what, "Theme", "Time", "Visits", "Clicks"], rows.map((r) =>
    [el("span", { class: "clip", text: r.name, title: r.name }), el("span", { class: "nowrap" }, dot(themeColor(r.theme)), r.theme),
      el("span", { class: "nowrap", text: fmtDur(r.seconds) }), String(r.visits), String(r.clicks)])));
}

function loopsCard(d) {
  const lp = d.loops;
  if (!d.totals.loops) return card("Your boredom loop", none("No loops in this period. A loop is 5 or more quick looks (30 seconds or less) going round the same places."));
  const box = el("div"), svg = svgFor(box, 480, 100), max = Math.max(...lp.by_hour, 1);
  lp.by_hour.forEach((n, h) => {
    const bh = (n / max) * 74;
    svg.append(el("svg:rect", { x: h * 20 + 3, y: 80 - bh, width: 14, height: bh, rx: 3, fill: "var(--accent)" }),
      hover(el("svg:rect", { x: h * 20, y: 0, width: 20, height: 82, fill: "transparent" }), pad(h) + ":00", [["Loops", String(n)]]));
    if (h % 3 === 0) svg.append(el("svg:text", { class: "axis", x: h * 20 + 10, y: 96, "text-anchor": "middle", text: pad(h) }));
  });
  return card("Your boredom loop", ...lp.routes.map((r) => el("div", { class: "loop" }, el("span", { text: r.route }), el("b", { text: r.count + "×" }))),
    el("p", { class: "muted small", text: "When it happens (hour of day)" }), box);
}

function heatCard(d) {
  const box = el("div"), svg = svgFor(box, 516, 186), max = Math.max(...d.heat.flat(), 1);
  ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].forEach((day, i) => {
    svg.append(el("svg:text", { class: "axis", x: 0, y: i * 23 + 15, text: day }));
    d.heat[i].forEach((sec, h) => {
      const at = { x: 36 + h * 20, y: i * 23, width: 18, height: 21, rx: 4 };
      svg.append(el("svg:rect", { ...at, fill: "var(--surface-2)" }),
        hover(el("svg:rect", { ...at, fill: "var(--accent)", "fill-opacity": sec ? 0.15 + 0.85 * (sec / max) : 0 }),
          `${day} ${pad(h)}:00`, [["Screen time", fmtDur(sec)]]));
    });
  });
  for (let h = 0; h < 24; h += 3) svg.append(el("svg:text", { class: "axis", x: 36 + h * 20 + 9, y: 178, "text-anchor": "middle", text: pad(h) }));
  return card("Time of day", box, el("p", { class: "muted small", text: "Brighter means more screen time." }));
}

function timeSettings() {
  const s = (state.summary && state.summary.settings) || {};
  const ignore = el("input", { type: "text", value: s.track_ignore || "" });
  const themes = el("textarea", { rows: 7 }); themes.value = s.track_themes || "";
  const folder = el("input", { type: "text", value: s.track_phone_dir || "" });
  const kinds = el("textarea", { rows: 9 }); kinds.value = s.track_videos || "";
  const save = el("button", { class: "btn small primary", text: "Save", onclick: async () => {
    try {
      state.summary.settings = await api("/api/settings", { track_ignore: ignore.value, track_themes: themes.value, track_videos: kinds.value, track_phone_dir: folder.value });
      toast("Saved"); document.activeElement.blur(); document.querySelector("#tm details").open = false; loadTime();
    } catch (e) { toast(e.message); }
  } });
  const erase = el("button", { class: "btn small", text: "Delete everything recorded", onclick: async () => {
    if (!confirm("Delete all recorded time, moods, notification counts and Pulse clicks from this computer?")) return;
    try { await api("/api/time/forget", {}); toast("Deleted"); } catch (e) { toast(e.message); }
    loadTime();
  } });
  return el("div", { class: "card form" }, el("details", {}, el("summary", { text: "Themes, privacy and phone" }),
    el("label", { class: "stack" }, "Never record windows containing these words (commas between)", ignore),
    el("label", { class: "stack" }, "Themes: one per line, “Name: word, word”. The first line that matches wins", themes),
    el("label", { class: "stack" }, "Video kinds: one per line, “Name: word, word”, matched against the title", kinds),
    el("label", { class: "stack" }, "Folder the phone's ActivityWatch data arrives in", folder),
    el("div", { class: "btns" }, save, erase),
    el("h3", { text: "Add your Android phone (LineageOS too)" }),
    el("ol", { class: "small" },
      el("li", { text: "On the phone, install ActivityWatch and allow usage access. It shows your phone's stats on the phone straight away." }),
      el("li", { text: "To see them here too, install Syncthing-Fork on the phone (F-Droid)." }),
      el("li", {}, "On this computer, run ", el("code", { text: "sudo apt install syncthing" }), " and then ",
        el("code", { text: "systemctl --user enable --now syncthing" }), ". Its page is at http://127.0.0.1:8384."),
      el("li", { text: "In ActivityWatch open Sync Settings, choose a new folder (inside Documents, for example) and turn on Enable Sync." }),
      el("li", { text: "In Syncthing pair the phone with the computer and share that folder. On the computer, save it as the folder named above." }),
      el("li", { text: "Web pages and videos are optional: they need ActivityWatch's accessibility and notification access." }))));
}

/* Count which tabs and buttons get used, to see what in Pulse is worth keeping (only while tracking is on). */
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b || b.classList.contains("swatch")) return;
  const name = b.textContent.trim().slice(0, 30);
  if (name) api("/api/time/use", { what: b.closest("#nav") ? "Tab: " + name : `${state.view}: ${name}` }).catch(() => {});
}, true);
