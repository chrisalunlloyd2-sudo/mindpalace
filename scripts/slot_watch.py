#!/usr/bin/env python3
"""slot_watch.py: who holds the Hermes job slot, and what is waiting behind it.

Hermes runs one job at a time. A cloud-model job that takes two hours holds the slot for two hours, and the
second-long script jobs behind it (the push heartbeat, the watchdogs, the model sampler) are skipped with
"already running". Nothing said so: the heartbeat just went quiet (44 of 80 half-hour slots on 2026-12-27/28).

  python scripts/slot_watch.py            # last 24 h from Hermes's agent.log, and the jobs overdue right now

Read-only. Prints job names, minutes and counts. Exit 0 always, 2 when there is no log to read.
Env: HERMES_HOME (default %LOCALAPPDATA%/hermes).
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

WINDOW = timedelta(hours=24)       # how far back the history looks
GRACE = timedelta(minutes=2)       # a job is overdue once its next run is more than this far in the past
STALE_RUN = timedelta(hours=6)     # a start with no end after this long was a crash, not a job still running
STAMP = r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ \w+ cron\.scheduler: "
START = re.compile(STAMP + r"Running job '([^']+)'")
END = re.compile(STAMP + r"Job '([^']+)' (?:completed successfully|failed)")
SKIP = re.compile(STAMP + r"Job '([^']+)' already running")


def home(env=None):
    env = os.environ if env is None else env
    return Path(env.get("HERMES_HOME") or Path(env.get("LOCALAPPDATA", ".")) / "hermes")


def when(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


def parse(lines):
    """([(name, start, end or None)], Counter of skips by job name), in log order."""
    runs, open_, skips = [], {}, Counter()
    for line in lines:
        m = START.match(line)
        if m:
            if m.group(2) in open_:                 # the earlier start never ended
                runs.append((m.group(2), open_.pop(m.group(2)), None))
            open_[m.group(2)] = when(m.group(1))
            continue
        m = END.match(line)
        if m and m.group(2) in open_:
            runs.append((m.group(2), open_.pop(m.group(2)), when(m.group(1))))
            continue
        m = SKIP.match(line)
        if m:
            skips[m.group(2)] += 1
    runs.extend((name, start, None) for name, start in open_.items())
    return runs, skips


def holder(runs, now):
    """(name, minutes held) of the job running right now, or None. A start older than STALE_RUN is a crash."""
    live = [(n, s) for n, s, e in runs if e is None and now - s <= STALE_RUN]
    if not live:
        return None
    name, start = max(live, key=lambda r: r[1])
    return name, int((now - start).total_seconds() // 60)


def held(runs, now, window=WINDOW):
    """{name: [runs, minutes]} of slot time inside the last `window`, a still-running job counted up to now."""
    first, out = now - window, {}
    for name, start, end in runs:
        if end is None and now - start > STALE_RUN:
            continue
        a, b = max(start, first), min(end or now, now)
        if b <= a:
            continue
        row = out.setdefault(name, [0, 0.0])
        row[0] += 1
        row[1] += (b - a).total_seconds() / 60
    return out


def overdue(jobs, now, grace=GRACE):
    """[(name, minutes late)] for enabled jobs whose next run is more than `grace` in the past, latest first."""
    late = []
    for j in jobs:
        nxt = j.get("next_run_at")
        if not j.get("enabled") or not nxt:
            continue
        try:
            due = datetime.fromisoformat(nxt).astimezone().replace(tzinfo=None)
        except ValueError:
            continue
        if now - due > grace:
            late.append((j.get("name", "?"), int((now - due).total_seconds() // 60)))
    return sorted(late, key=lambda r: -r[1])


def report(runs, skips, jobs, now):
    """The lines to print."""
    out = []
    h = holder(runs, now)
    out.append("slot: held by %s for %d min" % h if h else "slot: free")
    mine = held(runs, now)
    total = sum(m for _, m in mine.values())
    out.append("agent jobs held the slot %.1f h of the last %d h (%d%%)" % (
        total / 60, WINDOW.total_seconds() // 3600, round(100 * total / (WINDOW.total_seconds() / 60))))
    for name, (n, m) in sorted(mine.items(), key=lambda kv: -kv[1][1]):
        out.append("  %-34s %d run%s, %.1f h" % (name, n, "" if n == 1 else "s", m / 60))
    if skips:
        out.append("skipped, because the job was still marked running (whole log):")
        for name, n in skips.most_common(6):
            out.append("  %-34s %d" % (name, n))
    late = overdue(jobs, now)
    out.append("overdue now: %d job%s%s" % (len(late), "" if len(late) == 1 else "s",
                                           ", oldest %d min late" % late[0][1] if late else ""))
    out.extend("  %-34s %d min late" % row for row in late[:6])
    return out


def main(env=None, now=None):
    base = home(env)
    lines = []
    for name in ("agent.log.1", "agent.log"):
        try:
            with open(base / "logs" / name, encoding="utf-8", errors="replace") as f:
                lines.extend(f)
        except OSError:
            continue
    if not lines:
        print("slot_watch: no agent.log under %s" % base)
        return 2
    try:
        jobs = json.loads((base / "cron" / "jobs.json").read_text(encoding="utf-8")).get("jobs", [])
    except (OSError, ValueError, AttributeError):
        jobs = []
    runs, skips = parse(lines)
    print("\n".join(report(runs, skips, jobs, now or datetime.now())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
