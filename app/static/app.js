"use strict";
/* Live Link Monitor frontend.
   Every icon is hand-coded inline SVG (no emoji anywhere). One reusable
   icon(name) helper with consistent stroke, rounded caps, currentColor. */
const $ = (id) => document.getElementById(id);

const ICONS = {
  pin: '<path d="M9 4h6"/><path d="M10 4v6l-2.5 3h9L14 10V4"/><path d="M12 13v7"/>',
  settings: '<path d="M17.9 10.0 L18.1 10.9 L20.7 10.9 L20.7 13.1 L18.1 13.1 L17.9 14.0 L17.5 14.8 L17.1 15.5 L19.0 17.4 L17.4 19.0 L15.5 17.1 L14.8 17.5 L14.0 17.9 L13.1 18.1 L13.1 20.7 L10.9 20.7 L10.9 18.1 L10.0 17.9 L9.2 17.5 L8.5 17.1 L6.6 19.0 L5.0 17.4 L6.9 15.5 L6.5 14.8 L6.1 14.0 L5.9 13.1 L3.3 13.1 L3.3 10.9 L5.9 10.9 L6.1 10.0 L6.5 9.2 L6.9 8.5 L5.0 6.6 L6.6 5.0 L8.5 6.9 L9.2 6.5 L10.0 6.1 L10.9 5.9 L10.9 3.3 L13.1 3.3 L13.1 5.9 L14.0 6.1 L14.8 6.5 L15.5 6.9 L17.4 5.0 L19.0 6.6 L17.1 8.5 L17.5 9.2 Z"/><circle cx="12" cy="12" r="3"/>',
  bell: '<path d="M18 9a6 6 0 0 0-12 0c0 6-2.5 8-2.5 8h17S18 15 18 9"/><path d="M10 20a2.2 2.2 0 0 0 4 0"/>',
  edit: '<path d="M12 20h9"/><path d="M16.6 3.6a2.1 2.1 0 0 1 3 3L7.5 18.7 3.5 20l1.3-4Z"/>',
  trash: '<path d="M3.5 6h17"/><path d="M8.5 6V4.5A1.5 1.5 0 0 1 10 3h4a1.5 1.5 0 0 1 1.5 1.5V6"/><path d="M18.5 6l-.9 13a2 2 0 0 1-2 1.8H8.4a2 2 0 0 1-2-1.8L5.5 6"/><path d="M10 11v6M14 11v6"/>',
  reset: '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.5"/><path d="M3.5 3.5v5h5"/>',
  refresh: '<path d="M20.5 12a8.5 8.5 0 1 1-2.6-6.1L20.5 8.5"/><path d="M20.5 3.5v5h-5"/>',
  copy: '<rect x="9" y="9" width="11.5" height="11.5" rx="2.5"/><path d="M5.5 15H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v.5"/>',
  external: '<path d="M18.5 13.5v5A2.5 2.5 0 0 1 16 21H5.5A2.5 2.5 0 0 1 3 18.5v-10A2.5 2.5 0 0 1 5.5 6h5"/><path d="M14.5 3.5h6v6"/><path d="M20.5 3.5 11 13"/>',
  pause: '<path d="M9 5v14M15 5v14"/>',
  play: '<path d="M7 4.5v15l12-7.5Z"/>',
  check: '<path d="M20 6.5 9.5 17 4 11.5"/>',
  alert: '<path d="M12 3.5 22 20H2Z"/><path d="M12 10v4.5"/><path d="M12 17.6v.1"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20.5 20.5-4.6-4.6"/>',
  tag: '<path d="M20.6 13.4 11 3.8A2 2 0 0 0 9.6 3.2H4.5a1.3 1.3 0 0 0-1.3 1.3v5.1c0 .5.2 1 .6 1.4l9.6 9.6a2 2 0 0 0 2.8 0l4.4-4.4a2 2 0 0 0 0-2.8Z"/><circle cx="7.8" cy="7.8" r="1.1"/>',
  history: '<path d="M3.5 12a8.5 8.5 0 1 1 2.5 6"/><path d="M3.5 12H8M3.5 12l2.6-3.4"/><path d="M12 8v4.5l3 1.8"/>',
  download: '<path d="M12 3.5v11"/><path d="m6.5 10 5.5 5.5L17.5 10"/><path d="M4 20.5h16"/>',
  upload: '<path d="M12 14.5v-11"/><path d="m6.5 8 5.5-5.5L17.5 8"/><path d="M4 20.5h16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M5.5 5.5l13 13M18.5 5.5l-13 13"/>',
  chevron: '<path d="m6 9.5 6 6 6-6"/>',
  activity: '<path d="M2.5 12h4l2.5-7 4.5 14 2.5-7h5.5"/>',
  chart: '<path d="M4 20.5h16"/><path d="M7.5 20.5v-6M12 20.5V6M16.5 20.5v-9"/>',
  mail: '<rect x="3" y="5.5" width="18" height="13" rx="2.5"/><path d="m3.5 7 8.5 6 8.5-6"/>',
  shield: '<path d="M12 21.5s7.5-3.6 7.5-9.5V5.6L12 2.8 4.5 5.6V12c0 5.9 7.5 9.5 7.5 9.5Z"/><path d="m9 11.8 2.2 2.2 3.8-4"/>',
  clock: '<circle cx="12" cy="12" r="8.8"/><path d="M12 7.5V12l3.2 2"/>',
  link: '<path d="M10 14.5a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 1 0-6.4-6.4l-1.5 1.5"/><path d="M14 9.5a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 1 0 6.4 6.4l1.5-1.5"/>',
  layers: '<path d="m12 3.5 9 4.8-9 4.8-9-4.8Z"/><path d="m3.6 12.8 8.4 4.5 8.4-4.5"/><path d="m3.6 17 8.4 4.5 8.4-4.5"/>',
  volume: '<path d="M4 9.5v5h3.5L12 19V5L7.5 9.5Z"/><path d="M15.5 9.2a4 4 0 0 1 0 5.6"/><path d="M18.2 6.8a7.4 7.4 0 0 1 0 10.4"/>',
  eye: '<path d="M2.8 12S6 5.5 12 5.5 21.2 12 21.2 12 18 18.5 12 18.5 2.8 12 2.8 12Z"/><circle cx="12" cy="12" r="3"/>',
  zap: '<path d="M13 2.8 4.5 13.5H11L9.8 21.2 18.5 10H12Z"/>',
  note: '<path d="M6 3.5h9L19.5 8v12.5h-13.5Z"/><path d="M14.5 3.5V8.5h5"/><path d="M9 13h6.5M9 16.8h6.5"/>',
  star: '<path d="m12 3.5 2.6 5.4 5.9.8-4.3 4.1 1 5.9-5.2-2.8-5.2 2.8 1-5.9L3.5 9.7l5.9-.8Z"/>',
  globe: '<circle cx="12" cy="12" r="8.8"/><path d="M3.2 12h17.6"/><path d="M12 3.2c2.4 2.4 3.6 5.4 3.6 8.8s-1.2 6.4-3.6 8.8c-2.4-2.4-3.6-5.4-3.6-8.8S9.6 5.6 12 3.2Z"/>',
  key: '<circle cx="8" cy="15.5" r="4.5"/><circle cx="8" cy="15.5" r="1.1"/><path d="m11.3 12.2 8.2-8.2"/><path d="m15.8 7.7 3 3"/><path d="m13.2 10.3 2.4 2.4"/>',
  unlink: '<path d="M9.5 14.5 5.8 18.2a4.2 4.2 0 0 1-6-6l3.7-3.7"/><path d="m14.5 9.5 3.7-3.7a4.2 4.2 0 0 1 6 6l-3.7 3.7"/><path d="m4 4 16 16"/>',
};
function icon(name, cls = "") {
  return `<svg class="ic ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}
function hydrateIcons(root = document) {
  root.querySelectorAll("[data-icon]").forEach((el) => {
    el.innerHTML = icon(el.dataset.icon);
    el.classList.add("icon-slot");
  });
}

const state = {
  links: [], stats: null, filter: "all", sort: "priority", search: "", tag: "",
  tags: [], knownStatus: new Map(), firstLoad: true, settings: null,
  nextCheckIn: null, expanded: new Set(), historyCache: new Map(),
  userInteracted: false, setupDismissed: false, resendReplace: false,
};
try { state.setupDismissed = sessionStorage.getItem("llm-setup-later") === "1"; } catch (_) {}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
let toastTimer;
function toast(msg, kind = "info") {
  const el = $("toast");
  const iconName = kind === "success" ? "check" : kind === "error" ? "alert" : "bell";
  el.innerHTML = `${icon(iconName, kind === "success" ? "ic-silver" : kind === "error" ? "ic-red" : "")}<span>${esc(msg)}</span>`;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3400);
}
async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch (_) {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  let data = {};
  try { data = await res.json(); } catch (_) {}
  if (res.status === 401) { location.href = "/login"; throw new Error("Login required"); }
  if (!res.ok) {
    // Structured errors carry a code the UI uses to jump to the right
    // setup step instead of leaving the user at a dead-end toast.
    // A 500 is never shown as a raw status code — plain words only.
    const detail = data.detail;
    const serverMessage = Array.isArray(detail)
      ? (detail[0] && detail[0].msg) || null
      : detail && typeof detail === "object" ? detail.message : detail;
    const err = new Error(
      res.status >= 500
        ? (serverMessage
           || "Something went wrong on the server. Try again; if it keeps happening, tell Muse the time.")
        : serverMessage || "That did not work. Check the details and try again.");
    if (detail && typeof detail === "object") err.code = detail.code;
    else if (data.code) err.code = data.code;
    err.status = res.status;
    throw err;
  }
  return data;
}

/* ---------------- celebration: coded confetti + WebAudio chime ---------------- */
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
function confetti() {
  if (reducedMotion) return;
  const canvas = $("confetti");
  const ctx = canvas.getContext("2d");
  canvas.width = innerWidth; canvas.height = innerHeight;
  canvas.classList.remove("hidden");
  const colors = ["#ffffff", "#e8e8e8", "#c9c9c9", "#9a9a9a", "#6f6f6f", "#d4d4d4"];
  const parts = Array.from({ length: 70 }, () => ({
    x: Math.random() * canvas.width,
    y: -30 - Math.random() * canvas.height * 0.35,
    w: 6 + Math.random() * 7, h: 8 + Math.random() * 9,
    vy: 2.4 + Math.random() * 3.4, vx: -1.4 + Math.random() * 2.8,
    rot: Math.random() * Math.PI, vr: -0.12 + Math.random() * 0.24,
    color: colors[Math.floor(Math.random() * colors.length)],
    circle: Math.random() < 0.35,
  }));
  const started = performance.now();
  (function frame(now) {
    const elapsed = now - started;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (const p of parts) {
      p.x += p.vx + Math.sin((elapsed / 300) + p.rot) * 0.7;
      p.y += p.vy; p.rot += p.vr;
      ctx.save();
      ctx.translate(p.x, p.y); ctx.rotate(p.rot);
      ctx.globalAlpha = Math.max(0, 1 - elapsed / 2600);
      ctx.fillStyle = p.color;
      if (p.circle) { ctx.beginPath(); ctx.arc(0, 0, p.w / 2, 0, 7); ctx.fill(); }
      else ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
      ctx.restore();
    }
    if (elapsed < 2600) requestAnimationFrame(frame);
    else { ctx.clearRect(0, 0, canvas.width, canvas.height); canvas.classList.add("hidden"); }
  })(started);
}
let audioCtx = null;
function chime() {
  if (!state.settings || !state.settings.sound_enabled || !state.userInteracted) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const notes = [659.25, 783.99, 987.77, 1318.51]; // E5 G5 B5 E6
    notes.forEach((freq, i) => {
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine"; osc.frequency.value = freq;
      const t = audioCtx.currentTime + i * 0.13;
      gain.gain.setValueAtTime(0.0001, t);
      gain.gain.exponentialRampToValueAtTime(0.16, t + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.55);
      osc.connect(gain).connect(audioCtx.destination);
      osc.start(t); osc.stop(t + 0.6);
    });
  } catch (_) {}
}
["pointerdown", "keydown"].forEach((ev) =>
  addEventListener(ev, () => { state.userInteracted = true; }, { once: true }));

/* ---------------- rendering ---------------- */
function intervalText(sec) {
  if (sec < 60) return `${sec} seconds`;
  const m = sec / 60;
  return `${Number.isInteger(m) ? m : m.toFixed(1)} minute${m === 1 ? "" : "s"}`;
}
function countdownText(sec) {
  if (sec <= 0) return "due now";
  if (sec < 60) return `in ${sec}s`;
  return `in ${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, "0")}s`;
}
function renderStats() {
  const s = state.stats;
  if (!s) return;
  $("statTotal").textContent = s.total;
  $("statWorking").textContent = s.working;
  $("statNotWorking").textContent = s.not_working;
  $("statPinned").textContent = s.pinned;
  $("statChecking").textContent = s.currently_checking;
  $("statWorkingToday").textContent = s.working_today ?? "–";
  $("statAvgResponse").textContent =
    s.avg_response_ms === null || s.avg_response_ms === undefined ? "–" : `${s.avg_response_ms} ms`;
  $("statSuccessRate").textContent =
    s.success_rate === null || s.success_rate === undefined ? "–" : `${s.success_rate}%`;
  $("brandDot").classList.toggle("paused", !s.monitoring_active);
  state.nextCheckIn = s.next_check_in_seconds;
  renderMonitorLine();
}
function renderMonitorLine() {
  const s = state.stats;
  if (!s) return;
  if (!s.monitoring_active) {
    $("monitorLine").textContent = "Monitoring paused";
  } else if (state.nextCheckIn !== null && s.not_working > 0) {
    $("monitorLine").textContent =
      `Monitoring active · every ${intervalText(s.interval_seconds)} · next check ${countdownText(state.nextCheckIn)} · BDT`;
  } else {
    $("monitorLine").textContent =
      `Monitoring active · every ${intervalText(s.interval_seconds)} · BDT`;
  }
}
setInterval(() => {
  if (state.nextCheckIn !== null && state.nextCheckIn > 0) state.nextCheckIn -= 1;
  renderMonitorLine();
  document.querySelectorAll("[data-countdown]").forEach((el) => {
    let sec = Number(el.dataset.countdown);
    if (sec > 0) { sec -= 1; el.dataset.countdown = sec; }
    const text = `Next check ${countdownText(sec)}`;
    if (el.textContent !== text) el.textContent = text;
  });
}, 1000);

function avatarHtml(link) {
  let host = link.url, origin = "";
  try { const u = new URL(link.url); host = u.hostname; origin = u.origin; } catch (_) {}
  let hash = 0;
  for (const ch of host) hash = (hash * 31 + ch.charCodeAt(0)) % 360;
  const letter = (host.replace(/^www\./, "").match(/[a-z0-9]/i) || ["?"])[0].toUpperCase();
  // Black/gray family only (green is reserved for working links):
  // silver-to-charcoal depth varied per host.
  const light = 34 + (hash % 24);           // 34-57% gray
  return `<div class="avatar" style="background:linear-gradient(145deg,hsl(0 0% ${light}%),hsl(0 0% ${Math.max(16, light - 16)}%))" aria-hidden="true">
    <span>${esc(letter)}</span>
    ${origin ? `<img src="${esc(origin)}/favicon.ico" alt="" loading="lazy" onerror="this.remove()">` : ""}
  </div>`;
}

function sparklineHtml(history) {
  const points = [...history].reverse()
    .filter((h) => h.response_ms !== null && h.response_ms !== undefined);
  if (points.length < 2) return "";
  const w = 320, h = 64, pad = 6;
  const max = Math.max(...points.map((p) => p.response_ms), 1);
  const coords = points.map((p, i) => [
    pad + (i / (points.length - 1)) * (w - pad * 2),
    h - pad - (p.response_ms / max) * (h - pad * 2),
  ]);
  const line = coords.map((c) => c.map((n) => n.toFixed(1)).join(",")).join(" ");
  const dots = coords.map((c, i) =>
    `<circle cx="${c[0].toFixed(1)}" cy="${c[1].toFixed(1)}" r="3"
      class="${points[i].working ? "spark-ok" : "spark-bad"}"/>`).join("");
  return `<svg class="sparkline" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <polyline points="${line}"/>${dots}</svg>`;
}

function detailsHtml(link) {
  const data = state.historyCache.get(link.id);
  if (!data) return '<div class="details"><p class="muted">Loading history…</p></div>';
  const s = data.summary;
  const recent = data.history.slice(0, 8).map((h) => `
    <li>
      <span class="hist-dot ${h.working ? "ok" : "bad"}"></span>
      <span class="hist-when">${esc(h.checked_bdt || "")}</span>
      <span class="hist-what">${h.working ? "Working" : "Not working"}${
        h.http_status ? ` · HTTP ${esc(h.http_status)}` : ""}${
        h.response_ms !== null && h.response_ms !== undefined ? ` · ${esc(h.response_ms)} ms` : ""}${
        h.error ? ` · ${esc(h.error)}` : ""}</span>
    </li>`).join("");
  return `<div class="details">
    <div class="details-grid">
      <div><dt>Success rate</dt><dd>${s.success_rate === null ? "–" : `${s.success_rate}%`}</dd></div>
      <div><dt>Total checks</dt><dd>${esc(s.total_checks)}</dd></div>
      <div><dt>Successful</dt><dd>${esc(s.successful_checks)}</dd></div>
      <div><dt>Avg response</dt><dd>${s.avg_response_ms === null ? "–" : `${s.avg_response_ms} ms`}</dd></div>
    </div>
    ${sparklineHtml(data.history)}
    ${recent ? `<ul class="history-list">${recent}</ul>`
             : '<p class="muted">No checks recorded yet.</p>'}
  </div>`;
}

function cardHtml(link) {
  const working = link.status === "working";
  const badge = link.currently_checking
    ? `<span class="badge checking"><span class="badge-dot"></span>CHECKING</span>`
    : link.paused
      ? `<span class="badge paused">${icon("pause", "ic-sm")}PAUSED</span>`
      : working
        ? `<span class="badge working"><span class="badge-dot"></span>WORKING</span>`
        : `<span class="badge not-working"><span class="badge-dot"></span>NOT WORKING</span>`;
  const meta = [];
  meta.push(`<div><dt>${icon("clock", "ic-sm")} Last checked</dt><dd>${esc(link.last_checked_bdt || "Not checked yet")}</dd></div>`);
  if (link.first_working_bdt)
    meta.push(`<div><dt>${icon("check", "ic-sm")} First working</dt><dd>${esc(link.first_working_bdt)}</dd></div>`);
  if (link.http_status !== null && link.http_status !== undefined)
    meta.push(`<div><dt>${icon("globe", "ic-sm")} HTTP status</dt><dd>${esc(link.http_status)}</dd></div>`);
  if (link.response_ms !== null && link.response_ms !== undefined)
    meta.push(`<div><dt>${icon("zap", "ic-sm")} Response time</dt><dd>${esc(link.response_ms)} ms</dd></div>`);
  if (link.last_error)
    meta.push(`<div><dt>${icon("alert", "ic-sm")} Last error</dt><dd class="error">${esc(link.last_error)}</dd></div>`);
  meta.push(`<div><dt>${icon("activity", "ic-sm")} Checks</dt><dd>${esc(link.check_count)}</dd></div>`);
  if (!working && !link.paused && link.next_check_in_seconds !== null
      && link.next_check_in_seconds !== undefined && !link.currently_checking)
    meta.push(`<div><dt>${icon("refresh", "ic-sm")} Next check</dt>
      <dd data-countdown="${esc(link.next_check_in_seconds)}">Next check ${countdownText(link.next_check_in_seconds)}</dd></div>`);

  const tags = (link.tags || []).map((t) =>
    `<button type="button" class="chip" data-tag="${esc(t)}">${icon("tag", "ic-sm")}${esc(t)}</button>`).join("");
  const expanded = state.expanded.has(link.id);
  return `
  <article class="card glass ${working ? "working" : "not-working"}${link.paused ? " is-paused" : ""}" data-id="${link.id}">
    <div class="card-head">
      ${avatarHtml(link)}
      <div class="card-titlewrap">
        <h3 class="card-title">${link.pinned ? icon("pin", "ic-pin") : ""}${esc(link.display_title)}</h3>
        <div class="card-url"><a href="${esc(link.url)}" target="_blank" rel="noopener noreferrer">${esc(link.url)}</a></div>
        ${tags ? `<div class="chips">${tags}</div>` : ""}
        ${link.note ? `<p class="card-note">${icon("note", "ic-sm")} ${esc(link.note)}</p>` : ""}
      </div>
      ${badge}
    </div>
    <dl class="meta">${meta.join("")}</dl>
    ${expanded ? detailsHtml(link) : ""}
    <div class="card-actions">
      <button class="pill-btn ${link.pinned ? "pinned-on" : ""}" data-act="pin">
        ${icon("pin")}${link.pinned ? "Pinned" : "Pin"}</button>
      ${working
        ? `<button class="pill-btn" data-act="reset">${icon("reset")}Reset / reactivate</button>`
        : `<button class="pill-btn" data-act="check" ${link.currently_checking || link.paused ? "disabled" : ""}>${icon("refresh")}Check now</button>`}
      <button class="pill-btn" data-act="pause">
        ${icon(link.paused ? "play" : "pause")}${link.paused ? "Resume" : "Pause"}</button>
      <button class="pill-btn" data-act="copy">${icon("copy")}Copy URL</button>
      <a class="pill-btn" href="${esc(link.url)}" target="_blank" rel="noopener noreferrer">${icon("external")}Open</a>
      <button class="pill-btn" data-act="details">${icon("chart")}Details ${icon("chevron", expanded ? "ic-flip" : "")}</button>
      <button class="pill-btn" data-act="edit">${icon("edit")}Edit</button>
      <button class="pill-btn danger" data-act="delete">${icon("trash")}Delete</button>
    </div>
  </article>`;
}
/* Diffing render: unchanged cards keep their DOM node (no rebuild, no
   image reload, no layout thrash on every 5s poll). The countdown value
   is excluded from the signature and patched in place instead. */
const cardSignatures = new Map();
function cardSignature(html) {
  return html.replace(/data-countdown="\d+"/, "data-countdown")
             .replace(/Next check [^<]+/, "Next check");
}
function renderLinks() {
  const container = $("cards");
  const existing = new Map();
  for (const node of container.children) existing.set(Number(node.dataset.id), node);
  const seen = new Set();
  let cursor = container.firstChild;
  for (const link of state.links) {
    seen.add(link.id);
    const html = cardHtml(link);
    const sig = cardSignature(html);
    let node = existing.get(link.id);
    if (!node || cardSignatures.get(link.id) !== sig) {
      const tpl = document.createElement("template");
      tpl.innerHTML = html.trim();
      const fresh = tpl.content.firstElementChild;
      if (node) node.replaceWith(fresh);
      node = fresh;
      cardSignatures.set(link.id, sig);
    } else if (link.next_check_in_seconds !== null
               && link.next_check_in_seconds !== undefined) {
      const cd = node.querySelector("[data-countdown]");
      if (cd) {
        cd.dataset.countdown = link.next_check_in_seconds;
        cd.textContent = `Next check ${countdownText(link.next_check_in_seconds)}`;
      }
    }
    if (node !== cursor) container.insertBefore(node, cursor);
    cursor = node.nextSibling;
  }
  for (const [id, node] of existing) {
    if (!seen.has(id)) { node.remove(); cardSignatures.delete(id); }
  }
  const empty = state.links.length === 0;
  $("empty").classList.toggle("hidden", !empty);
  if (empty) {
    const filtering = state.search || state.tag || state.filter !== "all";
    const total = state.stats ? state.stats.total : 0;
    $("emptyTitle").textContent = filtering && total > 0
      ? "No links match" : "No links here yet";
    $("emptyText").textContent = filtering && total > 0
      ? "Nothing matches this search or filter. Clear the search or pick All to see every link."
      : "Paste a link in the box above and tap Add link. The server checks it automatically — even when this page is closed — and alerts you the moment it turns WORKING.";
    $("emptyAddBtn").classList.toggle("hidden", !!(filtering && total > 0));
  }
  renderTagBar();
}
$("emptyAddBtn").addEventListener("click", () => highlightField($("addUrl")));
let tagBarSignature = "";
function renderTagBar() {
  const bar = $("tagBar");
  if (!state.tags.length) {
    if (tagBarSignature !== "") { bar.classList.add("hidden"); bar.innerHTML = ""; tagBarSignature = ""; }
    return;
  }
  bar.classList.remove("hidden");
  const html =
    `<button type="button" class="chip ${state.tag === "" ? "chip-on" : ""}" data-tag="">${icon("tag", "ic-sm")}All tags</button>` +
    state.tags.map((t) =>
      `<button type="button" class="chip ${state.tag.toLowerCase() === t.tag.toLowerCase() ? "chip-on" : ""}"
        data-tag="${esc(t.tag)}">${icon("tag", "ic-sm")}${esc(t.tag)} <span class="chip-count">${t.count}</span></button>`).join("");
  if (html !== tagBarSignature) { bar.innerHTML = html; tagBarSignature = html; }
}
$("tagBar").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-tag]");
  if (!btn) return;
  state.tag = btn.dataset.tag;
  refresh().catch(() => {});
});
$("cards").addEventListener("click", (e) => {
  const chip = e.target.closest("button.chip[data-tag]");
  if (chip) { state.tag = chip.dataset.tag; refresh().catch(() => {}); }
});

/* ---------------- guided email setup (dashboard + Settings) ----------------
   One state machine, driven by the server's setup_step:
   resend_key -> gmail -> verify -> done. Only the current step needs
   action; locked steps say in one line what to do first. Errors jump the
   user to the right field (scroll + focus + highlight), never a dead end. */
const SETUP_STEPS = [
  { id: "resend_key", label: "Add Resend API key", icon: "key",
    lockedHint: "First add your Resend API key (Step 1)." },
  { id: "gmail", label: "Enter your Gmail", icon: "mail",
    lockedHint: "Then enter your Gmail (Step 2)." },
  { id: "verify", label: "Enter verification code", icon: "shield",
    lockedHint: "We email a 6-digit code to verify your Gmail (Step 3)." },
  { id: "done", label: "Send test email", icon: "check",
    lockedHint: "Finish verification, then send a test email (Step 4)." },
];
function setupStepStates(s) {
  const done = {
    resend_key: !!s.email_configured,
    gmail: !!s.notification_email,
    verify: !!s.email_verified,
    done: !!s.email_verified,
  };
  const current = s.setup_step || "resend_key";
  return SETUP_STEPS.map((step) => ({
    ...step,
    state: done[step.id] && step.id !== current ? "done"
      : step.id === current ? (current === "done" ? "done" : "current")
      : "locked",
  }));
}
function renderSteps(el, s) {
  if (!el || !s) return;
  el.innerHTML = setupStepStates(s).map((step, i) => `
    <li class="step step-${step.state}" aria-current="${step.state === "current" ? "step" : "false"}">
      <span class="step-badge">${step.state === "done" ? icon("check", "ic-sm")
        : step.state === "locked" ? icon("shield", "ic-sm") : String(i + 1)}</span>
      <span class="step-text"><strong>${esc(step.label)}</strong>
      ${step.state === "locked" ? `<small>${esc(step.lockedHint)}</small>`
        : step.state === "current" ? `<small>Do this now</small>`
        : `<small>Done</small>`}</span>
    </li>`).join("");
}
function highlightField(el) {
  if (!el) return;
  el.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "center" });
  el.classList.remove("field-highlight");
  void el.offsetWidth; // restart the animation
  el.classList.add("field-highlight");
  setTimeout(() => el.focus({ preventScroll: true }), reducedMotion ? 0 : 350);
  setTimeout(() => el.classList.remove("field-highlight"), 2600);
}
/* Jump to the field that fixes a structured setup error. */
function jumpToSetupStep(code, inSettings) {
  if (code === "email_not_configured") {
    if (inSettings) highlightField($("setResendKey"));
    else {
      state.setupDismissed = false;
      renderEmailSetup();
      highlightField($("setupResendKey"));
    }
  } else if (code === "gmail_missing" || code === "invalid_email") {
    highlightField(inSettings ? $("setEmail") : $("setupEmail"));
  } else if (code === "gmail_not_verified" || code === "bad_code") {
    highlightField(inSettings ? $("verifyCode") : $("setupCode"));
  }
}
let resendCooldownUntil = 0;
function startResendCooldown() {
  resendCooldownUntil = Date.now() + 30000;
  tickResendCooldown();
}
function tickResendCooldown() {
  const left = Math.ceil((resendCooldownUntil - Date.now()) / 1000);
  for (const id of ["setupResendCodeBtn", "resendCodeBtn"]) {
    const btn = $(id);
    if (!btn) continue;
    btn.disabled = left > 0;
    btn.querySelector("span:last-child").textContent =
      left > 0 ? `Resend code (${left}s)` : "Resend code";
  }
  if (left > 0) setTimeout(tickResendCooldown, 500);
}
function renderDbBanner(s) {
  const temporary = s && s.database_persistent === false;
  $("dbBanner").classList.toggle("hidden", !temporary);
  $("dbBannerSettings").classList.toggle("hidden", !temporary);
}
function renderEmailSetup() {
  const s = state.settings;
  const card = $("emailSetupCard");
  renderDbBanner(s);
  if (!s) { card.classList.add("hidden"); return; }
  renderSteps($("setupSteps"), s);
  renderSteps($("settingsSteps"), s);
  const verified = s.setup_step === "done";
  if (verified) {
    card.classList.remove("hidden");
    $("setupForm").classList.add("hidden");
    $("setupDone").classList.remove("hidden");
    $("setupLaterBtn").classList.add("hidden");
    $("setupTitle").textContent = "Email alerts are on";
    $("setupText").innerHTML =
      `When any link turns <strong>WORKING</strong>, the alert email goes to your Gmail.`;
    $("setupDoneText").textContent =
      `Email alerts on — sending to ${s.notification_email}`;
    return;
  }
  if (state.setupDismissed) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");
  $("setupForm").classList.remove("hidden");
  $("setupDone").classList.add("hidden");
  $("setupLaterBtn").classList.remove("hidden");
  $("setupTitle").textContent = "Get notified on Gmail";
  $("setupText").innerHTML =
    `Four quick steps. The moment any monitored link turns
     <strong>WORKING</strong>, we email that Gmail — even
     when this page is closed.`;
  // Step 1 panel only while the key is the missing piece.
  $("setupResendPanel").classList.toggle("hidden", s.setup_step !== "resend_key");
  if (s.notification_email && document.activeElement !== $("setupEmail"))
    $("setupEmail").value = s.notification_email;
  // Step 2 button: one tap saves + sends the code once the key exists.
  $("setupSendLabel").textContent = s.email_configured
    ? (s.notification_email ? "Save Gmail & send code" : "Save Gmail & send code")
    : "Save Gmail";
  const hint = $("setupGmailHint");
  if (!s.email_configured && s.notification_email) {
    hint.textContent = "Your Gmail is saved. Add your Resend API key in Step 1 above, then we can email your verification code.";
    hint.classList.remove("hidden");
  } else if (!s.email_configured) {
    hint.textContent = "You can save your Gmail now, but the verification code can only be emailed after Step 1.";
    hint.classList.remove("hidden");
  } else {
    hint.classList.add("hidden");
  }
  // Step 3 appears only after a code was actually sent.
  $("setupCodeRow").classList.toggle("hidden", !s.verification_code_sent);
  if (s.verification_code_sent && !$("setupStatus").dataset.sticky) {
    $("setupStatus").textContent =
      `We emailed a 6-digit code to ${s.notification_email}. Enter it above.`;
  } else if (s.setup_step === "verify" && !s.verification_code_sent) {
    $("setupStatus").textContent =
      "Tap Save Gmail & send code and we will email your 6-digit code.";
  } else if (s.setup_step === "resend_key") {
    $("setupStatus").textContent = "";
  }
}
function validEmail(value) {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value.trim());
}
/* Shared by dashboard + Settings: save Gmail, and when email sending is
   configured immediately send the verification code in the same flow. */
async function saveGmailAndMaybeSendCode(emailInput, statusEl, inSettings) {
  const email = emailInput.value.trim();
  if (!validEmail(email)) {
    statusEl.textContent = "Enter a valid Gmail address, like yourname@gmail.com.";
    highlightField(emailInput);
    return;
  }
  const saved = await api("/api/settings/email", {
    method: "POST", body: JSON.stringify({ email }) });
  renderSettings(saved);
  if (!saved.email_configured) {
    statusEl.textContent =
      "Gmail saved. Now do Step 1: add your Resend API key so we can email your verification code.";
    jumpToSetupStep("email_not_configured", inSettings);
    return;
  }
  const r = await api("/api/settings/email/send-verification", { method: "POST" });
  startResendCooldown();
  statusEl.dataset.sticky = "1";
  statusEl.textContent = r.message + " Enter the 6-digit code from that email.";
  await loadSettings();
  highlightField(inSettings ? $("verifyCode") : $("setupCode"));
}
async function resendVerificationCode(statusEl, inSettings) {
  try {
    const r = await api("/api/settings/email/send-verification", { method: "POST" });
    startResendCooldown();
    statusEl.dataset.sticky = "1";
    statusEl.textContent = r.message + " Enter the newest 6-digit code.";
    await loadSettings();
  } catch (err) {
    statusEl.textContent = err.message;
    jumpToSetupStep(err.code, inSettings);
  }
}
$("setupSaveKeyBtn").addEventListener("click", () =>
  saveResendKeyFrom($("setupResendKey"), $("setupSaveKeyBtn"), false));
$("setupResendKey").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("setupSaveKeyBtn").click(); }
});
$("setupSendBtn").addEventListener("click", async () => {
  const btn = $("setupSendBtn");
  btn.disabled = true;
  try {
    await saveGmailAndMaybeSendCode($("setupEmail"), $("setupStatus"), false);
  } catch (err) {
    $("setupStatus").textContent = err.message;
    jumpToSetupStep(err.code, false);
  }
  btn.disabled = false;
});
$("setupVerifyBtn").addEventListener("click", async () => {
  try {
    renderSettings(await api("/api/settings/email/verify", { method: "POST",
      body: JSON.stringify({ code: $("setupCode").value }) }));
    delete $("setupStatus").dataset.sticky;
    toast("Gmail verified — working-link alerts will be emailed to you.", "success");
    confetti(); chime();
  } catch (err) {
    $("setupStatus").textContent = err.message;
    jumpToSetupStep(err.code, false);
  }
});
$("setupResendCodeBtn").addEventListener("click", () =>
  resendVerificationCode($("setupStatus"), false));
$("setupLaterBtn").addEventListener("click", () => {
  state.setupDismissed = true;
  try { sessionStorage.setItem("llm-setup-later", "1"); } catch (_) {}
  renderEmailSetup();
});
$("setupChangeBtn").addEventListener("click", async () => {
  openSheet("settingsBackdrop");
  try { await loadSettings(); } catch (err) { toast(err.message, "error"); }
  highlightField($("setEmail"));
});
$("setupTestBtn").addEventListener("click", async () => {
  try {
    const r = await api("/api/settings/email/test", { method: "POST" });
    toast(r.message, "success");
  } catch (err) { toast(err.message, "error"); jumpToSetupStep(err.code, false); }
});
/* Disconnect the notification Gmail. Keeps the Resend key, links and
   history; guided steps fall back to entering a Gmail again. */
async function disconnectEmail() {
  const email = state.settings && state.settings.notification_email;
  if (!email) return;
  if (!confirm(`Disconnect ${email}? Working-link alert emails will stop ` +
               "until you connect a Gmail again. Your Resend API key, " +
               "links and history stay.")) return;
  try {
    const r = await api("/api/settings/email", { method: "DELETE" });
    state.setupDismissed = false;
    try { sessionStorage.removeItem("llm-setup-later"); } catch (_) {}
    $("setEmail").value = "";
    $("setupEmail").value = "";
    renderSettings(r);
    toast(r.message, "success");
  } catch (err) { toast(err.message, "error"); }
}
$("setupDisconnectBtn").addEventListener("click", disconnectEmail);
$("disconnectEmailBtn").addEventListener("click", disconnectEmail);

/* ---------------- notifications (page open) ---------------- */
function notifyWorking(link) {
  toast(`${link.display_title} is now WORKING!`, "success");
  confetti();
  chime();
  if ("Notification" in window && Notification.permission === "granted") {
    const detected = link.first_working_at ? Date.parse(link.first_working_at) : NaN;
    const n = new Notification("Your link is now WORKING!", {
      body: `${link.display_title}\n${link.url}` +
        (link.first_working_bdt ? `\nDetected: ${link.first_working_bdt}` : ""),
      tag: `link-working-${link.id}`,
      renotify: true,
      timestamp: Number.isNaN(detected) ? Date.now() : detected,
      vibrate: [200, 100, 200],
      icon: "/favicon.svg",
      badge: "/favicon.svg",
    });
    n.onclick = () => { window.focus(); n.close(); };
  }
}
function observeTransitions(links) {
  for (const link of links) {
    const prev = state.knownStatus.get(link.id);
    if (!state.firstLoad && prev === "not_working" && link.status === "working") {
      notifyWorking(link);
    }
    state.knownStatus.set(link.id, link.status);
  }
  state.firstLoad = false;
}

/* ---------------- data loading: SSE + polling fallback ---------------- */
async function refresh() {
  const params = new URLSearchParams({
    search: state.search, filter: state.filter, sort: state.sort, tag: state.tag,
  });
  const data = await api(`/api/links?${params}`);
  state.links = data.links;
  state.stats = data.stats;
  state.tags = data.tags || [];
  observeTransitions(data.links);
  renderLinks();
  renderStats();
  scheduleCheckDue();
}
let refreshQueued = false;
function queueRefresh() {
  if (refreshQueued) return;
  refreshQueued = true;
  setTimeout(async () => {
    refreshQueued = false;
    try { await refresh(); } catch (_) {}
  }, 250);
}
function connectEvents() {
  if (!("EventSource" in window)) return;
  // Serverless (Vercel): no long-lived SSE — 5s polling + check-due-now
  // drive live updates instead, with no reconnect error spam.
  if (state.settings && state.settings.serverless) return;
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try {
      const event = JSON.parse(ev.data);
      if (event.type === "link_working" && event.link) {
        const prev = state.knownStatus.get(event.link.id);
        state.knownStatus.set(event.link.id, "working");
        state.historyCache.delete(event.link.id);
        if (!state.firstLoad && prev !== "working") notifyWorking(event.link);
      }
      if (event.link) state.historyCache.delete(event.link.id);
      queueRefresh();
    } catch (_) {}
  };
  es.onerror = () => { /* browser auto-reconnects; polling covers gaps */ };
}
setInterval(() => {
  if (document.visibilityState === "visible") refresh().catch(() => {});
}, 5000);

/* ---------------- actions ---------------- */
$("addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("addBtn");
  let url = $("addUrl").value.trim();
  if (!url) {
    toast("Paste a link first, like https://example.com/page", "error");
    highlightField($("addUrl"));
    return;
  }
  if (!/^https?:\/\//i.test(url)) url = "https://" + url;
  try { new URL(url); } catch (_) {
    toast("That does not look like a link. Check it and try again.", "error");
    highlightField($("addUrl"));
    return;
  }
  btn.disabled = true;
  try {
    await api("/api/links", {
      method: "POST",
      body: JSON.stringify({
        title: $("addTitle").value, url,
        tags: $("addTags").value, note: $("addNote").value,
      }),
    });
    $("addTitle").value = ""; $("addUrl").value = "";
    $("addTags").value = ""; $("addNote").value = "";
    toast("Link added — first check starting…", "success");
    await refresh();
  } catch (err) { toast(err.message, "error"); highlightField($("addUrl")); }
  btn.disabled = false;
});

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) {}
    ta.remove();
    return ok;
  }
}

$("cards").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-act]");
  if (!btn) return;
  const card = btn.closest(".card");
  const id = Number(card.dataset.id);
  const link = state.links.find((l) => l.id === id);
  try {
    if (btn.dataset.act === "pin") {
      await api(`/api/links/${id}/pin`, { method: "POST",
        body: JSON.stringify({ pinned: !link.pinned }) });
    } else if (btn.dataset.act === "pause") {
      await api(`/api/links/${id}/pause`, { method: "POST",
        body: JSON.stringify({ paused: !link.paused }) });
      toast(link.paused ? "Monitoring resumed — checking soon." :
        "Paused — this link will not be checked until you resume it.", "success");
    } else if (btn.dataset.act === "copy") {
      toast(await copyText(link.url) ? "URL copied." : "Copy failed — long-press the URL instead.",
        "success");
      return;
    } else if (btn.dataset.act === "details") {
      if (state.expanded.has(id)) {
        state.expanded.delete(id);
      } else {
        state.expanded.add(id);
        renderLinks();
        state.historyCache.set(id, await api(`/api/links/${id}/history`));
      }
      renderLinks();
      return;
    } else if (btn.dataset.act === "check") {
      btn.disabled = true;
      const updated = await api(`/api/links/${id}/check-now`, { method: "POST" });
      state.historyCache.delete(id);
      if (updated.status !== "working")
        toast(`Still not working${updated.last_error ? ": " + updated.last_error : ""}`, "error");
      // Working case is celebrated by the transition observer / SSE.
    } else if (btn.dataset.act === "reset") {
      if (!confirm("Reset this working link? Monitoring will start again and " +
                   "you'll be notified when it works again.")) return;
      await api(`/api/links/${id}/reset`, { method: "POST" });
      state.knownStatus.set(id, "not_working");
      toast("Link reset — monitoring again.", "success");
    } else if (btn.dataset.act === "delete") {
      if (!confirm(`Delete "${link.display_title}"?`)) return;
      await api(`/api/links/${id}`, { method: "DELETE" });
      state.knownStatus.delete(id);
      state.expanded.delete(id);
      state.historyCache.delete(id);
      toast("Link deleted.", "success");
    } else if (btn.dataset.act === "edit") {
      openEdit(link);
      return;
    }
    await refresh();
  } catch (err) { toast(err.message, "error"); queueRefresh(); }
});

$("checkAllBtn").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.disabled = true;
  btn.innerHTML = `${icon("refresh", "ic-spin")}Checking…`;
  try {
    const r = await api("/api/links/check-all", { method: "POST" });
    toast(r.checked ? `Checked ${r.checked} not-working link${r.checked === 1 ? "" : "s"}.`
                    : "Nothing to check — every link is working or paused.", "success");
    await refresh();
  } catch (err) { toast(err.message, "error"); }
  btn.disabled = false;
  btn.innerHTML = `${icon("refresh")}Check all not-working now`;
});

/* ---------------- bulk add / activity / import ---------------- */
function openSheet(id) { $(id).classList.remove("hidden"); }
function closeSheet(id) { $(id).classList.add("hidden"); }
[["bulkBtn", "bulkBackdrop"], ["activityBtn", "activityBackdrop"]].forEach(([btn, sheet]) => {
  $(btn).addEventListener("click", async () => {
    openSheet(sheet);
    if (sheet === "activityBackdrop") loadActivity();
    if (sheet === "bulkBackdrop") $("bulkText").focus();
  });
});
[["bulkClose", "bulkBackdrop"], ["activityClose", "activityBackdrop"],
 ["settingsClose", "settingsBackdrop"], ["editClose", "editBackdrop"]].forEach(([btn, sheet]) => {
  $(btn).addEventListener("click", () => closeSheet(sheet));
  $(sheet).addEventListener("click", (e) => {
    if (e.target === e.currentTarget) closeSheet(sheet);
  });
});
$("bulkSubmitBtn").addEventListener("click", async () => {
  const btn = $("bulkSubmitBtn");
  btn.disabled = true;
  try {
    const r = await api("/api/links/bulk", { method: "POST", body: JSON.stringify({
      text: $("bulkText").value, tags: $("bulkTags").value }) });
    const result = $("bulkResult");
    result.classList.remove("hidden");
    result.innerHTML =
      `<p class="bulk-summary">${icon("check", "ic-silver")} Added ${r.added_count}` +
      (r.skipped_count ? ` · ${icon("alert", "ic-red")} Skipped ${r.skipped_count}` : "") + `</p>` +
      (r.skipped.length
        ? `<ul>${r.skipped.map((s) =>
            `<li><code>${esc(s.line)}</code> — ${esc(s.reason)}</li>`).join("")}</ul>`
        : "");
    if (r.added_count) { $("bulkText").value = ""; await refresh(); }
  } catch (err) { toast(err.message, "error"); }
  btn.disabled = false;
});
const ACTIVITY_ICONS = {
  added: "plus", working: "check", reset: "reset", paused: "pause",
  resumed: "play", edited: "edit", deleted: "trash",
  email_verified: "mail", imported: "upload",
  resend_key_added: "key", resend_key_removed: "key",
  email_disconnected: "unlink", push_key_rotated: "bell",
};
async function loadActivity() {
  try {
    const data = await api("/api/activity?limit=60");
    $("activityList").innerHTML = data.activity.length
      ? data.activity.map((a) => `
        <div class="activity-item">
          <span class="activity-icon ${a.event === "working" ? "is-working" : ""}">${icon(ACTIVITY_ICONS[a.event] || "activity")}</span>
          <div><p>${esc(a.message)}</p><small>${esc(a.created_bdt || "")}</small></div>
        </div>`).join("")
      : '<p class="muted">Nothing yet. Add a link and events will appear here.</p>';
  } catch (err) { toast(err.message, "error"); }
}
$("importBtn").addEventListener("click", () => $("importFile").click());
$("importFile").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  try {
    const data = JSON.parse(await file.text());
    const r = await api("/api/import", { method: "POST", body: JSON.stringify({ data }) });
    toast(`Import done: added ${r.added_count}, skipped ${r.skipped_count} (duplicates/invalid).`,
      "success");
    await refresh();
  } catch (err) { toast("Import failed: " + err.message, "error"); }
});

let searchTimer;
$("search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.search = e.target.value; refresh().catch(() => {}); }, 300);
});
$("filterSeg").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-filter]");
  if (!btn) return;
  state.filter = btn.dataset.filter;
  document.querySelectorAll("#filterSeg button").forEach((b) =>
    b.classList.toggle("active", b === btn));
  refresh().catch(() => {});
});
$("sortSel").addEventListener("change", (e) => {
  state.sort = e.target.value;
  refresh().catch(() => {});
});

/* keyboard shortcuts: / = search, n = new link */
addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" ||
            t.tagName === "SELECT" || t.isContentEditable)) return;
  if (e.key === "/") { e.preventDefault(); $("search").focus(); }
  else if (e.key.toLowerCase() === "n") { e.preventDefault(); $("addUrl").focus(); }
});

/* ---------------- edit sheet ---------------- */
let editingId = null;
function openEdit(link) {
  editingId = link.id;
  $("editTitle").value = link.title || "";
  $("editUrl").value = link.url;
  $("editTags").value = (link.tags || []).join(", ");
  $("editNote").value = link.note || "";
  openSheet("editBackdrop");
}
$("editSaveBtn").addEventListener("click", async () => {
  const btn = $("editSaveBtn");
  if (btn.disabled) return;
  btn.disabled = true;
  try {
    await api(`/api/links/${editingId}`, { method: "PATCH", body: JSON.stringify({
      title: $("editTitle").value, url: $("editUrl").value,
      tags: $("editTags").value, note: $("editNote").value }) });
    closeSheet("editBackdrop");
    toast("Saved.", "success");
    await refresh();
  } catch (err) { toast(err.message, "error"); }
  btn.disabled = false;
});
["editTitle", "editUrl", "editTags", "editNote"].forEach((id) =>
  $(id).addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("editSaveBtn").click(); }
  }));

/* ---------------- settings sheet ---------------- */
function renderResendSettings(s) {
  $("securityWarning").classList.toggle("hidden", !s.security_warning);
  const status = $("resendKeyStatus");
  const form = $("resendKeyForm");
  const saved = $("resendKeySaved");
  const fromInput = $("setResendFrom");
  const fromEnv = s.resend_from_source === "env";
  if (document.activeElement !== fromInput)
    fromInput.value = s.resend_from_settings || "";
  fromInput.disabled = fromEnv;
  $("saveResendFromBtn").disabled = fromEnv;
  $("resendFromStatus").textContent = fromEnv
    ? `Sender is set via the RESEND_FROM server setting (${s.resend_from}) and takes precedence.`
    : s.resend_from_source === "settings"
      ? `Emails are sent from ${s.resend_from}.`
      : `Default sender ${s.resend_from} — it can only email your own Resend account address until you verify a domain in Resend.`;

  if (s.resend_key_status === "env") {
    state.resendReplace = false;
    form.classList.add("hidden");
    saved.classList.remove("hidden");
    $("resendKeyMasked").textContent = s.resend_key_masked;
    $("replaceResendKeyBtn").disabled = true;
    $("removeResendKeyBtn").disabled = true;
    status.innerHTML =
      `${icon("check", "ic-silver")} Resend connected via server setting ` +
      `(<code>RESEND_API_KEY</code>). It takes precedence — change it in ` +
      `your hosting dashboard.`;
    return;
  }
  $("replaceResendKeyBtn").disabled = false;
  $("removeResendKeyBtn").disabled = false;
  if (s.resend_key_status === "settings" && !state.resendReplace) {
    form.classList.add("hidden");
    saved.classList.remove("hidden");
    $("resendKeyMasked").textContent = s.resend_key_masked;
    status.innerHTML =
      `${icon("check", "ic-silver")} Resend connected via website settings` +
      (s.resend_key_verified === "unverified"
        ? ` — saved, but it could not be verified yet. Send a test email below to confirm.`
        : `.`) +
      (s.resend_key_encrypted ? ` Stored encrypted on your server.` : ``);
    return;
  }
  form.classList.remove("hidden");
  saved.classList.toggle("hidden", s.resend_key_status !== "settings");
  if (s.resend_key_status === "settings")
    $("resendKeyMasked").textContent = s.resend_key_masked;
  status.innerHTML = s.resend_key_status === "unreadable"
    ? `${icon("alert", "ic-red")} ${esc(s.resend_key_error)}`
    : s.resend_key_status === "settings"
      ? `Paste a new key to replace the saved one.`
      : `Not connected yet. Paste your Resend API key to enable email alerts.`;
}
function renderSettings(s) {
  state.settings = s;
  $("setPausedToggle").checked = !s.monitoring_paused;
  $("setInterval").value = s.interval_seconds;
  $("intervalLabel").textContent = intervalText(s.interval_seconds);
  $("setConnectTimeout").value = s.connect_timeout_seconds;
  $("setReadTimeout").value = s.read_timeout_seconds;
  $("setSoundToggle").checked = s.sound_enabled;
  if (document.activeElement !== $("setEmail"))
    $("setEmail").value = s.notification_email || "";
  $("setEmailEnabled").checked = s.email_enabled;
  $("logoutBtn").classList.toggle("hidden", !s.auth_required);
  renderResendSettings(s);
  $("providerStatus").innerHTML = s.email_configured
    ? `${icon("check", "ic-silver")} Email sending is ready via <strong>${esc(s.email_provider_label)}</strong>.`
    : `${icon("alert", "ic-red")} Email sending is not set up yet. ` +
      `Add your Resend API key above (recommended) — verification and ` +
      `email alerts cannot be sent until then.`;
  $("emailStatus").innerHTML = !s.notification_email
    ? "Step 2: enter your Gmail above so working-link alerts can reach you."
    : s.email_verified
      ? `${icon("check", "ic-silver")} ${esc(s.notification_email)} is verified. Working-link alerts go to this Gmail.`
      : !s.email_configured
        ? `${icon("alert", "ic-red")} ${esc(s.notification_email)} is saved. Do Step 1 (Resend API key) so we can email your verification code.`
        : `${icon("alert", "ic-red")} ${esc(s.notification_email)} is saved but NOT verified yet — enter the 6-digit code to turn alerts on.`;
  $("saveEmailLabel").textContent = s.email_configured
    ? "Save Gmail & send code" : "Save Gmail";
  // "Send verification code" only when it can actually work and no code
  // is already on its way; otherwise the guided button above covers it.
  $("sendVerifyBtn").classList.toggle("hidden",
    !(s.email_configured && s.notification_email && !s.email_verified
      && !s.verification_code_sent));
  $("verifyBlock").classList.toggle("hidden", !s.verification_code_sent);
  // Step 4 stays locked until verification, with the reason under it.
  $("testEmailBtn").disabled = s.setup_step !== "done";
  $("testEmailHint").textContent = s.setup_step === "done"
    ? "All steps done. Send a test to see the alert email in your Gmail."
    : "Locked until Steps 1–3 are done: Resend key, Gmail, verification code.";
  // Disconnect is offered whenever a Gmail is connected (verified or not).
  $("disconnectEmailRow").classList.toggle("hidden", !s.notification_email);
  renderEmailSetup();
  updatePushStatus();
}
async function loadSettings() {
  renderSettings(await api("/api/settings"));
}
$("settingsBtn").addEventListener("click", async () => {
  openSheet("settingsBackdrop");
  try { await loadSettings(); } catch (err) { toast(err.message, "error"); }
});
$("setInterval").addEventListener("input", (e) => {
  $("intervalLabel").textContent = intervalText(Number(e.target.value));
});
$("saveSettingsBtn").addEventListener("click", async () => {
  const saveBtn = $("saveSettingsBtn");
  if (saveBtn.disabled) return;
  saveBtn.disabled = true;
  try {
    renderSettings(await api("/api/settings", { method: "PUT", body: JSON.stringify({
      interval_seconds: Number($("setInterval").value),
      connect_timeout_seconds: Number($("setConnectTimeout").value),
      read_timeout_seconds: Number($("setReadTimeout").value),
      monitoring_paused: !$("setPausedToggle").checked,
    }) }));
    toast("Monitoring settings saved.", "success");
    const btn = $("saveSettingsBtn");
    btn.innerHTML = `${icon("check")}Saved`;
    setTimeout(() => { btn.textContent = "Save monitoring settings"; }, 2200);
    await refresh();
  } catch (err) { toast(err.message, "error"); }
  saveBtn.disabled = false;
});
$("setSoundToggle").addEventListener("change", async (e) => {
  try {
    renderSettings(await api("/api/settings", { method: "PUT",
      body: JSON.stringify({ sound_enabled: e.target.checked }) }));
    if (e.target.checked) { state.userInteracted = true; chime(); }
  } catch (err) { toast(err.message, "error"); }
});
$("setEmailEnabled").addEventListener("change", async (e) => {
  try {
    renderSettings(await api("/api/settings", { method: "PUT",
      body: JSON.stringify({ email_enabled: e.target.checked }) }));
  } catch (err) { toast(err.message, "error"); }
});
async function saveResendKeyFrom(input, btn, inSettings) {
  const apiKey = input.value.trim();
  if (!apiKey) {
    toast("Paste your Resend API key first — it starts with re_.", "error");
    highlightField(input);
    return;
  }
  btn.disabled = true;
  btn.textContent = "Verifying with Resend…";
  try {
    const r = await api("/api/settings/resend-key", { method: "POST",
      body: JSON.stringify({ api_key: apiKey,
                             from_address: $("setResendFrom").value.trim() }) });
    input.value = "";
    state.resendReplace = false;
    renderSettings(r);
    toast(r.message, r.verified ? "success" : "info");
    if (r.verified) confetti();
    // Auto-advance: Gmail already saved -> send its code right away.
    if (r.notification_email && !r.email_verified) {
      await resendVerificationCode(
        inSettings ? $("emailStatus") : $("setupStatus"), inSettings);
    } else {
      highlightField(inSettings ? $("setEmail") : $("setupEmail"));
    }
  } catch (err) { toast(err.message, "error"); highlightField(input); }
  btn.disabled = false;
  btn.innerHTML = `${icon("key")}Save key`;
}
$("saveResendKeyBtn").addEventListener("click", () =>
  saveResendKeyFrom($("setResendKey"), $("saveResendKeyBtn"), true));
$("setResendKey").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); $("saveResendKeyBtn").click(); }
});
$("replaceResendKeyBtn").addEventListener("click", () => {
  state.resendReplace = true;
  if (state.settings) renderResendSettings(state.settings);
  $("setResendKey").focus();
});
$("removeResendKeyBtn").addEventListener("click", async () => {
  if (!confirm("Remove the saved Resend API key? Email alerts will stop " +
               "until a key is added again.")) return;
  try {
    const r = await api("/api/settings/resend-key", { method: "DELETE" });
    state.resendReplace = false;
    $("setResendKey").value = "";
    renderSettings(r);
    toast(r.message, "success");
  } catch (err) { toast(err.message, "error"); }
});
$("saveResendFromBtn").addEventListener("click", async () => {
  try {
    const r = await api("/api/settings/resend-from", { method: "PUT",
      body: JSON.stringify({ from_address: $("setResendFrom").value.trim() }) });
    renderSettings(r);
    toast(r.message, "success");
  } catch (err) { toast(err.message, "error"); }
});
$("saveEmailBtn").addEventListener("click", async () => {
  const btn = $("saveEmailBtn");
  btn.disabled = true;
  try {
    await saveGmailAndMaybeSendCode($("setEmail"), $("emailStatus"), true);
  } catch (err) {
    toast(err.message, "error");
    jumpToSetupStep(err.code, true);
  }
  btn.disabled = false;
});
$("sendVerifyBtn").addEventListener("click", () =>
  resendVerificationCode($("emailStatus"), true));
$("resendCodeBtn").addEventListener("click", () =>
  resendVerificationCode($("emailStatus"), true));
$("verifyBtn").addEventListener("click", async () => {
  try {
    renderSettings(await api("/api/settings/email/verify", { method: "POST",
      body: JSON.stringify({ code: $("verifyCode").value }) }));
    toast("Gmail verified — you'll get an email when a link becomes working.", "success");
    confetti(); chime();
  } catch (err) { toast(err.message, "error"); jumpToSetupStep(err.code, true); }
});
$("testEmailBtn").addEventListener("click", async () => {
  try {
    const r = await api("/api/settings/email/test", { method: "POST" });
    toast(r.message, "success");
  } catch (err) { toast(err.message, "error"); jumpToSetupStep(err.code, true); }
});
$("logoutBtn").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  location.href = "/login";
});

/* ---------------- web push ---------------- */
function urlBase64ToUint8Array(base64) {
  const padding = "=".repeat((4 - (base64.length % 4)) % 4);
  const raw = atob((base64 + padding).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}
async function updatePushStatus() {
  const el = $("pushStatus");
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    el.textContent = "This browser doesn't support Web Push (on iPhone, add this site to " +
      "the Home Screen first, iOS 16.4+). In-page notifications still work while it's open.";
    return;
  }
  const subs = state.settings ? state.settings.push_subscriptions : 0;
  el.textContent = (state.settings && state.settings.push_needs_reenable
      ? "The push key was regenerated, so old subscriptions were removed. "
        + "Tap Enable on this device to re-enable notifications. "
      : "")
    + `Permission: ${Notification.permission}. `
    + `${subs} device${subs === 1 ? "" : "s"} subscribed. `
    + "Push works even when this page is closed (HTTPS required).";
  $("notifyBtn").querySelector(".btn-label").textContent =
    Notification.permission === "granted" ? "Notifications on"
    : Notification.permission === "denied" ? "Notifications blocked"
    : "Enable notifications";
}
async function enablePush() {
  if (!("Notification" in window)) { toast("Notifications aren't supported in this browser.", "error"); return; }
  if (Notification.permission === "denied") {
    toast("Notifications are blocked for this site. Allow them in your browser site settings, then try again.", "error");
    updatePushStatus();
    return;
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    toast("Notification permission was not granted. You can allow it later in browser site settings.", "error");
    updatePushStatus();
    return;
  }
  if ("serviceWorker" in navigator && "PushManager" in window) {
    try {
      const reg = await navigator.serviceWorker.register("/sw.js");
      await navigator.serviceWorker.ready;
      const { public_key } = await api("/api/push/public-key");
      let sub = await reg.pushManager.getSubscription();
      // After a server key rotation the browser subscription is bound to
      // the old key and can never receive pushes: drop it and resubscribe
      // against the current public key.
      if (sub && state.settings && state.settings.push_needs_reenable) {
        await sub.unsubscribe().catch(() => {});
        sub = null;
      }
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(public_key),
        });
      }
      await api("/api/push/subscribe", { method: "POST",
        body: JSON.stringify({ subscription: sub.toJSON() }) });
      toast("Push notifications enabled on this device.", "success");
    } catch (err) {
      toast("In-page notifications are on, but push subscription failed: " + err.message, "error");
    }
  } else {
    toast("Notifications enabled while this page is open.", "success");
  }
  try { await loadSettings(); } catch (_) {}
  updatePushStatus();
}
$("notifyBtn").addEventListener("click", enablePush);
$("enablePushBtn").addEventListener("click", enablePush);
$("testPushBtn").addEventListener("click", async () => {
  try {
    await api("/api/push/test", { method: "POST" });
    toast("Test push sent.", "success");
  } catch (err) { toast(err.message, "error"); }
});
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js")
    .then((reg) => reg.update().catch(() => {}))
    .catch(() => {});
}

/* ---------------- serverless checking driver ----------------
   On Vercel there is no background loop: the external cron calls the
   server every minute, and while this tab is open it schedules the next
   due-check at the EXACT next-due moment reported by the server
   (clamped 2s..30s), rescheduling after every response — not a fixed
   30s poll that could detect up to 30s late. Pauses while hidden and
   fires immediately on return if overdue. */
let checkDueBusy = false;
let checkDueTimer = null;
let checkDueAt = 0;
function scheduleCheckDue(nextInSeconds) {
  if (!state.settings || !state.settings.serverless) return;
  const next = nextInSeconds !== undefined ? nextInSeconds : state.nextCheckIn;
  if (next === null || next === undefined) return;
  const delayMs = Math.max(2000, Math.min(30000, (next + 0.2) * 1000));
  checkDueAt = Date.now() + delayMs;
  clearTimeout(checkDueTimer);
  checkDueTimer = setTimeout(driveCheckDue, delayMs);
}
async function driveCheckDue() {
  if (!state.settings || !state.settings.serverless) return;
  if (document.visibilityState !== "visible" || checkDueBusy) return;
  checkDueBusy = true;
  try {
    const r = await api("/api/check-due-now", { method: "POST" });
    if (r.checked > 0) await refresh();
    else if (r.stats) { state.stats = r.stats; renderStats(); }
    scheduleCheckDue(r.next_due_in_seconds !== undefined
      ? r.next_due_in_seconds
      : (r.stats ? r.stats.next_check_in_seconds : undefined));
  } catch (_) {
    scheduleCheckDue(30); /* retry; polling + external cron cover gaps */
  }
  checkDueBusy = false;
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  refresh().catch(() => {});
  if (Date.now() >= checkDueAt) driveCheckDue();
  else scheduleCheckDue(Math.max(0, (checkDueAt - Date.now()) / 1000));
});

/* ---------------- boot ---------------- */
hydrateIcons();
(async () => {
  try {
    await refresh();
    await loadSettings();
    connectEvents();
    driveCheckDue();
  } catch (err) {
    toast("Could not load: " + err.message, "error");
  }
})();
