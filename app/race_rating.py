"""
Post-race rating: pace, consistency, racecraft (overtakes, defending,
attacking), clean racing and race management, each out of 10, plus tips.
"""
import statistics as stats

WEIGHTS = {"pace": 0.25, "consistency": 0.15, "racecraft": 0.25, "clean": 0.20, "management": 0.15}
LABELS = {"pace": "Pace", "consistency": "Consistency", "racecraft": "Racecraft",
          "clean": "Clean racing", "management": "Race management"}


def clamp(x, lo=0.0, hi=10.0):
    return max(lo, min(hi, x))


class RaceRater:
    def __init__(self):
        self.reset()

    def reset(self):
        self.racing = False
        self.done = False
        self.start_pos = None
        self.pos_after_lap1 = None
        self.prev = None
        self.overtakes = 0
        self.lost_on_track = 0
        self.lost_in_pits = 0
        self.attack_time = 0.0
        self.defend_time = 0.0
        self.attacks = []      # (duration, success)
        self.defences = []     # (duration, held)
        self._att = None       # [start_t, pos]
        self._def = None
        self.contacts = 0
        self.offtracks = 0
        self.lockups = 0
        self.cut_warnings = 0
        self.penalties = 0
        self.incident_points = 0
        self.lap_times = []    # (time, valid)
        self.others_pit_t = -1e9
        self.self_pit_t = -1e9
        self.ran_dry = False
        self.best_leader = None
        self.positions = []

    # ------------------------------------------------------------------
    def on_sample(self, tel):
        if tel.session_type != 2:
            return
        if not self.racing:
            if tel.session_phase == 5 and tel.position > 0:
                self.reset()
                self.racing = True
                self.start_pos = tel.position
                self.prev = tel
            return
        if self.done or tel.session_phase != 5:
            return
        p = self.prev
        self.prev = tel
        dt = min(0.5, max(0.0, tel.t - p.t))
        if tel.in_pitlane:
            self.self_pit_t = tel.t
        if tel.others_in_pit > p.others_in_pit:
            self.others_pit_t = tel.t
        if tel.best_leader_class > 0:
            self.best_leader = tel.best_leader_class

        # positions
        if p.position > 0 and tel.position > 0 and tel.position != p.position:
            diff = p.position - tel.position
            recent_self_pit = tel.t - self.self_pit_t < 25
            recent_other_pit = tel.t - self.others_pit_t < 40
            if diff > 0 and not recent_self_pit:
                if not recent_other_pit or (0 < tel.gap_behind < 1.5):
                    self.overtakes += diff
                    if self._att:
                        self.attacks.append((tel.t - self._att[0], True))
                        self._att = None
            elif diff < 0:
                if recent_self_pit:
                    self.lost_in_pits += -diff
                else:
                    self.lost_on_track += -diff
                    if self._def:
                        self.defences.append((tel.t - self._def[0], False))
                        self._def = None
        if tel.completed_laps == 1 and self.pos_after_lap1 is None:
            self.pos_after_lap1 = tel.position

        # battles (only on track)
        if not tel.in_pitlane:
            if 0 < tel.gap_ahead < 1.0:
                self.attack_time += dt
                if not self._att:
                    self._att = [tel.t, tel.position]
            elif self._att and (tel.gap_ahead > 1.6 or tel.gap_ahead <= 0):
                if tel.t - self._att[0] > 5:
                    self.attacks.append((tel.t - self._att[0], False))
                self._att = None
            if 0 < tel.gap_behind < 1.0:
                self.defend_time += dt
                if not self._def:
                    self._def = [tel.t, tel.position]
            elif self._def and (tel.gap_behind > 1.6 or tel.gap_behind <= 0):
                if tel.t - self._def[0] > 5:
                    self.defences.append((tel.t - self._def[0], True))
                self._def = None

        # incidents
        for now, before in ((tel.damage_aero, p.damage_aero), (tel.damage_susp, p.damage_susp)):
            if 0 <= now < before - 0.03:
                self.contacts += 1
                break
        if tel.cut_warnings > p.cut_warnings >= 0:
            self.cut_warnings += tel.cut_warnings - p.cut_warnings
        if tel.num_penalties > p.num_penalties >= 0:
            self.penalties += tel.num_penalties - p.num_penalties
        if tel.incident_points > p.incident_points >= 0:
            self.incident_points += tel.incident_points - p.incident_points
        if tel.fuel_use_active != 0 and 0 <= tel.fuel_left < 0.05 and tel.speed > 5:
            self.ran_dry = True

    def on_event(self, kind):
        if not self.racing or self.done:
            return
        if kind == "off":
            self.offtracks += 1
        elif kind.startswith("lock"):
            self.lockups += 1

    def on_lap(self, lap_time, valid):
        if self.racing and not self.done and lap_time and lap_time > 0:
            self.lap_times.append((lap_time, valid))

    # ------------------------------------------------------------------
    def finish(self, tel, personal_best, opportunities, style, label=lambda c: f"Turn {c}"):
        self.done = True
        for ep, lst in ((self._att, self.attacks), (self._def, self.defences)):
            if ep and tel.t - ep[0] > 5:
                lst.append((tel.t - ep[0], lst is self.defences))
        finish_pos = tel.position
        laps = [t for t, ok in self.lap_times]
        racing_laps = laps[1:] if len(laps) > 2 else laps   # lap 1 is the start
        clean_laps = sorted(racing_laps)[: max(1, int(len(racing_laps) * 0.8))] if racing_laps else []
        s, notes, tips = {}, [], []

        # ---- pace ----
        best_race = min(laps) if laps else None
        med = stats.median(clean_laps) if clean_laps else None
        ref = personal_best or best_race
        if med and ref:
            gap = (med / ref - 1) * 100
            s["pace"] = clamp(10 - (gap - 0.5) * 2.2)
            notes.append(f"Race pace {gap:.1f}% off your best lap here.")
        if best_race and self.best_leader and self.best_leader > 0:
            g2 = (best_race / self.best_leader - 1) * 100
            leader_score = clamp(10 - g2 * 2.0)
            s["pace"] = (s.get("pace", leader_score) + leader_score) / 2
            notes.append(f"Your fastest lap was {g2:.1f}% off the class's fastest.")
        s.setdefault("pace", 5.0)

        # ---- consistency ----
        if len(clean_laps) >= 3:
            sd = stats.pstdev(clean_laps)
            s["consistency"] = clamp(10 - (sd - 0.2) * 7.5)
            notes.append(f"Lap-to-lap spread {sd:.2f} seconds.")
        else:
            s["consistency"] = 5.0

        # ---- racecraft ----
        def_n = len(self.defences)
        def_held = sum(1 for _, ok in self.defences if ok)
        att_n = len(self.attacks)
        att_won = sum(1 for _, ok in self.attacks if ok)
        rc = 5.5 + min(3.0, self.overtakes * 1.0) - self.lost_on_track * 0.8 - self.contacts * 1.5
        if def_n:
            rc += (def_held / def_n - 0.5) * 3
        if att_n:
            rc += (att_won / att_n - 0.4) * 2
        if not (def_n or att_n or self.overtakes or self.lost_on_track):
            rc = 6.0
            notes.append("Hardly any wheel-to-wheel racing this time.")
        s["racecraft"] = clamp(rc)
        notes.append(f"{self.overtakes} overtake{'s' if self.overtakes != 1 else ''}, "
                     f"{self.lost_on_track} place{'s' if self.lost_on_track != 1 else ''} lost on track, "
                     f"defended {def_held} of {def_n} attacks, converted {att_won} of {att_n} attacks.")

        # ---- clean racing ----
        cl = 10 - 2.0 * self.contacts - 0.7 * self.cut_warnings - 3.0 * self.penalties \
            - 0.6 * self.offtracks - 0.3 * self.incident_points
        s["clean"] = clamp(cl)
        if self.contacts or self.penalties or self.cut_warnings or self.offtracks:
            notes.append(f"{self.contacts} contact{'s' if self.contacts != 1 else ''}, "
                         f"{self.offtracks} off-track{'s' if self.offtracks != 1 else ''}, "
                         f"{self.cut_warnings} track limit warning{'s' if self.cut_warnings != 1 else ''}, "
                         f"{self.penalties} penalt{'ies' if self.penalties != 1 else 'y'}.")

        # ---- race management ----
        gained = (self.start_pos - finish_pos) if (self.start_pos and finish_pos > 0) else 0
        mg = 6.0 + gained * 0.7 - (3.0 if self.ran_dry else 0) - self.lost_in_pits * 0.3
        if self.pos_after_lap1 and self.start_pos:
            start_gain = self.start_pos - self.pos_after_lap1
            mg += clamp(start_gain * 0.5, -1.5, 1.5)
            notes.append(f"Start: P{self.start_pos} to P{self.pos_after_lap1} after lap 1.")
        s["management"] = clamp(mg)
        if self.ran_dry:
            notes.append("We ran out of fuel.")

        # each category out of 20, together out of 100
        pts = {k: round(s[k] * 2) for k in WEIGHTS}
        overall = sum(pts.values())

        # ---- tips: from the weakest areas ----
        order = sorted(s, key=lambda k: s[k])
        for k in order:
            if s[k] >= 7.5 or len(tips) >= 4:
                continue
            if k == "pace":
                if opportunities:
                    l, cid, _ = opportunities[0]
                    tips.append(f"Pace: most time is in {label(cid)} (about {l:.2f}s a lap). "
                                f"Do a practice run focusing only on that corner.")
                else:
                    tips.append("Pace: practise alone and chase your best lap; aim for race laps within 1% of it.")
            elif k == "consistency":
                tips.append("Consistency: drive at 98% - same braking markers every lap. "
                            "Consistent laps beat one hero lap in a race.")
            elif k == "racecraft":
                if def_n and def_held < def_n:
                    tips.append("Defending: cover the inside before the braking zone, one move only, "
                                "and brake a touch earlier to get a better exit.")
                elif att_n and att_won < att_n:
                    tips.append("Attacking: set up the pass a corner early - get a better exit to be "
                                "alongside at the next braking zone instead of diving late.")
                elif self.contacts:
                    tips.append("Racecraft: leave a car's width in battles and don't turn in on a car "
                                "that's alongside.")
                else:
                    tips.append("Racecraft: look further ahead in traffic and plan passes a corner early.")
            elif k == "clean":
                if self.penalties or self.cut_warnings:
                    tips.append("Clean racing: respect track limits - give it 30 cm of margin on exits.")
                elif self.contacts:
                    tips.append("Clean racing: in the first laps brake earlier than usual - most contacts "
                                "happen there.")
                else:
                    tips.append("Clean racing: fewer off-tracks - drive at 9/10 when you're under pressure.")
            elif k == "management":
                if self.ran_dry:
                    tips.append("Race management: listen to fuel calls and lift and coast early when we're marginal.")
                elif self.pos_after_lap1 and self.start_pos and self.pos_after_lap1 > self.start_pos:
                    tips.append("Starts: practise race starts and stay out of trouble in turn 1 - "
                                "positions lost there are hard to win back.")
                else:
                    tips.append("Race management: think about tyre and fuel over the whole race, "
                                "not just the next lap.")
        if style.get("coast_m", 0) > 12 and len(tips) < 5:
            tips.append("Driving habit: you coast between brake and throttle - overlap them, "
                        "trail off the brake into the apex.")
        if len(tips) < 3 and opportunities and not any(t.startswith("Pace") for t in tips):
            l, cid, _ = opportunities[0]
            if l > 0.08:
                tips.append(f"Next step for pace: {label(cid)} is where you lose the most (about {l:.2f}s a lap).")
        if not tips:
            tips.append("Great race. Next step: start further up the grid - work on qualifying pace.")

        return {"overall": overall, "scores": pts, "notes": notes, "tips": tips,
                "start": self.start_pos, "finish": finish_pos, "best": best_race}


def grade(x):
    for limit, g in ((90, "A+"), (80, "A"), (70, "B"), (60, "C"), (50, "D")):
        if x >= limit:
            return g
    return "E"


def spoken(r):
    s = r["scores"]
    txt = (f"Race rating: {r['overall']} out of 100. "
           + ", ".join(f"{LABELS[k]} {s[k]} out of 20" for k in WEIGHTS) + ". ")
    if r["start"] and r["finish"] and r["finish"] > 0:
        txt += f"Started P{r['start']}, finished P{r['finish']}. "
    if r["tips"]:
        txt += "Main thing to work on: " + r["tips"][0]
    return txt


def text_block(r):
    s = r["scores"]
    lines = [f"RACE RATING  {r['overall']}/100  ({grade(r['overall'])})", ""]
    for k in WEIGHTS:
        bar = "#" * s[k] + "." * (20 - s[k])
        lines.append(f"  {LABELS[k]:<16} {bar}  {s[k]:>2}/20")
    lines += ["", "What happened:"] + [f"  - {n}" for n in r["notes"]]
    lines += ["", "To become a better driver:"] + [f"  {i + 1}. {t}" for i, t in enumerate(r["tips"])]
    return "\n".join(lines)
