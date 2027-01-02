"""The nightly restore-drill run, as one command the night cycle (outside this package) calls:

    python -m swarmdb.nightly --base DIR --snaps DIR --park DIR --quarantine DIR [--keep 3] [--max-age-hours H]

It snapshots every store, restores each snapshot into a throwaway scratch folder and proves it, parks old snapshots (moved, never
deleted) and prints ONE line: the age in hours of the oldest passing drill and the counts. Exit 0 when every store has a passing drill
inside the limit, 1 when any store failed, is overdue or was never drilled (the warden has paged), 2 on a usage error."""
import argparse
import sys
import time

from . import actionlog, dbwarden, stores


def line(rep):
    age = "none" if rep["oldest_age_h"] is None else f"{rep['oldest_age_h']}h"
    return (f"drill-age oldest={age} stores={len(rep['drills'])} failed={len(rep['failed'])} overdue={len(rep['overdue'])} "
            f"never={len(rep['never'])} {'ok' if rep['ok'] else 'NOT-OK'}")


def run(base, snaps, park, quarantine, keep=3, max_age_s=None, clock=time.time, pager=None):
    """Run the drill against a live folder, logging to its actionstore. -> the nightly_drill report."""
    conn = stores.connect("actionstore", base)
    try:
        log = actionlog.ActionLog(actionlog.StoreSink(conn), stores.infra_regions(), clock)
        w = dbwarden.DBWarden(base, snaps, park, quarantine, log, clock, pager=pager)
        return w.nightly_drill(keep=keep, max_age_s=max_age_s)
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="swarmdb.nightly", description=__doc__.split("\n")[0])
    for name in ("base", "snaps", "park", "quarantine"):
        ap.add_argument("--" + name, required=True)
    ap.add_argument("--keep", type=int, default=3)
    ap.add_argument("--max-age-hours", type=float, default=None)
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    limit = None if a.max_age_hours is None else int(a.max_age_hours * 3600)
    rep = run(a.base, a.snaps, a.park, a.quarantine, a.keep, limit)
    print(line(rep))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
