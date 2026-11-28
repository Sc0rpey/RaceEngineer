"""
"My Voice": record yourself for 30 seconds, the app measures the pitch and speed of your
voice and tunes an engineer voice to sound like your tone.
(This matches your pitch, it's not a full clone of your voice.)
"""
import array
import ctypes as C
import json
import math
import os
import sys
import time
import wave

READ_THIS = ("Radio check, loud and clear. Box this lap, box box, we need fuel. "
             "Tyres are in the window now, you're good to push. "
             "Turn four, you braked ten metres early, you can brake later. "
             "Car behind is closing, cover the inside into the hairpin. "
             "Great lap, that's a new personal best by three tenths. "
             "Yellow flag in sector two, careful. Fuel is good, twelve laps to go. "
             "Chequered flag, brilliant drive today, well done.")
RECORD_SECONDS = 30


# ---------------------------------------------------------------------------- recording (Windows)
class WAVEFORMATEX(C.Structure):
    _fields_ = [("wFormatTag", C.c_uint16), ("nChannels", C.c_uint16), ("nSamplesPerSec", C.c_uint32),
                ("nAvgBytesPerSec", C.c_uint32), ("nBlockAlign", C.c_uint16),
                ("wBitsPerSample", C.c_uint16), ("cbSize", C.c_uint16)]


class WAVEHDR(C.Structure):
    _fields_ = [("lpData", C.c_void_p), ("dwBufferLength", C.c_uint32), ("dwBytesRecorded", C.c_uint32),
                ("dwUser", C.c_void_p), ("dwFlags", C.c_uint32), ("dwLoops", C.c_uint32),
                ("lpNext", C.c_void_p), ("reserved", C.c_void_p)]


def record(path, seconds=RECORD_SECONDS, rate=16000):
    """Records from the default microphone into a WAV file. Windows only."""
    if sys.platform != "win32":
        raise RuntimeError("Recording only works on Windows")
    winmm = C.windll.winmm
    fmt = WAVEFORMATEX(1, 1, rate, rate * 2, 2, 16, 0)
    h = C.c_void_p()
    res = winmm.waveInOpen(C.byref(h), 0xFFFFFFFF, C.byref(fmt), None, None, 0)  # WAVE_MAPPER, CALLBACK_NULL
    if res != 0:
        raise RuntimeError(f"No microphone found (error {res})")
    n = int(seconds * rate * 2)
    buf = C.create_string_buffer(n)
    hdr = WAVEHDR(C.cast(buf, C.c_void_p), n, 0, None, 0, 0, None, None)
    try:
        winmm.waveInPrepareHeader(h, C.byref(hdr), C.sizeof(hdr))
        winmm.waveInAddBuffer(h, C.byref(hdr), C.sizeof(hdr))
        winmm.waveInStart(h)
        end = time.time() + seconds + 2
        while not (hdr.dwFlags & 1) and time.time() < end:   # WHDR_DONE
            time.sleep(0.05)
        winmm.waveInStop(h)
        winmm.waveInReset(h)
        got = hdr.dwBytesRecorded or n
        data = buf.raw[:got]
    finally:
        winmm.waveInUnprepareHeader(h, C.byref(hdr), C.sizeof(hdr))
        winmm.waveInClose(h)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return path


# ---------------------------------------------------------------------------- analysis
def read_wav(path):
    with wave.open(path, "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError("Please use a 16-bit WAV file")
    a = array.array("h", raw)
    if ch == 2:
        a = a[::2]
    return [x / 32768.0 for x in a], sr


def pitch(path):
    """Median speaking pitch (Hz) of a recording, or None if no voice found."""
    x, sr = read_wav(path)
    step = max(1, sr // 8000)                 # analyse at ~8 kHz to keep it fast
    x = x[::step]
    sr //= step
    frame, hop = int(0.04 * sr), int(0.02 * sr)
    energies = []
    for i in range(0, len(x) - frame, hop):
        seg = x[i:i + frame]
        energies.append((sum(v * v for v in seg) / frame, i))
    if not energies:
        return None
    energies.sort(reverse=True)
    loud = [i for e, i in energies[:300] if e > energies[0][0] * 0.05]
    lo_lag, hi_lag = int(sr / 400), int(sr / 60)
    f0s = []
    for i in loud:
        seg = x[i:i + frame]
        m = sum(seg) / frame
        seg = [v - m for v in seg]
        e0 = sum(v * v for v in seg)
        if e0 <= 0:
            continue
        best, best_lag = 0.0, None
        for lag in range(lo_lag, min(hi_lag, frame - 1)):
            r = sum(seg[k] * seg[k + lag] for k in range(frame - lag)) / e0
            if r > best:
                best, best_lag = r, lag
        if best_lag and best > 0.45:
            f0s.append(sr / best_lag)
    if len(f0s) < 5:
        return None
    f0s.sort()
    return f0s[len(f0s) // 2]


def speech_rate(path):
    """Syllable-like bursts per second of speech (how fast you talk)."""
    x, sr = read_wav(path)
    hop = int(0.01 * sr)
    env = []
    for i in range(0, len(x) - hop, hop):
        seg = x[i:i + hop]
        env.append(sum(v * v for v in seg) / hop)
    if not env:
        return None
    # smooth over ~50 ms
    k = 3
    env = [sum(env[max(0, i - k):i + k + 1]) / len(env[max(0, i - k):i + k + 1]) for i in range(len(env))]
    loud = sorted(env)[int(len(env) * 0.9)]
    if loud <= 0:
        return None
    thr = loud * 0.12
    speech = sum(1 for v in env if v > thr) * 0.01
    peaks = 0
    w = 9                                  # syllables are at least ~90 ms apart
    for i in range(w, len(env) - w):
        if env[i] > thr * 2 and env[i] == max(env[i - w:i + w + 1]):
            peaks += 1
    if speech < 3:
        return None
    return peaks / speech


# ---------------------------------------------------------------------------- pitch shifting
def resample_file(path, factor):
    """Plays the file `factor` times faster (raises pitch by `factor`)."""
    x, sr = read_wav(path)
    n = int(len(x) / factor)
    out = array.array("h", [0] * n)
    last = len(x) - 1
    for i in range(n):
        p = i * factor
        j = int(p)
        if j >= last:
            v = x[last]
        else:
            f = p - j
            v = x[j] * (1 - f) + x[j + 1] * f
        out[i] = int(max(-1.0, min(1.0, v)) * 32767)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(out.tobytes())


# ---------------------------------------------------------------------------- profile
def profile_path(base_dir):
    return os.path.join(base_dir, "voices", "my_voice.json")


def load_profile(base_dir):
    try:
        with open(profile_path(base_dir), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_profile(base_dir, f0, rate=None):
    prof = {"f0": round(f0, 1), "rate": round(rate, 2) if rate else None,
            "base": "male" if f0 < 165 else "female",
            "date": time.strftime("%Y-%m-%d %H:%M")}
    os.makedirs(os.path.dirname(profile_path(base_dir)), exist_ok=True)
    with open(profile_path(base_dir), "w", encoding="utf-8") as f:
        json.dump(prof, f)
    return prof
