"""Bounded reader/writer hammer (TODO 3): N reader threads and M writer threads, each with its OWN connection, against one store
for a fixed number of seconds. Reports ops, latency percentiles, the longest lock wait, lock errors, and every transaction that
held the write slot past the threshold, by name.

    python -m swarmdb.hammer --dir DIR --store gemstore --readers 6 --writers 1 --seconds 15

Exit 0 when there were no errors of any kind, 3 otherwise. Writes only into --dir (use a scratch folder).
"""
import argparse
import json
import multiprocessing as mp
import os
import random
import sqlite3
import sys
import threading
import time
from pathlib import Path

from . import actionlog, guard, stores


def _pct(xs, p):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100.0 * (len(xs) - 1))))]


def _summ(xs):
    return {"n": len(xs), "p50_ms": round(_pct(xs, 50), 2), "p95_ms": round(_pct(xs, 95), 2), "p99_ms": round(_pct(xs, 99), 2),
            "max_ms": round(max(xs), 2) if xs else 0.0}


def run(base, store="gemstore", readers=6, writers=1, seconds=10.0, busy_timeout_ms=5000, hold_threshold_ms=250.0,
        max_writes_per_writer=20000, seed_records=300, inject_slow=None, checkpointer=False, autocheckpoint_pages=None, sink=None, synchronous=None):
    """-> dict of results. inject_slow=(who, hold_ms) makes one extra writer hold the slot once, to prove it is named."""
    spec = stores.load_spec()
    if autocheckpoint_pages is not None:
        spec["pragmas"]["wal_autocheckpoint_pages"] = autocheckpoint_pages
    if synchronous:
        spec["pragmas"]["synchronous"] = synchronous
    codes, _ = stores.vocabulary()
    weighted = spec["stores"][store]["weight"] != "none"
    log = actionlog.ActionLog(sink if sink is not None else actionlog.ListSink(), stores.infra_regions())
    stats, tok = guard.Stats(), stores.grant_write("dispenser")
    seedc = stores.connect(store, base, busy_timeout_ms, spec=spec)
    t0 = int(time.time())
    stores.put_chunks(seedc, store, [_rec(f"seed{i}", t0, codes, weighted) for i in range(seed_records)], tok)
    seedc.close()
    stop = threading.Event()
    rlat, wlat, rerr = [], [], []
    lock = threading.Lock()
    commits = [0]

    def reader(k):
        c = stores.connect(store, base, busy_timeout_ms, spec=spec)
        rng = random.Random(k)
        while not stop.is_set():
            t = time.perf_counter()
            try:
                stores.query(c, regions=[rng.choice(codes)], limit=20)
            except sqlite3.Error as e:
                with lock:
                    rerr.append((f"reader{k}", type(e).__name__ + ": " + str(e)[:60]))
                continue
            with lock:
                rlat.append((time.perf_counter() - t) * 1000.0)
        c.close()

    def writer(k):
        c = stores.connect(store, base, busy_timeout_ms, spec=spec)
        rng = random.Random(1000 + k)
        n = 0
        while not stop.is_set() and n < max_writes_per_writer:
            r = _rec(f"w{k}-{n}-{rng.randrange(10**6)}", int(time.time()), codes, weighted, rng)
            t = time.perf_counter()
            try:
                stores.put(c, store, r, tok, hold_sink=log.event, stats=stats, threshold_ms=hold_threshold_ms)
            except sqlite3.Error as e:
                stats.error(f"writer{k}", store, e)
                continue
            with lock:
                wlat.append((time.perf_counter() - t) * 1000.0)
                commits[0] += 1
            n += 1
        c.close()

    def slow(who, hold_ms):
        c = stores.connect(store, base, busy_timeout_ms, spec=spec)
        time.sleep(min(1.0, seconds / 4.0))
        try:
            with guard.txn(c, who, store, hold_threshold_ms, log.event, stats):
                time.sleep(hold_ms / 1000.0)
        except sqlite3.Error as e:
            stats.error(who, store, e)
        c.close()

    def ckpt():
        c = stores.connect(store, base, busy_timeout_ms, spec=spec)
        while not stop.is_set():
            try:
                c.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except sqlite3.Error as e:
                stats.error("checkpointer", store, e)
            stop.wait(0.5)
        c.close()

    ths = [threading.Thread(target=reader, args=(i,), daemon=True) for i in range(readers)]
    ths += [threading.Thread(target=writer, args=(i,), daemon=True) for i in range(writers)]
    if inject_slow:
        ths.append(threading.Thread(target=slow, args=inject_slow, daemon=True))
    if checkpointer:
        ths.append(threading.Thread(target=ckpt, daemon=True))
    start = time.perf_counter()
    for t in ths:
        t.start()
    time.sleep(seconds)
    stop.set()
    for t in ths:
        t.join(timeout=30)
    elapsed = time.perf_counter() - start
    chk = stores.connect(store, base, busy_timeout_ms, spec=spec)
    integ = stores.integrity(chk)
    nrec = stores.count(chk)
    chk.close()
    path = stores.db_path(store, base, spec)
    wal = Path(str(path) + "-wal")
    errors = list(stats.errors) + [tuple(e) for e in rerr]
    lock_errors = [e for e in errors if "locked" in e[2 if len(e) > 2 else 1].lower() or "busy" in e[2 if len(e) > 2 else 1].lower()]
    return {"store": store, "readers": readers, "writers": writers, "seconds": round(elapsed, 2), "busy_timeout_ms": busy_timeout_ms,
            "hold_threshold_ms": hold_threshold_ms, "autocheckpoint_pages": spec["pragmas"]["wal_autocheckpoint_pages"],
            "checkpointer": checkpointer,
            "reader_ops": _summ(rlat), "writer_ops": _summ(wlat), "writer_commits": commits[0],
            "writes_per_s": round(commits[0] / elapsed, 1), "reads_per_s": round(len(rlat) / elapsed, 1),
            "max_lock_wait_ms": round(max(stats.waits), 2) if stats.waits else 0.0,
            "max_hold_ms": round(max(stats.holds), 2) if stats.holds else 0.0,
            "errors": len(errors), "lock_errors": len(lock_errors), "error_sample": errors[:3],
            "slow_holders": [{"who": e["who"], "hold_ms": e["hold_ms"]} for e in stats.slow],
            "action_log_events": len(getattr(log.sink, "records", [])) if hasattr(log.sink, "records") else None,
            "integrity": integ, "records": nrec, "db_bytes": path.stat().st_size, "wal_bytes": wal.stat().st_size if wal.exists() else 0}


def _worker(role, k, base, store, start_at, seconds, busy_timeout_ms, hold_threshold_ms, max_writes, inject, q):
    """One hammer worker in its OWN process (own interpreter lock, own connection): the waits measured are SQLite's, not Python's."""
    import time as _t
    from swarmdb import guard as _g, stores as _s
    out = {"role": role, "k": k, "lat": [], "waits": [], "holds": [], "errors": [], "slow": [], "commits": 0}
    try:
        spec = _s.load_spec()
        if os.environ.get('SWARMDB_SYNC'):
            spec['pragmas']['synchronous'] = os.environ['SWARMDB_SYNC']
        codes, _ = _s.vocabulary()
        weighted = spec["stores"][store]["weight"] != "none"
        c = _s.connect(store, base, busy_timeout_ms, spec=spec)
        tok = _s.grant_write("dispenser")
        st = _g.Stats()
        rng = random.Random(k * 7919 + (1 if role == "reader" else 2))
        while _t.time() < start_at:
            _t.sleep(0.01)
        end = start_at + seconds
        if role == "reader":
            while _t.time() < end:
                t = _t.perf_counter()
                try:
                    _s.query(c, regions=[rng.choice(codes)], limit=20)
                    out["lat"].append((_t.perf_counter() - t) * 1000.0)
                except sqlite3.Error as e:
                    out["errors"].append((f"reader{k}", store, type(e).__name__ + ": " + str(e)[:60]))
        elif role == "writer":
            n = 0
            while _t.time() < end and n < max_writes:
                r = _rec(f"p{k}-{n}-{rng.randrange(10**6)}", int(_t.time()), codes, weighted, rng)
                t = _t.perf_counter()
                try:
                    _s.put(c, store, r, tok, stats=st, threshold_ms=hold_threshold_ms)
                    out["lat"].append((_t.perf_counter() - t) * 1000.0)
                    out["commits"] += 1
                    n += 1
                except sqlite3.Error as e:
                    out["errors"].append((f"writer{k}", store, type(e).__name__ + ": " + str(e)[:60]))
        elif role == "slow":
            _t.sleep(min(1.0, seconds / 4.0))
            who, ms = inject
            try:
                with _g.txn(c, who, store, hold_threshold_ms, None, st):
                    _t.sleep(ms / 1000.0)
            except sqlite3.Error as e:
                out["errors"].append((who, store, type(e).__name__ + ": " + str(e)[:60]))
        elif role == "ckpt":
            while _t.time() < end:
                try:
                    c.execute("PRAGMA wal_checkpoint(PASSIVE)")
                except sqlite3.Error as e:
                    out["errors"].append(("checkpointer", store, type(e).__name__ + ": " + str(e)[:60]))
                _t.sleep(0.5)
        out["waits"], out["holds"], out["slow"] = st.waits, st.holds, st.slow
        out["errors"] += [tuple(e) for e in st.errors]
        c.close()
    except Exception as e:   # a worker that cannot start is itself a result
        out["errors"].append((f"{role}{k}", store, "worker failed: " + type(e).__name__ + ": " + str(e)[:60]))
    q.put(out)


def run_procs(base, store="gemstore", readers=6, writers=1, seconds=10.0, busy_timeout_ms=5000, hold_threshold_ms=250.0,
              max_writes_per_writer=20000, seed_records=300, inject_slow=None, checkpointer=False, autocheckpoint_pages=None,
              sink=None, startup_s=None, synchronous=None):
    """Same measurement as run(), but every reader and writer is its own process, so Python's interpreter lock cannot inflate a wait."""
    spec = stores.load_spec()
    if autocheckpoint_pages is not None:
        spec["pragmas"]["wal_autocheckpoint_pages"] = autocheckpoint_pages
    if synchronous:
        spec["pragmas"]["synchronous"] = synchronous
    codes, _ = stores.vocabulary()
    weighted = spec["stores"][store]["weight"] != "none"
    log = actionlog.ActionLog(sink if sink is not None else actionlog.ListSink(), stores.infra_regions())
    tok = stores.grant_write("dispenser")
    seedc = stores.connect(store, base, busy_timeout_ms, spec=spec)
    t0 = int(time.time())
    stores.put_chunks(seedc, store, [_rec(f"seed{i}", t0, codes, weighted) for i in range(seed_records)], tok)
    seedc.close()
    if synchronous:
        os.environ['SWARMDB_SYNC'] = synchronous
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    jobs = [("reader", i, None) for i in range(readers)] + [("writer", i, None) for i in range(writers)]
    if inject_slow:
        jobs.append(("slow", 0, inject_slow))
    if checkpointer:
        jobs.append(("ckpt", 0, None))
    start_at = time.time() + (startup_s if startup_s is not None else 4.0 + 1.5 * len(jobs))
    procs = [ctx.Process(target=_worker, args=(role, k, str(base), store, start_at, seconds, busy_timeout_ms, hold_threshold_ms,
                                               max_writes_per_writer, inj, q), daemon=True) for role, k, inj in jobs]
    for p in procs:
        p.start()
    outs = [q.get(timeout=start_at - time.time() + seconds + 120) for _ in procs]
    for p in procs:
        p.join(timeout=30)
    rlat = [x for o in outs if o["role"] == "reader" for x in o["lat"]]
    wlat = [x for o in outs if o["role"] == "writer" for x in o["lat"]]
    waits = [x for o in outs for x in o["waits"]]
    holds = [x for o in outs for x in o["holds"]]
    slow = [e for o in outs for e in o["slow"]]
    errors = [tuple(e) for o in outs for e in o["errors"]]
    for e in slow:
        log.event({"who": e["who"], "verb": "slow-holder", "store": store, "hold_ms": e["hold_ms"], "threshold_ms": e["threshold_ms"]})
    commits = sum(o["commits"] for o in outs)
    chk = stores.connect(store, base, busy_timeout_ms, spec=spec)
    integ, nrec = stores.integrity(chk), stores.count(chk)
    chk.close()
    path = stores.db_path(store, base, spec)
    wal = Path(str(path) + "-wal")
    msg = lambda e: e[2].lower()
    lock_errors = [e for e in errors if "locked" in msg(e) or "busy" in msg(e)]
    return {"mode": "processes", "store": store, "readers": readers, "writers": writers, "seconds": seconds, "busy_timeout_ms": busy_timeout_ms,
            "hold_threshold_ms": hold_threshold_ms, "autocheckpoint_pages": spec["pragmas"]["wal_autocheckpoint_pages"], "checkpointer": checkpointer,
            "reader_ops": _summ(rlat), "writer_ops": _summ(wlat), "writer_commits": commits,
            "writes_per_s": round(commits / seconds, 1), "reads_per_s": round(len(rlat) / seconds, 1),
            "max_lock_wait_ms": round(max(waits), 2) if waits else 0.0, "max_hold_ms": round(max(holds), 2) if holds else 0.0,
            "p95_hold_ms": round(_pct(holds, 95), 2),
            "errors": len(errors), "lock_errors": len(lock_errors), "error_sample": errors[:3],
            "slow_holders": [{"who": e["who"], "hold_ms": e["hold_ms"]} for e in slow],
            "action_log_events": len(getattr(log.sink, "records", [])) if hasattr(log.sink, "records") else None,
            "integrity": integ, "records": nrec, "db_bytes": path.stat().st_size, "wal_bytes": wal.stat().st_size if wal.exists() else 0}


def _rec(rid, ts, codes, weighted, rng=None):
    rng = rng or random
    r = {"id": rid, "ts": ts, "regions": rng.sample(codes, 2), "source": "hammer", "corr": "hammer:" + rid, "body": "x" * 120,
         "meta": {"name": rid, "version": 1, "language": "py", "purpose": "hammer"}}      # meta lets the same record go to the scriptstore
    if weighted:
        r["weight"] = round(rng.random(), 3)
    return r


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--store", default="gemstore")
    ap.add_argument("--readers", type=int, default=6)
    ap.add_argument("--writers", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--busy-timeout-ms", type=int, default=5000)
    ap.add_argument("--hold-threshold-ms", type=float, default=250.0)
    ap.add_argument("--checkpointer", action="store_true")
    ap.add_argument("--autocheckpoint", type=int, default=None)
    ap.add_argument("--inject-slow", help="WHO:MS, one extra writer that holds the slot once")
    ap.add_argument("--synchronous", default=None, help="override PRAGMA synchronous for this run (OFF|NORMAL|FULL), to attribute commit stalls")
    ap.add_argument("--procs", action="store_true", help="every reader and writer in its own process (no shared interpreter lock)")
    a = ap.parse_args(argv)
    inj = None
    if a.inject_slow:
        w, ms = a.inject_slow.split(":")
        inj = (w, float(ms))
    fn = run_procs if a.procs else run
    res = fn(a.dir, a.store, a.readers, a.writers, a.seconds, a.busy_timeout_ms, a.hold_threshold_ms, inject_slow=inj,
             checkpointer=a.checkpointer, autocheckpoint_pages=a.autocheckpoint, synchronous=a.synchronous)
    print(json.dumps(res, indent=1, sort_keys=True))
    return 0 if res["errors"] == 0 and res["integrity"] == ("ok", "ok") else 3


if __name__ == "__main__":
    sys.exit(main())
