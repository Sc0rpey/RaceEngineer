"""
The race engineer brain: takes live telemetry, learns, and decides what to say.
"""
import glob
import json
import os
import re
import sys
import threading
import random
import time
from collections import deque

from learner import BIN, LapBuffer, TrackProfile, DriverProfile, corner_metrics, kmh
from setup_analyzer import SetupAnalyzer, suggest as setup_suggest, GROUP as SETUP_GROUP, GROUP_NAMES
from strategy import Strategy, say_time, tenths, CRIT, STRAT, COACH, CHAT
from race_rating import RaceRater, spoken, text_block
from spotter import Spotter
from cloud import Cloud, CloudError
import ghost as ghostlib
import radio_qa
import stt as sttlib


def fmt_time(sec):
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:06.3f}" if m >= 1 else f"{s:.3f}"


def _why_text(b):
    """Readable reason for a lap the app didn't count (when the game didn't invalidate it)."""
    names = {"pit": "in or out of the pit lane", "missed start": "the app didn't see the start of this lap",
             "no lap time": "no lap time from the game", "reset": "reset to the pits",
             "formation lap": "formation lap", "joined": "joined during the lap"}
    out = []
    for w in getattr(b, "why", []) or []:
        out.append(names.get(w, "the app missed part of this lap's data" if w.startswith("data") else w))
    return ", ".join(out) or None


class Engineer:
    def __init__(self, data_dir, voice, cfg):
        self.data_dir = data_dir
        self.voice = voice
        self.cfg = cfg
        os.makedirs(data_dir, exist_ok=True)
        self.driver = DriverProfile(data_dir)
        self.setup = SetupAnalyzer()
        self.strategy = Strategy(self.say, cfg)
        self.rater = RaceRater()
        self.spotter = Spotter(self._spot)
        self.spotter.enabled = cfg.get("spotter", True)
        self.last_rating = None
        self.pending_cmp = None
        self.focus = None
        self.session = None
        self.pending_note = None
        self.skipped_changes = set()
        self.cloud = Cloud(data_dir)
        self.cloud_status = ""
        self.driver_name = cfg.get("driver_name") or cfg.get("last_player_name") or "Me"
        self.cloud_next = time.time() + 5          # first leaderboard check shortly after start
        self.notes_after = []
        self.last_balance = {}
        self.car_names = self._load_car_names()
        self.coaching = cfg.get("coaching", True)
        self.chatter = cfg.get("chatter", "Normal")
        self.profile = None
        self.key = None
        self.buf = None
        self.last = None
        self.last_completed = None
        self.pending_lap = None
        self.lap_boundary_t = -1e9
        self.boundary_kind = None
        self.boundary_matched = True
        self.cooldown = {}
        self.last_coach_t = -1e9
        self.evaluated = set()
        self.pending_eval = {}
        self.session_laps = []
        self.session_corner_loss = {}
        self.session_invalid = []
        self.ghost = None                 # a friend's / leaderboard lap you're racing against
        self.ghost_name_key = None
        self.stt = None                   # voice questions (loaded the first time you ask)
        self.listening = False
        self.wake = None                  # "Hey Mia" listener
        self.inputs = None
        self.ghost_report = []
        self.last_event_t = {}
        self.inactive_since = None
        self.summary_given = True
        self.trace = deque(maxlen=900)
        self.map_points = []
        self.ui = {"msg": "Waiting for RaceRoom...", "status": "waiting", "setup": []}
        here = os.path.dirname(os.path.abspath(__file__))
        try:
            self.version = open(os.path.join(here, "version.txt"), encoding="utf-8").read().strip()
        except Exception:
            self.version = "?"
        upd = os.path.join(data_dir, "just_updated.txt")
        if os.path.exists(upd):
            try:
                self.ui["msg"] = f"Updated to version {self.version}. Ready when you are."
                os.remove(upd)
            except Exception:
                pass
        self.messages = deque(maxlen=8)
        self.radio_log = deque(maxlen=60)       # (time, text, priority) - the app's radio log
        self.welcomed = False

    # ------------------------------------------------------------------ talk
    # Radio levels. The spotter is never filtered (it doesn't go through here).
    CHATTER_LEVELS = ("Full", "Normal", "Essentials")
    ESSENTIAL_KEYS = {"tyrewarm", "tyrecold", "fuelshort", "fuelsave", "tyreplan", "pitwin", "pitwin0",
                      "boxfuel", "boxtyre", "boxrem", "pen", "yellow", "blue", "cut"}

    def _allowed(self, prio, key):
        level = self.chatter
        if prio >= CRIT or level == "Full":
            return True
        tel = self.last
        racing = tel is not None and tel.session_type == 2
        close = racing and (0 < tel.gap_ahead < 1.0 or 0 < tel.gap_behind < 1.0)
        if level == "Essentials":
            return key in self.ESSENTIAL_KEYS or (key or "").startswith("dmg_")
        # Normal: no small talk, and no driving tips while you're fighting with a car
        if prio == CHAT and key not in ("laptime", "lapcmp", "gaps", "invalid", "ghost"):
            return False
        if prio == COACH and close and not self.focus:
            return False
        return True

    def say(self, text, prio=COACH, key=None, cooldown=0.0):
        if not self._allowed(prio, key):
            return False
        now = self.last.t if self.last else 0.0
        if prio <= CHAT:                 # small talk: at most one every 20 seconds
            if now - getattr(self, "_last_chat", -1e9) < 20:
                return False
            self._last_chat = now
        if key is not None:
            last = self.cooldown.get(key)
            if last is not None and now - last < cooldown:
                return False
            self.cooldown[key] = now
        self.ui["msg"] = text
        self.messages.appendleft(text)
        self.radio_log.appendleft((time.strftime("%H:%M:%S"), text, prio))
        self.voice.say(text, prio)
        return True

    def cn(self, cid, short=False):
        """Corner name as you set it in the app (e.g. "Turn 5" or "Bus Stop")."""
        if self.profile:
            return self.profile.corner_label(cid, short)
        return f"T{cid}" if short else f"Turn {cid}"

    def _spot(self, text, prio):
        self.voice.say(text, prio)       # spotter calls skip the message log on the overlay

    # ------------------------------------------------------------------ main
    def process(self, tel):
        if tel is None:
            self.ui["status"] = "waiting"
            return
        self.last_prev = self.last
        self.last = tel
        if self.rater.racing and not self.rater.done and tel.finish_status == 1:
            self._race_finished(tel)
        if not tel.active:
            self._handle_inactive(tel)
            return
        self.inactive_since = None
        self.ui["status"] = "driving"

        if tel.player_name and not self.cfg.get("driver_name"):
            self.driver_name = tel.player_name
        if tel.player_name and self.cfg.get("last_player_name") != tel.player_name:
            self.cfg["last_player_name"] = tel.player_name
        if time.time() > self.cloud_next and self.cloud_enabled():
            self.cloud_next = time.time() + 600      # (the upload sets the real next time)
            self.cloud_upload()
        key = (tel.track, tel.layout, tel.car_id)
        if key != self.key or self.buf is None:
            self._new_session(tel, key)

        prev = self.last_prev if (self.last_prev and self.last_prev.active) else None
        self.spotter.update(tel)
        self.strategy.on_sample(tel)
        self.rater.on_sample(tel)
        self.setup.update(tel)
        self._detect_events(tel)

        self._lap_boundary(tel, prev)

        if self.pending_cmp:
            self._lap_comparison(tel)

        b = self.buf
        if b.await_wrap:
            # the game counted the lap a moment before we're over the line: these last
            # metres still belong to the lap that just ended
            if 0 <= tel.lap_dist < 0.5 * b.length:
                b.await_wrap = False
            else:
                if self.pending_lap:
                    self.pending_lap["buf"].add(tel)
                self._update_ui(tel, -1)
                return
        if tel.in_pitlane:
            b.pit = True
        idx = b.add(tel)
        if not tel.lap_valid and not b.invalid and tel.t - self.lap_boundary_t > 1.0:
            # (first second of a lap ignored: the game can still show the last lap's flag)
            self._lap_invalidated(tel, b, idx if idx >= 0 else int(max(0, tel.lap_dist) / BIN))
        if idx >= 0:
            self._live_coaching(tel, idx)
        self._update_ui(tel, idx)

    # ------------------------------------------------------------------ lap boundary
    def _lap_boundary(self, tel, prev):
        """A new lap starts when the game counts it OR when we cross the line, whichever
        comes first. RaceRoom doesn't always update the lap counter and the lap distance
        in the same frame, so the second signal (a frame or two later) only confirms it."""
        L = self.buf.length if self.buf else max(100.0, tel.layout_len)
        win = min(400.0, 0.3 * L)
        wrapped = False
        if prev is not None and 0 <= tel.lap_dist < win and L - win < prev.lap_dist <= L + 60:
            dt = max(0.02, tel.t - prev.t)
            moved = (L - prev.lap_dist) + tel.lap_dist
            wrapped = moved <= max(tel.speed, prev.speed, 5.0) * dt * 1.6 + 80
        recent = tel.t - self.lap_boundary_t < 6.0
        counted = self.last_completed is not None and tel.completed_laps > self.last_completed
        pl = self.pending_lap
        if counted:
            if recent and self.boundary_kind == "wrap" and not self.boundary_matched:
                self.boundary_matched = True             # we already started the lap at the line
                if pl:
                    pl["counted"] = True
                    pl["completed"] = tel.completed_laps
                    pl["both_t"] = tel.t
            else:
                self._start_lap(tel, "count", tel.completed_laps, self.last_completed)
                if wrapped or 0 <= tel.lap_dist < 0.5 * L:
                    self.boundary_matched = True
                    self.pending_lap["wrapped"] = True
                    self.pending_lap["both_t"] = tel.t
                else:
                    self.buf.await_wrap = True
        elif wrapped or (self.buf and self.buf.await_wrap and prev is not None
                         and 0 <= tel.lap_dist < win and prev.lap_dist > tel.lap_dist + 200):
            if recent and self.boundary_kind == "count" and not self.boundary_matched:
                self.boundary_matched = True
                self.buf.await_wrap = False
                if pl:
                    pl["wrapped"] = True
                    pl["both_t"] = tel.t
            elif self.last_completed is not None:
                self._start_lap(tel, "wrap", self.last_completed + 1, self.last_completed)
        elif prev and 0 <= tel.lap_dist and tel.lap_dist + 200 < prev.lap_dist <= L + 60 \
                and self.last_completed is not None and tel.completed_laps == self.last_completed:
            # jumped back (reset to pits / restart) -> this lap doesn't count
            self.buf = self._new_buffer(tel)
            self.buf.invalidate("reset")
        if tel.completed_laps >= 0 or self.last_completed is None:
            self.last_completed = tel.completed_laps
        pl = self.pending_lap
        if pl:
            done = (pl["both_t"] is not None and tel.t - pl["both_t"] > 0.4) or tel.t - pl["t"] > 3.0
            if done:
                self.pending_lap = None
                self._finish_lap(tel, pl["buf"], pl["t"], pl["completed"], pl["prev_completed"],
                                 counted=pl["counted"])

    def _start_lap(self, tel, kind, completed, prev_completed):
        if self.pending_lap:                             # two laps in a row before the first finished
            pl, self.pending_lap = self.pending_lap, None
            self._finish_lap(tel, pl["buf"], pl["t"], pl["completed"], pl["prev_completed"],
                             counted=pl["counted"])
        self.pending_lap = {"buf": self.buf, "t": tel.t, "completed": completed,
                            "prev_completed": prev_completed, "counted": kind == "count",
                            "wrapped": kind == "wrap", "both_t": None}
        self.buf = self._new_buffer(tel)
        self.lap_boundary_t = tel.t
        self.boundary_kind = kind
        self.boundary_matched = False

    # ------------------------------------------------------------------
    def _new_buffer(self, tel):
        b = LapBuffer(tel.layout_len)
        b.fuel_start = tel.fuel_left
        b.wear_start = list(tel.tire_wear)
        b.corner_loss, b.corner_time = {}, {}
        self.evaluated = set()
        self.map_points = []
        return b

    def _new_session(self, tel, key):
        if self.profile:
            self.profile.save()
        self._drop_empty_session()
        self.key = key
        car_name = self.car_names.get(str(tel.car_id), f"car {tel.car_id}")
        self.profile = TrackProfile(self.data_dir, tel.track, tel.layout, tel.car_id,
                                    car_name, tel.layout_len)
        self.buf = self._new_buffer(tel)
        # (joined mid-lap? then we didn't see this lap's start and it won't count anyway)
        self.last_completed = tel.completed_laps
        self.pending_lap = None
        self.lap_boundary_t = -1e9
        self.boundary_matched = True
        self.setup.reset()
        self.setup.locked = self.car_locks(os.path.basename(self.profile.path))
        self.strategy.reset()
        self.rater.reset()
        self.session_laps = []
        self.session_corner_loss = {}
        self.session_invalid = []
        self.pending_eval = {}
        self.summary_given = False
        self.focus = None
        self.session = {
            "id": time.strftime("%Y-%m-%d_%H-%M-%S"), "date": time.strftime("%Y-%m-%d %H:%M"),
            "track": tel.track, "layout": tel.layout, "car": car_name, "car_id": tel.car_id,
            "profile": os.path.basename(self.profile.path), "types": [], "laps": [],
            "best_before": self.profile.ref_time, "rating": None, "setup": [], "summary": "",
            "corners": len(self.profile.corners), "live": True}
        self.ui["track"] = f"{tel.track} - {tel.layout}"
        self.ui["car"] = car_name
        if getattr(tel, "livery_id", -1) > 0:
            self.session["livery_id"] = tel.livery_id
            self.profile.d["livery_id"] = tel.livery_id
        # write it straight away, so the app switches to this track + car (and its setup
        # notes) even before the first lap
        self.save_session(allow_empty=True)
        p = self.profile
        if p.ref_time:
            msg = (f"Radio check. {tel.track}, {tel.layout}. I know this one. Your best here is "
                   f"{say_time(p.ref_time)} over {p.d['laps_valid']} laps. Let's beat it.")
        else:
            msg = (f"Radio check. {tel.track}, new track for us in this car. "
                   f"Give me a few clean laps and I'll start learning your lines.")
        self.say(msg, STRAT)

    def _handle_inactive(self, tel):
        self.ui["status"] = "garage" if tel.in_garage else "paused"
        if self.inactive_since is None:
            self.inactive_since = time.time()
        # a new event loaded (other track / car) while you're still in the garage or menus:
        # wrap up the old session and switch now, not only once you drive out
        key = (tel.track, tel.layout, tel.car_id)
        if tel.track and tel.car_id > 0 and tel.layout_len > 100 and key != self.key \
                and not tel.in_menus:
            if self.key is not None and self.session_laps and not self.summary_given:
                self.summary_given = True
                self.say(self.summary_text(spoken=True), STRAT)
                self._write_session_report()
            if self.session and self.session_laps:
                self.save_session(final=True)
            self._new_session(tel, key)
            self.inactive_since = time.time()
            return
        if (not self.summary_given and self.session_laps and tel.in_garage
                and time.time() - self.inactive_since > 3):
            self.summary_given = True
            self.say(self.summary_text(spoken=True), STRAT)
            self._write_session_report()
            self.save_session(final=True)
            if self.profile and not self.pending_note:
                sug = self.setup_suggestion(os.path.basename(self.profile.path))
                if sug:
                    self.ui["suggestion"] = sug
                    self.say(f"Setup idea while you're in the garage: we have {sug['issue'].lower()}. "
                             f"{sug['change']}. Log it in the app's Setup notes and I'll tell you if it worked.", STRAT)
            if self.profile:
                self.profile.save()
            self.driver.save()
            self.setup.reset()  # setup may change in the garage

    # ------------------------------------------------------------------ events
    def _event(self, tel, kind, debounce):
        last = self.last_event_t.get(kind, -1e9)
        if tel.t - last < debounce:
            return False
        self.last_event_t[kind] = tel.t
        idx = int(tel.lap_dist / BIN)
        if self.buf:
            self.buf.events.append((idx, kind))
        self.setup.add_event(kind)
        self.rater.on_event(kind)
        return True

    def _detect_events(self, tel):
        v = tel.speed
        ts = [abs(x) for x in tel.tire_speed]
        if v > 15 and max(ts) > 1 and not tel.in_pitlane:
            if tel.brake > 0.3:
                if min(ts[0], ts[1]) < 0.8 * v:
                    self._event(tel, "lock_front", 1.5)
                elif min(ts[2], ts[3]) < 0.8 * v:
                    self._event(tel, "lock_rear", 1.5)
        if 5 < v < 70 and tel.throttle > 0.5 and max(ts) > 1.15 * v + 1.0 and tel.gear >= 1:
            self._event(tel, "spin", 1.5)
        if v > 10 and sum(1 for x in tel.tire_on_track if not x) >= 3:
            self._event(tel, "off", 3.0)

    # ------------------------------------------------------------------ coaching
    def _live_coaching(self, tel, idx):
        p = self.profile
        if self.buf.learn_queue:
            self._flush_learning(self.buf, idx=idx)
        if not p or not p.ref or not p.corners or tel.in_pitlane or self.buf.pit:
            return
        for c in p.corners:
            cid = c["id"]
            if cid in self.evaluated:
                continue
            if c["s1"] + 5 <= idx < c["s1"] + 60:
                self.evaluated.add(cid)
                b = self.buf
                if b.started_at_idx is None or b.started_at_idx > c["s0"]:
                    return
                m = corner_metrics(b.finalized_range(c["s0"] - 10, c["s1"] + 10), c, b.events)
                if not m:
                    return
                st = p.corner_stat(cid)
                prev_best, best_m = st["best"], st.get("best_metrics")
                loss = (m["time"] - prev_best) if prev_best is not None else None
                self._evaluate_previous_advice(cid, m["time"])
                clean = not m["offtrack"] and not b.invalid
                if self.focus:
                    if cid == self.focus:
                        if m["offtrack"]:
                            self.say(f"{self.cn(cid)}, off track. Reset and try again.", STRAT)
                        else:
                            self._coach_corner(tel, c, m, best_m, loss, practice=True)
                elif self.coaching and not m["offtrack"]:
                    self._coach_corner(tel, c, m, best_m, loss)
                if not m["offtrack"]:
                    # learned a bit later, once we know the lap wasn't lost right here
                    # (an invalid lap still teaches us every other corner)
                    b.learn_queue.append((c, m, loss))
                return

    def _spoiled_corners(self, b):
        """Corners whose data can't be trusted on this lap: the one where the lap was
        lost (and the next one, the line through it was probably compromised)."""
        p = self.profile
        if b.invalid_idx is None or not p or not p.corners:
            return set()
        bad = set()
        cs = p.corners
        for k, c in enumerate(cs):
            if c["s0"] - 40 <= b.invalid_idx <= c["s1"] + 40:
                bad.add(c["id"])
                if k + 1 < len(cs):
                    bad.add(cs[k + 1]["id"])
        return bad

    def _flush_learning(self, b, idx=None, final=False):
        p = self.profile
        if not p or not b.learn_queue:
            return
        keep = []
        spoiled = self._spoiled_corners(b) if b.invalid else set()
        for c, m, loss in b.learn_queue:
            if not final and idx is not None and idx < c["s1"] + 60:
                keep.append((c, m, loss))                # wait ~120 m after the corner
                continue
            cid = c["id"]
            if cid in spoiled or b.pit:
                continue
            p.learn_corner(cid, m, loss)
            p.learn_grip(m)
            if loss is not None:
                self.session_corner_loss.setdefault(cid, []).append(loss)
                b.corner_loss[cid] = round(loss, 3)
                b.corner_time[cid] = round(m["time"], 3)
        b.learn_queue = keep

    def _corner_at(self, idx):
        p = self.profile
        if not p or not p.corners:
            return None
        best = None
        for c in p.corners:
            if c["s0"] - 25 <= idx <= c["s1"] + 40:
                d = abs(idx - c["apex"])
                if best is None or d < best[0]:
                    best = (d, c)
        return best[1] if best else None

    def _side_of_line(self, tel, idx, c):
        """'inside' / 'outside' of the corner compared with the reference line, or None."""
        p = self.profile
        r = p.ref if p else None
        if not r or c is None:
            return None
        x, z = r["x"], r["z"]
        n = len(x)
        try:
            i0, i1 = max(0, idx - 3), min(n - 1, idx + 3)
            hx, hz = x[i1] - x[i0], z[i1] - z[i0]
            ox, oz = tel.pos_x - x[idx], tel.pos_z - z[idx]
            a0, a, a1 = max(0, c["apex"] - 8), c["apex"], min(n - 1, c["apex"] + 8)
            curv = (x[a] - x[a0]) * (z[a1] - z[a]) - (z[a] - z[a0]) * (x[a1] - x[a])
        except (IndexError, TypeError):
            return None
        hl = (hx * hx + hz * hz) ** 0.5
        if hl < 1e-3 or abs(curv) < 1e-6:
            return None
        off = (hx * oz - hz * ox) / hl                   # metres left(+)/right(-) of the line
        if abs(off) < 1.5:
            return None
        return "inside" if (off > 0) == (curv > 0) else "outside"

    def _lap_invalidated(self, tel, b, idx):
        """The game just took the lap away: work out where and why, tell the driver."""
        b.invalidate("cut", idx)
        c = self._corner_at(idx)
        recent = [(i, k) for i, k in b.events if idx - 60 <= i <= idx + 5]
        lock = any(k.startswith("lock") for _, k in recent)
        spin = any(k == "spin" for _, k in recent)
        off = any(k == "off" for _, k in recent) or sum(1 for w in tel.tire_on_track if not w) >= 2
        side = self._side_of_line(tel, idx, c)
        phase = None
        if c:
            phase = "entry" if idx < c["apex"] - 3 else ("exit" if idx > c["apex"] + 3 else "apex")
        p = self.profile
        fast = None
        if p and p.ref and 0 <= idx < len(p.ref["v"]) and p.ref["v"][idx]:
            dv = kmh(tel.speed) - kmh(p.ref["v"][idx])
            if dv > 6:
                fast = int(dv)
        if lock:
            short, adv = "locked up and went off", "brake a touch earlier and ease off the pedal as you turn in"
        elif spin:
            short, adv = "too much throttle, the rear stepped out", "squeeze the throttle on and wait for the steering to straighten"
        elif side == "inside" and phase != "exit":
            short, adv = "cut the inside", "turn in a little later and keep two wheels on the kerb, not over it"
        elif side == "outside" and phase == "entry":
            short, adv = "too much speed in, ran wide", "brake a bit earlier so the car makes the apex"
        elif side == "outside" or phase == "exit":
            short, adv = "ran wide on the exit", "be patient with the throttle, or brake a bit earlier so you can open the steering sooner"
        elif side == "inside":
            short, adv = "cut the exit kerb", "keep it tighter on the exit, all four wheels inside the white line"
        elif off:
            short, adv = "four wheels off", "keep at least two wheels on the track there"
        else:
            short, adv = "track limits", "keep all four wheels inside the white lines there"
        if fast and not lock and not spin and side != "inside":
            adv += f", you were {fast} k p h quicker than your reference there"
        times = 0
        if p and c:
            spots = p.d.setdefault("invalid_spots", {})
            times = spots[str(c["id"])] = spots.get(str(c["id"]), 0) + 1
        where = self.cn(c["id"]) if c else f"{int(idx * BIN)} metres into the lap"
        b.invalid_info = {"cid": c["id"] if c else None, "m": int(idx * BIN), "short": short,
                          "advice": adv, "times": times,
                          "text": f"{where}: {short}. Next time: {adv}."}
        self.ui["invalid"] = b.invalid_info["text"]
        self.session_invalid.append(c["id"] if c else None)
        if tel.session_type != 2 or not (tel.ahead_name or tel.behind_name):
            self.say(f"Lap's gone, {where}, {short}.", CHAT, "invalid", 8)

    def _evaluate_previous_advice(self, cid, corner_time):
        pend = self.pending_eval.pop(cid, None)
        if not pend:
            return
        kind, before = pend
        improved = corner_time < before - 0.03
        self.profile.record_advice_result(cid, kind, improved)
        self.driver.advice_type_result(kind, improved)

    def _apex_offset(self, c, xz):
        """How far you were from your best line at the apex: + inside (tighter), - outside (wide)."""
        p = self.profile
        r = p.ref if p else None
        if not r or not xz or not r.get("x"):
            return None
        x, z = r["x"], r["z"]
        n = len(x)
        a = c["apex"]
        if not (8 <= a < n - 8):
            return None
        hx, hz = x[a + 3] - x[a - 3], z[a + 3] - z[a - 3]
        hl = (hx * hx + hz * hz) ** 0.5
        curv = (x[a] - x[a - 8]) * (z[a + 8] - z[a]) - (z[a] - z[a - 8]) * (x[a + 8] - x[a])
        if hl < 1e-3 or abs(curv) < 1e-6:
            return None
        ox, oz = xz[0] - x[a], xz[1] - z[a]
        off = (hx * oz - hz * ox) / hl                  # + = left of the line
        if abs(off) > 25:
            return None                                 # not the same bit of track (bad data)
        return off if curv > 0 else -off                # + = towards the inside of the corner

    def _apex_call(self, c, m, best, loss, name):
        """'You missed the apex by 2 metres - you turned in 8 metres late. Turn in earlier.'"""
        if c.get("flat") or m.get("offtrack"):
            return None
        off = self._apex_offset(c, m.get("apex_xz"))
        if off is None or not best:
            return None
        lost = loss if loss is not None else 0.0

        def d(key):
            a, b = m.get(key), best.get(key)
            return None if a is None or b is None else a - b
        bp, ti, ms = d("brake_point_m"), d("turn_in_m"), d("min_speed")
        es = d("entry_speed")
        trail_lost = (best.get("trail_m") or 0) > 10 and m.get("trail_m", 0) < (best.get("trail_m") or 0) * 0.4
        if off < -1.5 and (lost > 0.03 or off < -2.5):
            miss = f"{name}, you missed the apex by {-off:.0f} metre{'s' if -off >= 1.5 else ''}"
            if bp is not None and bp > 6 or (es is not None and es > 5):
                why = (f"you braked {bp:.0f} metres later than your best and carried too much speed in"
                       if bp is not None and bp > 6 else f"you came in {es:.0f} k p h faster than your best")
                fix = "Brake a touch earlier so the car can turn"
                kind = "apex_late_brake"
            elif ti is not None and ti > 6:
                why, fix = f"you turned in {ti:.0f} metres too late", "Turn in a bit earlier"
                kind = "apex_late_turn"
            elif trail_lost:
                why = "you were off the brakes before you turned in, so the front had no grip"
                fix = "Keep a little brake on as you turn in and trail it off to the apex"
                kind = "apex_trail"
            elif ti is not None and ti < -6:
                why, fix = f"you turned in {-ti:.0f} metres early and the car drifted wide", "Wait a moment longer, then turn in"
                kind = "apex_early_turn"
            else:
                why, fix = "the car ran wide mid-corner", "Look for the apex earlier and be patient with the throttle"
                kind = "apex_wide"
            return (0.55 + max(0.0, lost), kind, f"{miss}, {why}. {fix}.")
        if off > 2.0 and lost > 0.05 and (d("exit_speed") or 0) < -3:
            if ti is not None and ti < -5:
                why = f"you turned in {-ti:.0f} metres early, so you apexed too early and the exit suffered"
            else:
                why = "you apexed too early and had to wait for the throttle"
            return (0.45 + lost, "apex_early", f"{name}, {why}. Turn in a bit later, aim for a later apex.")
        if ms is not None and ms < -4 and trail_lost and lost > 0.05:
            return (0.4 + lost, "trail", f"{name}, you released the brake before turning in and lost "
                                         f"{-ms:.0f} k p h at the apex. Trail brake into the corner.")
        return None

    def _coach_corner(self, tel, c, m, best, loss, practice=False):
        """best = how you drove this corner on your fastest pass through it."""
        cid = c["id"]
        name = self.cn(cid)
        t = tel.t
        p = self.profile
        cands = []   # (score, kind, text)

        def d(key):
            if not best:
                return None
            a, b = m.get(key), best.get(key)
            if a is None or b is None:
                return None
            return a - b

        # --- things that are always worth a call -------------------------
        if m["front_lockups"]:
            cands.append((0.45, "lockup", f"Lock-up into {name}. Ease the brake pressure at the end of the braking zone."))
        elif m["lockups"]:
            cands.append((0.4, "lockup", f"Rear lock-up into {name}. Be gentler on the initial brake application."))
        if m["wheelspin"]:
            cands.append((0.35, "spin", f"Wheelspin out of {name}. Be more progressive with the throttle."))
        if c.get("flat") and (best is None or (best.get("brake_point_m") is None and best.get("lift_point_m") is None)):
            if m.get("brake_point_m") is not None:
                cands.append((0.5, "flat_brake", f"{name} is flat out. You touched the brakes there, keep your foot in."))
            elif m.get("lift_point_m") is not None:
                cands.append((0.4, "flat_lift", f"{name} is flat out. You lifted, trust the grip and stay on the power."))
        if m["coast_m"] > 25 and not c.get("flat"):
            cands.append((0.1 + m["coast_m"] / 200, "coast",
                          f"{name}, you're coasting about {m['coast_m']:.0f} metres. Go straight from brake to throttle."))
        if m["throttle_lifts"]:
            cands.append((0.2, "hesitation", f"{name}, you lifted on the exit. Once you're on the power, commit to it."))

        # --- grip potential: is there grip you are not using? -------------
        cap = p.grip_cap(m["min_speed"])
        if cap and m.get("apex_lat") and m["min_speed"] > 40:
            use = m["apex_lat"] / cap
            if use < 0.85:
                cands.append(((1 - use) * 1.6, "grip_potential", random.choice([
                    f"{name}, you're only using {use * 100:.0f} percent of the grip at the apex. Carry more minimum speed.",
                    f"{name}, there's more grip there. Roll more speed into the apex, the car can take it.",
                ])))
        dcap = p.decel_cap()
        if dcap and m.get("decel_peak") and m["entry_speed"] - m["min_speed"] > 30:
            use = m["decel_peak"] / dcap
            if use < 0.8:
                cands.append(((1 - use) * 1.2, "brake_harder",
                              f"{name}, your braking is soft, {use * 100:.0f} percent of the car's max. Brake later and harder."))

        # --- the line: did you hit the apex, and if not, why? -------------
        line = self._apex_call(c, m, best, loss, name)
        if line:
            cands.append(line)

        # --- compared with your best pass through this corner -------------
        if loss is not None and loss > self.cfg["coach_min_loss"]:
            bp, ms, on = d("brake_point_m"), d("min_speed"), d("throttle_on_m")
            ex, co = d("exit_speed"), d("coast_m")
            if bp is not None and bp < -8 and (ms is None or ms < 2):
                cands.append((min(0.5, -bp / 60) + loss, "brake_later", random.choice([
                    f"{name}, you braked {-bp:.0f} metres earlier than your best there. Brake later.",
                    f"{name}, braking point is {-bp:.0f} metres early. Trust the car, brake later.",
                ])))
            if bp is not None and bp > 8 and ms is not None and ms < -3:
                cands.append((loss + 0.2, "brake_too_late",
                              f"{name}, you braked too late and scrubbed {(-ms):.0f} k p h. A touch earlier and release smoothly."))
            elif ms is not None and ms < -3:
                cands.append((loss + (-ms) / 25, "carry_speed", random.choice([
                    f"{name}, minimum speed {(-ms):.0f} k p h down on your best. Carry more speed in, release the brake earlier.",
                    f"{name}, you're over-slowing, {(-ms):.0f} k p h down at the apex. Let it roll.",
                ])))
            if ms is not None and ms > 3 and ex is not None and ex < -3:
                cands.append((loss + 0.15, "overdrive",
                              f"{name}, too much speed in and the exit suffered. Slow in, fast out."))
            if on is not None and on > 10:
                cands.append((loss + min(0.4, on / 80), "throttle_earlier",
                              f"{name}, you can pick up the throttle {on:.0f} metres earlier."))
            if ex is not None and ex < -4 and not (ms is not None and ms > 3):
                cands.append((loss + (-ex) / 30, "exit",
                              f"{name}, exit speed {(-ex):.0f} k p h down. Open the steering earlier, use all the road."))
            if co is not None and co > 15 and m["coast_m"] <= 25:
                cands.append((loss + co / 150, "coast",
                              f"{name}, you're coasting more than on your best lap. Brake to throttle, no gap."))
        elif loss is not None and loss < -0.05:
            cands.append((0.05, "praise", random.choice([
                f"Nice, {name} was your best yet. Keep doing that.",
                f"Good job through {name}, {tenths(loss)} quicker than ever.",
            ])))

        if practice:
            st = self.profile.corner_stat(cid)
            best_t = st["best"]
            head = f"{name}, {m['time']:.2f}"
            if best_t is not None:
                head += (", new best through there." if m["time"] < best_t
                         else f", best is {best_t:.2f}.")
            else:
                head += "."
            head += f" Min speed {m['min_speed']:.0f}."
            tip = ""
            real = [x for x in cands if x[1] != "praise"]
            if real:
                real.sort(reverse=True)
                tip = real[0][2]
                if tip.startswith(name + ", "):
                    tip = tip[len(name) + 2:]
                    tip = tip[0].upper() + tip[1:]
                self.pending_eval[cid] = (real[0][1], m["time"])
            elif loss is not None and loss <= 0.03:
                tip = "Good one, do it again."
            self.say((head + " " + tip).strip(), STRAT)
            return
        if not cands:
            return
        # learning: favour the kind of advice that has made you faster before
        scored = []
        for score, kind, text in cands:
            w = self.profile.advice_score(cid, kind) * (0.5 + self.driver.advice_type_score(kind))
            scored.append((score * w, kind, text))
        scored.sort(reverse=True)
        score, kind, text = scored[0]

        if kind == "praise":
            if t - self.cooldown.get("praise", -1e9) < 90:
                return
            self.cooldown["praise"] = t
        elif t - self.last_coach_t < self.cfg["coach_gap_s"]:
            return
        if self.say(text, COACH, f"corner{cid}{kind}", self.cfg["same_advice_cooldown_s"]):
            self.last_coach_t = t
            if kind != "praise":
                self.pending_eval[cid] = (kind, m["time"])

    # ------------------------------------------------------------------ laps
    def _finish_lap(self, tel, b, t_done, completed, prev_completed, counted=True):
        # counted=False: we crossed the line but the game never counted the lap, so its
        # "previous lap time" still belongs to the lap before -> use our own timing
        lap_time = tel.lap_time_previous if (counted and tel.lap_time_previous > 0) else None
        if lap_time is None:
            ts = [x for x in b.data["t"] if x is not None and x > 0]
            if ts and b.coverage() > 0.93:
                lap_time = max(ts) + (tel.t - t_done)
        cov = b.coverage()
        why = []                                   # why it doesn't count (for the log + app)
        if b.invalid:
            why.append(b.invalid_reason or "invalid")
        if b.pit:
            why.append("pit")
        if b.started_at_idx is None or b.started_at_idx >= 25:
            why.append("missed start")
        if lap_time is None or lap_time <= 10:
            why.append("no lap time")
        if tel.session_type == 2 and tel.session_phase in (1, 2, 3, 4):
            why.append("formation lap")             # race not started yet (grid / formation / countdown)
            # (practice and qualifying: RaceRoom's phase isn't reliable there, so it's ignored)
        if cov <= 0.85:
            why.append(f"data {int(cov * 100)}%")
        valid = not why
        b.why = why
        print(f"[lap] {completed}: {lap_time if lap_time else '--'}  "
              f"{'VALID' if valid else 'not counted: ' + ', '.join(why)}  "
              f"(start bin {b.started_at_idx}, data {cov:.0%}, counted by game: {counted})")
        p = self.profile
        fuel_used = (b.fuel_start - tel.fuel_left) if (b.fuel_start is not None and b.fuel_start >= 0) else None
        wear_used = None
        if b.wear_start and min(b.wear_start) > 0:
            wear_used = max(b.wear_start[i] - tel.tire_wear[i] for i in range(4))
        self.strategy.on_lap(tel, lap_time if valid else None, valid, fuel_used, wear_used, b.pit)
        self.rater.on_lap(lap_time, valid)
        self.setup.lap_done()
        partial = b.started_at_idx is None or b.started_at_idx > 25 or cov < 0.6
        if lap_time is None or b.pit or partial:
            self._refresh_setup()
            return
        p.add_lap_time(lap_time, valid)
        self.session_laps.append((lap_time, valid))
        self.driver.d["laps"] += 1

        lap = b.finalized() if cov > 0.9 else None
        if lap:
            # global style learning (habits across all tracks)
            for c in p.corners:
                m = corner_metrics(lap, c, b.events)
                if m:
                    self.driver.learn("coast_m", m["coast_m"])
                    self.driver.learn("trail_m", m["trail_m"])
                    self.driver.learn("throttle_lifts", m["throttle_lifts"])

        self._lap_msgs = []
        self._lap_msgs_queue = []
        hold = tel.session_type == 2 and bool(tel.ahead_name or tel.behind_name)
        old_best = p.ref_time
        if valid and lap and (old_best is None or lap_time < old_best):
            p.set_reference(lap, lap_time)
            if getattr(tel, "livery_id", -1) > 0:
                p.d["ref"]["livery_id"] = tel.livery_id      # the car's look, for the leaderboard
            if self.cloud_enabled():
                self.cloud_upload()
            if old_best is None:
                self._lap_say(f"Lap time {say_time(lap_time)}. That's our first reference lap, "
                         f"I've found {len(p.corners)} corners. Now let's go faster.", STRAT)
            else:
                self._lap_say(random.choice([
                    f"Purple! New personal best, {say_time(lap_time)}, {tenths(old_best - lap_time)} quicker.",
                    f"Great lap! {say_time(lap_time)}, new best by {tenths(old_best - lap_time)}.",
                ]), STRAT)
        elif valid and (old_best is None or lap_time < old_best):
            self._lap_say(f"Lap time {say_time(lap_time)}. I missed a bit of that lap's data, "
                          f"so the next clean one becomes our reference.", CHAT, "laptime", 5)
        elif valid:
            delta = lap_time - old_best
            text = f"{say_time(lap_time)}, {tenths(delta)} off your best."
            worst = self._worst_corner_this_lap()
            if worst and worst[1] > 0.12:
                text += f" Most time lost in {self.cn(worst[0])}, {tenths(worst[1])}."
            self._lap_say(text, CHAT, "laptime", 5)
        else:
            info = b.invalid_info
            if info:
                text = f"{say_time(lap_time)}, not counted. "
                if info.get("cid"):
                    text += f"Next time in {self.cn(info['cid'])}, {info['advice']}."
                else:
                    text += f"Next time, {info['advice']}."
                if info.get("times", 0) >= 3 and info.get("cid"):
                    text += f" That's {info['times']} laps lost there now."
            else:
                text = f"{say_time(lap_time)}, lap not counted."
            self._lap_say(text, CHAT, "laptime", 5)
            if lap and p.d["ref"] is None and b.invalid_reason == "cut" and not b.pit:
                # no clean lap yet: still use this one to map the corners, so coaching can start
                p.set_reference(lap, lap_time, provisional=True)
                if p.corners:
                    self._lap_say(f"I've used it to map the track anyway, {len(p.corners)} corners. "
                                  f"Give me a clean one for a proper reference.", CHAT, "laptime", 5)
        self._flush_learning(b, final=True)

        if lap and not b.pit:
            self._ghost_lap(lap, lap_time)
        self._record_lap(tel, b, lap_time, valid, lap)
        if valid:
            self._check_setup_note(lap_time)
        new_best = valid and (old_best is None or lap_time < old_best)
        if lap_time < 45 and not new_best and tel.completed_laps % 3 != 0:
            hold = False                         # short track: lap call only every third lap
            self._lap_msgs_queue = []
        if hold:
            self.pending_cmp = {"t": tel.t, "lap": lap_time, "behind": tel.behind_name,
                                "behind_laps": tel.behind_laps, "intro": " ".join(self._lap_msgs)}
        else:
            for text, prio, key in self._lap_msgs_queue:
                self.say(text, prio, key, 5)
        self._lap_msgs_queue = []

        if len(self.session_laps) % 5 == 0:
            p.save()
            self.driver.save()
        self._refresh_setup()

    # ------------------------------------------------------------------ corner names
    def _profile_file(self, profile_file):
        return os.path.join(self.data_dir, profile_file)

    def set_corner_names(self, profile_file, names):
        """names: {corner id: "5" / "Bus Stop" / ""} - saved for that track + car."""
        if self.profile and os.path.basename(self.profile.path) == profile_file:
            for cid, nm in names.items():
                self.profile.set_corner_name(cid, nm)
            self.profile.save()
            return True
        path = self._profile_file(profile_file)
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            cn = d.setdefault("corner_names", {})
            for cid, nm in names.items():
                cn[str(cid)] = nm.strip()
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(d, f, separators=(",", ":"))
            os.replace(path + ".tmp", path)
            return True
        except Exception as ex:
            print("[corners] could not save names:", ex)
            return False

    # ------------------------------------------------------------------ share laps with friends
    LAP_FORMAT = "race-engineer-lap"

    def export_best_lap(self, profile_file, dest_path):
        """Writes your best lap on that track + car to a small file you can send a friend."""
        lap = self.lap_dict(profile_file)
        with open(dest_path, "w", encoding="utf-8") as f:
            json.dump(lap, f, separators=(",", ":"))
        return lap

    def lap_dict(self, profile_file, save=True):
        if save and self.profile and os.path.basename(self.profile.path) == profile_file:
            self.profile.save()
        with open(self._profile_file(profile_file), "r", encoding="utf-8") as f:
            d = json.load(f)
        r = d.get("ref")
        if not r:
            raise ValueError("No clean lap on this track and car yet.")
        lap = {"format": self.LAP_FORMAT, "version": 1, "driver": self.driver_name,
               "track": d["track"], "layout": d["layout"], "car": d.get("car_name"), "car_id": d.get("car_id"),
               "lap_time": r["lap_time"], "date": r.get("date"), "bin": BIN * 2,
               "v": [round(x * 3.6, 1) for x in r["v"][::2]], "thr": r["thr"][::2], "brk": r["brk"][::2],
               "steer": r["steer"][::2], "t": r["t"][::2], "gear": r["gear"][::2],
               "x": [round(v, 1) for v in r["x"][::2]], "z": [round(v, 1) for v in r["z"][::2]]}
        liv = r.get("livery_id") or d.get("livery_id")
        if liv:
            lap["livery_id"] = int(liv)
        return lap

    # ------------------------------------------------------------------ ghost
    def set_ghost(self, lap):
        """Race against someone's lap (shared-lap dict) - None switches it off."""
        if not lap:
            self.ghost = None
            self.ui["ghost_name"] = None
            return None
        self.ghost = ghostlib.Ghost(lap, str(lap.get("driver") or "Ghost")[:30], lap.get("lap_time"))
        self.ghost_report = []
        if self.ghost_active():
            self.say(f"Okay, racing {self.ghost.name}'s {say_time(self.ghost.lap_time)} now. "
                     f"I'll tell you where you lose time to them.", STRAT)
        return self.ghost

    def ghost_active(self):
        g, p = self.ghost, self.profile
        return bool(g and p and (g.track, g.layout) == (p.d.get("track"), p.d.get("layout")))

    def _ghost_lap(self, lap, lap_time):
        if not self.ghost_active() or not self.profile.corners:
            return
        g = self.ghost
        mine = ghostlib.Ghost({"bin": BIN, "v": [x * 3.6 for x in lap["v"]], "thr": lap["thr"],
                               "brk": lap["brk"], "t": lap["t"]}, "You", lap_time)
        found = ghostlib.analyse(mine, g, self.profile.corners, label=lambda cid: self.cn(cid))
        self.ghost_report = ghostlib.summary(found, mine, g, "You", g.name)
        self.ui["ghost_report"] = self.ghost_report
        diff = lap_time - g.lap_time
        if diff <= 0:
            self._ghost_say(f"That beats {g.name}'s lap by {tenths(-diff)}!")
            return
        worst = next((f for f in found if f["total"] > 0.05), None)
        text = f"Against {g.name}, {tenths(diff)} down."
        if worst:
            text += f" Most of it in {worst['label']}, {tenths(worst['total'])}."
            why = ghostlib.reason_sentence(worst, g.name).replace(" m ", " metres ").replace("km/h", "k p h")
            if why:
                text += f" {why} Next time: {ghostlib.advice(worst, g.name)}."
        self._ghost_say(text)

    def _ghost_say(self, text):
        # one radio call: tacked onto the lap time message when there is one
        q = self._lap_msgs_queue
        if q:
            q[-1] = (q[-1][0] + " " + text, q[-1][1], q[-1][2])
            self._lap_msgs.append(text)
        else:
            self._lap_say(text, CHAT, "ghost", 5)

    # ------------------------------------------------------------------ online leaderboard
    def cloud_enabled(self):
        return bool(self.cfg.get("share_online")) and self.cloud.available

    def cloud_upload(self, profile_files=None, done=None, force=False):
        """Makes sure the leaderboard has your best lap on every track + car (only if you switched
        sharing on). Remembers what got through, so anything that failed (no internet, game
        closed mid-upload, lap set before you joined...) is simply sent again next time."""
        if not self.cloud_enabled():
            return
        name = self.driver_name
        if not name or name == "Me":
            self.cloud_status = "Drive once so I know your RaceRoom name"
            return
        if getattr(self, "_cloud_busy", False):
            self._cloud_again = True
            self._cloud_again_force = force or getattr(self, "_cloud_again_force", False)
            return
        self._cloud_busy, self._cloud_again, self._cloud_again_force = True, False, False
        if self.profile and self.profile.ref_time:
            self.profile.save()
        files = profile_files or [os.path.basename(p) for p in glob.glob(os.path.join(self.data_dir, "*__car*.json"))]
        state_path = os.path.join(self.data_dir, "cloud_sync.json")

        def work():
            try:
                try:
                    with open(state_path, "r", encoding="utf-8") as f:
                        state = json.load(f)
                except Exception:
                    state = {}
                sent = failed = 0
                problem = None
                report = []                              # one line per track, shown by "Re-send my laps"
                for pf in files:
                    try:
                        with open(self._profile_file(pf), "r", encoding="utf-8") as f:
                            r = (json.load(f).get("ref") or {})
                    except Exception:
                        continue
                    if not r or r.get("provisional") or not r.get("lap_time"):
                        if r and r.get("provisional"):
                            report.append(f"{pf.split('__')[0].replace('_', ' ')}: no clean lap yet")
                        continue                         # no clean lap here yet
                    mark = [name, round(float(r["lap_time"]), 3)]
                    if not force and state.get(pf) == mark:
                        continue                         # already online
                    try:
                        lap = self.lap_dict(pf, save=False)    # (saved before this thread started)
                        res = self.cloud.submit(name, lap, getattr(self, "version", ""))
                    except CloudError as ex:
                        failed += 1
                        problem = f"Upload failed, I'll retry: {ex}"[:140]
                        report.append(f"{pf.split('__')[0].replace('_', ' ')}: FAILED - {ex}"[:200])
                        print(f"[cloud] {pf}: {ex}")
                        if "no connection" in str(ex):
                            break
                        continue
                    except Exception as ex:
                        print(f"[cloud] {pf}: {ex}")
                        continue
                    print(f"[cloud] {lap['track']} / {lap['layout']} {lap['lap_time']:.3f} -> {res}")
                    report.append(f"{lap['track']} / {lap['layout']} ({lap.get('car') or 'car'}) "
                                  f"{lap['lap_time']:.3f}: " + {"ok": "uploaded",
                                                                  "name_taken": "NOT uploaded - this name is "
                                                                  "registered to another PC"}.get(res, str(res)))
                    if res == "name_taken":
                        problem = (f"The name '{name}' is already used on the leaderboard by another PC - "
                                   f"set your own name under Settings")
                        break
                    state[pf] = mark
                    sent += 1
                try:
                    with open(state_path + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(state, f)
                    os.replace(state_path + ".tmp", state_path)
                except OSError:
                    pass
                self.cloud_report = (time.time(), name, report)
                online = sum(1 for v in state.values() if v and v[0] == name)
                self.cloud_status = problem or (f"Online as {name} - {online} best lap{'s' if online != 1 else ''} "
                                                f"on the leaderboard" + (f" ({sent} just sent)" if sent else ""))
            finally:
                self._cloud_busy = False
                self.cloud_next = time.time() + (120 if problem and "retry" in (problem or "") else 600)
            if done:
                done()
            if self._cloud_again:
                self.cloud_upload(force=self._cloud_again_force)
        threading.Thread(target=work, daemon=True).start()

    def cloud_forget_sync(self):
        try:
            os.remove(os.path.join(self.data_dir, "cloud_sync.json"))
        except OSError:
            pass

    def import_lap(self, src_path):
        with open(src_path, "r", encoding="utf-8") as f:
            lap = json.load(f)
        return self.import_lap_data(lap)

    def import_lap_data(self, lap):
        need = ("track", "layout", "lap_time", "v", "thr", "brk", "t")
        if lap.get("format") != self.LAP_FORMAT or not all(k in lap for k in need):
            raise ValueError("That isn't a Race Engineer lap file.")
        if not (isinstance(lap["v"], list) and len(lap["v"]) == len(lap["t"]) and len(lap["v"]) > 50):
            raise ValueError("The lap file is damaged.")
        lap["driver"] = str(lap.get("driver") or "Friend")[:30]
        folder = os.path.join(self.data_dir, "friends")
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9]+", "_", f"{lap['driver']}_{lap['track']}_{lap['layout']}_{lap.get('car_id', '')}")
        with open(os.path.join(folder, safe[:80] + ".json"), "w", encoding="utf-8") as f:
            json.dump(lap, f, separators=(",", ":"))
        return lap

    def friend_laps(self, track, layout):
        out = []
        for p in glob.glob(os.path.join(self.data_dir, "friends", "*.json")):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    lap = json.load(f)
            except Exception:
                continue
            if lap.get("track") == track and lap.get("layout") == layout:
                lap["_path"] = p
                out.append(lap)
        return sorted(out, key=lambda l: l["lap_time"])

    # ------------------------------------------------------------------ setup notes
    def notes_path(self):
        return os.path.join(self.data_dir, "setup_notes.json")

    def load_notes(self):
        try:
            with open(self.notes_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_notes(self, notes):
        with open(self.notes_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(notes, f, indent=1)
        os.replace(self.notes_path() + ".tmp", self.notes_path())

    def _baseline(self, profile_file):
        """Typical pace before a change: median of the best 3 clean laps of the latest session."""
        laps = []
        if self.profile and os.path.basename(self.profile.path) == profile_file:
            laps = [lt for lt, ok in self.session_laps if ok]
        if len(laps) < 3:
            folder = os.path.join(self.data_dir, "sessions")
            for p in sorted(glob.glob(os.path.join(folder, "*.json")), reverse=True):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        s = json.load(f)
                except Exception:
                    continue
                if s.get("profile") == profile_file:
                    v = [l["time"] for l in s["laps"] if l["valid"]]
                    if len(v) >= 3:
                        laps = v
                        break
        if len(laps) < 3:
            here = [lt for lt, ok in self.session_laps if ok] if (
                self.profile and os.path.basename(self.profile.path) == profile_file) else []
            return min(here) if here else None
        return sorted(laps)[1]

    def setup_suggestion(self, profile_file):
        """The engineer's next setup idea for this track + car (one change), or None."""
        recs = []
        if self.profile and os.path.basename(self.profile.path) == profile_file and self.setup.laps >= 2:
            recs = self.setup.recommendations()
        else:
            for p in sorted(glob.glob(os.path.join(self.data_dir, "sessions", "*.json")), reverse=True):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        s = json.load(f)
                except Exception:
                    continue
                if s.get("profile") == profile_file and s.get("setup"):
                    recs = [tuple(r) for r in s["setup"]]
                    break
        history = list(self.load_notes().get(profile_file, []))
        history += [{"change_key": k, "delta": 1.0} for k in self.skipped_changes]
        sug = setup_suggest(recs, history, self.car_locks(profile_file))
        self.last_suggestion = (profile_file, sug) if sug else None
        return sug

    # settings a car doesn't have (you tell the engineer once, per car)
    def _car_settings_path(self):
        return os.path.join(self.data_dir, "car_settings.json")

    def _car_of(self, profile_file):
        m = re.search(r"__car(-?\d+)", profile_file or "")
        return m.group(1) if m else None

    def car_locks(self, profile_file):
        car = self._car_of(profile_file)
        try:
            with open(self._car_settings_path(), "r", encoding="utf-8") as f:
                return set(json.load(f).get(car, {}).get("locked", []))
        except Exception:
            return set()

    def set_car_lock(self, profile_file, group, locked=True):
        car = self._car_of(profile_file)
        if car is None:
            return
        try:
            with open(self._car_settings_path(), "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            d = {}
        entry = d.setdefault(car, {"locked": []})
        cur = set(entry.get("locked", []))
        cur = (cur | {group}) if locked else (cur - {group} if group else set())
        entry["locked"] = sorted(cur)
        if self.profile and self._car_of(os.path.basename(self.profile.path)) == car:
            entry["car"] = self.profile.d.get("car_name")
            self.setup.locked = set(cur)
        with open(self._car_settings_path(), "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)

    def lock_suggestion(self, profile_file, sug):
        """'My car doesn't have that setting' -> never suggest that part of the setup for this car."""
        group = SETUP_GROUP.get(sug["change_key"])
        if group:
            self.set_car_lock(profile_file, group)
        return GROUP_NAMES.get(group, group)

    def skip_suggestion(self, change_key):
        self.skipped_changes.add(change_key)

    def accept_suggestion(self, profile_file, sug):
        text = f"{sug['change']}  (engineer's idea for: {sug['issue'].lower()})"
        return self.add_setup_note(profile_file, text, change_key=sug["change_key"])

    def add_setup_note(self, profile_file, text, label="", change_key=None):
        text = text.strip()
        if not text:
            return None
        notes = self.load_notes()
        for old in notes.get(profile_file, []):      # a newer change replaces any test still running
            if old.get("result") is None:
                old["result"] = "Not tested - another change came after it."
                old["untested"] = True
        note = {"date": time.strftime("%Y-%m-%d %H:%M"), "note": text, "label": label,
                "baseline": self._baseline(profile_file), "balance_before": dict(self.last_balance),
                "result": None, "change_key": change_key}
        notes.setdefault(profile_file, []).append(note)
        self._save_notes(notes)
        self.pending_note = (profile_file, len(notes[profile_file]) - 1)
        self.notes_after = []
        self.setup.reset()          # judge the car's balance fresh after the change
        self.say(f"Setup change noted: {text}. Give me three clean laps and I'll tell you if it helped.", CRIT)
        return note

    def _check_setup_note(self, lap_time):
        if not self.pending_note or not self.profile:
            return
        pf, idx = self.pending_note
        if os.path.basename(self.profile.path) != pf:
            return
        self.notes_after.append(lap_time)
        if len(self.notes_after) < 3:
            return
        notes = self.load_notes()
        try:
            note = notes[pf][idx]
        except (KeyError, IndexError):
            self.pending_note = None
            return
        new = sorted(self.notes_after)[1]
        base = note.get("baseline")
        parts = []
        if base:
            d = new - base
            note["delta"] = round(d, 3)
            if d < -0.1:
                parts.append(f"That setup change worked, about {tenths(d)} a lap quicker.")
            elif d > 0.1:
                parts.append(f"That setup change cost us about {tenths(d)} a lap. Think about going back.")
            else:
                parts.append("No real difference in lap time from that setup change.")
        else:
            parts.append(f"With the new setup your typical lap is {say_time(new)}.")
        bal_now = {k: v[0] for k, v in self.setup.balance().items()}
        before = note.get("balance_before") or {}
        for ph in ("entry", "mid", "exit"):
            b, a = before.get(ph), bal_now.get(ph)
            if b in ("understeer", "oversteer") and a == "neutral":
                parts.append(f"The {ph} {b} is gone.")
            elif a in ("understeer", "oversteer") and b != a and b is not None:
                parts.append(f"Watch out, now there's {ph} {a}.")
        note["result"] = " ".join(parts)
        note["after"] = round(new, 3)
        self._save_notes(notes)
        self.pending_note = None
        self.say(note["result"], STRAT)

    # ------------------------------------------------------------------ session file (for the app)
    SESSION_NAMES = {0: "Practice", 1: "Qualifying", 2: "Race", 3: "Warmup"}

    def _record_lap(self, tel, b, lap_time, valid, lap=None):
        s = self.session
        if not s:
            return
        st = self.SESSION_NAMES.get(tel.session_type, "Session")
        if st not in s["types"]:
            s["types"].append(st)
        n = len(s["laps"]) + 1
        has_trace = False
        if b.coverage() > 0.9:
            folder = os.path.join(self.data_dir, "sessions", s["id"])
            path = os.path.join(folder, f"lap_{n}.json")

            def build_and_write(b=b, folder=folder, path=path, ready=lap):
                # the finished lap's buffer isn't touched any more, so this can run in the
                # background and the driving isn't held up on long tracks
                try:
                    lap = ready or b.finalized()
                    step = 2                      # every 4 metres
                    trace = {"bin": BIN * step,
                             "v": [round(x * 3.6, 1) for x in lap["v"][::step]],
                             "thr": [round(x, 2) for x in lap["thr"][::step]],
                             "brk": [round(x, 2) for x in lap["brk"][::step]],
                             "steer": [round(x, 2) for x in lap["steer"][::step]],
                             "t": [round(x, 3) for x in lap["t"][::step]],
                             "gear": [int(x) for x in lap["gear"][::step]],
                             "x": [round(x, 1) for x in lap["x"][::step]],
                             "z": [round(x, 1) for x in lap["z"][::step]]}
                    os.makedirs(folder, exist_ok=True)
                    with open(path + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(trace, f, separators=(",", ":"))
                    os.replace(path + ".tmp", path)
                except Exception as ex:
                    print("[session] lap trace not saved:", ex)
            threading.Thread(target=build_and_write, daemon=True).start()
            has_trace = True
        s["laps"].append({"n": n, "trace": has_trace, "time": round(lap_time, 3), "valid": bool(valid),
                          "pos": tel.position, "type": st, "corners": dict(b.corner_loss),
                          "corner_times": dict(b.corner_time),
                          "why": None if valid else ((b.invalid_info or {}).get("text") or _why_text(b)),
                          "fuel": round(tel.fuel_left, 2) if tel.fuel_left >= 0 else None,
                          "tyre": round(min(tel.tire_wear), 3) if min(tel.tire_wear) > 0 else None})
        self.save_session()

    def _drop_empty_session(self):
        """A session where you never finished a lap isn't kept."""
        s = self.session
        if s and not s["laps"]:
            try:
                os.remove(os.path.join(self.data_dir, "sessions", s["id"] + ".json"))
            except OSError:
                pass

    def save_session(self, final=False, allow_empty=False):
        s = self.session
        if not s or not (s["laps"] or allow_empty):
            return
        try:
            s["setup"] = [list(r) for r in self.setup.recommendations()]
            s["summary"] = self.summary_text()
            s["live"] = not final
            folder = os.path.join(self.data_dir, "sessions")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, s["id"] + ".json")
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(s, f)
            os.replace(path + ".tmp", path)
        except Exception as ex:
            print("[session] save failed:", ex)

    def set_focus(self, cid):
        """Practice mode: only coach this corner (None = normal coaching)."""
        self.focus = cid
        self.ui["focus"] = cid
        if cid:
            self.say(f"Practice mode, {self.cn(cid)}. I'll only talk about {self.cn(cid)}, "
                     f"with your time through it every lap.", CRIT)
        else:
            self.say("Practice mode off. Back to normal coaching.", CRIT)

    def _lap_say(self, text, prio=CHAT, key=None, cooldown=0.0):
        self._lap_msgs.append(text)
        self._lap_msgs_queue.append((text, prio, key))

    def _lap_comparison(self, tel):
        """After your lap: your time vs the last lap of the cars ahead and behind."""
        pc = self.pending_cmp
        waited = tel.t - pc["t"]
        behind_done = (tel.behind_name != pc["behind"] or tel.behind_laps > pc["behind_laps"]
                       or not tel.behind_name)
        limit = min(15.0, max(3.0, (tel.gap_behind if tel.gap_behind > 0 else 0) + 2.5))
        if not behind_done and waited < limit:
            return
        self.pending_cmp = None
        me = pc["lap"]
        parts, shown = [], [f"You {fmt_time(me)}"]

        def short(name):
            name = name.encode("ascii", "ignore").decode().strip()
            bits = name.split()
            return bits[-1] if bits else "him"

        if tel.ahead_name and tel.ahead_last > 0:
            d = me - tel.ahead_last
            who = short(tel.ahead_name)
            if abs(d) < 0.05:
                parts.append(f"Car ahead, {who}, did {say_time(tel.ahead_last)}, same pace.")
            elif d < 0:
                parts.append(f"Car ahead, {who}, did {say_time(tel.ahead_last)}. You were {tenths(d)} quicker.")
            else:
                parts.append(f"Car ahead, {who}, did {say_time(tel.ahead_last)}. He was {tenths(d)} quicker.")
            shown.insert(0, f"Ahead {fmt_time(tel.ahead_last)}")
        if tel.behind_name and tel.behind_last > 0 and tel.behind_laps > pc["behind_laps"]:
            d = me - tel.behind_last
            who = short(tel.behind_name)
            if abs(d) < 0.05:
                parts.append(f"Behind, {who}, {say_time(tel.behind_last)}, same pace.")
            elif d < 0:
                parts.append(f"Behind, {who}, {say_time(tel.behind_last)}. You pulled {tenths(d)} on him.")
            else:
                parts.append(f"Behind, {who}, {say_time(tel.behind_last)}. He was {tenths(d)} quicker.")
            shown.append(f"Behind {fmt_time(tel.behind_last)}")
        intro = pc.get("intro", "")
        if parts:
            self.ui["cmp"] = "   ".join(shown)
        if parts or intro:
            self.say((intro + " " + " ".join(parts)).strip(), STRAT, "lapcmp", 3)

    def _worst_corner_this_lap(self):
        worst = None
        for cid, losses in self.session_corner_loss.items():
            if losses and (worst is None or losses[-1] > worst[1]):
                worst = (cid, losses[-1])
        return worst

    def _refresh_setup(self):
        self.ui["setup"] = self.setup.recommendations()
        bal = self.setup.balance()
        if bal:
            self.last_balance = {k: v[0] for k, v in bal.items()}

    # ------------------------------------------------------------------ reports
    def opportunities(self, n=3):
        """Corners with the most average time to find (learned over all your laps)."""
        if not self.profile:
            return []
        out = []
        for cid, st in self.profile.d["corner_stats"].items():
            if st.get("loss_ema") is not None and st["n"] >= 2:
                out.append((st["loss_ema"], int(cid), self.profile.corner_consistency(cid)))
        out.sort(reverse=True)
        return out[:n]

    def summary_text(self, spoken=False):
        valid = [lt for lt, ok in self.session_laps if ok]
        parts = []
        if valid:
            parts.append(f"Session done. {len(valid)} clean laps, best {say_time(min(valid))}.")
            if len(valid) >= 3:
                s = sorted(valid)[: max(3, len(valid) // 2)]
                spread = s[-1] - s[0]
                parts.append(f"Your laps were within {tenths(spread)} of each other." if spread < 1
                             else f"Consistency needs work, laps spread over {spread:.1f} seconds.")
        lost = getattr(self, "session_invalid", [])
        if len(lost) >= 2:
            spots = [c for c in lost if c]
            top = max(set(spots), key=spots.count) if spots else None
            txt = f"{len(lost)} laps lost to track limits"
            if top and spots.count(top) >= 2:
                txt += f", {spots.count(top)} of them in {self.cn(top)}"
            parts.append(txt + ".")
        opp = [o for o in self.opportunities(2) if o[0] > 0.03]
        if opp:
            parts.append("The most time to find is in " +
                         " and ".join(f"{self.cn(cid)}, about {tenths(l)}" for l, cid, _ in opp) + ".")
        style = self.driver.d["style"]
        if style.get("coast_m", 0) > 12:
            parts.append("General habit: you coast between brake and throttle. Overlap them more.")
        recs = [r for r in self.setup.recommendations() if r[0] >= 2]
        if recs:
            parts.append(f"Setup: {recs[0][1]}. {recs[0][2]}")
        return " ".join(parts) or "No clean laps to report."

    def _write_session_report(self):
        try:
            os.makedirs(os.path.join(self.data_dir, "sessions"), exist_ok=True)
            name = time.strftime("%Y-%m-%d_%H-%M") + ".txt"
            p = self.profile
            lines = [f"Session report {time.strftime('%Y-%m-%d %H:%M')}",
                     f"Track: {p.d['track']} - {p.d['layout']}   Car: {p.d['car_name']}", ""]
            lines += [f"Lap {i + 1}: {say_time(lt)}{'' if ok else '  (invalid)'}"
                      for i, (lt, ok) in enumerate(self.session_laps)]
            lines += ["", "Corners (avg time lost vs your best lap, consistency):"]
            for cid, st in sorted(p.d["corner_stats"].items(), key=lambda kv: int(kv[0])):
                if st.get("loss_ema") is None:
                    continue
                cons = p.corner_consistency(cid)
                mm = st["metrics"]
                lines.append(f"  {self.cn(int(cid)):<12}: loss {st['loss_ema']:+.2f}s  "
                             f"+/-{(cons or 0):.2f}s  min speed {mm.get('min_speed', 0):.0f} km/h  "
                             f"coast {mm.get('coast_m', 0):.0f} m")
            lines += ["", "Setup suggestions:"]
            lines += [f"  - {a}: {b}" for _, a, b in self.setup.recommendations()]
            lines += ["", "Engineer summary:", "  " + self.summary_text()]
            with open(os.path.join(self.data_dir, "sessions", name), "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except Exception as e:
            print("[report] failed:", e)

    def _race_finished(self, tel):
        p = self.profile
        r = self.rater.finish(tel, p.ref_time if p else None, self.opportunities(3), self.driver.d["style"],
                              label=self.cn)
        self.last_rating = r
        self.ui["rating"] = text_block(r)
        if self.session:
            self.session["rating"] = r
            self.save_session()
        self.say("Chequered flag. " + spoken(r), CRIT)
        try:
            os.makedirs(os.path.join(self.data_dir, "sessions"), exist_ok=True)
            name = time.strftime("%Y-%m-%d_%H-%M") + "_race_rating.txt"
            head = f"{p.d['track']} - {p.d['layout']}   {p.d['car_name']}\n\n" if p else ""
            with open(os.path.join(self.data_dir, "sessions", name), "w", encoding="utf-8") as f:
                f.write(head + text_block(r))
            hist = self.driver.d.setdefault("race_ratings", [])
            hist[:] = [h for h in hist if h.get("scale") == 100]
            hist.append({"date": time.strftime("%Y-%m-%d"), "scale": 100, "overall": r["overall"],
                         **r["scores"]})
            if len(hist) >= 2:
                diff = hist[-1]["overall"] - sum(h["overall"] for h in hist[-6:-1]) / len(hist[-6:-1])
                if abs(diff) >= 3:
                    self.say(("That's better than your recent races, up " if diff > 0 else
                              "A bit below your recent races, down ") + f"{abs(diff):.0f} points.", STRAT)
            self.driver.save()
        except Exception as ex:
            print("[rating] save failed:", ex)

    # ------------------------------------------------------------------ commands
    def command(self, cmd):
        tel = self.last
        if cmd == "status" and tel:
            text = self.strategy.status_text(tel)
            opp = self.opportunities(1)
            if opp and opp[0][0] > 0.05:
                text += f" Focus on {self.cn(opp[0][1])}, that's where the most time is."
            self.say(text, CRIT)
        elif cmd == "setup" and self.profile and self.setup.laps >= 2 and \
                self.setup_suggestion(os.path.basename(self.profile.path)):
            self._refresh_setup()
            sug = self.setup_suggestion(os.path.basename(self.profile.path))
            self.say(f"Setup idea: {sug['issue']}. {sug['change']}. Log it in the app when you've done it.", CRIT)
        elif cmd == "setup":
            self._refresh_setup()
            recs = self.ui["setup"]
            if recs:
                text = " ".join(f"{r[1]}. {r[2]}" for r in recs[:2])
                self.say(text, CRIT)
        elif cmd == "coach":
            self.coaching = not self.coaching
            self.say("Corner coaching on." if self.coaching else "Okay, I'll keep quiet on the corners.", CRIT)
        elif cmd == "mute":
            self.voice.muted = not self.voice.muted
            self.ui["msg"] = "Voice muted" if self.voice.muted else "Voice on"
            if not self.voice.muted:
                self.say("Radio back on.", CRIT)
        elif cmd == "summary":
            self.say(self.summary_text(spoken=True), CRIT)
        elif cmd == "practice":
            corners = [c["id"] for c in self.profile.corners] if self.profile else []
            if not corners:
                self.say("I need a clean lap first to find the corners.", CRIT)
                return
            nxt = corners[0] if self.focus is None else next((c for c in corners if c > self.focus), None)
            self.set_focus(nxt)
        elif cmd == "ingame_toggle":
            self.cfg["ingame_visible"] = not self.cfg.get("ingame_visible", True)
            self.ui["msg"] = "In-game overlay " + ("on" if self.cfg["ingame_visible"] else "hidden")
        elif cmd == "overlay_reset":
            self.ui["overlay_cmd"] = "reset"
            self.ui["msg"] = "Overlay back to live telemetry."
        elif cmd == "overlay_view":
            self.ui["overlay_cmd"] = "cycle"
        elif cmd in ("vol_up", "vol_down"):
            cur = int(self.cfg.get("voice_volume", 100))
            new = self.voice.set_volume(cur + (10 if cmd == "vol_up" else -10))
            self.ui["msg"] = f"Radio volume {new}%"
            self.say(f"Volume {new} percent.", CRIT)
        elif cmd == "chatter":
            lv = self.CHATTER_LEVELS
            self.chatter = lv[(lv.index(self.chatter) + 1) % len(lv) if self.chatter in lv else 1]
            self.cfg["chatter"] = self.chatter
            self.say({"Full": "Full radio. I'll tell you everything.",
                      "Normal": "Normal radio. Tips and the important stuff, quiet when you're racing someone.",
                      "Essentials": "Essentials only. Pit calls, flags, fuel and tyres. Spotter stays on."}
                     [self.chatter], CRIT)
        elif cmd == "spotter":
            self.spotter.enabled = not self.spotter.enabled
            self.cfg["spotter"] = self.spotter.enabled
            self.say("Spotter on." if self.spotter.enabled else "Spotter off.", CRIT)
        elif cmd == "voice":
            p = self.voice.next_preset()
            self.ui["voice"] = p[0]
            self.say(p[5], CRIT)
        elif cmd == "ask":
            self.ask()
        elif cmd == "rating":
            if self.last_rating:
                self.say(spoken(self.last_rating), CRIT)
            else:
                self.say("No race finished yet, the rating comes at the chequered flag.", CRIT)

    # ------------------------------------------------------------------ voice questions
    def ask_text(self, text):
        """A question typed in the app (or heard on the radio): the engineer answers out loud."""
        reply = radio_qa.answer(self, text)
        self.ui["msg"] = f"You: {text}"
        self.say(reply, CRIT)
        return reply

    def _get_stt(self):
        if self.stt is None:
            self.stt = sttlib.STT(os.path.join(self.voice.base_dir, "voices"), log=print)
        return self.stt

    def start_wake(self, stt=None, mic=None):
        """Say "Hey <engineer name>" and ask - no button needed. Runs offline, like push-to-talk."""
        if self.wake is not None:
            return self.wake
        if stt is None:
            if sys.platform != "win32" or self.cfg.get("text_only"):
                return None
            stt = self._get_stt()
        self.wake = sttlib.WakeListener(
            stt, self.voice.preset_name, self._wake_question, radio_qa.VOCAB,
            on_wake=self._beep, busy=lambda: self.listening or getattr(self.voice, "speaking", False),
            enabled=lambda: bool(self.cfg.get("wake_word", True)), mic=mic).start()
        if self.cfg.get("wake_word", True):
            self._prepare_wake()
        return self.wake

    def _prepare_wake(self):
        st = self.stt
        if st is None or st.state in ("ready", "downloading"):
            return
        first = not st.installed()
        st.ensure(on_ready=(lambda: self.say(f"Radio's set up. Say hey {self.wake_name()} and ask me anything.", CRIT))
                  if first else None)

    def wake_name(self):
        n = self.voice.preset_name()
        return "engineer" if n.lower() == "my voice" else n

    def _beep(self):
        try:
            import winsound
            winsound.Beep(880, 90)
        except Exception:
            pass
        self.ui["msg"] = "Listening..."

    def _wake_question(self, text):
        if not text:
            self.say("Say again, I didn't catch that.", CRIT)
            return
        print(f"[voice-in] wake word question: '{text}'")
        self.ask_text(text)

    def ask(self):
        """Push-to-talk: listen for one question, then answer it."""
        if self.listening:
            return
        st = self._get_stt()
        if st.state == "error":
            self.say("Sorry, voice questions don't work on this PC: " + st.error[:80], CRIT)
            st.state = "off"
            return
        if st.state != "ready":
            first = not st.installed()
            st.ensure(on_ready=(lambda: self.say("Radio's set up. Push the button and ask me.", CRIT)) if first else None)
            if first:
                self.say("Setting up voice questions, that's a one-time download of about 55 megabytes. "
                         "I'll tell you when it's ready.", CRIT)
                return
            for _ in range(60):                       # already downloaded: loading takes a moment
                if st.state != "downloading":
                    break
                time.sleep(0.05)
            if st.state != "ready":
                return

        def work():
            self.listening = True
            self.ui["msg"] = "Listening..."
            try:
                try:
                    import winsound
                    winsound.Beep(880, 90)
                except Exception:
                    pass
                text = st.recognize(sttlib.mic_chunks(6.0), radio_qa.VOCAB)
            except Exception as ex:
                print("[voice-in]", ex)
                self.say("I can't hear you, check your microphone.", CRIT)
                return
            finally:
                self.listening = False
            print(f"[voice-in] heard: '{text}'")
            if not text.strip():
                self.say("Say again, I didn't catch that.", CRIT)
                return
            self.ask_text(text)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ ui
    def _update_ui(self, tel, idx):
        p = self.profile
        rt = rb = None
        if p and p.ref and 0 <= idx < len(p.ref["thr"]):
            rt, rb = p.ref["thr"][idx], p.ref["brk"][idx]
        self.trace.append((tel.t, tel.throttle, tel.brake, tel.speed, rt, rb, tel.steer))
        if idx >= 0 and (not self.map_points or idx - self.map_points[-1][0] >= 3):
            col = "b" if tel.brake > 0.1 else ("t" if tel.throttle > 0.9 else ("p" if tel.throttle > 0.1 else "c"))
            self.map_points.append((idx, tel.pos_x, tel.pos_z, col))
        corner = None
        if p and p.corners and idx >= 0:
            for c in p.corners:
                if c["s0"] <= idx <= c["s1"]:
                    corner = c
                    break
        ui = self.ui
        ui["speed"] = kmh(tel.speed)
        ui["gear"] = tel.gear
        ui["delta"] = tel.delta_best
        ui["corner"] = corner["id"] if corner else None
        ui["corner_label"] = self.cn(corner["id"], short=True) if corner else None
        ui["x"], ui["z"] = tel.pos_x, tel.pos_z
        ui["ref_min"] = None
        if corner and p.ref:
            ui["ref_min"] = kmh(min(p.ref["v"][corner["s0"]:corner["s1"] + 1]))
        ui["fuel_laps"] = self.strategy.fuel_laps(tel)
        ui["tyre"] = min(tel.tire_wear) if min(tel.tire_wear) > 0 else None
        ui["lap"] = tel.completed_laps + 1
        ui["laps_total"] = tel.number_of_laps
        ui["coaching"] = self.coaching
        ui["muted"] = self.voice.muted
        g = self.ghost if self.ghost_active() else None
        ui["ghost_name"] = g.name if g else None
        ui["ghost_xy"] = ui["ghost_gap"] = None
        if g and idx >= 0 and tel.lap_time_current > 0 and self.buf.started_at_idx is not None \
                and self.buf.started_at_idx < 25:
            gi = g.idx_at_time(tel.lap_time_current)
            if g.x and g.z:
                ui["ghost_xy"] = (g.value_at(g.x, gi), g.value_at(g.z, gi))
            ui["ghost_gap"] = round(tel.lap_time_current - g.time_at_dist(idx * BIN), 2)

    def ref_map(self):
        p = self.profile
        if not p or not p.ref:
            return None
        return p.ref["x"], p.ref["z"]

    def _load_car_names(self):
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "r3e-data.json")
        names = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                cars = data.get("cars", {})
                for k, v in cars.items():
                    if isinstance(v, dict):
                        names[str(v.get("Id", k))] = v.get("Name") or v.get("CarName") or str(k)
            except Exception:
                pass
        return names

    def shutdown(self):
        try:
            self.voice.shutdown()
        except Exception:
            pass
        self.save_session(final=True)
        self._drop_empty_session()
        if self.profile:
            self.profile.save()
        self.driver.save()
