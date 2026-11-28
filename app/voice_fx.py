"""
Pure-Python audio effects for the engineer's voice (no extra installs).
  radio : pit-to-car team radio (narrow band, a bit of crunch, squelch clicks)
  robot : AI voice (ring modulation + metallic comb)
"""
import array
import math
import random
import wave


def _read(path):
    with wave.open(path, "rb") as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        return None, sr
    a = array.array("h", raw)
    if ch == 2:
        a = array.array("h", [(a[i] + a[i + 1]) // 2 for i in range(0, len(a), 2)])
    return [x / 32768.0 for x in a], sr


def _write(path, x, sr):
    out = array.array("h", [int(max(-1.0, min(1.0, v)) * 32767) for v in x])
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(out.tobytes())


def _biquad(x, sr, kind, f0, q=0.707):
    w0 = 2 * math.pi * f0 / sr
    c, s = math.cos(w0), math.sin(w0)
    alpha = s / (2 * q)
    if kind == "lp":
        b0, b1, b2 = (1 - c) / 2, 1 - c, (1 - c) / 2
    else:
        b0, b1, b2 = (1 + c) / 2, -(1 + c), (1 + c) / 2
    a0, a1, a2 = 1 + alpha, -2 * c, 1 - alpha
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    y = [0.0] * len(x)
    x1 = x2 = y1 = y2 = 0.0
    for i, v in enumerate(x):
        o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, o
        y[i] = o
    return y


def _normalize(x, peak=0.9):
    m = max((abs(v) for v in x), default=0.0)
    return [v * peak / m for v in x] if m > 1e-6 else x


def radio(x, sr):
    y = _biquad(x, sr, "hp", 380, 0.9)
    y = _biquad(y, sr, "lp", 3200, 0.9)
    y = _normalize(y, 1.0)
    y = [math.tanh(2.2 * v) for v in y]
    rnd = random.Random(7)
    y = [v + rnd.uniform(-0.015, 0.015) for v in y]
    click = int(0.05 * sr)
    burst = [rnd.uniform(-0.25, 0.25) * (1 - i / click) for i in range(click)]
    gap = [0.0] * int(0.04 * sr)
    return _normalize(burst + gap + y + gap + burst[::-1], 0.85)


def robot(x, sr):
    f = 55.0
    y = [v * (0.45 + 0.55 * math.sin(2 * math.pi * f * i / sr)) for i, v in enumerate(x)]
    d = int(0.009 * sr)
    out = list(y)
    for i in range(d, len(out)):
        out[i] += 0.45 * out[i - d]
    out = _biquad(out, sr, "hp", 150)
    return _normalize(out, 0.9)


def apply(path, fx):
    if fx not in ("radio", "robot"):
        return
    x, sr = _read(path)
    if not x:
        return
    _write(path, radio(x, sr) if fx == "radio" else robot(x, sr), sr)
