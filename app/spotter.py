"""
Spotter: "Car left", "Car right", "Three wide", "Clear".

Uses every car's position from RaceRoom, turns it into your car's point of
view (ahead/behind, left/right) and calls cars that are alongside you.
Which side is "left" is checked against the car's own sideways force while
you corner, so it's right whatever way the game's map is oriented.
"""
import math

ALONGSIDE_FRONT = 5.2     # metres: overlap window ahead/behind your car's centre
SIDE_MIN, SIDE_MAX = 0.8, 6.0
CLEAR_AFTER = 0.6         # seconds with nobody alongside before "clear"
SPOTTER = 4               # voice priority above everything else


class Spotter:
    def __init__(self, say):
        self.say = say
        self.enabled = True
        self.reset()

    def reset(self):
        self.left = False
        self.right = False
        self.clear_since = None
        self.votes = 0            # >0: left = (-fz, fx); <0: flipped
        self.prev_f = None
        self.since_called = {}
        self.cand, self.cand_since = (False, False), 0.0
        self.last_call = -1e9
        self.last_pos = None
        self.last_f = None
        self.diag_t = -1e9

    def _calibrate(self, tel, f):
        """Learn which side is left from how the car turns vs. its sideways force (+X = left)."""
        if self.prev_f is not None and abs(tel.lat_acc) > 3 and tel.speed > 15:
            turn = self.prev_f[0] * f[1] - self.prev_f[1] * f[0]
            if abs(turn) > 1e-5:
                agree = (turn > 0) == (tel.lat_acc > 0)
                self.votes = max(-200, min(200, self.votes + (1 if agree else -1)))
        self.prev_f = f

    def update(self, tel):
        if not self.enabled or not tel.active or tel.in_pitlane or tel.speed < 8:
            if self.left or self.right:
                self.left = self.right = False
            return
        # your position from the same car list as everyone else (same coordinates), and your
        # direction from how that position moves - so it works whatever RaceRoom's axes are
        px, pz = (tel.spot_x, tel.spot_z) if tel.spot_x is not None else (tel.pos_x, tel.pos_z)
        f = None
        if self.last_pos is not None:
            mx, mz = px - self.last_pos[0], pz - self.last_pos[1]
            d = math.hypot(mx, mz)
            if 0.4 < d < 60:
                f = (mx / d, mz / d)
                self.last_pos = (px, pz)
                self.last_f = f
            elif d >= 60:
                self.last_pos = (px, pz)
            else:
                f = self.last_f
        else:
            self.last_pos = (px, pz)
        if f is None:
            v = math.hypot(tel.vel_x, tel.vel_z)
            if v < 1:
                return
            f = (tel.vel_x / v, tel.vel_z / v)
        self._calibrate(tel, f)
        sgn = 1 if self.votes >= 0 else -1
        left_vec = (-f[1] * sgn, f[0] * sgn)

        left = right = False
        for (x, z) in tel.others:
            dx, dz = x - px, z - pz
            if dx * dx + dz * dz > 400:          # further than 20 m
                continue
            lon = dx * f[0] + dz * f[1]
            lat = dx * left_vec[0] + dz * left_vec[1]
            if abs(lon) < ALONGSIDE_FRONT and SIDE_MIN < abs(lat) < SIDE_MAX:
                if lat > 0:
                    left = True
                else:
                    right = True

        t = tel.t
        if tel.others and t - self.diag_t > 60:
            self.diag_t = t
            near = min(math.hypot(x - px, z - pz) for x, z in tel.others)
            print(f"[spotter] {len(tel.others)} cars, nearest {near:.0f} m, "
                  f"own pos from {'car list' if tel.spot_x is not None else 'player data'}")
        # debounce: a car must be alongside for a moment before it's called (no flicker in packs)
        if (left, right) != self.cand:
            self.cand, self.cand_since = (left, right), t
        if t - self.cand_since < 0.25 and (left or right):
            left, right = self.left, self.right
        if left and right and not (self.left and self.right):
            self._call("Three wide, you're in the middle.", t)
        elif left and not self.left and not right:
            self._call("Car left.", t)
        elif right and not self.right and not left:
            self._call("Car right.", t)
        elif left and right is False and self.left and self.right:
            self._call("Car still left.", t)
        elif right and left is False and self.left and self.right:
            self._call("Car still right.", t)

        if left or right:
            self.clear_since = None
        elif self.left or self.right:
            if self.clear_since is None:
                self.clear_since = t
            if t - self.clear_since >= CLEAR_AFTER:
                self._call("Clear.", t)
                self.left = self.right = False
                self.clear_since = None
                return
            return     # keep the old state until clear is confirmed
        self.left, self.right = left, right

    def _call(self, text, t):
        last = self.since_called.get(text, -1e9)
        if t - last < 1.0 or (t - self.last_call < 0.8 and text != "Clear."):
            return
        self.since_called[text] = t
        self.last_call = t
        self.say(text, SPOTTER)
