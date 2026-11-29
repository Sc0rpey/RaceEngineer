"""
Setup analysis: watches how the car behaves and turns it into setup advice.

  * understeer / oversteer, split into corner entry, mid-corner and exit,
    measured by comparing the car's real rotation (yaw rate) with how much
    you steer, and by catching countersteer moments
  * wheelspin and lock-ups (front or rear)
  * tyre temperature spread inside / middle / outside -> camber and pressure
  * brake temperatures -> brake ducts
The numbers it uses are learned from your own driving in this car, so the
advice is relative to how this car normally behaves for you.
"""
from collections import deque
import statistics as stats

PHASES = ("entry", "mid", "exit")


class SetupAnalyzer:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calib = deque(maxlen=3000)           # linear-range yaw/steer ratios
        self.sign = deque(maxlen=3000)            # sign convention samples
        self.lat_hist = deque(maxlen=4000)
        self.ratio = {p: deque(maxlen=4000) for p in PHASES}
        self.counter = {p: 0 for p in PHASES}
        self.corner_samples = {p: 0 for p in PHASES}
        self.temp_sum = [[0.0, 0.0, 0.0] for _ in range(4)]
        self.temp_n = 0
        self.temp_meta = None
        self.press_sum = [0.0] * 4
        self.brake_peak = [deque(maxlen=200) for _ in range(4)]
        self._cur_brake_peak = [0.0] * 4
        self.spins = 0
        self.lock_front = 0
        self.lock_rear = 0
        self.laps = 0
        self.brake_bias = -1.0
        self._lat_ref = None
        self._calib_med = None

    # ------------------------------------------------------------------
    def update(self, tel):
        v = tel.speed
        if not tel.active or tel.in_pitlane or v < 12:
            return
        steer, yaw, lat = tel.steer, tel.yaw_rate, abs(tel.lat_acc)
        a_steer = abs(steer)
        self.brake_bias = tel.brake_bias

        # linear range: gentle cornering at speed -> calibration of this car
        if 0.015 < a_steer < 0.25 and lat < 3.5 and v > 15 and abs(yaw) > 0.03:
            self.calib.append(abs(yaw) / (v * a_steer))
            self.sign.append(1 if steer * yaw > 0 else -1)
        if lat > 2:
            self.lat_hist.append(lat)

        if tel.brake > 0.1:
            phase = "entry"
        elif tel.throttle > 0.3:
            phase = "exit"
        else:
            phase = "mid"

        cornering = abs(yaw) > 0.12 and v > 15
        if cornering:
            self.corner_samples[phase] += 1
            s = self._sign()
            if s and a_steer > 0.03 and steer * yaw * s < 0:
                self.counter[phase] += 1

        self._n = getattr(self, "_n", 0) + 1
        if self._n % 60 == 0 and len(self.lat_hist) > 200:      # refresh ~once a second, not every reading
            self._lat_ref = sorted(self.lat_hist)[int(len(self.lat_hist) * 0.9)]
            if self.calib:
                self._calib_med = stats.median(self.calib)
        if self.calib and getattr(self, "_lat_ref", None) and a_steer > 0.04:
            lat_ref = self._lat_ref
            if lat > 0.6 * lat_ref:
                base = self._calib_med if getattr(self, '_calib_med', None) else stats.median(self.calib)
                if base > 0:
                    self.ratio[phase].append(abs(yaw) / (v * a_steer) / base)

        # tyres
        if all(x[1] > 0 for x in tel.tire_temp):
            for i in range(4):
                for j in range(3):
                    self.temp_sum[i][j] += tel.tire_temp[i][j]
                self.press_sum[i] += max(0.0, tel.tire_pressure[i])
            self.temp_n += 1
            self.temp_meta = (tel.tire_temp_opt, tel.tire_temp_cold, tel.tire_temp_hot)
        # brakes: keep the peak temperature of each braking zone
        for i in range(4):
            if tel.brake_temp[i] > 0:
                if tel.brake > 0.2:
                    self._cur_brake_peak[i] = max(self._cur_brake_peak[i], tel.brake_temp[i])
                elif self._cur_brake_peak[i] > 0:
                    self.brake_peak[i].append(self._cur_brake_peak[i])
                    self._cur_brake_peak[i] = 0.0
        self.brake_meta = (tel.brake_temp_opt, tel.brake_temp_cold, tel.brake_temp_hot)

    def add_event(self, kind):
        if kind == "spin":
            self.spins += 1
        elif kind == "lock_front":
            self.lock_front += 1
        elif kind == "lock_rear":
            self.lock_rear += 1

    def lap_done(self):
        self.laps += 1

    def _sign(self):
        if len(self.sign) < 50:
            return 0
        return 1 if sum(self.sign) >= 0 else -1

    # ------------------------------------------------------------------
    def balance(self):
        """Returns {phase: (label, value)}; label in understeer/oversteer/neutral."""
        out = {}
        for p in PHASES:
            n = self.corner_samples[p]
            if n < 150:
                continue
            cs = self.counter[p] / n
            r = stats.median(self.ratio[p]) if len(self.ratio[p]) > 80 else None
            if cs > 0.06:
                out[p] = ("oversteer", cs)
            elif r is not None and r < 0.55:
                out[p] = ("understeer", r)
            else:
                out[p] = ("neutral", r if r is not None else 1.0)
        return out

    def recommendations(self):
        """List of (severity 0-3, short issue, what to change)."""
        recs = []
        if self.laps < 2:
            return [(0, "Collecting data", "Drive at least 2-3 clean laps at pace for setup advice.")]
        laps = max(1, self.laps)
        bal = self.balance()
        fix = {
            ("entry", "understeer"): "Move brake bias 1-2% rearward, soften the front springs or front anti-roll bar, or lower diff coast lock.",
            ("mid", "understeer"): "Soften the front anti-roll bar (or stiffen the rear one), add a click of front wing.",
            ("exit", "understeer"): "Lower diff power lock, soften the front anti-roll bar, add front wing.",
            ("entry", "oversteer"): "Move brake bias 1-2% forward, add diff coast lock, soften the rear anti-roll bar.",
            ("mid", "oversteer"): "Soften the rear anti-roll bar (or stiffen the front one), add rear wing.",
            ("exit", "oversteer"): "Soften rear springs / rear anti-roll bar, lower diff power lock, or raise traction control.",
        }
        for p, (label, val) in bal.items():
            if label == "neutral":
                continue
            sev = 3 if (label == "oversteer" and val > 0.12) or (label == "understeer" and val < 0.4) else 2
            recs.append((sev, f"{p.capitalize()} {label}", fix[(p, label)]))

        if self.spins / laps > 1.5:
            recs.append((2, f"Wheelspin ({self.spins / laps:.1f} per lap)",
                         "Raise traction control one step, soften the rear, or lower diff power lock."))
        if self.lock_front / laps > 0.8:
            recs.append((2, f"Front lock-ups ({self.lock_front / laps:.1f} per lap)",
                         "Move brake bias rearward 1-2% or lower brake pressure."))
        if self.lock_rear / laps > 0.8:
            recs.append((2, f"Rear lock-ups ({self.lock_rear / laps:.1f} per lap)",
                         "Move brake bias forward 1-2%, or add engine-brake / coast lock."))

        if self.temp_n > 300 and self.temp_meta:
            opt = self.temp_meta[0]
            avg = [[s / self.temp_n for s in tyre] for tyre in self.temp_sum]
            for axle, idx in (("front", (0, 1)), ("rear", (2, 3))):
                spreads, crowns, means = [], [], []
                for i in idx:
                    left, mid, right = avg[i]
                    inner, outer = (right, left) if i in (0, 2) else (left, right)
                    spreads.append(inner - outer)
                    crowns.append(mid - (inner + outer) / 2)
                    means.append((left + mid + right) / 3)
                spread = sum(spreads) / 2
                crown = sum(crowns) / 2
                mean = sum(means) / 2
                if spread > 10:
                    recs.append((1, f"{axle.capitalize()} tyres hot on the inside (+{spread:.0f}C)",
                                 f"Reduce negative camber on the {axle}."))
                elif spread < 1:
                    recs.append((1, f"{axle.capitalize()} tyres not using the inside edge ({spread:+.0f}C)",
                                 f"Add negative camber on the {axle}."))
                if crown > 4:
                    recs.append((1, f"{axle.capitalize()} tyre centres too hot (+{crown:.0f}C)",
                                 f"Lower {axle} tyre pressures a little."))
                elif crown < -4:
                    recs.append((1, f"{axle.capitalize()} tyre centres too cold ({crown:.0f}C)",
                                 f"Raise {axle} tyre pressures a little."))
                o = (opt[idx[0]] + opt[idx[1]]) / 2
                if o > 0 and mean > o + 12:
                    recs.append((2, f"{axle.capitalize()} tyres overheating ({mean:.0f}C, ideal {o:.0f}C)",
                                 f"Overdriving or too much slip at the {axle}; lower pressure or balance away from that axle."))
                elif o > 0 and mean < o - 15:
                    recs.append((1, f"{axle.capitalize()} tyres too cold ({mean:.0f}C, ideal {o:.0f}C)",
                                 f"Raise {axle} pressures slightly or work the {axle} harder."))

        peaks = [stats.mean(q) for q in self.brake_peak if len(q) > 5]
        if peaks and getattr(self, "brake_meta", None):
            hot = max(self.brake_meta[2]) if max(self.brake_meta[2]) > 0 else None
            optb = max(self.brake_meta[0]) if max(self.brake_meta[0]) > 0 else None
            peak = max(peaks)
            if hot and peak > hot:
                recs.append((2, f"Brakes overheating ({peak:.0f}C)", "Open the brake ducts."))
            elif optb and peak < optb * 0.7:
                recs.append((1, f"Brakes running cold ({peak:.0f}C)", "Close the brake ducts a bit."))

        if not recs:
            recs.append((0, "Car looks balanced", "No clear setup problem found. Work on driving consistency."))
        locked = getattr(self, "locked", set())
        if locked:                                    # only what this car lets you change
            recs = [(sev, issue, allowed_fix(issue, locked) or fix) for sev, issue, fix in recs]
        recs.sort(key=lambda r: -r[0])
        return recs


# ----------------------------------------------------------------------------
# Engineer's setup suggestions: ONE concrete change at a time, in order of
# what usually helps most. If a change didn't work, the next one is offered.
# ----------------------------------------------------------------------------
CHANGES = {
    "bias_rear": "Move the brake bias 1% to the rear",
    "bias_front": "Move the brake bias 1% to the front",
    "front_arb_soft": "Soften the front anti-roll bar one click",
    "front_arb_stiff": "Stiffen the front anti-roll bar one click",
    "rear_arb_soft": "Soften the rear anti-roll bar one click",
    "rear_arb_stiff": "Stiffen the rear anti-roll bar one click",
    "front_wing_up": "Add one click of front wing",
    "rear_wing_up": "Add one click of rear wing",
    "rear_wing_down": "Take one click of rear wing off",
    "coast_up": "Raise the diff coast lock one step",
    "coast_down": "Lower the diff coast lock one step",
    "power_down": "Lower the diff power lock one step",
    "tc_up": "Raise traction control one step",
    "rear_springs_soft": "Soften the rear springs one click",
    "brake_pressure_down": "Lower the brake pressure by 2-3%",
    "camber_front_less": "Take 0.2 degrees of negative camber off the front",
    "camber_front_more": "Add 0.2 degrees of negative camber at the front",
    "camber_rear_less": "Take 0.2 degrees of negative camber off the rear",
    "camber_rear_more": "Add 0.2 degrees of negative camber at the rear",
    "press_front_down": "Lower the front tyre pressures by 2 kPa",
    "press_front_up": "Raise the front tyre pressures by 2 kPa",
    "press_rear_down": "Lower the rear tyre pressures by 2 kPa",
    "press_rear_up": "Raise the rear tyre pressures by 2 kPa",
    "ducts_open": "Open the brake ducts one step",
    "ducts_close": "Close the brake ducts one step",
}

# which part of the setup each change touches - so you can tell the engineer
# "my car doesn't have that" and he never suggests it again for that car
GROUP = {
    "bias_rear": "brake_bias", "bias_front": "brake_bias",
    "front_arb_soft": "arb", "front_arb_stiff": "arb", "rear_arb_soft": "arb", "rear_arb_stiff": "arb",
    "front_wing_up": "wing", "rear_wing_up": "wing", "rear_wing_down": "wing",
    "coast_up": "diff", "coast_down": "diff", "power_down": "diff",
    "tc_up": "tc", "rear_springs_soft": "springs", "brake_pressure_down": "brake_pressure",
    "camber_front_less": "camber", "camber_front_more": "camber",
    "camber_rear_less": "camber", "camber_rear_more": "camber",
    "press_front_down": "pressure", "press_front_up": "pressure",
    "press_rear_down": "pressure", "press_rear_up": "pressure",
    "ducts_open": "ducts", "ducts_close": "ducts",
}
GROUP_NAMES = {
    "brake_bias": "brake bias", "arb": "anti-roll bars", "wing": "wings", "diff": "differential",
    "tc": "traction control", "springs": "springs", "brake_pressure": "brake pressure",
    "camber": "camber", "pressure": "tyre pressures", "ducts": "brake ducts",
}

PLANS = [   # (words in the issue, changes to try in order)
    (("entry", "understeer"), ["bias_rear", "front_arb_soft", "coast_down"]),
    (("mid", "understeer"), ["front_arb_soft", "rear_arb_stiff", "front_wing_up"]),
    (("exit", "understeer"), ["power_down", "front_arb_soft", "front_wing_up"]),
    (("entry", "oversteer"), ["bias_front", "coast_up", "rear_arb_soft"]),
    (("mid", "oversteer"), ["rear_arb_soft", "rear_wing_up", "front_arb_stiff"]),
    (("exit", "oversteer"), ["tc_up", "rear_wing_up", "power_down", "rear_springs_soft"]),
    (("wheelspin",), ["tc_up", "power_down", "rear_springs_soft"]),
    (("front lock",), ["bias_rear", "brake_pressure_down"]),
    (("rear lock",), ["bias_front", "coast_up"]),
    (("front", "hot on the inside"), ["camber_front_less"]),
    (("rear", "hot on the inside"), ["camber_rear_less"]),
    (("front", "inside edge"), ["camber_front_more"]),
    (("rear", "inside edge"), ["camber_rear_more"]),
    (("front", "centres too hot"), ["press_front_down"]),
    (("rear", "centres too hot"), ["press_rear_down"]),
    (("front", "centres too cold"), ["press_front_up"]),
    (("rear", "centres too cold"), ["press_rear_up"]),
    (("front", "overheating"), ["press_front_down", "front_arb_soft"]),
    (("rear", "overheating"), ["press_rear_down", "rear_arb_soft"]),
    (("brakes overheating",), ["ducts_open"]),
    (("brakes running cold",), ["ducts_close"]),
]


def plan_for(issue):
    low = issue.lower()
    for words, keys in PLANS:
        if all(w in low for w in words):
            return keys
    return []


def allowed_fix(issue, locked):
    """What to change for this issue, using only settings the car has (None = no plan known)."""
    keys = plan_for(issue)
    if not keys:
        return None
    ok = [CHANGES[k] for k in keys if GROUP.get(k) not in locked]
    if not ok:
        return "Nothing on this car's setup can change that, so adapt your driving."
    txt = ok[0] + "".join(f", or {c[0].lower()}{c[1:]}" for c in ok[1:3])
    return txt + "."


def suggest(recs, history, locked=()):
    """Picks the next thing to try.
    recs: setup recommendations (severity, issue, fix); history: earlier tries
    [{"change_key", "delta"}] on this track + car. Returns dict or None."""
    # tried and not clearly better -> move on to the next idea
    done = {h["change_key"] for h in history if h.get("change_key") and h.get("result") is not None
            and not (h.get("delta") is not None and h["delta"] < -0.1)}
    bad = {h["change_key"] for h in history if h.get("change_key") and (h.get("delta") or 0) > 0.05} | done
    pending = {h["change_key"] for h in history if h.get("change_key") and h.get("result") is None}
    for sev, issue, _ in recs:
        if sev < 1:
            continue
        for key in plan_for(issue):
            if key in bad or key in pending or GROUP.get(key) in locked:
                continue
            tried_ok = any(h.get("change_key") == key and h.get("delta") is not None and h["delta"] < -0.1
                           for h in history)
            change = CHANGES[key] + (" - one more step, it helped last time" if tried_ok else "")
            return {"issue": issue, "change_key": key, "change": change, "severity": sev, "again": tried_ok}
    return None
