"""
TV-style ghost replay: a camera that follows the cars around a drawn track, so you
can see both racing lines, where each car brakes, and how the gap grows - like the
replay in the game, seen from above.

Camera modes:
  "tv"    chase camera: rotates with the car, driving direction is always up
  "heli"  helicopter: follows the car, map stays north-up
Draws on a tkinter Canvas; everything is redrawn every frame (tag "cam").
"""
import math

GRASS = "#0f1a12"
ROAD = "#2b3138"
EDGE = "#c9d1d9"
KERB_R, KERB_W = "#c8102e", "#e8edf2"
ROAD_HALF = 6.5            # metres (RaceRoom doesn't tell us the real width)
CAR_L, CAR_W = 4.6, 1.9


def _heading(xs, zs, fi, span=3):
    n = len(xs)
    i = int(fi)
    a, b = max(0, i - span), min(n - 1, i + span)
    hx, hz = xs[b] - xs[a], zs[b] - zs[a]
    l = math.hypot(hx, hz)
    return (hx / l, hz / l) if l > 1e-6 else (0.0, 1.0)


def _lerp(arr, fi):
    n = len(arr)
    i = max(0, min(n - 1, int(fi)))
    k = min(n - 1, i + 1)
    f = fi - int(fi)
    return arr[i] + (arr[k] - arr[i]) * f


class Camera:
    def __init__(self, w, h, cx, cz, hx, hz, scale, rotate):
        self.w, self.h = w, h
        self.cx, self.cz = cx, cz
        self.hx, self.hz = (hx, hz) if rotate else (0.0, 1.0)
        self.s = scale
        self.ox, self.oy = w / 2, h * 0.6         # car a bit below the middle: more road ahead

    def P(self, x, z):
        dx, dz = x - self.cx, z - self.cz
        f = dx * self.hx + dz * self.hz             # along the driving direction
        r = dx * self.hz - dz * self.hx             # to the right
        return self.ox + r * self.s, self.oy - f * self.s


def car_poly(cam, x, z, hx, hz, length=CAR_L, width=CAR_W):
    grow = max(1.0, 20.0 / max(1e-6, length * cam.s))   # never smaller than ~20 px, so you can see it
    length, width = length * grow, width * grow
    rx, rz = hz, -hx
    pts = []
    for fl, rl in ((0.5, -0.35), (0.42, -0.5), (-0.5, -0.5), (-0.5, 0.5), (0.42, 0.5), (0.5, 0.35)):
        px = x + hx * fl * length + rx * rl * width
        pz = z + hz * fl * length + rz * rl * width
        pts += cam.P(px, pz)
    return pts


def draw(c, w, h, st):
    """st: dict with A, B (ghost.Ghost), T, base (xs, zs, bin), corners (2 m bins), label(cid),
    names (me, other), mode, zoom, follow ('A' or 'B')."""
    c.delete("cam")
    A, B, T = st["A"], st["B"], st["T"]
    bx, bz, bbin = st["base"]
    c.create_rectangle(0, 0, w, h, fill=GRASS, width=0, tags="cam")
    if not bx or len(bx) < 20:
        c.create_text(w / 2, h / 2, text="No track positions in these laps.", fill=EDGE, tags="cam")
        return
    nb = len(bx)

    def pos(g, fi):
        """position + heading of a car: its own line if the lap has positions, else the base line"""
        if g.x and g.z:
            return _lerp(g.x, fi), _lerp(g.z, fi), _heading(g.x, g.z, fi)
        bi = max(0.0, min(nb - 1.001, fi * g.bin / bbin))
        return _lerp(bx, bi), _lerp(bz, bi), _heading(bx, bz, bi)

    ia, ib = A.idx_at_time(T), B.idx_at_time(T)
    xa, za, ha = pos(A, ia)
    xb, zb, hb = pos(B, ib)
    fx, fz, fh = (xa, za, ha) if st.get("follow", "A") == "A" else (xb, zb, hb)
    # smooth the camera direction a little so it doesn't twitch
    fi = (ia if st.get("follow", "A") == "A" else ib)
    g = A if st.get("follow", "A") == "A" else B
    hx, hz = _heading(g.x, g.z, fi, span=6) if (g.x and g.z) else fh
    view_m = 130.0 / max(0.15, st.get("zoom", 1.0))
    s = h / view_m
    cam = Camera(w, h, fx, fz, hx, hz, s, st.get("mode", "tv") == "tv")

    # ---- track: the stretch of road around the camera
    ci = (ia * A.bin if st.get("follow", "A") == "A" else ib * B.bin) / bbin
    reach = int((view_m * 1.3) / bbin)
    lo, hi = int(ci) - reach, int(ci) + reach
    idx = [i % nb for i in range(lo, hi + 1)] if st.get("closed", True) else \
        [i for i in range(max(0, lo), min(nb, hi + 1))]
    left, right, centre = [], [], []
    normals = []
    for i in idx:
        hx_, hz_ = _heading(bx, bz, i, span=2)
        nx, nz = -hz_, hx_                           # to the left
        normals.append((nx, nz))
        left.append((bx[i] + nx * ROAD_HALF, bz[i] + nz * ROAD_HALF))
        right.append((bx[i] - nx * ROAD_HALF, bz[i] - nz * ROAD_HALF))
        centre.append((bx[i], bz[i]))
    if len(idx) >= 2:
        # draw the road as small quads (a single polygon can fold over itself in hairpins)
        step = 2
        for k in range(0, len(idx) - step, step):
            q = [*cam.P(*left[k]), *cam.P(*left[k + step]), *cam.P(*right[k + step]), *cam.P(*right[k])]
            c.create_polygon(*q, fill=ROAD, outline=ROAD, tags="cam")
        lw = max(2, int(0.35 * s))
        for edge in (left, right):
            pts = []
            for p in edge[::2]:
                pts += cam.P(*p)
            if len(pts) >= 4:
                c.create_line(*pts, fill=EDGE, width=lw, tags="cam")
    # kerbs on the inside of every corner around the apex
    for cn in st.get("corners", []):
        apex = cn["apex"] * 2.0 / bbin
        if abs(((apex - ci) + nb / 2) % nb - nb / 2) > reach:
            continue
        a0, a2 = int(apex) - int(25 / bbin), int(apex) + int(25 / bbin)
        p0 = (bx[a0 % nb], bz[a0 % nb])
        p1 = (bx[int(apex) % nb], bz[int(apex) % nb])
        p2 = (bx[a2 % nb], bz[a2 % nb])
        turn = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
        side = 1 if turn > 0 else -1                 # +1: corner goes left -> kerb on the left
        for j in range(a0, a2):
            i0, i1 = j % nb, (j + 1) % nb
            hx_, hz_ = _heading(bx, bz, i0, span=2)
            nx, nz = -hz_ * side, hx_ * side
            o1, o2 = ROAD_HALF, ROAD_HALF + 1.2
            q = [*cam.P(bx[i0] + nx * o1, bz[i0] + nz * o1), *cam.P(bx[i1] + nx * o1, bz[i1] + nz * o1),
                 *cam.P(bx[i1] + nx * o2, bz[i1] + nz * o2), *cam.P(bx[i0] + nx * o2, bz[i0] + nz * o2)]
            c.create_polygon(*q, fill=KERB_R if (j // max(1, int(2 / bbin))) % 2 else KERB_W, outline="", tags="cam")
        lx, lz = p1[0] + (-(_heading(bx, bz, int(apex) % nb)[1]) * side) * (ROAD_HALF + 9), \
            p1[1] + (_heading(bx, bz, int(apex) % nb)[0] * side) * (ROAD_HALF + 9)
        x, y = cam.P(lx, lz)
        if -50 < x < w + 50 and -50 < y < h + 50:
            c.create_text(x, y, text=st["label"](cn["id"]), fill="#9aa4ae", font=("Segoe UI", 9, "bold"), tags="cam")
    # start / finish line
    x0, y0 = cam.P(bx[0] + (-_heading(bx, bz, 0)[1]) * ROAD_HALF, bz[0] + _heading(bx, bz, 0)[0] * ROAD_HALF)
    x1, y1 = cam.P(bx[0] - (-_heading(bx, bz, 0)[1]) * ROAD_HALF, bz[0] - _heading(bx, bz, 0)[0] * ROAD_HALF)
    c.create_line(x0, y0, x1, y1, fill="#ffffff", width=max(2, int(1.0 * s)), dash=(4, 4), tags="cam")

    # ---- racing lines (only laps that recorded their position have their own line)
    def line(g, col, gi):
        if not (g.x and g.z):
            return
        span = int(view_m * 1.3 / g.bin)
        i0, i1 = max(0, int(gi) - span), min(g.n - 1, int(gi) + span)
        pts = []
        for i in range(i0, i1 + 1):
            pts += cam.P(g.x[i], g.z[i])
        if len(pts) >= 4:
            c.create_line(*pts, fill=col, width=max(2, int(0.6 * s)), capstyle="round", joinstyle="round", tags="cam")
        # braking points: where this driver starts braking for each corner in view
        for i in range(max(1, i0), i1):
            if g.brk[i] > 0.15 and g.brk[i - 1] <= 0.15:
                x, y = cam.P(g.x[i], g.z[i])
                r = max(3, 0.9 * s)
                c.create_oval(x - r, y - r, x + r, y + r, outline=col, width=2, tags="cam")
    me, other = st["names"]
    line(B, st.get("col_b", "#f5b301"), ib)
    line(A, st.get("col_a", "#22c55e"), ia)
    # ---- cars
    for g, x, z, hd, col, nm, fi in ((B, xb, zb, hb, st.get("col_b", "#f5b301"), other, ib),
                                     (A, xa, za, ha, st.get("col_a", "#22c55e"), me, ia)):
        braking = g.brk[min(g.n - 1, int(fi))] > 0.15
        c.create_polygon(*car_poly(cam, x, z, *hd), fill=col, outline="#000000", width=1, tags="cam")
        if braking:                                  # brake lights
            grow = max(1.0, 20.0 / max(1e-6, CAR_L * cam.s))
            bx_, by_ = cam.P(x - hd[0] * CAR_L * 0.45 * grow, z - hd[1] * CAR_L * 0.45 * grow)
            c.create_oval(bx_ - 3, by_ - 3, bx_ + 3, by_ + 3, fill="#ff2a2a", outline="", tags="cam")
        px, py = cam.P(x, z)
        c.create_text(px + 14, py - 12, text=nm, anchor="w", fill=col, font=("Segoe UI", 9, "bold"), tags="cam")

    # ---- mini map (whole track, both cars)
    mw = min(170, w * 0.22)
    mx0, my0 = w - mw - 12, h - mw - 12
    minx, maxx, minz, maxz = min(bx), max(bx), min(bz), max(bz)
    ms = mw / max(1e-6, max(maxx - minx, maxz - minz))
    M = lambda x, z: (mx0 + (x - minx) * ms + (mw - (maxx - minx) * ms) / 2,
                      my0 + (maxz - z) * ms + (mw - (maxz - minz) * ms) / 2)
    c.create_rectangle(mx0 - 6, my0 - 6, mx0 + mw + 6, my0 + mw + 6, fill="#0a0e13", outline="#1f2832", tags="cam")
    pts = []
    for i in range(0, nb, max(1, nb // 300)):
        pts += M(bx[i], bz[i])
    if len(pts) >= 4:
        c.create_line(*pts, fill="#3a434d", width=3, tags="cam")
    for x, z, col in ((xb, zb, st.get("col_b", "#f5b301")), (xa, za, st.get("col_a", "#22c55e"))):
        u, v = M(x, z)
        c.create_oval(u - 4, v - 4, u + 4, v + 4, fill=col, outline="", tags="cam")

    # ---- input bars (like the TV graphics): throttle + brake of both
    def bars(x, y, g, fi, col, nm):
        thr, brk = _lerp(g.thr, fi), _lerp(g.brk, fi)
        c.create_rectangle(x, y, x + 150, y + 38, fill="#0a0e13", outline="", tags="cam")
        c.create_text(x + 8, y + 10, text=f"{nm[:14]}", anchor="w", fill=col, font=("Segoe UI", 9, "bold"), tags="cam")
        c.create_text(x + 142, y + 10, text=f"{_lerp(g.v, fi):.0f} km/h", anchor="e", fill="#e8edf2",
                      font=("Consolas", 9), tags="cam")
        c.create_rectangle(x + 8, y + 21, x + 8 + 134 * max(0, min(1, thr)), y + 26, fill="#22c55e", width=0, tags="cam")
        c.create_rectangle(x + 8, y + 29, x + 8 + 134 * max(0, min(1, brk)), y + 34, fill="#ef4444", width=0, tags="cam")
    bars(12, h - 92, A, ia, st.get("col_a", "#22c55e"), me)
    bars(12, h - 50, B, ib, st.get("col_b", "#f5b301"), other)
