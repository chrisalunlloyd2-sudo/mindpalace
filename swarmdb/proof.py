"""Proof runs that print numbers (scratch folders only; nothing here touches a live store).

    python -m swarmdb.proof stores  --dir SCRATCH      # TODO 2: build the six stores, integrity/quick check, tables, schema version, sizes
    python -m swarmdb.proof drill   --dir SCRATCH      # TODO 7: seed, snapshot, restore drill, corrupt, quarantine, heal, rotate, with timings
    python -m swarmdb.proof packet  --dir SCRATCH      # TODO 5: dispenser packet numbers (counts, tokens, budget)
    python -m swarmdb.proof stalls  --dir SCRATCH      # #516: where does a commit spend its time? raw disk fsync vs SQLite commit, FULL vs NORMAL, batched
    python -m swarmdb.proof growth  --dir SCRATCH      # #517: bytes per record per store, slope, projected size at the caps
    python -m swarmdb.proof sizes   --dir SCRATCH      # #518: packet bytes and tokens at top-5/10/20 hits against the budget
    python -m swarmdb.proof spot    --dir SCRATCH --region smoother   # one packet for a named region, header lines only, and whether each carries that region (exit 0 fit, 1 not, 2 unknown region)
Set SWARMDB_DATA to the private data folder to use the real vocabulary and roster.
"""
import argparse
import json
import os
import random
import shutil
import sys
import time
from pathlib import Path

from . import actionlog, dbwarden, dispenser, roster as rosterlib, schema, stores


def _fresh(d):
    d = Path(d)
    d.mkdir(parents=True, exist_ok=True)
    for sub in ("live", "snaps", "park", "quar", "scratch"):
        (d / sub).mkdir(exist_ok=True)
    return d


def cmd_stores(a):
    d = _fresh(a.dir)
    spec = stores.load_spec()
    rows, t0 = [], time.perf_counter()
    for name in spec["stores"]:
        t = time.perf_counter()
        c = stores.connect(name, d / "live", spec=spec)
        info = stores.describe(c)
        full, quick = stores.integrity(c)
        create_ms = round((time.perf_counter() - t) * 1000)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
        size = (d / "live" / spec["stores"][name]["file"]).stat().st_size
        rows.append({"store": name, "file": spec["stores"][name]["file"], "tables": info["tables"], "schema_version": info["user_version"],
                     "journal_mode": info["journal_mode"], "busy_timeout_ms": info["busy_timeout_ms"], "integrity_check": full,
                     "quick_check": quick, "bytes": size, "create_ms": create_ms, "weight": spec["stores"][name]["weight"],
                     "holds": spec["stores"][name]["holds"]})
    files = [r["file"] for r in rows]
    print(json.dumps({"proof": "stores", "stores": len(rows), "distinct_files": len(set(files)), "all_integrity_ok": all(r["integrity_check"] == "ok" for r in rows),
                      "all_quick_ok": all(r["quick_check"] == "ok" for r in rows), "total_ms": round((time.perf_counter() - t0) * 1000), "rows": rows}, indent=1))
    for r in rows:
        print(f"{r['store']:<13} v{r['schema_version']} {r['journal_mode']:<4} {r['bytes']:>6} B  integrity={r['integrity_check']} quick={r['quick_check']}  tables={','.join(r['tables'])}")


def _seed(d, n_each=200, seed=7):
    """Fill gemstore and giststore with deterministic records across the vocabulary, through the dispenser's token."""
    rnd = random.Random(seed)
    codes, _ = stores.vocabulary()
    tok = stores.grant_write("dispenser")
    now = int(time.time())
    for name in ("gemstore", "giststore"):
        c = stores.connect(name, d / "live")
        try:
            recs = []
            for i in range(n_each):
                rg = rnd.sample(codes, 1 + (i % 3 == 0))
                recs.append({"id": f"{name[:4]}-{i:04d}", "ts": now - rnd.randint(0, 20 * 86400), "regions": rg, "source": "seed",
                             "weight": round(rnd.uniform(0.05, 1.0), 3), "kind": "note", "body": f"record {i} about {' '.join(rg)} " * 6})
            stores.put_chunks(c, name, recs, tok)               # one commit per 200 records, not one per record
        finally:
            c.close()


def cmd_packet(a):
    d = _fresh(a.dir)
    lib_dir = d / "live"
    spec = stores.load_spec()
    for name in spec["stores"]:
        stores.connect(name, lib_dir, spec=spec).close()
    _seed(d)
    ros = rosterlib.Roster(rosterlib.load_roster(schema.data_dir() / "roster.jsonl"))
    disp = dispenser.Dispenser(lib_dir, roster=ros)
    asker = a.asker
    out = {"proof": "packet", "budget_tokens": disp.cfg["token_budget"], "chars_per_token": disp.cfg["chars_per_token"], "cases": []}
    for label, ctx in (("smoother context", "tune the smoother filter"), ("money context", "money budget"), ("two regions", "smoother and money budget"),
                       ("no region", "completely unrelated")):
        pkt = disp.dispense(asker, context=ctx)
        money = sum("money" in i["regions"] for i in pkt.items)
        out["cases"].append({"case": label, "regions": pkt.regions, "records_in_packet": len(pkt), "candidates": pkt.candidates, "tokens": pkt.tokens,
                             "budget": pkt.budget, "chars": len(pkt.text), "by_store": pkt.counts, "money_region_records": money,
                             "bodies": sum(i["body"] for i in pkt.items)})
    for b in (100, 200, 400, 800, 1600):
        pkt = disp.dispense(asker, context="tune the smoother filter", budget=b)
        out.setdefault("by_budget", []).append({"budget": b, "records": len(pkt), "tokens": pkt.tokens, "bodies": sum(i["body"] for i in pkt.items)})
    pkt = disp.dispense(asker, context="smoother filter")
    out["sample_packet"] = pkt.text.splitlines()[:6]
    disp.flush_log()
    out["actions_logged"] = stores.count(disp._conn("actionstore"))
    disp.close()
    print(json.dumps(out, indent=1))


def cmd_drill(a):
    d = _fresh(a.dir)
    spec = stores.load_spec()
    for name in spec["stores"]:
        stores.connect(name, d / "live", spec=spec).close()
    _seed(d, n_each=a.records)
    ac = stores.connect("actionstore", d / "live")
    log = actionlog.ActionLog(actionlog.StoreSink(ac), stores.infra_regions())
    w = dbwarden.DBWarden(d / "live", d / "snaps", d / "park", d / "quar", log)
    t0 = time.perf_counter()
    out = {"proof": "drill", "records_per_store": a.records}
    out["integrity_before"] = {s: w.integrity(s)["ok"] for s in spec["stores"]}
    snaps = {}
    for s in spec["stores"]:
        snaps[s] = w.snapshot(s)
    out["snapshots"] = {s: {"file": m["file"], "bytes": m["bytes"], "records": m["records"], "ms": m["ms"], "sha256": m["sha256"][:12]} for s, m in snaps.items()}
    drill = {s: w.restore_drill(snaps[s]["path"], d / "scratch") for s in spec["stores"]}
    out["restore_drill"] = {s: {"ok": r["ok"], "records": r.get("restored_records"), "ms": r["duration_ms"], "checks": sum(r["checks"].values())} for s, r in drill.items()}
    out["restore_drill_all_pass"] = all(r["ok"] for r in drill.values())
    out["lock_audit_findings"] = len(w.lock_audit())
    out["checkpoint_passive"] = w.checkpoint("gemstore")
    out["checkpoint_truncate_in_window"] = w.checkpoint("giststore", "TRUNCATE")
    # corruption + heal on gemstore (the action-log connection stays open so every step is recorded)
    victim = d / "live" / spec["stores"]["gemstore"]["file"]
    c = stores.connect("gemstore", d / "live")
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    with open(victim, "r+b") as fh:
        fh.seek(4096 * 3)
        fh.write(b"\xde\xad\xbe\xef" * 512)
    heal = w.heal("gemstore")
    out["heal"] = {"before_ok": heal["before"]["ok"], "action": heal["action"], "restored_from": heal["restore"]["from"], "records": heal["restore"]["records"],
                   "quarantined": heal["quarantine"]["moved"], "after_ok": heal["after"]["ok"] if heal.get("after") else None, "duration_ms": heal["duration_ms"],
                   "skipped_snapshots": len(heal["restore"]["skipped"])}
    # rotation: make 4 more, keep 2, never delete
    for _ in range(4):
        time.sleep(1.05)
        w.snapshot("gemstore")
    before = sum(1 for _ in (d / "snaps").rglob("*") if _.is_file())
    moved = w.rotate_snapshots("gemstore", keep=2)
    after_snaps = sum(1 for _ in (d / "snaps").rglob("*") if _.is_file())
    parked = sum(1 for _ in (d / "park").rglob("*") if _.is_file())
    out["rotation"] = {"files_before": before, "snapshots_moved": len(moved), "files_in_snaps": after_snaps, "files_in_park": parked, "none_deleted": before == after_snaps + parked}
    out["drill_total_ms"] = round((time.perf_counter() - t0) * 1000)
    rows = stores.query(ac, limit=2000)
    out["events_logged"] = {}
    for r in rows:
        out["events_logged"][r["kind"]] = out["events_logged"].get(r["kind"], 0) + 1
    out["events_total"], out["events_dropped"] = len(rows), log.dropped
    ac.close()
    print(json.dumps(out, indent=1))


def _pcts(xs):
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    q = lambda f: xs[min(len(xs) - 1, int(round(f * (len(xs) - 1))))]
    return {"n": len(xs), "p50_ms": round(q(0.5), 2), "p95_ms": round(q(0.95), 2), "p99_ms": round(q(0.99), 2), "max_ms": round(xs[-1], 2),
            "over_250ms": sum(1 for x in xs if x > 250.0)}


def _raw_fsync(path, n, fsync=True):
    """n small appends to one file, each followed by os.fsync (or not): the floor the disk itself sets for a durable commit."""
    out = []
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_BINARY if hasattr(os, "O_BINARY") else os.O_WRONLY | os.O_CREAT)
    try:
        buf = b"x" * 4096
        for _ in range(n):
            t = time.perf_counter()
            os.write(fd, buf)
            if fsync:
                os.fsync(fd)
            out.append((time.perf_counter() - t) * 1000.0)
    finally:
        os.close(fd)
    return out


def _commit_loop(d, store, sync, n, seconds):
    """n single-record commits (BEGIN IMMEDIATE, INSERT, COMMIT) with the statement time and the COMMIT time timed apart."""
    spec = stores.load_spec()
    spec["pragmas"]["synchronous"] = sync
    sub = d / f"stall_{sync.lower()}"
    sub.mkdir(parents=True, exist_ok=True)
    c = stores.connect(store, sub, spec=spec)
    codes, _ = stores.vocabulary()
    ins, com, tot = [], [], []
    deadline = time.perf_counter() + seconds
    for i in range(n):
        if time.perf_counter() > deadline:
            break
        t0 = time.perf_counter()
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO records(id, ts, source, weight, corr, kind, body, meta) VALUES (?,?,?,?,?,?,?,?)",
                  (f"x{i}", int(time.time()), "stall", 0.5, f"s{i}", "note", "x" * 120, None))
        c.execute("INSERT INTO record_regions(record_id, region) VALUES (?,?)", (f"x{i}", codes[0]))
        t1 = time.perf_counter()
        c.execute("COMMIT")
        t2 = time.perf_counter()
        ins.append((t1 - t0) * 1000.0)
        com.append((t2 - t1) * 1000.0)
        tot.append((t2 - t0) * 1000.0)
    t = time.perf_counter()
    row = c.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
    ckpt_ms = round((time.perf_counter() - t) * 1000.0, 2)
    wal = Path(str(sub / spec["stores"][store]["file"]) + "-wal")
    res = {"synchronous": sync, "commits": len(tot), "statements": _pcts(ins), "commit": _pcts(com), "total": _pcts(tot),
           "commits_per_s": round(len(tot) / max(1e-9, sum(tot) / 1000.0), 1), "passive_checkpoint_ms": ckpt_ms, "ckpt_frames": [row[1], row[2]],
           "wal_bytes": wal.stat().st_size if wal.exists() else 0}
    c.close()
    return res


def _batch_loop(d, store, batch, batches):
    """put_many in batches of `batch` records: the whole call, and (separately) how long the write slot was HELD."""
    from . import guard
    sub = d / f"stall_batch_{batch}"
    sub.mkdir(parents=True, exist_ok=True)
    spec = stores.load_spec()
    spec["batch_max"] = max(batch, spec["batch_max"])
    c = stores.connect(store, sub)
    tok = stores.grant_write("dispenser")
    codes, _ = stores.vocabulary()
    per, st = [], guard.Stats()
    orig = stores.load_spec
    stores.load_spec = lambda path=None, _s=spec: _s if path is None else orig(path)
    try:
        for b in range(batches):
            recs = [{"id": f"b{b}-{i}", "ts": int(time.time()), "regions": [codes[0]], "source": "stall", "weight": 0.5, "corr": f"b{b}", "kind": "note", "body": "x" * 120}
                    for i in range(batch)]
            t = time.perf_counter()
            stores.put_many(c, store, recs, tok, stats=st)
            per.append((time.perf_counter() - t) * 1000.0)
    finally:
        stores.load_spec = orig
    c.close()
    s = _pcts(per)
    return {"synchronous": "FULL", "batch": batch, "batches": batches, "whole_call": s, "slot_hold": _pcts(st.holds), "slot_wait": _pcts(st.waits),
            "per_record_ms_p50": round(s["p50_ms"] / batch, 3), "records_per_s_p50": round(batch / (s["p50_ms"] / 1000.0), 1) if s["p50_ms"] else None}


def cmd_stalls(a):
    d = _fresh(a.dir)
    n = a.records
    t0 = time.perf_counter()
    out = {"proof": "stalls", "n": n, "raw_fsync_4k": _pcts(_raw_fsync(d / "raw_fsync.bin", n, True)), "raw_write_4k_no_fsync": _pcts(_raw_fsync(d / "raw_nofsync.bin", n, False))}
    out["sqlite_full"] = _commit_loop(d, "gemstore", "FULL", n, a.seconds)
    out["sqlite_normal"] = _commit_loop(d, "gemstore", "NORMAL", n, a.seconds)
    out["batches_full"] = [_batch_loop(d, "giststore", n_, 8) for n_ in (1, 25, 50, 100, 200)]
    out["total_s"] = round(time.perf_counter() - t0, 1)
    print(json.dumps(out, indent=1))


# ---- #517: growth ----
def _shape(store, i, codes, now, rnd):
    rg = rnd.sample(codes, 1 + (i % 3 == 0))
    base = {"id": f"{store[:4]}-{i:06d}", "ts": now - rnd.randint(0, 86400), "regions": rg, "source": "agent-a", "corr": f"c:{now}:{i}:ab12cd"}
    if store == "gemstore":
        return dict(base, weight=round(rnd.random(), 3), kind="gem", body=("gem about " + " ".join(rg) + " ") * 12, meta={"tags": ["a", "b"], "sop": "md-task"})
    if store == "giststore":
        return dict(base, kind="gist", body=("gist about " + " ".join(rg) + " ") * 8, meta={"verb": "noted"})
    if store == "nmctstore":
        return dict(base, kind="seal" if i % 4 else "failure", body="proof note " * 12, meta={"subject": f"claim-{i % 400}", "gate": "g1"})
    if store == "scriptstore":
        return dict(base, kind="script", body=("echo step %d\n" % i) * 90, meta={"name": f"script-{i}", "version": 1, "language": "python", "purpose": "a helper"})
    if store == "rememberwhen":
        return dict(base, weight=round(rnd.random(), 3), kind="memory", body="remembered " * 14)
    if i % 2:    # actionstore: a dispense row names the ids it showed, a deposit row names the record
        ids = [f"gems-{rnd.randint(0, 999999):06d}" for _ in range(20)]
        return dict(base, id=f"act:{now}:{i}:ab12cd", kind="dispense", source="agent-a", meta={"store": "gemstore+giststore", "count": 20, "ok": True,
                    "detail": "candidates=70 tokens=796/800", "ids": ids})
    return dict(base, id=f"act:{now}:{i}:ab12cd", kind="deposit", source="agent-a", meta={"store": "giststore", "count": 1, "ok": True, "detail": f"gist-{i:06d}"})


def cmd_growth(a):
    d = _fresh(a.dir)
    spec = stores.load_spec()
    codes, _ = stores.vocabulary()
    tok = stores.grant_write("dispenser")
    steps = [0, 250, 500, 1000]
    out, now = [], int(time.time())
    for store, st in spec["stores"].items():
        rnd = random.Random(11)
        c = stores.connect(store, d / "live", spec=spec)
        sizes, wals, written = {}, {}, 0
        for target in steps:
            while written < target:
                n = min(200, target - written)
                recs = [_shape(store, written + k, codes, now, rnd) for k in range(n)]
                if store == "actionstore":
                    for r in recs:
                        r.pop("weight", None)
                stores.put_many(c, store, recs, tok)
                if store == "rememberwhen":
                    c.execute("BEGIN IMMEDIATE")
                    c.executemany("INSERT INTO memory_state(record_id, class, w0, last_access_ts, access_count) VALUES (?,?,?,?,0)",
                                  [(r["id"], "working", r["weight"], now) for r in recs])
                    c.execute("COMMIT")
                written += n
            path = d / "live" / st["file"]
            wal = Path(str(path) + "-wal")
            wals[target] = wal.stat().st_size if wal.exists() else 0
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            sizes[target] = path.stat().st_size
        c.close()
        slope = (sizes[1000] - sizes[250]) / 750.0
        row = {"store": store, "empty_bytes": sizes[0], "bytes_at": sizes, "wal_bytes_before_checkpoint": wals, "bytes_per_record": round(slope, 1),
               "max_bytes": st["max_bytes"], "records_to_max_bytes": int((st["max_bytes"] - sizes[0]) / slope)}
        out.append(row)
    cap = stores_cap = json.load(open(Path(__file__).resolve().parent / "data" / "decay.json", encoding="utf-8"))["cap_entries"]
    rw = [r for r in out if r["store"] == "rememberwhen"][0]
    rw["projected_bytes_at_cap_entries"] = int(rw["empty_bytes"] + rw["bytes_per_record"] * cap)
    rw["cap_entries"] = cap
    act = [r for r in out if r["store"] == "actionstore"][0]
    print(json.dumps({"proof": "growth", "page_size": 4096, "wal_autocheckpoint_pages": spec["pragmas"]["wal_autocheckpoint_pages"], "rows": out}, indent=1))


# ---- #518: packet sizes ----
def cmd_sizes(a):
    d = _fresh(a.dir)
    _seed(d, a.records // 2)
    ros = rosterlib.Roster(rosterlib.load_roster(schema.data_dir() / "roster.jsonl"))
    disp = dispenser.Dispenser(d / "live", roster=ros)
    try:
        ctxs = {"one region": "tune the smoother filter", "two regions": "smoother quorum vote"}
        res = []
        for label, ctx in ctxs.items():
            for n in (5, 10, 20, 36, 70):
                big = disp.dispense(a.asker, context=ctx, budget=20000, max_items=n)
                heads = [l for l in big.text.splitlines() if l.startswith("[")]
                bodies = [l for l in big.text.splitlines() if l.startswith("    ")]
                res.append({"context": label, "top": n, "shown": len(big), "tokens": big.tokens, "bytes": len(big.text.encode("utf-8")),
                            "header_lines": len(heads), "body_lines": len(bodies), "avg_header_chars": round(sum(map(len, heads)) / max(1, len(heads)), 1),
                            "body_share_pct": round(100.0 * sum(map(len, bodies)) / max(1, len(big.text)), 1)})
        budgets = []
        for b in (200, 300, 400, 500, 600, 800):
            for ctx in ("tune the smoother filter",):
                p = disp.dispense(a.asker, context=ctx, budget=b)
                budgets.append({"budget": b, "shown": len(p), "tokens": p.tokens, "candidates": p.candidates, "bodies": sum(1 for i in p.items if i["body"])})
        print(json.dumps({"proof": "sizes", "asker": a.asker, "chars_per_token": disp.cfg["chars_per_token"], "top_bodies": disp.cfg["top_bodies"],
                          "body_max_chars": disp.cfg["body_max_chars"], "by_top_n": res, "by_budget": budgets}, indent=1))
    finally:
        disp.close()


def spot(disp, asker, region):
    """One packet for a NAMED region, reduced to its title and header lines (bodies and the footer left out), with a check that every
    header carries that region. Two independent readings of the same packet must agree: the region field printed in each header line,
    and the packet's own item list. -> dict; fit_ok is True only when there is at least one header and all of both readings fit."""
    codes, _ = stores.vocabulary()
    if region not in codes:
        raise ValueError("unknown region %r (known: %s)" % (region, ", ".join(sorted(codes))))
    pkt = disp.dispense(asker, regions=[region])
    lines = pkt.text.splitlines()
    heads = [ln for ln in lines if ln.startswith("[")]                           # a header line starts "[store] id | ..."; a body starts with spaces
    printed = [region in ln.split(" | ")[2].split("+") for ln in heads]
    listed = [region in i["regions"] for i in pkt.items]
    return {"title": lines[0], "headers": heads, "printed_fit": printed, "listed_fit": listed, "tokens": pkt.tokens, "budget": pkt.budget,
            "candidates": pkt.candidates, "fit_ok": bool(heads) and all(printed) and all(listed) and len(heads) == len(pkt.items)}


def cmd_spot(a):
    d = _fresh(a.dir)
    lib_dir = d / "live"
    spec = stores.load_spec()
    for name in spec["stores"]:
        stores.connect(name, lib_dir, spec=spec).close()
    _seed(d, n_each=a.records if a.records < 2000 else 200)
    ros = rosterlib.Roster(rosterlib.load_roster(schema.data_dir() / "roster.jsonl"))
    disp = dispenser.Dispenser(lib_dir, roster=ros)
    try:
        try:
            r = spot(disp, a.asker, a.region)
        except ValueError as e:
            print(e)
            return 2
    finally:
        disp.close()
    return print_spot(r, a.region)


def print_spot(r, region):
    """The report: the title and header lines, then one summary line. -> exit code 0 fit, 1 not."""
    print("note: a temp store seeded with synthetic records, not live data")
    print(r["title"])
    for h in r["headers"]:
        print(h)
    ok = sum(r["printed_fit"])
    print("region-fit: %d of %d headers carry %r (printed field) | packet item list agrees: %s | tokens %d/%d | candidates %d | %s" % (
        ok, len(r["headers"]), region, "yes" if all(r["listed_fit"]) else "NO", r["tokens"], r["budget"], r["candidates"],
        "FIT" if r["fit_ok"] else ("NO HEADERS" if not r["headers"] else "NOT FIT")))
    return 0 if r["fit_ok"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="swarmdb.proof")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("stores", cmd_stores), ("drill", cmd_drill), ("packet", cmd_packet), ("stalls", cmd_stalls), ("growth", cmd_growth), ("sizes", cmd_sizes), ("spot", cmd_spot)):
        p = sub.add_parser(name)
        p.add_argument("--dir", required=True)
        p.add_argument("--records", type=int, default=2000)
        p.add_argument("--seconds", type=float, default=60.0)
        p.add_argument("--asker", default="dispenser")
        p.add_argument("--region", default="smoother", help="spot: the region code to dispense for")
        p.set_defaults(fn=fn)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
