"""
Backend for the app window (web/app.html), served on the same local web server as the
stream overlay. Only answers requests from this PC, and every change needs the
private token that's built into the app page, so websites can't control it.

Reads the same files the engineer writes (sessions, track profiles, friends' laps).
"""
import glob
import json
import os
import re
import secrets
import statistics as stats
import threading
import time

import ghost as ghostlib
from learner import label_for

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "application/javascript; charset=utf-8", ".ttf": "font/ttf", ".woff2": "font/woff2",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".json": "application/json"}
POSITIONS = ["bottom-left", "bottom-center", "bottom-right", "top-left", "top-center", "top-right"]


def _r(x, n=3):
    return None if x is None else round(float(x), n)


class AppAPI:
    def __init__(self, engineer, cfg, overlay_ref=lambda: None):
        self.e = engineer
        self.cfg = cfg
        self.overlay = overlay_ref
        self.token = secrets.token_hex(16)
        self.cache = {}
        self.last_seen = 0.0            # last time the app window asked for anything
        self.bye_at = 0.0               # when the window said it's closing
        self.update_state = None
        self.rec = {"state": None}
        self.radio_learning = False
        self.board_cache = {}
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ files
    @property
    def data_dir(self):
        return self.e.data_dir

    @property
    def sdir(self):
        return os.path.join(self.data_dir, "sessions")

    def _load(self, path):
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return None
        c = self.cache.get(path)
        if c and c[0] == mt:
            return c[1]
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return None
        self.cache[path] = (mt, d)
        return d

    def _session(self, sid):
        if not sid or not re.fullmatch(r"[A-Za-z0-9_\-]+", sid):
            return None
        return self._load(os.path.join(self.sdir, sid + ".json"))

    def _profile(self, profile_file):
        if not profile_file or "/" in profile_file or "\\" in profile_file:
            return None
        return self._load(os.path.join(self.data_dir, profile_file))

    def _files(self):
        return sorted(glob.glob(os.path.join(self.sdir, "*.json")), reverse=True)

    # ------------------------------------------------------------------ http entry
    def handle(self, method, path, query, body, headers):
        """Returns (status, content_type, bytes)."""
        host = (headers.get("Host") or "").split(":")[0]
        if host not in ("localhost", "127.0.0.1"):
            return 403, "text/plain", b"forbidden"
        if path in ("/app", "/app/"):
            return self._page()
        if path.startswith("/app/static/"):
            return self._static(path[len("/app/static/"):])
        if path.startswith("/app/car/"):
            return self._car_image(path[len("/app/car/"):], query.get("s", ["big"])[0])
        if not path.startswith("/api/"):
            return 404, "text/plain", b"not found"
        if path == "/api/bye" and query.get("t", [""])[0] == self.token:
            self.bye_at = time.time()             # the app window is being closed (or reloaded)
            return 200, "application/json", b"{}"
        if headers.get("X-Token") != self.token:
            return 403, "application/json", b'{"error":"forbidden"}'
        self.last_seen = time.time()
        name = path[5:]
        try:
            data = json.loads(body or b"{}") if method == "POST" else {}
        except Exception:
            data = {}
        q = {k: v[0] for k, v in query.items()}
        fn = getattr(self, ("get_" if method == "GET" else "post_") + name.replace("/", "_"), None)
        if fn is None:
            return 404, "application/json", b'{"error":"unknown"}'
        try:
            res = fn(q if method == "GET" else data)
        except Exception as ex:
            import traceback
            traceback.print_exc()
            res = {"error": str(ex)[:300]}
        if isinstance(res, tuple):               # (content type, bytes, filename) download
            return 200, res[0], res[1]
        return 200, "application/json", json.dumps(res).encode("utf-8")

    def _page(self):
        try:
            with open(os.path.join(WEB, "app.html"), "r", encoding="utf-8") as f:
                html = f.read()
        except OSError:
            return 500, "text/plain", b"app page missing"
        html = html.replace("__TOKEN__", self.token).replace("__VERSION__", str(getattr(self.e, "version", "")))
        return 200, "text/html; charset=utf-8", html.encode("utf-8")

    def _car_image(self, lid, size):
        """RaceRoom's picture of a livery, fetched once from the RaceRoom store and kept on this
        PC (app/data/car_images), so it also shows without internet afterwards."""
        if not lid.isdigit() or size not in ("big", "small"):
            return 404, "text/plain", b"not found"
        folder = os.path.join(self.data_dir, "car_images")
        path = os.path.join(folder, f"{int(lid)}_{size}")
        try:
            with open(path, "rb") as f:
                data = f.read()
            if data:
                return 200, self._img_type(data), data
            if time.time() - os.path.getmtime(path) < 7 * 86400:
                return 404, "text/plain", b"not found"      # we know there's no picture (asked this week)
        except OSError:
            pass
        import urllib.request
        url = f"https://game.raceroom.com/store/image_redirect?id={int(lid)}&size={size}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 RaceEngineer"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = r.read(3_000_000)
            if not self._img_type(data).startswith("image/"):
                raise ValueError("not an image")
        except Exception as ex:
            print(f"[car image] {lid}: {ex}")
            if "404" in str(ex) or "not an image" in str(ex):
                os.makedirs(folder, exist_ok=True)
                open(path, "wb").close()                    # don't ask again for a missing one
            return 404, "text/plain", b"not found"
        os.makedirs(folder, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return 200, self._img_type(data), data

    @staticmethod
    def _img_type(data):
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        return "application/octet-stream"

    def _static(self, rel):
        rel = rel.split("?")[0]
        if not re.fullmatch(r"[A-Za-z0-9_\-./]+", rel) or ".." in rel:
            return 404, "text/plain", b"not found"
        p = os.path.join(WEB, rel)
        try:
            with open(p, "rb") as f:
                data = f.read()
        except OSError:
            return 404, "text/plain", b"not found"
        return 200, TYPES.get(os.path.splitext(p)[1].lower(), "application/octet-stream"), data

    # ------------------------------------------------------------------ live state + settings
    def get_state(self, q):
        e, cfg = self.e, self.cfg
        ui = e.ui
        ov = self.overlay()
        try:
            voice_name, voice_status = e.voice.preset_name(), e.voice.status()
            presets = [p[0] for p in e.voice.presets]
        except Exception:
            voice_name, voice_status, presets = "-", "", []
        st = getattr(e, "stt", None)
        wb = (cfg.get("wheel_buttons") or {}).get("ask")
        rec = dict(self.rec)
        if rec.get("state") == "recording":
            rec["left"] = max(0, int(rec["end"] - time.time()))
        w = getattr(e, "web", None)
        upd = self.update_state
        return {
            "version": getattr(e, "version", ""),
            "update": {"state": upd[0], "msg": upd[1]} if upd else None,
            "live": {
                "status": ui.get("status", "waiting"), "track": ui.get("track"), "car": ui.get("car"),
                "lap": ui.get("lap"), "laps_total": ui.get("laps_total"), "fuel_laps": _r(ui.get("fuel_laps"), 1),
                "tyre": _r(ui.get("tyre"), 3), "delta": _r(ui.get("delta"), 3), "speed": _r(ui.get("speed"), 1),
                "gear": ui.get("gear"), "msg": ui.get("msg"), "cmp": ui.get("cmp"),
                "ghost_name": ui.get("ghost_name"), "ghost_gap": ui.get("ghost_gap"),
                "x": _r(ui.get("x"), 1), "z": _r(ui.get("z"), 1), "corner_label": ui.get("corner_label"),
                "session_id": (e.session or {}).get("id"),
                "livery_id": (e.session or {}).get("livery_id"),
            },
            "settings": {
                "voice": voice_name, "voice_status": voice_status, "voices": presets,
                "coaching": bool(e.coaching), "spotter": bool(e.spotter.enabled), "chatter": e.chatter,
                "muted": bool(e.voice.muted),
                "overlay": bool(ov.visible) if ov else None,
                "ingame_visible": bool(cfg.get("ingame_visible", True)),
                "ingame_pos": cfg.get("ingame_pos", "bottom-left"),
                "ingame_scale": float(cfg.get("ingame_scale", 1.0)),
                "voice_volume": int(cfg.get("voice_volume", 100)),
                "spotter_volume": int(cfg.get("spotter_volume", 100)),
                "cloud_available": bool(e.cloud.available), "cloud": bool(e.cloud_enabled()),
                "cloud_status": getattr(e, "cloud_status", ""), "driver": e.driver_name,
                "friends": [f for f in cfg.get("friends", []) if isinstance(f, str)],
                "radio_key": (cfg.get("hotkeys") or {}).get("ask") or "",
                "radio_wheel": wb[1] if wb else None, "radio_learning": self.radio_learning,
                "listening": bool(getattr(e, "listening", False)),
                "stt": st.state if st is not None else "off",
                "wake_word": bool(cfg.get("wake_word", True)), "wake_name": e.wake_name(),
                "wake_active": bool(e.wake and e.wake.active),
                "wake_available": e.wake is not None or (os.name == "nt" and not cfg.get("text_only")),
                "overlay_url": w.url(clear=True) if w else None,
                "steam_option": f"-webdev -webHudUrl={w.url()}?clear=1&ingame=1" if w else None,
                "hotkeys": cfg.get("hotkeys", {}),
            },
            "focus": e.focus, "focus_label": e.cn(e.focus) if e.focus else None,
            "corners": [{"id": c["id"], "label": e.cn(c["id"])} for c in (e.profile.corners if e.profile else [])],
            "rec": rec,
            "radio": [{"t": t, "text": x, "p": pr} for t, x, pr in list(getattr(e, "radio_log", []))[:40]],
            "cloud_report": getattr(e, "cloud_report", None),
        }

    def post_cmd(self, d):
        cmd = d.get("cmd")
        allowed = {"voice", "coach", "spotter", "chatter", "mute", "overlay_reset", "overlay_view",
                   "ingame_toggle", "summary", "status", "setup", "rating", "ask"}
        if cmd == "overlay":
            ov = self.overlay()
            if ov:
                ov.root.after(0, ov.toggle_visible)
            return {"ok": True}
        if cmd not in allowed:
            return {"error": "unknown command"}
        self.e.command(cmd)
        return {"ok": True}

    def post_settings(self, d):
        k, v = d.get("key"), d.get("value")
        e, cfg = self.e, self.cfg
        if k in ("voice_volume", "spotter_volume"):
            e.voice.set_volume(int(float(v)), spotter=(k == "spotter_volume"))
        elif k == "voice":
            p = e.voice.set_preset(str(v))
            e.ui["voice"] = p[0]
            e.say(p[5], 0)
        elif k == "chatter" and v in ("Essentials", "Normal", "Full"):
            for _ in range(3):
                if e.chatter == v:
                    break
                e.command("chatter")
        elif k == "wake_word":
            cfg["wake_word"] = bool(v)
            if v:
                if e.wake is None:
                    e.start_wake()
                else:
                    e._prepare_wake()
        elif k == "ingame_pos" and v in POSITIONS:
            cfg["ingame_pos"] = v
            cfg["ingame_visible"] = True
        elif k == "ingame_scale":
            cfg["ingame_scale"] = max(0.5, min(1.6, float(v)))
        elif k == "friend_add":
            name = str(v or "").strip()
            fr = [f for f in cfg.get("friends", []) if isinstance(f, str)]
            if 1 < len(name) <= 40 and name.lower() not in [f.lower() for f in fr]:
                fr.append(name)
                cfg["friends"] = fr
        elif k == "friend_remove":
            cfg["friends"] = [f for f in cfg.get("friends", []) if isinstance(f, str) and f.lower() != str(v).lower()]
        elif k == "share_online":
            if not e.cloud.available:
                return {"error": "The online leaderboard isn't set up in this version."}
            if v:
                cfg["share_online"] = True
                e.cloud_status = "Uploading your best laps..."
                e.cloud_upload(force=True)
            else:
                cfg["share_online"] = False

                def work():
                    try:
                        e.cloud.remove_mine()
                        e.cloud_forget_sync()
                        e.cloud_status = "Your laps were removed from the leaderboard"
                    except Exception as ex:
                        e.cloud_status = f"Couldn't remove your laps: {ex}"[:150]
                threading.Thread(target=work, daemon=True).start()
        else:
            return {"error": "unknown setting"}
        return {"ok": True}

    def post_ask(self, d):
        q = str(d.get("q") or "").strip()[:200]
        if not q:
            return {"answer": ""}
        return {"answer": self.e.ask_text(q)}

    def post_radio_learn(self, d):
        inp = getattr(self.e, "inputs", None)
        if inp is None or not hasattr(inp, "learn_button"):
            return {"error": "Wheel buttons only work on Windows."}
        self.radio_learning = True

        def got(joy, btn):
            self.cfg.setdefault("wheel_buttons", {})["ask"] = [joy, btn]
            self.radio_learning = False
            self.e.say("Got it. Push that button and ask me anything.", 3)
        inp.learn_button(got)
        return {"ok": True}

    def post_record(self, d):
        import my_voice
        if self.rec.get("state") == "recording":
            return {"ok": True}
        self.rec = {"state": "recording", "end": time.time() + my_voice.RECORD_SECONDS, "text": my_voice.READ_THIS}
        path = os.path.join(self.data_dir, "my_voice_sample.wav")

        def work():
            try:
                my_voice.record(path, my_voice.RECORD_SECONDS)
                f0 = my_voice.pitch(path)
                if not f0:
                    self.rec = {"state": "done", "msg": "Couldn't hear a voice. Check your microphone and try again."}
                    return
                p = self.e.voice.set_my_voice(f0, my_voice.speech_rate(path))
                self.e.say(p[5], 3)
                self.rec = {"state": "done", "msg": f"Got it - 'My Voice' is now your engineer (pitch {f0:.0f} Hz)."}
            except Exception as ex:
                self.rec = {"state": "done", "msg": f"Recording failed: {ex}"}
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def post_update_check(self, d):
        import updater
        self.update_state = ("checking", "Checking for updates...")

        def work():
            self.update_state = updater.check_and_update()
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    # ------------------------------------------------------------------ sessions
    def get_sessions(self, q):
        out = []
        live = (self.e.session or {}).get("id")
        for p in self._files()[:300]:
            d = self._load(p)
            if not d:
                continue
            valid = [l["time"] for l in d.get("laps", []) if l.get("valid")]
            out.append({"id": d.get("id") or os.path.basename(p)[:-5], "date": d.get("date", ""),
                        "types": d.get("types", []), "track": d.get("track", ""), "layout": d.get("layout", ""),
                        "car": d.get("car", ""), "best": _r(min(valid)) if valid else None,
                        "laps": len(d.get("laps", [])), "valid": len(valid),
                        "live": bool(d.get("live")) and d.get("id") == live})
        return {"sessions": out, "live": live}

    def get_session(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"error": "not found"}
        prof = self._profile(d.get("profile")) or {}
        names = prof.get("corner_names")
        lab = lambda cid: label_for(names, cid, True)
        def worst(l):
            c = l.get("corners") or {}
            if not c:
                return None
            cid, loss = max(c.items(), key=lambda kv: kv[1])
            return {"label": lab(int(cid)), "loss": _r(loss)} if loss > 0.02 else None
        laps = [{"n": l["n"], "time": _r(l["time"]), "valid": bool(l["valid"]), "why": l.get("why"),
                 "worst": worst(l)}
                for l in d.get("laps", []) if l.get("time")]
        valid = [l["time"] for l in laps if l["valid"]]
        clean = sorted(valid)[:max(1, int(len(valid) * 0.8))] if valid else []
        # best lap per session on this track + car
        prog = []
        for p in sorted(self._files()):
            s = self._load(p)
            if s and s.get("profile") == d.get("profile"):
                v = [l["time"] for l in s.get("laps", []) if l.get("valid")]
                if v:
                    prog.append({"date": s.get("date", ""), "best": _r(min(v)), "me": s.get("id") == d.get("id")})
        acc = {}
        for l in d.get("laps", []):
            for cid, loss in (l.get("corners") or {}).items():
                acc.setdefault(int(cid), []).append(loss)
        corner_loss = [{"id": k, "label": lab(k), "loss": _r(stats.mean(v))} for k, v in sorted(acc.items())]
        return {
            "id": d.get("id"), "track": d.get("track"), "layout": d.get("layout"), "car": d.get("car"),
            "date": d.get("date"), "types": d.get("types", []), "profile": d.get("profile"),
            "live": bool(d.get("live")) and d.get("id") == (self.e.session or {}).get("id"),
            "laps": laps, "best_before": _r(d.get("best_before")),
            "tiles": {"best": _r(min(valid)) if valid else None, "avg": _r(stats.mean(clean)) if clean else None,
                      "cons": _r(stats.pstdev(clean)) if len(clean) >= 3 else None,
                      "laps": len(laps), "valid": len(valid),
                      "rating": (d.get("rating") or {}).get("overall")},
            "progress": prog[-12:], "corner_loss": corner_loss,
            "map": self._outline(prof),
            "map_step": max(1, len((prof.get("ref") or {}).get("x") or [1]) // 150),
            "corners": [{"id": c["id"], "label": lab(c["id"]), "s0": c["s0"], "s1": c["s1"], "apex": c["apex"]}
                        for c in prof.get("corners", [])],
            "rating": d.get("rating"), "setup": [list(x) for x in d.get("setup", [])[:5]],
            "summary": d.get("summary"),
            "all_time_best": _r((prof.get("ref") or {}).get("lap_time")) if not (prof.get("ref") or {}).get("provisional") else None,
            "livery_id": d.get("livery_id") or (prof.get("ref") or {}).get("livery_id") or prof.get("livery_id"),
        }

    @staticmethod
    def _outline(prof):
        """The track's shape (from your reference lap), ~150 points, for the page header."""
        r = prof.get("ref") or {}
        x, z = r.get("x") or [], r.get("z") or []
        if len(x) < 50:
            return None
        step = max(1, len(x) // 150)
        return [[round(x[i], 1), round(z[i], 1)] for i in range(0, len(x), step)]

    # ------------------------------------------------------------------ records
    def get_records(self, q):
        """Your best lap on every track + car, with the latest session there."""
        latest = {}
        for p in self._files():
            d = self._load(p)
            if d and d.get("profile") and d["profile"] not in latest and d.get("laps"):
                latest[d["profile"]] = d.get("id")
        out = []
        for p in glob.glob(os.path.join(self.data_dir, "*__car*.json")):
            d = self._load(p)
            r = (d or {}).get("ref") or {}
            if not d or not r.get("lap_time") or r.get("provisional"):
                continue
            pf = os.path.basename(p)
            out.append({"profile": pf, "track": d.get("track"), "layout": d.get("layout"), "car": d.get("car_name"),
                        "lap_time": _r(r["lap_time"]), "date": r.get("date"), "laps": d.get("laps_valid", 0),
                        "livery_id": r.get("livery_id") or d.get("livery_id"), "session": latest.get(pf),
                        "corners": len(d.get("corners", []))})
        out.sort(key=lambda x: x.get("date") or "", reverse=True)
        return {"records": out}

    # ------------------------------------------------------------------ laps to compare
    def _choices(self, d):
        ch = []
        prof = self._profile(d.get("profile")) or {}
        ref = prof.get("ref")
        if ref and not ref.get("provisional"):
            ch.append({"key": "ref", "label": "Your all-time best", "time": _r(ref["lap_time"]), "kind": "ref",
                       "mine": True})
        for fl in self.e.friend_laps(d["track"], d["layout"]):
            other = fl.get("car_id") not in (None, d.get("car_id"))
            ch.append({"key": "friend:" + os.path.basename(fl["_path"]), "label": fl["driver"],
                       "time": _r(fl["lap_time"]), "kind": "friend", "mine": False,
                       "note": "other car" if other else (fl.get("car") or ""), "livery_id": fl.get("livery_id")})
        for l in d.get("laps", []):
            if l.get("trace"):
                ch.append({"key": f"lap:{l['n']}", "label": f"Lap {l['n']}", "time": _r(l["time"]),
                           "kind": "lap", "mine": True, "valid": bool(l["valid"])})
        return ch

    def get_choices(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"choices": []}
        ch = self._choices(d)
        laps = [c for c in ch if c["kind"] == "lap"]
        valid = [c for c in laps if c.get("valid")]
        a = "ref" if any(c["key"] == "ref" for c in ch) else (min(valid, key=lambda c: c["time"])["key"] if valid else
                                                              (ch[0]["key"] if ch else None))
        friends = [c for c in ch if c["kind"] == "friend"]
        b = friends[0]["key"] if friends else (laps[-1]["key"] if laps else (ch[-1]["key"] if ch else None))
        return {"choices": ch, "a": a, "b": b}

    def _trace(self, d, key):
        """(trace dict in 4 m steps with km/h, name, mine?)"""
        if not key:
            return None, None, False
        if key == "ref":
            prof = self._profile(d.get("profile")) or {}
            r = prof.get("ref")
            if not r:
                return None, None, False
            tr = {"bin": 4.0, "v": [round(x * 3.6, 1) for x in r["v"][::2]], "thr": r["thr"][::2],
                  "brk": r["brk"][::2], "t": r["t"][::2], "steer": r["steer"][::2],
                  "x": r["x"][::2], "z": r["z"][::2], "lap_time": r["lap_time"]}
            return tr, "You", True
        if key.startswith("lap:"):
            n = int(key[4:])
            tr = self._load(os.path.join(self.sdir, d["id"], f"lap_{n}.json"))
            if tr:
                tr = dict(tr)
                tr.setdefault("lap_time", next((l["time"] for l in d.get("laps", []) if l["n"] == n), None))
            return tr, f"Lap {n}", True
        if key.startswith("friend:"):
            fn = key[7:]
            if not re.fullmatch(r"[A-Za-z0-9_\-.]+", fn):
                return None, None, False
            tr = self._load(os.path.join(self.data_dir, "friends", fn))
            if tr:
                tr = dict(tr)
                tr.setdefault("bin", 4.0)
            return tr, (tr or {}).get("driver", "Friend"), False
        return None, None, False

    @staticmethod
    def _pack(tr, name, mine):
        keys = ("v", "thr", "brk", "t", "x", "z", "steer")
        out = {k: [_r(x, 3) for x in tr[k]] for k in keys if tr.get(k)}
        out.update(bin=float(tr.get("bin") or 4.0), lap_time=_r(tr.get("lap_time")), name=name, mine=mine)
        return out

    def get_compare(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"error": "Pick a session first."}
        A, an, am = self._trace(d, q.get("a"))
        B, bn, bm = self._trace(d, q.get("b"))
        prof = self._profile(d.get("profile")) or {}
        names = prof.get("corner_names")
        corners = [{"id": c["id"], "label": label_for(names, c["id"], True), "s0": c["s0"], "apex": c["apex"],
                    "s1": c["s1"], "flat": bool(c.get("flat"))} for c in prof.get("corners", [])]
        if not A or not B:
            return {"error": "Drive a couple of full laps, then pick two laps to compare.", "corners": corners}
        res = {"A": self._pack(A, an, am), "B": self._pack(B, bn, bm), "corners": corners}
        if q.get("analysis"):
            ga = ghostlib.Ghost(A, "You" if am else an, A.get("lap_time"))
            gb = ghostlib.Ghost(B, bn if not (am and bn == "You") else "your best", B.get("lap_time"))
            me = "You" if am else an
            other = gb.name
            lab = lambda cid: label_for(names, cid, False)
            found = ghostlib.analyse(ga, gb, prof.get("corners", []), label=lab)
            res["names"] = [me, other]
            res["findings"] = [{"cid": f["cid"], "label": f["label"], "total": f["total"], "loss": f["loss"],
                                "straight": f["straight"], "why": ghostlib.reason_sentence(f, other),
                                "advice": ghostlib.advice(f, other) if f["total"] > 0 else None,
                                "t_a": ga.t[max(0, f["a"]["s0"] - int(120 / ga.bin))]} for f in found]
        return res

    def post_debrief(self, d):
        s = self._session(d.get("id"))
        res = self.get_compare({"id": d.get("id"), "a": d.get("a"), "b": d.get("b"), "analysis": 1})
        if "error" in res or not s:
            return res
        me, other = res["names"]
        A, B = res["A"], res["B"]
        diff = (A["lap_time"] or 0) - (B["lap_time"] or 0)

        def gap(x):
            x = abs(x)
            if x < 0.95:
                n = max(1, round(x * 10))
                return "a tenth" if n == 1 else f"{n} tenths"
            return f"{x:.1f} seconds"
        parts = [f"Right, {'you' if me == 'You' else me} against {other}. "
                 f"{gap(diff)} {'down' if diff > 0 else 'up'} over the lap."]
        losses = [f for f in res["findings"] if f["total"] > 0.03][:3]
        for i, f in enumerate(losses):
            lead = ("Biggest loss is " if i == 0 else "Then ") + f"{f['label']}, {gap(f['total'])}."
            why = (f["why"] or "").replace(" m ", " metres ").replace("km/h", "k p h")
            parts.append(f"{lead} {why} {(f['advice'] or '').capitalize()}." if why else lead)
        gains = [f for f in res["findings"] if f["total"] < -0.05]
        if gains and me == "You":
            parts.append(f"Good news, you're quicker in {min(gains, key=lambda f: f['total'])['label']}. Keep that.")
        self.e.say(" ".join(parts), 2)
        return {"ok": True}

    def post_race_ghost(self, d):
        if not d.get("key"):
            self.e.set_ghost(None)
            self.e.ghost_name_key = None
            return {"ok": True, "racing": None}
        s = self._session(d.get("id"))
        tr, name, mine = self._trace(s, d["key"]) if s else (None, None, False)
        if not tr:
            return {"error": "Pick the lap to race first."}
        lap = dict(tr)
        lap.setdefault("track", s["track"])
        lap.setdefault("layout", s["layout"])
        lap["driver"] = "your best" if d["key"] == "ref" else name
        self.e.set_ghost(lap)
        self.e.ghost_name_key = d["key"]
        return {"ok": True, "racing": lap["driver"]}

    def get_export_lap(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"error": "Pick a session first."}
        lap = self.e.lap_dict(d["profile"])
        return ("application/octet-stream", json.dumps(lap, separators=(",", ":")).encode("utf-8"))

    def post_import_lap(self, d):
        lap = d.get("lap")
        if not isinstance(lap, dict):
            return {"error": "That isn't a Race Engineer lap file."}
        lap = self.e.import_lap_data(lap)
        return {"ok": True, "driver": lap["driver"], "track": lap["track"], "layout": lap["layout"],
                "lap_time": lap["lap_time"]}

    # ------------------------------------------------------------------ leaderboard
    def get_board(self, q):
        d = self._session(q.get("id"))
        e = self.e
        info = {"available": bool(e.cloud.available), "joined": bool(e.cloud_enabled()),
                "driver": e.driver_name if e.driver_name != "Me" else None,
                "status": getattr(e, "cloud_status", ""),
                "friends": [f for f in self.cfg.get("friends", []) if isinstance(f, str)]}
        if not d:
            return dict(info, rows=[], error="Pick a session first.")
        info.update(track=d["track"], layout=d["layout"])
        if not e.cloud.available:
            return dict(info, rows=[])
        key = (d["track"], d["layout"])
        c = self.board_cache.get(key)
        if c and time.time() - c[0] < 20 and not q.get("refresh"):
            rows = c[1]
        else:
            try:
                rows = e.cloud.leaderboard(d["track"], d["layout"])
            except Exception as ex:
                return dict(info, rows=[], error=f"Couldn't load the leaderboard: {ex}"[:200])
            self.board_cache[key] = (time.time(), rows)
        return dict(info, rows=[{"id": r["id"], "driver": r["driver"], "car": r.get("car") or f"car {r.get('car_id')}",
                                 "car_id": r.get("car_id"), "lap_time": r["lap_time"],
                                 "livery_id": r.get("livery"),
                                 "date": (r.get("updated_at") or "")[:10]} for r in rows])

    def post_board_fetch(self, d):
        lap = self.e.cloud.lap(int(d.get("lap_id")))
        self.e.import_lap_data(lap)
        s = self._session(d.get("id"))
        key = None
        if s:
            for c in self._choices(s):
                if c["kind"] == "friend" and c["label"] == lap["driver"]:
                    key = c["key"]
                    break
        return {"ok": True, "key": key, "driver": lap["driver"]}

    def post_resend(self, d):
        if not self.e.cloud_enabled():
            return {"error": "Switch on the online leaderboard in Settings first."}
        self.e.cloud_status = "Sending all your best laps again..."
        self.e.cloud_upload(force=True)
        return {"ok": True, "since": time.time()}

    # ------------------------------------------------------------------ corners
    def get_corners(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"corners": []}
        prof = self._profile(d.get("profile")) or {}
        names = prof.get("corner_names") or {}
        stats_ = prof.get("corner_stats") or {}
        acc = {}
        for l in d.get("laps", []):
            for cid, loss in (l.get("corners") or {}).items():
                acc.setdefault(int(cid), []).append(loss)
        out = []
        for c in prof.get("corners", []):
            st = stats_.get(str(c["id"])) or {}
            bm = st.get("best_metrics") or {}
            out.append({"id": c["id"], "name": names.get(str(c["id"]), ""), "label": label_for(names, c["id"], False),
                        "m": int(c["apex"] * 2), "dir": c.get("dir", ""), "angle": c.get("angle"),
                        "flat": bool(c.get("flat")), "min_speed": _r(bm.get("min_speed"), 0),
                        "loss": _r(stats.mean(acc[c["id"]])) if c["id"] in acc else None,
                        "lost_laps": (prof.get("invalid_spots") or {}).get(str(c["id"]), 0)})
        return {"corners": out, "profile": d.get("profile"), "focus": self.e.focus,
                "live_profile": os.path.basename(self.e.profile.path) if self.e.profile else None}

    def post_corner_names(self, d):
        names = {int(k): str(v)[:24] for k, v in (d.get("names") or {}).items()}
        ok = self.e.set_corner_names(d.get("profile"), names)
        self.cache.pop(os.path.join(self.data_dir, d.get("profile") or ""), None)
        return {"ok": bool(ok)}

    def post_focus(self, d):
        cid = d.get("cid")
        self.e.set_focus(int(cid) if cid is not None else None)
        return {"ok": True}

    # ------------------------------------------------------------------ setup
    def get_setup(self, q):
        d = self._session(q.get("id"))
        if not d:
            return {"error": "Pick a session first."}
        pf = d.get("profile")
        notes = [dict(n) for n in self.e.load_notes().get(pf, [])]
        live = self.e.pending_note
        pending = False
        for i, n in enumerate(notes):
            if n.get("result") is None:
                if live and live[0] == pf and live[1] == i:
                    pending = True
                    n["laps_done"] = len(getattr(self.e, "notes_after", []) or [])
                else:       # the app was closed before the 3 test laps - nothing is testing it now
                    n["result"] = "Not tested - the app was closed before 3 clean laps."
                    n["untested"] = True
            n.pop("baseline", None); n.pop("balance_before", None)
        sug = None if pending else self.e.setup_suggestion(pf)
        from setup_analyzer import GROUP_NAMES
        locks = sorted(self.e.car_locks(pf))
        return {"profile": pf, "pending": pending, "suggestion": sug,
                "notes": list(reversed(notes))[:50], "locks": [GROUP_NAMES.get(g, g) for g in locks],
                "setup": [list(x) for x in d.get("setup", [])[:5]],
                "title": f"{d['track']} - {d['layout']} | {d['car']}"}

    def post_setup(self, d):
        pf, act = d.get("profile"), d.get("action")
        sug = self.e.setup_suggestion(pf) if act in ("accept", "skip", "lock") else None
        if act == "accept" and sug:
            self.e.accept_suggestion(pf, sug)
        elif act == "skip" and sug:
            self.e.skip_suggestion(sug["change_key"])
        elif act == "lock" and sug:
            self.e.lock_suggestion(pf, sug)
        elif act == "clear_locks":
            self.e.set_car_lock(pf, None, locked=False)
        elif act == "note":
            text = str(d.get("text") or "").strip()[:500]
            if text:
                self.e.add_setup_note(pf, text, d.get("label", ""))
        return {"ok": True}
