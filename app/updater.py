"""
Update check from inside the app (works however the app was started).
Downloads a newer version from GitHub into this folder; it's used from the next start.
Your data, settings, voices and Python runtime are never touched.
"""
import io
import json
import os
import shutil
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = {"data", "voices", "runtime", "config.json", "__pycache__"}


def _vt(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)


def local_version():
    try:
        with open(os.path.join(HERE, "version.txt"), "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0.0.0"


def _cfg():
    try:
        with open(os.path.join(HERE, "update.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "RaceEngineer-updater", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check_and_update(install=True):
    """Returns (state, message). state: 'off', 'current', 'updated', 'available', 'error'."""
    cfg = _cfg()
    if not cfg.get("auto_update", True) or not cfg.get("repo"):
        return "off", "Automatic updates are switched off"
    repo, branch = cfg["repo"], cfg.get("branch", "main")
    mine = local_version()
    try:
        remote = _get(f"https://raw.githubusercontent.com/{repo}/{branch}/app/version.txt?t={int(time.time())}",
                      8).decode("utf-8").strip()
    except Exception as ex:
        return "error", f"Couldn't check for updates ({ex.__class__.__name__})"
    if _vt(remote) <= _vt(mine):
        return "current", f"Up to date (v{mine})"
    if not install:
        return "available", f"Version {remote} is available"
    try:
        blob = _get(f"https://github.com/{repo}/archive/refs/heads/{branch}.zip", 120)
        z = zipfile.ZipFile(io.BytesIO(blob))
        names = z.namelist()
        root = next((n.split("/")[0] for n in names if n.endswith("/app/launcher.ps1")), None)
        if not root:
            return "error", "The update package looked wrong - kept the current version"
        tmp = os.path.join(HERE, "data", "_update_tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        z.extractall(tmp)
        src_app = os.path.join(tmp, root, "app")
        for name in os.listdir(src_app):
            if name in KEEP:
                continue
            s, d = os.path.join(src_app, name), os.path.join(HERE, name)
            if os.path.isdir(s):
                shutil.copytree(s, d, dirs_exist_ok=True)
            else:
                shutil.copy2(s, d)
        parent = os.path.dirname(HERE)
        for name in ("README.txt", "Race Engineer.exe"):
            s = os.path.join(tmp, root, name)
            if os.path.exists(s):
                try:
                    shutil.copy2(s, os.path.join(parent, name))
                except OSError:
                    pass                          # e.g. file in use - not important
        shutil.rmtree(tmp, ignore_errors=True)
        return "updated", f"Updated to v{remote} - restart Race Engineer to use it"
    except Exception as ex:
        return "error", f"Update failed ({ex.__class__.__name__}) - kept v{mine}"
