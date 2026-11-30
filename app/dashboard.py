"""
The app window for your second screen.

Left:  live status, overlay / voice / coaching buttons, practice mode, list of sessions.
Right: the selected session - lap-by-lap graph, your progress on this track over
       time, time lost per corner, race rating, tips, setup ideas and summary.
"""
import glob
import json
import math
import os
import statistics as stats
import threading
import time
import tkinter as tk

import my_voice
import ghost as ghostlib
import replay_view
from learner import label_for
from tkinter import filedialog, messagebox

BG = "#0a0e13"
SIDE = "#0e1319"
CARD = "#131a22"
RAISED = "#1a222c"
LINE = "#1f2832"
TXT = "#e8edf2"
DIM = "#7d8794"
ACC = "#f5b301"
GOOD = "#22c55e"
GOOD_BG = "#10291b"
BAD = "#ef4444"
PB = "#a78bfa"
FONT = "Segoe UI"
FONTB = "Segoe UI Semibold"


def fmt(sec):
    if sec is None:
        return "--"
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:06.3f}" if m >= 1 else f"{s:.3f}"


def nice_range(lo, hi, ticks=4):
    """Round axis: 1:45.0 / 1:45.5 / 1:46.0 ... instead of 1:45.1 / 1:46.0 / 1:46.9."""
    span = max(hi - lo, 0.2)
    step = next((s for s in (0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 30, 60) if span / s <= ticks), 60)
    lo2 = math.floor((lo - span * 0.06) / step) * step
    hi2 = math.ceil((hi + span * 0.06) / step) * step
    return lo2, hi2, step


def fmt_short(sec):
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:04.1f}" if m >= 1 else f"{s:.1f}"


class Dashboard:
    def __init__(self, engineer, cfg, on_close, data_dir):
        self.e = engineer
        self.cfg = cfg
        self.on_close = on_close
        self.dir = os.path.join(data_dir, "sessions")
        self.overlay = None
        self.cache = {}            # path -> (mtime, data)
        self.files = []
        self.selected = None
        self.sel_mtime = None
        self.corner_ids = None
        self._redraw_job = None

        r = self.root = tk.Tk()
        r.title("Race Engineer")
        r.configure(bg=BG)
        try:
            r.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
        except Exception:
            pass
        r.geometry(cfg.get("app_geometry", "1280x820"))
        r.minsize(980, 640)
        r.protocol("WM_DELETE_WINDOW", self._close)

        # ---------------- sidebar ----------------
        side = tk.Frame(r, bg=SIDE, width=280)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(side, bg=ACC, height=3).pack(fill="x")
        tk.Label(side, text="RACE ENGINEER", fg=ACC, bg=SIDE, font=(FONTB, 15),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 0))
        tk.Label(side, text=f"for RaceRoom   \u00b7   v{getattr(engineer, 'version', '?')}", fg=DIM, bg=SIDE,
                 font=(FONT, 9), anchor="w").pack(fill="x", padx=16)
        self.l_update = tk.Label(side, text="Checking for updates...", fg=DIM, bg=SIDE, font=(FONT, 8),
                                 anchor="w", justify="left", wraplength=250, cursor="hand2")
        self.l_update.pack(fill="x", padx=16)
        self.l_update.bind("<Button-1>", lambda ev: self._check_updates())
        self.update_state = None
        self._check_updates()

        live = tk.Frame(side, bg=CARD)
        live.pack(fill="x", padx=12, pady=12)
        self.l_status = tk.Label(live, text="", fg=GOOD, bg=CARD, font=(FONT, 9, "bold"), anchor="w")
        self.l_status.pack(fill="x", padx=10, pady=(8, 0))
        self.l_track = tk.Label(live, text="", fg=TXT, bg=CARD, font=(FONT, 10), anchor="w",
                                justify="left", wraplength=240)
        self.l_track.pack(fill="x", padx=10)
        self.l_live = tk.Label(live, text="", fg=DIM, bg=CARD, font=("Consolas", 9), anchor="w",
                               justify="left")
        self.l_live.pack(fill="x", padx=10, pady=(4, 8))

        # ask your engineer: type, or push the radio button and talk
        ask = tk.Frame(side, bg=CARD)
        ask.pack(fill="x", padx=12, pady=(0, 10))
        tk.Label(ask, text="ASK YOUR ENGINEER", fg=DIM, bg=CARD, font=(FONTB, 8), anchor="w").pack(fill="x", padx=10, pady=(8, 2))
        row = tk.Frame(ask, bg=CARD)
        row.pack(fill="x", padx=10)
        self.ask_var = tk.StringVar(value="")
        ent = tk.Entry(row, textvariable=self.ask_var, bg=BG, fg=TXT, insertbackground=TXT, relief="flat",
                       font=(FONT, 9))
        ent.pack(side="left", fill="x", expand=True, ipady=4)
        ent.bind("<Return>", lambda ev: self._ask())
        tk.Button(row, text="Ask", command=self._ask, bg=ACC, fg="#000", relief="flat", bd=0, padx=10,
                  font=(FONTB, 9), cursor="hand2").pack(side="left", padx=(6, 0))
        self.l_answer = tk.Label(ask, text="e.g. \"how's my pace?\", \"how can I catch the car ahead?\"",
                                 fg=DIM, bg=CARD, font=(FONT, 8), anchor="w", justify="left", wraplength=250)
        self.l_answer.pack(fill="x", padx=10, pady=(4, 0))
        self.b_radio = tk.Button(ask, text="", command=self._learn_radio_button, bg=CARD, fg=TXT, relief="flat",
                                 bd=0, anchor="w", font=(FONT, 8), cursor="hand2", activebackground=RAISED)
        self.b_radio.pack(fill="x", padx=6, pady=(2, 8))

        btns = tk.Frame(side, bg=SIDE)
        btns.pack(fill="x", padx=12)
        self.b_overlay = self._button(btns, "Overlay: ON", self._toggle_overlay)
        self.b_ovreset = self._button(btns, "\u21ba  Reset overlay (Home key)", lambda: self.e.command("overlay_reset"))
        self.b_voice = self._button(btns, "Voice", lambda: self.e.command("voice"))
        self.b_coach = self._button(btns, "Coaching: ON", lambda: self.e.command("coach"))
        self.b_spot = self._button(btns, "Spotter: ON", lambda: self.e.command("spotter"))
        self.b_chat = self._button(btns, "Radio: Normal", lambda: self.e.command("chatter"))
        self.b_cloud = self._button(btns, "Online leaderboard", self._toggle_cloud)
        self.b_rec = self._button(btns, "Record my voice", self._record)
        self.l_rec = tk.Label(side, text="", fg=ACC, bg=SIDE, font=(FONT, 9), anchor="w",
                              justify="left", wraplength=250)
        self.l_rec.pack(fill="x", padx=16)
        self.rec_state = None      # None | "recording" | ("done", msg)

        tk.Label(side, text="VOLUME", fg=DIM, bg=SIDE, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 0))
        self.vol_scales = {}
        for key, label in (("voice_volume", "Engineer"), ("spotter_volume", "Spotter")):
            row = tk.Frame(side, bg=SIDE)
            row.pack(fill="x", padx=12)
            tk.Label(row, text=label, fg=TXT, bg=SIDE, font=(FONT, 9), width=8, anchor="w").pack(side="left")
            sc = tk.Scale(row, from_=0, to=150, orient="horizontal", showvalue=True, resolution=5,
                          bg=SIDE, fg=TXT, troughcolor=CARD, highlightthickness=0, bd=0,
                          activebackground=ACC, sliderrelief="flat", font=(FONT, 8), length=170,
                          command=lambda val, k=key: self._set_volume(k, val))
            sc.set(int(self.cfg.get(key, 100)))
            sc.pack(side="left", fill="x", expand=True)
            self.vol_scales[key] = sc

        tk.Label(side, text="STREAM / FULLSCREEN OVERLAY", fg=DIM, bg=SIDE, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        self.l_web = tk.Label(side, text="", fg=TXT, bg=SIDE, font=("Consolas", 9), anchor="w")
        self.l_web.pack(fill="x", padx=16)
        self.b_web = self._button(side, "\u29c9  Copy overlay link (for OBS)", self._copy_web)
        self.b_web.pack_configure(padx=12)
        self.b_steam = self._button(side, "\u29c9  Copy Steam launch option", self._copy_steam)
        self.b_steam.pack_configure(padx=12)
        self.b_ingame = self._button(side, "In-game overlay", lambda: self.e.command("ingame_toggle"))
        self.b_ingame.pack_configure(padx=12)
        self.b_ingame_pos = self._button(side, "", self._cycle_ingame_pos)
        self.b_ingame_pos.pack_configure(padx=12)
        self.b_ingame_size = self._button(side, "", self._cycle_ingame_size)
        self.b_ingame_size.pack_configure(padx=12)

        tk.Label(side, text="PRACTICE MODE", fg=DIM, bg=SIDE, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        tk.Label(side, text="Engineer coaches one corner only", fg=DIM, bg=SIDE,
                 font=(FONT, 8), anchor="w").pack(fill="x", padx=16)
        self.focus_var = tk.StringVar(value="Off")
        self.focus_menu = tk.OptionMenu(side, self.focus_var, "Off")
        self.focus_menu.configure(bg=CARD, fg=TXT, activebackground=LINE, activeforeground=TXT,
                                  relief="flat", highlightthickness=0, font=(FONT, 9))
        self.focus_menu.pack(fill="x", padx=12, pady=4)

        tk.Label(side, text="SESSIONS", fg=DIM, bg=SIDE, font=(FONT, 8, "bold"),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 2))
        lf = tk.Frame(side, bg=SIDE)
        lf.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        sb = tk.Scrollbar(lf)
        sb.pack(side="right", fill="y")
        self.listbox = tk.Listbox(lf, bg=CARD, fg=TXT, selectbackground=ACC, selectforeground="#000",
                                  relief="flat", highlightthickness=0, font=("Consolas", 9),
                                  activestyle="none", yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        sb.config(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        # ---------------- main ----------------
        main = tk.Frame(r, bg=BG)
        main.pack(side="left", fill="both", expand=True, padx=16, pady=14)
        self.h_title = tk.Label(main, text="No sessions yet", fg=TXT, bg=BG, font=(FONTB, 18), anchor="w")
        self.h_title.pack(fill="x")
        self.h_sub = tk.Label(main, text="Drive a few laps and they appear here.", fg=DIM, bg=BG,
                              font=(FONT, 10), anchor="w")
        self.h_sub.pack(fill="x")

        tabbar = tk.Frame(main, bg=BG)
        tabbar.pack(fill="x", pady=(8, 0))
        self.tab_buttons = {}
        for key, label in (("over", "Overview"), ("cmp", "Compare laps"), ("board", "Leaderboard"),
                           ("corners", "Corners"), ("notes", "Setup notes")):
            b = tk.Button(tabbar, text=label, command=lambda k=key: self._show_tab(k), relief="flat",
                          bg=CARD, fg=TXT, activebackground=RAISED, activeforeground=TXT,
                          font=(FONTB, 9), padx=16, pady=5, bd=0, cursor="hand2")
            b.pack(side="left", padx=(0, 4))
            self.tab_buttons[key] = b
        self.tab_over = tk.Frame(main, bg=BG)
        self.tab_over.pack(fill="both", expand=True)
        self.main = main

        tiles = tk.Frame(self.tab_over, bg=BG)
        tiles.pack(fill="x", pady=(10, 8))
        self.tiles = {}
        for key, label in (("best", "BEST LAP"), ("avg", "AVERAGE CLEAN LAP"), ("cons", "CONSISTENCY"),
                           ("laps", "LAPS"), ("rating", "RACE RATING")):
            f = tk.Frame(tiles, bg=CARD)
            f.pack(side="left", fill="x", expand=True, padx=(0, 8))
            tk.Frame(f, bg={"best": PB, "rating": ACC}.get(key, LINE), height=2).pack(fill="x")
            tk.Label(f, text=label, fg=DIM, bg=CARD, font=(FONT, 8, "bold"), anchor="w").pack(fill="x", padx=10, pady=(8, 0))
            v = tk.Label(f, text="--", fg=TXT, bg=CARD, font=("Consolas", 16, "bold"), anchor="w")
            v.pack(fill="x", padx=10, pady=(0, 8))
            self.tiles[key] = v

        row1 = tk.Frame(self.tab_over, bg=BG)
        row1.pack(fill="both", expand=True)
        self.c_laps = self._canvas(row1, side="left", expand=True)
        self.c_prog = self._canvas(row1, side="left", width=360)

        row2 = tk.Frame(self.tab_over, bg=BG)
        row2.pack(fill="both", expand=True, pady=(8, 0))
        self.c_corn = self._canvas(row2, side="left", expand=True)
        self.c_rate = self._canvas(row2, side="left", width=300)
        tf = tk.Frame(row2, bg=CARD)
        tf.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.text = tk.Text(tf, bg=CARD, fg=TXT, relief="flat", wrap="word", font=(FONT, 9),
                            highlightthickness=0, padx=10, pady=8, width=40)
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("h", foreground=ACC, font=(FONT, 9, "bold"))
        self.text.tag_configure("d", foreground=DIM)

        for c in (self.c_laps, self.c_prog, self.c_corn, self.c_rate):
            c.bind("<Configure>", lambda ev: self._schedule_redraw())
        self._build_compare(main)
        self._build_board(main)
        self._build_corners(main)
        self._build_notes(main)
        self.tab = "over"
        self._show_tab("over")
        self._tick()

    # ------------------------------------------------------------------ widgets
    def _button(self, parent, text, cmd):
        b = tk.Button(parent, text=text, command=cmd, bg=CARD, fg=TXT, activebackground=RAISED,
                      activeforeground=TXT, relief="flat", font=(FONT, 9), pady=6, bd=0,
                      anchor="w", padx=12, cursor="hand2")
        b.pack(fill="x", pady=2)
        b._base = CARD
        b.bind("<Enter>", lambda ev: b.config(bg=RAISED))
        b.bind("<Leave>", lambda ev: b.config(bg=b._base))
        return b

    @staticmethod
    def _toggle_style(b, text, on):
        b._base = GOOD_BG if on else CARD
        b.config(text=("\u25cf  " if on else "\u25cb  ") + text, bg=b._base, fg=GOOD if on else DIM)

    def _canvas(self, parent, side, expand=False, width=None):
        kw = {"bg": CARD, "highlightthickness": 0, "height": 220}
        if width:
            kw["width"] = width
        c = tk.Canvas(parent, **kw)
        c.pack(side=side, fill="both", expand=expand, padx=(0, 8) if side == "left" else 0)
        return c

    def attach_overlay(self, overlay):
        self.overlay = overlay

    def _record(self):
        if self.rec_state == "recording":
            return
        self.rec_state = "recording"
        self.rec_end = time.time() + my_voice.RECORD_SECONDS
        path = os.path.join(os.path.dirname(self.dir), "my_voice_sample.wav")

        def work():
            try:
                my_voice.record(path, my_voice.RECORD_SECONDS)
                f0 = my_voice.pitch(path)
                if not f0:
                    self.rec_state = ("done", "Couldn't hear a voice. Check your microphone and try again.")
                    return
                rate = my_voice.speech_rate(path)
                p = self.e.voice.set_my_voice(f0, rate)
                self.e.say(p[5], 3)
                self.rec_state = ("done", f"Got it! Your pitch is {f0:.0f} Hz. 'My Voice' is now your "
                                          f"engineer (F5 switches voices).")
            except Exception as ex:
                self.rec_state = ("done", f"Recording failed: {ex}")
        threading.Thread(target=work, daemon=True).start()

    def _copy_web(self):
        w = getattr(self.e, "web", None)
        if not w:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(w.url(clear=True))
        self.b_web.config(text="\u2713  Copied - paste it into OBS")
        self.root.after(2500, lambda: self.b_web.config(text="\u29c9  Copy overlay link (for OBS)"))

    def _set_volume(self, key, val):
        self.e.voice.set_volume(int(float(val)), spotter=(key == "spotter_volume"))

    POSITIONS = ["bottom-left", "bottom-center", "bottom-right", "top-left", "top-center", "top-right"]

    def _cycle_ingame_pos(self):
        cur = self.cfg.get("ingame_pos", "bottom-left")
        i = self.POSITIONS.index(cur) if cur in self.POSITIONS else 0
        self.cfg["ingame_pos"] = self.POSITIONS[(i + 1) % len(self.POSITIONS)]
        self.cfg["ingame_visible"] = True
        self._live()

    def _cycle_ingame_size(self):
        sizes = [0.7, 0.85, 1.0, 1.2, 1.4]
        cur = float(self.cfg.get("ingame_scale", 1.0))
        nxt = next((s for s in sizes if s > cur + 0.01), sizes[0])
        self.cfg["ingame_scale"] = nxt
        self._live()

    def _copy_steam(self):
        w = getattr(self.e, "web", None)
        if not w:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(f"-webdev -webHudUrl={w.url()}?clear=1&ingame=1")
        self.b_steam.config(text="\u2713  Copied - paste in Steam > Launch options")
        self.root.after(3000, lambda: self.b_steam.config(text="\u29c9  Copy Steam launch option"))

    def _check_updates(self):
        import updater
        self.l_update.config(text="Checking for updates...", fg=DIM)

        def work():
            self.update_state = updater.check_and_update()
        threading.Thread(target=work, daemon=True).start()

    def _show_update_state(self):
        if not self.update_state:
            return
        state, msg = self.update_state
        self.update_state = None
        colors = {"current": DIM, "updated": GOOD, "available": ACC, "error": BAD, "off": DIM}
        self.l_update.config(text=msg + ("" if state == "updated" else "   (click to check again)"),
                             fg=colors.get(state, DIM))

    def _toggle_overlay(self):
        if not self.overlay:
            return
        self.overlay.toggle_visible()

    def _close(self):
        try:
            self.cfg["app_geometry"] = self.root.geometry()
        except Exception:
            pass
        self.on_close()
        self.root.destroy()

    # ------------------------------------------------------------------ data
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
            return c[1] if c else None
        self.cache[path] = (mt, d)
        return d

    def _scan(self):
        files = sorted(glob.glob(os.path.join(self.dir, "*.json")), reverse=True)
        sig = []
        for p in files[:3]:
            try:
                sig.append(os.path.getmtime(p))
            except OSError:
                pass
        if files != self.files or sig != getattr(self, "_sig", None):
            self._sig = sig
            if self.files and files and files[0] not in self.files:
                # a new session just started: jump to it so the overview shows what you're driving
                self.selected = files[0]
            self.files = files
            self.listbox.delete(0, "end")
            for p in files:
                d = self._load(p)
                if not d:
                    self.listbox.insert("end", os.path.basename(p))
                    continue
                valid = [l["time"] for l in d["laps"] if l["valid"]]
                kind = "/".join(t[0] for t in d.get("types", [])) or "-"
                self.listbox.insert("end", f"{d['date'][5:]} {kind:<3} {d['track'][:14]:<14} "
                                           f"{fmt_short(min(valid)) if valid else '--':>7}")
            if self.selected in files:
                i = files.index(self.selected)
            else:
                i = 0
                self.selected = files[0] if files else None
            if files:
                self.listbox.selection_set(i)
            self._redraw()

    def _on_select(self, ev=None):
        sel = self.listbox.curselection()
        if sel and sel[0] < len(self.files):
            self.selected = self.files[sel[0]]
            self._redraw()

    # ------------------------------------------------------------------ loop
    def _tick(self):
        try:
            self._live()
            self._scan()
            if self.selected:
                try:
                    mt = os.path.getmtime(self.selected)
                except OSError:
                    mt = None
                if mt != self.sel_mtime:
                    self._redraw()
        except Exception as ex:
            print("[app]", ex)
        self.root.after(500 if self.rec_state == "recording" else 1500, self._tick)

    def _live(self):
        self._show_update_state()
        ui = self.e.ui
        st = ui.get("status", "waiting")
        self.l_status.config(text={"driving": "LIVE - ON TRACK", "garage": "IN GARAGE", "paused": "PAUSED"}
                             .get(st, "WAITING FOR RACEROOM"), fg=GOOD if st == "driving" else DIM)
        self.l_track.config(text=f"{ui.get('track', '')}\n{ui.get('car', '')}" if ui.get("track") else
                            "Start RaceRoom and get in the car.")
        lines = []
        if st == "driving":
            lines.append(f"Lap {ui.get('lap', '-')}" + (f"/{ui['laps_total']}" if (ui.get('laps_total') or 0) > 0 else ""))
            if ui.get("fuel_laps") is not None:
                lines.append(f"Fuel {ui['fuel_laps']:.1f} laps")
            if ui.get("tyre") is not None:
                lines.append(f"Tyres {ui['tyre'] * 100:.0f}%")
        try:
            lines.append(f"Voice: {self.e.voice.preset_name()} ({self.e.voice.status()})")
        except Exception:
            pass
        if self.rec_state == "recording":
            left = max(0, int(self.rec_end - time.time()))
            self.l_rec.config(text=f"RECORDING ({left}s) - read out loud:\n\"{my_voice.READ_THIS}\""
                              if left else "Analysing your voice...")
        elif isinstance(self.rec_state, tuple):
            self.l_rec.config(text=self.rec_state[1])
        if ui.get("focus"):
            lines.append(f"Practice: {self.e.cn(ui['focus'])}")
        self.l_live.config(text="\n".join(lines))
        if self.overlay:
            self._toggle_style(self.b_overlay, "In-game overlay", self.overlay.visible)
        self._toggle_style(self.b_coach, "Corner coaching", self.e.coaching)
        self._toggle_style(self.b_spot, "Spotter", self.e.spotter.enabled)
        self._toggle_style(self.b_ingame, "In-game overlay (PgUp)", self.cfg.get("ingame_visible", True))
        self.b_ingame_pos.config(text="\u2316  In-game position: " + self.cfg.get("ingame_pos", "bottom-left").replace("-", " "))
        self.b_ingame_size.config(text=f"\u2922  In-game size: {int(float(self.cfg.get('ingame_scale', 1.0)) * 100)}%")
        self._toggle_style(self.b_cloud, "Online leaderboard", self.e.cloud_enabled())
        if getattr(self, "tab", "") == "board":
            self._refresh_people()
        rep = getattr(self.e, "cloud_report", None)
        if getattr(self, "resend_wait", None) and rep and rep[0] >= self.resend_wait:
            self.resend_wait = None
            lines = rep[2] or ["Nothing to send - drive a clean lap first."]
            messagebox.showinfo("Leaderboard", f"Sent as '{rep[1]}':\n\n" + "\n".join(lines[:20]) +
                                "\n\n(If your name is wrong, set it under Settings.)")
            self._load_board()
        self.b_chat.config(text=f"\u25d0  Radio level: {self.e.chatter}")
        self.b_radio.config(text=self._radio_label())
        for key, sc in getattr(self, "vol_scales", {}).items():
            want = int(self.cfg.get(key, 100))
            try:
                if int(float(sc.get())) != want:
                    sc.set(want)
            except Exception:
                pass
        w = getattr(self.e, "web", None)
        self.l_web.config(text=w.url(clear=True) if w else "off (port busy?)")
        try:
            self.b_voice.config(text=f"\u266a  Voice: {self.e.voice.preset_name()}")
        except Exception:
            pass
        # practice menu follows the corners of the current track
        ids = [c["id"] for c in self.e.profile.corners] if self.e.profile else []
        if ids != self.corner_ids:
            self.corner_ids = ids
            menu = self.focus_menu["menu"]
            menu.delete(0, "end")
            menu.add_command(label="Off", command=lambda: self._set_focus(None))
            for cid in ids:
                menu.add_command(label=self.e.cn(cid), command=lambda c=cid: self._set_focus(c))
        self.focus_var.set(self.e.cn(self.e.focus) if self.e.focus else "Off")

    def _ask(self):
        q = self.ask_var.get().strip()
        if not q:
            return
        self.ask_var.set("")
        self.l_answer.config(text=self.e.ask_text(q), fg=TXT)

    def _learn_radio_button(self):
        inp = getattr(self.e, "inputs", None)
        if inp is None or not hasattr(inp, "learn_button"):
            messagebox.showinfo("Race Engineer", "Wheel buttons only work on Windows.")
            return
        self.radio_learning = True

        def got(joy, btn):
            self.cfg.setdefault("wheel_buttons", {})["ask"] = [joy, btn]
            self.radio_learning = False
            self.e.say("Got it. Push that button and ask me anything.", 3)
        inp.learn_button(got)

    def _radio_label(self):
        if getattr(self, "radio_learning", False):
            return "\u25c9  Press the wheel button you want for the radio..."
        wb = (self.cfg.get("wheel_buttons") or {}).get("ask")
        key = (self.cfg.get("hotkeys") or {}).get("ask") or "-"
        st = getattr(self.e, "stt", None)
        extra = "   (listening...)" if getattr(self.e, "listening", False) else (
            "   (setting up...)" if st is not None and st.state == "downloading" else "")
        if wb:
            return f"\u266a  Talk: wheel button {wb[1]} or {key} key{extra}  \u00b7  change"
        return f"\u266a  Talk: press {key}, then ask{extra}  \u00b7  use a wheel button"

    def _set_focus(self, cid):
        self.e.set_focus(cid)
        self.focus_var.set(self.e.cn(cid) if cid else "Off")

    # ------------------------------------------------------------------ drawing
    def _schedule_redraw(self):
        if self._redraw_job:
            try:
                self.root.after_cancel(self._redraw_job)
            except Exception:
                pass
        self._redraw_job = self.root.after(120, self._redraw)

    def _redraw(self):
        self._redraw_job = None
        d = self._load(self.selected) if self.selected else None
        try:
            self.sel_mtime = os.path.getmtime(self.selected) if self.selected else None
        except OSError:
            self.sel_mtime = None
        if not d:
            return
        valid = [l["time"] for l in d["laps"] if l["valid"]]
        live = "   LIVE" if d.get("live") and d.get("id") == (self.e.session or {}).get("id") else ""
        self.h_title.config(text=f"{d['track']}  -  {d['layout']}{live}")
        self.h_sub.config(text=f"{d['car']}   |   {d['date']}   |   {', '.join(d.get('types', [])) or 'Session'}")
        self.tiles["best"].config(text=fmt(min(valid)) if valid else "--", fg=PB if valid else TXT)
        clean = sorted(valid)[:max(1, int(len(valid) * 0.8))] if valid else []
        self.tiles["avg"].config(text=fmt(stats.mean(clean)) if clean else "--")
        self.tiles["cons"].config(text=f"+/-{stats.pstdev(clean):.2f}s" if len(clean) >= 3 else "--")
        self.tiles["laps"].config(text=f"{len(valid)} / {len(d['laps'])}")
        rt = d.get("rating")
        self.tiles["rating"].config(text=f"{rt['overall']}/100" if rt else "--", fg=ACC if rt else TXT)
        self._draw_laps(d)
        self._draw_progress(d)
        self._draw_corners(d)
        self._draw_rating(d)
        self._fill_text(d)
        self._refresh_compare_choices(d)
        if self.tab == "cmp":
            self._draw_compare()
        self._fill_notes(d)
        self._fill_corners(d)

    def _frame(self, c, title):
        c.delete("all")
        w, h = max(c.winfo_width(), 200), max(c.winfo_height(), 150)
        c.create_rectangle(0, 0, w, h, fill=CARD, width=0)
        c.create_rectangle(12, 12, 15, 24, fill=ACC, width=0)
        c.create_text(22, 11, text=title, anchor="nw", fill=DIM, font=(FONTB, 8))
        return w, h

    def _draw_laps(self, d):
        c = self.c_laps
        w, h = self._frame(c, "LAP TIMES  (higher = faster, hollow = didn't count)")
        laps = [l for l in d["laps"] if l.get("time")]
        if not laps:
            c.create_text(w / 2, h / 2, text="Your laps show up here as you drive", fill=DIM, font=(FONT, 9))
            return
        times = [l["time"] for l in laps]
        good = [l["time"] for l in laps if l["valid"]] or times
        med = stats.median(good)
        # the range covers your real pace; out-laps, crashes etc. sit as a marker at the bottom
        lo = min(good + ([d["best_before"]] if d.get("best_before") else []))
        inside = [t for t in times if t <= med * 1.04]
        hi = max(inside) if inside else max(times)
        lo, hi, step = nice_range(lo, hi)
        L, R, T, B = 64, w - 24, 38, h - 30
        n = len(laps)
        X = lambda i: L + (R - L) * (i / max(1, n - 1)) if n > 1 else (L + R) / 2
        Y = lambda t: T + (B - T) * (min(max(t, lo), hi) - lo) / max(1e-6, hi - lo)
        k = 0
        while lo + k * step <= hi + 1e-6:
            tv = lo + k * step
            c.create_line(L, Y(tv), R, Y(tv), fill=LINE)
            c.create_text(L - 8, Y(tv), text=fmt_short(tv), anchor="e", fill=DIM, font=("Consolas", 8))
            k += 1
        every = max(1, -(-n // 15))
        for i in range(0, n, every):
            c.create_text(X(i), B + 14, text=str(laps[i]["n"]), fill=DIM, font=("Consolas", 8))
        # your pace = one line through the laps that counted, shaded underneath
        vp = [(X(i), Y(l["time"])) for i, l in enumerate(laps) if l["valid"] and l["time"] <= hi]
        if len(vp) >= 2:
            c.create_polygon(*[v for p in vp for v in p], vp[-1][0], B, vp[0][0], B, fill="#1f1a0c", outline="")
            c.create_line(*[v for p in vp for v in p], fill=ACC, width=2, capstyle="round", joinstyle="round")
        if d.get("best_before") and lo <= d["best_before"] <= hi:
            y = Y(d["best_before"])
            c.create_line(L, y, R, y, fill=PB, dash=(4, 4))
            c.create_text(R, y - 9, text=f"PB before {fmt_short(d['best_before'])}", anchor="e",
                          fill=PB, font=(FONT, 8))
        best = min(good) if good else None
        for i, l in enumerate(laps):
            x, t = X(i), l["time"]
            if t > hi:          # much slower (out-lap, spin): small marker on the bottom edge
                c.create_polygon(x - 5, B - 9, x + 5, B - 9, x, B - 2, fill=DIM, outline="")
                c.create_text(min(x, R - 22), B - 13, text=fmt_short(t), anchor="s", fill=DIM, font=("Consolas", 7))
                continue
            y = Y(t)
            if not l["valid"]:
                c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=CARD, outline=DIM, width=2)
            elif t == best:
                c.create_oval(x - 9, y - 9, x + 9, y + 9, fill="#2a2140", outline="")
                c.create_oval(x - 5, y - 5, x + 5, y + 5, fill=PB, outline="")
                c.create_text(max(L + 20, min(x, R - 20)), y - 16, text=fmt_short(t), fill=PB,
                              font=("Consolas", 9, "bold"))
            else:
                c.create_oval(x - 4, y - 4, x + 4, y + 4, fill=ACC, outline=CARD, width=2)

    def _draw_progress(self, d):
        c = self.c_prog
        w, h = self._frame(c, "YOUR PROGRESS HERE  (best lap per session)")
        same = []
        for p in sorted(self.files):
            s = self._load(p)
            if s and s.get("profile") == d.get("profile"):
                v = [l["time"] for l in s["laps"] if l["valid"]]
                if v:
                    same.append((s["date"], min(v), p == self.selected))
        if len(same) < 2:
            c.create_text(w / 2, h / 2, text="Drive more sessions on this\ntrack + car to see your progress",
                          fill=DIM, font=(FONT, 9), justify="center")
            if same:
                c.create_text(w / 2, h / 2 + 34, text=fmt(same[0][1]), fill=PB, font=("Consolas", 12, "bold"))
            return
        same = same[-12:]
        vals = [b for _, b, _ in same]
        lo, hi = min(vals), max(vals)
        lo, hi, step = nice_range(lo, hi, ticks=3)
        L, R, T, B = 58, w - 16, 34, h - 28
        n = len(same)
        X = lambda i: L + (R - L) * i / (n - 1)
        Y = lambda t: T + (B - T) * (t - lo) / (hi - lo)
        k = 0
        while lo + k * step <= hi + 1e-6:
            tv = lo + k * step
            c.create_line(L, Y(tv), R, Y(tv), fill=LINE)
            c.create_text(L - 6, Y(tv), text=fmt_short(tv), anchor="e", fill=DIM, font=("Consolas", 8))
            k += 1
        c.create_line(*[v for i, b in enumerate(vals) for v in (X(i), Y(b))], fill=GOOD, width=2)
        for i, (date, b, me) in enumerate(same):
            r = 6 if me else 4
            c.create_oval(X(i) - r, Y(b) - r, X(i) + r, Y(b) + r, fill=ACC if me else GOOD, outline="")
        gain = vals[0] - vals[-1]
        c.create_text(R, h - 6, anchor="se", fill=GOOD if gain > 0 else BAD, font=(FONT, 9, "bold"),
                      text=(f"{gain:.2f}s faster than your first session" if gain > 0
                            else f"{-gain:.2f}s slower than your first session"))

    def _draw_corners(self, d):
        c = self.c_corn
        w, h = self._frame(c, "TIME LOST PER CORNER  (vs your best pass, average)")
        acc = {}
        for l in d["laps"]:
            for cid, loss in (l.get("corners") or {}).items():
                acc.setdefault(int(cid), []).append(loss)
        if not acc:
            c.create_text(w / 2, h / 2, text="Corner data appears after a few clean laps",
                          fill=DIM, font=(FONT, 9))
            return
        items = sorted((k, stats.mean(v)) for k, v in acc.items())
        mx = max(0.05, max(v for _, v in items))
        top, bot = 34, h - 10
        rowh = min(26, (bot - top) / len(items))
        L, R = 46, w - 70
        worst = max(items, key=lambda kv: kv[1])[0]
        for i, (cid, v) in enumerate(items):
            y = top + i * rowh + rowh / 2
            c.create_text(L - 8, y, text=self._clabel(d, cid), anchor="e", fill=TXT, font=("Consolas", 9, "bold"))
            c.create_rectangle(L, y - rowh * 0.3, R, y + rowh * 0.3, fill=LINE, width=0)
            bw = (R - L) * max(0.0, v) / mx
            c.create_rectangle(L, y - rowh * 0.3, L + bw, y + rowh * 0.3,
                               fill=BAD if cid == worst else ACC, width=0)
            c.create_text(R + 8, y, text=f"+{max(0.0, v):.2f}s", anchor="w", fill=TXT, font=("Consolas", 9))

    def _draw_rating(self, d):
        c = self.c_rate
        w, h = self._frame(c, "RACE RATING")
        r = d.get("rating")
        if not r:
            c.create_text(w / 2, h / 2, text="Appears when you finish a race", fill=DIM, font=(FONT, 9))
            return
        c.create_text(14, 30, anchor="nw", text=str(r["overall"]), fill=ACC, font=(FONT, 30, "bold"))
        c.create_text(84, 52, anchor="nw", text="/ 100", fill=DIM, font=(FONT, 11))
        labels = {"pace": "Pace", "consistency": "Consistency", "racecraft": "Racecraft",
                  "clean": "Clean racing", "management": "Race mgmt"}
        y = 92
        step = min(24, (h - 100) / 5)
        for k, lab in labels.items():
            v = r["scores"].get(k, 0)
            c.create_text(14, y, anchor="w", text=lab, fill=TXT, font=(FONT, 9))
            x0, x1 = 112, w - 52
            c.create_rectangle(x0, y - 4, x1, y + 4, fill=LINE, width=0)
            c.create_rectangle(x0, y - 4, x0 + (x1 - x0) * v / 20, y + 4,
                               fill=GOOD if v >= 15 else (ACC if v >= 10 else BAD), width=0)
            c.create_text(w - 10, y, anchor="e", text=f"{v}/20", fill=TXT, font=("Consolas", 9))
            y += step

    def _fill_text(self, d):
        t = self.text
        t.config(state="normal")
        t.delete("1.0", "end")
        r = d.get("rating")
        if r:
            t.insert("end", "TO BECOME A BETTER DRIVER\n", "h")
            for i, tip in enumerate(r.get("tips", [])):
                t.insert("end", f"{i + 1}. {tip}\n")
            if r.get("notes"):
                t.insert("end", "\n")
                for n in r["notes"]:
                    t.insert("end", f"- {n}\n", "d")
            t.insert("end", "\n")
        lost = [l for l in d.get("laps", []) if not l.get("valid") and l.get("why")]
        if lost:
            t.insert("end", "WHY LAPS DIDN'T COUNT\n", "h")
            for l in lost[-8:]:
                t.insert("end", f"Lap {l['n']}  {fmt(l['time'])}\n")
                t.insert("end", f"   {l['why']}\n", "d")
            t.insert("end", "\n")
        t.insert("end", "SETUP IDEAS\n", "h")
        for sev, issue, fix in d.get("setup", [])[:5]:
            t.insert("end", f"{issue}\n")
            t.insert("end", f"   {fix}\n", "d")
        if d.get("summary"):
            t.insert("end", "\nENGINEER'S SUMMARY\n", "h")
            t.insert("end", d["summary"] + "\n")
        t.config(state="disabled")

    # ------------------------------------------------------------------ tabs
    def _show_tab(self, key):
        self.tab = key
        for k, f in (("over", self.tab_over), ("cmp", self.tab_cmp), ("board", self.tab_board),
                     ("corners", self.tab_corners), ("notes", self.tab_notes)):
            if k == key:
                f.pack(fill="both", expand=True)
            else:
                f.pack_forget()
            self.tab_buttons[k].config(bg=ACC if k == key else CARD, fg="#000" if k == key else TXT)
        if key == "cmp":
            self._draw_compare()
        if key == "board":
            self._load_board()

    def _clabel(self, d, cid, short=True):
        prof = self._profile_data(d.get("profile")) if d else None
        return label_for((prof or {}).get("corner_names"), cid, short)

    def _profile_data(self, profile_file):
        path = os.path.join(os.path.dirname(self.dir), profile_file or "")
        return self._load(path) if profile_file and os.path.exists(path) else None

    # ------------------------------------------------------------------ compare laps
    def _build_compare(self, main):
        t = self.tab_cmp = tk.Frame(main, bg=BG)
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=(10, 6))
        self.cmp_a = tk.StringVar(value="")
        self.cmp_b = tk.StringVar(value="")
        menus = []
        for label, var, col in (("Lap A (green)", self.cmp_a, GOOD), ("   vs   Lap B (yellow)", self.cmp_b, ACC)):
            tk.Label(bar, text=label, fg=col, bg=BG, font=(FONT, 10, "bold")).pack(side="left")
            m = tk.OptionMenu(bar, var, "")
            m.configure(bg=CARD, fg=TXT, activebackground=LINE, activeforeground=TXT, relief="flat",
                        highlightthickness=0, font=(FONT, 9), width=24)
            m.pack(side="left", padx=6)
            menus.append(m)
        self.menu_a, self.menu_b = menus
        for text, cmd in (("\u2913  Import friend's lap", self._import_lap), ("\u2912  Share my best lap", self._share_lap)):
            b = tk.Button(bar, text=text, command=cmd, bg=CARD, fg=TXT, activebackground=RAISED,
                          activeforeground=TXT, relief="flat", font=(FONT, 9), padx=10, bd=0, cursor="hand2")
            b.pack(side="right", padx=(6, 0))
        # ghost replay controls
        bar2 = tk.Frame(t, bg=BG)
        bar2.pack(fill="x", pady=(0, 6))

        def btn(parent, text, cmd, accent=False):
            b = tk.Button(parent, text=text, command=cmd, bg=ACC if accent else CARD, fg="#000" if accent else TXT,
                          activebackground=RAISED, activeforeground=TXT, relief="flat",
                          font=(FONTB if accent else FONT, 9), padx=10, bd=0, cursor="hand2")
            b.pack(side="left", padx=(0, 6))
            return b
        self.b_ghost = btn(bar2, "\u25c9  Ghost replay", self._toggle_ghost, accent=True)
        btn(bar2, "\u266a  Engineer debrief", self._ghost_debrief)
        self.b_race_ghost = btn(bar2, "Race lap B while driving", self._race_ghost)
        self.gh_ctrl = tk.Frame(bar2, bg=BG)
        self.b_play = tk.Button(self.gh_ctrl, text="\u25b6  PLAY REPLAY", command=self._ghost_play, bg=GOOD,
                                fg="#000", activebackground="#16a34a", activeforeground="#000", relief="flat",
                                font=(FONTB, 11), padx=18, pady=3, bd=0, cursor="hand2")
        self.b_play.pack(side="left", padx=(0, 10))
        self.b_speed = btn(self.gh_ctrl, "1x", self._ghost_speed)
        btn(self.gh_ctrl, "\u21ba  Restart", lambda: self._ghost_seek(0.0))
        self.b_cam = btn(self.gh_ctrl, "Camera: TV", self._ghost_cam)
        self.b_follow = btn(self.gh_ctrl, "Follow: lap A", self._ghost_follow)
        btn(self.gh_ctrl, "\u2212", lambda: self._ghost_zoom(1 / 1.35))
        btn(self.gh_ctrl, "+", lambda: self._ghost_zoom(1.35))
        self.gh_scale = tk.Scale(self.gh_ctrl, from_=0, to=100, orient="horizontal", showvalue=0, length=260,
                                 bg=BG, fg=TXT, troughcolor=CARD, highlightthickness=0, bd=0, sliderrelief="flat",
                                 command=lambda v: self._ghost_seek(float(v), from_scale=True))
        self.gh_scale.pack(side="left", padx=6)
        self.cmp_info = tk.Label(t, text="", fg=TXT, bg=BG, font=(FONT, 10), anchor="w", justify="left")
        self.cmp_info.pack(fill="x")
        self.c_cmp = tk.Canvas(t, bg=CARD, highlightthickness=0, height=520)
        self.c_cmp.pack(fill="both", expand=True, pady=(6, 0))
        self.c_cmp.bind("<Configure>", lambda ev: self.tab == "cmp" and self._schedule_redraw())
        self.gh_frame = tk.Frame(t, bg=BG)
        self.c_ghost = tk.Canvas(self.gh_frame, bg=CARD, highlightthickness=0)
        self.c_ghost.pack(side="left", fill="both", expand=True, pady=(6, 0))
        self.c_ghost.bind("<Configure>", lambda ev: self.ghost_mode and self._ghost_static())
        self.c_ghost.bind("<MouseWheel>", lambda ev: self._ghost_zoom(1.15 if ev.delta > 0 else 1 / 1.15))
        self.gh_cam, self.gh_zoom, self.gh_follow = "tv", 1.0, "A"
        self.gh_text = tk.Text(self.gh_frame, bg=CARD, fg=TXT, relief="flat", font=(FONT, 10), wrap="word",
                               width=44, padx=12, pady=10, highlightthickness=0, cursor="arrow")
        self.gh_text.pack(side="left", fill="y", padx=(8, 0), pady=(6, 0))
        self.gh_text.tag_configure("h", foreground=ACC, font=(FONTB, 10))
        self.gh_text.tag_configure("bad", foreground=BAD)
        self.gh_text.tag_configure("good", foreground=GOOD)
        self.gh_text.tag_configure("d", foreground=DIM)
        self.ghost_mode = False
        self.gh = None
        self.gh_job = None
        self.cmp_choices = {}
        self.cmp_key = None

    def _refresh_compare_choices(self, d):
        friends = self.e.friend_laps(d["track"], d["layout"])
        key = (d.get("id"), len(d["laps"]), len(friends))
        if key == self.cmp_key:
            return
        self.cmp_key = key
        ch = {}
        prof = self._profile_data(d.get("profile"))
        if prof and prof.get("ref"):
            ch[f"All-time best  {fmt(prof['ref']['lap_time'])}"] = ("ref", None)
        for fl in friends:
            other = fl.get("car_id") not in (None, d.get("car_id"))
            ch[f"{fl['driver']}  {fmt(fl['lap_time'])}" + ("  (other car)" if other else "")] = ("friend", fl["_path"])
        sid = d.get("id")
        for l in d["laps"]:
            if l.get("trace"):
                ch[f"Lap {l['n']}  {fmt(l['time'])}{'' if l['valid'] else ' (invalid)'}"] = ("lap", (sid, l["n"]))
        self.cmp_choices = ch
        names = list(ch)
        for var, menu in ((self.cmp_a, self.menu_a), (self.cmp_b, self.menu_b)):
            m = menu["menu"]
            m.delete(0, "end")
            for nm in names:
                m.add_command(label=nm, command=lambda v=var, x=nm: (v.set(x), self._draw_compare()))
        valid = [l for l in d["laps"] if l.get("trace") and l["valid"]]
        laps = [n for n in names if n.startswith("Lap")]
        if self.cmp_a.get() in names and self.cmp_b.get() in names:
            return
        if names:
            best = min(valid, key=lambda l: l["time"]) if valid else None
            a = names[0] if names[0].startswith("All-time") else (
                next((n for n in laps if best and n.startswith(f"Lap {best['n']} ")), names[0]))
            self.cmp_a.set(a)
            self.cmp_b.set(laps[-1] if laps else names[-1])
        else:
            self.cmp_a.set("")
            self.cmp_b.set("")

    def _trace(self, name):
        kind, ref = self.cmp_choices.get(name, (None, None))
        if kind == "lap":
            sid, n = ref
            return self._load(os.path.join(self.dir, sid, f"lap_{n}.json"))
        if kind == "friend":
            fl = self._load(ref)
            if fl:
                fl = dict(fl)
                fl.setdefault("bin", 4.0)
            return fl
        if kind == "ref":
            d = self._load(self.selected)
            prof = self._profile_data(d.get("profile")) if d else None
            if not prof or not prof.get("ref"):
                return None
            r = prof["ref"]
            return {"bin": 4.0, "v": [round(x * 3.6, 1) for x in r["v"][::2]],
                    "thr": r["thr"][::2], "brk": r["brk"][::2], "t": r["t"][::2],
                    "steer": r["steer"][::2], "x": r["x"][::2], "z": r["z"][::2],
                    "lap_time": r["lap_time"]}
        return None

    def _draw_compare(self):
        if self.ghost_mode:
            self._ghost_build()
            return
        c = self.c_cmp
        c.delete("all")
        w, h = max(c.winfo_width(), 400), max(c.winfo_height(), 300)
        A, B = self._trace(self.cmp_a.get()), self._trace(self.cmp_b.get())
        if not A or not B:
            c.create_text(w / 2, h / 2, fill=DIM, font=(FONT, 10), text="Drive a couple of full laps - "
                          "then pick two laps above to compare them.")
            self.cmp_info.config(text="")
            return
        n = min(len(A["v"]), len(B["v"]))
        binm = A.get("bin", 4.0)
        raw = [B["t"][i] - A["t"][i] for i in range(n)]
        k = 6                                   # smooth out the 1/60 s timing steps
        delta = [sum(raw[max(0, i - k):i + k + 1]) / len(raw[max(0, i - k):i + k + 1]) for i in range(n)]
        delta[-1] = raw[-1]
        L, R = 56, w - 14
        X = lambda i: L + (R - L) * i / max(1, n - 1)
        panels = [("GAP  (B vs A, above = B slower)", 0.26), ("SPEED km/h", 0.34),
                  ("THROTTLE", 0.2), ("BRAKE", 0.2)]
        top = 10
        avail = h - 30
        boxes = []
        for title, frac in panels:
            ph = avail * frac
            boxes.append((top, top + ph - 8, title))
            top += ph
        # corners
        d = self._load(self.selected)
        prof = self._profile_data(d.get("profile")) if d else None
        corners = prof.get("corners", []) if prof else []
        for cn in corners:
            i = cn["apex"] * 2.0 / binm
            if 0 <= i < n:
                c.create_line(X(i), 8, X(i), h - 20, fill=LINE, dash=(2, 4))
                lab = label_for(prof.get("corner_names"), cn["id"], True)
                c.create_text(X(i), h - 10, text=lab + (" \u2022" if cn.get("flat") else ""),
                              fill=GOOD if cn.get("flat") else DIM, font=("Consolas", 8))

        def panel(box, series, lo, hi, colors, fill=False, zero=None, fmt_tick=None):
            y0, y1, title = box
            c.create_rectangle(L, y0, R, y1, outline=LINE)
            c.create_text(L + 6, y0 + 4, anchor="nw", text=title, fill=DIM, font=(FONT, 8, "bold"))
            Y = lambda v: y1 - (y1 - y0) * (v - lo) / max(1e-6, hi - lo)
            if zero is not None:
                c.create_line(L, Y(zero), R, Y(zero), fill=DIM)
            for k in (lo, hi):
                c.create_text(L - 4, Y(k), anchor="e", fill=DIM, font=("Consolas", 7),
                              text=fmt_tick(k) if fmt_tick else f"{k:.0f}")
            for s, col in zip(series, colors):
                step = max(1, n // 900)
                pts = []
                for i in range(0, n, step):
                    pts += (X(i), Y(max(lo, min(hi, s[i]))))
                if len(pts) >= 4:
                    c.create_line(*pts, fill=col, width=2 if col != DIM else 1)

        m = max(0.05, max(abs(x) for x in delta))
        panel(boxes[0], [delta], -m, m, [BAD], zero=0.0, fmt_tick=lambda v: f"{v:+.2f}")
        vmax = max(max(A["v"][:n]), max(B["v"][:n]))
        vmin = min(min(A["v"][:n]), min(B["v"][:n]))
        panel(boxes[1], [A["v"], B["v"]], vmin - 5, vmax + 5, [GOOD, ACC])
        panel(boxes[2], [A["thr"], B["thr"]], 0, 1.05, [GOOD, ACC], fmt_tick=lambda v: f"{v * 100:.0f}%")
        panel(boxes[3], [A["brk"], B["brk"]], 0, 1.05, [GOOD, ACC], fmt_tick=lambda v: f"{v * 100:.0f}%")
        c.create_text(R, h - 10, anchor="e", text="distance along the lap  ->", fill=DIM, font=(FONT, 8))

        # where B gains / loses
        per = []
        for cn in corners:
            i0, i1 = int(cn["s0"] * 2.0 / binm), int(cn["s1"] * 2.0 / binm)
            if 0 <= i0 < i1 < n:
                per.append((cn["id"], (B["t"][i1] - B["t"][i0]) - (A["t"][i1] - A["t"][i0])))
        txt = f"Lap B is {raw[-1]:+.3f}s vs lap A."
        if per:
            lose = max(per, key=lambda x: x[1])
            gain = min(per, key=lambda x: x[1])
            if lose[1] > 0.02:
                txt += f"   Loses most in {label_for(prof.get('corner_names'), lose[0], True)} ({lose[1]:+.2f}s)."
            if gain[1] < -0.02:
                txt += f"   Gains most in {label_for(prof.get('corner_names'), gain[0], True)} ({gain[1]:+.2f}s)."
        self.cmp_info.config(text=txt)

    # ------------------------------------------------------------------ ghost replay
    def _ghost_of(self, name):
        """The chosen lap as a ghost: (Ghost, is_mine) or (None, False)."""
        tr = self._trace(name)
        kind, ref = self.cmp_choices.get(name, (None, None))
        if not tr or not tr.get("t") or len(tr["t"]) < 20:
            return None, False
        if kind == "friend":
            g = ghostlib.Ghost(tr, str(tr.get("driver") or "Friend")[:20], tr.get("lap_time"))
            return g, False
        if kind == "lap":
            sid, n = ref
            d = self._load(os.path.join(self.dir, sid + ".json")) or {}
            lt = next((l["time"] for l in d.get("laps", []) if l.get("n") == n), None)
            return ghostlib.Ghost(tr, f"Lap {n}", lt), True
        return ghostlib.Ghost(tr, "You", tr.get("lap_time")), True

    def _ghost_names(self):
        """(name of lap A's driver, name of lap B's driver) for the texts."""
        A, B = self.gh["A"], self.gh["B"]
        me = "You" if self.gh["a_mine"] else A.name
        other = B.name
        if self.gh["b_mine"] and B.name == "You":
            other = "your best"
        if not self.gh["a_mine"] and me == other:
            other = "lap B"
        return me, other

    def _toggle_ghost(self):
        self.ghost_mode = not self.ghost_mode
        if self.ghost_mode:
            self.c_cmp.pack_forget()
            self.gh_frame.pack(fill="both", expand=True)
            self.gh_ctrl.pack(side="left", padx=(12, 0))
            self.b_ghost.config(text="←  Back to graphs")
            self._ghost_build()
        else:
            self._ghost_play(stop=True)
            self.gh_frame.pack_forget()
            self.gh_ctrl.pack_forget()
            self.c_cmp.pack(fill="both", expand=True, pady=(6, 0))
            self.b_ghost.config(text="\u25c9  Ghost replay")
            self._draw_compare()

    def _ghost_build(self):
        """(Re)load the two laps, the corner analysis and the map for the replay."""
        A, a_mine = self._ghost_of(self.cmp_a.get())
        B, b_mine = self._ghost_of(self.cmp_b.get())
        t = self.gh_text
        t.config(state="normal")
        t.delete("1.0", "end")
        if not A or not B:
            self.gh = None
            self.c_ghost.delete("all")
            t.insert("end", "Pick two laps above (Lap A = you, Lap B = the one to beat).\n\n", "h")
            t.insert("end", "Tip: in the Leaderboard tab, select a driver and click\n'Compare with my best' - "
                            "their lap shows up here as lap B.", "d")
            t.config(state="disabled")
            return
        d = self._load(self.selected) if self.selected else None
        prof = self._profile_data(d.get("profile")) if d else None
        corners = (prof or {}).get("corners", [])
        names = (prof or {}).get("corner_names")
        # the map: any lap that has positions, else your reference lap
        base = next((g for g in (B, A) if g.x and g.z), None)
        if base:
            mx, mz, mbin = base.x, base.z, base.bin
        elif prof and prof.get("ref") and prof["ref"].get("x"):
            mx, mz, mbin = prof["ref"]["x"], prof["ref"]["z"], 2.0
        else:
            mx = mz = None
            mbin = 4.0
        T = self.gh["T"] if self.gh else 0.0
        self.gh = {"A": A, "B": B, "a_mine": a_mine, "b_mine": b_mine, "T": T, "play": False,
                   "speed": self.gh["speed"] if self.gh else 1.0, "map": (mx, mz, mbin),
                   "road": self._road_line(A, B, (mx, mz, mbin)),
                   "corners": corners, "names": names, "last": None}
        me, other = self._ghost_names()
        lab = lambda cid: label_for(names, cid, False)
        found = ghostlib.analyse(A, B, corners, label=lab)
        self.gh["found"] = found
        self.gh_scale.config(to=max(A.lap_time, B.lap_time) + 1.0)
        # analysis panel
        diff = A.lap_time - B.lap_time
        t.insert("end", f"{me if me != 'You' else 'You'}  {fmt(A.lap_time)}   vs   {other}  {fmt(B.lap_time)}\n", "h")
        t.insert("end", (f"{abs(diff):.3f}s slower" if diff > 0 else f"{abs(diff):.3f}s quicker") + "\n\n",
                 "bad" if diff > 0 else "good")
        if not corners:
            t.insert("end", "Drive a clean lap here first so I know the corners.\n", "d")
        losses = [f for f in found if f["total"] > 0.02]
        gains = [f for f in found if f["total"] < -0.02]
        if losses:
            t.insert("end", "WHERE THE TIME GOES\n", "h")
            for i, f in enumerate(losses[:6]):
                tag = f"f{i}"
                t.insert("end", f"{f['label']}   +{f['total']:.2f}s\n", ("bad", tag))
                why = ghostlib.reason_sentence(f, other)
                if why:
                    t.insert("end", why + "\n", tag)
                    t.insert("end", f"Try: {ghostlib.advice(f, other)}.\n\n", ("d", tag))
                else:
                    t.insert("end", "Same inputs - small gains everywhere. Watch the replay.\n\n", ("d", tag))
                self._bind_jump(tag, f)
        if gains:
            t.insert("end", "WHERE YOU'RE QUICKER\n" if me == "You" else f"WHERE {me.upper()} IS QUICKER\n", "h")
            for i, f in enumerate(sorted(gains, key=lambda f: f["total"])[:3]):
                tag = f"g{i}"
                t.insert("end", f"{f['label']}   {f['total']:.2f}s\n", ("good", tag))
                self._bind_jump(tag, f)
        t.insert("end", "\nClick a corner to jump the replay there.", "d")
        t.config(state="disabled")
        self._ghost_static()
        self._ghost_draw()

    def _bind_jump(self, tag, f):
        try:
            self.gh_text.tag_bind(tag, "<Button-1>", lambda ev, f=f: self._ghost_jump(f))
        except Exception:
            pass

    def _ghost_jump(self, f):
        A = self.gh["A"]
        start = max(0, f["a"]["s0"] - int(120 / A.bin))
        self._ghost_seek(A.t[start])

    def _map_pos(self, dist):
        mx, mz, mbin = self.gh["map"]
        if not mx:
            return None
        i = max(0.0, min(len(mx) - 1.001, dist / mbin))
        j, f = int(i), i - int(i)
        return mx[j] + (mx[j + 1] - mx[j]) * f, mz[j] + (mz[j + 1] - mz[j]) * f

    @staticmethod
    def _road_line(A, B, fallback):
        """Middle of the road for the replay camera. We don't know the real track edges,
        so the road is drawn around the average of both racing lines."""
        if A.x and B.x and A.n == B.n and A.bin == B.bin:
            return ([(a + b) / 2 for a, b in zip(A.x, B.x)], [(a + b) / 2 for a, b in zip(A.z, B.z)], A.bin)
        return fallback

    def _ghost_cam(self):
        order = ["tv", "heli", "map"]
        self.gh_cam = order[(order.index(self.gh_cam) + 1) % 3]
        self.b_cam.config(text={"tv": "Camera: TV", "heli": "Camera: Helicopter", "map": "Camera: Track map"}[self.gh_cam])
        self._ghost_static()
        self._ghost_draw()

    def _ghost_follow(self):
        self.gh_follow = "B" if self.gh_follow == "A" else "A"
        self.b_follow.config(text=f"Follow: lap {self.gh_follow}")
        self._ghost_draw()

    def _ghost_zoom(self, f):
        self.gh_zoom = max(0.2, min(5.0, self.gh_zoom * f))
        self._ghost_draw()

    def _ghost_static(self):
        c = self.c_ghost
        c.delete("all")
        if not self.gh or self.gh_cam != "map":
            return
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 300)
        mx, mz, mbin = self.gh["map"]
        if not mx or len(mx) < 10:
            self.gh["tf"] = None
            c.create_text(w / 2, h / 2, text="No track positions in these laps -\nthe gap and analysis still work.",
                          fill=DIM, font=(FONT, 10), justify="center")
            return
        minx, maxx, minz, maxz = min(mx), max(mx), min(mz), max(mz)
        pad = 40
        s = min((w - 2 * pad) / max(1e-6, maxx - minx), (h - 2 * pad - 50) / max(1e-6, maxz - minz))
        ox = (w - (maxx - minx) * s) / 2
        oy = 50 + (h - 50 - (maxz - minz) * s) / 2
        self.gh["tf"] = (minx, maxz, s, ox, oy)
        P = lambda x, z: (ox + (x - minx) * s, oy + (maxz - z) * s)
        step = max(1, len(mx) // 700)
        pts = []
        for i in range(0, len(mx), step):
            pts += P(mx[i], mz[i])
        c.create_line(*pts, fill="#232b35", width=12, capstyle="round", joinstyle="round")
        # where lap A loses (red) / gains (green) - painted on the track
        for f in self.gh.get("found", []):
            if abs(f["total"]) < 0.03:
                continue
            col = BAD if f["total"] > 0 else GOOD
            A = self.gh["A"]
            d0, d1 = f["a"]["s0"] * A.bin, f["a"]["s1"] * A.bin
            seg = []
            dd = d0
            while dd <= d1:
                p = self._map_pos(dd)
                seg += P(*p)
                dd += mbin * step
            if len(seg) >= 4:
                c.create_line(*seg, fill=col, width=4 if abs(f["total"]) < 0.1 else 6, capstyle="round")
        for cn in self.gh["corners"]:
            p = self._map_pos(cn["apex"] * 2.0)
            if p:
                x, y = P(*p)
                c.create_text(x, y - 14, text=label_for(self.gh["names"], cn["id"], True), fill=DIM,
                              font=("Consolas", 8))
        x, y = P(*self._map_pos(0.0))
        c.create_rectangle(x - 2, y - 8, x + 2, y + 8, fill=TXT, width=0)

    def _ghost_draw(self):
        c, g = self.c_ghost, self.gh
        c.delete("dyn")
        if not g:
            return
        A, B, T = g["A"], g["B"], g["T"]
        me, other = self._ghost_names()
        ia, ib = A.idx_at_time(T), B.idx_at_time(T)
        tf = g.get("tf") if self.gh_cam == "map" else None
        if self.gh_cam != "map":
            w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 300)
            replay_view.draw(c, w, h, {
                "A": A, "B": B, "T": T, "base": g["road"], "corners": g["corners"],
                "label": lambda cid: label_for(g["names"], cid, True), "names": (me, other),
                "mode": self.gh_cam, "zoom": self.gh_zoom, "follow": self.gh_follow,
                "col_a": GOOD, "col_b": ACC})
            if not (A.x and B.x):
                c.create_text(w / 2, h - 14, text="One of these laps has no recorded racing line - "
                              "its car follows the other line.", fill=DIM, font=(FONT, 8), tags="dyn")
            c.create_rectangle(0, 0, w, 44, fill=BG, width=0, tags="dyn")
        if tf:
            minx, maxz, s, ox, oy = tf
            for gh, fi, col, nm in ((B, ib, ACC, other), (A, ia, GOOD, me)):
                p = self._map_pos(fi * gh.bin)
                if not p:
                    continue
                x, y = ox + (p[0] - minx) * s, oy + (maxz - p[1]) * s
                c.create_oval(x - 8, y - 8, x + 8, y + 8, fill=col, outline=CARD, width=2, tags="dyn")
                c.create_text(x + 12, y, text=nm, anchor="w", fill=col, font=(FONTB, 9), tags="dyn")
        lead, gap = ghostlib.gap_at_time(A, B, T)
        lead_name = me if lead is A else other
        w = max(c.winfo_width(), 300)
        c.create_text(16, 14, anchor="nw", text=f"{fmt(min(T, max(A.lap_time, B.lap_time)))}", fill=TXT,
                      font=("Consolas", 16, "bold"), tags="dyn")
        txt = "level" if gap < 0.005 else f"{lead_name} ahead by {gap:.2f}s"
        c.create_text(w / 2, 14, anchor="n", text=txt, fill=GOOD if lead is A else ACC,
                      font=(FONTB, 14), tags="dyn")
        va, vb = A.value_at(A.v, ia), B.value_at(B.v, ib)
        c.create_text(w - 16, 12, anchor="ne", text=f"{me}  {va:.0f} km/h", fill=GOOD, font=("Consolas", 10), tags="dyn")
        c.create_text(w - 16, 30, anchor="ne", text=f"{other}  {vb:.0f} km/h", fill=ACC, font=("Consolas", 10), tags="dyn")
        try:
            self.gh_scale.set(T)
        except Exception:
            pass

    def _ghost_seek(self, T, from_scale=False):
        if not self.gh:
            return
        if from_scale and abs(T - self.gh["T"]) < 0.05:
            return
        self.gh["T"] = max(0.0, T)
        self._ghost_draw()

    def _ghost_play(self, stop=False):
        g = self.gh
        if not g:
            return
        g["play"] = False if stop else not g["play"]
        self.b_play.config(text="\u23f8  PAUSE" if g["play"] else "\u25b6  PLAY REPLAY",
                           bg=ACC if g["play"] else GOOD)
        if g["play"]:
            if g["T"] >= max(g["A"].lap_time, g["B"].lap_time):
                g["T"] = 0.0
            g["last"] = time.monotonic()
            self._ghost_tick()

    def _ghost_speed(self):
        if not self.gh:
            return
        order = [0.5, 1.0, 2.0, 4.0]
        sp = order[(order.index(self.gh["speed"]) + 1) % len(order)] if self.gh["speed"] in order else 1.0
        self.gh["speed"] = sp
        self.b_speed.config(text=f"{sp:g}x")

    def _ghost_tick(self):
        g = self.gh
        if not g or not g["play"] or not self.ghost_mode:
            return
        now = time.monotonic()
        g["T"] += (now - (g["last"] or now)) * g["speed"]
        g["last"] = now
        end = max(g["A"].lap_time, g["B"].lap_time) + 0.5
        if g["T"] >= end:
            g["T"] = end
            self._ghost_play(stop=True)
        self._ghost_draw()
        if g["play"]:
            self.root.after(40, self._ghost_tick)

    def _ghost_debrief(self):
        """The engineer talks you through where you lose time to lap B."""
        if not self.gh or not self.ghost_mode:
            A, _ = self._ghost_of(self.cmp_a.get())
            B, _ = self._ghost_of(self.cmp_b.get())
            if not A or not B:
                messagebox.showinfo("Race Engineer", "Pick two laps first (Lap A = you, Lap B = the one to beat).")
                return
            if not self.ghost_mode:
                self._toggle_ghost()
        g = self.gh
        if not g:
            return
        me, other = self._ghost_names()
        A, B, found = g["A"], g["B"], g["found"]
        diff = A.lap_time - B.lap_time
        if me == "You":
            parts = [f"Right, you against {other}. You're {self._spoken_gap(diff)} "
                     f"{'down' if diff > 0 else 'up'} over the lap."]
        else:
            parts = [f"{me} against {other}, {self._spoken_gap(diff)} {'down' if diff > 0 else 'up'}."]
        losses = [f for f in found if f["total"] > 0.03][:3]
        for i, f in enumerate(losses):
            lead = ("Biggest loss is " if i == 0 else "Then ") + f"{f['label']}, {self._spoken_gap(f['total'])}."
            why = ghostlib.reason_sentence(f, other).replace(" m ", " metres ").replace("km/h", "k p h")
            if why:
                adv = ghostlib.advice(f, other)
                parts.append(f"{lead} {why} {adv[0].upper()}{adv[1:]}.")
            else:
                parts.append(lead)
        gains = [f for f in found if f["total"] < -0.05]
        if gains and me == "You":
            best = min(gains, key=lambda f: f["total"])
            parts.append(f"Good news, you're quicker in {best['label']}. Keep that.")
        if not losses:
            parts.append("No big losses anywhere, it's small bits everywhere. Watch the replay for the line.")
        self.e.say(" ".join(p.strip() for p in parts), 2)

    @staticmethod
    def _spoken_gap(x):
        x = abs(x)
        if x < 0.95:
            n = max(1, round(x * 10))
            return "a tenth" if n == 1 else f"{n} tenths"
        return f"{x:.1f} seconds"

    def _race_ghost(self):
        """Use lap B as a ghost while you drive: purple dot on the overlay map, gap to it,
        and after each lap the engineer tells you where you lost time to it."""
        name = self.cmp_b.get()
        kind, ref = self.cmp_choices.get(name, (None, None))
        if self.e.ghost and getattr(self.e, "ghost_name_key", None) == name:
            self.e.set_ghost(None)
            self.e.ghost_name_key = None
            self.b_race_ghost.config(text="Race lap B while driving")
            return
        tr = self._trace(name)
        if not tr:
            messagebox.showinfo("Race Engineer", "Pick the lap you want to race as Lap B first.")
            return
        d = self._load(self.selected) if self.selected else {}
        lap = dict(tr)
        lap.setdefault("track", d.get("track"))
        lap.setdefault("layout", d.get("layout"))
        if kind == "friend":
            lap["driver"] = tr.get("driver") or "Friend"
        elif kind == "lap":
            lap["driver"] = name.split("  ")[0]
            lap["lap_time"] = self._ghost_of(name)[0].lap_time
        else:
            lap["driver"] = "your best"
        self.e.set_ghost(lap)
        self.e.ghost_name_key = name
        self.b_race_ghost.config(text=f"✓ Racing {lap['driver'][:16]} (click to stop)")
        messagebox.showinfo("Race Engineer", f"Racing {lap['driver']}'s {fmt(lap.get('lap_time') or 0)} on "
                            f"{lap['track']}.\n\nPurple dot on the overlay map = them, 'VS' = your gap. "
                            "After every lap the engineer tells you where you lost time to them.")


    def _share_lap(self):
        d = self._load(self.selected) if self.selected else None
        if not d:
            return
        name = f"{self.e.driver_name}_{d['track']}_{d['layout']}".replace(" ", "_")
        path = filedialog.asksaveasfilename(title="Save your best lap to send to a friend",
                                            initialfile=f"{name}.relap", defaultextension=".relap",
                                            filetypes=[("Race Engineer lap", "*.relap")])
        if not path:
            return
        try:
            lap = self.e.export_best_lap(d["profile"], path)
            messagebox.showinfo("Race Engineer", f"Saved your best lap ({fmt(lap['lap_time'])}).\n\n"
                                "Send this file to your friend. They open Compare laps > Import friend's lap.")
        except Exception as ex:
            messagebox.showerror("Race Engineer", f"Couldn't save the lap: {ex}")

    def _import_lap(self):
        path = filedialog.askopenfilename(title="Open your friend's lap",
                                          filetypes=[("Race Engineer lap", "*.relap"), ("All files", "*.*")])
        if not path:
            return
        try:
            lap = self.e.import_lap(path)
        except Exception as ex:
            messagebox.showerror("Race Engineer", f"Couldn't open that lap: {ex}")
            return
        msg = f"Added {lap['driver']}'s lap: {lap['track']} - {lap['layout']}, {fmt(lap['lap_time'])}."
        d = self._load(self.selected) if self.selected else None
        if d and (d["track"], d["layout"]) == (lap["track"], lap["layout"]):
            self.cmp_key = None
            self._refresh_compare_choices(d)
            nm = next((k for k, v in self.cmp_choices.items() if v[0] == "friend" and lap["driver"] in k), None)
            if nm:
                self.cmp_b.set(nm)
                self._draw_compare()
        else:
            msg += "\nPick a session on that track to compare."
        messagebox.showinfo("Race Engineer", msg)

    # ------------------------------------------------------------------ online leaderboard
    def _toggle_cloud(self):
        if not self.e.cloud.available:
            messagebox.showinfo("Race Engineer", "The online leaderboard isn't set up in this version.")
            return
        if not self.e.cloud_enabled():
            name = self.e.driver_name if self.e.driver_name != "Me" else "(your RaceRoom name)"
            ok = messagebox.askyesno(
                "Online leaderboard",
                f"Share your best laps online as {name}?\n\n"
                "Everyone using Race Engineer can then see your name, lap times and the telemetry of "
                "your best laps, and compare with them. Your settings, sessions and voice stay on your PC.\n\n"
                "You can switch it off any time - then your laps are removed again.")
            if not ok:
                return
            self.cfg["share_online"] = True
            self.e.cloud_status = "Uploading your best laps..."
            self.e.cloud_upload(force=True)
        else:
            if messagebox.askyesno("Online leaderboard", "Stop sharing and remove your laps from the leaderboard?"):
                self.cfg["share_online"] = False

                def work():
                    try:
                        self.e.cloud.remove_mine()
                        self.e.cloud_forget_sync()
                        self.e.cloud_status = "Your laps were removed from the leaderboard"
                    except Exception as ex:
                        self.e.cloud_status = f"Couldn't remove laps: {ex}"[:120]
                threading.Thread(target=work, daemon=True).start()
        self._live()

    def _build_board(self, main):
        t = self.tab_board = tk.Frame(main, bg=BG)
        top = tk.Frame(t, bg=BG)
        top.pack(fill="x", pady=(10, 4))
        self.board_title = tk.Label(top, text="", fg=TXT, bg=BG, font=(FONTB, 11), anchor="w")
        self.board_title.pack(side="left")
        for text, cmd in (("\u21bb  Refresh", self._load_board), ("Compare with my best \u2192", self._board_compare),
                          ("\u25c9  Ghost replay \u2192", lambda: self._board_compare(ghost=True)),
                          ("\u21e7  Re-send my laps", self._resend_laps)):
            tk.Button(top, text=text, command=cmd, bg=CARD, fg=TXT, activebackground=RAISED, activeforeground=TXT,
                      relief="flat", font=(FONT, 9), padx=10, bd=0, cursor="hand2").pack(side="right", padx=(6, 0))
        # you + friends
        who = tk.Frame(t, bg=CARD)
        who.pack(fill="x", pady=(4, 4))
        tk.Frame(who, bg=ACC, width=3).pack(side="left", fill="y")
        inner = tk.Frame(who, bg=CARD)
        inner.pack(side="left", fill="x", expand=True, padx=10, pady=8)
        r1 = tk.Frame(inner, bg=CARD)
        r1.pack(fill="x")
        self.me_label = tk.Label(r1, text="", fg=TXT, bg=CARD, font=(FONT, 10), anchor="w")
        self.me_label.pack(side="left")
        self.b_join = tk.Button(r1, text="", command=self._toggle_cloud, bg=ACC, fg="#000", relief="flat",
                                font=(FONTB, 9), padx=12, bd=0, cursor="hand2")
        self.b_join.pack(side="left", padx=10)
        r2 = tk.Frame(inner, bg=CARD)
        r2.pack(fill="x", pady=(8, 0))
        tk.Label(r2, text="Friends (RaceRoom names):", fg=DIM, bg=CARD, font=(FONT, 9)).pack(side="left")
        self.friend_entry = tk.Entry(r2, bg=RAISED, fg=TXT, insertbackground=TXT, relief="flat", font=(FONT, 10), width=18)
        self.friend_entry.pack(side="left", padx=6)
        self.friend_entry.bind("<Return>", lambda ev: self._add_friend())
        tk.Button(r2, text="+ Add friend", command=self._add_friend, bg=RAISED, fg=TXT, relief="flat",
                  font=(FONT, 9), padx=10, bd=0, cursor="hand2").pack(side="left")
        tk.Button(r2, text="Remove selected", command=self._remove_friend, bg=RAISED, fg=TXT, relief="flat",
                  font=(FONT, 9), padx=10, bd=0, cursor="hand2").pack(side="left", padx=6)
        self.friends_label = tk.Label(inner, text="", fg=TXT, bg=CARD, font=(FONT, 9), anchor="w", justify="left",
                                      wraplength=850)
        self.friends_label.pack(fill="x", pady=(6, 0))
        r3 = tk.Frame(t, bg=BG)
        r3.pack(fill="x")
        self.board_filter = "all"
        self.b_filter = tk.Button(r3, text="", command=self._toggle_filter, bg=CARD, fg=TXT, relief="flat",
                                  font=(FONT, 9), padx=10, bd=0, cursor="hand2")
        self.b_filter.pack(side="left")
        self.board_status = tk.Label(t, text="", fg=DIM, bg=BG, font=(FONT, 9), anchor="w", justify="left",
                                     wraplength=900)
        self.board_status.pack(fill="x", pady=(4, 0))
        self.board_list = tk.Listbox(t, bg=CARD, fg=TXT, selectbackground=ACC, selectforeground="#000",
                                     relief="flat", highlightthickness=0, font=("Consolas", 11), activestyle="none")
        self.board_list.pack(fill="both", expand=True, pady=6)
        self.board_list.bind("<Double-Button-1>", lambda ev: self._board_compare())
        self.board_rows = []
        self.board_result = None

    def _friends(self):
        return [f for f in self.cfg.get("friends", []) if isinstance(f, str)]

    def _add_friend(self):
        name = self.friend_entry.get().strip()
        if not name or len(name) > 40:
            return
        fr = self._friends()
        if name.lower() not in [f.lower() for f in fr]:
            fr.append(name)
            self.cfg["friends"] = fr
        self.friend_entry.delete(0, "end")
        self._refresh_people()
        self._load_board()

    def _remove_friend(self):
        sel = self.board_list.curselection()
        name = None
        if sel and sel[0] < len(self.board_rows):
            name = self.board_rows[sel[0]]["driver"]
        if not name:
            name = self.friend_entry.get().strip()
        fr = [f for f in self._friends() if name is None or f.lower() != name.lower()]
        if name and len(fr) != len(self._friends()):
            self.cfg["friends"] = fr
            self._refresh_people()
            self._load_board()
        else:
            messagebox.showinfo("Race Engineer", "Select a friend in the list (or type the name) to remove them.")

    def _toggle_filter(self):
        self.board_filter = "friends" if self.board_filter == "all" else "all"
        self._refresh_people()
        self._load_board()

    def _refresh_people(self):
        name = self.e.driver_name if self.e.driver_name != "Me" else None
        joined = self.e.cloud_enabled()
        if name:
            self.me_label.config(text=f"You:  {name}" + ("   \u2713 on the leaderboard" if joined else "   (not on the leaderboard)"))
        else:
            self.me_label.config(text="You:  drive once in RaceRoom so I know your name")
        self.b_join.config(text="Leave" if joined else "Join with my RaceRoom name")
        fr = self._friends()
        self.friends_label.config(text=("\u2605 " + "    \u2605 ".join(fr)) if fr else
                                  "No friends added yet - type their RaceRoom name exactly as it shows in the game.")
        self.b_filter.config(text="Showing: everyone  (click for friends only)" if self.board_filter == "all"
                             else "Showing: you + friends  (click for everyone)")

    def _load_board(self):
        self._refresh_people()
        d = self._load(self.selected) if self.selected else None
        if not d:
            return
        self.board_title.config(text=f"{d['track']} - {d['layout']}   \u00b7   best lap per driver and car")
        if not self.e.cloud.available:
            self.board_status.config(text="The online leaderboard isn't set up in this version.")
            return
        self.board_status.config(text="Loading..." + ("" if self.e.cloud_enabled() else
                                 "   (you're not sharing yet - switch on 'Online leaderboard' on the left to join)"))
        track, layout = d["track"], d["layout"]

        def work():
            try:
                self.board_result = ("ok", self.e.cloud.leaderboard(track, layout), d)
            except Exception as ex:
                self.board_result = ("err", str(ex), d)
        threading.Thread(target=work, daemon=True).start()
        self.root.after(300, self._poll_board)

    def _poll_board(self):
        if self.board_result is None:
            self.root.after(300, self._poll_board)
            return
        kind, rows, d = self.board_result
        self.board_result = None
        self.board_list.delete(0, "end")
        self.board_rows = []
        if kind == "err":
            self.board_status.config(text=f"Couldn't load the leaderboard: {rows}"[:200])
            return
        if not rows:
            self.board_status.config(text="Nobody has shared a lap here yet - be the first.")
            return
        me = self.e.driver_name
        friends = {f.lower() for f in self._friends()}
        if self.board_filter == "friends":
            rows = [r for r in rows if r["driver"] == me or r["driver"].lower() in friends]
            if not rows:
                self.board_status.config(text="None of your friends has shared a lap here yet.")
                return
        best = rows[0]["lap_time"]
        for i, r in enumerate(rows):
            gap = "" if i == 0 else f"+{r['lap_time'] - best:.3f}"
            car = (r.get("car") or f"car {r.get('car_id')}")[:22]
            mark = "\u25b6" if r["driver"] == me else ("\u2605" if r["driver"].lower() in friends else " ")
            self.board_list.insert("end", f"{mark}{i + 1:>3}  {r['driver'][:20]:<20}  {fmt(r['lap_time']):>9}  {gap:>8}   {car}")
            self.board_rows.append(r)
        missing = [f for f in self._friends() if f.lower() not in {r["driver"].lower() for r in rows}]
        extra = f"   \u00b7   Not here yet: {', '.join(missing)}" if missing else ""
        self.board_status.config(text=(self.e.cloud_status + "   \u00b7   " if self.e.cloud_status else "")
                                 + "\u25b6 you   \u2605 friend   \u00b7   select a driver > 'Compare with my best'" + extra)

    def _resend_laps(self):
        if not self.e.cloud_enabled():
            messagebox.showinfo("Race Engineer", "Switch on 'Online leaderboard' on the left first.")
            return
        self.e.cloud_status = "Sending all your best laps again..."
        self.resend_wait = time.time()
        self.e.cloud_upload(force=True)

    def _board_compare(self, ghost=False):
        self.board_want_ghost = ghost
        sel = self.board_list.curselection()
        if not sel or sel[0] >= len(self.board_rows):
            messagebox.showinfo("Race Engineer", "Select a driver in the list first.")
            return
        row = self.board_rows[sel[0]]
        self.board_status.config(text=f"Downloading {row['driver']}'s lap...")

        def work():
            try:
                lap = self.e.cloud.lap(row["id"])
                self.e.import_lap_data(lap)
                self.board_result = ("cmp", lap, None)
            except Exception as ex:
                self.board_result = ("cmperr", str(ex), None)
        threading.Thread(target=work, daemon=True).start()
        self.root.after(300, self._poll_compare)

    def _poll_compare(self):
        if self.board_result is None:
            self.root.after(300, self._poll_compare)
            return
        kind, lap, _ = self.board_result
        self.board_result = None
        if kind == "cmperr":
            self.board_status.config(text=f"Couldn't download that lap: {lap}"[:200])
            return
        d = self._load(self.selected)
        self.cmp_key = None
        self._refresh_compare_choices(d)
        nm = next((k for k, v in self.cmp_choices.items() if v[0] == "friend" and k.startswith(lap["driver"])), None)
        prof = self._profile_data(d.get("profile"))
        mine = next((k for k in self.cmp_choices if k.startswith("All-time best")), None)
        if nm:
            self.cmp_b.set(nm)
        if mine:
            self.cmp_a.set(mine)
        self._show_tab("cmp")
        if getattr(self, "board_want_ghost", False) and not self.ghost_mode:
            self._toggle_ghost()
        elif self.ghost_mode:
            self._ghost_build()

    # ------------------------------------------------------------------ corners (your own names)
    def _build_corners(self, main):
        t = self.tab_corners = tk.Frame(main, bg=BG)
        self.corners_title = tk.Label(t, text="", fg=TXT, bg=BG, font=(FONTB, 11), anchor="w")
        self.corners_title.pack(fill="x", pady=(10, 2))
        tk.Label(t, text="The engineer numbers corners in driving order. Type the real number (e.g. 5) "
                         "or a name (e.g. Bus Stop) - used on the radio, overlay and graphs. "
                         "Green = flat out.", fg=DIM, bg=BG, font=(FONT, 9), anchor="w", justify="left",
                 wraplength=900).pack(fill="x")
        self.corner_rows = tk.Frame(t, bg=BG)
        self.corner_rows.pack(fill="both", expand=True, pady=8)
        tk.Button(t, text="Save corner names", command=self._save_corner_names, bg=ACC, fg="#000",
                  relief="flat", font=(FONTB, 10), padx=16, pady=4, bd=0).pack(anchor="w")
        self.corner_entries = {}
        self.corners_key = None

    def _fill_corners(self, d):
        prof = self._profile_data(d.get("profile"))
        key = (d.get("profile"), len((prof or {}).get("corners", [])), json.dumps((prof or {}).get("corner_names", {})))
        if key == self.corners_key:
            return
        self.corners_key = key
        self.corners_title.config(text=f"{d['track']} - {d['layout']}   |   {d['car']}")
        for w in self.corner_rows.winfo_children():
            w.destroy()
        self.corner_entries = {}
        corners = (prof or {}).get("corners", [])
        if not corners:
            tk.Label(self.corner_rows, text="Drive one clean lap here and the corners appear.", fg=DIM, bg=BG,
                     font=(FONT, 10)).pack(anchor="w")
            return
        names = (prof or {}).get("corner_names", {})
        cols = 2 if len(corners) > 10 else 1
        per = (len(corners) + cols - 1) // cols
        for i, cn in enumerate(corners):
            row = tk.Frame(self.corner_rows, bg=CARD)
            row.grid(row=i % per, column=i // per, sticky="we", padx=(0, 10), pady=2)
            flat = cn.get("flat")
            tk.Label(row, text=f"#{cn['id']:<2}", fg=GOOD if flat else ACC, bg=CARD, font=("Consolas", 10, "bold"),
                     width=4).pack(side="left", padx=(8, 0))
            info = f"{cn['apex'] * 2:>5.0f} m   {cn.get('dir', ''):<5} {cn.get('angle', '')}\u00b0   " + \
                   ("flat out" if flat else "braking")
            tk.Label(row, text=info, fg=DIM, bg=CARD, font=("Consolas", 9), width=30, anchor="w").pack(side="left")
            ent = tk.Entry(row, bg=RAISED, fg=TXT, insertbackground=TXT, relief="flat", font=(FONT, 10), width=14)
            ent.insert(0, names.get(str(cn["id"]), ""))
            ent.pack(side="left", padx=8, pady=4)
            self.corner_entries[cn["id"]] = ent
        self.corner_profile = d.get("profile")

    def _save_corner_names(self):
        if not self.corner_entries:
            return
        names = {cid: e.get() for cid, e in self.corner_entries.items()}
        if self.e.set_corner_names(self.corner_profile, names):
            self.cache.pop(os.path.join(os.path.dirname(self.dir), self.corner_profile), None)
            self.corners_key = None
            self._redraw()
            messagebox.showinfo("Race Engineer", "Corner names saved.")

    # ------------------------------------------------------------------ setup notes
    def _build_notes(self, main):
        t = self.tab_notes = tk.Frame(main, bg=BG)
        self.notes_title = tk.Label(t, text="", fg=TXT, bg=BG, font=(FONT, 11, "bold"), anchor="w")
        self.notes_title.pack(fill="x", pady=(10, 2))
        tk.Label(t, text="Write what you changed in the garage (e.g. 'front anti-roll bar -2, rear wing +1'). "
                         "After 3 clean laps the engineer tells you if it helped.",
                 fg=DIM, bg=BG, font=(FONT, 9), anchor="w", justify="left", wraplength=900).pack(fill="x")
        sugbox = tk.Frame(t, bg=CARD)
        sugbox.pack(fill="x", pady=(8, 4))
        tk.Frame(sugbox, bg=ACC, width=3).pack(side="left", fill="y")
        inner = tk.Frame(sugbox, bg=CARD)
        inner.pack(side="left", fill="x", expand=True, padx=12, pady=8)
        tk.Label(inner, text="YOUR ENGINEER SUGGESTS", fg=ACC, bg=CARD, font=(FONTB, 8), anchor="w").pack(fill="x")
        self.sug_label = tk.Label(inner, text="", fg=TXT, bg=CARD, font=(FONT, 11), anchor="w", justify="left",
                                  wraplength=760)
        self.sug_label.pack(fill="x", pady=(2, 6))
        brow = tk.Frame(inner, bg=CARD)
        brow.pack(fill="x")
        self.b_sug_ok = tk.Button(brow, text="\u2713  I've made this change", command=self._accept_suggestion,
                                  bg=ACC, fg="#000", relief="flat", font=(FONTB, 9), padx=12, bd=0, cursor="hand2")
        self.b_sug_ok.pack(side="left")
        self.b_sug_skip = tk.Button(brow, text="Suggest something else", command=self._skip_suggestion,
                                    bg=RAISED, fg=TXT, relief="flat", font=(FONT, 9), padx=12, bd=0, cursor="hand2")
        self.b_sug_skip.pack(side="left", padx=6)
        self.b_sug_lock = tk.Button(brow, text="My car doesn't have this setting", command=self._lock_suggestion,
                                    bg=RAISED, fg=TXT, relief="flat", font=(FONT, 9), padx=12, bd=0, cursor="hand2")
        self.b_sug_lock.pack(side="left")
        self.l_locks = tk.Label(inner, text="", fg=DIM, bg=CARD, font=(FONT, 8), anchor="w", cursor="hand2")
        self.l_locks.pack(fill="x", pady=(6, 0))
        self.l_locks.bind("<Button-1>", lambda ev: self._clear_locks())
        self.suggestion = None
        tk.Label(t, text="Or write your own change:", fg=DIM, bg=BG, font=(FONT, 9), anchor="w").pack(fill="x", pady=(6, 0))
        row = tk.Frame(t, bg=BG)
        row.pack(fill="x", pady=6)
        self.note_entry = tk.Text(row, height=3, bg=CARD, fg=TXT, insertbackground=TXT, relief="flat",
                                  font=(FONT, 10), wrap="word", padx=8, pady=6)
        self.note_entry.pack(side="left", fill="x", expand=True)
        tk.Button(row, text="Save change", command=self._save_note, bg=ACC, fg="#000", relief="flat",
                  font=(FONT, 10, "bold"), padx=16, bd=0).pack(side="left", fill="y", padx=(8, 0))
        self.notes_view = tk.Text(t, bg=CARD, fg=TXT, relief="flat", wrap="word", font=(FONT, 10),
                                  highlightthickness=0, padx=12, pady=10)
        self.notes_view.pack(fill="both", expand=True, pady=(6, 0))
        self.notes_view.tag_configure("h", foreground=ACC, font=(FONT, 10, "bold"))
        self.notes_view.tag_configure("d", foreground=DIM)
        self.notes_view.tag_configure("g", foreground=GOOD)
        self.notes_view.tag_configure("b", foreground=BAD)
        self.notes_profile = None

    def _show_suggestion(self):
        if not self.notes_profile:
            return
        sug = self.e.setup_suggestion(self.notes_profile)
        self.suggestion = sug
        pending = any(n.get("result") is None for n in self.e.load_notes().get(self.notes_profile, []))
        if pending:
            self.sug_label.config(text="Testing your last change - drive 3 clean laps and I'll tell you if it worked.")
        elif sug:
            again = "  (it helped before)" if sug.get("again") else ""
            self.sug_label.config(text=f"{sug['change']}.\nWhy: {sug['issue'].lower()}.{again}")
        else:
            self.sug_label.config(text="No setup change needed right now - or drive a few clean laps so I can judge the car.")
        state = "normal" if (sug and not pending) else "disabled"
        self.b_sug_ok.config(state=state)
        self.b_sug_skip.config(state=state)
        self.b_sug_lock.config(state=state)
        locks = sorted(self.e.car_locks(self.notes_profile))
        from setup_analyzer import GROUP_NAMES
        self.l_locks.config(text=("Not adjustable on this car: " + ", ".join(GROUP_NAMES.get(g, g) for g in locks)
                                  + "   (click to reset)") if locks else "")

    def _accept_suggestion(self):
        if self.suggestion and self.notes_profile:
            self.e.accept_suggestion(self.notes_profile, self.suggestion)
            d = self._load(self.selected)
            if d:
                self._fill_notes(d)

    def _lock_suggestion(self):
        if self.suggestion and self.notes_profile:
            self.e.lock_suggestion(self.notes_profile, self.suggestion)
            self._show_suggestion()

    def _clear_locks(self):
        if self.notes_profile and messagebox.askyesno(
                "Race Engineer", "Let the engineer suggest all settings again for this car?"):
            self.e.set_car_lock(self.notes_profile, None, locked=False)
            self._show_suggestion()

    def _skip_suggestion(self):
        if self.suggestion:
            self.e.skip_suggestion(self.suggestion["change_key"])
            self._show_suggestion()

    def _save_note(self):
        text = self.note_entry.get("1.0", "end").strip()
        if not text or not self.notes_profile:
            return
        self.e.add_setup_note(self.notes_profile, text, self.notes_title.cget("text"))
        self.note_entry.delete("1.0", "end")
        d = self._load(self.selected)
        if d:
            self._fill_notes(d)

    def _fill_notes(self, d):
        self.notes_profile = d.get("profile")
        self.notes_title.config(text=f"{d['track']} - {d['layout']}   |   {d['car']}")
        notes = self.e.load_notes().get(self.notes_profile, [])
        self._show_suggestion()
        v = self.notes_view
        v.config(state="normal")
        v.delete("1.0", "end")
        if not notes:
            v.insert("end", "No setup changes saved for this track and car yet.", "d")
        for nt in reversed(notes):
            v.insert("end", nt["date"] + "\n", "h")
            v.insert("end", nt["note"] + "\n")
            if nt.get("result"):
                dl = nt.get("delta")
                v.insert("end", "Engineer: " + nt["result"] + "\n",
                         "g" if (dl is not None and dl < -0.1) else ("b" if (dl is not None and dl > 0.1) else "d"))
            else:
                v.insert("end", "Waiting for 3 clean laps with this setup...\n", "d")
            v.insert("end", "\n")
        v.config(state="disabled")

    def run(self):
        self.root.mainloop()
