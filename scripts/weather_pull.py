#!/usr/bin/env python3
"""weather_pull.py — the live-weather PRODUCER (issue #463, MP-028 phase 2).

Fetches current conditions from Open-Meteo (no API key, one stdlib GET) and
writes the local contract file that OutsideWorld.weather() parses:

    {"weather": "CLEAR"|"RAIN"|"SNOW", "ts": <epoch s>, "intensity": 0..1}

Path: --out, else env MP_WEATHER_FILE, else ~/.mindpalace/live_weather.json.
The write is atomic (tmp + os.replace). The game itself never touches the
network — that is this script's whole job.

Modes:
  (default)      fetch Open-Meteo for config/weather_location.json and write
  --from-code N  offline: map a WMO weather code (no network)
  --dry-run      print the payload instead of writing

Output protocol (cron watchdog): ONE line only when the condition/intensity
changed vs the existing file, or on error; silent otherwise.
"""
import argparse
import json
import os
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOC = {"latitude": 53.5461, "longitude": -113.4938, "name": "Edmonton"}
API = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> (weather, intensity). CLEAR/RAIN/SNOW is the whole enum
# OutsideWorld.Weather allows; intensity is a visual weight 0..1.
_WMO = {
    0: ("CLEAR", 0.15), 1: ("CLEAR", 0.20), 2: ("CLEAR", 0.30), 3: ("CLEAR", 0.35),
    45: ("CLEAR", 0.40), 48: ("CLEAR", 0.45),
    51: ("RAIN", 0.25), 53: ("RAIN", 0.35), 55: ("RAIN", 0.45),
    56: ("RAIN", 0.35), 57: ("RAIN", 0.45),
    61: ("RAIN", 0.45), 63: ("RAIN", 0.65), 65: ("RAIN", 0.90),
    66: ("RAIN", 0.70), 67: ("RAIN", 0.90),
    71: ("SNOW", 0.40), 73: ("SNOW", 0.60), 75: ("SNOW", 0.90), 77: ("SNOW", 0.50),
    80: ("RAIN", 0.45), 81: ("RAIN", 0.65), 82: ("RAIN", 0.85),
    85: ("SNOW", 0.60), 86: ("SNOW", 0.85),
    95: ("RAIN", 0.80), 96: ("RAIN", 0.90), 99: ("RAIN", 0.95),
}


def code_to_weather(code: int):
    """WMO code -> (weather, intensity). Unknown codes fall back to CLEAR/0.2."""
    return _WMO.get(int(code), ("CLEAR", 0.20))


def weather_path(args) -> Path:
    p = getattr(args, "out", None) or os.environ.get("MP_WEATHER_FILE")
    if p:
        return Path(p)
    return Path.home() / ".mindpalace" / "live_weather.json"


def location() -> dict:
    try:
        d = json.loads((ROOT / "config" / "weather_location.json").read_text(encoding="utf-8"))
        if "latitude" in d and "longitude" in d:
            return {"latitude": float(d["latitude"]), "longitude": float(d["longitude"]),
                    "name": d.get("name", "?")}
    except Exception:
        pass
    return dict(DEFAULT_LOC)


def fetch_code(lat: float, lon: float, timeout: float = 15.0) -> int:
    q = urllib.parse.urlencode({"latitude": lat, "longitude": lon,
                                "current": "weather_code", "timezone": "UTC"})
    req = urllib.request.Request(API + "?" + q, headers={"User-Agent": "mindpalace-weather-pull/1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    cur = data.get("current") or {}
    if "weather_code" in cur:
        return int(cur["weather_code"])
    cw = data.get("current_weather") or {}
    if "weathercode" in cw:
        return int(cw["weathercode"])
    raise ValueError("no weather code in response")


def payload_from_code(code: int, now: float = None) -> dict:
    w, i = code_to_weather(code)
    return {"weather": w, "ts": int(now if now is not None else time.time()), "intensity": i}


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(data, separators=(",", ":")) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".live_weather.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def changed(existing: dict, new: dict) -> bool:
    return (existing is None or existing.get("weather") != new["weather"]
            or abs(float(existing.get("intensity", -1)) - new["intensity"]) > 1e-6)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pull live weather into ~/.mindpalace/live_weather.json")
    ap.add_argument("--from-code", type=int, default=None, help="offline: use this WMO code")
    ap.add_argument("--dry-run", action="store_true", help="print payload, do not write")
    ap.add_argument("--out", default=None, help="override output path")
    args = ap.parse_args(argv)

    try:
        if args.from_code is not None:
            code = args.from_code
        else:
            loc = location()
            code = fetch_code(loc["latitude"], loc["longitude"])
        data = payload_from_code(code)
    except Exception as e:  # network error etc: loud one-liner, non-zero
        print("WEATHER_ERR: %s" % str(e)[:200])
        return 1

    path = weather_path(args)
    if args.dry_run:
        print(json.dumps(data))
        return 0
    existing = None
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    write_atomic(path, data)
    if changed(existing, data):
        print("WEATHER: %s intensity=%.2f (code %s) -> %s" % (
            data["weather"], data["intensity"], code, path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
