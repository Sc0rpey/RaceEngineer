"""
Talk to your engineer: push the "ask" button, say your question, the engineer answers.

Speech recognition runs offline on your PC with Vosk (small English model, ~40 MB,
plus the Vosk library, ~15 MB). Both are downloaded the first time you use it into
app/voices/stt. Recognition is limited to the words the engineer understands, which
makes it quick and reliable even with engine noise.
"""
import ctypes as C
import json
import os
import shutil
import sys
import threading
import time
import urllib.request
import zipfile

LIB_URL = "https://github.com/alphacep/vosk-api/releases/download/v0.3.45/vosk-win64-0.3.45.zip"
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
RATE = 16000


class STT:
    def __init__(self, base_dir, log=print):
        self.dir = os.path.join(base_dir, "stt")
        self.log = log
        self.lib = None
        self.model = None
        self.state = "off"            # off / downloading / ready / error
        self.error = ""
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    def _lib_path(self):
        name = "libvosk.dll" if sys.platform == "win32" else "libvosk.so"
        return os.path.join(self.dir, "lib", name)

    def _model_dir(self):
        return os.path.join(self.dir, "model")

    def installed(self):
        return os.path.exists(self._lib_path()) and os.path.exists(os.path.join(self._model_dir(), "am"))

    def _fetch(self, url, dest_dir, label):
        os.makedirs(self.dir, exist_ok=True)
        tmp = os.path.join(self.dir, "_download.zip")
        self.log(f"[voice-in] downloading {label}...")
        req = urllib.request.Request(url, headers={"User-Agent": "RaceEngineer"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 16)
        out = dest_dir + "_new"
        shutil.rmtree(out, ignore_errors=True)
        with zipfile.ZipFile(tmp) as z:
            z.extractall(out)
        os.remove(tmp)
        # the zip has one top folder: use what's inside it
        inner = [os.path.join(out, n) for n in os.listdir(out)]
        src = inner[0] if len(inner) == 1 and os.path.isdir(inner[0]) else out
        shutil.rmtree(dest_dir, ignore_errors=True)
        shutil.move(src, dest_dir)
        shutil.rmtree(out, ignore_errors=True)

    def ensure(self, on_ready=None):
        """Download (first time) and load in the background."""
        if self.state in ("ready", "downloading"):
            return

        def work():
            try:
                self.state = "downloading"
                if not os.path.exists(self._lib_path()):
                    if sys.platform != "win32":
                        raise RuntimeError("voice questions need Windows")
                    self._fetch(LIB_URL, os.path.join(self.dir, "lib"), "speech library (15 MB)")
                if not os.path.exists(os.path.join(self._model_dir(), "am")):
                    self._fetch(MODEL_URL, self._model_dir(), "English speech model (40 MB)")
                self._load()
                self.state = "ready"
                if on_ready:
                    on_ready()
            except Exception as ex:
                self.state, self.error = "error", str(ex)
                self.log(f"[voice-in] not available: {ex}")
        threading.Thread(target=work, daemon=True).start()

    def _load(self):
        d = os.path.dirname(self._lib_path())
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            os.add_dll_directory(d)
        lib = C.CDLL(self._lib_path())
        lib.vosk_set_log_level.argtypes = [C.c_int]
        lib.vosk_set_log_level(-1)
        lib.vosk_model_new.restype = C.c_void_p
        lib.vosk_model_new.argtypes = [C.c_char_p]
        lib.vosk_model_find_word.argtypes = [C.c_void_p, C.c_char_p]
        lib.vosk_model_find_word.restype = C.c_int
        lib.vosk_recognizer_new_grm.restype = C.c_void_p
        lib.vosk_recognizer_new_grm.argtypes = [C.c_void_p, C.c_float, C.c_char_p]
        lib.vosk_recognizer_accept_waveform.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
        lib.vosk_recognizer_accept_waveform.restype = C.c_int
        lib.vosk_recognizer_final_result.argtypes = [C.c_void_p]
        lib.vosk_recognizer_final_result.restype = C.c_char_p
        lib.vosk_recognizer_free.argtypes = [C.c_void_p]
        lib.vosk_recognizer_result.argtypes = [C.c_void_p]
        lib.vosk_recognizer_result.restype = C.c_char_p
        lib.vosk_recognizer_reset.argtypes = [C.c_void_p]
        lib.vosk_recognizer_set_words.argtypes = [C.c_void_p, C.c_int]
        model = lib.vosk_model_new(self._model_dir().encode("utf-8"))
        if not model:
            raise RuntimeError("couldn't load the speech model")
        self.lib, self.model = lib, model

    # ------------------------------------------------------------------ recognition
    def known(self, words):
        return [w for w in words if self.lib.vosk_model_find_word(self.model, w.encode("utf-8")) >= 0]

    def recognize(self, pcm_chunks, words):
        """pcm_chunks: iterable of 16 kHz mono 16-bit bytes. Returns the text heard ('' if nothing)."""
        grammar = json.dumps(self.known(words) + ["[unk]"])
        with self.lock:
            rec = self.lib.vosk_recognizer_new_grm(self.model, float(RATE), grammar.encode("utf-8"))
            try:
                for chunk in pcm_chunks:
                    if chunk:
                        self.lib.vosk_recognizer_accept_waveform(rec, chunk, len(chunk))
                res = json.loads(self.lib.vosk_recognizer_final_result(rec).decode("utf-8", "replace"))
            finally:
                self.lib.vosk_recognizer_free(rec)
        return " ".join(w for w in res.get("text", "").split() if w != "[unk]")


    def stream(self, words):
        """A recogniser that keeps listening: feed() audio, get a result each time you pause."""
        return _Stream(self, self.known(words) + ["[unk]"])


class _Stream:
    def __init__(self, stt, grammar):
        self.lib = stt.lib
        self.rec = self.lib.vosk_recognizer_new_grm(stt.model, float(RATE), json.dumps(grammar).encode("utf-8"))
        self.lib.vosk_recognizer_set_words(self.rec, 1)

    def feed(self, chunk):
        """Returns the words of a finished phrase [(word, confidence), ...] or None."""
        if not self.lib.vosk_recognizer_accept_waveform(self.rec, chunk, len(chunk)):
            return None
        res = json.loads(self.lib.vosk_recognizer_result(self.rec).decode("utf-8", "replace"))
        return [(w.get("word", ""), float(w.get("conf", 0))) for w in res.get("result", [])]

    def reset(self):
        self.lib.vosk_recognizer_reset(self.rec)

    def close(self):
        if self.rec:
            self.lib.vosk_recognizer_free(self.rec)
            self.rec = None


# ---------------------------------------------------------------------- wake word ("Hey Mia")
GREETINGS = ("hey", "hi", "okay", "ok", "yo", "hello")


def find_wake(words, names, min_conf=0.6):
    """words = [(word, conf)] from the wake recogniser. True if it heard greeting + name."""
    w = [(x.lower(), c) for x, c in words]
    for i in range(len(w) - 1):
        if w[i][0] in GREETINGS and w[i + 1][0] in names and w[i + 1][1] >= min_conf:
            return True
    return False


def strip_wake(text, names):
    """'hey mia hows my pace' -> 'hows my pace' (everything after the name)."""
    t = text.lower().split()
    for i in range(len(t) - 1):
        if t[i] in GREETINGS and t[i + 1] in names:
            return " ".join(t[i + 2:])
    for i, x in enumerate(t):
        if x in names:
            return " ".join(t[i + 1:])
    return text


def name_words(name):
    """The words that call your engineer: 'Mia' -> {'mia', 'engineer'}; 'My Voice' -> {'engineer'}."""
    out = {"engineer"}
    if name and name.lower() not in ("my voice",):
        out.add(name.lower())
    return out


class WakeListener:
    """Listens all the time for 'Hey <engineer name>' and then hands over the question.

    stt       - the STT object (needs stream() and recognize())
    get_name  - returns the engineer's current name
    on_question(text) - called with the question ('' = heard the name, but no question)
    on_wake() - called the moment the name is heard (beep), before the question
    busy()    - True while the engineer talks or push-to-talk is listening: ignore the mic then
    enabled() - switch from the settings
    mic       - function returning an endless iterator of audio chunks (closes when dropped)
    """

    def __init__(self, stt, get_name, on_question, vocab, on_wake=None, busy=lambda: False,
                 enabled=lambda: True, mic=None, log=print):
        self.stt, self.get_name, self.on_question, self.vocab = stt, get_name, on_question, list(vocab)
        self.on_wake, self.busy, self.enabled, self.log = on_wake, busy, enabled, log
        self.mic = mic or mic_stream
        self.stop = False
        self.active = False           # mic open and listening for the name
        self.heard = 0

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
        return self

    def run(self):
        while not self.stop:
            if not self.enabled() or getattr(self.stt, "state", "ready") != "ready":
                self.active = False
                time.sleep(1.0)
                continue
            try:
                self._listen()
            except Exception as ex:
                self.active = False
                self.log(f"[voice-in] wake word stopped: {ex}")
                time.sleep(10)        # no mic right now - try again later

    def _listen(self):
        name = self.get_name()
        names = name_words(name)
        known = set(self.stt.known(sorted(names)))
        if not known:
            raise RuntimeError(f"the speech model doesn't know the name '{name}'")
        grammar = list(GREETINGS) + sorted(known)
        stream = self.stt.stream(grammar)
        audio = []                    # this phrase so far, so "Hey Mia, how's my pace" works in one go
        quiet_busy = 0
        self.active = True
        try:
            chunks = iter(self.mic())
            for chunk in chunks:
                if self.stop or not self.enabled() or self.get_name() != name:
                    return            # switched off or new voice: start over with the new name
                if self.busy():
                    quiet_busy = 3    # skip a moment after he stops talking, so he can't wake himself
                    audio.clear()
                    stream.reset()
                    continue
                if quiet_busy:
                    quiet_busy -= 1
                    continue
                audio.append(chunk)
                del audio[:-80]       # keep the last 8 seconds
                words = stream.feed(chunk)
                if words is None:
                    continue
                phrase, audio = audio, []
                if not find_wake(words, known):
                    continue
                self.heard += 1
                text = strip_wake(self.stt.recognize(phrase, self.vocab + sorted(known) + list(GREETINGS)), known)
                if len(text.split()) < 2:            # only the name: beep, then listen for the question
                    if self.on_wake:
                        self.on_wake()
                    text = self.stt.recognize(_question(chunks), self.vocab)
                self.log(f"[voice-in] wake word, heard: '{text}'")
                self.on_question(text.strip())
                stream.reset()
        finally:
            self.active = False
            stream.close()


def _question(chunks, max_seconds=6.0, chunk_s=0.1):
    """After 'Hey Mia': take the next few seconds of audio until you stop talking."""
    loud_seen, quiet_for, noise, t = False, 0.0, None, 0.0
    for data in chunks:
        yield data
        t += chunk_s
        lvl = _level(data)
        noise = lvl if noise is None else min(noise * 1.02, lvl) if lvl < noise * 3 else noise
        if lvl > max(400, (noise or 0) * 3):
            loud_seen, quiet_for = True, 0.0
        elif loud_seen:
            quiet_for += chunk_s
            if quiet_for >= 0.9:
                return
        elif t >= 4.0:             # said nothing after the name
            return
        if t >= max_seconds:
            return


def mic_stream(chunk_s=0.1):
    """Endless 0.1 s pieces of microphone audio (Windows)."""
    return mic_chunks(max_seconds=float("inf"), chunk_s=chunk_s, vad=False)


# ---------------------------------------------------------------------- microphone (Windows)
def mic_chunks(max_seconds=6.0, stop=None, chunk_s=0.1, vad=True):
    """Yields 0.1 s pieces of microphone audio until max_seconds, or until you stop
    talking (about 0.9 s quiet after you said something), or stop() returns True."""
    from my_voice import WAVEFORMATEX, WAVEHDR
    winmm = C.windll.winmm
    fmt = WAVEFORMATEX(1, 1, RATE, RATE * 2, 2, 16, 0)
    h = C.c_void_p()
    res = winmm.waveInOpen(C.byref(h), 0xFFFFFFFF, C.byref(fmt), None, None, 0)
    if res != 0:
        raise RuntimeError(f"no microphone found (error {res})")
    n = int(RATE * 2 * chunk_s)
    bufs, hdrs = [], []
    for _ in range(4):
        b = C.create_string_buffer(n)
        hd = WAVEHDR(C.cast(b, C.c_void_p), n, 0, None, 0, 0, None, None)
        winmm.waveInPrepareHeader(h, C.byref(hd), C.sizeof(hd))
        winmm.waveInAddBuffer(h, C.byref(hd), C.sizeof(hd))
        bufs.append(b)
        hdrs.append(hd)
    winmm.waveInStart(h)
    t0 = time.time()
    loud_seen = False
    quiet_for = 0.0
    noise = None
    k = 0
    try:
        while time.time() - t0 < max_seconds:
            hd = hdrs[k]
            if not (hd.dwFlags & 1):                      # WHDR_DONE
                time.sleep(0.01)
                continue
            data = bufs[k].raw[:hd.dwBytesRecorded]
            hd.dwFlags &= ~1
            winmm.waveInAddBuffer(h, C.byref(hd), C.sizeof(hd))
            k = (k + 1) % len(hdrs)
            yield data
            if not vad:
                continue
            # simple voice activity: louder than the background = talking
            lvl = _level(data)
            noise = lvl if noise is None else min(noise * 1.02, lvl) if lvl < noise * 3 else noise
            if lvl > max(400, (noise or 0) * 3):
                loud_seen, quiet_for = True, 0.0
            elif loud_seen:
                quiet_for += chunk_s
                if quiet_for >= 0.9:
                    break
            if stop and stop():
                break
    finally:
        winmm.waveInStop(h)
        winmm.waveInReset(h)
        for hd in hdrs:
            winmm.waveInUnprepareHeader(h, C.byref(hd), C.sizeof(hd))
        winmm.waveInClose(h)


def _level(data):
    import array
    a = array.array("h")
    a.frombytes(data[: len(data) // 2 * 2])
    if not a:
        return 0.0
    step = max(1, len(a) // 400)
    return sum(abs(x) for x in a[::step]) / len(a[::step])
