"""
Built-in voices: Piper, a free offline neural text-to-speech engine.
On first use the app downloads Piper (about 20 MB) and each voice it needs
(about 60 MB each) into its own "voices" folder. After that everything runs
offline - nothing to install or change in Windows.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

PIPER_URL = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
VOICE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{lang}/{loc}/{name}/{q}/{loc}-{name}-{q}.onnx"


def voice_url(model):
    loc, name, q = model.split("-")
    lang = loc.split("_")[0]
    return VOICE_URL.format(lang=lang, loc=loc, name=name, q=q)


class PiperManager:
    def __init__(self, base_dir, log=print):
        self.dir = os.path.join(base_dir, "voices")
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.out, exist_ok=True)
        self.log = log
        self.status = ""
        self.lock = threading.Lock()
        self.downloading = set()
        self.failed = set()
        self.procs = {}

    # ------------------------------------------------------------------ files
    @property
    def exe(self):
        return os.path.join(self.dir, "piper", "piper.exe")

    def model_path(self, model):
        return os.path.join(self.dir, model + ".onnx")

    def ready(self, model):
        return (sys.platform == "win32" and os.path.exists(self.exe)
                and os.path.exists(self.model_path(model))
                and os.path.exists(self.model_path(model) + ".json"))

    def _get(self, url, dest, label):
        tmp = dest + ".part"
        last = [0]

        def hook(blocks, bs, total):
            done = blocks * bs
            if total > 0 and time.time() - last[0] > 1:
                last[0] = time.time()
                self.status = f"Downloading {label}: {min(100, done * 100 // total)}%"
        urllib.request.urlretrieve(url, tmp, hook)
        os.replace(tmp, dest)

    def ensure(self, model, on_ready=None):
        """Start downloading Piper and/or this voice in the background if missing."""
        if self.ready(model) or sys.platform != "win32":
            return
        with self.lock:
            if model in self.downloading or model in self.failed:
                return
            self.downloading.add(model)

        def work():
            try:
                if not os.path.exists(self.exe):
                    self.log("[voice] downloading the voice engine (Piper, ~20 MB)...")
                    z = os.path.join(self.dir, "piper.zip")
                    self._get(PIPER_URL, z, "voice engine")
                    with zipfile.ZipFile(z) as f:
                        f.extractall(self.dir)
                    os.remove(z)
                if not os.path.exists(self.model_path(model)):
                    self.log(f"[voice] downloading voice {model} (~60 MB)...")
                    url = voice_url(model)
                    self._get(url + ".json", self.model_path(model) + ".json", model)
                    self._get(url, self.model_path(model), model)
                self.status = ""
                self.log(f"[voice] {model} ready")
                if on_ready:
                    on_ready(model)
            except Exception as e:
                self.failed.add(model)
                self.status = "Voice download failed - using Windows voice"
                self.log(f"[voice] download failed for {model}: {e}")
            finally:
                self.downloading.discard(model)
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ speech
    def _proc(self, model, length_scale, style=None):
        style = style or {}
        extra = []
        for flag in ("sentence_silence", "noise_scale", "noise_w"):
            if style.get(flag) is not None:
                extra += [f"--{flag}", f"{float(style[flag]):.3f}"]
        key = (model, round(length_scale, 3), tuple(extra))
        p = self.procs.get(key)
        if p and p["proc"].poll() is None:
            return p
        cmd = [self.exe, "--model", self.model_path(model), "--output_dir", self.out,
               "--length_scale", f"{length_scale:.3f}"]
        cmd += extra if extra else ["--sentence_silence", "0.15"]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                errors="replace", bufsize=1, cwd=os.path.dirname(self.exe),
                                creationflags=0x08000000 if sys.platform == "win32" else 0)
        q = queue.Queue()

        def reader():
            for line in proc.stdout:
                q.put(line.strip())
        threading.Thread(target=reader, daemon=True).start()
        p = {"proc": proc, "q": q}
        self.procs[key] = p
        if len(self.procs) > 4:                  # keep memory use down
            old = next(iter(self.procs))
            if old != key:
                try:
                    self.procs.pop(old)["proc"].kill()
                except Exception:
                    pass
        return p

    def synth(self, model, text, length_scale=1.0, timeout=20.0, style=None):
        """Returns the path of a WAV file with the spoken text, or None."""
        p = self._proc(model, length_scale, style)
        while not p["q"].empty():
            p["q"].get_nowait()
        p["proc"].stdin.write(text.replace("\n", " ") + "\n")
        p["proc"].stdin.flush()
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = p["q"].get(timeout=0.5)
            except queue.Empty:
                if p["proc"].poll() is not None:
                    return None
                continue
            if line.lower().endswith(".wav") and os.path.exists(line):
                return line
            cand = os.path.join(self.out, line)
            if line.lower().endswith(".wav") and os.path.exists(cand):
                return cand
        return None

    def cleanup(self, path):
        try:
            os.remove(path)
        except OSError:
            pass

    def shutdown(self):
        for p in self.procs.values():
            try:
                p["proc"].kill()
            except Exception:
                pass
