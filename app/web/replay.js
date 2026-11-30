/* Ghost replay: two laps driving round a drawn track, seen from above (TV cam / helicopter / map). */
"use strict";

function cleanT(t) {
  t = t.map(x => (typeof x === "number" ? x : 0));
  const n = t.length;
  for (let k = 0; k < Math.min(n - 1, 40); k++) {
    if (t[k] > t[Math.min(n - 1, k + 20)] + 1) t[k] = 0; else break;
  }
  let last = 0;
  return t.map(x => (last = Math.max(last, x)));
}

class GhostLap {
  constructor(tr) {
    this.name = tr.name; this.bin = tr.bin || 4; this.v = tr.v; this.thr = tr.thr || []; this.brk = tr.brk || [];
    this.t = cleanT(tr.t); this.n = this.t.length;
    this.x = tr.x && tr.x.length === this.n ? tr.x : null;
    this.z = tr.z && tr.z.length === this.n ? tr.z : null;
    this.lapTime = tr.lap_time || this.t[this.n - 1];
  }
  idxAt(T) {
    const t = this.t, n = this.n;
    if (T <= 0) return 0;
    if (T >= t[n - 1]) return n - 1;
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (t[m] <= T) lo = m; else hi = m; }
    const a = t[lo], b = t[hi];
    return lo + (b > a ? (T - a) / (b - a) : 0);
  }
  timeAtDist(d) {
    const i = d / this.bin;
    if (i <= 0) return this.t[0];
    if (i >= this.n - 1) return this.t[this.n - 1];
    const j = Math.floor(i), f = i - j;
    return this.t[j] + (this.t[j + 1] - this.t[j]) * f;
  }
  val(arr, fi) {
    if (!arr || !arr.length) return 0;
    const j = Math.max(0, Math.min(arr.length - 1, Math.floor(fi))), k = Math.min(arr.length - 1, j + 1), f = fi - Math.floor(fi);
    return arr[j] + (arr[k] - arr[j]) * f;
  }
}

function gapAt(A, B, T) {
  const da = A.idxAt(T) * A.bin, db = B.idxAt(T) * B.bin;
  if (da >= db) return [A, da < B.n * B.bin ? Math.max(0, B.timeAtDist(da) - T) : 0];
  return [B, db < A.n * A.bin ? Math.max(0, A.timeAtDist(db) - T) : 0];
}

function heading(xs, zs, fi, span = 3) {
  const n = xs.length, i = Math.floor(fi);
  const a = Math.max(0, i - span), b = Math.min(n - 1, i + span);
  const hx = xs[b] - xs[a], hz = zs[b] - zs[a], l = Math.hypot(hx, hz);
  return l > 1e-6 ? [hx / l, hz / l] : [0, 1];
}
function lerp(arr, fi) {
  const n = arr.length, i = Math.max(0, Math.min(n - 1, Math.floor(fi))), k = Math.min(n - 1, i + 1);
  return arr[i] + (arr[k] - arr[i]) * (fi - Math.floor(fi));
}

const COL = { grass: "#0c150f", road: "#2a3037", edge: "#c9d1d9", kerbR: "#c8102e", kerbW: "#e8edf2" };
const ROAD_HALF = 6.5, CAR_L = 4.6, CAR_W = 1.9;

function drawReplay(ctx, w, h, st) {
  const { A, B, T } = st;
  const [bx, bz, bbin] = st.base || [];
  ctx.fillStyle = COL.grass; ctx.fillRect(0, 0, w, h);
  if (!bx || bx.length < 20) {
    ctx.fillStyle = "#8c96a4"; ctx.font = "14px Inter, Segoe UI"; ctx.textAlign = "center";
    ctx.fillText("These laps have no track positions.", w / 2, h / 2); return;
  }
  const nb = bx.length;
  const pos = (g, fi) => {
    if (g.x && g.z) return [lerp(g.x, fi), lerp(g.z, fi), heading(g.x, g.z, fi)];
    const bi = Math.max(0, Math.min(nb - 1.001, fi * g.bin / bbin));
    return [lerp(bx, bi), lerp(bz, bi), heading(bx, bz, bi)];
  };
  const ia = A.idxAt(T), ib = B.idxAt(T);
  const [xa, za, ha] = pos(A, ia), [xb, zb, hb] = pos(B, ib);

  if (st.mode === "map") return drawMap(ctx, w, h, st, bx, bz, bbin, [xa, za], [xb, zb]);

  const fA = st.follow !== "B";
  const g = fA ? A : B, fi = fA ? ia : ib;
  const [fx, fz] = fA ? [xa, za] : [xb, zb];
  let [hx, hz] = g.x && g.z ? heading(g.x, g.z, fi, 6) : (fA ? ha : hb);
  if (st.mode !== "tv") { hx = 0; hz = 1; }
  const viewM = 130 / Math.max(0.15, st.zoom || 1);
  const s = h / viewM, ox = w / 2, oy = h * 0.62;
  const P = (x, z) => {
    const dx = x - fx, dz = z - fz;
    const f = dx * hx + dz * hz, r = dx * hz - dz * hx;
    return [ox + r * s, oy - f * s];
  };
  // road around the camera
  const ci = (fA ? ia * A.bin : ib * B.bin) / bbin;
  const reach = Math.floor(viewM * 1.3 / bbin);
  const L = [], R = [];
  for (let k = Math.floor(ci) - reach; k <= Math.floor(ci) + reach; k++) {
    const i = ((k % nb) + nb) % nb;
    const [qx, qz] = heading(bx, bz, i, 2);
    const nx = -qz, nz = qx;
    L.push(P(bx[i] + nx * ROAD_HALF, bz[i] + nz * ROAD_HALF));
    R.push(P(bx[i] - nx * ROAD_HALF, bz[i] - nz * ROAD_HALF));
  }
  ctx.fillStyle = COL.road; ctx.strokeStyle = COL.road; ctx.lineWidth = 1;
  for (let k = 0; k + 1 < L.length; k++) {
    ctx.beginPath(); ctx.moveTo(...L[k]); ctx.lineTo(...L[k + 1]); ctx.lineTo(...R[k + 1]); ctx.lineTo(...R[k]); ctx.closePath();
    ctx.fill(); ctx.stroke();
  }
  ctx.strokeStyle = COL.edge; ctx.lineWidth = Math.max(1.5, 0.35 * s); ctx.lineJoin = "round";
  for (const E of [L, R]) { ctx.beginPath(); E.forEach((p, k) => k ? ctx.lineTo(...p) : ctx.moveTo(...p)); ctx.stroke(); }
  // kerbs on the inside around each apex + labels
  for (const cn of st.corners || []) {
    const apex = cn.apex * 2 / bbin;
    const dd = ((apex - ci) % nb + nb * 1.5) % nb - nb / 2;
    if (Math.abs(dd) > reach) continue;
    const a0 = Math.floor(apex) - Math.floor(25 / bbin), a2 = Math.floor(apex) + Math.floor(25 / bbin);
    const I = i => ((i % nb) + nb) % nb;
    const p0 = [bx[I(a0)], bz[I(a0)]], p1 = [bx[I(apex)], bz[I(apex)]], p2 = [bx[I(a2)], bz[I(a2)]];
    const turn = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0]);
    const side = turn > 0 ? 1 : -1;
    const stripe = Math.max(1, Math.floor(2 / bbin));
    for (let j = a0; j < a2; j++) {
      const i0 = I(j), i1 = I(j + 1);
      const [qx, qz] = heading(bx, bz, i0, 2);
      const nx = -qz * side, nz = qx * side, o1 = ROAD_HALF, o2 = ROAD_HALF + 1.2;
      ctx.fillStyle = Math.floor(j / stripe) % 2 ? COL.kerbR : COL.kerbW;
      ctx.beginPath(); ctx.moveTo(...P(bx[i0] + nx * o1, bz[i0] + nz * o1)); ctx.lineTo(...P(bx[i1] + nx * o1, bz[i1] + nz * o1));
      ctx.lineTo(...P(bx[i1] + nx * o2, bz[i1] + nz * o2)); ctx.lineTo(...P(bx[i0] + nx * o2, bz[i0] + nz * o2)); ctx.fill();
    }
    const [qx, qz] = heading(bx, bz, I(apex));
    const [lx, ly] = P(p1[0] - qz * side * (ROAD_HALF + 10), p1[1] + qx * side * (ROAD_HALF + 10));
    if (lx > -60 && lx < w + 60 && ly > -60 && ly < h + 60) {
      ctx.font = "700 13px 'Barlow SC', Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      const label = st.label(cn.id); const tw = ctx.measureText(label).width + 12;
      ctx.fillStyle = "rgba(5,8,11,.75)"; roundRect(ctx, lx - tw / 2, ly - 10, tw, 20, 5); ctx.fill();
      ctx.fillStyle = "#cfd6de"; ctx.fillText(label, lx, ly + 1);
    }
  }
  // start / finish
  { const [qx, qz] = heading(bx, bz, 0); const p = P(bx[0] - qz * ROAD_HALF, bz[0] + qx * ROAD_HALF), q = P(bx[0] + qz * ROAD_HALF, bz[0] - qx * ROAD_HALF);
    ctx.save(); ctx.setLineDash([5, 5]); ctx.strokeStyle = "#fff"; ctx.lineWidth = Math.max(2, s); ctx.beginPath(); ctx.moveTo(...p); ctx.lineTo(...q); ctx.stroke(); ctx.restore(); }
  // racing lines + braking points
  const line = (g, col, gi) => {
    if (!(g.x && g.z)) return;
    const span = Math.floor(viewM * 1.3 / g.bin), i0 = Math.max(0, Math.floor(gi) - span), i1 = Math.min(g.n - 1, Math.floor(gi) + span);
    ctx.strokeStyle = col; ctx.lineWidth = Math.max(2, 0.6 * s); ctx.lineCap = "round"; ctx.globalAlpha = .9;
    ctx.beginPath(); for (let i = i0; i <= i1; i++) { const p = P(g.x[i], g.z[i]); i === i0 ? ctx.moveTo(...p) : ctx.lineTo(...p); } ctx.stroke();
    ctx.globalAlpha = 1; ctx.lineWidth = 2;
    for (let i = Math.max(1, i0); i < i1; i++) {
      if (g.brk[i] > 0.15 && g.brk[i - 1] <= 0.15) { const [x, y] = P(g.x[i], g.z[i]); const r = Math.max(4, 0.9 * s);
        ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.stroke(); }
    }
  };
  line(B, st.colB, ib); line(A, st.colA, ia);
  // cars
  const car = (x, z, hd, col, nm, g, fi, left) => {
    const grow = Math.max(1, 22 / (CAR_L * s)), Lc = CAR_L * grow, Wc = CAR_W * grow;
    const [qx, qz] = hd, rx = qz, rz = -qx;
    const pts = [[0.5, -0.35], [0.42, -0.5], [-0.5, -0.5], [-0.5, 0.5], [0.42, 0.5], [0.5, 0.35]]
      .map(([fl, rl]) => P(x + qx * fl * Lc + rx * rl * Wc, z + qz * fl * Lc + rz * rl * Wc));
    ctx.fillStyle = col; ctx.strokeStyle = "#000"; ctx.lineWidth = 1.5;
    ctx.beginPath(); pts.forEach((p, k) => k ? ctx.lineTo(...p) : ctx.moveTo(...p)); ctx.closePath(); ctx.fill(); ctx.stroke();
    if (g.val(g.brk, fi) > 0.15) { const [bxp, byp] = P(x - qx * Lc * 0.45, z - qz * Lc * 0.45);
      ctx.fillStyle = "#ff2a2a"; ctx.shadowColor = "#ff2a2a"; ctx.shadowBlur = 10; ctx.beginPath(); ctx.arc(bxp, byp, 3.5, 0, 7); ctx.fill(); ctx.shadowBlur = 0; }
    const [px, py] = P(x, z);
    ctx.font = "700 13px 'Barlow SC', Segoe UI"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    const tw = ctx.measureText(nm).width + 12, lx = left ? px - 14 - tw : px + 14;
    ctx.fillStyle = "rgba(5,8,11,.82)"; roundRect(ctx, lx, py - 10, tw, 20, 5); ctx.fill();
    ctx.fillStyle = col; ctx.fillText(nm, lx + 6, py + 1);
  };
  car(xb, zb, hb, st.colB, st.names[1], B, ib, true);
  car(xa, za, ha, st.colA, st.names[0], A, ia, false);
  miniMap(ctx, w, h, bx, bz, [[xb, zb, st.colB], [xa, za, st.colA]]);
  inputs(ctx, w, h, st, ia, ib);
}

function drawMap(ctx, w, h, st, bx, bz, bbin, pa, pb) {
  const pad = 50;
  let minx = Infinity, maxx = -Infinity, minz = Infinity, maxz = -Infinity;
  for (let i = 0; i < bx.length; i++) { minx = Math.min(minx, bx[i]); maxx = Math.max(maxx, bx[i]); minz = Math.min(minz, bz[i]); maxz = Math.max(maxz, bz[i]); }
  const s = Math.min((w - 2 * pad) / Math.max(1e-6, maxx - minx), (h - 2 * pad - 110) / Math.max(1e-6, maxz - minz));
  const ox = (w - (maxx - minx) * s) / 2, oy = 60 + (h - 110 - (maxz - minz) * s) / 2;
  const P = (x, z) => [ox + (x - minx) * s, oy + (maxz - z) * s];
  ctx.fillStyle = "#0b0f14"; ctx.fillRect(0, 0, w, h);
  ctx.lineCap = "round"; ctx.lineJoin = "round";
  ctx.strokeStyle = "#232b35"; ctx.lineWidth = 14; ctx.beginPath();
  for (let i = 0; i < bx.length; i++) { const p = P(bx[i], bz[i]); i ? ctx.lineTo(...p) : ctx.moveTo(...p); } ctx.closePath(); ctx.stroke();
  for (const f of st.findings || []) {
    if (Math.abs(f.total) < 0.03) continue;
    const cn = (st.corners || []).find(c => c.id === f.cid); if (!cn) continue;
    ctx.strokeStyle = f.total > 0 ? "#f05252" : "#22c55e"; ctx.lineWidth = Math.abs(f.total) < 0.1 ? 5 : 8; ctx.beginPath();
    for (let d = cn.s0 * 2; d <= cn.s1 * 2; d += bbin) { const i = Math.min(bx.length - 1, d / bbin); const p = P(lerp(bx, i), lerp(bz, i)); d === cn.s0 * 2 ? ctx.moveTo(...p) : ctx.lineTo(...p); }
    ctx.stroke();
  }
  ctx.font = "600 12px 'Barlow SC', Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = "#8c96a4";
  for (const cn of st.corners || []) { const i = Math.min(bx.length - 1, cn.apex * 2 / bbin); const [x, y] = P(lerp(bx, i), lerp(bz, i)); ctx.fillText(st.label(cn.id), x, y - 17); }
  for (const [p, col, nm] of [[pb, st.colB, st.names[1]], [pa, st.colA, st.names[0]]]) {
    const [x, y] = P(...p); ctx.fillStyle = col; ctx.strokeStyle = "#0b0f14"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.arc(x, y, 8, 0, 7); ctx.fill(); ctx.stroke();
    ctx.font = "700 13px 'Barlow SC', Segoe UI"; ctx.textAlign = "left"; ctx.fillText(nm, x + 13, y);
  }
  ctx.font = "12px Inter, Segoe UI"; ctx.textAlign = "right"; ctx.fillStyle = "#8c96a4";
  ctx.fillText("Red = lap A loses time   \u00b7   Green = lap A gains", w - 16, 70);
  inputs(ctx, w, h, st, st.A.idxAt(st.T), st.B.idxAt(st.T));
}

function miniMap(ctx, w, h, bx, bz, dots) {
  const mw = Math.min(170, w * 0.2), mx0 = w - mw - 16, my0 = h - mw - 76;
  let minx = Infinity, maxx = -Infinity, minz = Infinity, maxz = -Infinity;
  for (let i = 0; i < bx.length; i++) { minx = Math.min(minx, bx[i]); maxx = Math.max(maxx, bx[i]); minz = Math.min(minz, bz[i]); maxz = Math.max(maxz, bz[i]); }
  const ms = (mw - 16) / Math.max(1e-6, Math.max(maxx - minx, maxz - minz));
  const M = (x, z) => [mx0 + 8 + (x - minx) * ms + (mw - 16 - (maxx - minx) * ms) / 2, my0 + 8 + (maxz - z) * ms + (mw - 16 - (maxz - minz) * ms) / 2];
  ctx.fillStyle = "rgba(5,8,11,.78)"; roundRect(ctx, mx0, my0, mw, mw, 10); ctx.fill();
  ctx.strokeStyle = "#3a434d"; ctx.lineWidth = 3; ctx.beginPath();
  const st = Math.max(1, Math.floor(bx.length / 300));
  for (let i = 0; i < bx.length; i += st) { const p = M(bx[i], bz[i]); i ? ctx.lineTo(...p) : ctx.moveTo(...p); } ctx.closePath(); ctx.stroke();
  for (const [x, z, col] of dots) { const [u, v] = M(x, z); ctx.fillStyle = col; ctx.beginPath(); ctx.arc(u, v, 4.5, 0, 7); ctx.fill(); }
}

function inputs(ctx, w, h, st, ia, ib) {
  const box = (x, y, g, fi, col, nm) => {
    ctx.fillStyle = "rgba(5,8,11,.82)"; roundRect(ctx, x, y, 210, 46, 8); ctx.fill();
    ctx.font = "700 13px 'Barlow SC', Segoe UI"; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillStyle = col;
    ctx.fillText(nm.slice(0, 16), x + 10, y + 13);
    ctx.textAlign = "right"; ctx.fillStyle = "#e8edf3"; ctx.fillText(`${Math.round(g.val(g.v, fi))} km/h`, x + 200, y + 13);
    const thr = Math.max(0, Math.min(1, g.val(g.thr, fi))), brk = Math.max(0, Math.min(1, g.val(g.brk, fi)));
    ctx.fillStyle = "#1a212b"; ctx.fillRect(x + 10, y + 26, 190, 5); ctx.fillRect(x + 10, y + 35, 190, 5);
    ctx.fillStyle = "#22c55e"; ctx.fillRect(x + 10, y + 26, 190 * thr, 5);
    ctx.fillStyle = "#f05252"; ctx.fillRect(x + 10, y + 35, 190 * brk, 5);
  };
  box(14, h - 112, st.A, ia, st.colA, st.names[0]);
  box(14, h - 60, st.B, ib, st.colB, st.names[1]);
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}
