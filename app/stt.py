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


# ---------------------------------------------------------------------- microphone (Windows)
def mic_chunks(max_seconds=6.0, stop=None, chunk_s=0.1):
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
