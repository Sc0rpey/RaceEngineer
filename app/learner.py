"""
The learning part.

For every track + layout + car it keeps a profile on disk:
  * your reference lap (your best valid lap) sampled every 2 metres
  * the corners, found automatically from where you slow down
  * statistics for every corner across every lap you drive
    (average time, consistency, your habits: braking point, minimum speed,
    throttle pick-up, coasting...)
  * which pieces of advice actually made you faster in which corner,
    so the engineer learns what kind of coaching works for you.
"""
import json
import math
import os
import re
import time

BIN = 2.0          # metres per sample in the stored lap profiles
DATA_VERSION = 1


def kmh(ms):
    return ms * 3.6


# ----------------------------------------------------------------------------
# Current lap recorder
# ----------------------------------------------------------------------------
class LapBuffer:
    CHANNELS = ("v", "thr", "brk", "steer", "t", "gear", "x", "z", "lat", "lon")

    def __init__(self, length_m):
        self.length = max(length_m, 100.0)
        self.n = int(self.length / BIN) + 1
        self.data = {c: [None] * self.n for c in self.CHANNELS}
        self.events = []          # (bin index, kind)
        self.max_idx = -1
        self.started_at_idx = None
        self.pit = False
        self.invalid = False
        self.invalid_reason = None   # why this lap won't count (first reason wins)
        self.invalid_idx = None      # where it happened (bin)
        self.invalid_info = None     # details for the radio + the app
        self.await_wrap = False      # lap counted just before the line: wait until we're over it
        self.learn_queue = []        # corner data waiting to be learned (see Engineer)
        self.fuel_start = None
        self.wear_start = None

    def invalidate(self, reason, idx=None):
        if not self.invalid or self.invalid_reason is None:
            self.invalid_reason = reason
            self.invalid_idx = idx
        self.invalid = True

    def add(self, tel):
        idx = int(tel.lap_dist / BIN)
        if idx < 0 or idx >= self.n:
            return -1
        if self.started_at_idx is None:
            self.started_at_idx = idx
        d = self.data
        d["v"][idx] = tel.speed
        d["thr"][idx] = tel.throttle
        d["brk"][idx] = tel.brake
        d["steer"][idx] = tel.steer
        d["t"][idx] = tel.lap_time_current
        d["gear"][idx] = tel.gear
        d["x"][idx] = tel.pos_x
        d["z"][idx] = tel.pos_z
        d["lat"][idx] = abs(tel.lat_acc)
        d["lon"][idx] = abs(tel.long_acc)
        if idx > self.max_idx:
            self.max_idx = idx
        return idx

    def coverage(self):
        """Share of the lap we have data for. Small gaps (< 20 m, e.g. a fast car or a
        stutter between two readings) are filled in smoothly, so they count as covered."""
        v = self.data["v"]
        covered, gap = 0, 0
        max_gap = int(20 / BIN)
        for x in v:
            if x is None:
                gap += 1
            else:
                covered += 1 + (gap if gap <= max_gap else 0)
                gap = 0
        return covered / self.n

    def value(self, ch, idx):
        """Latest known value at or before idx (for live use)."""
        arr = self.data[ch]
        for i in range(idx, max(-1, idx - 30), -1):
            if arr[i] is not None:
                return arr[i]
        return None

    def finalized_range(self, lo, hi):
        """Like finalized(), but only fills the part of the lap between bins lo..hi
        (much faster on long tracks - used for live corner coaching)."""
        lo, hi = max(0, lo), min(self.n - 1, hi)
        out = {}
        for c in self.CHANNELS:
            arr = [0.0] * self.n
            arr[lo:hi + 1] = fill_gaps(self.data[c][lo:hi + 1])
            out[c] = arr
        t = out["t"]
        for i in range(lo + 1, hi + 1):
            if t[i] < t[i - 1]:
                t[i] = t[i - 1]
        return out

    def finalized(self):
        """Gap-filled copy of the lap (lists of floats)."""
        out = {}
        for c in self.CHANNELS:
            out[c] = fill_gaps(self.data[c])
        # lap time must increase along the lap
        t = out["t"]
        for i in range(1, len(t)):
            if t[i] < t[i - 1]:
                t[i] = t[i - 1]
        return out


def fill_gaps(arr):
    n = len(arr)
    known = [i for i, v in enumerate(arr) if v is not None]
    if not known:
        return [0.0] * n
    out = list(arr)
    first, last = known[0], known[-1]
    for i in range(0, first):
        out[i] = arr[first]
    for i in range(last + 1, n):
        out[i] = arr[last]
    for a, b in zip(known, known[1:]):
        if b - a > 1:
            va, vb = arr[a], arr[b]
            for i in range(a + 1, b):
                f = (i - a) / (b - a)
                out[i] = va + (vb - va) * f
    return [float(x) for x in out]


# ----------------------------------------------------------------------------
# Corner detection and per-corner metrics
# ----------------------------------------------------------------------------
def smooth(arr, w=3):
    n = len(arr)
    out = [0.0] * n
    for i in range(n):
        lo, hi = max(0, i - w), min(n, i + w + 1)
        out[i] = sum(arr[lo:hi]) / (hi - lo)
    return out


CORNER_ALGO = 3


def label_for(names, cid, short=False):
    """"Turn 5" / "T5", or your own name like "Bus Stop"."""
    name = str((names or {}).get(str(cid), "")).strip()
    if not name:
        return f"T{cid}" if short else f"Turn {cid}"
    if name.isdigit() or (name[:-1].isdigit() and name[-1:].isalpha()):
        return f"T{name}" if short else f"Turn {name}"
    return name[:10] if short else name


def detect_corners(lap):
    """Finds every corner - braking corners AND flat-out ones - from the shape of
    the line the car drove (its curvature), in driving order from the start line."""
    x, z = lap.get("x"), lap.get("z")
    if not x or not z or (max(x) - min(x)) + (max(z) - min(z)) < 50:
        return _detect_by_speed(lap)
    n = len(x)
    xs, zs = smooth(x, 4), smooth(z, 4)
    k = 4
    th = [math.atan2(zs[min(n - 1, i + k)] - zs[max(0, i - k)], xs[min(n - 1, i + k)] - xs[max(0, i - k)])
          for i in range(n)]
    kap = [0.0] * n
    for i in range(1, n):
        d = th[i] - th[i - 1]
        d = (d + math.pi) % (2 * math.pi) - math.pi
        kap[i] = d / BIN
    kap = smooth(kap, 6)
    v, thr, brk = smooth(lap["v"], 3), lap["thr"], lap["brk"]

    turns = []
    # everywhere you have to turn the wheel is a corner: tight ones, flat-out kinks and
    # sweepers (>= ~10 degrees). Wobbling on a straight isn't (it turns back too soon).
    for K_ON, min_turn in ((1 / 650.0, 10), (1 / 900.0, 20)):
        turns = _find_turns(kap, n, K_ON, min_turn)
        if len(turns) >= 3 and max(t[1] - t[0] for t in turns) < n * 0.35:
            break
    if len(turns) < 3 or max(t[1] - t[0] for t in turns) >= n * 0.35:
        # unusual track (one endless bend, or only huge sweepers): use its own sharpest bits
        ak = sorted(abs(q) for q in kap)
        K_rel = ak[int(len(ak) * 0.8)]
        if K_rel > 1 / 4000.0:
            alt = _find_turns(kap, n, K_rel, 10)
            if len(alt) > len(turns):
                turns = alt

    corners = []
    for idx, (a0, a1, sgn) in enumerate(turns):
        prev_end = turns[idx - 1][1] if idx else 0
        next_start = turns[idx + 1][0] if idx + 1 < len(turns) else n - 1
        back = max(prev_end, a0 - int(450 / BIN))
        braked = max(brk[back:a1 + 1]) > 0.1
        near = max(prev_end, a0 - int(150 / BIN))
        lifted = min(thr[near:a1 + 1]) < 0.6
        lo, hi = max(0, a0 - 10), min(n - 1, a1 + 10)
        if braked or lifted:
            apex = min(range(lo, hi + 1), key=lambda j: v[j])
            s0 = max(range(min(back, apex), apex + 1), key=lambda j: v[j])
        else:
            apex = max(range(a0, a1 + 1), key=lambda j: abs(kap[j]))
            s0 = max(prev_end, a0 - int(50 / BIN))
        fwd = min(next_start, a1 + int(300 / BIN))
        if apex >= n - 5:                      # corner right on the line: can't measure it as one piece
            continue
        lo1 = max(apex + 3, a1)
        hi1 = min(n - 1, max(lo1 + 1, fwd))
        s1 = max(range(lo1, hi1 + 1), key=lambda j: v[j])
        if s1 <= s0 + 3 or not (s0 <= apex < s1):
            continue
        corners.append({"id": len(corners) + 1, "s0": s0, "apex": apex, "s1": s1,
                        "dir": "left" if sgn > 0 else "right",
                        "flat": not braked and not lifted,
                        "angle": round(math.degrees(abs(sum(kap[a0:a1 + 1]) * BIN)))})
    return corners


def _find_turns(kap, n, K_ON, min_turn_deg):
    segs = []                                   # [start, end, sign]
    i = 0
    while i < n:
        if abs(kap[i]) > K_ON:
            sgn = 1 if kap[i] > 0 else -1
            j = i
            while j + 1 < n and kap[j + 1] * sgn > K_ON * 0.6:
                j += 1
            segs.append([i, j, sgn])
            i = j + 1
        else:
            i += 1
    merged = []                                 # join same-direction pieces < 30 m apart
    for s in segs:
        if merged and s[2] == merged[-1][2] and s[0] - merged[-1][1] < int(30 / BIN):
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    turns = []
    for s0, s1, sgn in merged:
        dth = abs(sum(kap[s0:s1 + 1]) * BIN)
        peak = max(abs(q) for q in kap[s0:s1 + 1])
        if dth >= math.radians(min_turn_deg) and (peak >= K_ON * 1.23 or dth >= math.radians(35)):
            turns.append((s0, s1, sgn))
    return turns


def _detect_by_speed(lap):
    """Old method (no position data): places where speed has a clear local minimum."""
    v = smooth(lap["v"], 4)
    thr, brk = lap["thr"], lap["brk"]
    n = len(v)
    W = int(70 / BIN)
    apexes = []
    for i in range(W, n - W):
        if v[i] > v[i - 1] or v[i] > v[i + 1]:
            continue
        if v[i] != min(v[i - W:i + W + 1]):
            continue
        back = max(0, i - int(350 / BIN))
        vmax_before = max(v[back:i + 1])
        drop = vmax_before - v[i]
        braked = max(brk[back:i + 1]) > 0.1 or min(thr[back:i + 1]) < 0.6
        if drop >= 2.5 and braked:
            if apexes and i - apexes[-1] < int(60 / BIN):
                if v[i] < v[apexes[-1]]:
                    apexes[-1] = i
                continue
            apexes.append(i)
    corners = []
    for k, a in enumerate(apexes):
        prev_mid = 0 if k == 0 else (apexes[k - 1] + a) // 2
        next_mid = n - 1 if k == len(apexes) - 1 else (a + apexes[k + 1]) // 2
        lo = max(prev_mid, a - int(450 / BIN))
        hi = min(next_mid, a + int(350 / BIN))
        s0 = max(range(lo, a + 1), key=lambda j: v[j])
        s1 = max(range(a, hi + 1), key=lambda j: v[j])
        corners.append({"id": k + 1, "s0": s0, "apex": a, "s1": s1, "flat": False})
    return corners


def corner_metrics(lap, c, events=()):
    """Describes how one corner was driven. lap = dict of lists (bins)."""
    s0, s1 = c["s0"], c["s1"]
    if s1 <= s0 + 3:
        return None
    v, thr, brk, steer, t = lap["v"], lap["thr"], lap["brk"], lap["steer"], lap["t"]
    rng = range(s0, s1 + 1)
    apex = min(rng, key=lambda j: v[j])
    m = {
        "entry_speed": kmh(v[s0]),
        "min_speed": kmh(v[apex]),
        "exit_speed": kmh(v[s1]),
        "apex_m": apex * BIN,
        "time": t[s1] - t[s0],
    }
    bp = next((j for j in range(s0, apex + 1) if brk[j] > 0.10), None)
    m["brake_point_m"] = bp * BIN if bp is not None else None
    m["brake_peak"] = max(brk[s0:apex + 1]) if apex >= s0 else 0.0
    lift = next((j for j in range(s0, apex + 1) if thr[j] < 0.5), None)
    m["lift_point_m"] = lift * BIN if lift is not None else None
    on = next((j for j in range(apex, s1 + 1) if thr[j] > 0.3), None)
    m["throttle_on_m"] = on * BIN if on is not None else None
    full = next((j for j in range(apex, s1 + 1) if thr[j] > 0.95), None)
    m["full_throttle_m"] = full * BIN if full is not None else None
    m["coast_m"] = sum(BIN for j in rng if thr[j] < 0.05 and brk[j] < 0.05 and v[j] > 8)
    m["trail_m"] = sum(BIN for j in rng if brk[j] > 0.05 and abs(steer[j]) > 0.08)
    # throttle hesitation: lifting again before reaching full throttle
    lifts = 0
    if on is not None:
        end = full if full is not None else s1
        peak = thr[on]
        for j in range(on + 1, end + 1):
            peak = max(peak, thr[j])
            if peak - thr[j] > 0.3 and brk[j] < 0.05:
                lifts += 1
                peak = thr[j]
    m["throttle_lifts"] = lifts
    # turn-in: where the steering really starts (40% of this corner's peak steering)
    pk = max((abs(steer[j]) for j in rng), default=0.0)
    ti = next((j for j in range(s0, apex + 1) if abs(steer[j]) > max(0.04, 0.4 * pk)), None) if pk > 0.05 else None
    m["turn_in_m"] = ti * BIN if ti is not None else None
    rel = next((j for j in range(apex, s0 - 1, -1) if brk[j] > 0.05), None)
    m["brake_release_m"] = rel * BIN if rel is not None else None
    # where the car was at the corner's apex (compared with your best line in the engineer)
    ca = c.get("apex", apex)
    xs, zs = lap.get("x"), lap.get("z")
    m["apex_xz"] = (xs[ca], zs[ca]) if xs and zs and 0 <= ca < len(xs) and (xs[ca] or zs[ca]) else None
    lat = lap.get("lat")
    lon = lap.get("lon")
    if lat:
        m["apex_lat"] = max(lat[max(s0, apex - 10):min(s1, apex + 10) + 1])
    else:
        m["apex_lat"] = None
    hard = [lon[j] for j in range(s0, apex + 1) if brk[j] > 0.3] if lon else []
    m["decel_peak"] = max(hard) if hard else None
    m["lockups"] = sum(1 for (i, k) in events if s0 <= i <= s1 and k.startswith("lock"))
    m["front_lockups"] = sum(1 for (i, k) in events if s0 <= i <= s1 and k == "lock_front")
    m["wheelspin"] = sum(1 for (i, k) in events if s0 <= i <= s1 and k == "spin")
    m["offtrack"] = sum(1 for (i, k) in events if s0 <= i <= s1 and k == "off")
    return m


# ----------------------------------------------------------------------------
# Persistent profile per track/layout/car
# ----------------------------------------------------------------------------
def _slug(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:40] or "unknown"


class TrackProfile:
    def __init__(self, data_dir, track, layout, car_id, car_name, layout_len):
        self.path = os.path.join(
            data_dir, f"{_slug(track)}__{_slug(layout)}__car{car_id}.json")
        self.d = {
            "version": DATA_VERSION, "track": track, "layout": layout,
            "car_id": car_id, "car_name": car_name, "layout_len": layout_len,
            "laps_valid": 0, "laps_total": 0, "ref": None, "corners": [],
            "corner_stats": {}, "advice": {}, "lap_times": [],
            "style": {}, "updated": None,
        }
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if loaded.get("version") == DATA_VERSION:
                    self.d.update(loaded)
            except Exception as e:
                print(f"[profile] could not read {self.path}: {e}")
        self._ref_cache = None
        if self.d.get("ref") and self.d.get("corner_algo") != CORNER_ALGO:
            new = detect_corners(self.d["ref"])        # older version: find flat-out corners too
            if new:
                # keep the names you gave corners: move each to the new corner at the same spot
                old_c = {str(c["id"]): c for c in self.d.get("corners", [])}
                names = {}
                for cid, nm in (self.d.get("corner_names") or {}).items():
                    oc = old_c.get(str(cid))
                    if not oc:
                        continue
                    best = min(new, key=lambda c: abs(c["apex"] - oc["apex"]))
                    if abs(best["apex"] - oc["apex"]) * BIN < 80 and str(best["id"]) not in names:
                        names[str(best["id"])] = nm
                self.d["corners"] = new
                self.d["corner_stats"] = {}
                self.d["advice"] = {}
                self.d["corner_names"] = names
            self.d["corner_algo"] = CORNER_ALGO

    # --- reference lap -------------------------------------------------------
    @property
    def ref(self):
        if self._ref_cache is None and self.d["ref"]:
            self._ref_cache = self.d["ref"]
        return self._ref_cache

    @property
    def ref_time(self):
        r = self.d["ref"]
        return r["lap_time"] if r and not r.get("provisional") else None

    @property
    def ref_provisional(self):
        return bool(self.d["ref"] and self.d["ref"].get("provisional"))

    @property
    def corners(self):
        return self.d["corners"]

    def set_reference(self, lap, lap_time, provisional=False):
        """provisional: an invalid lap used only to map the corners until the first clean lap."""
        r = {c: [round(x, 3) for x in lap[c]] for c in LapBuffer.CHANNELS}
        r["lap_time"] = lap_time
        if provisional:
            r["provisional"] = True
        r["date"] = time.strftime("%Y-%m-%d %H:%M")
        self.d["ref"] = r
        self._ref_cache = r
        # Corners are re-detected while the profile is young, then frozen so
        # "Turn 5" always means the same corner for you.
        if not self.d["corners"] or self.d["laps_valid"] < 5:
            new = detect_corners(r)
            if new:
                old = self.d["corners"]
                same = len(old) == len(new) and all(abs(a["apex"] - b["apex"]) < 15 for a, b in zip(old, new))
                if not same:
                    self.d["corner_stats"] = {}
                    self.d["advice"] = {}
                    self.d["corner_names"] = {}
                self.d["corners"] = new
                self.d["corner_algo"] = CORNER_ALGO

    def ref_ref_metrics(self, c):
        if not self.ref:
            return None
        return corner_metrics(self.ref, c)

    # --- corner names (your own numbering, e.g. "5" or "Bus Stop") ------------
    def corner_label(self, cid, short=False):
        return label_for(self.d.get("corner_names"), cid, short)

    def set_corner_name(self, cid, name):
        self.d.setdefault("corner_names", {})[str(cid)] = name.strip()

    # --- learning -------------------------------------------------------------
    def corner_stat(self, cid):
        return self.d["corner_stats"].setdefault(str(cid), {
            "n": 0, "time_mean": 0.0, "time_m2": 0.0, "best": None,
            "best_metrics": None, "loss_ema": None, "metrics": {}})

    # --- grip model: how much grip / braking this car has, learned from you ---
    def learn_grip(self, m):
        g = self.d.setdefault("grip", {"lat": {}, "decel": None})
        if m.get("apex_lat"):
            b = str(int(m["min_speed"] // 20))
            cap = g["lat"].get(b)
            obs = m["apex_lat"]
            g["lat"][b] = obs if cap is None else (cap + 0.5 * (obs - cap) if obs > cap else cap * 0.9995)
        if m.get("decel_peak"):
            cap = g["decel"]
            obs = m["decel_peak"]
            g["decel"] = obs if cap is None else (cap + 0.5 * (obs - cap) if obs > cap else cap * 0.9995)

    def grip_cap(self, min_speed):
        g = self.d.get("grip")
        if not g:
            return None
        b = int(min_speed // 20)
        vals = [g["lat"].get(str(k)) for k in (b - 1, b, b + 1)]
        vals = [v for v in vals if v]
        return max(vals) if vals else None

    def decel_cap(self):
        g = self.d.get("grip")
        return g["decel"] if g else None

    def learn_corner(self, cid, m, loss):
        st = self.corner_stat(cid)
        st["n"] += 1
        n = st["n"]
        # Welford running mean / variance of corner time
        delta = m["time"] - st["time_mean"]
        st["time_mean"] += delta / n
        st["time_m2"] += delta * (m["time"] - st["time_mean"])
        if st["best"] is None or m["time"] < st["best"]:
            st["best"] = m["time"]
            st["best_metrics"] = dict(m)
        a = 0.25 if n > 3 else 1.0 / n
        if loss is not None:
            st["loss_ema"] = loss if st["loss_ema"] is None else st["loss_ema"] * (1 - a) + loss * a
        for k, val in m.items():
            if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
                continue                                  # (positions like apex_xz aren't averaged)
            old = st["metrics"].get(k)
            if not isinstance(old, (int, float)):
                old = None
            st["metrics"][k] = val if old is None else old * (1 - a) + val * a

    def corner_consistency(self, cid):
        st = self.corner_stat(cid)
        if st["n"] < 3:
            return None
        return math.sqrt(st["time_m2"] / (st["n"] - 1))

    def advice_score(self, cid, kind):
        tries, wins = self.d["advice"].get(f"{cid}|{kind}", [0, 0])
        if tries < 2:
            return 1.0
        return (wins + 1) / (tries + 2)      # Laplace-smoothed success rate

    def record_advice_result(self, cid, kind, improved):
        rec = self.d["advice"].setdefault(f"{cid}|{kind}", [0, 0])
        rec[0] += 1
        if improved:
            rec[1] += 1

    def add_lap_time(self, lt, valid):
        self.d["laps_total"] += 1
        if valid:
            self.d["laps_valid"] += 1
            self.d["lap_times"] = (self.d["lap_times"] + [round(lt, 3)])[-60:]

    def save(self):
        self.d["updated"] = time.strftime("%Y-%m-%d %H:%M")
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f, separators=(",", ":"))
        os.replace(tmp, self.path)


class DriverProfile:
    """Your driving style across all tracks and cars."""

    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "driver_profile.json")
        self.d = {"laps": 0, "style": {}, "advice_types": {}}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self.d.update(json.load(f))
            except Exception:
                pass

    def learn(self, key, value, alpha=0.05):
        old = self.d["style"].get(key)
        self.d["style"][key] = value if old is None else old * (1 - alpha) + value * alpha

    def advice_type_result(self, kind, improved):
        rec = self.d["advice_types"].setdefault(kind, [0, 0])
        rec[0] += 1
        if improved:
            rec[1] += 1

    def advice_type_score(self, kind):
        tries, wins = self.d["advice_types"].get(kind, [0, 0])
        return (wins + 1) / (tries + 2)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.d, f, indent=1)
