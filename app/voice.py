"""
Engineer voices, built into the app (Piper neural voices, downloaded once into
the app's "voices" folder, then fully offline). Windows' own voices are only a
fallback while a voice downloads or if the download isn't possible.
5 voices: 2 male, 2 female, 1 AI, plus "My Voice" tuned to your recorded tone.
Switch with F5 or the Voice button.
Messages are queued by priority; stale coaching is dropped, and low-priority
talk waits for a straight so the engineer doesn't chat mid-corner.
"""
import base64
import os
import subprocess
import sys
import tempfile
import threading
import time

import zlib

import voice_fx
import my_voice
from piper_tts import PiperManager

PS_SCRIPT = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(22050, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
[Console]::Out.WriteLine("READY"); [Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  try {
    if ($line -eq "LIST") {
      foreach ($v in $s.GetInstalledVoices()) {
        if ($v.Enabled) { [Console]::Out.WriteLine("V|" + $v.VoiceInfo.Name + "|" + $v.VoiceInfo.Gender + "|" + $v.VoiceInfo.Culture.Name) }
      }
      [Console]::Out.WriteLine("END"); [Console]::Out.Flush(); continue
    }
    if ($line.StartsWith("USE ")) { $s.SelectVoice($line.Substring(4)); continue }
    if ($line.StartsWith("RATE ")) { $s.Rate = [int]$line.Substring(5); continue }
    if ($line.StartsWith("VOL ")) { $s.Volume = [int]$line.Substring(4); continue }
    if ($line.StartsWith("WAV ")) {
      $parts = $line.Substring(4).Split([char]9, 2)
      $s.SetOutputToWaveFile($parts[0], $fmt)
      $s.Speak($parts[1])
      $s.SetOutputToDefaultAudioDevice()
      [Console]::Out.WriteLine("DONE"); [Console]::Out.Flush(); continue
    }
    $s.Speak($line)
  } catch {
    try { $s.SetOutputToDefaultAudioDevice() } catch {}
  }
  [Console]::Out.WriteLine("DONE"); [Console]::Out.Flush()
}
"""

# name, gender, which Windows voice (fallback), speed, effect, intro, built-in voice, length
PRESETS = [
    ("Max", "Male", 0, 1, "none", "Max here. I'll be your engineer today, let's go racing.",
     "en_GB-alan-medium", 1.0),
    ("Jack", "Male", 1, 2, "radio", "Jack on the radio. Loud and clear, let's get to work.",
     "en_US-ryan-medium", 0.92),
    ("Sophie", "Female", 0, 1, "none", "Sophie here. I'm your engineer today, let's have a good one.",
     "en_GB-jenny_dioco-medium", 1.0),
    ("Mia", "Female", 1, 2, "radio", "Mia on the radio. Copy you loud and clear, push when ready.",
     "en_US-amy-medium", 0.92),
    ("ARIA", "Female", 0, -1, "robot", "ARIA online. Telemetry linked. Analysing your driving.",
     "en_US-lessac-medium", 1.05),
]
MY_VOICE_INTRO = "This is your own voice on the radio now. Let's go racing."
PREFER = {"Male": ["George", "David", "Mark", "Ryan", "Guy", "James"],
          "Female": ["Hazel", "Zira", "Susan", "Libby", "Sonia", "Jenny"]}

TTL = {0: 8, 1: 5, 2: 20, 3: 30, 4: 1.5}
SPOTTER_LINES = {"Car left.", "Car right.", "Clear.", "Three wide, you're in the middle.",
                 "Car still left.", "Car still right."}


class Voice:
    def __init__(self, cfg, is_quiet=lambda: True, log=print, base_dir=None):
        self.cfg = cfg
        self.is_quiet = is_quiet
        self.log = log
        self.muted = False
        self.speaking = False         # True while the engineer talks (the wake word ignores the mic then)
        self.queue = []
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.proc = None
        self.voices = []
        self.current_voice = None
        self.base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
        self.presets = list(PRESETS)
        self.my = my_voice.load_profile(self.base_dir)
        self.style = self._load_style()
        self._add_my_voice()
        self.preset = self._preset_index(cfg.get("voice_preset", 0))
        self.tmp = os.path.join(tempfile.gettempdir(), "race_engineer_voice.wav")
        self.text_only = bool(cfg.get("text_only"))
        self.piper = PiperManager(self.base_dir, log) if not self.text_only else None
        self.use_builtin = cfg.get("builtin_voices", True)
        if sys.platform == "win32" and not self.text_only:
            self._start_ps()
            if self.piper and self.use_builtin:
                self.piper.ensure(self.presets[self.preset][6])
        threading.Thread(target=self._run, daemon=True).start()

    # ---------------------------------------------------------------- presets
    def _add_my_voice(self):
        self.presets = [p for p in self.presets if p[0] != "My Voice"]
        if self.my:
            male = self.my.get("base") == "male"
            model = "en_US-ryan-medium" if male else "en_US-amy-medium"
            self.presets.append(("My Voice", "Male" if male else "Female", 0, 0, "none",
                                 MY_VOICE_INTRO, model, 1.0))

    def _preset_index(self, v):
        if isinstance(v, int):
            return v % len(self.presets)
        for i, p in enumerate(self.presets):
            if str(v).lower() == p[0].lower():
                return i
        return 0

    def preset_name(self):
        return self.presets[self.preset][0]

    def status(self):
        if self.piper and self.piper.status:
            return self.piper.status
        p = self.presets[self.preset]
        if self.piper and self.use_builtin and self.piper.ready(p[6]):
            return "built-in voice"
        return "Windows voice" if self.proc else "text only"

    def next_preset(self):
        self.preset = (self.preset + 1) % len(self.presets)
        return self._select()

    def set_preset(self, name):
        self.preset = self._preset_index(name)
        return self._select()

    def _select(self):
        p = self.presets[self.preset]
        self.cfg["voice_preset"] = p[0]
        if self.piper and self.use_builtin and sys.platform == "win32":
            self.piper.ensure(p[6])
        return p

    def set_my_voice(self, f0, rate=None):
        """Called after recording: store your pitch + speaking speed and switch to My Voice."""
        self.my = my_voice.save_profile(self.base_dir, f0, rate)
        self._add_my_voice()
        return self.set_preset("My Voice")

    def _voice_for(self, gender, which):
        eng = [v for v in self.voices if v[2].lower().startswith("en")] or self.voices
        if not eng:
            return None
        def rank(v):
            for i, n in enumerate(PREFER.get(gender, [])):
                if n.lower() in v[0].lower():
                    return i
            return 99
        same = sorted([v for v in eng if v[1] == gender], key=rank)
        if not same:
            same = sorted(eng, key=rank)
        return same[min(which, len(same) - 1)][0]

    def describe(self):
        return [f"{p[0]}: built-in {p[6]}" + (" + team radio" if p[4] == "radio" else "")
                + (" + AI effect" if p[4] == "robot" else "") for p in self.presets]

    # ---------------------------------------------------------------- built-in voices
    # ---------------------------------------------------------------- volume
    def set_volume(self, value, spotter=False):
        value = int(max(0, min(150, value)))
        if spotter:
            self.cfg["spotter_volume"] = value
        else:
            self.cfg["voice_volume"] = value
        return value

    def _play(self, path, spotter=False):
        import winsound
        vol = int(self.cfg.get("spotter_volume" if spotter else "voice_volume", 100))
        if vol <= 0:
            return
        if vol != 100:
            try:
                import array
                import wave
                with wave.open(path, "rb") as w:
                    params = w.getparams()
                    data = array.array("h", w.readframes(w.getnframes()))
                g = vol / 100.0
                data = array.array("h", (max(-32768, min(32767, int(s * g))) for s in data))
                out = os.path.join(os.path.dirname(path), "_vol_" + os.path.basename(path))
                with wave.open(out, "wb") as w:
                    w.setparams(params)
                    w.writeframes(data.tobytes())
                winsound.PlaySound(out, winsound.SND_FILENAME)
                try:
                    os.remove(out)
                except OSError:
                    pass
                return
            except Exception:
                pass
        winsound.PlaySound(path, winsound.SND_FILENAME)

    # ---------------------------------------------------------------- speaking style
    def _load_style(self):
        if not self.cfg.get("speaking_style", True):
            return None
        try:
            import json
            with open(os.path.join(self.base_dir, "style.json"), "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _calib(self, model):
        """Pitch and pace of a built-in voice, measured once on this PC and remembered."""
        import json
        path = os.path.join(self.piper.dir, "calib.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                cal = json.load(f)
        except Exception:
            cal = {}
        if model in cal:
            return cal[model]
        wav = self.piper.synth(model, my_voice.READ_THIS, 1.0)
        if not wav:
            return {}
        c = {"f0": my_voice.pitch(wav), "rate": my_voice.speech_rate(wav)}
        self.piper.cleanup(wav)
        cal[model] = c
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cal, f)
        except Exception:
            pass
        return c

    def _speak_builtin(self, text, p):
        name, gender, which, rate, fx, intro, model, ls = p
        ls = ls * (1.0 - 0.05 * int(self.cfg.get("voice_rate", 0)))
        k = 1.0
        spotter = text in SPOTTER_LINES
        style = None if spotter else self.style      # spotter calls stay short and sharp
        if name == "My Voice" and self.my:
            c = self._calib(model)
            if c.get("f0"):
                k = max(0.7, min(1.45, self.my["f0"] / c["f0"]))
            if c.get("rate") and self.my.get("rate"):          # talk at your speed
                ls *= max(0.8, min(1.25, c["rate"] / self.my["rate"]))
        elif style:
            c = self._calib(model)
            if c.get("rate") and style.get("rate"):            # pace from the example recordings
                ls *= max(0.85, min(1.25, c["rate"] / style["rate"]))
            if gender == "Male" and c.get("f0") and style.get("male_f0"):
                k = max(0.88, min(1.15, style["male_f0"] / c["f0"]))
        cached = None
        if spotter:       # short spotter calls are made once and kept, so they're instant
            cdir = os.path.join(self.piper.dir, "cache")
            os.makedirs(cdir, exist_ok=True)
            cached = os.path.join(cdir, f"{name}_{zlib.crc32(text.encode())}_{k:.2f}.wav".replace(" ", ""))
            if os.path.exists(cached):
                self._play(cached, spotter=True)
                return True
        path = self.piper.synth(model, text, ls * k, style=style)
        if not path:
            return False
        if cached:
            if abs(k - 1.0) > 0.02:
                my_voice.resample_file(path, k)
            voice_fx.apply(path, fx)
            os.replace(path, cached)
            self._play(cached, spotter=True)
            return True
        try:
            if abs(k - 1.0) > 0.02:
                my_voice.resample_file(path, k)
            voice_fx.apply(path, fx)
            self._play(path)
        finally:
            self.piper.cleanup(path)
        return True

    def _start_ps(self):
        enc = base64.b64encode(PS_SCRIPT.encode("utf-16-le")).decode()
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-EncodedCommand", enc],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=0x08000000)
            self.proc.stdout.readline()          # READY
            self._send("LIST")
            while True:
                line = self.proc.stdout.readline().strip()
                if not line or line == "END":
                    break
                if line.startswith("V|"):
                    _, name, gender, culture = (line.split("|") + ["", "", ""])[:4]
                    self.voices.append((name, gender, culture))
            self._send(f"VOL {int(self.cfg.get('voice_volume', 100))}")
            self.log("[voice] installed: " + (", ".join(v[0] for v in self.voices) or "none"))
        except Exception as e:
            self.log(f"[voice] Windows speech unavailable ({e}); text only")
            self.proc = None

    def _send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def _wait_done(self):
        while True:
            line = self.proc.stdout.readline()
            if not line or line.strip() == "DONE":
                return

    def _speak(self, text, preset):
        p = self.presets[preset]
        clean = text.encode("ascii", "ignore").decode().replace("\n", " ").replace("\t", " ")
        if self.piper and self.use_builtin and self.piper.ready(p[6]):
            try:
                if self._speak_builtin(clean, p):
                    return
            except Exception as e:
                self.log(f"[voice] built-in voice error ({e}), using Windows voice")
        if not (self.proc and self.proc.poll() is None):
            return
        name, gender, which, rate, fx = p[:5]
        v = self._voice_for(gender, which)
        if v and v != self.current_voice:
            self._send("USE " + v)
            self.current_voice = v
        self._send(f"RATE {int(self.cfg.get('voice_rate', 0)) + rate}")
        key = "spotter_volume" if text in SPOTTER_LINES else "voice_volume"
        self._send(f"VOL {min(100, int(self.cfg.get(key, 100)))}")
        if fx == "none":
            self._send(clean)
            self._wait_done()
            return
        self._send(f"WAV {self.tmp}\t{clean}")
        self._wait_done()
        try:
            voice_fx.apply(self.tmp, fx)
            self._play(self.tmp, spotter=text in SPOTTER_LINES)
        except Exception as e:
            self.log(f"[voice] effect failed ({e})")

    # ---------------------------------------------------------------- queue
    def say(self, text, prio=1):
        intros = {p[5] for p in self.presets} | {MY_VOICE_INTRO}
        with self.lock:
            if prio <= 1:      # one coaching tip at a time: newest wins
                self.queue = [q for q in self.queue if q[0] > 1]
            if prio >= 4:      # spotter: only the latest call matters
                self.queue = [q for q in self.queue if q[0] < 4]
            if text in intros:  # switching voices quickly: only the last intro
                self.queue = [q for q in self.queue if q[2] not in intros]
            self.queue.append((prio, time.time(), text, self.preset))
        self.event.set()

    def _next(self):
        now = time.time()
        with self.lock:
            self.queue = [q for q in self.queue if now - q[1] < TTL.get(q[0], 10)]
            if not self.queue:
                return None
            quiet = self.is_quiet()
            ready = [q for q in self.queue if q[0] >= 2 or quiet]
            if not ready:
                return False
            best = max(ready, key=lambda q: (q[0], -q[1]))
            self.queue.remove(best)
            return best

    def _run(self):
        while True:
            item = self._next()
            if item is None:
                self.event.wait(0.5)
                self.event.clear()
                continue
            if item is False:
                time.sleep(0.1)
                continue
            prio, _, text, preset = item
            preset = min(preset, len(self.presets) - 1)
            self.log(f"[{time.strftime('%H:%M:%S')}] {self.presets[preset][0].upper()}: {text}")
            if self.muted:
                continue
            if sys.platform == "win32" and not self.text_only:
                self.speaking = True
                try:
                    self._speak(text, preset)
                except Exception as e:
                    self.log(f"[voice] error: {e}")
                finally:
                    self.speaking = False
            elif self.cfg.get("simulate_speech_time", True):
                time.sleep(min(4.0, 0.06 * len(text)) / self.cfg.get("sim_speed", 1.0))

    def shutdown(self):
        if self.piper:
            self.piper.shutdown()
