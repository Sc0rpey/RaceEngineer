"""
Stress test: runs many simulated sessions with different generated tracks, session
types and nasty situations through the whole app (engine, voice queue, overlay,
second-screen app, web overlay) and reports every crash or wrong behaviour.

    python tests/scenarios.py 80            (needs the fake tkinter in tests/fake_tk)
"""
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "fake_tk"))
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import demo_source  # noqa: E402
import engineer  # noqa: E402
import race_engineer  # noqa: E402
import voice  # noqa: E402


# ----------------------------------------------------------------------------
class GenTrack(demo_source.DemoSource):
    """Simulator with a generated track shape and sample rate."""

    def __init__(self, rnd, laps, hz, size=None):
        R = {"nordschleife": rnd.uniform(2800, 3300), "kart": rnd.uniform(110, 150)}.get(size, rnd.uniform(260, 900))
        self.p = dict(R=R, a3=rnd.uniform(0, 0.35), a5=rnd.uniform(0, 0.2),
                      a2=rnd.uniform(0, 0.15), ph=rnd.uniform(0, 6.28), asp=rnd.uniform(0.45, 1.0),
                      alat=rnd.uniform(14, 32), vmax=rnd.uniform(48, 85))
        self.HZ = hz
        super().__init__(seed=rnd.randint(0, 10 ** 6), laps=laps)

    def _build_track(self):
        p = self.p
        pts = []
        M = 12000
        for k in range(M):
            th = 2 * math.pi * k / M
            r = p["R"] * (1 + p["a3"] * math.sin(3 * th) + p["a5"] * math.cos(5 * th + p["ph"])
                          + p["a2"] * math.sin(2 * th + 1.3))
            pts.append((r * math.cos(th), r * p["asp"] * math.sin(th)))
        cum = [0.0]
        for i in range(1, M):
            cum.append(cum[-1] + math.dist(pts[i], pts[i - 1]))
        L = cum[-1] + math.dist(pts[0], pts[-1])
        n = int(L)
        xs, zs, j = [], [], 0
        for i in range(n):
            while j < M - 1 and cum[j + 1] < i:
                j += 1
            xs.append(pts[j][0])
            zs.append(pts[j][1])
        self.L, self.n, self.xs, self.zs = float(n), n, xs, zs
        hd = [math.atan2(zs[(i + 1) % n] - zs[i], xs[(i + 1) % n] - xs[i]) for i in range(n)]
        kk = []
        for i in range(n):
            d = hd[(i + 1) % n] - hd[i - 1]
            d = (d + math.pi) % (2 * math.pi) - math.pi
            kk.append(d / 2.0)
        w = 12
        self.kappa = [sum(kk[(i + o) % n] for o in range(-w, w + 1)) / (2 * w + 1) for i in range(n)]
        self.vlat = [min(p["vmax"], math.sqrt(p["alat"] / max(1e-5, abs(x)))) for x in self.kappa]


EVENTS = ["pit_stop", "garage_reset", "pause", "game_closed", "invalid_lap", "off_track", "no_positions",
          "fuel_off", "tyres_off", "alone", "damage", "flags", "penalty", "track_switch", "dist_glitch",
          "frame_drops", "session_restart", "time_race", "practice", "qualify", "unknown_values",
          "commands", "finish_race", "zero_speed_start",
          "nordschleife", "kart", "join_midlap", "grid_start", "many_cars", "long_wait", "setup_notes",
          "practice_focus", "data_spikes", "lap_time_zero"]


class Scenario:
    def __init__(self, idx):
        rnd = random.Random(1000 + idx)
        self.idx = idx
        self.rnd = rnd
        self.hz = rnd.choice([30, 30, 60])
        self.laps = rnd.randint(3, 6)
        k = rnd.randint(3, 7)
        self.events = set(rnd.sample(EVENTS, k))
        if "practice" in self.events and "qualify" in self.events:
            self.events.discard("qualify")
        if "nordschleife" in self.events and "kart" in self.events:
            self.events.discard("kart")
        self.size = "nordschleife" if "nordschleife" in self.events else ("kart" if "kart" in self.events else None)
        if self.size == "nordschleife":
            self.laps = 2
        self.src = GenTrack(rnd, self.laps + 2, self.hz, self.size)
        if "join_midlap" in self.events:
            self.src.s = self.src.L * rnd.uniform(0.2, 0.8)
        self.src.laps_total = self.laps
        self.ev_lap = {e: rnd.randint(1, max(1, self.laps - 1)) for e in self.events}
        self.track = f"GenTrack {idx}"
        self.switched = False
        self.blackout_until = -1
        self.pause_until = -1
        self.garage_until = -1
        self.pit_until = -1
        self.restart_done = False
        self.glitch_done = False
        self.laps_before_switch = 0
        self.reads = 0
        # RaceRoom doesn't always update the lap counter and lap distance in the same frame:
        # 0 = same frame, 1 = distance resets first, 2 = lap counted first (distance still at the end)
        self.line_mode = idx % 3
        self.coord_mode = idx % 2 == 1
        self.close_frames = 0
        self.line_lag = rnd.randint(1, 4)
        self._true_cl = None
        self._old_cl = None
        self._old_ltp = None
        self._lag = 0

    def read(self):
        s = self.src
        self.reads += 1
        if "long_wait" in self.events and self.reads < self.hz * 40:
            return None                                # app open, game not running yet
        if "grid_start" in self.events and s.t < 8 and s.lap == 0:
            tel = s.read()
            s.s, s.t = 0.0, s.t                         # stand still on the grid
            tel.speed = tel.throttle = 0.0
            tel.lap_dist = 0.0
            tel.session_phase = 3 if s.t < 4 else 4
            tel.others = [(tel.pos_x + 2.5, tel.pos_z + 0.5), (tel.pos_x - 2.5, tel.pos_z)]
            return tel
        tel = s.read()
        if self._true_cl is not None and tel.completed_laps != self._true_cl:
            self._old_cl = self._true_cl
            self._lag = self.line_lag
        self._true_cl = tel.completed_laps
        if self._lag > 0 and self.line_mode:
            self._lag -= 1
            if self.line_mode == 1:
                tel.completed_laps = self._old_cl
                tel.lap_time_previous = self._old_ltp if self._old_ltp is not None else -1.0
            else:
                tel.lap_dist = tel.layout_len - 0.3
                tel.lap_frac = 0.9999
        else:
            self._old_ltp = tel.lap_time_previous
        lap = tel.completed_laps
        ev = self.events
        tel.track = self.track if not self.switched else self.track + " B"
        tel.layout = "Full"
        tel.car_id = 4000 + self.idx
        # ---- session type ----
        if "practice" in ev:
            tel.session_type, tel.number_of_laps, tel.finish_status = 0, -1, 0
        elif "qualify" in ev:
            tel.session_type, tel.number_of_laps, tel.finish_status = 1, -1, 0
        elif "time_race" in ev:
            tel.session_length_format, tel.number_of_laps = 0, -1
            tel.time_remaining = max(0.0, self.laps * 60 - tel.t)
        if ("practice" in ev or "qualify" in ev) and self.idx % 2 == 0:
            tel.session_phase = 1 + self.idx % 4      # RaceRoom's phase can be anything in practice
        if "finish_race" not in ev and tel.session_type == 2 and "time_race" not in ev:
            tel.finish_status = 0 if lap < self.laps else tel.finish_status
        # ---- data quirks ----
        if "no_positions" in ev:
            tel.pos_x = tel.pos_z = 0.0
            tel.vel_x = tel.vel_z = 0.0
            tel.others = []
        if "fuel_off" in ev:
            tel.fuel_use_active, tel.fuel_left, tel.fuel_per_lap = 0, -1.0, -1.0
        if "tyres_off" in ev:
            tel.tire_wear_active = 0
            tel.tire_wear = [-1.0] * 4
            tel.tire_temp = [[-1.0] * 3 for _ in range(4)]
        if "alone" in ev:
            tel.num_cars, tel.position, tel.gap_ahead, tel.gap_behind = 1, 1, -1.0, -1.0
            tel.ahead_name = tel.behind_name = ""
            tel.others = []
        if "unknown_values" in ev:
            tel.brake_temp = [-1.0] * 4
            tel.brake_temp_opt = tel.brake_temp_hot = tel.brake_temp_cold = [-1.0] * 4
            tel.tire_temp_opt = tel.tire_temp_hot = tel.tire_temp_cold = [-1.0] * 4
            tel.tire_speed = [0.0] * 4
            tel.delta_best = -1000.0
            tel.lap_time_best = -1.0
            tel.player_name = ""
        if "many_cars" in ev:
            tel.num_cars = 30
            tel.others = [(tel.pos_x + self.rnd.uniform(-40, 40), tel.pos_z + self.rnd.uniform(-40, 40))
                          for _ in range(29)]
        if "data_spikes" in ev and self.rnd.random() < 0.003:
            which = self.rnd.choice(["speed", "lat", "temp", "fuel", "dist"])
            if which == "speed": tel.speed = 900.0
            elif which == "lat": tel.lat_acc, tel.yaw_rate = 400.0, 40.0
            elif which == "temp": tel.tire_temp = [[9999.0] * 3 for _ in range(4)]
            elif which == "fuel": tel.fuel_left = -5.0
            else: tel.lap_dist = tel.layout_len + 500
        if "lap_time_zero" in ev and tel.lap_frac < 0.02:
            tel.lap_time_previous = 0.0
        if "zero_speed_start" in ev and tel.t < 4:
            tel.speed = 0.0
            tel.throttle = 0.0
        # ---- events at a given lap ----
        if "damage" in ev and lap == self.ev_lap["damage"] and 0.3 < tel.lap_frac < 0.6:
            tel.damage_aero, tel.damage_susp = 0.55, 0.8
        if "flags" in ev and lap == self.ev_lap["flags"]:
            tel.flag_yellow = 1 if 0.2 < tel.lap_frac < 0.4 else 0
            tel.flag_blue = 1 if 0.6 < tel.lap_frac < 0.7 else 0
        if "penalty" in ev and lap >= self.ev_lap["penalty"]:
            tel.num_penalties, tel.pen_drive_through = 1, 0.0
            tel.cut_warnings = 2
        if "invalid_lap" in ev and lap == self.ev_lap["invalid_lap"] and tel.lap_frac > 0.45:
            tel.lap_valid = False                          # cut the track mid-lap
            if tel.lap_frac < 0.46:
                tel.tire_on_track = [True, False, True, False]
        if "off_track" in ev and lap == self.ev_lap["off_track"] and 0.5 < tel.lap_frac < 0.53:
            tel.tire_on_track = [False] * 4
        if "dist_glitch" in ev and not self.glitch_done and lap == self.ev_lap["dist_glitch"] and tel.lap_frac > 0.5:
            self.glitch_done = True
            tel.lap_dist = -1.0                        # game reports "unknown"
        if "pit_stop" in ev and lap == self.ev_lap["pit_stop"] and tel.lap_frac > 0.9 and self.pit_until < 0:
            self.pit_until = tel.t + 25
        if 0 < self.pit_until:
            if tel.t < self.pit_until:
                tel.in_pitlane = True
                tel.speed = min(tel.speed, 16.0)
                s.fuel = 40.0
                s.wear = [1.0] * 4
            else:
                self.pit_until = -2
        if "frame_drops" in ev and self.rnd.random() < 0.15:
            return "skip"
        if "game_closed" in ev and lap == self.ev_lap["game_closed"] and tel.lap_frac > 0.3 and self.blackout_until == -1:
            self.blackout_until = tel.t + 3
        if self.blackout_until > 0:
            if tel.t < self.blackout_until:
                return None
            self.blackout_until = -2
        if "pause" in ev and lap == self.ev_lap["pause"] and tel.lap_frac > 0.6 and self.pause_until == -1:
            self.pause_until = tel.t + 5
        if self.pause_until > 0:
            if tel.t < self.pause_until:
                tel.active = False
            else:
                self.pause_until = -2
        if "garage_reset" in ev and lap == self.ev_lap["garage_reset"] and tel.lap_frac > 0.45 and self.garage_until == -1:
            self.garage_until = tel.t + 6
        if self.garage_until > 0:
            if tel.t < self.garage_until:
                tel.active, tel.in_garage = False, True
            else:
                self.garage_until = -2
                s.s = 5.0                              # back on track from the pit exit
        if "session_restart" in ev and not self.restart_done and lap == self.ev_lap["session_restart"] and tel.lap_frac > 0.7:
            self.restart_done = True
            s.lap, s.s, s.lap_t = 0, 0.0, 0.0
        if "track_switch" in ev and not self.switched and lap >= self.ev_lap["track_switch"] + 1:
            self.switched = True
            self.laps_before_switch = lap
            self.src = GenTrack(self.rnd, self.laps + 2, self.hz, self.size)
            self.src.laps_total = self.laps
            self.garage_left = int(self.hz * 6)       # new event loads: you sit in the garage first
        if getattr(self, "garage_left", 0) > 0:
            self.garage_left -= 1
            tel.active, tel.in_garage, tel.speed = False, True, 0.0
        if not ({"many_cars", "commands"} & ev) and tel.others and \
                any(1.5 < math.hypot(x - tel.pos_x, z - tel.pos_z) < 5 for x, z in tel.others):
            self.close_frames += 1
        if self.coord_mode:
            # like online RaceRoom: the car list may use other coordinates than the player data
            tel.spot_x, tel.spot_z = tel.pos_x + 500.0, -tel.pos_z + 300.0
            tel.others = [(x + 500.0, -z + 300.0) for x, z in tel.others]
            tel.pos_x += 37.0
        return tel


# ----------------------------------------------------------------------------
def run(idx, ui=True):
    sc = Scenario(idx)
    tmp = tempfile.mkdtemp(prefix=f"re_sc{idx}_")
    problems = []
    said = []
    cfg = dict(race_engineer.DEFAULT_CFG)
    cfg.update(text_only=True, sim_speed=1000.0, chatter=sc.rnd.choice(["Full", "Normal", "Essentials"]))
    v = voice.Voice(cfg, log=lambda *a: None, base_dir=tmp)
    orig_say = v.say

    def say(text, prio=1):
        if not isinstance(text, str) or not text.strip():
            problems.append(f"empty/invalid radio message: {text!r}")
        if "None" in text or "nan" in text.lower().split() or "{" in text:
            problems.append(f"bad radio text: {text}")
        said.append((prio, text))
        return orig_say(text, prio)
    v.say = say
    data = os.path.join(tmp, "data")
    e = engineer.Engineer(data, v, cfg)
    e.version = "test"
    app = ov = web = None
    if ui:
        import dashboard
        import overlay
        import web_overlay
        app = dashboard.Dashboard(e, cfg, lambda: None, data)
        ov = overlay.Overlay(e, cfg, lambda: None, master=app.root)
        app.attach_overlay(ov)
        web = web_overlay.WebOverlay(e)
    cmds = ["status", "setup", "practice", "coach", "voice", "chatter", "vol_up", "vol_down", "overlay_view",
            "overlay_reset", "summary", "rating", "spotter", "mute", "mute"]
    n = 0
    ghost_set = [False]
    slowest = [0.0]
    slow_count = [0]
    finished_at = 0
    lap_s = sc.src.L / 45.0
    limit = int(sc.hz * (lap_s * (sc.laps + 2) + 60) * 1.6) + (sc.hz * 40 if "long_wait" in sc.events else 0)
    t0 = time.time()
    while n < limit:
        n += 1
        try:
            tel = sc.read()
        except Exception:
            problems.append("SIM: " + traceback.format_exc(limit=3))
            break
        if tel == "skip":
            continue
        try:
            t1 = time.perf_counter()
            e.process(tel)
            dt = time.perf_counter() - t1
            if getattr(sc, "garage_left", 0) == 1 and e.key != (tel.track, tel.layout, tel.car_id):
                problems.append("still on the old track/car while sitting in the new garage")
            if dt > slowest[0]:
                slowest[0] = dt
            if dt > 0.030:
                slow_count[0] += 1
        except Exception:
            problems.append("ENGINE: " + traceback.format_exc())
            break
        if n % 1500 == 0 and e.profile:
            try:
                if "setup_notes" in sc.events:
                    pf = os.path.basename(e.profile.path)
                    sug = e.setup_suggestion(pf)
                    if sug and not e.pending_note:
                        e.accept_suggestion(pf, sug)
                if "practice_focus" in sc.events and e.profile.corners and e.focus is None:
                    e.set_focus(sc.rnd.choice(e.profile.corners)["id"])
            except Exception:
                problems.append("FEATURE: " + traceback.format_exc())
        if ui and n % 97 == 0:
            for name, fn in (("overlay", ov._draw), ("map", ov._draw_map), ("app", app._tick),
                             ("web", lambda: json.dumps(web._state())), ("webref", lambda: json.dumps(web._ref()))):
                try:
                    fn()
                except Exception:
                    problems.append(f"UI {name}: " + traceback.format_exc())
        if not ghost_set[0] and e.profile and e.profile.ref_time and n % 97 == 0:
            # a friend's lap (2% quicker, brakes later) to race as a ghost
            try:
                ghost_set[0] = True
                lap = e.lap_dict(os.path.basename(e.profile.path))
                lap["driver"] = "Speedy"
                lap["t"] = [x * 0.98 for x in lap["t"]]
                lap["lap_time"] *= 0.98
                e.import_lap_data(lap)
                e.set_ghost(lap)
            except Exception:
                problems.append("GHOST: " + traceback.format_exc())
        if n % 401 == 0:
            q = sc.rnd.choice(["how's my pace", "how can I catch the car in front", "how's the car behind",
                               "weather forecast", "how much fuel", "how are my tyres", "laps to go",
                               "where am I losing time", "last lap", "should I box", "setup", "position",
                               "what's the gap", "best lap", "what can I ask", "mumble"])
            try:
                ans = e.ask_text(q)
                if "don't have that right now" in ans:
                    problems.append(f"QA failed for '{q}'")
            except Exception:
                problems.append("QA: " + traceback.format_exc())
        if "commands" in sc.events and n % 701 == 0:
            try:
                e.command(sc.rnd.choice(cmds))
            except Exception:
                problems.append("COMMAND: " + traceback.format_exc())
        if tel is not None and getattr(tel, "finish_status", 0) == 1 and e.last_rating:
            finished_at = finished_at or n
            if n - finished_at > sc.hz * 3:          # a few seconds more so the last lap is saved
                break
    driving_said = len(said)                 # (messages from the app's buttons below don't count as chatter)
    # the new app window's backend: every page for every session must answer without errors
    try:
        from app_api import AppAPI
        api = AppAPI(e, e.cfg)
        H = {"Host": "localhost", "X-Token": api.token}

        def call(method, path, body=None):
            from urllib.parse import urlparse, parse_qs
            u = urlparse(path)
            code, ctype, data = api.handle(method, u.path, parse_qs(u.query), json.dumps(body).encode() if body else b"", H)
            if code != 200:
                problems.append(f"API {path}: HTTP {code}")
            if ctype == "application/json":
                res = json.loads(data)
                if isinstance(res, dict) and res.get("error") and "Pick" not in res["error"] and "Drive" not in res["error"] \
                        and "leaderboard" not in res["error"].lower():
                    problems.append(f"API {path}: {res['error']}")
                return res
            return data
        call("GET", "/api/state")
        sess = call("GET", "/api/sessions")["sessions"]
        for sx in sess[:3]:
            q = "?id=" + sx["id"]
            call("GET", "/api/session" + q)
            ch = call("GET", "/api/choices" + q)
            if ch.get("a") and ch.get("b"):
                call("GET", f"/api/compare{q}&a={ch['a']}&b={ch['b']}&analysis=1")
            call("GET", "/api/corners" + q)
            call("GET", "/api/setup" + q)
        for c in ("coach", "coach", "spotter", "spotter", "chatter", "chatter", "chatter", "voice"):
            call("POST", "/api/cmd", {"cmd": c})
        call("POST", "/api/ask", {"q": "how's my pace"})
        call("POST", "/api/settings", {"key": "ingame_pos", "value": "top-right"})
        if api.handle("GET", "/api/state", {}, b"", {"Host": "localhost"})[0] != 403:
            problems.append("API: allowed without token")
    except Exception:
        problems.append("API: " + traceback.format_exc())
    if ui:
        for tab in ("cmp", "board", "corners", "notes", "over"):
            try:
                app._show_tab(tab)
                if tab == "notes":
                    app._lock_suggestion()
                    app._show_suggestion()
                    e.ask_text("my car doesn't have that setting")
                if tab == "cmp":
                    app._draw_compare()
                    app.cmp_key = None
                    if e.session and e.session.get("laps"):
                        app._refresh_compare_choices(e.session)
                    fr = next((k for k, v in app.cmp_choices.items() if v[0] == "friend"), None)
                    if fr:
                        app.cmp_b.set(fr)
                    app._toggle_ghost()
                    app._ghost_play()
                    app.gh and app.gh.update(T=5.0)
                    app._ghost_tick()
                    app._ghost_speed()
                    for _ in range(3):
                        app._ghost_zoom(0.5)
                        app._ghost_follow()
                        app._ghost_cam()
                        app._ghost_seek(app.gh["T"] + 3.0 if app.gh else 0.0)
                    if app.gh and app.gh.get("found"):
                        app._ghost_jump(app.gh["found"][0])
                    app._ghost_seek(1e6)
                    app._ghost_debrief()
                    app._race_ghost()
                    app._race_ghost()
                    app._toggle_ghost()
            except Exception:
                problems.append(f"UI tab {tab}: " + traceback.format_exc())
    try:
        e.shutdown()
    except Exception:
        problems.append("SHUTDOWN: " + traceback.format_exc())

    # ---------------- checks ----------------
    for k, val in e.ui.items():
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            problems.append(f"ui value {k} is {val}")
    sessions = [f for f in os.listdir(os.path.join(data, "sessions")) if f.endswith(".json")] \
        if os.path.isdir(os.path.join(data, "sessions")) else []
    valid_laps = 0
    wrongly_invalid = 0
    no_reason = 0
    spoil_any = {"invalid_lap", "garage_reset", "game_closed", "pit_stop", "session_restart", "track_switch",
                 "data_spikes", "dist_glitch", "frame_drops", "pause"}
    for f in sessions:
        try:
            with open(os.path.join(data, "sessions", f), encoding="utf-8") as fh:
                s = json.load(fh)
            valid_laps += sum(1 for l in s["laps"] if l["valid"])
            if not (spoil_any & sc.events):
                wrongly_invalid += sum(1 for l in s["laps"] if not l["valid"])
            if "invalid_lap" in sc.events:
                no_reason += sum(1 for l in s["laps"] if not l["valid"] and not l.get("why"))
            for l in s["laps"]:
                if not (5 < l["time"] < 2000):
                    problems.append(f"odd lap time {l['time']}")
        except Exception:
            problems.append(f"session file {f} unreadable: " + traceback.format_exc(limit=1))
    profiles = [f for f in os.listdir(data) if f.endswith(".json") and "__car" in f]
    for f in profiles:
        try:
            with open(os.path.join(data, f), encoding="utf-8") as fh:
                p = json.load(fh)
            if p.get("ref") and not p.get("corners") and "no_positions" not in sc.events:
                problems.append(f"profile {f}: best lap but no corners found")
            for c in p.get("corners", []):
                if not (c["s0"] < c["apex"] <= c["s1"] or c["s0"] <= c["apex"] < c["s1"]):
                    problems.append(f"corner zone out of order: {c}")
        except Exception:
            problems.append(f"profile {f} unreadable")
    spoiling = {"invalid_lap", "garage_reset", "game_closed", "pit_stop", "session_restart", "track_switch"}
    expect_valid = 1 if sc.laps - 1 - len(spoiling & sc.events) >= 2 else 0
    if valid_laps < expect_valid and n >= limit:
        problems.append(f"no valid laps recorded in {sc.laps} laps")
    if wrongly_invalid:
        problems.append(f"{wrongly_invalid} clean lap(s) marked 'not counted' (line mode {sc.line_mode})")
    if "invalid_lap" in sc.events and valid_laps + no_reason == 0:
        pass
    race_done = sc.src.lap >= sc.laps and "finish_race" in sc.events and \
        not ({"practice", "qualify", "time_race", "session_restart", "track_switch"} & sc.events)
    if race_done and not e.last_rating:
        problems.append("race finished but no race rating")
    km = max(1.0, (sc.src.lap + sc.laps_before_switch + 1) * sc.src.L / 1000)
    minutes = sc.reads / sc.hz / 60                       # whole session, across track switches
    limit_pm = {"Full": 6.5, "Normal": 5.0, "Essentials": 2.5}[cfg["chatter"]]
    per_min = len([1 for p, t in said[:driving_said] if p < 3 and "racing Speedy" not in t]) / max(1.0, minutes)
    if minutes >= 3 and per_min > limit_pm and "practice_focus" not in sc.events:
        problems.append(f"too chatty: {per_min:.1f} engineer messages per minute")
    spots = len([1 for p, t in said if p == 4])
    if sc.close_frames > sc.hz * 3 and e.spotter.enabled and not any(
            t.startswith(("Car left", "Car right", "Three wide")) for p, t in said if p == 4):
        problems.append(f"spotter silent with cars alongside (coords mode {sc.coord_mode})")
    if spots / km > 6:
        problems.append(f"spotter too busy: {spots / km:.1f} calls per km")
    shutil.rmtree(tmp, ignore_errors=True)
    laps_driven = sc.src.lap + sc.laps_before_switch + 1
    if slowest[0] > 0.150 or slow_count[0] > laps_driven + 2:
        problems.append(f"slow: {slow_count[0]} readings over 30 ms, worst {slowest[0] * 1000:.0f} ms (would stutter)")
    return {"slowest_ms": round(slowest[0] * 1000, 1), "idx": idx, "events": sorted(sc.events), "hz": sc.hz, "laps": sc.laps, "len": int(sc.src.L),
            "valid_laps": valid_laps, "msgs": len(said), "secs": round(time.time() - t0, 1),
            "problems": problems}


if __name__ == "__main__":
    a = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    b = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    out = []
    for i in range(b, b + a):
        r = run(i)
        out.append(r)
        flag = "OK " if not r["problems"] else "BUG"
        print(f"{flag} #{i:02d} {r['len']:>5}m {r['laps']}L {r['hz']}Hz valid={r['valid_laps']} msgs={r['msgs']:>3} "
              f"{r['secs']:>5}s max {r['slowest_ms']:>5}ms  {','.join(r['events'])}", flush=True)
        for p in r["problems"][:3]:
            print("     ", p.strip().splitlines()[-1][:200], flush=True)
    json.dump(out, open(os.path.join(tempfile.gettempdir(), f"re_results_{b}.json"), "w"), indent=1)
