#!/usr/bin/env python3
"""ollama_loads.py: how often Ollama loads a model, hour by hour (#500, NEXT_STEPS 157+158).

Every load reads the model from disk again. When more models take turns than the server may keep resident, each
turn throws one out and loads another, and a hard disk never rests: the thrash that comes before the NO_QUORUM
livelock (#327). Sampling /api/ps misses loads between two samples, so the count comes from the server's own log,
which has one line per load.

  python scripts/ollama_loads.py            # the last 24 h, one line per hour, then the verdict

Read-only apart from the small hourly history that the weekly report keeps, because the server log is trimmed about
once a day. Stores hours and counts only, never prompts or replies. Exit: 0 measured, 2 no log to measure.

ALERT_PER_HOUR = 30 comes from step 157 and fits this box's own logs (175 active hours, 2026-10-07 to 12-27):
calm days had a median of 15 loads/h and a 95th percentile of 20; the busy stretches ran at 35-39 and at 41-79.
"""
import json
import os
import re
import sys
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path

ALERT_PER_HOUR = 30                # loads/h; an hour alerts when it is ABOVE this
STALE_AFTER = timedelta(hours=2)   # an idle server still logs a health check at least this often
KEEP = timedelta(days=8)           # history: the report's 7 days plus one
MAX_LOG_BYTES = 32 * 1024 * 1024   # read the tail only; a day is about 22 MB at 50 loads/h
LOG_ENV = "OLLAMA_SERVER_LOG"
LOG_NAMES = ("server-task.err.log", "server.log")
HOUR = "%Y-%m-%dT%H"

LOAD_MARK = 'msg="loading model via llama-server"'
FAIL_MARK = 'msg="Load failed"'
_TIME = re.compile(r"time=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)")
_GIN = re.compile(r"\[GIN\] (\d{4})/(\d\d)/(\d\d) - (\d\d:\d\d:\d\d)")
_MODEL = re.compile(r"sha256-([0-9a-f]{12})")

Log = namedtuple("Log", "loads fails hours newest")   # [(time, model)], [time], {hour}, time or None
EMPTY = Log([], [], frozenset(), None)


def find_log(env=None):
    """The server log in use: $OLLAMA_SERVER_LOG, else the most recently written known name. None if there is none."""
    env = os.environ if env is None else env
    if env.get(LOG_ENV):
        path = Path(env[LOG_ENV])
        return path if path.is_file() else None
    found = [p for p in (Path(env.get("LOCALAPPDATA", "")) / "Ollama" / n for n in LOG_NAMES) if p.is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def parse(lines):
    """Read log lines into a Log. Lines without a time stamp are skipped."""
    loads, fails, hours, newest = [], [], set(), None
    for line in lines:
        m = _TIME.match(line)
        if m:
            when = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")
        else:
            g = _GIN.match(line)
            if not g:
                continue
            when = datetime.strptime("%s-%s-%s %s" % g.groups(), "%Y-%m-%d %H:%M:%S")
        hours.add(when.strftime(HOUR))
        newest = when if newest is None else max(newest, when)
        if LOAD_MARK in line:
            model = _MODEL.search(line)
            loads.append((when, model.group(1) if model else "unknown"))
        elif FAIL_MARK in line:
            fails.append(when)
    return Log(loads, fails, frozenset(hours), newest)


def read(path, max_bytes=MAX_LOG_BYTES):
    """parse() the last max_bytes of a log. EMPTY when there is no file or it can't be read."""
    if path is None:
        return EMPTY
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - max_bytes))
            if size > max_bytes:
                f.readline()  # the first line is cut
            return parse(raw.decode("utf-8", "replace") for raw in f)
    except OSError:
        return EMPTY


def last_hour(log, now):
    """(loads, distinct models) in the 60 minutes up to now."""
    recent = [model for when, model in log.loads if now - timedelta(hours=1) < when <= now]
    return len(recent), len(set(recent))


def age_problem(log, now):
    """Why the log can't be trusted for the current rate, or None."""
    if log.newest is None:
        return "no Ollama server log found"
    if now - log.newest > STALE_AFTER:
        return "the server log is stale: its newest line is %.1f h old" % ((now - log.newest).total_seconds() / 3600)
    return None


def by_hour(log):
    """{hour: [loads, failed starts, distinct models]} for every hour the log covers, quiet hours included."""
    out = {h: [0, 0, 0] for h in log.hours}
    models = {}
    for when, model in log.loads:
        h = when.strftime(HOUR)
        out[h][0] += 1
        models.setdefault(h, set()).add(model)
    for when in log.fails:
        out[when.strftime(HOUR)][1] += 1
    for h, names in models.items():
        out[h][2] = len(names)
    return out


def update_history(path, hours, now):
    """Merge hours into the history file and return it. A trimmed log shows fewer loads for an hour already recorded,
    so the larger count wins. An unreadable history starts again; a failed write is not fatal."""
    path = Path(path)
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        old = {h: [int(n) for n in v] for h, v in old.items() if len(v) == 3}
    except (OSError, ValueError, AttributeError, TypeError):
        old = {}
    merged = {h: [max(a, b) for a, b in zip(old.get(h, [0, 0, 0]), hours.get(h, [0, 0, 0]))]
              for h in set(old) | set(hours)}
    first = (now - KEEP).strftime(HOUR)
    merged = {h: merged[h] for h in sorted(merged) if h >= first}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        print("model-load history not saved:", str(e)[:80])
    return merged


def summary(hours, now, days=7):
    """Totals for the last `days` days, or None when nothing was measured."""
    first = (now - timedelta(days=days)).strftime(HOUR)
    seen = {h: v for h, v in hours.items() if h >= first}
    if not seen:
        return None
    peak = max(sorted(seen), key=lambda h: seen[h][0])
    loads = sum(v[0] for v in seen.values())
    return {"hours": len(seen), "loads": loads, "failed": sum(v[1] for v in seen.values()),
            "average": loads / len(seen), "peak": seen[peak][0], "peak_hour": peak,
            "over": sum(v[0] > ALERT_PER_HOUR for v in seen.values())}


def report_lines(hours, now, problem=None):
    """Markdown bullets for the weekly report. Always at least one, so a missing measurement is visible."""
    s = summary(hours, now)
    if s is None:
        return ["- model loads (Ollama): not measured (%s)" % (problem or "no hours recorded")]
    lines = ["- model loads (Ollama): %d in %d h measured, %.1f/h average, peak %d/h at %s:00; "
             "%d of %d h above %d/h; %d failed starts" % (
                 s["loads"], s["hours"], s["average"], s["peak"], s["peak_hour"].replace("T", " "),
                 s["over"], s["hours"], ALERT_PER_HOUR, s["failed"])]
    if problem:
        lines.append("- model loads (Ollama): %s" % problem)
    if s["over"]:
        lines.append("- **ALERT: model loads above %d/h in %d h (disk thrash signature)**" % (ALERT_PER_HOUR, s["over"]))
    return lines


def main():
    """Print the last 24 hours and the verdict."""
    now = datetime.now()
    log = read(find_log())
    hours = by_hour(log)
    first = (now - timedelta(hours=24)).strftime(HOUR)
    for h in sorted(h for h in hours if h >= first):
        loads, failed, distinct = hours[h]
        print("%s:00  %3d loads/h  %d models  %d failed%s" % (
            h.replace("T", " "), loads, distinct, failed, "  ABOVE %d/h" % ALERT_PER_HOUR if loads > ALERT_PER_HOUR else ""))
    print("\n".join(report_lines(hours, now, age_problem(log, now))))
    return 2 if log.newest is None else 0


if __name__ == "__main__":
    sys.exit(main())
