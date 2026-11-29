"""
Demo mode: a simulated driver on a made-up track, so you can see the overlay
and hear the engineer without RaceRoom running (also used for testing).
The simulated driver makes mistakes in some corners and improves when coached.
"""
import math
import random

from telemetry import Telemetry


class DemoSource:
    HZ = 60.0

    def __init__(self, seed=3, laps=15):
        random.seed(seed)
        self.laps_total = laps
        self._build_track()
        self.corners = self._find_corners()
        self.err = {}
        for a in self.corners:
            self.err[a] = {
                "early": random.choice([0, 0, 0.25, 0.35]),     # brakes softer -> earlier
                "deficit": random.choice([0, 0.02, 0.06, 0.09]),  # apex speed too low
                "delay": random.choice([0, 0, 25, 40]),        # metres of coasting after apex
            }
        self.t = 0.0
        self.lap = 0
        self.s = 0.0
        self.lap_t = 0.0
        self.prev_lap_time = -1.0
        self.best = -1.0
        self.fuel = 30.0
        self.wear = [1.0] * 4
        self.profile = self._lap_profile()
        self.lock_corner = None
        self.rival = (0.3, -0.2)
        self.behind_prev = -1.0

    # ---------------- track ----------------
    def _build_track(self):
        pts = []
        M = 24000
        for k in range(M):
            th = 2 * math.pi * k / M
            r = 520 * (1 + 0.28 * math.sin(3 * th) + 0.12 * math.cos(5 * th + 0.7))
            pts.append((r * math.cos(th), r * 0.75 * math.sin(th)))
        cum = [0.0]
        for i in range(1, M):
            cum.append(cum[-1] + math.dist(pts[i], pts[i - 1]))
        L = cum[-1] + math.dist(pts[0], pts[-1])
        n = int(L)
        xs, zs, j = [], [], 0
        for i in range(n):
            while j < M - 1 and cum[j + 1] < i:
                j += 1
            xs.append(pts[j][0]); zs.append(pts[j][1])
        self.L, self.n, self.xs, self.zs = float(n), n, xs, zs
        hd = [math.atan2(zs[(i + 1) % n] - zs[i], xs[(i + 1) % n] - xs[i]) for i in range(n)]
        k = []
        for i in range(n):
            d = hd[(i + 1) % n] - hd[i - 1]
            d = (d + math.pi) % (2 * math.pi) - math.pi
            k.append(d / 2.0)
        w = 12
        self.kappa = [sum(k[(i + o) % n] for o in range(-w, w + 1)) / (2 * w + 1) for i in range(n)]
        alat = 22.0
        self.vlat = [min(75.0, math.sqrt(alat / max(1e-5, abs(x)))) for x in self.kappa]

    def _find_corners(self):
        v, n = self.vlat, self.n
        out = []
        for i in range(n):
            win = [v[(i + o) % n] for o in range(-60, 61)]
            if v[i] == min(win) and v[i] < 60 and (not out or i - out[-1] > 100):
                out.append(i)
        return out

    def _lap_profile(self):
        n = self.n
        vl = list(self.vlat)
        abrk = [26.0] * n
        delay_zone = [False] * n
        for a in self.corners:
            e = self.err[a]
            for o in range(-45, 46):
                vl[(a + o) % n] *= (1 - e["deficit"])
            for o in range(-250, 1):
                abrk[(a + o) % n] = 26.0 * (1 - e["early"])
            for o in range(0, int(e["delay"])):
                delay_zone[(a + o) % n] = True
        v = list(vl)
        for _ in range(2):
            for i in range(n - 1, -1, -1):
                v[i] = min(v[i], math.sqrt(v[(i + 1) % n] ** 2 + 2 * abrk[i]))
            for i in range(n):
                p = v[i - 1]
                acc = 0.0 if delay_zone[i] else max(1.5, 9.0 - p * 0.1)
                v[i] = min(v[i], math.sqrt(p * p + 2 * acc))
        self.delay_zone = delay_zone
        self.abrk = abrk
        return v

    # ---------------- coaching hook ----------------
    def coached(self, apex_dist):
        """The engineer gave advice near this spot: the sim driver improves."""
        if not self.corners:
            return
        a = min(self.corners, key=lambda c: min(abs(c - apex_dist), self.n - abs(c - apex_dist)))
        e = self.err[a]
        e["early"] *= 0.4
        e["deficit"] *= 0.4
        e["delay"] *= 0.4

    def _race_script(self, x):
        """Scripted battles: good start, a pass, a held defence, a lost place, a re-pass."""
        if x < 0.5:
            return 6, 0.6, 0.8
        if x < 2:
            return 5, 2.0 - (x - 0.5) * 1.0, 1.8
        if x < 3.9:
            return 5, 0.6, 2.0
        if x < 5:
            return 4, 2.2, 0.6          # just passed, he sticks behind
        if x < 6.5:
            return 4, 2.4, 0.7          # defending
        if x < 7.8:
            return 4, 2.5, 1.9
        if x < 8.6:
            return 4, 2.6, 0.5
        if x < 9.5:
            return 5, 0.5, 2.5          # lost it, now attacking back
        if x < 10.5:
            return 4, 3.0, 0.9
        return 4, 3.2, 2.2

    def read(self):
        dt = 1.0 / self.HZ
        n = self.n
        i = int(self.s) % n
        v = self.profile[i] * (1 + random.uniform(-0.004, 0.004))
        nxt = self.profile[(i + 1) % n]
        tel = Telemetry()
        tel.t = self.t
        tel.active = True
        tel.track, tel.layout = "Demo Ring", "Grand Prix"
        tel.track_id, tel.layout_id, tel.layout_len = 1, 1, self.L
        tel.car_id, tel.car_class_id, tel.car_length = 999, 1, 4.6
        tel.session_type, tel.session_phase = 2, (4 if self.t < 0.5 else 5)
        tel.session_length_format, tel.number_of_laps = 1, self.laps_total
        tel.completed_laps = self.lap
        tel.lap_dist, tel.lap_frac = self.s, self.s / self.L
        tel.lap_valid = True
        tel.lap_time_current = self.lap_t
        tel.lap_time_previous = self.prev_lap_time
        tel.lap_time_best = self.best
        tel.num_cars = 12
        tel.position, tel.gap_ahead, tel.gap_behind = self._race_script(self.lap + self.s / self.L)
        tel.ahead_name, tel.behind_name = "Robin Becker", "Luca Moreau"
        tel.ahead_last = self.prev_lap_time + self.rival[0] if self.prev_lap_time > 0 else -1
        tel.ahead_laps = self.lap
        # the car behind crosses the line ~1 s after us
        tel.behind_laps = self.lap if self.s > 60 else self.lap - 1
        tel.behind_last = (self.prev_lap_time + self.rival[1]) if self.prev_lap_time > 0 and self.s > 60 else self.behind_prev
        tel.finish_status = 1 if self.lap >= self.laps_total else 0
        tel.incident_points = 0
        tel.best_leader_class = 56.5
        tel.pos_x, tel.pos_z = self.xs[i], self.zs[i]
        j = (i + 1) % n
        fx, fz = self.xs[j] - self.xs[i], self.zs[j] - self.zs[i]
        fl = math.hypot(fx, fz) or 1.0
        fx, fz = fx / fl, fz / fl
        tel.vel_x, tel.vel_z = fx * v, fz * v
        # traffic: a car pulls alongside on the left, then one on the right
        x = self.lap + self.s / self.L
        tel.others = []
        for start, side in ((2.10, 1), (2.45, -1)):
            ph = (x - start) * self.L / 3.0          # metres of relative travel
            if 0 <= ph <= 30:
                lon = -15 + ph                        # comes from behind, passes us
                tel.others.append((tel.pos_x + fx * lon + (-fz) * 3.2 * side,
                                   tel.pos_z + fz * lon + fx * 3.2 * side))
        tel.speed = v
        tel.gear = max(1, min(6, int(v / 12) + 1))
        ahead = self.profile[(i + 6) % n]
        dv2 = (ahead * ahead - self.profile[i] ** 2) / 12
        if dv2 < -0.3:
            tel.brake = min(1.0, -dv2 / 26.0 * 1.15)
        elif self.delay_zone[i]:
            tel.throttle = 0.0
        elif dv2 > 0.05:
            tel.throttle = 1.0
        else:
            tel.throttle = 1.0 if v > 55 else 0.55
        k = self.kappa[i]
        lat_ratio = min(1.0, v * v * abs(k) / 22.0)
        tel.steer = max(-1, min(1, k * 2.7 / 0.35 * (1 + 0.9 * lat_ratio ** 2)))  # understeery car
        tel.steer_lock_deg = 20
        tel.yaw_rate = v * k
        tel.lat_acc = v * v * k
        tel.long_acc = max(0.0, -dv2)
        tel.fuel_left, tel.fuel_capacity, tel.fuel_per_lap = self.fuel, 60, 2.6
        tel.fuel_use_active, tel.tire_wear_active = 1, 1
        tel.tire_wear = list(self.wear)
        warm = min(1.0, 0.45 + 0.55 * (self.lap + self.s / self.L) / 1.3)
        tel.tire_temp = [[x * warm for x in t] for t in
                         ([92, 86, 80], [80, 86, 92], [88, 84, 80], [80, 84, 88])]
        tel.tire_temp_opt, tel.tire_temp_cold, tel.tire_temp_hot = [85] * 4, [65] * 4, [105] * 4
        tel.tire_pressure = [180] * 4
        ts = [v] * 4
        if tel.brake > 0.5 and self.lock_corner is not None and abs(i - self.lock_corner) < 120:
            ts[0] = ts[1] = v * 0.5
        tel.tire_speed = ts
        tel.brake_temp = [450 + 300 * tel.brake] * 4
        tel.brake_temp_opt, tel.brake_temp_cold, tel.brake_temp_hot = [550] * 4, [250] * 4, [800] * 4
        tel.brake_bias = 0.42
        tel.damage_aero = tel.damage_engine = tel.damage_susp = tel.damage_trans = 1.0
        tel.delta_best = 0.0 if self.best > 0 else -1000

        # advance
        self.t += dt
        self.lap_t += dt
        self.fuel -= 2.6 * v * dt / self.L
        self.wear = [w - 0.035 * v * dt / self.L for w in self.wear]
        self.s += v * dt
        if self.s >= self.L:
            self.s -= self.L
            self.lap += 1
            self.prev_lap_time = self.lap_t
            if self.best < 0 or self.lap_t < self.best:
                self.best = self.lap_t
            self.behind_prev = self.prev_lap_time + self.rival[1] if self.prev_lap_time > 0 else -1
            self.lap_t = self.s / max(v, 1)
            self.rival = (random.uniform(-0.5, 0.6), random.uniform(-0.6, 0.4))
            # natural variation and a random lock-up somewhere next lap
            for a in self.corners:
                e = self.err[a]
                e["deficit"] = max(0.0, e["deficit"] + random.uniform(-0.01, 0.012))
            self.lock_corner = random.choice(self.corners) if (self.corners and random.random() < 0.35) else None
            self.profile = self._lap_profile()
        return tel
