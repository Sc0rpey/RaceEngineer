"""
Online leaderboard (Supabase). Only used when you switch on "Online leaderboard"
in the app. Your best lap per track + layout + car is uploaded under your RaceRoom
name; you can read everyone's best laps and compare your telemetry with theirs.

Your install has its own private secret (app/data/cloud_secret.txt). Only its hash
is stored online, so nobody else can post laps under your name or change yours.
"""
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


class CloudError(Exception):
    pass


class Cloud:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.url = self.key = None
        try:
            with open(os.path.join(HERE, "cloud.json"), "r", encoding="utf-8") as f:
                c = json.load(f)
            self.url, self.key = c["url"].rstrip("/"), c["key"]
        except Exception:
            pass

    @property
    def available(self):
        return bool(self.url and self.key)

    def secret(self):
        path = os.path.join(self.data_dir, "cloud_secret.txt")
        try:
            with open(path, "r", encoding="utf-8") as f:
                s = f.read().strip()
            if len(s) >= 32:
                return s
        except OSError:
            pass
        s = secrets.token_hex(32)
        os.makedirs(self.data_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
        return s

    # ------------------------------------------------------------------ http
    def _req(self, method, path, body=None, timeout=15):
        if not self.available:
            raise CloudError("Online leaderboard isn't set up.")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("apikey", self.key)                 # publishable key goes on apikey only
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise CloudError(f"server said {e.code}: {detail}")
        except Exception as e:
            raise CloudError(f"no connection ({e})")
        return json.loads(raw) if raw else None

    # ------------------------------------------------------------------ api
    def submit(self, driver, lap, app_version=""):
        """lap: dict in the shared-lap format (see Engineer.export_best_lap)."""
        trace = {k: lap[k] for k in ("bin", "v", "thr", "brk", "steer", "t", "gear", "x", "z", "livery_id") if k in lap}
        res = self._req("POST", "/rest/v1/rpc/submit_best_lap", {
            "p_secret": self.secret(), "p_driver": driver, "p_track": lap["track"],
            "p_layout": lap["layout"], "p_car_id": int(lap.get("car_id") or 0), "p_car": lap.get("car") or "",
            "p_lap_time": float(lap["lap_time"]), "p_trace": trace, "p_app_version": app_version})
        return res

    def remove_mine(self):
        return self._req("POST", "/rest/v1/rpc/remove_my_laps", {"p_secret": self.secret()})

    def leaderboard(self, track, layout, limit=50):
        base = "id,driver,car,car_id,lap_time,updated_at"
        for sel in (base + ",livery:trace->livery_id", base):       # (older servers: without the livery)
            q = urllib.parse.urlencode({"track": f"eq.{track}", "layout": f"eq.{layout}", "select": sel,
                                        "order": "lap_time.asc", "limit": str(limit)})
            try:
                return self._req("GET", "/rest/v1/best_laps?" + q) or []
            except CloudError as ex:
                if "livery" not in sel or "server said 4" not in str(ex):
                    raise
        return []

    def lap(self, lap_id):
        q = urllib.parse.urlencode({"id": f"eq.{int(lap_id)}",
                                    "select": "id,driver,track,layout,car,car_id,lap_time,trace"})
        rows = self._req("GET", "/rest/v1/best_laps?" + q) or []
        if not rows:
            raise CloudError("lap not found")
        r = rows[0]
        lap = {"format": "race-engineer-lap", "version": 1, "driver": r["driver"], "track": r["track"],
               "layout": r["layout"], "car": r.get("car"), "car_id": r.get("car_id"),
               "lap_time": r["lap_time"], "cloud_id": r["id"]}
        lap.update(r.get("trace") or {})
        return lap
