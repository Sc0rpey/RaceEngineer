"""
Live overlay window: always on top, drag it anywhere (RaceRoom must run in
borderless / windowed mode to see it over the game).

  * scrolling throttle (green) and brake (red) trace, last 8 seconds
  * faint dashed lines = what you did at the same spot on your best lap
  * white thin line = speed
  * track map coloured by your inputs: red brake, green full throttle,
    yellow partial throttle, grey coasting; faint line = best lap
  * engineer messages, fuel, tyres, delta, current corner
"""
import tkinter as tk

BG = "#0a0e13"
PANEL = "#10151c"
RAISED = "#161d26"
GRID = "#1b222b"
THR = "#22c55e"
BRK = "#ef4444"
THR_G = "#1f6a3e"
BRK_G = "#7c2b2b"
THR_FILL = "#0c1f14"
BRK_FILL = "#241011"
TXT = "#e8edf2"
DIM = "#7d8794"
ACC = "#f5b301"
GHOST = "#a78bfa"      # ghost car (purple)
MAPCOL = {"b": BRK, "t": THR, "p": ACC, "c": "#5b6573"}
UI = "Segoe UI"
UIB = "Segoe UI Semibold"
NUM = "Consolas"


class Overlay:
    W, TRACE_W, H = 680, 460, 200
    WINDOW_S = 8.0

    def __init__(self, engineer, cfg, on_close, master=None, hide_on_close=False):
        self.e = engineer
        self.hide_on_close = hide_on_close      # the app window is elsewhere: X only hides the overlay
        self.cfg = cfg
        self.on_close = on_close
        self.view = "trace"
        self.master = master
        self.visible = True
        r = self.root = tk.Toplevel(master) if master is not None else tk.Tk()
        r.title("Race Engineer")
        r.configure(bg=BG)
        try:
            import os
            r.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
        except Exception:
            pass
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        try:
            r.attributes("-alpha", float(cfg.get("overlay_opacity", 0.92)))
        except tk.TclError:
            pass
        x, y = self._on_screen(*cfg.get("overlay_pos", [40, 40]))
        r.geometry(f"{self.W}x{self.H + 96}+{x}+{y}")

        # --- accent strip + title bar ---
        tk.Frame(r, bg=ACC, height=2).pack(fill="x")
        bar = tk.Frame(r, bg=PANEL, height=28)
        bar.pack(fill="x")
        self.dot = tk.Label(bar, text="\u25cf", fg=THR, bg=PANEL, font=(UI, 8))
        self.dot.pack(side="left", padx=(10, 4))
        self.title = tk.Label(bar, text="RACE ENGINEER", fg=ACC, bg=PANEL, font=(UIB, 9))
        self.title.pack(side="left")
        self.track_lbl = tk.Label(bar, text="", fg=DIM, bg=PANEL, font=(UI, 8))
        self.track_lbl.pack(side="left", padx=(10, 0))
        for text, cmd in (("\u2715", self._close), ("Mute", lambda: self.e.command("mute")),
                          ("Coach", lambda: self.e.command("coach")),
                          ("Voice", lambda: self.e.command("voice")),
                          ("Rating", lambda: self._toggle("rating")),
                          ("Setup", lambda: self._toggle("setup")),
                          ("Status", lambda: self.e.command("status"))):
            b = tk.Button(bar, text=text, command=cmd, fg=DIM, bg=PANEL, activebackground=RAISED,
                          activeforeground=TXT, relief="flat", font=(UI, 8), padx=7, pady=1, bd=0,
                          cursor="hand2")
            b.pack(side="right", padx=1, pady=3)
            b.bind("<Enter>", lambda ev, w=b: w.config(bg=RAISED, fg=TXT))
            b.bind("<Leave>", lambda ev, w=b: w.config(bg=PANEL, fg=DIM))
        for w in (bar, self.title, self.track_lbl, self.dot):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag)

        # --- main canvas ---
        c = self.c = tk.Canvas(r, width=self.W, height=self.H, bg=BG, highlightthickness=0)
        c.pack()
        tw, h = self.TRACE_W, self.H
        span = tw - 44
        c.create_rectangle(tw, 0, self.W, h, fill=PANEL, width=0)          # map panel
        for frac in (0.25, 0.5, 0.75):
            c.create_line(0, h * frac, span, h * frac, fill=GRID)
        z = (0, 0, 0, 0)
        z6 = (0, 0, 0, 0, 0, 0)
        self.f_thr = c.create_polygon(*z6, fill=THR_FILL, outline="")
        self.f_brk = c.create_polygon(*z6, fill=BRK_FILL, outline="")
        self.l_spd = c.create_line(*z, fill="#55606d", width=1)
        self.l_gt = c.create_line(*z, fill=THR_G, width=2, dash=(5, 3))
        self.l_gb = c.create_line(*z, fill=BRK_G, width=2, dash=(5, 3))
        self.l_thr = c.create_line(*z, fill=THR, width=2, smooth=False, capstyle="round")
        self.l_brk = c.create_line(*z, fill=BRK, width=2, capstyle="round")
        # pedal bars with tracks and labels
        for x0 in (tw - 38, tw - 20):
            c.create_rectangle(x0, 6, x0 + 14, h - 18, fill=RAISED, width=0)
        self.bar_t = c.create_rectangle(tw - 38, h - 18, tw - 24, h - 18, fill=THR, width=0)
        self.bar_b = c.create_rectangle(tw - 20, h - 18, tw - 6, h - 18, fill=BRK, width=0)
        c.create_text(tw - 31, h - 9, text="T", fill=DIM, font=(UIB, 7))
        c.create_text(tw - 13, h - 9, text="B", fill=DIM, font=(UIB, 7))
        # steering
        c.create_rectangle(0, h - 4, span, h, fill=RAISED, width=0)
        c.create_line(span / 2, h - 7, span / 2, h, fill=DIM)
        self.steer = c.create_rectangle(0, h - 4, 0, h, fill=ACC, width=0)
        # speed / gear / delta / corner
        self.t_speed = c.create_text(12, 8, anchor="nw", fill=TXT, font=(NUM, 22, "bold"), text="")
        self.t_unit = c.create_text(14, 42, anchor="nw", fill=DIM, font=(UIB, 7), text="KM/H")
        self.gear_box = c.create_rectangle(52, 40, 76, 56, fill=RAISED, width=0)
        self.t_gear = c.create_text(64, 48, fill=ACC, font=(NUM, 10, "bold"), text="")
        self.delta_box = c.create_rectangle(0, 0, 0, 0, fill=RAISED, width=0)
        self.t_delta = c.create_text(span - 10, 18, anchor="e", fill=TXT, font=(NUM, 14, "bold"), text="")
        self.t_corner = c.create_text(span - 10, 42, anchor="e", fill=ACC, font=(UIB, 8), text="")
        self.setup_txt = c.create_text(14, 10, anchor="nw", fill=TXT, font=(NUM, 8),
                                       width=self.W - 28, text="", state="hidden")
        self.view_bg = c.create_rectangle(0, 0, self.W, h, fill=BG, width=0, state="hidden")
        c.tag_raise(self.setup_txt)
        self.map_frame = (tw + 10, 10, self.W - 10, h - 10)
        self.map_tick = 0
        self.trace_items = (self.f_thr, self.f_brk, self.l_spd, self.l_gt, self.l_gb, self.l_thr,
                            self.l_brk, self.t_speed, self.t_unit, self.gear_box, self.t_gear,
                            self.delta_box, self.t_delta, self.t_corner)

        # --- bottom: engineer message + info line ---
        mrow = tk.Frame(r, bg=PANEL)
        mrow.pack(fill="x")
        tk.Frame(mrow, bg=ACC, width=3).pack(side="left", fill="y")
        self.msg = tk.Label(mrow, text="", fg=TXT, bg=PANEL, font=(UI, 10), anchor="w",
                            justify="left", wraplength=self.W - 24, height=2, padx=10, pady=2)
        self.msg.pack(side="left", fill="x", expand=True)
        self.info = tk.Label(r, text="", fg=DIM, bg=BG, font=(UI, 8), anchor="w", padx=10, pady=3)
        self.info.pack(fill="x")
        r.protocol("WM_DELETE_WINDOW", self._close)
        self._tick()

    # ------------------------------------------------------------------
    def _drag_start(self, ev):
        self._dx, self._dy = ev.x_root - self.root.winfo_x(), ev.y_root - self.root.winfo_y()

    def _on_screen(self, x, y):
        """Keep the whole title bar reachable, whatever monitor setup."""
        try:
            sw, sh = self.root.winfo_vrootwidth(), self.root.winfo_vrootheight()
            sx, sy = self.root.winfo_vrootx(), self.root.winfo_vrooty()
        except Exception:
            return x, y
        if not sw or not sh:
            return x, y
        x = max(sx - self.W + 120, min(int(x), sx + sw - 120))
        y = max(sy, min(int(y), sy + sh - 60))
        return x, y

    def reset_position(self):
        self.root.geometry("+40+40")
        self.cfg["overlay_pos"] = [40, 40]
        if not self.visible:
            self.toggle_visible()

    def set_view(self, view):
        if view == "trace":
            if self.view != "trace":
                self._toggle(self.view)
        elif self.view != view:
            if self.view != "trace":
                self._toggle(self.view)
            self._toggle(view)

    def _drag(self, ev):
        x, y = self._on_screen(ev.x_root - self._dx, ev.y_root - self._dy)
        self.root.geometry(f"+{x}+{y}")
        self.cfg["overlay_pos"] = [x, y]

    def _close(self):
        if self.master is not None or self.hide_on_close:   # the app keeps running, just hide the overlay
            if self.visible:
                self.toggle_visible()
            return
        self.quit()

    def quit(self):
        self.on_close()
        self.root.destroy()

    def toggle_visible(self):
        self.visible = not self.visible
        if self.visible:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
        else:
            self.root.withdraw()
        self.cfg["overlay"] = self.visible

    def _toggle_setup(self):
        self._toggle("setup")

    def _toggle(self, view):
        self.view = "trace" if self.view == view else view
        hidden = self.view != "trace"
        for item in self.trace_items:
            self.c.itemconfigure(item, state="hidden" if hidden else "normal")
        self.c.itemconfigure(self.view_bg, state="normal" if hidden else "hidden")
        self.c.itemconfigure(self.setup_txt, state="normal" if hidden else "hidden")
        if hidden:
            self.c.tag_raise(self.view_bg)
            self.c.tag_raise(self.setup_txt)
        if self.view == "setup":
            self.e.command("setup")

    # ------------------------------------------------------------------
    def _tick(self):
        try:
            self._draw()
        except Exception as ex:   # never let drawing kill the app
            print("[overlay]", ex)
        self.root.after(33, self._tick)

    def _draw(self):
        e, c, ui = self.e, self.c, self.e.ui
        cmd = ui.pop("overlay_cmd", None)       # from hotkeys (they run in another thread)
        if cmd == "reset":
            self.set_view("trace")
            self.reset_position()
        elif cmd == "cycle":
            order = ["trace", "setup", "rating"]
            self.set_view(order[(order.index(self.view) + 1) % 3] if self.view in order else "trace")
        tw, h = self.TRACE_W, self.H
        span = tw - 44
        trk = ui.get("track", "")
        self.track_lbl.config(text=f"{trk}  \u00b7  {ui.get('car', '')}" if trk else "waiting for RaceRoom")
        self.dot.config(fg=THR if ui.get("status") == "driving" else DIM)
        self.msg.config(text=ui.get("msg", ""))

        try:
            pts = list(e.trace)
        except RuntimeError:
            pts = []
        if self.view == "trace" and len(pts) >= 2:
            now = pts[-1][0]
            top, ht = 6, h - 16
            base = top + ht
            thr, brk, gt, gb, spd = [], [], [], [], []
            for (t, th, br, v, rt, rb, st) in pts:
                age = now - t
                if age > self.WINDOW_S or age < 0:
                    continue
                x = span * (1 - age / self.WINDOW_S)
                thr += (x, top + ht * (1 - th))
                brk += (x, top + ht * (1 - br))
                spd += (x, top + ht * (1 - min(v * 3.6, 320) / 320))
                if rt is not None:
                    gt += (x, top + ht * (1 - rt))
                    gb += (x, top + ht * (1 - rb))
            for item, xy in ((self.l_thr, thr), (self.l_brk, brk), (self.l_spd, spd),
                             (self.l_gt, gt), (self.l_gb, gb)):
                c.coords(item, *(xy if len(xy) >= 4 else (0, 0, 0, 0)))
            for item, xy in ((self.f_thr, thr), (self.f_brk, brk)):
                if len(xy) >= 4:
                    c.coords(item, *xy, xy[-2], base, xy[0], base)
            last = pts[-1]
            bh = h - 24
            c.coords(self.bar_t, tw - 38, h - 18 - bh * last[1], tw - 24, h - 18)
            c.coords(self.bar_b, tw - 20, h - 18 - bh * last[2], tw - 6, h - 18)
            mid = span / 2
            c.coords(self.steer, min(mid, mid + last[6] * mid), h - 4, max(mid, mid + last[6] * mid), h)
        sp = ui.get("speed")
        c.itemconfigure(self.t_speed, text=f"{sp:.0f}" if sp is not None else "--")
        g = ui.get("gear")
        c.itemconfigure(self.t_gear, text=("R" if g == -1 else ("N" if g == 0 else str(g))) if g is not None else "-")
        d = ui.get("delta")
        if d is not None and d > -999:
            c.itemconfigure(self.t_delta, text=f"{d:+.2f}", fill=THR if d < 0 else BRK)
            c.coords(self.delta_box, span - 82, 6, span - 2, 30)
            c.itemconfigure(self.delta_box, fill=THR_FILL if d < 0 else BRK_FILL)
        else:
            c.itemconfigure(self.t_delta, text="")
            c.coords(self.delta_box, 0, 0, 0, 0)
        cor = ui.get("corner")
        rm = ui.get("ref_min")
        lab = (ui.get("corner_label") or (f"T{cor}" if cor else "")).upper()
        c.itemconfigure(self.t_corner, text=(f"{lab}   BEST MIN {rm:.0f}" if cor and rm else lab))

        if self.view == "rating":
            c.itemconfigure(self.setup_txt, text=ui.get("rating") or
                            "RACE RATING\n\nFinish a race and your rating appears here:\n"
                            "pace, consistency, racecraft, clean racing, race management + tips.")
        if self.view == "setup":
            recs = ui.get("setup") or []
            lines = ["SETUP SUGGESTIONS  (from your driving)", ""]
            for sev, issue, fix in recs[:6]:
                mark = "!!" if sev >= 3 else ("! " if sev == 2 else "- ")
                lines.append(f"{mark} {issue}\n     {fix}")
            c.itemconfigure(self.setup_txt, text="\n".join(lines))

        fl, ty = ui.get("fuel_laps"), ui.get("tyre")
        lap, tot = ui.get("lap"), ui.get("laps_total")
        parts = []
        if ui.get("status") != "driving":
            parts.append(ui.get("status", "").upper())
        if lap:
            parts.append(f"LAP {lap}" + (f"/{tot}" if tot and tot > 0 else ""))
        if fl is not None:
            parts.append(f"FUEL {fl:.1f} laps")
        if ty is not None:
            parts.append(f"TYRES {ty * 100:.0f}%")
        if ui.get("cmp"):
            parts.append(ui["cmp"])
        try:
            parts.append(f"{self.e.voice.preset_name()} \u00b7 {self.e.chatter}")
        except Exception:
            pass
        if ui.get("ghost_name") and ui.get("ghost_gap") is not None:
            parts.append(f"VS {ui['ghost_name'].upper()[:12]} {ui['ghost_gap']:+.2f}")
        if not ui.get("coaching"):
            parts.append("COACH OFF")
        if ui.get("muted"):
            parts.append("MUTED")
        self.info.config(text="     ".join(parts))

        self.map_tick += 1
        if self.map_tick % 8 == 0:
            self._draw_map()
        self._draw_ghost()

    def _draw_ghost(self):
        c = self.c
        c.delete("ghost")
        xy, tf = self.e.ui.get("ghost_xy"), getattr(self, "map_tf", None)
        if self.view != "trace" or not xy or not tf:
            return
        minx, maxz, s, ox, oy = tf
        px, py = ox + (xy[0] - minx) * s, oy + (maxz - xy[1]) * s
        c.create_oval(px - 5, py - 5, px + 5, py + 5, fill=GHOST, outline="", tags="ghost")

    def _draw_map(self):
        c, e = self.c, self.e
        c.delete("map")
        if self.view != "trace":
            return
        x0, y0, x1, y1 = self.map_frame
        ref = e.ref_map()
        cur = list(e.map_points)
        xs, zs = (list(ref[0]), list(ref[1])) if ref else ([p[1] for p in cur], [p[2] for p in cur])
        if len(xs) < 10:
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="track map\nafter first lap",
                          fill=DIM, font=("Segoe UI", 8), justify="center", tags="map")
            return
        minx, maxx, minz, maxz = min(xs), max(xs), min(zs), max(zs)
        sx = (x1 - x0) / max(1e-6, maxx - minx)
        sz = (y1 - y0) / max(1e-6, maxz - minz)
        s = min(sx, sz)
        ox = x0 + ((x1 - x0) - (maxx - minx) * s) / 2
        oy = y0 + ((y1 - y0) - (maxz - minz) * s) / 2

        def P(x, z):
            return ox + (x - minx) * s, oy + (maxz - z) * s
        self.map_tf = (minx, maxz, s, ox, oy)

        if ref:
            step = max(1, len(xs) // 500)
            flat = []
            for i in range(0, len(xs), step):
                flat += P(xs[i], zs[i])
            if len(flat) >= 4:
                c.create_line(*flat, fill="#232b35", width=7, tags="map", capstyle="round", joinstyle="round")
        # current lap coloured by inputs
        seg, col = [], None
        for (_, x, z, k) in cur:
            pt = P(x, z)
            if k != col and seg:
                seg += pt
                if len(seg) >= 4:
                    c.create_line(*seg, fill=MAPCOL[col], width=2, tags="map", capstyle="round")
                seg = []
            col = k
            seg += pt
        if len(seg) >= 4:
            c.create_line(*seg, fill=MAPCOL[col], width=2, tags="map", capstyle="round")
        if cur:
            px, py = P(cur[-1][1], cur[-1][2])
            c.create_oval(px - 6, py - 6, px + 6, py + 6, fill="", outline=ACC, width=2, tags="map")
            c.create_oval(px - 3, py - 3, px + 3, py + 3, fill=TXT, outline="", tags="map")

    def run(self):
        if self.master is None:
            self.root.mainloop()
