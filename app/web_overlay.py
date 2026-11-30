"""
Web overlay: the same live overlay as a web page served from your own PC.

  http://localhost:8070/            the overlay (dark panel)
  http://localhost:8070/?clear=1    transparent background (for OBS / in-game)

Use it as an OBS "Browser" source to show it on stream, or in RaceRoom itself
(works in fullscreen) with the Steam launch option
  -webdev -webHudUrl=http://localhost:8070/?clear=1&ingame=1
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Race Engineer overlay</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#0a0e13; --panel:#10151ce6; --raised:#161d26; --grid:#1b222b; --txt:#e8edf2; --dim:#7d8794;
          --acc:#f5b301; --thr:#22c55e; --brk:#ef4444; }
  html,body { margin:0; background:var(--bg); overflow:hidden; font-family:"Segoe UI",system-ui,sans-serif; }
  html.clear, html.clear body { background:transparent; }
  #ov { position:absolute; width:680px; transform-origin:0 0; }
  body.ingame #ov { left:24px; bottom:24px; top:auto; transform-origin:0 100%; }
  .acc { height:2px; background:var(--acc); }
  .bar { height:28px; background:var(--panel); display:flex; align-items:center; font-size:11px; color:var(--dim); }
  .dot { color:var(--dim); margin:0 6px 0 10px; font-size:9px; } .dot.on { color:var(--thr); }
  .title { color:var(--acc); font-weight:600; font-size:12px; margin-right:10px; letter-spacing:.3px; }
  .grow { flex:1; } .pill { margin-right:10px; }
  canvas { display:block; }
  .msg { display:flex; background:var(--panel); min-height:40px; }
  .msg i { width:3px; background:var(--acc); flex:none; }
  .msg div { color:var(--txt); font-size:13px; padding:8px 10px; line-height:1.35; }
  .info { background:#0a0e13cc; color:var(--dim); font-size:11px; padding:5px 10px; white-space:nowrap; }
  .info b { font-weight:400; margin-right:16px; }
  #wait { position:absolute; left:10px; top:10px; color:var(--dim); font-size:12px; }
</style></head>
<body>
<div id="ov">
  <div class="acc"></div>
  <div class="bar"><span id="dot" class="dot">&#9679;</span><span class="title">RACE ENGINEER</span>
    <span id="track"></span><span class="grow"></span><span id="voice" class="pill"></span></div>
  <canvas id="c" width="680" height="200"></canvas>
  <div class="msg"><i></i><div id="msg"></div></div>
  <div class="info" id="info"></div>
</div>
<div id="wait"></div>
<script>
const P = new URLSearchParams(location.search);
if (P.get("clear")) { document.documentElement.classList.add("clear"); document.body.classList.add("clear"); }
if (P.get("ingame")) document.body.classList.add("ingame");
const scale = parseFloat(P.get("scale") || "0") || null;
const C = document.getElementById("c"), X = C.getContext("2d");
const W = 680, TW = 460, H = 200, SPAN = TW - 44, WIN = 8;
const COL = {b:"#ef4444", t:"#22c55e", p:"#f5b301", c:"#5b6573"};
const DPR = window.devicePixelRatio || 1;
C.width = W * DPR; C.height = H * DPR; C.style.width = W + "px"; C.style.height = H + "px";
X.scale(DPR, DPR);
let ref = null, refKey = null, S = null;

function fit() {
  const ov = document.getElementById("ov");
  const k = scale || Math.min(window.innerWidth / 680, 3);
  ov.style.transform = P.get("ingame") ? `scale(${scale || 1})` : `scale(${k})`;
}
window.addEventListener("resize", fit); fit();

// in-game overlay: position / size / show-hide come live from the app
let lastLayout = "";
function layout(g) {
  if (!P.get("ingame") || !g) return;
  const key = JSON.stringify(g);
  if (key === lastLayout) return;
  lastLayout = key;
  const ov = document.getElementById("ov");
  ov.style.display = g.visible ? "block" : "none";
  const m = 24, s = g.scale || 1;
  ov.style.left = ov.style.right = ov.style.top = ov.style.bottom = "auto";
  const pos = g.pos || "bottom-left";
  const v = pos.startsWith("top") ? "top" : "bottom";
  let origin;
  if (pos.endsWith("center")) {
    ov.style.left = "50%";
    ov.style[v] = m + "px";
    ov.style.transform = `translateX(-50%) scale(${s})`;
    origin = "50% " + (v === "top" ? "0" : "100%");
  } else {
    const h = pos.endsWith("right") ? "right" : "left";
    ov.style[h] = m + "px"; ov.style[v] = m + "px";
    ov.style.transform = `scale(${s})`;
    origin = (h === "left" ? "0" : "100%") + " " + (v === "top" ? "0" : "100%");
  }
  ov.style.transformOrigin = origin;
}

function poly(pts, color, width, dash) {
  if (pts.length < 2) return;
  X.beginPath(); X.setLineDash(dash || []); X.strokeStyle = color; X.lineWidth = width;
  X.lineJoin = "round"; X.lineCap = "round";
  pts.forEach((p, i) => i ? X.lineTo(p[0], p[1]) : X.moveTo(p[0], p[1]));
  X.stroke(); X.setLineDash([]);
}
function area(pts, color, base) {
  if (pts.length < 2) return;
  X.beginPath(); X.fillStyle = color;
  pts.forEach((p, i) => i ? X.lineTo(p[0], p[1]) : X.moveTo(p[0], p[1]));
  X.lineTo(pts[pts.length-1][0], base); X.lineTo(pts[0][0], base); X.closePath(); X.fill();
}
function rect(x, y, w, h, c) { X.fillStyle = c; X.fillRect(x, y, w, h); }
function text(t, x, y, font, color, align) { X.font = font; X.fillStyle = color; X.textAlign = align || "left"; X.fillText(t, x, y); }

function draw() {
  const clear = document.body.classList.contains("clear");
  X.clearRect(0, 0, W, H);
  rect(0, 0, TW, H, clear ? "rgba(10,14,19,0.78)" : "#0a0e13");
  rect(TW, 0, W - TW, H, clear ? "rgba(16,21,28,0.85)" : "#10151c");
  for (const f of [0.25, 0.5, 0.75]) rect(0, H * f, SPAN, 1, "#1b222b");
  if (!S) return;
  const u = S.ui, tr = S.trace || [];
  const top = 6, ht = H - 16, base = top + ht;
  if (tr.length > 1) {
    const now = tr[tr.length - 1][0];
    const thr = [], brk = [], spd = [], gt = [], gb = [];
    for (const r of tr) {
      const age = now - r[0]; if (age < 0 || age > WIN) continue;
      const x = SPAN * (1 - age / WIN);
      thr.push([x, top + ht * (1 - r[1])]); brk.push([x, top + ht * (1 - r[2])]);
      spd.push([x, top + ht * (1 - Math.min(r[3] * 3.6, 320) / 320)]);
      if (r[4] !== null) { gt.push([x, top + ht * (1 - r[4])]); gb.push([x, top + ht * (1 - r[5])]); }
    }
    area(thr, "rgba(34,197,94,0.13)", base); area(brk, "rgba(239,68,68,0.16)", base);
    poly(spd, "#55606d", 1); poly(gt, "#1f6a3e", 2, [5, 3]); poly(gb, "#7c2b2b", 2, [5, 3]);
    poly(thr, "#22c55e", 2); poly(brk, "#ef4444", 2);
    const last = tr[tr.length - 1], bh = H - 24;
    rect(TW - 38, 6, 14, bh, "#161d26"); rect(TW - 20, 6, 14, bh, "#161d26");
    rect(TW - 38, H - 18 - bh * last[1], 14, bh * last[1], "#22c55e");
    rect(TW - 20, H - 18 - bh * last[2], 14, bh * last[2], "#ef4444");
    text("T", TW - 31, H - 6, "600 9px Segoe UI", "#7d8794", "center");
    text("B", TW - 13, H - 6, "600 9px Segoe UI", "#7d8794", "center");
    const mid = SPAN / 2; rect(0, H - 4, SPAN, 4, "#161d26"); rect(mid, H - 7, 1, 7, "#7d8794");
    const st = last[6] * mid; rect(Math.min(mid, mid + st), H - 4, Math.abs(st), 4, "#f5b301");
  }
  text(u.speed != null ? Math.round(u.speed) : "--", 12, 34, "bold 29px Consolas, monospace", "#e8edf2");
  text("KM/H", 14, 51, "600 9px Segoe UI", "#7d8794");
  rect(52, 40, 24, 16, "#161d26");
  const g = u.gear; text(g == null ? "-" : g === -1 ? "R" : g === 0 ? "N" : String(g), 64, 52, "bold 13px Consolas, monospace", "#f5b301", "center");
  if (u.delta != null && u.delta > -999) {
    const good = u.delta < 0;
    rect(SPAN - 82, 6, 80, 24, good ? "rgba(34,197,94,0.16)" : "rgba(239,68,68,0.16)");
    text((u.delta >= 0 ? "+" : "") + u.delta.toFixed(2), SPAN - 10, 24, "bold 18px Consolas, monospace", good ? "#22c55e" : "#ef4444", "right");
  }
  if (u.corner) text((u.corner_label || ("T" + u.corner)).toUpperCase() + (u.ref_min ? `   BEST MIN ${Math.round(u.ref_min)}` : ""), SPAN - 10, 46, "600 10px Segoe UI", "#f5b301", "right");
  drawMap();
}

function drawMap() {
  const cur = S.map || [];
  const src = ref || {x: cur.map(p => p[0]), z: cur.map(p => p[1])};
  if (!src.x || src.x.length < 10) { text("track map after first lap", TW + (W - TW) / 2, H / 2, "11px Segoe UI", "#7d8794", "center"); return; }
  const minx = Math.min(...src.x), maxx = Math.max(...src.x), minz = Math.min(...src.z), maxz = Math.max(...src.z);
  const x0 = TW + 10, y0 = 10, x1 = W - 10, y1 = H - 10;
  const s = Math.min((x1 - x0) / (maxx - minx || 1), (y1 - y0) / (maxz - minz || 1));
  const ox = x0 + ((x1 - x0) - (maxx - minx) * s) / 2, oy = y0 + ((y1 - y0) - (maxz - minz) * s) / 2;
  const Pt = (x, z) => [ox + (x - minx) * s, oy + (maxz - z) * s];
  if (ref) { const pts = []; for (let i = 0; i < ref.x.length; i += 3) pts.push(Pt(ref.x[i], ref.z[i])); poly(pts, "#232b35", 7); }
  let seg = [], col = null;
  for (const p of cur) {
    const q = Pt(p[0], p[1]);
    if (p[2] !== col && seg.length) { seg.push(q); poly(seg, COL[col], 2); seg = []; }
    col = p[2]; seg.push(q);
  }
  if (seg.length > 1) poly(seg, COL[col], 2);
  if (cur.length) {
    const q = Pt(cur[cur.length - 1][0], cur[cur.length - 1][1]);
    X.beginPath(); X.arc(q[0], q[1], 6, 0, 7); X.strokeStyle = "#f5b301"; X.lineWidth = 2; X.stroke();
    X.beginPath(); X.arc(q[0], q[1], 3, 0, 7); X.fillStyle = "#e8edf2"; X.fill();
  }
  const g = S.ui.ghost_xy;
  if (g) { const q = Pt(g[0], g[1]); X.beginPath(); X.arc(q[0], q[1], 5, 0, 7); X.fillStyle = "#a78bfa"; X.fill(); }
}

function info() {
  const u = S.ui, parts = [];
  if (u.status !== "driving") parts.push((u.status || "waiting").toUpperCase());
  if (u.lap) parts.push(`LAP ${u.lap}` + (u.laps_total > 0 ? `/${u.laps_total}` : ""));
  if (u.fuel_laps != null) parts.push(`FUEL ${u.fuel_laps.toFixed(1)} laps`);
  if (u.tyre != null) parts.push(`TYRES ${Math.round(u.tyre * 100)}%`);
  if (u.cmp) parts.push(u.cmp);
  if (u.ghost_name && u.ghost_gap != null) parts.push(`VS ${u.ghost_name.toUpperCase().slice(0, 12)} ${u.ghost_gap >= 0 ? "+" : ""}${u.ghost_gap.toFixed(2)}`);
  document.getElementById("info").innerHTML = parts.map(p => `<b>${p}</b>`).join("");
  document.getElementById("msg").textContent = u.msg || "";
  document.getElementById("track").textContent = u.track ? `${u.track}  ·  ${u.car || ""}` : "waiting for RaceRoom";
  document.getElementById("voice").textContent = S.voice || "";
  document.getElementById("dot").className = "dot" + (u.status === "driving" ? " on" : "");
}

async function poll() {
  try {
    const r = await fetch("/state", {cache: "no-store"});
    S = await r.json();
    layout(S.ingame);
    document.getElementById("wait").textContent = "";
    if (S.ref_key !== refKey) {
      refKey = S.ref_key;
      ref = refKey ? await (await fetch("/ref", {cache: "no-store"})).json() : null;
    }
    info(); draw();
  } catch (e) {
    document.getElementById("wait").textContent = "Race Engineer isn't running";
  }
  setTimeout(poll, 66);
}
draw(); poll();
</script></body></html>
"""


class WebOverlay:
    def __init__(self, engineer, port=8070, log=print):
        self.e = engineer
        self.port = port
        self.log = log
        self.server = None
        self.api = None              # the app window's backend (app_api.AppAPI), if used

    def _state(self):
        e = self.e
        try:
            tr = list(e.trace)
        except RuntimeError:
            tr = []
        if tr:
            now = tr[-1][0]
            tr = [r for r in tr if now - r[0] <= 8.2][::2]
        trace = [[round(r[0], 3), round(r[1], 3), round(r[2], 3), round(r[3], 2),
                  None if r[4] is None else round(r[4], 3), None if r[5] is None else round(r[5], 3),
                  round(r[6], 3)] for r in tr]
        try:
            mp = list(e.map_points)[::2]
        except RuntimeError:
            mp = []
        keys = ("msg", "status", "track", "car", "speed", "gear", "delta", "corner", "corner_label", "ref_min",
                "fuel_laps", "tyre", "lap", "laps_total", "cmp", "coaching", "muted",
                "ghost_name", "ghost_gap", "ghost_xy")
        ui = {k: e.ui.get(k) for k in keys}
        p = e.profile
        ref_key = f"{p.path}|{p.ref_time}" if (p and p.ref_time) else None
        try:
            voice = f"{e.voice.preset_name()} · {e.chatter}"
        except Exception:
            voice = ""
        c = self.e.cfg
        ingame = {"visible": bool(c.get("ingame_visible", True)), "pos": c.get("ingame_pos", "bottom-left"),
                  "scale": float(c.get("ingame_scale", 1.0))}
        return {"ingame": ingame, "ui": ui, "trace": trace, "map": [[round(x, 1), round(z, 1), c] for _, x, z, c in mp],
                "ref_key": ref_key, "voice": voice}

    def _ref(self):
        r = self.e.ref_map()
        if not r:
            return None
        return {"x": [round(v, 1) for v in r[0][::2]], "z": [round(v, 1) for v in r[1][::2]]}

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body, ctype):
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _api(self, method):
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(min(n, 8_000_000)) if n else b""
                code, ctype, data = outer.api.handle(method, u.path, parse_qs(u.query), body, self.headers)
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()                 # (no CORS header: only the app page itself may call this)
                self.wfile.write(data)

            def do_POST(self):
                try:
                    if outer.api and urlparse(self.path).path.startswith("/api/"):
                        self._api("POST")
                    else:
                        self.send_response(404)
                        self.end_headers()
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                path = urlparse(self.path).path
                try:
                    if outer.api and (path.startswith("/api/") or path.startswith("/app")):
                        self._api("GET")
                    elif path == "/state":
                        self._send(json.dumps(outer._state()), "application/json")
                    elif path == "/ref":
                        self._send(json.dumps(outer._ref()), "application/json")
                    else:
                        self._send(PAGE, "text/html; charset=utf-8")
                except (BrokenPipeError, ConnectionResetError):
                    pass

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError as ex:
            self.log(f"[web overlay] port {self.port} is busy ({ex}); web overlay off")
            return False
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.log(f"[web overlay] http://localhost:{self.port}/   (OBS / in-game: add ?clear=1)")
        return True

    def url(self, clear=False):
        return f"http://localhost:{self.port}/" + ("?clear=1" if clear else "")

    def stop(self):
        if self.server:
            self.server.shutdown()
