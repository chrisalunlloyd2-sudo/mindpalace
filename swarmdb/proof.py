"""Proof runs that print numbers (scratch folders only; nothing here touches a live store).

    python -m swarmdb.proof stores  --dir SCRATCH      # TODO 2: build the six stores, integrity/quick check, tables, schema version, sizes
    python -m swarmdb.proof drill   --dir SCRATCH      # TODO 7: seed, snapshot, restore drill, corrupt, quarantine, heal, rotate, with timings
    python -m swarmdb.proof packet  --dir SCRATCH      # TODO 5: dispenser packet numbers (counts, tokens, budget)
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
            for i in range(n_each):
                rg = rnd.sample(codes, 1 + (i % 3 == 0))
                stores.put(c, name, {"id": f"{name[:4]}-{i:04d}", "ts": now - rnd.randint(0, 20 * 86400), "regions": rg, "source": "seed",
                                     "weight": round(rnd.uniform(0.05, 1.0), 3), "kind": "note", "body": f"record {i} about {' '.join(rg)} " * 6}, tok)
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


def main(argv=None):
    ap = argparse.ArgumentParser(prog="swarmdb.proof")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("stores", cmd_stores), ("drill", cmd_drill), ("packet", cmd_packet)):
        p = sub.add_parser(name)
        p.add_argument("--dir", required=True)
        p.add_argument("--records", type=int, default=2000)
        p.add_argument("--asker", default="dispenser")
        p.set_defaults(fn=fn)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
