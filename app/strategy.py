"""
Race strategy: fuel, tyres, pit calls, pit window, flags, penalties, damage, gaps.
"""
import math

CRIT, STRAT, COACH, CHAT = 3, 2, 1, 0


def say_time(sec):
    if sec is None or sec <= 0:
        return "no time"
    m, s = divmod(sec, 60)
    return f"{int(m)} {s:04.1f}" if m >= 1 else f"{s:.1f}"


def tenths(x):
    x = abs(x)
    if x < 0.95:
        n = max(1, round(x * 10))
        return "a tenth" if n == 1 else f"{n} tenths"
    return f"{x:.1f} seconds"


class Strategy:
    def __init__(self, say, cfg):
        self.say = say
        self.cfg = cfg
        self.reset()

    def reset(self):
        self.fuel_hist = []
        self.wear_hist = []
        self.lap_times = []
        self.prev = None
        self.box_reason = None
        self.box_called_lap = -99
        self.wear_called = set()
        self.last_gap_report_lap = -99
        self.last_fuel_report_lap = -99
        self.last_temp_lap = -99
        self.gap_hist = []
        self.pit_exit_t = None
        self.tyre_warn_lap = -99
        self.warm_watch = False
        self.warm_start_t = None

    # ------------------------------------------------------------------
    def avg_lap(self):
        if not self.lap_times:
            return None
        recent = sorted(self.lap_times[-5:])
        return recent[len(recent) // 2]

    def fuel_per_lap(self, tel):
        if self.fuel_hist:
            last = self.fuel_hist[-3:]
            return max(last) * 0.6 + (sum(last) / len(last)) * 0.4
        return tel.fuel_per_lap if tel.fuel_per_lap > 0 else None

    def wear_per_lap(self):
        if not self.wear_hist:
            return None
        last = self.wear_hist[-3:]
        return sum(last) / len(last)

    def laps_remaining(self, tel):
        if tel.session_type != 2:
            return None
        if tel.number_of_laps > 0:
            return max(0.0, tel.number_of_laps - tel.completed_laps - tel.lap_frac)
        avg = self.avg_lap()
        if tel.time_remaining > 0 and avg:
            laps = math.ceil(tel.time_remaining / avg + tel.lap_frac) - tel.lap_frac
            if tel.session_length_format == 2:
                laps += 1
            return max(0.0, laps)
        return None

    def fuel_laps(self, tel):
        fpl = self.fuel_per_lap(tel)
        if tel.fuel_left < 0 or not fpl or fpl <= 0:
            return None
        return tel.fuel_left / fpl

    def tyre_laps(self, tel):
        wpl = self.wear_per_lap()
        if not wpl or wpl <= 0.0005 or tel.tire_wear_active == 0:
            return None
        worst = min(tel.tire_wear)
        return max(0.0, (worst - self.cfg["tyre_wear_pit_level"]) / wpl)

    # ------------------------------------------------------------------
    @staticmethod
    def tyre_window(tel):
        """(average tyre temperature, temperature where they're ready) or None."""
        temps = [sum(x) / 3 for x in tel.tire_temp]
        opt = [o for o in tel.tire_temp_opt if o > 0]
        if min(temps) <= 0 or not opt:
            return None
        o = sum(opt) / len(opt)
        cold = [c for c in tel.tire_temp_cold if c > 0]
        ready = max(cold and (sum(cold) / len(cold) + (o - sum(cold) / len(cold)) * 0.75) or 0, o - 12)
        return sum(temps) / 4, min(temps), ready

    def _tyre_warmup(self, tel, p):
        if tel.session_type != 2:
            return
        started = tel.session_phase == 5 and p.session_phase in (3, 4)
        if started or (p.in_pitlane and not tel.in_pitlane):
            win = self.tyre_window(tel)
            if win:
                avg, low, ready = win
                self.warm_watch = True
                self.warm_start_t = tel.t
                if low < ready:
                    self.say(f"Tyres are cold, {avg:.0f} degrees. Build them up, I'll tell you when to push.",
                             STRAT, "tyrecold", 20)
                else:
                    self.warm_watch = False
        if self.warm_watch and tel.speed > 15 and not tel.in_pitlane:
            win = self.tyre_window(tel)
            if win and win[1] >= win[2]:
                self.warm_watch = False
                self.say(f"Tyres are in the window now, {win[0]:.0f} degrees. You're good to push.",
                         STRAT, "tyrewarm", 20)
            elif self.warm_start_t is not None and tel.t - self.warm_start_t > 240:
                self.warm_watch = False

    def on_sample(self, tel):
        p = self.prev
        self.prev = tel
        if p is None or not tel.active:
            return
        self._tyre_warmup(tel, p)
        # flags
        if tel.flag_yellow == 1 and p.flag_yellow != 1:
            self.say("Yellow flag ahead, careful. No overtaking.", CRIT, "yellow", 10)
        if tel.flag_blue == 1 and p.flag_blue != 1:
            self.say("Blue flag. Faster car behind, let him by.", CRIT, "blue", 25)
        if tel.flag_black_white == 4 and p.flag_black_white != 4:
            self.say("Track limits warning. Keep it inside the white lines.", CRIT, "cut", 20)
        if tel.cut_warnings > p.cut_warnings >= 0:
            self.say(f"That's {tel.cut_warnings} track limits warnings.", STRAT, "cutcount", 20)
        # penalties
        if tel.num_penalties > p.num_penalties >= 0:
            if tel.pen_drive_through >= 0:
                self.say("We have a drive-through penalty. Serve it within the next laps.", CRIT, "pen", 5)
            elif tel.pen_stop_go >= 0:
                self.say("Stop and go penalty. Box to serve it.", CRIT, "pen", 5)
            else:
                self.say("We've been given a penalty.", CRIT, "pen", 5)
        # damage
        for name, now, before in (("aero", tel.damage_aero, p.damage_aero),
                                  ("suspension", tel.damage_susp, p.damage_susp),
                                  ("engine", tel.damage_engine, p.damage_engine)):
            if 0 <= now < before - 0.05:
                pct = int(now * 100)
                if now < 0.6:
                    self.say(f"We have heavy {name} damage, {pct} percent. Consider boxing for repairs.",
                             CRIT, "dmg_" + name, 15)
                else:
                    self.say(f"Contact. {name.capitalize()} damage, {pct} percent left.", CRIT, "dmg_" + name, 15)
        # pit window
        if tel.pit_window_status == 2 and p.pit_window_status == 1:
            self.say("Pit window is open.", STRAT, "pitwin", 30)
        if tel.pit_window_status == 1 and p.pit_window_status in (-1, 0) and tel.pit_window_start > 0:
            self.say(f"Mandatory stop this race, window opens at {tel.pit_window_start}.", STRAT, "pitwin0", 300)
        # pit lane
        if tel.in_pitlane and not p.in_pitlane:
            self.box_reason = None
        if p.in_pitlane and not tel.in_pitlane:
            self.pit_exit_t = tel.t
            if tel.session_type == 2:
                self.say("Good stop. Cold tyres, take it easy for the first corners.", STRAT, "pitexit", 30)
        # box call reminder later in the lap
        if self.box_reason and 0.55 < tel.lap_frac < 0.6 and not tel.in_pitlane:
            self.say(f"Box this lap, box box. {self.box_reason}", CRIT, "boxrem", 20)

    # ------------------------------------------------------------------
    def on_lap(self, tel, lap_time, valid, fuel_used, wear_used, pit_lap):
        if lap_time and lap_time > 0 and not pit_lap:
            self.lap_times.append(lap_time)
        if fuel_used is not None and 0 < fuel_used and not pit_lap:
            self.fuel_hist.append(fuel_used)
        if wear_used is not None and 0 < wear_used < 0.2 and not pit_lap:
            self.wear_hist.append(wear_used)

        lap_no = tel.completed_laps
        race = tel.session_type == 2 and tel.session_phase == 5
        remaining = self.laps_remaining(tel)
        fuel_laps = self.fuel_laps(tel)
        tyre_laps = self.tyre_laps(tel)

        # ---- fuel ----
        if tel.fuel_use_active != 0 and fuel_laps is not None:
            fpl = self.fuel_per_lap(tel)
            if race and remaining is not None and remaining > 0.5:
                margin = fuel_laps - remaining
                if fuel_laps < 1.4 and margin < 0:
                    need = (remaining - fuel_laps + 0.6) * fpl
                    self.box_reason = f"We need {need:.0f} litres of fuel."
                    self.say(f"Box this lap, box box. Fuel is critical, we need {need:.0f} litres.",
                             CRIT, "boxfuel", 30)
                elif margin < 0:
                    if -margin < 0.6 and remaining > 3:
                        save = (-margin * fpl + 0.3) / remaining
                        self.say(f"We are marginal on fuel. Save about {save:.1f} litres a lap. "
                                 f"Lift and coast into the big stops.", STRAT, "fuelsave", 90)
                    else:
                        stop_in = max(0, int(fuel_laps - 1))
                        self.say(f"We are {(-margin):.1f} laps short on fuel. Plan to box in {stop_in} lap{'' if stop_in == 1 else 's'}.",
                                 STRAT, "fuelshort", 90)
                elif lap_no - self.last_fuel_report_lap >= 4:
                    self.last_fuel_report_lap = lap_no
                    self.say(f"Fuel is good. {fuel_laps:.0f} laps in the tank, {remaining:.0f} to go.",
                             CHAT, "fuelok", 60)
            elif not race and lap_no - self.last_fuel_report_lap >= 5 and fpl:
                self.last_fuel_report_lap = lap_no
                self.say(f"We're using {fpl:.2f} litres a lap.", CHAT, "fuelinfo", 120)

        # ---- tyres ----
        if tel.tire_wear_active != 0 and min(tel.tire_wear) > 0:
            worst = min(tel.tire_wear)
            for level in (0.7, 0.5):
                if worst < level and level not in self.wear_called:
                    self.wear_called.add(level)
                    self.say(f"Tyres are at {int(worst * 100)} percent.", STRAT, f"wear{level}", 60)
            if worst < self.cfg["tyre_wear_pit_level"]:
                if race and (remaining is None or remaining > 2):
                    self.box_reason = ((self.box_reason or "").replace(" New tyres.", "") + " New tyres.").strip()
                    self.say("Tyres are finished. Box this lap for fresh tyres.", CRIT, "boxtyre", 120)
            elif race and tyre_laps is not None and remaining is not None and tyre_laps < remaining - 1:
                if lap_no - self.tyre_warn_lap >= 4:
                    self.tyre_warn_lap = lap_no
                    self.say(f"Tyres won't make the end. They have about {tyre_laps:.0f} laps left, "
                             f"{remaining:.0f} to go. We'll need a stop.", STRAT, "tyreplan", 120)

        # ---- tyre temperatures ----
        if lap_no - self.last_temp_lap >= 3 and all(x[1] > 0 for x in tel.tire_temp):
            self.last_temp_lap = lap_no
            for axle, idx in (("Front", (0, 1)), ("Rear", (2, 3))):
                temp = sum(sum(tel.tire_temp[i]) / 3 for i in idx) / 2
                hot = min(tel.tire_temp_hot[i] for i in idx)
                cold = max(tel.tire_temp_cold[i] for i in idx)
                if hot > 0 and temp > hot:
                    self.say(f"{axle} tyres are overheating, {temp:.0f} degrees. Manage the slides.",
                             STRAT, "hot" + axle, 120)
                elif cold > 0 and temp < cold and not tel.in_pitlane:
                    self.say(f"{axle} tyres are cold, {temp:.0f} degrees. Work some heat into them.",
                             CHAT, "cold" + axle, 120)

        # ---- gaps ----
        if race and lap_no - self.last_gap_report_lap >= 2 and tel.position > 0:
            self.gap_hist.append((lap_no, tel.gap_ahead, tel.gap_behind))
            self.last_gap_report_lap = lap_no
            parts = [f"P{tel.position}."]
            if tel.gap_ahead > 0:
                parts.append(f"Gap ahead {tel.gap_ahead:.1f}.")
            if tel.gap_behind > 0:
                parts.append(f"Behind {tel.gap_behind:.1f}.")
            if len(self.gap_hist) >= 2:
                l0, a0, b0 = self.gap_hist[-2]
                laps = max(1, lap_no - l0)
                if a0 > 0 and tel.gap_ahead > 0 and (a0 - tel.gap_ahead) / laps > 0.15:
                    parts.append(f"You're catching him, {tenths((a0 - tel.gap_ahead) / laps)} a lap.")
                if b0 > 0 and 0 < tel.gap_behind < 1.2 and (b0 - tel.gap_behind) > 0.1:
                    parts.append("Car behind is closing, cover the inside.")
            if len(parts) > 1:
                self.say(" ".join(parts), CHAT, "gaps", 60)

    # ------------------------------------------------------------------
    def status_text(self, tel):
        parts = []
        if tel.position > 0 and tel.session_type == 2:
            parts.append(f"P{tel.position} of {tel.num_cars}.")
            if tel.gap_ahead > 0:
                parts.append(f"Gap ahead {tel.gap_ahead:.1f}.")
            if tel.gap_behind > 0:
                parts.append(f"Behind {tel.gap_behind:.1f}.")
        fl = self.fuel_laps(tel)
        rem = self.laps_remaining(tel)
        if fl is not None and tel.fuel_use_active != 0:
            parts.append(f"Fuel for {fl:.1f} laps.")
        if rem is not None:
            parts.append(f"{rem:.0f} laps to go.")
        if min(tel.tire_wear) > 0 and tel.tire_wear_active != 0:
            parts.append(f"Tyres {int(min(tel.tire_wear) * 100)} percent.")
        if self.box_reason:
            parts.append(f"We need to box. {self.box_reason}")
        return " ".join(parts) or "All good, nothing to report."
