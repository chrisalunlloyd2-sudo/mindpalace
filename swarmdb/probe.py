"""Latency probe (TODO 8): flags a slow store BEFORE it is down.

Per store it times a few indexed reads and the acquisition of the write slot (BEGIN IMMEDIATE then ROLLBACK: nothing is written).
    ok    p95 read under slow_read_p95_ms and slot under slow_slot_ms
    slow  either is over its limit but the store still answers
    down  an error, or any step took as long as the busy timeout (down_ms)

The limits can differ per store: a "per_store" block in the config overrides slow_read_p95_ms and slow_slot_ms for the store it names
(a store written one record at a time holds the slot longer than one written in batches). down_ms is the same for every store.
"""
import json
import sqlite3
import time
from pathlib import Path

from . import stores

CONFIG_PATH = Path(__file__).resolve().parent / "data" / "probe.json"


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def limits(cfg, store):
    """-> (slow_read_p95_ms, slow_slot_ms) for one store: the config's own values, overridden by its per_store entry if it has one."""
    over = (cfg.get("per_store") or {}).get(store) or {}
    return float(over.get("slow_read_p95_ms", cfg["slow_read_p95_ms"])), float(over.get("slow_slot_ms", cfg["slow_slot_ms"]))


def table(cfg=None, spec=None):
    """The thresholds in force per store: [{'store', 'slow_read_p95_ms', 'slow_slot_ms', 'down_ms'}]."""
    cfg = cfg or load_config()
    spec = spec or stores.load_spec()
    return [dict(zip(("store", "slow_read_p95_ms", "slow_slot_ms"), (s,) + limits(cfg, s)), down_ms=float(cfg["down_ms"])) for s in spec["stores"]]


def _p(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else 0.0


def probe_store(store, read_fn, slot_fn, cfg=None, timer=time.perf_counter):
    """read_fn() and slot_fn() do one operation each. Returns a dict with state ok|slow|down and the numbers."""
    cfg = cfg or load_config()
    reads, slot, err = [], None, None
    try:
        for _ in range(int(cfg["samples"])):
            t = timer()
            read_fn()
            reads.append((timer() - t) * 1000.0)
        t = timer()
        slot_fn()
        slot = (timer() - t) * 1000.0
    except Exception as e:
        err = type(e).__name__ + ": " + str(e)[:60]
    res = {"store": store, "samples": len(reads), "read_p50_ms": round(_p(reads, 0.5), 2), "read_p95_ms": round(_p(reads, 0.95), 2),
           "read_max_ms": round(max(reads), 2) if reads else 0.0, "slot_ms": round(slot, 2) if slot is not None else None, "reason": ""}
    worst = max([x for x in (res["read_max_ms"], slot or 0.0)])
    if err or worst >= cfg["down_ms"]:
        res["state"], res["reason"] = "down", err or f"a step took {worst:.0f} ms (limit {cfg['down_ms']:.0f})"
    elif res["read_p95_ms"] >= limits(cfg, store)[0] or (slot or 0.0) >= limits(cfg, store)[1]:
        read_lim, slot_lim = limits(cfg, store)
        res["state"] = "slow"
        res["reason"] = f"read p95 {res['read_p95_ms']} ms (limit {read_lim})" if res["read_p95_ms"] >= read_lim \
            else f"write slot took {res['slot_ms']} ms (limit {slot_lim})"
    else:
        res["state"] = "ok"
    return res


def probe_all(base, cfg=None, spec=None):
    spec = spec or stores.load_spec()
    out = []
    for store in spec["stores"]:
        path = stores.db_path(store, base, spec)
        if not path.exists():
            out.append({"store": store, "state": "down", "reason": "store file is missing", "samples": 0})
            continue
        try:
            conn = stores.connect(store, base, busy_timeout_ms=int((cfg or load_config())["down_ms"]), spec=spec, create=False)
        except sqlite3.Error as e:                                  # an unreadable file is a store that is down, not a crash
            out.append({"store": store, "state": "down", "reason": f"cannot open: {type(e).__name__}: {str(e)[:60]}", "samples": 0})
            continue

        def rd(c=conn):
            c.execute("SELECT id FROM records WHERE id IN (SELECT record_id FROM record_regions LIMIT 1) LIMIT 1").fetchall()

        def sl(c=conn):
            c.execute("BEGIN IMMEDIATE")
            c.execute("ROLLBACK")
        try:
            out.append(probe_store(store, rd, sl, cfg))
        finally:
            conn.close()
    return out


def line(r):
    if r["state"] == "down" or r.get("slot_ms") is None:
        return f"{r['store']:<13} {r['state'].upper():<5} {r['reason']}"
    return f"{r['store']:<13} {r['state'].upper():<5} read p50 {r['read_p50_ms']} p95 {r['read_p95_ms']} max {r['read_max_ms']} ms | slot {r['slot_ms']} ms" + (f" | {r['reason']}" if r["reason"] else "")
