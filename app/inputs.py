"""
Keyboard hotkeys and wheel buttons (works while RaceRoom has focus).
Windows only; does nothing elsewhere.
"""
import ctypes as C
import sys
import threading
import time

VK = {f"F{i}": 0x6F + i for i in range(1, 13)}
VK.update({"NUMPAD0": 0x60, "NUMPAD1": 0x61, "NUMPAD2": 0x62, "NUMPAD3": 0x63,
           "NUMPAD4": 0x64, "NUMPAD5": 0x65, "INSERT": 0x2D, "NUMPAD+": 0x6B, "NUMPAD-": 0x6D, "PAGEDOWN": 0x22, "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21})


class JOYINFOEX(C.Structure):
    _fields_ = [("dwSize", C.c_uint32), ("dwFlags", C.c_uint32), ("dwXpos", C.c_uint32),
                ("dwYpos", C.c_uint32), ("dwZpos", C.c_uint32), ("dwRpos", C.c_uint32),
                ("dwUpos", C.c_uint32), ("dwVpos", C.c_uint32), ("dwButtons", C.c_uint32),
                ("dwButtonNumber", C.c_uint32), ("dwPOV", C.c_uint32),
                ("dwReserved1", C.c_uint32), ("dwReserved2", C.c_uint32)]


JOY_RETURNBUTTONS = 0x80


def _joy_buttons(winmm, joy_id):
    info = JOYINFOEX()
    info.dwSize = C.sizeof(JOYINFOEX)
    info.dwFlags = JOY_RETURNBUTTONS
    if winmm.joyGetPosEx(joy_id, C.byref(info)) != 0:
        return None
    return info.dwButtons


class InputWatcher:
    def __init__(self, cfg, on_command):
        self.cfg = cfg
        self.on_command = on_command
        if sys.platform != "win32":
            return
        self.user32 = C.windll.user32
        self.winmm = C.windll.winmm
        threading.Thread(target=self._run, daemon=True).start()

    def learn_button(self, callback):
        """The next wheel / button-box button you press is passed to callback(device, button)."""
        self.learn_cb = callback

    def _run(self):
        prev_keys, prev_btn, prev_raw = {}, {}, {}
        while True:
            keys = {}
            for cmd, key in self.cfg.get("hotkeys", {}).items():
                if key and key.upper() in VK:
                    keys[cmd] = VK[key.upper()]
            buttons = {cmd: tuple(v) for cmd, v in self.cfg.get("wheel_buttons", {}).items() if v}
            for cmd, vk in keys.items():
                down = bool(self.user32.GetAsyncKeyState(vk) & 0x8000)
                if down and not prev_keys.get(cmd, True):
                    self.on_command(cmd)
                prev_keys[cmd] = down
            cache = {}
            learn = getattr(self, "learn_cb", None)
            if learn:
                for joy in range(16):
                    b = _joy_buttons(self.winmm, joy)
                    if b is None:
                        continue
                    pressed = b & ~prev_raw.get(joy, b)
                    prev_raw[joy] = b
                    if pressed:
                        btn = next(i + 1 for i in range(32) if pressed & (1 << i))
                        self.learn_cb = None
                        prev_btn.clear()
                        learn(joy, btn)
                        break
            else:
                prev_raw.clear()
            for cmd, (joy, btn) in buttons.items():
                if joy not in cache:
                    cache[joy] = _joy_buttons(self.winmm, joy)
                state = cache[joy]
                down = state is not None and bool(state & (1 << (btn - 1)))
                if down and not prev_btn.get(cmd, True):
                    self.on_command(cmd)
                prev_btn[cmd] = down
            time.sleep(0.03)


def find_buttons():
    """Prints which wheel/controller button you press, to put in config.json."""
    if sys.platform != "win32":
        print("Only works on Windows.")
        return
    winmm = C.windll.winmm
    print("Press buttons on your wheel / button box (Ctrl+C to stop)...")
    prev = {}
    while True:
        for joy in range(16):
            b = _joy_buttons(winmm, joy)
            if b is None:
                continue
            old = prev.get(joy, b)
            pressed = b & ~old
            for i in range(32):
                if pressed & (1 << i):
                    print(f"  device {joy}, button {i + 1}   ->  use  [{joy}, {i + 1}]")
            prev[joy] = b
        time.sleep(0.02)
