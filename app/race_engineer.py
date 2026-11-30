"""
RACE ENGINEER for RaceRoom Racing Experience
Offline, self-learning race engineer with live telemetry overlay.

  python race_engineer.py              run with RaceRoom
  python race_engineer.py --demo       try it without the game
  python race_engineer.py --find-buttons   find wheel button numbers for config.json
"""
import argparse
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from engineer import Engineer  # noqa: E402
from voice import Voice  # noqa: E402
from inputs import InputWatcher, find_buttons  # noqa: E402

DEFAULT_CFG = {
    "share_online": False,
    "friends": [],                    # RaceRoom names of your friends (Leaderboard tab)            # online leaderboard: share your best laps (switch in the app)
    "driver_name": "",                # your name on shared laps (empty = your RaceRoom name)
    "voice_preset": "Max",            # Max, Jack (male) | Sophie, Mia (female) | ARIA (AI) | My Voice  - F5 cycles
    "wake_word": True,                # say "Hey <engineer name>" to ask a question (offline, switch in Settings)
    "speaking_style": True,           # pace, pauses and tone learned from your example recordings (style.json)
    "builtin_voices": True,           # app's own voices (downloaded once); False = Windows voices
    "spotter": True,                  # car left / car right / clear
    "chatter": "Normal",              # Full | Normal | Essentials  (spotter always on) - F2 cycles
    "voice_rate": 0,                  # extra speed: -10 (slow) .. 10 (fast)
    "voice_volume": 100,              # engineer volume 0-150 %  (numpad + / - while driving)
    "spotter_volume": 100,            # spotter volume 0-150 %
    "coaching": True,
    "coach_min_loss": 0.08,           # seconds lost in a corner before the engineer comments
    "coach_gap_s": 7,                 # minimum seconds between two corner tips
    "same_advice_cooldown_s": 120,     # don't repeat the same tip for the same corner within this time
    "tyre_wear_pit_level": 0.40,      # tyre wear (1.0 = new) at which the engineer calls you in
    "app": True,                      # the app window for your second screen
    "app_style": "modern",            # "modern" (own window, needs Edge or Chrome) or "classic"
    "app_geometry": "1280x820",
    "overlay": True,
    "web_overlay": True,              # overlay as a web page: OBS browser source / RaceRoom fullscreen
    "web_overlay_port": 8070,
    "ingame_visible": True,           # in-game overlay (Steam launch option): shown or hidden
    "ingame_pos": "bottom-left",      # bottom-left/-center/-right, top-left/-center/-right
    "ingame_scale": 1.0,
    "overlay_opacity": 0.9,
    "overlay_pos": [40, 40],
    "hotkeys": {"status": "F9", "setup": "F10", "coach": "F8", "mute": "F11", "summary": "F7", "rating": "F6", "voice": "F5", "practice": "F4", "spotter": "F3", "chatter": "F2", "vol_up": "NUMPAD+", "vol_down": "NUMPAD-",
                "overlay_reset": "HOME", "overlay_view": "END", "ingame_toggle": "PAGEUP",
                "ask": "INSERT"},
    "wheel_buttons": {"status": [], "setup": [], "coach": [], "mute": [], "summary": [], "rating": [], "voice": [], "practice": [], "spotter": [], "chatter": [], "vol_up": [], "vol_down": [], "overlay_reset": [], "overlay_view": [], "ingame_toggle": [], "ask": []},
    "last_player_name": "",
}


def load_cfg():
    path = os.path.join(HERE, "config.json")
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                user = json.load(f)
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception as e:
            print(f"[config] config.json has an error ({e}), using defaults")
    else:
        save_cfg(cfg)
    return cfg


def save_cfg(cfg):
    keep = {k: cfg[k] for k in DEFAULT_CFG if k in cfg}
    with open(os.path.join(HERE, "config.json"), "w", encoding="utf-8") as f:
        json.dump(keep, f, indent=2)


def _log_to_file():
    """Started without a console window (normal double-click start): keep a log file instead."""
    if sys.stdout is None or sys.stderr is None:
        try:
            os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
            f = open(os.path.join(HERE, "data", "log.txt"), "w", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = f
        except Exception:
            pass


# ---------------------------------------------------------------------- app window
def _browser():
    """Microsoft Edge (on every Windows 10/11 PC) or Google Chrome - both can show a page as an app window."""
    if sys.platform != "win32":
        return None
    cands = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    return next((c for c in cands if os.path.exists(c)), None)


def open_app_window(url, here):
    exe = _browser()
    if not exe:
        print("[app] no Edge / Chrome found - using the classic app window")
        return None
    profile = os.path.join(here, "data", "app_window")
    first = not os.path.exists(os.path.join(profile, "Default"))
    os.makedirs(profile, exist_ok=True)
    import subprocess
    args = [exe, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--disable-sync", "--disable-features=Translate,msEdgeSidebarV2,msHubApps,msEdgeShopping"]
    if first:
        args.append("--window-size=1440,900")      # afterwards the window opens where you left it
    try:
        proc = subprocess.Popen(args, close_fds=True)
    except OSError as ex:
        print("[app] couldn't open the app window:", ex)
        return None
    print(f"[app] app window: {exe}")
    return {"proc": proc, "t": time.time()}


def watch_app_window(win, api, ov, shutdown):
    """Closing the app window closes Race Engineer (like before) - once the window process is gone and
    the page hasn't asked for anything for a few seconds."""
    def check():
        proc = win["proc"]
        now = time.time()
        gone = proc.poll() is not None
        quiet = now - max(api.last_seen, win["t"] + 20) > 6
        # the page says goodbye when its window closes; a reload asks again within a second or two
        said_bye = api.bye_at > 0 and api.last_seen < api.bye_at and now - api.bye_at > 4
        if said_bye or (gone and quiet):
            print("[app] app window closed")
            ov.quit()
            return
        ov.root.after(2000, check)
    ov.root.after(4000, check)


def main():
    _log_to_file()
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="simulated driver, no game needed")
    ap.add_argument("--speed", type=float, default=1.0, help="demo playback speed")
    ap.add_argument("--laps", type=int, default=15, help="demo race length")
    ap.add_argument("--no-overlay", action="store_true")
    ap.add_argument("--text-only", action="store_true", help="print messages instead of speaking")
    ap.add_argument("--find-buttons", action="store_true")
    ap.add_argument("--voices", action="store_true", help="listen to all 5 engineer voices")
    ap.add_argument("--data", default=os.path.join(HERE, "data"))
    args = ap.parse_args()

    if args.find_buttons:
        find_buttons()
        return

    cfg = load_cfg()
    if args.text_only:
        cfg["text_only"] = True
    cfg["sim_speed"] = args.speed if args.demo else 1.0

    holder = {}

    def is_quiet():
        e = holder.get("e")
        t = e.last if e else None
        if t is None or not t.active:
            return True
        return t.speed < 10 or (t.throttle > 0.85 and abs(t.steer) < 0.15 and t.brake < 0.05)

    voice = Voice(cfg, is_quiet=is_quiet, base_dir=HERE)
    if args.voices:
        for i, p in enumerate(voice.presets):
            voice.set_preset(p[0])
            while voice.piper and voice.piper.downloading:
                print("  " + (voice.piper.status or "downloading voice..."), end="\r")
                time.sleep(0.5)
            print(f"Voice {i + 1}: {p[0]}")
            voice.say(p[5], 3)
            time.sleep(0.3)
            while voice.queue:
                time.sleep(0.2)
            time.sleep(4.5)
        print('Pick one: put its name in config.json at "voice_preset", or press F5 while driving.')
        return
    eng = Engineer(args.data, voice, cfg)
    holder["e"] = eng
    if not args.demo:
        eng.start_wake()

    if args.demo:
        from demo_source import DemoSource
        source = DemoSource(laps=args.laps)
        # the simulated driver listens to the engineer and improves
        orig_say = eng.say

        def say_hook(text, *a, **kw):
            ok = orig_say(text, *a, **kw)
            if ok and "Turn " in text and eng.profile:
                try:
                    cid = int(text.split("Turn ", 1)[1].split(",")[0].split(".")[0].split()[0])
                    c = next(c for c in eng.profile.corners if c["id"] == cid)
                    source.coached(c["apex"] * 2.0)
                except Exception:
                    pass
            return ok
        eng.say = say_hook
        eng.strategy.say = say_hook
    else:
        from telemetry import R3EReader
        try:
            source = R3EReader()
        except RuntimeError as e:
            print(e)
            print("Tip: try  python race_engineer.py --demo")
            return

    stop = threading.Event()
    eng.inputs = InputWatcher(cfg, eng.command)
    eng.web = None
    if cfg.get("web_overlay", True):
        from web_overlay import WebOverlay
        w = WebOverlay(eng, int(cfg.get("web_overlay_port", 8070)))
        from app_api import AppAPI
        ov_holder = {}
        w.api = AppAPI(eng, cfg, overlay_ref=lambda: ov_holder.get("ov"))
        if w.start():
            eng.web = w

    def loop():
        period = 1.0 / 60.0
        waiting_msg = 0
        while not stop.is_set():
            t0 = time.perf_counter()
            try:
                tel = source.read()
            except Exception as ex:
                print("[telemetry] read error:", ex)
                tel = None
            if tel is None and time.time() - waiting_msg > 15:
                print("Waiting for RaceRoom... (start the game and get in the car)")
                waiting_msg = time.time()
            try:
                eng.process(tel)
            except Exception as ex:
                import traceback
                traceback.print_exc()
            if args.demo and getattr(source, "lap", 0) >= args.laps + 1:
                eng.ui["msg"] = "Demo race finished."
                if not eng.summary_given:
                    eng.summary_given = True
                    eng.say(eng.summary_text(spoken=True), 2)
                    eng._write_session_report()
                    eng.shutdown()
                if args.no_overlay:
                    time.sleep(6 / max(1, args.speed))
                    stop.set()
                    break
                time.sleep(0.5)
                continue
            dt = period / (args.speed if args.demo else 1.0)
            time.sleep(max(0.0, dt - (time.perf_counter() - t0)))

    th = threading.Thread(target=loop, daemon=True)
    th.start()

    print("RACE ENGINEER running.  Hotkeys: " +
          ", ".join(f"{k}={v}" for k, v in cfg["hotkeys"].items() if v))

    def shutdown():
        stop.set()
        eng.shutdown()
        save_cfg(cfg)

    if not args.no_overlay:
        try:
            from overlay import Overlay
            web = eng.web if cfg.get("app", True) and cfg.get("app_style", "modern") == "modern" else None
            win = open_app_window(web.url().rstrip("/") + "/app", HERE) if web else None
            if win is not None:
                # the app opens in its own window (Edge / Chrome app mode); the overlay runs here
                ov = Overlay(eng, cfg, shutdown, hide_on_close=True)
                ov_holder["ov"] = ov
                if not cfg.get("overlay", True):
                    ov.toggle_visible()
                    cfg["overlay"] = False
                watch_app_window(win, web.api, ov, shutdown)
                ov.run()
                return
            if cfg.get("app", True):
                from dashboard import Dashboard
                app = Dashboard(eng, cfg, shutdown, args.data)
                ov = Overlay(eng, cfg, shutdown, master=app.root)
                ov_holder["ov"] = ov
                app.attach_overlay(ov)
                if not cfg.get("overlay", True):
                    ov.toggle_visible()
                    cfg["overlay"] = False
                app.run()
            else:
                Overlay(eng, cfg, shutdown).run()
            return
        except Exception as ex:
            import traceback
            traceback.print_exc()
            print("[window] could not start the app window:", ex)
    try:
        while th.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    shutdown()


if __name__ == "__main__":
    main()
