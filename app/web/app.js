/* Race Engineer - app window logic */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

function fmt(sec) {
  if (sec == null) return "--";
  const m = Math.floor(sec / 60), s = sec - m * 60;
  return m >= 1 ? `${m}:${s.toFixed(3).padStart(6, "0")}` : s.toFixed(3);
}
function fmtS(sec) {
  const m = Math.floor(sec / 60), s = sec - m * 60;
  return m >= 1 ? `${m}:${s.toFixed(1).padStart(4, "0")}` : s.toFixed(1);
}
const sign = (x, d = 3) => (x >= 0 ? "+" : "−") + Math.abs(x).toFixed(d);

async function api(path, data, method) {
  const opt = { method: method || (data ? "POST" : "GET"), headers: { "X-Token": window.TOKEN } };
  if (data) { opt.body = JSON.stringify(data); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch("/api/" + path, opt);
  if (r.headers.get("Content-Type")?.startsWith("application/json")) return r.json();
  return r;
}

function toast(text, kind = "", title = "") {
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.innerHTML = (title ? `<b>${esc(title)}</b>` : "") + esc(text);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), Math.min(14000, 4500 + text.length * 45));
}
function confirmBox(title, text, yes = "OK") {
  return new Promise(res => {
    $("#m-t").textContent = title; $("#m-p").textContent = text; $("#m-yes").textContent = yes;
    $("#modal").classList.add("on");
    const done = v => { $("#modal").classList.remove("on"); $("#m-yes").onclick = $("#m-no").onclick = null; res(v); };
    $("#m-yes").onclick = () => done(true); $("#m-no").onclick = () => done(false);
  });
}

/* ------------------------------------------------------------------ app state */
const S = { page: "dash", sessions: [], sid: null, followLive: true, session: null, st: null, cmp: null, board: null,
            lbFilter: "all", choices: null, sel: { a: null, b: null } };

const TITLES = { records: "My records", dash: "Dashboard", cmp: "Compare laps", replay: "Ghost replay", board: "Leaderboard",
                 corners: "Corners", setup: "Setup", settings: "Settings" };

function show(page) {
  S.page = page;
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.p === page));
  const welcome = !S.sessions.length && page !== "settings" && page !== "records";
  $$(".page").forEach(p => p.classList.toggle("on", p.id === (welcome ? "p-welcome" : "p-" + page)));
  $("#h-title").textContent = TITLES[page];
  $("#picker").style.visibility = page === "settings" || page === "records" ? "hidden" : "visible";
  try { localStorage.setItem("re_page", page); } catch (e) {}
  renderPage(true);
}
$$("#nav a").forEach(a => a.onclick = () => show(a.dataset.p));

function renderPage(force) {
  if (S.page === "dash") renderDash();
  else if (S.page === "cmp") loadCompare(force);
  else if (S.page === "replay") loadReplay(force);
  else if (S.page === "board") loadBoard(force);
  else if (S.page === "corners") loadCorners(force);
  else if (S.page === "setup") loadSetup(force);
  else if (S.page === "settings") renderSettings();
  else if (S.page === "records") loadRecords();
}

/* ------------------------------------------------------------------ live state */
async function pollState() {
  try {
    const st = await api("state");
    S.st = st; renderLive(st); renderRadio(st);
    if (S.page === "settings") renderSettings();
  } catch (e) {
    $("#livest").textContent = "App not running"; $("#livedot").className = "dot";
  }
}
function renderLive(st) {
  const L = st.live, on = L.status === "driving";
  $("#livedot").className = "dot " + (on ? "on" : (L.status === "garage" || L.status === "paused" ? "warn" : ""));
  $("#livest").textContent = { driving: "Live · on track", garage: "In the garage", paused: "Paused" }[L.status] || "Waiting for RaceRoom";
  $("#livetrk").textContent = L.track || "Start RaceRoom and get in the car.";
  $("#livecar").textContent = L.car || "";
  $("#livemini").style.display = on ? "grid" : "none";
  if (on) {
    $("#lv-lap").textContent = (L.lap ?? "-") + (L.laps_total > 0 ? "/" + L.laps_total : "");
    $("#lv-fuel").textContent = L.fuel_laps != null ? L.fuel_laps.toFixed(1) : "-";
    $("#lv-tyre").textContent = L.tyre != null ? Math.round(L.tyre * 100) + "%" : "-";
  }
  const u = st.update;
  if (u) { $("#upd").textContent = u.state === "updated" ? "Restart to update" : (u.state === "checking" ? "Checking..." : (u.state === "current" ? "Up to date" : "Check for updates"));
           $("#upd").className = u.state === "updated" ? "upd-ok" : ""; $("#upd").title = u.msg; }
  const s = st.settings;
  $("#askkey").textContent = s.radio_wheel ? `Btn ${s.radio_wheel}` : (s.radio_key || "Ins").replace("INSERT", "Ins");
  $("#ask").classList.toggle("listening", s.listening);
  const ph = s.wake_active ? `Say "Hey ${s.wake_name}" or type a question` : `Ask your engineer - "how's my pace?"`;
  if ($("#askq").placeholder !== ph) $("#askq").placeholder = ph;
  if (S.page === "dash" && S.session && S.session.live) { renderLiveBar(); moveLiveCar(); }
  if (st.cloud_report && S.resendSince && st.cloud_report[0] >= S.resendSince) {
    S.resendSince = null;
    const lines = st.cloud_report[2].length ? st.cloud_report[2] : ["Nothing to send - drive a clean lap first."];
    toast(lines.join("\n"), "ok", `Sent as ${st.cloud_report[1]}`);
    if (S.page === "board") loadBoard(true);
  }
}
let radioSeen = null;
function renderRadio(st, open) {
  const log = st.radio || [];
  const key = log.length ? log[0].t + log[0].text : "";
  if (radioSeen === null) radioSeen = key;
  const unread = log.findIndex(m => m.t + m.text === radioSeen);
  const n = unread < 0 ? log.length : unread;
  $("#radiocount").style.display = n && !$("#radiopop").classList.contains("on") ? "inline-flex" : "none";
  $("#radiocount").textContent = n > 9 ? "9+" : n;
  if (open || $("#radiopop").classList.contains("on")) {
    radioSeen = key;
    $("#radiopop").innerHTML = `<div class="grp">Engineer radio</div>` + (log.map(m => `<div class="msg p${m.p}"><span class="tm">${esc(m.t.slice(0, 5))}</span><span>${esc(m.text)}</span></div>`).join("") ||
      '<div class="empty">Nothing said yet</div>');
  }
}
$("#radiobtn").onclick = ev => {
  ev.stopPropagation(); const p = $("#radiopop");
  if (p.classList.contains("on")) return p.classList.remove("on");
  const r = $("#radiobtn").getBoundingClientRect();
  p.style.left = Math.max(10, r.right - 440) + "px"; p.style.top = (r.bottom + 8) + "px";
  p.classList.add("on"); renderRadio(S.st, true); $("#radiocount").style.display = "none";
};
document.addEventListener("click", e => { if (!$("#radiopop").contains(e.target) && e.target !== $("#radiobtn")) $("#radiopop").classList.remove("on"); });
$("#upd").onclick = async () => { await api("update_check", {}); toast("Checking for updates...", "", "Updates"); };

/* ------------------------------------------------------------------ sessions + picker */
async function pollSessions() {
  try {
    const r = await api("sessions");
    const before = JSON.stringify(S.sessions.map(s => [s.id, s.laps, s.best]));
    const first = !S.sessions.length && r.sessions.length;
    S.sessions = r.sessions;
    if (first || (!r.sessions.length && $("#p-welcome").classList.contains("on") === false && S.page !== "settings")) setTimeout(() => show(S.page), 0);
    const ids = r.sessions.map(s => s.id);
    if (!S.sid || !ids.includes(S.sid) || (S.followLive && r.live && ids.includes(r.live) && S.sid !== r.live)) {
      S.sid = (S.followLive && r.live && ids.includes(r.live)) ? r.live : (ids[0] || null);
      S.session = null;
    }
    if (before !== JSON.stringify(S.sessions.map(s => [s.id, s.laps, s.best])) || !S.session) await loadSession();
  } catch (e) {}
}
async function loadSession() {
  if (!S.sid) { S.session = null; renderHeader(); renderPage(); return; }
  S.session = await api("session?id=" + encodeURIComponent(S.sid));
  S.choices = null;
  renderHeader(); renderPage();
}
function renderHeader() {
  const d = S.session;
  $("#h-sub").textContent = d && !d.error ? `${d.track} · ${d.layout} · ${d.car} · ${d.date}${d.live ? "  • LIVE" : ""}` : "No sessions yet - drive a few laps";
}
$("#picker").onclick = ev => {
  ev.stopPropagation();
  const pop = $("#pop");
  if (pop.classList.contains("on")) return pop.classList.remove("on");
  const r = $("#picker").getBoundingClientRect();
  pop.style.left = r.left + "px"; pop.style.top = (r.bottom + 8) + "px";
  let html = "", lastDay = null;
  for (const s of S.sessions) {
    const day = s.date.slice(0, 10);
    if (day !== lastDay) { html += `<div class="grp">${esc(day)}</div>`; lastDay = day; }
    html += `<div class="it ${s.id === S.sid ? "on" : ""}" data-id="${esc(s.id)}"><span class="a">${esc(s.track)} <span class="faint">· ${esc(s.layout)}</span></span>
      <span class="b">${esc(s.car)} · ${esc(s.date.slice(11, 16))} · ${esc((s.types || []).join("/") || "Session")} · ${s.valid}/${s.laps} laps${s.live ? ' · <span class="good">LIVE</span>' : ""}</span>
      <span class="t num ${s.best ? "pb" : "faint"}">${s.best ? fmt(s.best) : "--"}</span></div>`;
  }
  pop.innerHTML = html || '<div class="empty">No sessions yet</div>';
  pop.classList.add("on");
  $$(".it", pop).forEach(it => it.onclick = () => {
    S.sid = it.dataset.id; S.followLive = S.sessions[0] && S.sid === S.sessions[0].id; S.session = null;
    pop.classList.remove("on"); loadSession();
  });
};
document.addEventListener("click", e => { if (!$("#pop").contains(e.target)) $("#pop").classList.remove("on"); });

/* ------------------------------------------------------------------ ask */
$("#ask").onsubmit = async e => {
  e.preventDefault();
  const q = $("#askq").value.trim(); if (!q) return;
  $("#askq").value = "";
  const r = await api("ask", { q });
  if (r.answer) toast(r.answer, "", "Engineer");
};

/* ------------------------------------------------------------------ charts */
function setupCanvas(el) {
  let c = $("canvas", el);
  if (!c) { c = document.createElement("canvas"); el.appendChild(c); const t = document.createElement("div"); t.className = "tip"; el.appendChild(t); }
  const dpr = window.devicePixelRatio || 1, w = el.clientWidth, h = el.clientHeight;
  c.width = Math.round(w * dpr); c.height = Math.round(h * dpr);
  const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { c, ctx, w, h, tip: $(".tip", el) };
}
const FONT_AX = "500 11px Inter, Segoe UI", FONT_NUM = "600 12px 'Barlow SC', Segoe UI";

function lapChart(el, d) {
  const { c, ctx, w, h, tip } = setupCanvas(el);
  const laps = d.laps || [];
  if (!laps.length) return emptyChart(ctx, w, h, "Your laps show up here as you drive");
  const times = laps.map(l => l.time), good = laps.filter(l => l.valid).map(l => l.time);
  const base = good.length ? good : times;
  const med = [...base].sort((a, b) => a - b)[Math.floor(base.length / 2)];
  let lo = Math.min(...base, ...(d.best_before ? [d.best_before] : []));
  let hi = Math.max(...times.filter(t => t <= med * 1.06), ...base);
  const pad = Math.max(0.2, (hi - lo) * 0.14); lo -= pad; hi += pad;
  const Lm = 58, Rm = w - 14, Tm = 14, Bm = h - 26, n = laps.length;
  const X = i => n > 1 ? Lm + (Rm - Lm) * i / (n - 1) : (Lm + Rm) / 2;
  const Y = t => Tm + (Bm - Tm) * (Math.min(t, hi) - lo) / Math.max(1e-6, hi - lo);
  grid(ctx, Lm, Rm, Tm, Bm, lo, hi, 4, v => fmtS(v), Y);
  ctx.fillStyle = css("--faint"); ctx.font = FONT_AX; ctx.textAlign = "center";
  const step = Math.max(1, Math.ceil(n / 16));
  for (let i = 0; i < n; i += step) ctx.fillText(laps[i].n, X(i), h - 8);
  if (d.best_before) {
    const y = Y(d.best_before); ctx.save(); ctx.setLineDash([4, 4]); ctx.strokeStyle = css("--purple"); ctx.globalAlpha = .7;
    ctx.beginPath(); ctx.moveTo(Lm, y); ctx.lineTo(Rm, y); ctx.stroke(); ctx.restore();
    ctx.fillStyle = css("--purple"); ctx.textAlign = "right"; ctx.font = FONT_AX; ctx.fillText(`PB before ${fmtS(d.best_before)}`, Rm, y - 6);
  }
  const pts = laps.map((l, i) => [X(i), Y(l.time)]);
  const vp = pts.filter((p, i) => laps[i].valid);
  if (vp.length >= 2) {
    const g = ctx.createLinearGradient(0, Tm, 0, Bm); g.addColorStop(0, "rgba(245,179,1,.22)"); g.addColorStop(1, "rgba(245,179,1,0)");
    ctx.fillStyle = g; ctx.beginPath(); ctx.moveTo(vp[0][0], Bm); vp.forEach(p => ctx.lineTo(...p)); ctx.lineTo(vp[vp.length - 1][0], Bm); ctx.fill();
  }
  for (let k = 1; k < pts.length; k++) {
    const both = laps[k].valid && laps[k - 1].valid;
    ctx.save(); ctx.strokeStyle = both ? css("--accent") : css("--faint"); ctx.lineWidth = both ? 2.2 : 1.2;
    if (!both) ctx.setLineDash([3, 4]);
    ctx.beginPath(); ctx.moveTo(...pts[k - 1]); ctx.lineTo(...pts[k]); ctx.stroke(); ctx.restore();
  }
  const best = good.length ? Math.min(...good) : null;
  laps.forEach((l, i) => {
    const [x, y] = pts[i];
    if (l.time > hi) { ctx.fillStyle = css("--faint"); ctx.textAlign = "center"; ctx.fillText("▲", x, Tm + 4); return; }
    ctx.beginPath();
    if (!l.valid) { ctx.arc(x, y, 4, 0, 7); ctx.fillStyle = css("--panel"); ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = css("--faint"); ctx.stroke(); }
    else if (l.time === best) { ctx.arc(x, y, 6, 0, 7); ctx.fillStyle = css("--purple"); ctx.fill();
      ctx.font = FONT_NUM; ctx.textAlign = "center"; ctx.fillText(fmtS(l.time), Math.min(Math.max(x, Lm + 20), Rm - 20), y - 12); }
    else { ctx.arc(x, y, 4, 0, 7); ctx.fillStyle = css("--accent"); ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = css("--panel"); ctx.stroke(); }
  });
  c.onmousemove = e => {
    const r = c.getBoundingClientRect(), mx = e.clientX - r.left;
    let k = 0, bd = 1e9; pts.forEach((p, i) => { const dd = Math.abs(p[0] - mx); if (dd < bd) { bd = dd; k = i; } });
    const l = laps[k];
    tip.style.display = "block"; tip.style.left = pts[k][0] + "px"; tip.style.top = Math.max(30, pts[k][1]) + "px";
    tip.innerHTML = `<b>Lap ${l.n}</b> &nbsp;<span class="num">${fmt(l.time)}</span>` + (l.valid ? (best && l.time !== best ? ` <span class="faint num">${sign(l.time - best)}</span>` : (l.time === best ? ' <span class="pb">best</span>' : "")) : `<br><span class="bad">didn't count</span>${l.why ? ": " + esc(l.why) : ""}`);
  };
  c.onmouseleave = () => tip.style.display = "none";
}

function progChart(el, d) {
  const { ctx, w, h } = setupCanvas(el);
  const P = d.progress || [];
  $("#prog-note").innerHTML = "";
  if (P.length < 2) {
    emptyChart(ctx, w, h, "Drive more sessions on this track + car to see your progress");
    if (P.length) { ctx.fillStyle = css("--purple"); ctx.font = "600 22px 'Barlow SC'"; ctx.textAlign = "center"; ctx.fillText(fmt(P[0].best), w / 2, h / 2 + 34); }
    return;
  }
  const v = P.map(p => p.best); let lo = Math.min(...v), hi = Math.max(...v); const pad = Math.max(0.15, (hi - lo) * .18); lo -= pad; hi += pad;
  const Lm = 54, Rm = w - 12, Tm = 14, Bm = h - 20, n = P.length;
  const X = i => Lm + (Rm - Lm) * i / (n - 1), Y = t => Tm + (Bm - Tm) * (t - lo) / (hi - lo);
  grid(ctx, Lm, Rm, Tm, Bm, lo, hi, 3, fmtS, Y);
  ctx.strokeStyle = css("--green"); ctx.lineWidth = 2.2; ctx.beginPath(); P.forEach((p, i) => i ? ctx.lineTo(X(i), Y(p.best)) : ctx.moveTo(X(i), Y(p.best))); ctx.stroke();
  P.forEach((p, i) => { ctx.beginPath(); ctx.arc(X(i), Y(p.best), p.me ? 6 : 4, 0, 7); ctx.fillStyle = p.me ? css("--accent") : css("--green"); ctx.fill(); });
  const gain = v[0] - v[v.length - 1];
  $("#prog-note").innerHTML = gain > 0 ? `<span class="good num">${gain.toFixed(2)}s</span> faster than your first session here`
                                       : `<span class="bad num">${(-gain).toFixed(2)}s</span> slower than your first session here`;
}

function grid(ctx, L, R, T, B, lo, hi, k, label, Y) {
  ctx.font = FONT_AX; ctx.textAlign = "right"; ctx.textBaseline = "middle";
  for (let i = 0; i <= k; i++) {
    const v = lo + (hi - lo) * i / k, y = Y(v);
    ctx.strokeStyle = css("--border"); ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(L, y); ctx.lineTo(R, y); ctx.stroke();
    ctx.fillStyle = css("--faint"); ctx.fillText(label(v), L - 8, y);
  }
  ctx.textBaseline = "alphabetic";
}
function emptyChart(ctx, w, h, text) {
  ctx.fillStyle = css("--faint"); ctx.font = "500 13px Inter, Segoe UI"; ctx.textAlign = "center";
  const words = text.split(" "), lines = [""];
  for (const wd of words) { const t = (lines[lines.length - 1] + " " + wd).trim(); if (ctx.measureText(t).width > w - 40 && lines[lines.length - 1]) lines.push(wd); else lines[lines.length - 1] = t; }
  lines.forEach((l, i) => ctx.fillText(l, w / 2, h / 2 + (i - (lines.length - 1) / 2) * 18));
}


/* ------------------------------------------------------------------ the car picture */
const SIL = `<svg class="sil" viewBox="0 0 400 120">
  <path d="M18 86 C20 70 34 64 60 60 L118 52 C140 38 168 26 206 24 L250 24 C276 26 300 38 322 52 L360 58 C378 62 388 70 386 84 L384 92 L18 92 Z" fill="#4a535f"/>
  <path d="M150 50 C166 36 188 30 212 30 L246 30 C266 31 284 40 298 50 Z" fill="#232a33"/>
  <path d="M24 80 L384 80" stroke="#5d6774" stroke-width="2"/>
  <circle cx="104" cy="92" r="21" fill="#15191f"/><circle cx="104" cy="92" r="11" fill="#8c96a4"/>
  <circle cx="312" cy="92" r="21" fill="#15191f"/><circle cx="312" cy="92" r="11" fill="#8c96a4"/></svg>`;
function carImg(liveryId, cls = "") {
  if (!liveryId || liveryId <= 0) return `<div class="studio ${cls}">${SIL}</div>`;
  const u = s => `/app/car/${+liveryId}?s=${s}`;        // fetched once from RaceRoom, then kept on this PC
  return `<div class="studio ${cls}"><img loading="lazy" referrerpolicy="no-referrer" src="${u("big")}" alt=""
    onerror="if(!this.dataset.f){this.dataset.f=1;this.src='${u("small")}'}else{this.outerHTML=SIL}"></div>`;
}
function trackSvg(map) {
  if (!map || map.length < 10) return "";
  let minx = 1e9, maxx = -1e9, minz = 1e9, maxz = -1e9;
  for (const [x, z] of map) { minx = Math.min(minx, x); maxx = Math.max(maxx, x); minz = Math.min(minz, z); maxz = Math.max(maxz, z); }
  const w = maxx - minx || 1, h = maxz - minz || 1;
  const d = map.map(([x, z], i) => `${i ? "L" : "M"}${((x - minx) / w * 1000).toFixed(1)} ${((maxz - z) / h * (1000 * h / w)).toFixed(1)}`).join(" ") + "Z";
  S.trkTf = { minx, maxz, w, h };
  return `<svg class="trk" viewBox="-40 -40 1080 ${1000 * h / w + 80}" preserveAspectRatio="xMidYMid meet"><path d="${d}" fill="none" stroke="#f5b301" stroke-width="14" stroke-linejoin="round"/>
    <g id="heropos" style="display:none"><circle r="46" fill="#f5b301" opacity=".25" class="pulse"/><circle r="22" fill="#f5b301" stroke="#0b0f14" stroke-width="5"/>
    <text id="heropos-cn" x="40" y="16" fill="#fff" font-size="50" font-weight="700" font-family="Barlow Semi Condensed, Segoe UI"></text></g></svg>`;
}
function moveLiveCar() {
  const g = $("#heropos"), L = S.st && S.st.live, T = S.trkTf;
  const on = !!(g && T && L && L.status === "driving" && L.x != null && S.session && S.session.live);
  const svg = g && g.closest("svg"); if (svg) svg.classList.toggle("live", on);
  if (!g) return;
  g.style.display = on ? "" : "none"; if (!on) return;
  const px = (L.x - T.minx) / T.w * 1000, pz = (T.maxz - L.z) / T.h * (1000 * T.h / T.w);
  g.style.transform = `translate(${px.toFixed(1)}px, ${pz.toFixed(1)}px)`;
  $("#heropos-cn").textContent = L.corner_label || "";
}
const IC = {
  best: '<svg viewBox="0 0 24 24"><circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>',
  avg: '<svg viewBox="0 0 24 24"><path d="M3 12h4l3-8 4 16 3-8h4"/></svg>',
  cons: '<svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg>',
  laps: '<svg viewBox="0 0 24 24"><path d="M4 21V4l8 3 8-3v11l-8 3-8-3"/></svg>',
  rate: '<svg viewBox="0 0 24 24"><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>',
};
function sparks() {
  $$("canvas.spark").forEach(c => {
    const vals = JSON.parse(c.dataset.v || "[]"); if (vals.length < 2) return;
    const dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
    c.width = w * dpr; c.height = h * dpr; const ctx = c.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const lo = Math.min(...vals), hi = Math.max(...vals), Y = v => 3 + (h - 6) * (v - lo) / Math.max(1e-6, hi - lo);
    ctx.strokeStyle = c.dataset.c || css("--accent"); ctx.lineWidth = 1.6; ctx.beginPath();
    vals.forEach((v, i) => { const x = w * i / (vals.length - 1); i ? ctx.lineTo(x, Y(v)) : ctx.moveTo(x, Y(v)); }); ctx.stroke();
  });
}

/* ------------------------------------------------------------------ dashboard */
const ICON_WRENCH = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/></svg>';
const ICON_RADIO = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M3 11v2M7 7v10M11 4v16M15 8v8M19 10v4"/></svg>';
function renderLiveBar() {
  const st = S.st, box = $("#d-live");
  if (!st || !S.session || !S.session.live || st.live.status !== "driving") { box.innerHTML = ""; return; }
  const L = st.live, last = (S.session.laps || []).slice(-1)[0];
  const cell = (l, v, cls = "") => `<div><div class="l">${l}</div><div class="v num ${cls}">${v}</div></div>`;
  box.innerHTML = `<div class="livebar">${cell("Lap", (L.lap ?? "-") + (L.laps_total > 0 ? ` / ${L.laps_total}` : ""))}${cell("Last lap", last ? fmt(last.time) : "--", last && !last.valid ? "faint" : "")}
    ${cell("Delta to best", L.delta != null ? sign(L.delta, 2) : "--", L.delta == null ? "" : (L.delta <= 0 ? "good" : "bad"))}${cell("Speed", L.speed != null ? Math.round(L.speed) + " <small class='faint'>km/h</small>" : "--")}
    ${cell("Fuel", L.fuel_laps != null ? L.fuel_laps.toFixed(1) + " <small class='faint'>laps</small>" : "--")}${cell("Tyres", L.tyre != null ? Math.round(L.tyre * 100) + "%" : "--")}</div>` +
    (L.msg ? `<div class="radiomsg"><svg viewBox="0 0 24 24"><path d="M3 11v2M7 7v10M11 4v16M15 8v8M19 10v4"/></svg><span>${esc(L.msg)}</span></div>` : "");
}
function renderDash() {
  const d = S.session;
  renderLiveBar();
  const k = $("#d-kpis");
  if (!d || d.error) {
    $("#d-hero").innerHTML = "";
    k.innerHTML = ""; $("#d-corners").innerHTML = ""; $("#d-rating").innerHTML = ""; $("#d-notes").innerHTML =
      `<div class="empty"><b>Welcome to Race Engineer</b>Start RaceRoom, get in the car and drive a few laps.<br>Everything shows up here as you drive.</div>`;
    lapChart($("#ch-laps"), { laps: [] }); progChart($("#ch-prog"), { progress: [] }); return;
  }
  const t = d.tiles;
  const liv = d.live && S.st?.live.livery_id ? S.st.live.livery_id : d.livery_id;
  $("#d-hero").innerHTML = `<div class="hero2">${trackSvg(d.map)}
      <div style="position:relative;z-index:1;min-width:0"><div class="k">${d.live ? '<span class="dot on"></span>Live session' : "Session"} \u00b7 ${esc((d.types || []).join(" / ") || "Practice")}</div>
        <h2>${esc(d.track)}</h2><div class="meta"><span>${esc(d.layout)}</span><span class="faint">\u2022</span><span>${esc(d.date)}</span>
        <span class="faint">\u2022</span><span>${t.laps} laps</span></div></div>
      <div class="bestbox"><div class="l">Best lap</div><div class="v num">${t.best ? fmt(t.best) : "--"}</div><div class="s">${d.all_time_best ? "All-time best " + fmt(d.all_time_best) : ""}</div></div>
      <div class="car">${carImg(liv)}<div class="cn">${esc(d.car)}</div></div></div>`;
  moveLiveCar();
  const lapsT = (d.laps || []).filter(l => l.valid).map(l => -l.time);
  const kpi = (cls, l, v, s, vcls = "", spark = null) => `<div class="kpi ${cls}"><span class="ic">${IC[cls] || ""}</span><div class="l">${l}</div><div class="v num ${vcls}">${v}</div><div class="s">${s}</div>${spark && spark.length > 1 ? `<canvas class="spark" data-v="${JSON.stringify(spark)}"></canvas>` : ""}</div>`;
  k.innerHTML =
    kpi("best", "Best lap", t.best ? fmt(t.best) : "--", d.all_time_best ? `All-time ${fmt(d.all_time_best)}` : "this session", t.best ? "pb" : "") +
    kpi("avg", "Average lap", t.avg ? fmt(t.avg) : "--", "typical clean lap", "", lapsT.slice(-12)) +
    kpi("cons", "Consistency", t.cons != null ? "±" + t.cons.toFixed(2) + "s" : "--", t.cons == null ? "needs 3 clean laps" : (t.cons < 0.3 ? "very consistent" : t.cons < 0.6 ? "solid" : "room to improve")) +
    kpi("laps", "Clean laps", `${t.valid}<span class="faint" style="font-size:18px"> / ${t.laps}</span>`, t.laps - t.valid ? `${t.laps - t.valid} didn't count` : "all counted") +
    kpi("rate", "Race rating", t.rating != null ? `${t.rating}<span class="faint" style="font-size:18px"> / 100</span>` : "--", t.rating != null ? "after the flag" : "finish a race", t.rating != null ? "acc" : "");
  sparks();
  renderLapTable(d);
  lapChart($("#ch-laps"), d); progChart($("#ch-prog"), d);
  // corner losses
  const cl = d.corner_loss || [];
  if (!cl.length) $("#d-corners").innerHTML = `<div class="empty">Corner data appears after a few clean laps</div>`;
  else {
    const mx = Math.max(0.05, ...cl.map(c => c.loss)), worst = cl.reduce((a, b) => b.loss > a.loss ? b : a, cl[0]).id;
    $("#d-corners").innerHTML = cl.map(c => `<div class="bar"><span class="lb">${esc(c.label)}</span><div class="tr"><div class="fi ${c.id === worst ? "worst" : ""}" style="width:${Math.max(2, 100 * Math.max(0, c.loss) / mx)}%"></div></div><span class="vl">+${Math.max(0, c.loss).toFixed(2)}s</span></div>`).join("");
  }
  // rating
  const r = d.rating;
  $("#d-rating-h").textContent = r ? "Race rating" : "Where you lose time";
  if (!r) $("#d-rating").innerHTML = heatMap(d) || `<div class="empty">Your rating appears when you finish a race</div>`;
  else {
    const lab = { pace: "Pace", consistency: "Consistency", racecraft: "Racecraft", clean: "Clean racing", management: "Race mgmt" };
    $("#d-rating").innerHTML = `<div class="rating-big"><b class="num">${r.overall}</b><span>/ 100</span>${r.grade ? `<span class="badge acc" style="margin-left:auto">${esc(r.grade)}</span>` : ""}</div>` +
      Object.entries(lab).map(([key, l]) => { const v = (r.scores || {})[key] || 0; const col = v >= 15 ? "var(--green)" : v >= 10 ? "var(--accent)" : "var(--red)";
        return `<div class="bar" style="grid-template-columns:96px 1fr 40px;margin-bottom:8px"><span class="lb" style="font:500 12.5px var(--ui);color:var(--muted)">${l}</span><div class="tr"><div class="fi" style="width:${v * 5}%;background:${col}"></div></div><span class="vl">${v}/20</span></div>`; }).join("");
  }
  // notes: tips, invalid laps, setup ideas, summary
  const items = [];
  (r?.tips || []).slice(0, 3).forEach(tp => items.push(["", tp]));
  (d.laps || []).filter(l => !l.valid && l.why).slice(-3).forEach(l => items.push(["warn", `Lap ${l.n} didn't count`, l.why]));
  (d.setup || []).slice(0, 2).forEach(([sev, issue, fix]) => sev > 0 && items.push(["set", issue, fix]));
  if (d.summary && items.length < 5) items.push(["sum", "Engineer's summary", d.summary]);
  let tipNo = 0;
  $("#d-notes").innerHTML = items.length ? items.map(([cls, a, b]) => `<div class="it ${cls}"><span class="n">${cls === "warn" ? "!" : cls === "set" ? ICON_WRENCH : cls === "sum" ? ICON_RADIO : ++tipNo}</span><p>${esc(a)}${b ? `<small>${esc(b)}</small>` : ""}</p></div>`).join("")
    : `<div class="empty">Tips appear after a few laps</div>`;
}

function heatMap(d) {
  const m = d.map, step = d.map_step || 1;
  if (!m || m.length < 10) return "";
  let minx = 1e9, maxx = -1e9, minz = 1e9, maxz = -1e9;
  for (const [x, z] of m) { minx = Math.min(minx, x); maxx = Math.max(maxx, x); minz = Math.min(minz, z); maxz = Math.max(maxz, z); }
  const W = 300, H = 220, sc = Math.min((W - 30) / (maxx - minx || 1), (H - 30) / (maxz - minz || 1));
  const ox = (W - (maxx - minx) * sc) / 2, oy = (H - (maxz - minz) * sc) / 2;
  const P = ([x, z]) => `${(ox + (x - minx) * sc).toFixed(1)} ${(oy + (maxz - z) * sc).toFixed(1)}`;
  const loss = Object.fromEntries((d.corner_loss || []).map(c => [c.id, c.loss]));
  const mx = Math.max(0.05, ...Object.values(loss));
  let svg = `<path d="M${m.map(P).join(" L")} Z" fill="none" stroke="#2a3340" stroke-width="9" stroke-linejoin="round" stroke-linecap="round"/>`;
  for (const c of d.corners || []) {
    const v = loss[c.id]; if (v == null) continue;
    const i0 = Math.floor(c.s0 / step), i1 = Math.min(m.length - 1, Math.ceil(c.s1 / step)); if (i1 <= i0) continue;
    const t = Math.max(0, v) / mx, col = t > .66 ? "#f05252" : t > .33 ? "#f5b301" : "#22c55e";
    svg += `<path d="M${m.slice(i0, i1 + 1).map(P).join(" L")}" fill="none" stroke="${col}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>`;
    const [ax, az] = m[Math.min(m.length - 1, Math.round(c.apex / step))];
    svg += `<text x="${(ox + (ax - minx) * sc).toFixed(1)}" y="${(oy + (maxz - az) * sc - 9).toFixed(1)}" fill="#c3cbd5" font-size="10" font-family="Barlow SC, Segoe UI" font-weight="700" text-anchor="middle">${esc(c.label)}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${svg}</svg>
    <div class="row mt-s" style="font-size:11.5px;gap:12px"><span><span class="dot" style="background:#22c55e;display:inline-block"></span> on your best</span><span><span class="dot" style="background:#f5b301;display:inline-block"></span> some time</span><span><span class="dot" style="background:#f05252;display:inline-block"></span> most time</span></div>`;
}

function renderLapTable(d) {
  const laps = d.laps || [], good = laps.filter(l => l.valid).map(l => l.time), best = good.length ? Math.min(...good) : null;
  const worstGap = Math.max(0.3, ...laps.filter(l => l.valid).map(l => l.time - best));
  $("#lt-sub").textContent = laps.length ? `${laps.length} laps \u00b7 newest first` : "";
  $("#d-laps").innerHTML = laps.slice().reverse().slice(0, 40).map(l => {
    const dlt = best != null ? l.time - best : null, isBest = l.valid && l.time === best;
    const bar = l.valid && dlt != null ? `<span style="display:inline-block;width:70px;height:6px;border-radius:4px;background:var(--panel-3);vertical-align:middle;margin-left:10px;overflow:hidden"><span style="display:block;height:100%;width:${Math.min(100, 100 * dlt / worstGap)}%;background:${dlt < 0.15 ? "var(--green)" : dlt < 0.5 ? "var(--accent)" : "var(--red)"}"></span></span>` : "";
    return `<tr><td class="pos" style="width:70px">${l.n}</td><td class="r num" style="font-size:15px;${isBest ? "color:var(--purple)" : l.valid ? "" : "color:var(--faint)"}">${fmt(l.time)}</td>
      <td class="r num ${isBest ? "pb" : "muted"}">${isBest ? "Best" : dlt != null && l.valid ? "+" + dlt.toFixed(3) : "-"}${bar}</td>
      <td class="muted">${l.worst ? `${esc(l.worst.label)} <span class="bad num">+${l.worst.loss.toFixed(2)}s</span>` : (l.valid ? '<span class="faint">no big losses</span>' : "")}</td>
      <td>${l.valid ? (isBest ? '<span class="badge pb">Personal best</span>' : '<span class="badge green">Counted</span>') : `<span class="badge red" title="${esc(l.why || "")}">Didn't count</span> <span class="faint" style="font-size:12px">${esc((l.why || "").slice(0, 60))}</span>`}</td></tr>`;
  }).join("") || `<tr><td colspan="5"><div class="empty">Your laps appear here as you drive</div></td></tr>`;
}

async function loadRecords() {
  const r = await api("records");
  const tracks = new Set(r.records.map(x => x.track)).size, cars = new Set(r.records.map(x => x.car)).size, laps = r.records.reduce((a, x) => a + x.laps, 0);
  $("#rec").innerHTML = (r.records.length ? `<div class="recsum" style="grid-column:1/-1"><div><b class="num">${tracks}</b><span>track${tracks === 1 ? "" : "s"}</span></div><div><b class="num">${cars}</b><span>car${cars === 1 ? "" : "s"}</span></div><div><b class="num">${laps}</b><span>clean laps</span></div><div><b class="num">${r.records.length}</b><span>personal bests</span></div></div>` : "") + r.records.map(x => `<div class="rec" data-s="${esc(x.session || "")}">${carImg(x.livery_id)}
      <div class="tr">${esc(x.track)}</div><div class="ly">${esc(x.layout)} \u00b7 ${esc(x.car || "")}</div>
      <div class="bt"><span class="v num">${fmt(x.lap_time)}</span><span class="badge pb">Personal best</span></div>
      <div class="ft"><span>${esc((x.date || "").slice(0, 10))}</span><span>\u2022</span><span>${x.laps} clean laps</span><span>\u2022</span><span>${x.corners} corners mapped</span></div></div>`).join("")
    || `<div class="empty" style="grid-column:1/-1"><b>No records yet</b>Your best lap on every track and car shows up here.</div>`;
  $$(".rec").forEach(el => el.onclick = () => { if (!el.dataset.s) return; S.sid = el.dataset.s; S.followLive = false; S.session = null; loadSession().then(() => show("dash")); });
}

/* ------------------------------------------------------------------ compare */
async function ensureChoices() {
  if (S.choices && S.choices.sid === S.sid) return S.choices;
  const r = await api("choices?id=" + encodeURIComponent(S.sid || ""));
  r.sid = S.sid; S.choices = r;
  const keys = r.choices.map(c => c.key);
  if (!keys.includes(S.sel.a)) S.sel.a = r.a;
  if (!keys.includes(S.sel.b)) S.sel.b = r.b;
  for (const [id, k] of [["#sel-a", "a"], ["#sel-b", "b"]]) {
    const sel = $(id);
    sel.innerHTML = r.choices.map(c => `<option value="${esc(c.key)}">${esc(c.label)}  ·  ${fmt(c.time)}${c.kind === "lap" && !c.valid ? "  (didn't count)" : ""}${c.note ? "  ·  " + esc(c.note) : ""}</option>`).join("");
    sel.value = S.sel[k] || "";
    sel.onchange = () => { S.sel[k] = sel.value; S.cmp = null; S.rp = null; renderPage(true); };
  }
  return r;
}
async function loadCompare(force) {
  if (!S.sid) { $("#cmp-sum").innerHTML = '<span class="muted">Drive a session first.</span>'; return; }
  await ensureChoices();
  const key = [S.sid, S.sel.a, S.sel.b].join("|");
  if (!S.cmp || S.cmp.key !== key) {
    const r = await api(`compare?id=${encodeURIComponent(S.sid)}&a=${encodeURIComponent(S.sel.a || "")}&b=${encodeURIComponent(S.sel.b || "")}&analysis=1`);
    r.key = key; S.cmp = r;
  }
  const r = S.cmp;
  updateRaceBtn();
  if (r.error) { $("#cmp-sum").innerHTML = `<span class="muted">${esc(r.error)}</span>`; cmpChart($("#ch-cmp"), null); return; }
  const diff = r.B.lap_time - r.A.lap_time;
  const lose = (r.findings || []).filter(f => f.total > 0.02).sort((a, b) => b.total - a.total)[0];
  const gain = (r.findings || []).filter(f => f.total < -0.02).sort((a, b) => a.total - b.total)[0];
  $("#cmp-sum").innerHTML = `<span class="row"><span class="chip-a"></span><b>${esc(r.A.name)}</b><span class="num big">${fmt(r.A.lap_time)}</span></span>
    <span class="row"><span class="chip-b"></span><b>${esc(r.B.name)}</b><span class="num big">${fmt(r.B.lap_time)}</span></span>
    <span class="num big ${diff > 0 ? "good" : "bad"}">${sign(diff)}s</span><span class="muted">${diff > 0 ? "lap A is quicker" : "lap B is quicker"}</span>
    <span class="sp"></span>${lose ? `<span>A loses most in <b>${esc(lose.label)}</b> <span class="bad num">+${lose.total.toFixed(2)}</span></span>` : ""}
    ${gain ? `<span>gains most in <b>${esc(gain.label)}</b> <span class="good num">${gain.total.toFixed(2)}</span></span>` : ""}`;
  cmpChart($("#ch-cmp"), r);
}
function cmpChart(el, r) {
  const { c, ctx, w, h, tip } = setupCanvas(el);
  if (!r || r.error) return emptyChart(ctx, w, h, "Pick two laps to compare");
  const A = r.A, B = r.B, n = Math.min(A.v.length, B.v.length), bin = A.bin;
  const raw = []; for (let i = 0; i < n; i++) raw.push(B.t[i] - A.t[i]);
  const delta = raw.map((_, i) => { let s = 0, k = 0; for (let j = Math.max(0, i - 6); j <= Math.min(n - 1, i + 6); j++) { s += raw[j]; k++; } return s / k; });
  delta[n - 1] = raw[n - 1];
  const hasMap = (A.x && A.x.length) || (B.x && B.x.length);
  const Lm = 60, Rm = w - (hasMap ? 220 : 14), X = i => Lm + (Rm - Lm) * i / Math.max(1, n - 1);
  const panels = [["Gap  ·  above = B slower", .25], ["Speed  km/h", .35], ["Throttle", .2], ["Brake", .2]];
  let top = 6; const avail = h - 34, boxes = panels.map(([t, f]) => { const ph = avail * f; const b = [top, top + ph - 14, t]; top += ph; return b; });
  // corner markers
  ctx.font = "600 11px 'Barlow SC', Segoe UI"; ctx.textAlign = "center";
  for (const cn of r.corners) {
    const i = cn.apex * 2 / bin; if (i < 0 || i >= n) continue;
    ctx.fillStyle = cn.flat ? css("--green") : css("--muted"); ctx.fillText(cn.label, X(i), h - 10);
  }
  const panel = (box, series, lo, hi, cols, opts = {}) => {
    const [y0, y1, title] = box;
    const Y = v => y1 - (y1 - y0) * (v - lo) / Math.max(1e-6, hi - lo);
    ctx.fillStyle = css("--panel-2"); ctx.fillRect(Lm, y0, Rm - Lm, y1 - y0);
    ctx.fillStyle = css("--muted"); ctx.font = "600 10.5px Inter, Segoe UI"; ctx.textAlign = "left"; ctx.fillText(title.toUpperCase(), Lm + 8, y0 + 14);
    ctx.font = FONT_AX; ctx.textAlign = "right"; ctx.fillStyle = css("--faint");
    ctx.textBaseline = "top"; ctx.fillText(opts.tick ? opts.tick(hi) : Math.round(hi), Lm - 8, y0 + 2);
    ctx.textBaseline = "bottom"; ctx.fillText(opts.tick ? opts.tick(lo) : Math.round(lo), Lm - 8, y1 - 1);
    ctx.textBaseline = "alphabetic";
    ctx.strokeStyle = "rgba(140,150,164,.16)"; ctx.setLineDash([2, 4]);
    for (const cn of r.corners) { const i = cn.apex * 2 / bin; if (i >= 0 && i < n) { ctx.beginPath(); ctx.moveTo(X(i), y0); ctx.lineTo(X(i), y1); ctx.stroke(); } }
    ctx.setLineDash([]);
    if (opts.zero != null) { ctx.strokeStyle = css("--border-2"); ctx.beginPath(); ctx.moveTo(Lm, Y(0)); ctx.lineTo(Rm, Y(0)); ctx.stroke(); }
    series.forEach((s, k) => {
      const step = Math.max(1, Math.floor(n / 1200));
      if (opts.fill) {
        ctx.beginPath(); ctx.moveTo(X(0), Y(0));
        for (let i = 0; i < n; i += step) ctx.lineTo(X(i), Y(Math.max(lo, Math.min(hi, s[i]))));
        ctx.lineTo(X(n - 1), Y(0)); ctx.closePath(); ctx.fillStyle = "rgba(240,82,82,.12)"; ctx.fill();
      }
      ctx.strokeStyle = cols[k]; ctx.lineWidth = 1.7; ctx.beginPath();
      for (let i = 0; i < n; i += step) { const p = [X(i), Y(Math.max(lo, Math.min(hi, s[i])))]; i ? ctx.lineTo(...p) : ctx.moveTo(...p); }
      ctx.stroke();
    });
    return Y;
  };
  const m = Math.max(0.05, ...delta.map(Math.abs));
  panel(boxes[0], [delta], -m, m, [css("--red")], { zero: 0, fill: true, tick: v => sign(v, 2) });
  const vmax = Math.max(...A.v.slice(0, n), ...B.v.slice(0, n)), vmin = Math.min(...A.v.slice(0, n), ...B.v.slice(0, n));
  panel(boxes[1], [A.v, B.v], vmin - 5, vmax + 5, [css("--lap-a"), css("--lap-b")]);
  panel(boxes[2], [A.thr, B.thr], 0, 1.05, [css("--lap-a"), css("--lap-b")], { tick: v => Math.round(v * 100) + "%" });
  panel(boxes[3], [A.brk, B.brk], 0, 1.05, [css("--lap-a"), css("--lap-b")], { tick: v => Math.round(v * 100) + "%" });
  const mm = miniTrack(el, A.x && A.x.length ? A : (B.x && B.x.length ? B : null));
  const snap = ctx.getImageData(0, 0, c.width, c.height);
  c.onmousemove = e => {
    const rr = c.getBoundingClientRect(), mx = e.clientX - rr.left;
    if (mx < Lm || mx > Rm) { tip.style.display = "none"; return; }
    const i = Math.round((mx - Lm) / (Rm - Lm) * (n - 1));
    ctx.putImageData(snap, 0, 0);
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.restore();
    ctx.strokeStyle = "rgba(232,237,243,.5)"; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(X(i), 4); ctx.lineTo(X(i), h - 26); ctx.stroke();
    if (mm) mm(i);
    tip.style.display = "block"; tip.style.left = Math.min(Math.max(X(i), 120), w - 120) + "px"; tip.style.top = "70px";
    tip.innerHTML = `<span class="faint">${Math.round(i * bin)} m</span> &nbsp; gap <b class="num ${delta[i] > 0 ? "bad" : "good"}">${sign(delta[i], 2)}s</b><br>
      <span class="chip-a"></span> ${Math.round(A.v[i])} km/h · thr ${Math.round(A.thr[i] * 100)}% · brk ${Math.round(A.brk[i] * 100)}%<br>
      <span class="chip-b"></span> ${Math.round(B.v[i])} km/h · thr ${Math.round(B.thr[i] * 100)}% · brk ${Math.round(B.brk[i] * 100)}%`;
  };
  c.onmouseleave = () => { ctx.putImageData(snap, 0, 0); tip.style.display = "none"; if (mm) mm(null); };
}
function miniTrack(el, g) {
  let mc = $("canvas.mini", el);
  if (!g) { if (mc) mc.remove(); return null; }
  if (!mc) { mc = document.createElement("canvas"); mc.className = "mini"; el.appendChild(mc); }
  const dpr = window.devicePixelRatio || 1, W = 190, H = 140;
  mc.width = W * dpr; mc.height = H * dpr;
  const ctx = mc.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const xs = g.x, zs = g.z;
  let minx = 1e9, maxx = -1e9, minz = 1e9, maxz = -1e9;
  for (let i = 0; i < xs.length; i++) { minx = Math.min(minx, xs[i]); maxx = Math.max(maxx, xs[i]); minz = Math.min(minz, zs[i]); maxz = Math.max(maxz, zs[i]); }
  const sc = Math.min((W - 24) / (maxx - minx || 1), (H - 24) / (maxz - minz || 1));
  const ox = (W - (maxx - minx) * sc) / 2, oy = (H - (maxz - minz) * sc) / 2;
  const P = i => [ox + (xs[i] - minx) * sc, oy + (maxz - zs[i]) * sc];
  const base = () => { ctx.clearRect(0, 0, W, H); ctx.fillStyle = "rgba(7,9,12,.85)"; roundRect(ctx, 0, 0, W, H, 10); ctx.fill();
    ctx.strokeStyle = "#3a4452"; ctx.lineWidth = 3; ctx.lineJoin = "round"; ctx.beginPath();
    for (let i = 0; i < xs.length; i += 2) { const p = P(i); i ? ctx.lineTo(...p) : ctx.moveTo(...p); } ctx.closePath(); ctx.stroke();
    const s0 = P(0); ctx.fillStyle = "#fff"; ctx.fillRect(s0[0] - 1.5, s0[1] - 4, 3, 8); };
  base();
  return i => { base(); if (i == null) return; const p = P(Math.min(xs.length - 1, i));
    ctx.fillStyle = css("--accent"); ctx.shadowColor = css("--accent"); ctx.shadowBlur = 10; ctx.beginPath(); ctx.arc(p[0], p[1], 5, 0, 7); ctx.fill(); ctx.shadowBlur = 0; };
}
$("#b-toreplay").onclick = () => show("replay");
$("#b-share").onclick = async () => {
  if (!S.session) return;
  const r = await api("export_lap?id=" + encodeURIComponent(S.sid));
  if (r.error) return toast(r.error, "err");
  const blob = await r.blob(), a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = `${(S.st?.settings.driver || "me")}_${S.session.track}_${S.session.layout}.relap`.replace(/\s+/g, "_");
  a.click(); toast("Saved your best lap. Send the file to your friend - they open Compare laps > Import friend's lap.", "ok", "Lap saved");
};
$("#b-import").onclick = () => $("#f-import").click();
$("#f-import").onchange = async e => {
  const f = e.target.files[0]; if (!f) return; e.target.value = "";
  let lap; try { lap = JSON.parse(await f.text()); } catch (x) { return toast("That isn't a Race Engineer lap file.", "err"); }
  const r = await api("import_lap", { lap });
  if (r.error) return toast(r.error, "err");
  toast(`${r.driver}: ${r.track} · ${r.layout}, ${fmt(r.lap_time)}`, "ok", "Lap added");
  S.choices = null; S.cmp = null; renderPage(true);
};
function updateRaceBtn() {
  const racing = S.st?.live.ghost_name;
  $("#b-raceb").textContent = racing ? `✓ Racing ${racing} · stop` : "Race lap B while driving";
  $("#b-raceb").classList.toggle("primary", !!racing);
}
$("#b-raceb").onclick = async () => {
  const racing = S.st?.live.ghost_name;
  const r = await api("race_ghost", racing ? { key: null } : { id: S.sid, key: S.sel.b });
  if (r.error) return toast(r.error, "err");
  if (r.racing) toast(`Purple dot on your overlay map = ${r.racing}. After every lap the engineer tells you where you lost time.`, "ok", `Racing ${r.racing}`);
  await pollState(); updateRaceBtn();
};

/* ------------------------------------------------------------------ replay */
const RP = { play: false, T: 0, speed: 1, cam: "tv", follow: "A", zoom: 1, last: 0 };
async function loadReplay(force) {
  if (!S.sid) return;
  await ensureChoices();
  const key = [S.sid, S.sel.a, S.sel.b].join("|");
  if (!S.cmp || S.cmp.key !== key) { const r = await api(`compare?id=${encodeURIComponent(S.sid)}&a=${encodeURIComponent(S.sel.a || "")}&b=${encodeURIComponent(S.sel.b || "")}&analysis=1`); r.key = key; S.cmp = r; }
  const r = S.cmp;
  if (r.error) { $("#rp-find").innerHTML = `<div class="empty">${esc(r.error)}</div>`; S.rp = null; drawRP(); return; }
  if (!S.rp || S.rp.key !== key) {
    const A = new GhostLap(r.A), B = new GhostLap(r.B);
    let base;
    if (A.x && B.x && A.n === B.n && A.bin === B.bin) base = [A.x.map((v, i) => (v + B.x[i]) / 2), A.z.map((v, i) => (v + B.z[i]) / 2), A.bin];
    else if (B.x) base = [B.x, B.z, B.bin]; else if (A.x) base = [A.x, A.z, A.bin];
    S.rp = { key, A, B, base, names: r.names || [A.name, B.name] };
    RP.T = 0; $("#rp-scrub").max = Math.max(A.lapTime, B.lapTime) + 0.5;
  }
  const [na, nb] = S.rp.names;
  $("#rp-na").textContent = na; $("#rp-nb").textContent = nb; $("#rp-ta").textContent = fmt(r.A.lap_time); $("#rp-tb").textContent = fmt(r.B.lap_time);
  const losses = (r.findings || []).filter(f => f.total > 0.02), gains = (r.findings || []).filter(f => f.total < -0.02).sort((a, b) => a.total - b.total);
  $("#rp-find").innerHTML = (losses.length ? losses.slice(0, 6).map(f => `<div class="fd" data-t="${f.t_a}"><div class="h">${esc(f.label)}<span class="v bad">+${f.total.toFixed(2)}s</span></div>
      <p>${esc(f.why || "Same inputs - small gains all through the corner.")}</p>${f.advice && f.why ? `<small>\u2192 ${esc(f.advice[0].toUpperCase() + f.advice.slice(1))}.</small>` : ""}</div>`).join("") : `<div class="empty">No clear losses - it's small bits everywhere.</div>`) +
    (gains.length ? `<h3 class="mt">${na === "You" ? "Where you're quicker" : `Where ${esc(na)} is quicker`}</h3>` + gains.slice(0, 3).map(f => `<div class="fd" data-t="${f.t_a}"><div class="h">${esc(f.label)}<span class="v good">${f.total.toFixed(2)}s</span></div></div>`).join("") : "");
  $$(".fd", $("#rp-find")).forEach(el => el.onclick = () => { RP.T = +el.dataset.t; drawRP(); });
  drawRP();
}
function drawRP() {
  const cv = $("#rp"), dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight;
  if (!w || !h) return;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (!S.rp) { ctx.fillStyle = "#0b0f14"; ctx.fillRect(0, 0, w, h); emptyChart(ctx, w, h, "Pick two laps in Compare laps (lap A = you, lap B = the one to beat)"); return; }
  const { A, B, base, names } = S.rp, corners = S.cmp.corners;
  const lab = Object.fromEntries(corners.map(c => [c.id, c.label]));
  drawReplay(ctx, w, h, { A, B, T: RP.T, base, corners, label: id => lab[id] || "T" + id, mode: RP.cam, zoom: RP.zoom, follow: RP.follow,
    names, colA: css("--lap-a"), colB: css("--lap-b"), findings: S.cmp.findings });
  const [lead, gap] = gapAt(A, B, RP.T);
  $("#rp-clock").textContent = fmt(Math.min(RP.T, Math.max(A.lapTime, B.lapTime)));
  $("#rp-gap").innerHTML = gap < 0.005 ? "Level" : `<span style="color:${lead === A ? css("--lap-a") : css("--lap-b")}">${esc(lead === A ? names[0] : names[1])}</span> ahead by ${gap.toFixed(2)}s`;
  $("#rp-scrub").value = RP.T;
}
function rpTick(ts) {
  if (!RP.play) return;
  const dt = RP.last ? (ts - RP.last) / 1000 : 0; RP.last = ts;
  RP.T += dt * RP.speed;
  const end = Math.max(S.rp.A.lapTime, S.rp.B.lapTime) + 0.5;
  if (RP.T >= end) { RP.T = end; setPlay(false); }
  drawRP();
  if (RP.play) requestAnimationFrame(rpTick);
}
function setPlay(on) {
  if (!S.rp) return;
  RP.play = on; RP.last = 0;
  if (on && RP.T >= Math.max(S.rp.A.lapTime, S.rp.B.lapTime)) RP.T = 0;
  $("#rp-play").classList.toggle("go", !on); $("#rp-play").classList.toggle("primary", on);
  $("#rp-play span").textContent = on ? "Pause" : "Play replay";
  $("#rp-play svg").innerHTML = on ? '<path d="M7 5h3.5v14H7zM13.5 5H17v14h-3.5z"/>' : '<path d="M7 4.5v15l12-7.5z"/>';
  if (on) requestAnimationFrame(rpTick);
}
$("#rp-play").onclick = () => setPlay(!RP.play);
$("#rp-restart").onclick = () => { RP.T = 0; drawRP(); };
$("#rp-scrub").oninput = e => { RP.T = +e.target.value; drawRP(); };
const segs = (id, fn) => $$(id + " button").forEach(b => b.onclick = () => { $$(id + " button").forEach(x => x.classList.toggle("on", x === b)); fn(b.dataset.v); drawRP(); });
segs("#rp-speed", v => RP.speed = +v); segs("#rp-cam", v => RP.cam = v); segs("#rp-follow", v => RP.follow = v);
$("#rp-zin").onclick = () => { RP.zoom = Math.min(5, RP.zoom * 1.35); drawRP(); };
$("#rp-zout").onclick = () => { RP.zoom = Math.max(0.2, RP.zoom / 1.35); drawRP(); };
$("#rp").addEventListener("wheel", e => { e.preventDefault(); RP.zoom = Math.max(0.2, Math.min(5, RP.zoom * (e.deltaY < 0 ? 1.12 : 1 / 1.12))); drawRP(); }, { passive: false });
$("#rp-debrief").onclick = async () => { const r = await api("debrief", { id: S.sid, a: S.sel.a, b: S.sel.b }); if (r.error) toast(r.error, "err"); else toast("Listen on the radio.", "ok", "Engineer debrief"); };

/* ------------------------------------------------------------------ leaderboard */
async function loadBoard(force) {
  if (!S.sid) { $("#lb-rows").innerHTML = ""; $("#lb-empty").innerHTML = `<div class="empty">Drive a session first.</div>`; return; }
  if (!force && S.board && S.board.sid === S.sid) return renderBoard();
  $("#lb-status").textContent = "Loading...";
  const r = await api("board?id=" + encodeURIComponent(S.sid) + (force === "refresh" ? "&refresh=1" : ""));
  r.sid = S.sid; S.board = r; renderBoard();
}
function renderBoard() {
  const r = S.board; if (!r) return;
  const me = r.driver, fr = new Set((r.friends || []).map(f => f.toLowerCase()));
  let rows = r.rows || [];
  if (S.lbFilter === "friends") rows = rows.filter(x => x.driver === me || fr.has(x.driver.toLowerCase()));
  $("#lb-status").textContent = r.error || (r.track ? `${r.track} · ${r.layout} · best lap per driver and car` : "");
  const best = rows.length ? rows[0].lap_time : 0;
  const order = [1, 0, 2];
  $("#lb-podium").innerHTML = rows.length >= 2 ? order.filter(i => rows[i]).map(i => { const x = rows[i];
    return `<div class="pod p${i + 1}"><span class="place">${i + 1}</span>${carImg(x.livery_id)}
      <div class="who"><b>${esc(x.driver)}</b>${x.driver === me ? '<span class="badge acc">You</span>' : fr.has(x.driver.toLowerCase()) ? '<span class="badge pb">Friend</span>' : ""}</div>
      <div class="muted" style="font-size:12px">${esc(x.car)}</div>
      <div class="row"><span class="tm num">${fmt(x.lap_time)}</span><span class="sp"></span><span class="gp">${i ? "+" + (x.lap_time - best).toFixed(3) : "Fastest"}</span></div>
      ${x.driver === me ? "" : `<div class="acts"><button class="btn sm" data-cmp="${x.id}">Compare</button><button class="btn sm" data-rp="${x.id}">Replay</button></div>`}</div>`; }).join("") : "";
  $("#lb-rows").innerHTML = rows.map((x, i) => {
    const isMe = x.driver === me, isFr = fr.has(x.driver.toLowerCase());
    return `<tr class="${isMe ? "me" : ""} ${i === 0 ? "p1" : ""}"><td class="pos">${i + 1}</td>
      <td><b>${esc(x.driver)}</b> ${isMe ? '<span class="badge acc">You</span>' : isFr ? '<span class="badge pb">Friend</span>' : ""}</td>
      <td><div class="carc">${carImg(x.livery_id, "thumb")}<span class="muted">${esc(x.car)}</span></div></td><td class="r num" style="font-size:15px">${fmt(x.lap_time)}</td>
      <td class="r num muted">${i ? "+" + (x.lap_time - best).toFixed(3) : ""}</td>
      <td class="r">${isMe ? "" : `<button class="btn sm" data-cmp="${x.id}">Compare</button> <button class="btn sm" data-rp="${x.id}">Replay</button>`}</td></tr>`;
  }).join("");
  $("#lb-empty").innerHTML = rows.length ? "" : `<div class="empty"><b>${r.available === false ? "Leaderboard not set up" : S.lbFilter === "friends" ? "None of your friends has a lap here yet" : "Nobody has shared a lap here yet"}</b>${r.available === false ? "" : "Be the first - switch on the online leaderboard in Settings."}</div>`;
  $$("[data-cmp]").forEach(b => b.onclick = () => fetchLap(b.dataset.cmp, "cmp"));
  $$("[data-rp]").forEach(b => b.onclick = () => fetchLap(b.dataset.rp, "replay"));
  $("#lb-me").innerHTML = `<h3>You</h3>` + (me ? `<div class="row"><b style="font-size:15px">${esc(me)}</b><span class="sp"></span>${r.joined ? '<span class="badge green">On the leaderboard</span>' : '<span class="badge">Not sharing</span>'}</div>`
    : `<div class="muted">Drive once in RaceRoom so I know your name.</div>`) +
    `<div class="muted mt-s" style="font-size:12px">${esc(r.status || "")}</div>` +
    (r.joined ? "" : `<button class="btn primary mt" id="lb-join" style="width:100%">Join with my RaceRoom name</button>`) + boardTarget(rows, me);
  const j = $("#lb-join"); if (j) j.onclick = () => toggleCloud(true);
  $$("[data-tgt]").forEach(b => b.onclick = () => fetchLap(b.dataset.tgt, b.dataset.pg));
  $("#fr-list").innerHTML = (r.friends || []).map(f => `<span class="badge pb" style="padding:4px 6px 4px 10px">${esc(f)} <a data-rm="${esc(f)}" style="cursor:pointer;opacity:.7;padding:0 4px">✕</a></span>`).join("") || `<span class="faint">No friends added yet.</span>`;
  $$("[data-rm]").forEach(a => a.onclick = async () => { await api("settings", { key: "friend_remove", value: a.dataset.rm }); loadBoard(true); });
}
// "Your next target": the driver right above you, the gap, and one click to see where he's faster
function boardTarget(rows, me) {
  const i = rows.findIndex(x => x.driver === me);
  if (i < 0 || rows.length < 2) return "";
  const mine = rows[i], n = rows.length;
  const pct = n > 1 ? 100 * (n - 1 - i) / (n - 1) : 100;
  const ladder = `<div class="tg-ladder"><span style="width:${pct}%"></span><i style="left:${pct}%"></i></div><div class="row faint" style="font-size:11px;margin-top:4px"><span>P${n}</span><span class="sp"></span><span>P1</span></div>`;
  if (i === 0) {
    const nx = rows[1];
    return `<div class="tg"><div class="k">You're P1</div><div class="tg-gap good num">-${(nx.lap_time - mine.lap_time).toFixed(3)}s</div>
      <div class="muted" style="font-size:12.5px">ahead of <b>${esc(nx.driver)}</b>. Keep an eye on him.</div>${ladder}
      <div class="row mt-s" style="gap:6px"><button class="btn sm" data-tgt="${nx.id}" data-pg="cmp">Compare with ${esc(nx.driver.split(" ")[0])}</button></div></div>`;
  }
  const t = rows[i - 1], gap = mine.lap_time - t.lap_time;
  return `<div class="tg"><div class="k">Your next target · P${i}</div><div class="row" style="align-items:baseline;gap:10px"><b style="font-size:16px">${esc(t.driver)}</b><span class="sp"></span><span class="tg-gap bad num">+${gap.toFixed(3)}s</span></div>
    <div class="muted" style="font-size:12.5px">That's ${(100 * gap / t.lap_time).toFixed(1)}% - about ${(gap / Math.max(1, (S.session && S.session.corners || []).length || 10)).toFixed(2)}s per corner.</div>${ladder}
    <div class="row mt-s" style="gap:6px"><button class="btn primary sm" data-tgt="${t.id}" data-pg="cmp">Where is he faster?</button><button class="btn sm" data-tgt="${t.id}" data-pg="replay">Watch his lap</button></div></div>`;
}
async function fetchLap(id, page) {
  toast("Downloading the lap...", "", "Leaderboard");
  const r = await api("board/fetch", { lap_id: +id, id: S.sid });
  if (r.error) return toast(r.error, "err");
  S.choices = null; S.cmp = null; S.rp = null; await ensureChoices();
  if (r.key) { S.sel.b = r.key; if (S.choices.choices.some(c => c.key === "ref")) S.sel.a = "ref"; $("#sel-a").value = S.sel.a; $("#sel-b").value = S.sel.b; }
  show(page);
}
segs("#lb-filter", v => { S.lbFilter = v; renderBoard(); });
$("#lb-refresh").onclick = () => loadBoard("refresh");
$("#lb-resend").onclick = async () => { const r = await api("resend", {}); if (r.error) return toast(r.error, "err"); S.resendSince = r.since; toast("Sending all your best laps...", "", "Leaderboard"); };
$("#fr-add").onsubmit = async e => { e.preventDefault(); const v = $("#fr-name").value.trim(); if (!v) return; $("#fr-name").value = ""; await api("settings", { key: "friend_add", value: v }); loadBoard(true); };
async function toggleCloud(on) {
  if (on) {
    const name = S.st?.settings.driver && S.st.settings.driver !== "Me" ? S.st.settings.driver : "your RaceRoom name";
    if (!await confirmBox("Online leaderboard", `Share your best laps online as ${name}?\n\nEveryone using Race Engineer can then see your name, lap times and the telemetry of your best laps. Your settings, sessions and voice stay on your PC.\n\nYou can switch it off any time - then your laps are removed again.`, "Share my laps")) return;
  } else if (!await confirmBox("Online leaderboard", "Stop sharing and remove your laps from the leaderboard?", "Remove my laps")) return;
  const r = await api("settings", { key: "share_online", value: on });
  if (r.error) toast(r.error, "err");
  await pollState(); if (S.page === "board") loadBoard(true);
}

/* ------------------------------------------------------------------ corners */
async function loadCorners(force) {
  if (!S.sid) return;
  const r = await api("corners?id=" + encodeURIComponent(S.sid));
  S.corners = r;
  const live = r.profile === r.live_profile;
  $("#cn-rows").innerHTML = r.corners.map(c => `<tr data-cid="${c.id}"><td class="pos" style="color:${c.flat ? "var(--green)" : "var(--accent)"}">${c.id}</td>
    <td><input type="text" class="cname" data-id="${c.id}" value="${esc(c.name)}" placeholder="T${c.id}"></td>
    <td class="muted num">${c.m} m · ${esc(c.dir)} ${c.angle != null ? c.angle + "°" : ""}<div style="margin-top:3px">${c.flat ? '<span class="badge green">Flat out</span>' : '<span class="badge acc">Braking</span>'}</div></td>
    <td class="r num">${c.min_speed != null ? c.min_speed + " km/h" : "--"}</td>
    <td class="r num ${c.loss > 0.1 ? "bad" : ""}">${c.loss != null ? "+" + Math.max(0, c.loss).toFixed(2) + "s" : "--"}</td>
    <td class="r num ${c.lost_laps ? "bad" : "faint"}">${c.lost_laps || "-"}</td>
    <td class="r">${live ? `<button class="btn sm ${r.focus === c.id ? "focus-on" : ""}" data-focus="${c.id}">${r.focus === c.id ? "● Practising" : "Practice"}</button>` : ""}</td></tr>`).join("");
  $("#cn-empty").innerHTML = r.corners.length ? "" : `<div class="empty"><b>No corners yet</b>Drive one clean lap here and the corners appear.</div>`;
  $$("[data-focus]").forEach(b => b.onclick = async () => { const id = +b.dataset.focus; await api("focus", { cid: r.focus === id ? null : id }); loadCorners(true); });
  if (!S.session || S.session.id !== S.sid) { try { S.session = await api("session?id=" + encodeURIComponent(S.sid)); } catch (e) {} }
  $("#cn-map").innerHTML = cornerMap(S.session || {}, r);
  $(".cn-map").style.display = $("#cn-map").innerHTML ? "" : "none";
  const hi = (id, on) => { $$(`#cn-map [data-c="${id}"]`).forEach(g => g.classList.toggle("hi", on)); $$(`#cn-rows tr[data-cid="${id}"]`).forEach(t => t.classList.toggle("hi", on)); };
  $$("#cn-rows tr[data-cid]").forEach(tr => { tr.onmouseenter = () => hi(tr.dataset.cid, true); tr.onmouseleave = () => hi(tr.dataset.cid, false); });
  $$("#cn-map [data-c]").forEach(g => {
    g.onmouseenter = () => hi(g.dataset.c, true); g.onmouseleave = () => hi(g.dataset.c, false);
    g.onclick = () => { const i = $(`.cname[data-id="${g.dataset.c}"]`); if (i) { i.scrollIntoView({ block: "center", behavior: "smooth" }); i.focus(); } };
  });
}
function cornerMap(d, r) {
  const m = d.map, step = d.map_step || 1;
  if (!m || m.length < 10 || !r.corners.length) return "";
  let minx = 1e9, maxx = -1e9, minz = 1e9, maxz = -1e9;
  for (const [x, z] of m) { minx = Math.min(minx, x); maxx = Math.max(maxx, x); minz = Math.min(minz, z); maxz = Math.max(maxz, z); }
  const W = 340, H = 300, pad = 26, sc = Math.min((W - 2 * pad) / (maxx - minx || 1), (H - 2 * pad) / (maxz - minz || 1));
  const ox = (W - (maxx - minx) * sc) / 2, oy = (H - (maxz - minz) * sc) / 2;
  const X = x => ox + (x - minx) * sc, Z = z => oy + (maxz - z) * sc;
  const P = ([x, z]) => `${X(x).toFixed(1)} ${Z(z).toFixed(1)}`;
  const geo = Object.fromEntries((d.corners || []).map(c => [c.id, c]));
  let svg = `<path d="M${m.map(P).join(" L")} Z" fill="none" stroke="#2a3340" stroke-width="8" stroke-linejoin="round" stroke-linecap="round"/>`;
  const [sx, sz] = m[0];
  svg += `<rect x="${(X(sx) - 7).toFixed(1)}" y="${(Z(sz) - 2).toFixed(1)}" width="14" height="4" fill="#fff" opacity=".85"><title>Start / finish</title></rect>`;
  for (const c of r.corners) {
    const g = geo[c.id] || {}, col = c.flat ? "var(--green)" : "var(--accent)";
    const ap = g.apex != null ? g.apex : c.m / 2, s0 = g.s0 != null ? g.s0 : ap - 20, s1 = g.s1 != null ? g.s1 : ap + 20;
    const i0 = Math.max(0, Math.floor(s0 / step)), i1 = Math.min(m.length - 1, Math.ceil(s1 / step));
    const seg = i1 > i0 ? `<path class="seg" d="M${m.slice(i0, i1 + 1).map(P).join(" L")}" fill="none" stroke="${col}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>` : "";
    const [ax, az] = m[Math.min(m.length - 1, Math.round(ap / step))];
    // push the badge outwards from the track centre so it doesn't sit on the line
    const cx = (minx + maxx) / 2, cz = (minz + maxz) / 2, dx = ax - cx, dz = az - cz, dl = Math.hypot(dx, dz) || 1;
    const bx = X(ax) + dx / dl * 14, by = Z(az) - dz / dl * 14;
    svg += `<g class="cm" data-c="${c.id}">${seg}<circle cx="${bx.toFixed(1)}" cy="${by.toFixed(1)}" r="10" fill="#0e1318" stroke="${col}" stroke-width="2"/>
      <text x="${bx.toFixed(1)}" y="${(by + 3.6).toFixed(1)}" fill="#e8edf2" font-size="10.5" font-weight="700" text-anchor="middle" font-family="Barlow Semi Condensed, Segoe UI">${c.id}</text><title>${esc(c.label)}${c.loss != null ? " - avg loss +" + Math.max(0, c.loss).toFixed(2) + "s" : ""}</title></g>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${svg}</svg>`;
}
$("#cn-save").onclick = async () => {
  if (!S.corners) return;
  const names = {}; $$(".cname").forEach(i => names[i.dataset.id] = i.value.trim());
  const r = await api("corner_names", { profile: S.corners.profile, names });
  toast(r.ok ? "Used on the radio, overlay and graphs from now on." : "Couldn't save the names.", r.ok ? "ok" : "err", "Corner names");
  S.session = null; await loadSession();
};

/* ------------------------------------------------------------------ setup */
async function loadSetup() {
  if (!S.sid) return;
  const r = await api("setup?id=" + encodeURIComponent(S.sid));
  if (r.error) { $("#su-hero").innerHTML = `<div class="muted">${esc(r.error)}</div>`; return; }
  S.setup = r;
  $("#su-title").textContent = r.title;
  const sg = r.suggestion;
  $("#su-hero").innerHTML = `<div class="k">Engineer suggests</div>` + (r.pending ? `<div class="chg">Testing your last change</div><div class="why">${esc(r.notes[0].note.split("  (engineer")[0])} - drive ${3 - (r.notes[0].laps_done || 0)} more clean laps and I'll tell you if it worked.</div><div class="tprog">${[0, 1, 2].map(i => `<span class="${i < (r.notes[0].laps_done || 0) ? "on" : ""}"></span>`).join("")}</div>`
    : sg ? `<div class="chg">${esc(sg.change)}</div><div class="why">Why: ${esc(sg.issue.toLowerCase())}${sg.again ? " - it helped before" : ""}</div>
      <div class="row mt"><button class="btn primary" data-su="accept">I made this change</button><button class="btn" data-su="skip">Suggest something else</button><span class="sp"></span><button class="btn ghost" data-su="lock">My car doesn't have this setting</button></div>`
    : `<div class="chg">No change needed right now</div><div class="why">Or drive a few clean laps so I can judge the car.</div>`) +
    (r.locks.length ? `<div class="faint mt-s" style="font-size:12px">Not adjustable on this car: ${esc(r.locks.join(", "))} · <a style="cursor:pointer;color:var(--muted)" data-su="clear_locks">reset</a></div>` : "");
  $$("[data-su]").forEach(b => b.onclick = async () => { await api("setup", { profile: r.profile, action: b.dataset.su }); loadSetup(); });
  const verdict = n => {
    if (n.result == null) return ["acc", `Testing ${n.laps_done || 0}/3`];
    if (n.untested) return ["", "Not tested"];
    if (n.delta != null) return n.delta < -0.1 ? ["green", "Helped"] : n.delta > 0.1 ? ["red", "Slower"] : ["", "No difference"];
    return /worked|gone|helped/i.test(n.result) ? ["green", "Helped"] : /cost|worse|slower/i.test(n.result) ? ["red", "Slower"] : ["", "Tested"];
  };
  $("#su-notes").innerHTML = r.notes.length ? r.notes.map(n => { const [c, v] = verdict(n);
      const m = n.note.match(/^(.*?)\s*\(engineer's idea for: ([^)]*)\)\s*$/), main = m ? m[1] : n.note;
      return `<div class="nt"><div class="d">${esc(n.date)}</div><div style="min-width:0"><div class="row" style="gap:10px;align-items:baseline"><b style="flex:1;min-width:0">${esc(main)}${m ? ` <span class="faint" style="font-weight:400">- for ${esc(m[2])}</span>` : ""}</b>
        ${n.delta != null ? `<span class="num ${n.delta < -0.1 ? "good" : n.delta > 0.1 ? "bad" : "muted"}" style="font-size:13px">${sign(n.delta, 2)}s</span>` : ""}<span class="badge ${c}">${v}</span></div>
        ${n.result == null ? `<div class="mt-s faint">Drive ${3 - (n.laps_done || 0)} more clean lap${3 - (n.laps_done || 0) === 1 ? "" : "s"} and I'll tell you if it worked.</div>` : n.untested ? "" : `<div class="mt-s muted" style="font-size:13px">${esc(n.result)}</div>`}</div></div>`; }).join("")
    : `<div class="faint">No setup changes saved for this track and car yet.</div>`;
  $("#su-ana").innerHTML = (r.setup || []).length ? r.setup.map(([sev, issue, fix], i) => `<div class="it ${sev > 0 ? "set" : ""}"><span class="n">${i + 1}</span><p>${esc(issue)}<small>${esc(fix)}</small></p></div>`).join("")
    : `<div class="empty">Drive a few laps - I'll tell you what the car is doing.</div>`;
}
$("#su-form").onsubmit = async e => {
  e.preventDefault(); const text = $("#su-text").value.trim(); if (!text || !S.setup) return;
  await api("setup", { profile: S.setup.profile, action: "note", text, label: S.setup.title });
  $("#su-text").value = ""; loadSetup();
};

/* ------------------------------------------------------------------ settings */
let settingsKey = "";
function renderSettings() {
  const st = S.st; if (!st) return;
  const s = st.settings;
  const key = JSON.stringify([s, st.rec, st.focus]);
  if (key === settingsKey && $("#settings").children.length) return;
  if (document.activeElement && $("#settings").contains(document.activeElement) && document.activeElement.type === "range") return;
  settingsKey = key;
  const sw = (id, on) => `<label class="sw"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span></span></label>`;
  const field = (b, small, ctrl) => `<div class="field"><div class="lab"><b>${b}</b><small>${small}</small></div>${ctrl}</div>`;
  const rec = st.rec || {};
  const POS = ["top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"];
  const hk = s.hotkeys || {}, HK = [["status", "Status report"], ["setup", "Setup advice"], ["coach", "Coaching on / off"], ["mute", "Mute"], ["summary", "Session summary"],
    ["rating", "Race rating"], ["voice", "Next voice"], ["spotter", "Spotter on / off"], ["chatter", "Radio level"], ["ask", "Talk to your engineer"],
    ["overlay_reset", "Reset overlay"], ["overlay_view", "Overlay view"], ["ingame_toggle", "In-game overlay"], ["vol_up", "Volume up"], ["vol_down", "Volume down"]];
  $("#settings").innerHTML = `
  <div class="card"><h3>Engineer voice</h3>
    <div class="voices">${s.voices.map(v => `<button data-voice="${esc(v)}" class="${v === s.voice ? "on" : ""}">${esc(v)}</button>`).join("")}</div>
    <div class="faint mt-s" style="font-size:12px">${esc(s.voice_status)}</div>
    ${field("Record my voice", rec.state === "recording" ? `<span class="acc">Recording (${rec.left}s) - read out loud: "${esc(rec.text)}"</span>` : esc(rec.msg || "30 seconds of you talking - the engineer then sounds like you"), `<button class="btn sm" id="s-rec" ${rec.state === "recording" ? "disabled" : ""}>Record</button>`)}
    ${field("Mute the engineer", "Spotter keeps talking", sw("s-mute", s.muted))}
    ${field("Engineer volume", `${s.voice_volume}%`, `<input type="range" min="0" max="150" step="5" value="${s.voice_volume}" data-vol="voice_volume">`)}
    ${field("Spotter volume", `${s.spotter_volume}%`, `<input type="range" min="0" max="150" step="5" value="${s.spotter_volume}" data-vol="spotter_volume">`)}
  </div>
  <div class="card"><h3>On the radio</h3>
    ${field("How much he talks", "Essentials = only what matters, Full = everything", `<div class="seg" id="s-chat">${["Essentials", "Normal", "Full"].map(v => `<button data-v="${v}" class="${s.chatter === v ? "on" : ""}">${v}</button>`).join("")}</div>`)}
    ${field("Corner coaching", "Tips on braking, apex and exit after each corner", sw("s-coach", s.coaching))}
    ${field("Spotter", "\"Car left\" / \"Car right\"", sw("s-spot", s.spotter))}
    ${field(`Say "Hey ${esc(s.wake_name)}"`, !s.wake_available ? "Works in the Windows app" : !s.wake_word ? `Ask without a button: "Hey ${esc(s.wake_name)}, how's my pace?"` : s.stt === "downloading" ? "Setting up (one-time download, about 55 MB)..." : s.stt === "error" ? '<span class="bad">Speech recognition isn\'t available on this PC</span>' : s.wake_active ? `<span class="good">Listening</span> - say "Hey ${esc(s.wake_name)}, how's my pace?" ("Hey engineer" works too)` : "Starting the microphone...", sw("s-wake", s.wake_word && s.wake_available))}
    ${field("Talk to your engineer", s.radio_learning ? '<span class="acc">Press the wheel button you want for the radio...</span>' : `Push ${s.radio_wheel ? `wheel button ${s.radio_wheel} or ` : ""}<span class="kbd">${esc(s.radio_key || "-")}</span> and ask${s.stt === "downloading" ? " - setting up..." : ""}`, `<button class="btn sm" id="s-learn">Use a wheel button</button>`)}
  </div>
  <div class="card"><h3>Overlay</h3>
    ${field("Desktop overlay", "Throttle / brake trace and track map", sw("s-ov", s.overlay))}
    ${field("Overlay position", "Lost it off screen? Put it back", `<button class="btn sm" data-cmd="overlay_reset">Reset position</button>`)}
    ${field("Overlay view", "Trace / setup / rating", `<button class="btn sm" data-cmd="overlay_view">Switch view</button>`)}
    ${field("In-game overlay", "Inside RaceRoom in fullscreen (needs the Steam launch option)", sw("s-ingame", s.ingame_visible))}
    ${field("In-game position", s.ingame_pos.replace("-", " "), `<div class="posgrid">${POS.map(p => `<button title="${p}" data-pos="${p}" class="${p === s.ingame_pos ? "on" : ""}"></button>`).join("")}</div>`)}
    ${field("In-game size", Math.round(s.ingame_scale * 100) + "%", `<input type="range" min="0.6" max="1.5" step="0.05" value="${s.ingame_scale}" id="s-scale">`)}
  </div>
  <div class="card"><h3>Streaming</h3>
    <div class="field"><div class="lab"><b>OBS browser source</b><small>Add a Browser source in OBS with this link (transparent background)</small><div class="copy mt-s"><code>${esc(s.overlay_url || "off - port busy")}</code><button class="btn sm" data-copy="${esc(s.overlay_url || "")}">Copy</button></div></div></div>
    <div class="field"><div class="lab"><b>Steam launch option</b><small>Steam > RaceRoom > Properties > Launch options - shows the overlay inside the game</small><div class="copy mt-s"><code>${esc(s.steam_option || "")}</code><button class="btn sm" data-copy="${esc(s.steam_option || "")}">Copy</button></div></div></div>
  </div>
  <div class="card"><h3>Online leaderboard</h3>
    ${field(s.cloud ? `Sharing as ${esc(s.driver)}` : "Share my best laps", s.cloud_available ? esc(s.cloud_status || "Compare with everyone using Race Engineer") : "Not set up in this version", sw("s-cloud", s.cloud))}
  </div>
  <div class="card"><h3>Keyboard shortcuts</h3><div class="keys">${HK.map(([k, l]) => `<div><span class="muted">${l}</span><span class="kbd">${esc(hk[k] || "-")}</span></div>`).join("")}</div></div>`;
  $$("[data-voice]").forEach(b => b.onclick = () => set("voice", b.dataset.voice));
  $("#s-rec").onclick = async () => { await api("record", {}); pollState(); };
  $("#s-mute").onchange = () => cmd("mute");
  $$("[data-vol]").forEach(r => { r.oninput = () => { r.closest(".field").querySelector("small").textContent = r.value + "%"; }; r.onchange = () => set(r.dataset.vol, +r.value); });
  $$("#s-chat button").forEach(b => b.onclick = () => set("chatter", b.dataset.v));
  $("#s-coach").onchange = () => cmd("coach"); $("#s-spot").onchange = () => cmd("spotter");
  $("#s-wake").onchange = e => set("wake_word", e.target.checked);
  $("#s-learn").onclick = async () => { const r = await api("radio_learn", {}); if (r.error) toast(r.error, "err"); pollState(); };
  $("#s-ov").onchange = () => cmd("overlay"); $("#s-ingame").onchange = () => cmd("ingame_toggle");
  $$("[data-cmd]").forEach(b => b.onclick = () => cmd(b.dataset.cmd));
  $$("[data-pos]").forEach(b => b.onclick = () => set("ingame_pos", b.dataset.pos));
  $("#s-scale").onchange = e => set("ingame_scale", +e.target.value);
  $$("[data-copy]").forEach(b => b.onclick = async () => { try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy", 2000); } catch (e) { toast("Couldn't copy - select the text instead.", "err"); } });
  $("#s-cloud").onchange = e => { e.target.checked = !e.target.checked; toggleCloud(!s.cloud); };
}
async function cmd(c) { await api("cmd", { cmd: c }); settingsKey = ""; await pollState(); }
async function set(k, v) { const r = await api("settings", { key: k, value: v }); if (r.error) toast(r.error, "err"); settingsKey = ""; await pollState(); }

/* ------------------------------------------------------------------ boot */
window.addEventListener("pagehide", () => { try { navigator.sendBeacon("/api/bye?t=" + window.TOKEN); } catch (e) {} });
window.addEventListener("resize", () => { clearTimeout(window._rz); window._rz = setTimeout(() => { if (S.page === "dash") renderDash(); else if (S.page === "cmp") cmpChart($("#ch-cmp"), S.cmp); else if (S.page === "replay") drawRP(); }, 120); });
// number keys jump between pages (not while typing), nav works with Tab + Enter
const NAVKEYS = ["dash", "cmp", "replay", "records", "board", "corners", "setup", "settings"];
$$("#nav a[data-p]").forEach(a => { a.tabIndex = 0; const k = NAVKEYS.indexOf(a.dataset.p); if (k >= 0) a.title = `${a.textContent.trim()}  (${k + 1})`;
  a.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); a.click(); } }); });
document.addEventListener("keydown", e => {
  const tag = document.activeElement.tagName;
  const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || document.activeElement.isContentEditable;
  if (!typing && !e.ctrlKey && !e.altKey && !e.metaKey && /^[1-8]$/.test(e.key)) { const a = $(`#nav a[data-p="${NAVKEYS[+e.key - 1]}"]`); if (a) a.click(); return; }
  if (S.page === "replay" && e.code === "Space" && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
    e.preventDefault(); if (tag === "BUTTON") document.activeElement.blur(); setPlay(!RP.play);
  }
});
(async function boot() {
  let p = "dash"; try { p = localStorage.getItem("re_page") || "dash"; } catch (e) {}
  if (!TITLES[p]) p = "dash";
  await pollState(); await pollSessions(); show(p);
  // poll faster while driving with the dashboard open, so the live car glides round the map
  (function tick() { pollState().finally(() => setTimeout(tick, S.page === "dash" && S.st && S.st.live.status === "driving" ? 300 : 1000)); })();
  setInterval(pollSessions, 3000);
  setInterval(() => { if (S.page === "board" && S.board) loadBoard(true); }, 60000);
  setInterval(() => { if (S.page === "setup" && S.setup && S.setup.pending) loadSetup(); }, 4000);
})();
