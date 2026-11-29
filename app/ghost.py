"""
Ghost laps: replay two laps against each other and work out, corner by corner,
where one driver loses time to the other and why (braking point, apex speed,
throttle pick-up, exit speed).

A "trace" is the shared-lap format: bin (metres per sample), v (km/h), thr, brk,
t (lap time at that point), optional x/z (track position).
"""
import bisect


def clean_t(t):
    """Lap time at every sample, made safe to search: starts at ~0 and never goes back."""
    t = [float(x) if isinstance(x, (int, float)) else 0.0 for x in t]
    if not t:
        return t
    # the first metres can still show the previous lap's time
    k = 0
    while k < min(len(t) - 1, 40) and t[k] > t[min(len(t) - 1, k + 20)] + 1.0:
        t[k] = 0.0
        k += 1
    out, last = [], 0.0
    for x in t:
        last = max(last, x)
        out.append(last)
    return out


class Ghost:
    """One lap you can ask 'where were you after T seconds' and 'when were you at metre D'."""

    def __init__(self, trace, name="Ghost", lap_time=None):
        self.name = name
        self.bin = float(trace.get("bin") or 4.0)
        self.v = [float(x or 0) for x in trace["v"]]
        self.thr = [float(x or 0) for x in trace.get("thr") or [0] * len(self.v)]
        self.brk = [float(x or 0) for x in trace.get("brk") or [0] * len(self.v)]
        self.t = clean_t(trace["t"])
        self.n = len(self.t)
        self.x = trace.get("x") if trace.get("x") and len(trace["x"]) == self.n else None
        self.z = trace.get("z") if trace.get("z") and len(trace["z"]) == self.n else None
        self.lap_time = float(lap_time or trace.get("lap_time") or (self.t[-1] if self.t else 0))
        self.track, self.layout = trace.get("track"), trace.get("layout")
        self.car_id = trace.get("car_id")

    @property
    def length(self):
        return self.n * self.bin

    def idx_at_time(self, T):
        """Fractional sample index reached after T seconds."""
        if self.n < 2:
            return 0.0
        if T <= 0:
            return 0.0
        if T >= self.t[-1]:
            return float(self.n - 1)
        j = bisect.bisect_right(self.t, T)
        a, b = self.t[j - 1], self.t[j]
        return (j - 1) + ((T - a) / (b - a) if b > a else 0.0)

    def time_at_dist(self, d):
        i = d / self.bin
        if i <= 0:
            return self.t[0] if self.t else 0.0
        if i >= self.n - 1:
            return self.t[-1]
        j = int(i)
        f = i - j
        return self.t[j] + (self.t[j + 1] - self.t[j]) * f

    def value_at(self, arr, fi):
        j = max(0, min(self.n - 1, int(fi)))
        k = min(self.n - 1, j + 1)
        f = fi - int(fi)
        return arr[j] + (arr[k] - arr[j]) * f


def gap_at_time(a, b, T):
    """(leader, seconds): who's ahead after T seconds of the lap and by how much."""
    da, db = a.idx_at_time(T) * a.bin, b.idx_at_time(T) * b.bin
    if da >= db:
        return a, max(0.0, b.time_at_dist(da) - T) if da < b.length else 0.0
    return b, max(0.0, a.time_at_dist(db) - T) if db < a.length else 0.0


# ----------------------------------------------------------------------------
# corner by corner analysis
# ----------------------------------------------------------------------------
def _first(arr, lo, hi, cond):
    for i in range(max(0, lo), min(len(arr), hi)):
        if cond(arr[i]):
            return i
    return None


def corner_facts(g, c, profile_bin=2.0):
    """Braking point, apex speed, throttle point and exit speed of one corner (metres / km/h)."""
    s = profile_bin / g.bin
    s0, apex, s1 = int(c["s0"] * s), int(c["apex"] * s), int(c["s1"] * s)
    if not (0 <= s0 < apex <= s1 < g.n) and not (0 <= s0 <= apex < s1 < g.n):
        return None
    back = int(150 / g.bin)
    brake = _first(g.brk, s0 - back, apex + 1, lambda b: b > 0.15)
    lo, hi = max(0, s0), min(g.n, s1 + 1)
    mi = min(range(lo, hi), key=lambda i: g.v[i]) if hi > lo else apex
    thr = _first(g.thr, mi, s1 + int(120 / g.bin), lambda x: x > 0.9)
    ex = min(g.n - 1, s1 + int(40 / g.bin))
    return {"t": g.t[s1] - g.t[s0], "brake_m": brake * g.bin if brake is not None else None,
            "min_v": g.v[mi], "thr_m": thr * g.bin if thr is not None else None, "exit_v": g.v[ex],
            "s0": s0, "s1": s1}


def analyse(a, b, corners, label=lambda cid: f"Turn {cid}", profile_bin=2.0):
    """How lap a compares with lap b in every corner and on the straight after it.
    loss > 0: a is slower there. Returns a list of findings, biggest loss first."""
    out = []
    if a.n < 20 or b.n < 20 or not corners:
        return out
    for k, c in enumerate(corners):
        fa, fb = corner_facts(a, c, profile_bin), corner_facts(b, c, profile_bin)
        if not fa or not fb:
            continue
        loss = fa["t"] - fb["t"]
        # the straight that follows (until the next corner): mostly decided by the exit
        nxt = corners[k + 1]["s0"] if k + 1 < len(corners) else None
        d0 = c["s1"] * profile_bin
        d1 = nxt * profile_bin if nxt is not None else min(a.length, b.length) - a.bin
        straight = 0.0
        if d1 > d0 + 20:
            straight = (a.time_at_dist(d1) - a.time_at_dist(d0)) - (b.time_at_dist(d1) - b.time_at_dist(d0))
        why = []
        if fa["brake_m"] is not None and fb["brake_m"] is not None:
            db = fb["brake_m"] - fa["brake_m"]         # > 0: b brakes later
            if abs(db) >= 5:
                why.append(("brake", db))
        dv = fb["min_v"] - fa["min_v"]                  # > 0: b faster at the apex
        if abs(dv) >= 3:
            why.append(("apex", dv))
        if fa["thr_m"] is not None and fb["thr_m"] is not None:
            dt = fa["thr_m"] - fb["thr_m"]              # > 0: b on the throttle earlier
            if abs(dt) >= 8:
                why.append(("throttle", dt))
        de = fb["exit_v"] - fa["exit_v"]
        if abs(de) >= 3:
            why.append(("exit", de))
        if not why:
            avg = lambda g, f: sum(g.v[f["s0"]:f["s1"] + 1]) / max(1, f["s1"] + 1 - f["s0"])
            dm = avg(b, fb) - avg(a, fa)
            if abs(dm) >= 2:
                why.append(("speed", dm))
        out.append({"cid": c["id"], "label": label(c["id"]), "loss": round(loss, 3),
                    "straight": round(straight, 3), "total": round(loss + straight, 3), "why": why,
                    "a": fa, "b": fb})
    out.sort(key=lambda f: -f["total"])
    return out


def _reason_bits(why, other):
    bits = []
    for kind, val in sorted(why, key=lambda w: -abs(w[1]) / WEIGHT[w[0]]):
        if kind == "brake":
            bits.append(f"brakes {abs(val):.0f} m {'later' if val > 0 else 'earlier'}")
        elif kind == "apex":
            bits.append(f"carries {abs(val):.0f} km/h {'more' if val > 0 else 'less'} at the apex")
        elif kind == "throttle":
            bits.append(f"is on full throttle {abs(val):.0f} m {'earlier' if val > 0 else 'later'}")
        elif kind == "exit":
            bits.append(f"exits {abs(val):.0f} km/h {'faster' if val > 0 else 'slower'}")
        elif kind == "speed":
            bits.append(f"is {abs(val):.0f} km/h {'quicker' if val > 0 else 'slower'} through the whole corner")
        if len(bits) == 2:
            break
    return bits


WEIGHT = {"brake": 6, "apex": 3, "throttle": 10, "exit": 3, "speed": 2}


def reason_sentence(f, other):
    """'Max brakes 12 m later and carries 6 km/h more at the apex.' (or '' if nothing clear)"""
    bits = _reason_bits([w for w in f["why"] if w[1] > 0], other)
    return f"{other} " + " and ".join(bits) + "." if bits else ""


def finding_text(f, me="You", other="them", spoken=False):
    """'Turn 5: you lose 0.21s to Max. He brakes 12 m later and carries 6 km/h more at the apex.'"""
    loss = f["total"]
    lose = loss > 0
    amount = (f"{abs(loss):.1f}" if abs(loss) >= 0.1 else f"{abs(loss):.2f}") if spoken else f"{abs(loss):.2f}s"
    you = me == "You"
    verb = ("lose" if you else "loses") if lose else ("gain" if you else "gains")
    head = f"{f['label']}: {'you' if you else me} {verb} {amount} {'to' if lose else 'on'} {other}"
    # reasons that explain it: when losing, what the other driver does better; when gaining, what you do better
    if lose:
        bits = _reason_bits([w for w in f["why"] if w[1] > 0], other)
        subj = other
    else:
        bits = _reason_bits([(k, -v) for k, v in f["why"] if v < 0], me)
        subj = "you" if you else me
    if bits:
        if you and not lose:                      # "you brake 8 m later" (not "you brakes")
            bits = [b.replace("brakes", "brake").replace("carries", "carry").replace("is on", "are on")
                    .replace("exits", "exit") for b in bits]
        head += f". {subj[0].upper()}{subj[1:]} " + " and ".join(bits)
    elif lose and f["straight"] > f["loss"] and f["straight"] > 0.05:
        head += ", mostly on the straight after it, so the exit is the key"
    return head + "."


def advice(f, other):
    """What to try next time in this corner, from the biggest reason."""
    useful = [w for w in f["why"] if w[1] > 0]
    if not useful:
        if f["straight"] > 0.05:
            return "focus on the exit: a slightly later apex so you can go to full throttle sooner"
        return f"watch {other}'s line through there in the ghost replay"
    kind, val = max(useful, key=lambda w: abs(w[1]) / WEIGHT[w[0]])
    return {"brake": f"try braking {min(abs(val), 25):.0f} metres later, build up to it",
            "apex": f"carry {abs(val):.0f} km/h more to the apex, release the brake more gently",
            "throttle": "get back to full throttle earlier, open the steering as you squeeze it on",
            "exit": "a better exit: wait a touch longer to turn in, then use all the track on the way out",
            "speed": "more commitment through the whole corner, less steering and a smoother, earlier throttle"}[kind]


def summary(findings, a, b, me="You", other="them", n=3, spoken=False):
    total = a.lap_time - b.lap_time
    if me == "You":
        head = (f"You're {abs(total):.2f}s {'slower' if total > 0 else 'quicker'} than {other}."
                if not spoken else
                f"You're {abs(total):.1f} {'down on' if total > 0 else 'up on'} {other}.")
    else:
        head = f"{me} is {abs(total):.2f}s {'slower' if total > 0 else 'quicker'} than {other}."
    losses = [f for f in findings if f["total"] > 0.03][:n]
    lines = [head]
    for f in losses:
        lines.append(finding_text(f, me, other, spoken))
    gains = [f for f in findings if f["total"] < -0.03]
    if gains and not spoken:
        g = min(gains, key=lambda f: f["total"])
        lines.append(finding_text(g, me, other))
    return lines
