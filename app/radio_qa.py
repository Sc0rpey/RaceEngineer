"""
Questions you can ask your engineer over the radio (push the "ask" button and talk),
or type in the app. Answers come from your live data - no internet, no AI service.

  "How's my pace?"              "How can I catch the car in front?"
  "How's the car behind?"       "What's the gap?"        "Weather forecast?"
  "How much fuel?"              "How are my tyres?"      "How many laps to go?"
  "Where am I losing time?"     "What was my last lap?"  "Should I box?"
  "Any setup ideas?"            "What's my position?"    "What can I ask?"
"""
import re

from strategy import say_time, tenths

# words the speech recogniser listens for (anything else is ignored)
VOCAB = """
how hows what whats is my the a an of to in on at for and me you your i im am are was were
can could should will would do does did tell give any about there it its this that
pace weather forecast rain raining wet dry temperature hot cold track conditions
catch overtake pass attack get past chase car cars guy him he front ahead behind
defend defending hold keep away closing gaining gap gaps position place p leader
fuel tyre tyres tire tires wear grip laps lap left go remaining many much more how
last best time times where losing lose lost improve faster quicker slower slow quick
sector sectors corner corners turn box pit stop now setup understeer oversteer balance cant cannot change changed locked
doesnt dont have no setting option
rating summary doing going help ask question say again radio check engineer mate
""".split()

SPOKEN_FIXES = {"tires": "tyres", "tire": "tyre", "hows": "how is", "whats": "what is", "im": "i am"}


def normalise(text):
    t = text.lower()
    t = re.sub(r"[^a-z0-9' ]+", " ", t).replace("'", "")
    words = [SPOKEN_FIXES.get(w, w) for w in t.split()]
    return " " + " ".join(words) + " "


def _has(t, *keys):
    return any(f" {k} " in t for k in keys)


def intent(text):
    t = normalise(text)
    if not t.strip():
        return None
    if _has(t, "cant", "cannot", "locked", "doesnt", "dont") and (
            _has(t, "change", "setting", "option") or (_has(t, "have") and _has(t, "that", "it", "this"))):
        return "cant_change"
    if _has(t, "help", "ask", "question"):
        return "help"
    if _has(t, "weather", "forecast", "rain", "raining", "wet", "temperature", "conditions"):
        return "weather"
    if _has(t, "defend", "defending", "behind", "closing") and not _has(t, "catch", "overtake", "attack"):
        return "defend"
    if _has(t, "catch", "overtake", "attack", "chase", "past", "pass", "front", "ahead", "him", "guy"):
        return "catch"
    if _has(t, "losing", "lose", "lost", "improve") or (_has(t, "where") and _has(t, "faster", "quicker", "time")):
        return "improve"
    if _has(t, "fuel"):
        return "fuel"
    if _has(t, "tyre", "tyres", "wear", "grip"):
        return "tyres"
    if _has(t, "box", "pit", "stop"):
        return "box"
    if _has(t, "setup", "understeer", "oversteer", "balance"):
        return "setup"
    if _has(t, "rating"):
        return "rating"
    if _has(t, "gap", "gaps"):
        return "gap"
    if _has(t, "position", "place", "leader"):
        return "position"
    if _has(t, "laps") and _has(t, "left", "go", "remaining", "many"):
        return "laps"
    if _has(t, "last") and _has(t, "lap", "time"):
        return "last"
    if _has(t, "best"):
        return "best"
    if _has(t, "pace", "doing", "going", "slow", "quick", "faster", "slower", "times"):
        return "pace"
    if _has(t, "radio", "check"):
        return "radio"
    return None


# ----------------------------------------------------------------------------
def answer(e, text):
    """The engineer's spoken answer to a question (always returns something to say)."""
    kind = intent(text)
    tel = e.last
    try:
        fn = {"help": _help, "weather": _weather, "catch": _catch, "defend": _defend, "pace": _pace,
              "improve": _improve, "fuel": _fuel, "tyres": _tyres, "box": _box, "setup": _setup,
              "rating": _rating, "gap": _gap, "position": _position, "laps": _laps, "last": _last,
              "best": _best, "radio": lambda e, tel: "Loud and clear.", "cant_change": _cant_change}.get(kind)
        if fn is None:
            return "Say again? Ask me about pace, gaps, the car ahead, fuel, tyres or the weather."
        return fn(e, tel)
    except Exception as ex:                       # never let a question crash the engineer
        print("[radio-qa]", ex)
        return "Sorry, I don't have that right now."


def _racing(tel):
    return tel is not None and tel.session_type == 2 and tel.position > 0


def _valid_laps(e):
    return [lt for lt, ok in e.session_laps if ok and lt]


def _help(e, tel):
    return ("You can ask me: how's my pace, how can I catch the car ahead, how's the car behind, "
            "the gap, fuel, tyres, laps to go, where am I losing time, setup, or the weather.")


def _weather(e, tel):
    return ("No rain coming, RaceRoom is always dry, so conditions won't change. "
            "Grip only changes with your tyres, so manage them and keep pushing.")


def _pace(e, tel):
    v = _valid_laps(e)
    if not v:
        return "No clean laps yet this session. Give me a couple and I'll tell you."
    last3 = v[-3:]
    avg = sum(last3) / len(last3)
    best = min(v)
    parts = [f"Last {len(last3)} clean laps average {say_time(avg)}, best {say_time(best)}."]
    if len(v) >= 6:
        prev = v[-6:-3]
        d = avg - sum(prev) / 3
        if d < -0.15:
            parts.append(f"You're getting quicker, {tenths(d)} a lap better than before.")
        elif d > 0.2:
            parts.append(f"Pace is dropping, {tenths(d)} slower than a few laps ago. Tyres, or just focus?")
        else:
            parts.append("Pace is steady.")
    spread = max(last3) - min(last3) if len(last3) >= 3 else None
    if spread is not None:
        parts.append("Very consistent." if spread < 0.3 else f"Spread is {tenths(spread)}, tidy it up.")
    if _racing(tel) and v:
        mine = v[-1]
        if tel.ahead_name and tel.ahead_last > 0:
            d = mine - tel.ahead_last
            parts.append(f"Car ahead did {say_time(tel.ahead_last)}, you're "
                         + (f"{tenths(d)} quicker." if d < 0 else f"{tenths(d)} slower."))
        if tel.behind_name and tel.behind_last > 0:
            d = mine - tel.behind_last
            parts.append(f"Car behind did {say_time(tel.behind_last)}, "
                         + (f"you're {tenths(d)} quicker." if d < 0 else f"he's {tenths(d)} quicker."))
    return " ".join(parts)


def _gap_rate(e, which):
    """Seconds per lap the gap changes (negative = shrinking), from the last few laps."""
    h = [x for x in e.strategy.gap_hist if (x[1] if which == "ahead" else x[2]) > 0][-4:]
    if len(h) < 2:
        return None
    l0, l1 = h[0][0], h[-1][0]
    if l1 <= l0:
        return None
    g0 = h[0][1] if which == "ahead" else h[0][2]
    g1 = h[-1][1] if which == "ahead" else h[-1][2]
    return (g1 - g0) / (l1 - l0)


def _sector_of(e, c, tel):
    if not tel or not tel.sector_starts or not tel.layout_len:
        return None
    f = c["apex"] * 2.0 / tel.layout_len
    return 1 if f < tel.sector_starts[0] else (2 if f < tel.sector_starts[1] else 3)


def _attack_spot(e):
    """The braking zone after the longest straight: the best place to pass (or to defend)."""
    p = e.profile
    cs = p.corners if p else []
    if len(cs) < 2:
        return None, None
    best = None
    for k, c in enumerate(cs):
        nxt = cs[(k + 1) % len(cs)]
        length = (nxt["s0"] - c["s1"]) % max(1, len(p.ref["v"]) if p.ref else 1)
        if not nxt.get("flat") and (best is None or length > best[0]):
            best = (length, c, nxt)
    return (best[1], best[2]) if best else (None, None)


def _catch(e, tel):
    if not _racing(tel) or not tel.ahead_name or tel.gap_ahead <= 0:
        if tel is not None and tel.position == 1:
            return "You're leading, nobody to catch. Look after the gap behind."
        return "There's no car ahead I can see right now."
    gap = tel.gap_ahead
    parts = [f"{tel.ahead_name.split()[0]} is {gap:.1f} ahead."]
    rate = _gap_rate(e, "ahead")
    rem = e.strategy.laps_remaining(tel)
    if rate is not None:
        if rate < -0.05:
            laps = gap / -rate
            parts.append(f"You're taking {tenths(rate)} a lap out of him, on him in about {laps:.0f} laps"
                         + (f", {rem:.0f} to go, so it's on." if rem and laps < rem else
                            f", but only {rem:.0f} to go, you need more." if rem else "."))
        elif rate > 0.05:
            parts.append(f"He's pulling away, {tenths(rate)} a lap.")
        else:
            parts.append("The gap is holding.")
    # where he's quicker / slower, from the sector times of your last laps
    a, m = tel.ahead_sectors, tel.my_sectors
    if a and m:
        diffs = [m[i] - a[i] for i in range(3)]
        good = min(range(3), key=lambda i: diffs[i])
        bad = max(range(3), key=lambda i: diffs[i])
        if diffs[good] < -0.05:
            parts.append(f"You're quicker in sector {good + 1}, {tenths(diffs[good])}.")
        if diffs[bad] > 0.05:
            parts.append(f"He's quicker in sector {bad + 1}, {tenths(diffs[bad])}.")
            focus = [o for o in e.opportunities(5) if _sector_of(e, _corner(e, o[1]), tel) == bad + 1]
            if focus:
                parts.append(f"Find it in {e.cn(focus[0][1])}, that's where you lose most there.")
    exit_c, into = _attack_spot(e)
    if into is not None:
        if gap < 1.0:
            parts.append(f"You're close enough. Nail the exit of {e.cn(exit_c['id'])}, get in his slipstream "
                         f"and go for the inside into {e.cn(into['id'])}.")
        else:
            parts.append(f"Best place to pass is into {e.cn(into['id'])}, after the long straight. "
                         f"Close up first, then a great exit from {e.cn(exit_c['id'])}.")
    return " ".join(parts)


def _corner(e, cid):
    return next((c for c in e.profile.corners if c["id"] == cid), {"apex": 0})


def _defend(e, tel):
    if not _racing(tel) or not tel.behind_name or tel.gap_behind <= 0:
        return "Nobody close behind you right now."
    gap = tel.gap_behind
    parts = [f"{tel.behind_name.split()[0]} is {gap:.1f} behind."]
    rate = _gap_rate(e, "behind")
    if rate is not None:
        if rate < -0.05:
            parts.append(f"He's closing, {tenths(rate)} a lap.")
        elif rate > 0.05:
            parts.append(f"You're pulling away, {tenths(rate)} a lap.")
        else:
            parts.append("Gap is stable.")
    b, m = tel.behind_sectors, tel.my_sectors
    if b and m:
        diffs = [b[i] - m[i] for i in range(3)]     # negative: he's quicker there
        worst = min(range(3), key=lambda i: diffs[i])
        if diffs[worst] < -0.05:
            parts.append(f"He's quicker in sector {worst + 1}, {tenths(diffs[worst])}.")
    exit_c, into = _attack_spot(e)
    if into is not None and gap < 1.2:
        parts.append(f"Cover the inside into {e.cn(into['id'])} and get a clean exit out of "
                     f"{e.cn(exit_c['id'])} so he can't use the slipstream. One move only.")
    elif gap >= 1.2:
        parts.append("Just hit your marks, no need to defend yet.")
    return " ".join(parts)


def _improve(e, tel):
    opp = [o for o in e.opportunities(3) if o[0] > 0.03]
    if not opp:
        return "I need a few more clean laps to see where the time is."
    parts = [f"Most time is in {e.cn(opp[0][1])}, about {tenths(opp[0][0])} a lap compared with your best there."]
    if len(opp) > 1:
        parts.append("Then " + " and ".join(e.cn(o[1]) for o in opp[1:]) + ".")
    return " ".join(parts)


def _fuel(e, tel):
    fl = e.strategy.fuel_laps(tel) if tel else None
    if fl is None:
        return "I can't read the fuel yet, give me a lap."
    rem = e.strategy.laps_remaining(tel)
    txt = f"Fuel for {fl:.1f} laps."
    if rem is not None:
        txt += " Enough to the end." if fl >= rem + 0.3 else f" Not enough, {rem:.0f} laps to go. We need to save or box."
    return txt


def _tyres(e, tel):
    if not tel or min(tel.tire_wear) <= 0 or tel.tire_wear_active == 0:
        return "Tyre wear is off in this session, they won't go off."
    w = [int(x * 100) for x in tel.tire_wear]
    names = ["front left", "front right", "rear left", "rear right"]
    low = min(range(4), key=lambda i: w[i])
    return f"Tyres at {min(w)} to {max(w)} percent. Most worn is the {names[low]}."


def _box(e, tel):
    if e.strategy.box_reason:
        return f"Yes, box this lap. {e.strategy.box_reason}"
    return "No need to box, stay out."


def _cant_change(e, tel):
    last = getattr(e, "last_suggestion", None)
    if not last:
        return "No problem. Tell me in the app's Setup notes tab which settings your car doesn't have."
    pf, sug = last
    name = e.lock_suggestion(pf, sug)
    nxt = e.setup_suggestion(pf)
    txt = f"Got it, no {name} on this car, I won't suggest it again."
    if nxt:
        txt += f" Try this instead: {_plain(nxt['change'])}."
    return txt


def _plain(text):
    return re.sub(r"\s*\([^)]*\)", "", text)          # no "(-11C)" bits on the radio


def _setup(e, tel):
    p = e.profile
    if p and e.setup.laps >= 2:
        sug = e.setup_suggestion(__import__("os").path.basename(p.path))
        if sug:
            return _plain(f"{sug['issue']}. Try this: {sug['change']}.")
    recs = e.setup.recommendations()
    if recs:
        return _plain(" ".join(f"{r[1]}. {r[2]}" for r in recs[:2]))
    return "The car looks balanced from what I see. Give me more laps."


def _rating(e, tel):
    if e.last_rating:
        from race_rating import spoken
        return spoken(e.last_rating)
    return "No race finished yet. You get your rating at the flag."


def _gap(e, tel):
    if not _racing(tel):
        return "Gaps only count in a race."
    parts = []
    if tel.gap_ahead > 0:
        parts.append(f"Ahead {tel.gap_ahead:.1f}.")
    if tel.gap_behind > 0:
        parts.append(f"Behind {tel.gap_behind:.1f}.")
    return " ".join(parts) or "Nobody close."


def _position(e, tel):
    if not _racing(tel):
        return "It's not a race session, no positions."
    return f"P{tel.position} of {tel.num_cars}."


def _laps(e, tel):
    rem = e.strategy.laps_remaining(tel) if tel else None
    if rem is None:
        return "No lap count in this session."
    n = int(round(rem))
    return "Last lap!" if n <= 1 else f"{n} laps to go."


def _last(e, tel):
    if not e.session_laps:
        return "No lap finished yet."
    lt, ok = e.session_laps[-1]
    return f"Last lap {say_time(lt)}" + ("." if ok else ", but it didn't count.")


def _best(e, tel):
    v = _valid_laps(e)
    p = e.profile
    parts = []
    if v:
        parts.append(f"Best today {say_time(min(v))}.")
    if p and p.ref_time:
        parts.append(f"All-time best here {say_time(p.ref_time)}.")
    return " ".join(parts) or "No clean lap yet."
