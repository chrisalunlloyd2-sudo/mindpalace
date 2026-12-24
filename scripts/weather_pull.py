#!/usr/bin/env python3
"""Live-weather producer for the game (#463).

Writes the small JSON file that OutsideWorld.liveWeather() reads:

    {"weather": "CLEAR"|"RAIN"|"SNOW", "ts": <epoch seconds, int>, "intensity": 0..1}

Contract (OutsideWorld.java): key "weather", UPPERCASE value, integer "ts"; ignored when
older than 3 h or more than 300 s in the future; file must stay under 4096 bytes.

One GET to Open-Meteo (no API key), stdlib only. Run it every 15 minutes from its own
scheduled task; the game itself never touches the network for weather.

Fail-soft: on any error the existing file is left exactly as it was and the script exits 1.
A dead feed then ages out after 3 h and the game falls back to its seasonal weather.

Location: looked up on each run from this machine's internet address (city level), so no
location is stored in the repo. The lookup service sees only the request. To pin a place
instead (for example behind a VPN), create ~/.mindpalace/weather_location.json holding
{"lat": .., "lon": ..}. Coordinates are rounded to 2 decimal places and never logged.

Output path: --out, else env MP_WEATHER_FILE, else ~/.mindpalace/live_weather.json
(the same order the game reads, minus its -D property).

    python scripts/weather_pull.py            # fetch and write
    python scripts/weather_pull.py --dry-run  # fetch and print, write nothing
    python scripts/weather_pull.py --from-code 75  # offline: use this WMO code, no network

Output protocol (cron watchdog): one stdout line only when the weather or intensity changed
("WEATHER: ...") or the run failed ("WEATHER_ERR: ..."); silent otherwise.
"""

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

OVERRIDE_FILE = Path.home() / ".mindpalace" / "weather_location.json"
# Free IP-location services, tried in order. Both answer with "latitude" and "longitude".
GEO_URLS = ("https://get.geojs.io/v1/ip/geo.json", "https://ipwho.is/")
API = "https://api.open-meteo.com/v1/forecast"
USER_AGENT = "mindpalace-weather/1"
TIMEOUT_S = 15
# Hard wall-clock cap for one run. urlopen's timeout does not cover every blocking call (DNS,
# TLS setup, a stalled security scan), and the scheduled task will not start a new run while
# an old one hangs, so one stuck run would silently stop the feed. Past this, the process exits.
DEADLINE_S = 60
MAX_BYTES = 4096

# WMO weather codes (Open-Meteo "weather_code").
SNOW_CODES = set(range(71, 78)) | {85, 86}
RAIN_CODES = set(range(51, 68)) | {80, 81, 82, 95, 96, 99}
# Divisors that map a rate to full intensity (1.0); a wet state never drops below the floor.
SNOW_FULL_CM_H = 2.0
RAIN_FULL_MM_H = 8.0
WET_FLOOR = 0.15


class PullError(Exception):
    pass


def coords(d, lat_key, lon_key):
    lat, lon = float(d[lat_key]), float(d[lon_key])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):  # also rejects NaN
        raise ValueError("coordinates out of range")
    return round(lat, 2), round(lon, 2)


def load_location(path=None, opener=urllib.request.urlopen):
    """(lat, lon): an explicit or override file if there is one, else a live IP lookup."""
    p = Path(path) if path else OVERRIDE_FILE
    if path or p.is_file():
        try:
            return coords(json.loads(p.read_text(encoding="utf-8-sig")), "lat", "lon")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise PullError(f"bad location file {p.name}: {type(e).__name__}")
    for url in GEO_URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener(req, timeout=TIMEOUT_S) as resp:
                return coords(json.loads(resp.read().decode("utf-8")), "latitude", "longitude")
        except Exception:  # next service
            continue
    raise PullError("live location lookup failed")


def classify(code):
    """WMO weather code -> CLEAR / RAIN / SNOW (fog and cloud are CLEAR: the game has no fog state)."""
    if code in SNOW_CODES:
        return "SNOW"
    if code in RAIN_CODES:
        return "RAIN"
    return "CLEAR"


def build_record(current, now_s):
    """Open-Meteo `current` block -> the game's record. Raises PullError on missing/garbage fields."""
    try:
        code = int(current["weather_code"])
    except (KeyError, TypeError, ValueError):
        raise PullError("response has no usable weather_code")
    weather = classify(code)

    # "current" precipitation/snowfall are sums over `interval` seconds (900 by default): scale to per hour.
    try:
        interval = float(current.get("interval") or 900)
    except (TypeError, ValueError):
        interval = 900.0
    per_hour = 3600.0 / interval if interval > 0 else 4.0

    def rate(key):
        try:
            v = float(current.get(key) or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        return v * per_hour if v == v and v > 0 else 0.0  # NaN and negatives -> 0

    if weather == "SNOW":
        intensity = max(WET_FLOOR, min(1.0, rate("snowfall") / SNOW_FULL_CM_H))
    elif weather == "RAIN":
        intensity = max(WET_FLOOR, min(1.0, rate("precipitation") / RAIN_FULL_MM_H))
    else:
        intensity = 0.0
    return {"weather": weather, "ts": int(now_s), "intensity": round(intensity, 3)}


def encode(record):
    s = json.dumps(record, separators=(", ", ": "))
    if len(s.encode("utf-8")) >= MAX_BYTES:
        raise PullError("record too large")
    return s


def fetch_current(lat, lon, opener=urllib.request.urlopen):
    q = urllib.parse.urlencode({
        "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}",
        "current": "weather_code,precipitation,rain,snowfall",
    })
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": USER_AGENT})
    try:
        with opener(req, timeout=TIMEOUT_S) as resp:
            status = getattr(resp, "status", 200)
            if status != 200:
                raise PullError(f"HTTP {status}")
            body = json.loads(resp.read().decode("utf-8"))
    except PullError:
        raise
    except Exception as e:  # network, timeout, bad JSON
        raise PullError(f"fetch failed: {type(e).__name__}: {e}")
    cur = body.get("current") if isinstance(body, dict) else None
    if not isinstance(cur, dict):
        raise PullError("response has no current block")
    return cur


def write_atomic(path, text):
    """Temp file in the same directory, fsync, then os.replace: the game never reads a half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def read_state(path):
    """(weather, intensity) of the file already there, or None."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d.get("weather"), d.get("intensity")
    except (OSError, ValueError, AttributeError):
        return None


def default_out():
    env = os.environ.get("MP_WEATHER_FILE")
    if env and env.strip():
        return Path(env)
    return Path.home() / ".mindpalace" / "live_weather.json"


def run(argv=None, opener=urllib.request.urlopen, now=time.time):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="output file (default: MP_WEATHER_FILE or ~/.mindpalace/live_weather.json)")
    ap.add_argument("--location", help="location json (default: ~/.mindpalace/weather_location.json, else live IP lookup)")
    ap.add_argument("--dry-run", action="store_true", help="print the record, write nothing")
    ap.add_argument("--from-code", type=int, help="offline: use this WMO weather code")
    a = ap.parse_args(argv)
    def log(msg):
        if not a.dry_run:
            log_line(a.out or default_out(), msg)

    log("START")
    try:
        if a.from_code is None:
            lat, lon = load_location(a.location, opener)
            current = fetch_current(lat, lon, opener)
        else:
            current = {"weather_code": a.from_code}
        record = build_record(current, now())
        text = encode(record)
        if a.dry_run:
            print(text)
        else:
            before = read_state(a.out or default_out())
            write_atomic(a.out or default_out(), text)
            if before != (record["weather"], record["intensity"]):
                print(f"WEATHER: {record['weather']} intensity={record['intensity']:.2f}")
    except OSError as e:  # write failure: report it like any other failure
        e = PullError(f"write failed: {e}")
        if sys.stderr is not None:
            print(f"[weather_pull] {e}", file=sys.stderr)
        log(f"FAIL {e}")
        print(f"WEATHER_ERR: {e}")
        return 1
    except PullError as e:
        if sys.stderr is not None:  # pythonw (the scheduled task) has no stderr
            print(f"[weather_pull] {e} (existing file left untouched)", file=sys.stderr)
        log(f"FAIL {e}")
        print(f"WEATHER_ERR: {e}")
        return 1
    log("OK " + text)
    return 0


LOG_MAX_BYTES = 64 * 1024


def log_line(out_path, msg):
    """One line per run in weather_pull.log beside the output (the scheduled task has no console).
    Truncated when it passes 64 KiB. Logging never fails the run."""
    try:
        log = Path(out_path).with_name("weather_pull.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > LOG_MAX_BYTES:
            log.write_text("", encoding="utf-8")
        with open(log, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass


def arm_deadline(seconds=DEADLINE_S, out=None):
    """Kill this process after `seconds` no matter what it is blocked in (exit 2). The temp-file swap
    means a kill mid-write still leaves the old file intact."""
    import threading
    def expire():
        try:
            if out:
                log_line(out, f"FAIL deadline {seconds}s")
        finally:
            os._exit(2)

    t = threading.Timer(seconds, expire)
    t.daemon = True
    t.start()
    return t


if __name__ == "__main__":
    import socket
    socket.setdefaulttimeout(TIMEOUT_S)
    arm_deadline(out=None if "--dry-run" in sys.argv else default_out())
    rc = run()
    # os._exit, not sys.exit: under the scheduled task (pythonw) interpreter shutdown was seen to hang,
    # which blocks every later run. Nothing needs finalizing: the write is already fsynced and replaced.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    os._exit(rc)
