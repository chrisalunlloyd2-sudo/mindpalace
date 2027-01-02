#!/usr/bin/env python3
"""TODO 7: dbwarden v1. Integrity, dated snapshots, a restore drill that is proven, lock audit, checkpoints, rotation that moves
and never deletes, quarantine of a corrupt store, healing from the newest VERIFIED snapshot, and an action-log event for each step.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_dbwarden
"""
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import actionlog, dbwarden as W, dispenser as D, guard, registry as G, rememberwhen as RW, stores  # noqa: E402

T0 = 1798502400


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, s=60):
        self.t += s
        return self.t


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def flip(path, offset, n=64):
    """Invert n bytes in place. Unlike overwriting with a constant this can never be a no-op."""
    with open(path, "r+b") as fh:
        fh.seek(offset)
        buf = fh.read(n)
        fh.seek(offset)
        fh.write(bytes(b ^ 0xFF for b in buf))


class Base(unittest.TestCase):
    N = 40

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        root = Path(self._td.name)
        self.base, self.snaps, self.park, self.quar, self.scratch = (root / x for x in ("live", "snaps", "park", "quar", "scratch"))
        self.base.mkdir()
        lib.copy_stores(self.base)
        self.clock = Clock()
        self.sink = actionlog.ListSink()
        self.log = actionlog.ActionLog(self.sink, ["smoother"], self.clock)
        self.w = W.DBWarden(self.base, self.snaps, self.park, self.quar, self.log, self.clock)
        self.tok = stores.grant_write("dispenser")
        self.conn = stores.connect("gemstore", self.base)
        self.addCleanup(self.conn.close)
        self.fill(self.N)

    def fill(self, n, start=None):
        start = self.N if start is None else start
        base = stores.count(self.conn)
        stores.put_chunks(self.conn, "gemstore", [{"id": f"g{base + i}", "ts": T0 + base + i, "regions": ["smoother"], "source": "t", "weight": 0.5}
                                                  for i in range(n)], self.tok)         # synchronous=FULL: one commit per 200, not one per row

    def corrupt(self, path, offset=4096 * 2, n=2048):
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.close()
        with open(path, "r+b") as fh:
            fh.seek(offset)
            fh.write(b"\xde\xad\xbe\xef" * (n // 4))

    def kinds(self):
        return [r["kind"] for r in self.sink.records]


class Integrity(Base):
    def test_a_healthy_store_passes_both_checks(self):
        r = self.w.integrity("gemstore")
        self.assertEqual((True, "ok", "ok"), (r["ok"], r["integrity"], r["quick"]))

    def test_a_corrupt_store_fails_without_raising(self):
        self.corrupt(self.base / "gemstore.sqlite")
        self.assertFalse(self.w.integrity("gemstore")["ok"])

    def test_a_file_that_is_not_a_database_fails_without_raising(self):
        (self.base / "gemstore.sqlite").write_bytes(b"this is not a database" * 400)
        self.conn.close()
        r = self.w.integrity("gemstore")
        self.assertFalse(r["ok"])
        self.assertIn("DatabaseError", r["integrity"])

    def test_each_check_is_an_event(self):
        self.w.integrity("gemstore")
        self.assertEqual(["integrity"], self.kinds())
        self.assertEqual({"dbwarden"}, {r["source"] for r in self.sink.records})


class Snapshots(Base):
    def test_a_snapshot_is_dated_self_contained_and_described_by_a_manifest(self):
        m = self.w.snapshot("gemstore")
        p = Path(m["path"])
        self.assertRegex(p.name, r"^gemstore-20261229T000000Z\.sqlite$")
        self.assertTrue(p.exists())
        self.assertEqual([], list(p.parent.glob("*-wal")) + list(p.parent.glob("*-shm")), "one file, no WAL sidecars")
        self.assertEqual((self.N, 1, "ok", p.stat().st_size, sha(p)), (m["records"], m["user_version"], m["integrity"], m["bytes"], m["sha256"]))
        self.assertEqual(m, json.loads(Path(str(p) + ".json").read_text(encoding="utf-8")))
        self.assertEqual("20261229T000000Z", m["iso"])

    def test_two_snapshots_in_the_same_second_do_not_overwrite_each_other(self):
        a, b = self.w.snapshot("gemstore"), self.w.snapshot("gemstore")
        self.assertNotEqual(a["path"], b["path"])
        self.assertEqual(2, len(self.w.manifests("gemstore")))

    def test_manifests_come_newest_first(self):
        self.w.snapshot("gemstore")
        self.clock.tick(3600)
        self.fill(5)
        self.w.snapshot("gemstore")
        ms = self.w.manifests("gemstore")
        self.assertEqual([self.N + 5, self.N], [m["records"] for m in ms])

    def test_a_snapshot_is_a_point_in_time_copy_not_a_live_view(self):
        m = self.w.snapshot("gemstore")
        self.fill(10)
        c = sqlite3.connect(m["path"])
        try:
            self.assertEqual(self.N, c.execute("SELECT COUNT(*) FROM records").fetchone()[0])
        finally:
            c.close()

    def test_writers_keep_committing_while_a_snapshot_runs(self):
        self.fill(2000)
        errors, done = [], threading.Event()

        def snap():
            try:
                self.m = self.w.snapshot("gemstore", backup_pages=2, backup_sleep=0.01)
            except Exception as e:
                errors.append(e)
            done.set()
        th = threading.Thread(target=snap)
        th.start()
        waits, n = [], 0
        while not done.is_set() and n < 400:
            t = time.perf_counter()
            stores.put(self.conn, "gemstore", {"id": f"live{n}", "ts": T0 + 99999 + n, "regions": ["smoother"], "source": "t", "weight": 0.5}, self.tok)
            waits.append((time.perf_counter() - t) * 1000)
            n += 1
        th.join(60)
        self.assertEqual([], errors)
        self.assertGreater(n, 5, "the writer made progress during the snapshot")
        self.max_wait_ms = max(waits)
        self.assertLess(max(waits), 5000, f"a write waited {max(waits):.0f} ms behind the snapshot (the busy timeout is 5000)")
        self.assertTrue(self.w.verify_snapshot(self.m["path"])[0])

    def test_a_snapshot_of_a_corrupt_store_is_refused_and_kept_out_of_the_set(self):
        self.corrupt(self.base / "gemstore.sqlite")
        with self.assertRaises((RuntimeError, sqlite3.DatabaseError)):
            self.w.snapshot("gemstore")
        self.assertEqual([], self.w.manifests("gemstore"))


class Verify(Base):
    def setUp(self):
        super().setUp()
        self.m = self.w.snapshot("gemstore")
        self.p = Path(self.m["path"])

    def test_an_untouched_snapshot_verifies(self):
        self.assertEqual((True, []), self.w.verify_snapshot(self.p))

    def test_flipped_bytes_fail_the_hash(self):
        flip(self.p, 5000, 1)
        ok, why = self.w.verify_snapshot(self.p)
        self.assertFalse(ok)
        self.assertTrue(any("sha256" in w for w in why), why)

    def test_a_truncated_snapshot_fails(self):
        self.p.write_bytes(self.p.read_bytes()[:8192])
        self.assertFalse(self.w.verify_snapshot(self.p)[0])

    def test_a_missing_manifest_or_file_fails(self):
        Path(str(self.p) + ".json").unlink()
        self.assertEqual((False, ["manifest is missing"]), self.w.verify_snapshot(self.p))
        self.assertEqual((False, ["snapshot file is missing"]), self.w.verify_snapshot(self.p.with_name("nope.sqlite")))

    def test_a_manifest_that_disagrees_about_the_row_count_fails_even_with_a_matching_hash(self):
        mp = Path(str(self.p) + ".json")
        man = json.loads(mp.read_text(encoding="utf-8"))
        man["records"] += 1
        mp.write_text(json.dumps(man), encoding="utf-8")
        ok, why = self.w.verify_snapshot(self.p)
        self.assertFalse(ok)
        self.assertTrue(any("records" in w for w in why), why)


class RestoreDrill(Base):
    def test_the_drill_restores_to_scratch_and_every_check_passes(self):
        m = self.w.snapshot("gemstore")
        self.fill(7)
        res = self.w.restore_drill(m["path"], self.scratch)
        self.assertTrue(res["ok"], res)
        self.assertEqual({"copy_sha256", "integrity", "records", "schema_version", "wal_mode", "readable"}, set(res["checks"]))
        self.assertTrue(all(res["checks"].values()))
        self.assertEqual(self.N, res["restored_records"])
        self.assertGreaterEqual(res["duration_ms"], 0)
        c = stores.connect("gemstore", self.scratch, create=False)
        try:
            self.assertEqual(self.N, stores.count(c))
        finally:
            c.close()

    def test_the_drill_never_touches_the_live_store(self):
        m = self.w.snapshot("gemstore")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        before = sha(self.base / "gemstore.sqlite")
        self.w.restore_drill(m["path"], self.scratch)
        self.assertEqual(before, sha(self.base / "gemstore.sqlite"))
        self.assertEqual(self.N, stores.count(self.conn))

    def test_the_drill_counts_the_restored_copy_itself_and_does_not_trust_the_earlier_verify(self):
        m = self.w.snapshot("gemstore")
        with mock.patch.object(W.stores, "count", return_value=self.N + 1):      # the restored copy "has" one row more than its manifest
            res = self.w.restore_drill(m["path"], self.scratch)
        self.assertFalse(res["ok"], res)
        self.assertEqual(["records"], res["reasons"])
        self.assertFalse(res["checks"]["records"])
        self.assertTrue(res["checks"]["copy_sha256"] and res["checks"]["integrity"], "only the count disagreed")

    def test_a_corrupt_snapshot_fails_the_drill(self):
        m = self.w.snapshot("gemstore")
        flip(m["path"], 6000)
        res = self.w.restore_drill(m["path"], self.scratch)
        self.assertFalse(res["ok"])
        self.assertTrue(res["reasons"])

    def test_the_drill_is_logged_pass_or_fail(self):
        m = self.w.snapshot("gemstore")
        self.w.restore_drill(m["path"], self.scratch)
        ev = [r for r in self.sink.records if r["kind"] == "restore-drill"]
        self.assertEqual(1, len(ev))
        self.assertTrue(ev[0]["meta"]["ok"])
        self.assertIn("PASS", ev[0]["meta"]["detail"])


class LockAudit(Base):
    def test_a_healthy_set_has_no_findings(self):
        self.assertEqual([], self.w.lock_audit())

    def test_a_store_not_in_wal_mode_is_flagged_and_the_audit_does_not_repair_it(self):
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.close()
        c = sqlite3.connect(str(self.base / "gemstore.sqlite"))
        c.execute("PRAGMA journal_mode=DELETE")
        c.close()
        f = self.w.lock_audit()
        self.assertEqual([{"store": "gemstore", "problem": "journal_mode is delete, not wal"}], f)
        f2 = self.w.lock_audit()
        self.assertEqual(f, f2, "looking twice changes nothing: the audit reports, it does not fix")

    def test_an_oversized_wal_is_flagged(self):
        w = W.DBWarden(self.base, self.snaps, self.park, self.quar, self.log, self.clock, wal_warn_bytes=1)
        reader = stores.connect("gemstore", self.base)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM records").fetchone()            # a reader pins the WAL so it cannot be reset
        self.addCleanup(reader.close)
        self.fill(30)
        self.assertTrue(any("WAL is" in x["problem"] for x in w.lock_audit()))
        reader.execute("COMMIT")

    def test_a_held_write_slot_is_found(self):
        started, release = threading.Event(), threading.Event()

        def hold():
            c = stores.connect("gemstore", self.base)
            with guard.txn(c, "holder", "gemstore", 10 ** 6):
                started.set()
                release.wait(10)
            c.close()
        th = threading.Thread(target=hold)
        th.start()
        started.wait(5)
        found = self.w.lock_audit()
        release.set()
        th.join(5)
        self.assertTrue(any(x["store"] == "gemstore" and "write slot is held" in x["problem"] for x in found), found)

    def test_recent_slow_holders_are_named_from_the_action_store(self):
        ac = stores.connect("actionstore", self.base)
        sink = actionlog.StoreSink(ac)
        lg = actionlog.ActionLog(sink, ["smoother"], self.clock)
        lg.event({"who": "slowpoke", "store": "gemstore", "verb": "slow-holder", "hold_ms": 777.0})
        ac.close()
        found = self.w.lock_audit()
        self.assertTrue(any(x.get("holder") == "slowpoke" for x in found), found)
        self.clock.tick(7200)
        self.assertFalse(any(x.get("holder") == "slowpoke" for x in self.w.lock_audit()), "outside the window it is not reported")


class UnreadableStores(Base):
    """Spec: an unreadable store is DOWN, and down is reported, never raised."""

    def garbage(self, store):
        self.conn.close()
        for x in ("", "-wal", "-shm"):
            (self.base / f"{store}.sqlite{x}").unlink(missing_ok=True)
        (self.base / f"{store}.sqlite").write_bytes(b"this is not a database" * 400)

    def test_the_lock_audit_reports_it_as_a_finding_and_does_not_raise(self):
        self.garbage("nmctstore")
        f = self.w.lock_audit()
        self.assertEqual(["nmctstore"], [x["store"] for x in f])
        self.assertIn("cannot read", f[0]["problem"])

    def test_connect_leaves_no_handle_behind_on_an_unreadable_file(self):
        self.garbage("nmctstore")
        with self.assertRaises(sqlite3.DatabaseError):
            stores.connect("nmctstore", self.base, create=False)
        (self.base / "nmctstore.sqlite").unlink()                       # Windows refuses this while a handle is open
        self.assertFalse((self.base / "nmctstore.sqlite").exists())


class Checkpoints(Base):
    def test_passive_needs_no_window(self):
        r = self.w.checkpoint("gemstore")
        self.assertEqual(0, r["busy"])
        self.assertNotIn("maintenance-open", self.kinds())

    def test_truncate_runs_inside_an_announced_window_and_the_wal_is_emptied(self):
        r = self.w.checkpoint("gemstore", "TRUNCATE")
        self.assertEqual(0, r["busy"])
        self.assertEqual(["maintenance-open", "maintenance-close", "checkpoint"], [k for k in self.kinds() if k.startswith(("maint", "checkpoint"))])
        self.assertEqual(0, (self.base / "gemstore.sqlite-wal").stat().st_size)

    def test_truncate_without_going_through_the_window_is_refused(self):
        conn = stores.connect("gemstore", self.base)
        self.addCleanup(conn.close)
        with self.assertRaises(guard.MaintenanceRequired):
            self.w.windows.execute(conn, "gemstore", "PRAGMA wal_checkpoint(TRUNCATE)")


class Rotation(Base):
    def make(self, n):
        for _ in range(n):
            self.clock.tick(60)
            self.w.snapshot("gemstore")

    def files(self, root):
        return sorted(p.name for p in Path(root).rglob("*") if p.is_file())

    def test_older_snapshots_are_moved_to_the_park_folder_not_deleted(self):
        self.make(5)
        before = self.files(self.snaps) 
        moved = self.w.rotate_snapshots("gemstore", keep=2)
        self.assertEqual(3, len(moved))
        self.assertEqual(sorted(before), sorted(self.files(self.snaps) + self.files(self.park)), "every file is somewhere; none was deleted")
        self.assertEqual(4, len(self.files(self.snaps)), "2 snapshots + 2 manifests stay")
        self.assertEqual(6, len(self.files(self.park)), "3 snapshots + 3 manifests parked")

    def test_the_newest_ones_stay_and_still_verify(self):
        self.make(4)
        newest = [m["file"] for m in self.w.manifests("gemstore")[:2]]
        self.w.rotate_snapshots("gemstore", keep=2)
        self.assertEqual(newest, [m["file"] for m in self.w.manifests("gemstore")])
        self.assertTrue(all(self.w.verify_snapshot(m["path"])[0] for m in self.w.manifests("gemstore")))

    def test_parked_files_are_byte_identical(self):
        self.make(3)
        oldest = self.w.manifests("gemstore")[-1]
        digest = oldest["sha256"]
        self.w.rotate_snapshots("gemstore", keep=1)
        self.assertEqual(digest, sha(self.park / "gemstore" / oldest["file"]))

    def test_nothing_to_rotate_moves_nothing(self):
        self.make(2)
        self.assertEqual([], self.w.rotate_snapshots("gemstore", keep=3))
        self.assertFalse(self.park.exists())

    def test_a_name_clash_in_the_park_folder_does_not_overwrite(self):
        self.make(2)
        (self.park / "gemstore").mkdir(parents=True)
        oldest = self.w.manifests("gemstore")[-1]["file"]
        (self.park / "gemstore" / oldest).write_bytes(b"earlier parked file")
        self.w.rotate_snapshots("gemstore", keep=1)
        self.assertEqual(b"earlier parked file", (self.park / "gemstore" / oldest).read_bytes())
        self.assertEqual(3, len([p for p in (self.park / "gemstore").iterdir() if p.is_file()]))


class QuarantineAndHeal(Base):
    def test_quarantine_moves_the_store_files_and_keeps_every_byte(self):
        self.conn.close()                                             # on Windows an open file cannot be moved
        live = self.base / "gemstore.sqlite"
        (self.base / "gemstore.sqlite-wal").write_bytes(b"orphan wal left by a crash" * 50)       # a clean close removes the real one
        (self.base / "gemstore.sqlite-shm").write_bytes(b"orphan shm" * 20)
        digests = {n: sha(self.base / n) for n in ("gemstore.sqlite", "gemstore.sqlite-wal", "gemstore.sqlite-shm")}
        res = self.w.quarantine("gemstore")
        self.assertFalse(live.exists())
        self.assertEqual(sorted(digests), sorted(res["moved"]))
        for n, d in digests.items():
            self.assertEqual(d, sha(Path(res["dir"]) / n), n)
            self.assertFalse((self.base / n).exists(), n)

    @unittest.skipUnless(sys.platform == "win32", "only Windows refuses to move an open file")
    def test_a_store_held_open_is_not_half_moved_and_the_block_is_logged(self):
        self.fill(3)                                                  # the WAL exists and self.conn still holds the files
        digest = sha(self.base / "gemstore.sqlite")
        with self.assertRaises(W.QuarantineBlocked):
            self.w.quarantine("gemstore")
        self.assertEqual(digest, sha(self.base / "gemstore.sqlite"))
        self.assertTrue((self.base / "gemstore.sqlite-wal").exists())
        ev = [r for r in self.sink.records if r["kind"] == "quarantine"]
        self.assertEqual([False], [r["meta"]["ok"] for r in ev])
        self.assertEqual(3, stores.count(self.conn) - self.N)

    def test_heal_leaves_a_healthy_store_alone(self):
        self.w.snapshot("gemstore")
        rep = self.w.heal("gemstore")
        self.assertEqual(("none (healthy)", False), (rep["action"], rep["healed"]))
        self.assertFalse(self.quar.exists())

    def test_a_corrupt_store_is_quarantined_and_restored_from_the_newest_verified_snapshot(self):
        self.w.snapshot("gemstore")
        self.clock.tick(3600)
        self.fill(10)
        newest = self.w.snapshot("gemstore")
        self.fill(5)                                                  # written after the newest snapshot: will be lost
        self.corrupt(self.base / "gemstore.sqlite")
        rep = self.w.heal("gemstore")
        self.assertTrue(rep["healed"], rep)
        self.assertEqual(newest["file"], rep["restore"]["from"])
        self.assertEqual(self.N + 10, rep["restore"]["records"])
        c = stores.connect("gemstore", self.base, create=False)
        try:
            self.assertEqual((self.N + 10, ("ok", "ok")), (stores.count(c), stores.integrity(c)))
        finally:
            c.close()
        q = list(self.quar.iterdir())
        self.assertEqual(1, len(q))
        self.assertTrue((q[0] / "gemstore.sqlite").exists(), "the corrupt file is kept, not deleted")
        self.assertTrue(rep["duration_ms"] >= 0)

    def test_a_corrupt_newest_snapshot_is_skipped_and_the_previous_one_is_used(self):
        older = self.w.snapshot("gemstore")
        self.clock.tick(3600)
        self.fill(10)
        newest = self.w.snapshot("gemstore")
        flip(newest["path"], 6000)
        self.corrupt(self.base / "gemstore.sqlite")
        rep = self.w.heal("gemstore")
        self.assertTrue(rep["healed"])
        self.assertEqual(older["file"], rep["restore"]["from"])
        self.assertEqual([newest["file"]], [s["snapshot"] for s in rep["restore"]["skipped"]])

    def test_with_no_verified_snapshot_nothing_is_restored_and_nothing_is_lost(self):
        self.corrupt(self.base / "gemstore.sqlite")
        rep = self.w.heal("gemstore")
        self.assertFalse(rep["healed"])
        self.assertIn("NO verified snapshot", rep["action"])
        q = list(self.quar.iterdir())
        self.assertEqual(1, len(q))
        self.assertTrue((q[0] / "gemstore.sqlite").exists())
        self.assertFalse((self.base / "gemstore.sqlite").exists())

    def test_the_whole_story_is_in_the_action_log(self):
        self.w.snapshot("gemstore")
        self.corrupt(self.base / "gemstore.sqlite")
        self.w.heal("gemstore")
        ks = self.kinds()
        for k in ("snapshot", "integrity", "quarantine", "verify", "restore", "heal"):
            self.assertIn(k, ks)
        self.assertEqual({"dbwarden"}, {r["source"] for r in self.sink.records})

    def test_a_broken_log_sink_never_stops_the_work(self):
        def boom(rec):
            raise RuntimeError("sink down")
        w = W.DBWarden(self.base, self.snaps, self.park, self.quar, actionlog.ActionLog(boom, ["smoother"], self.clock), self.clock)
        m = w.snapshot("gemstore")
        self.assertTrue(w.verify_snapshot(m["path"])[0])


class NeverDeletes(unittest.TestCase):
    def test_the_module_contains_no_delete_calls(self):
        src = (Path(__file__).resolve().parents[1] / "swarmdb" / "dbwarden.py").read_text(encoding="utf-8")
        code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
        for bad in (r"os\.remove", r"os\.unlink", r"\.unlink\(", r"shutil\.rmtree", r"os\.rmdir", r"\bDROP\s+TABLE", r"\bDELETE\s+FROM", r"\bVACUUM\b"):
            self.assertIsNone(re.search(bad, code), bad)


PROBE = {"samples": 3, "slow_read_p95_ms": 4000.0, "slow_slot_ms": 4000.0, "down_ms": 5000.0}      # generous: a loaded disk must not look slow here


def reg(version=1):
    code = stores.infra_regions()[0]
    return [{"id": f"store:{n}", "ts": T0, "regions": [code], "source": "t", "store": n, "path": f"{n}.sqlite", "schema_version": version, "tailnet": None}
            for n in lib.NAMES]


class Chains(Base):
    """Spec: every action carries a correlation id. One public call is one chain; a nested call joins its caller's."""

    def test_every_event_has_a_chain(self):
        self.w.integrity("gemstore")
        self.w.size_audit()
        self.assertTrue(self.sink.records)
        self.assertTrue(all(r["corr"] for r in self.sink.records))

    def test_separate_calls_are_separate_chains(self):
        self.w.integrity("gemstore")
        self.w.integrity("giststore")
        a, b = (r["corr"] for r in self.sink.records)
        self.assertNotEqual(a, b)

    def test_heal_is_one_chain_from_the_first_check_to_the_last(self):
        m = self.w.snapshot("gemstore")
        self.corrupt(self.base / "gemstore.sqlite")
        start = len(self.sink.records)
        rep = self.w.heal("gemstore")
        self.assertTrue(rep["healed"])
        mine = self.sink.records[start:]
        self.assertEqual(1, len({r["corr"] for r in mine}), "integrity, quarantine, verify, restore, integrity and heal share one chain")
        self.assertTrue({"integrity", "quarantine", "restore", "heal", "verify"} <= {r["kind"] for r in mine}, {r["kind"] for r in mine})
        self.assertNotEqual(m["file"], "")

    def test_a_maintenance_window_is_announced_inside_the_chain_of_the_call_that_opened_it(self):
        start = len(self.sink.records)
        self.w.checkpoint("gemstore", "TRUNCATE")
        mine = self.sink.records[start:]
        self.assertGreaterEqual(len(mine), 2, "the window announcement and the checkpoint")
        self.assertEqual(1, len({r["corr"] for r in mine}))


class RotateStore(Base):
    """The action log is rotated at 96 MiB: snapshot first, then move the live files aside and start a fresh store. Nothing is deleted."""

    def count(self, path):
        c = sqlite3.connect(str(path))
        try:
            return c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        finally:
            c.close()

    def live(self):
        return self.base / "actionstore.sqlite"

    def put_actions(self, n=30):
        ac = stores.connect("actionstore", self.base)
        try:
            for i in range(n):
                stores.put(ac, "actionstore", {"id": f"act:rot-{i}", "ts": T0 + i, "regions": ["smoother"], "source": "agent-a", "kind": "deposit",
                                                "corr": f"act:rot-{i}", "body": "x" * 200}, self.tok)
        finally:
            ac.close()

    def test_the_threshold_leaves_at_least_a_quarter_of_the_cap_free(self):
        st = stores.load_spec()["stores"]["actionstore"]
        self.assertEqual(100663296, st["rotate_bytes"])
        self.assertLessEqual(st["rotate_bytes"], 0.75 * st["max_bytes"])
        self.assertEqual(96 * 1024 * 1024, st["rotate_bytes"])

    def test_only_the_action_log_has_a_rotation_threshold(self):
        self.assertEqual(["actionstore"], [n for n, st in stores.load_spec()["stores"].items() if "rotate_bytes" in st])
        out = self.w.rotate_store("gemstore")
        self.assertEqual((False, "this store has no rotate_bytes"), (out["rotated"], out["why"]))

    def test_below_the_threshold_nothing_moves(self):
        self.put_actions()
        out = self.w.rotate_store("actionstore")
        self.assertEqual((False, "below the threshold"), (out["rotated"], out["why"]))
        self.assertTrue(self.live().exists())
        self.assertFalse((self.park / "actionstore").exists())
        self.assertEqual([], self.w.manifests("actionstore"))

    def test_at_the_threshold_the_store_is_snapshotted_parked_whole_and_replaced_by_an_empty_one(self):
        self.put_actions(30)
        before = self.count(self.live())
        out = self.w.rotate_store("actionstore", threshold=1)
        self.assertTrue(out["rotated"], out)
        parked = Path(out["parked"])
        self.assertEqual(self.park / "actionstore", parked.parent)
        self.assertEqual(before, self.count(parked), "the parked file holds every record the live one did")
        self.assertEqual(0, self.count(self.live()), "a fresh store takes its place")
        self.assertEqual(1, len(self.w.manifests("actionstore")))
        self.assertEqual((True, []), self.w.verify_snapshot(self.w.snapshot_dir("actionstore") / out["snapshot"]))
        self.assertEqual(before, self.count(self.w.snapshot_dir("actionstore") / out["snapshot"]))

    def test_the_fresh_store_takes_writes_and_the_window_is_announced_around_the_move(self):
        self.put_actions(5)
        self.w.rotate_store("actionstore", threshold=1)
        self.put_actions(3)
        self.assertEqual(3, self.count(self.live()))
        ks = [k for k in self.kinds() if k.startswith(("maint", "rotate-store"))]
        self.assertEqual(["maintenance-open", "maintenance-close", "rotate-store"], ks)
        self.assertFalse(self.w.windows.is_open("actionstore"))

    def test_two_rotations_never_overwrite_each_other(self):
        self.put_actions(4)
        a = self.w.rotate_store("actionstore", threshold=1)
        self.put_actions(2)
        b = self.w.rotate_store("actionstore", threshold=1)
        self.assertNotEqual(a["parked"], b["parked"])
        self.assertEqual((4, 2), (self.count(a["parked"]), self.count(b["parked"])))

    def test_a_snapshot_that_does_not_verify_stops_the_rotation_before_anything_moves(self):
        self.put_actions(6)
        with mock.patch.object(self.w, "verify_snapshot", return_value=(False, ["sha256 differs"])):
            out = self.w.rotate_store("actionstore", threshold=1)
        self.assertEqual((False, "the snapshot did not verify"), (out["rotated"], out["why"]))
        self.assertEqual(6, self.count(self.live()))
        self.assertFalse((self.park / "actionstore").exists() and any((self.park / "actionstore").iterdir()))

    def test_a_move_that_fails_part_way_puts_everything_back(self):
        self.put_actions(7)
        calls = []
        real = W.shutil.move

        def flaky(src, dst):
            calls.append(src)
            if len(calls) == 1:
                real(src, dst)
                Path(str(self.live()) + "-wal").write_bytes(b"")         # a second file now exists to move
            elif len(calls) == 2:
                raise PermissionError("in use")
            else:
                real(src, dst)

        with mock.patch.object(W.shutil, "move", side_effect=flaky):
            out = self.w.rotate_store("actionstore", threshold=1)
        Path(str(self.live()) + "-wal").unlink(missing_ok=True)
        self.assertEqual(False, out["rotated"])
        self.assertIn("PermissionError", out["why"])
        self.assertEqual(7, self.count(self.live()), "the store is exactly where it was")
        self.assertEqual([], [p for p in (self.park / "actionstore").glob("*.sqlite")])

    def test_size_audit_flags_rotation_due_and_warns_before_the_cap(self):
        by = {r["store"]: r for r in self.w.size_audit()}
        self.assertEqual((100663296, False, "ok"), (by["actionstore"]["rotate_bytes"], by["actionstore"]["rotate_due"], by["actionstore"]["state"]))
        self.assertIsNone(by["gemstore"]["rotate_bytes"])
        self.w.spec["stores"]["actionstore"]["rotate_bytes"] = 1
        by = {r["store"]: r for r in self.w.size_audit()}
        self.assertEqual((True, "warn"), (by["actionstore"]["rotate_due"], by["actionstore"]["state"]))
        self.assertFalse(by["gemstore"]["rotate_due"])


class SizeCaps(Base):
    def capped(self, cap):
        spec = json.loads(json.dumps(stores.load_spec()))
        for st in spec["stores"].values():
            st["max_bytes"] = cap
        self.w.spec = spec

    def test_the_default_caps_leave_a_small_store_ok_and_cover_all_six(self):
        out = self.w.size_audit()
        self.assertEqual(sorted(lib.NAMES), sorted(r["store"] for r in out))
        self.assertTrue(all(r["state"] == "ok" and 0 < r["bytes"] < r["max_bytes"] for r in out))

    def test_warn_then_over_as_the_file_approaches_and_passes_the_cap(self):
        size = (self.base / "gemstore.sqlite").stat().st_size + sum((self.base / f"gemstore.sqlite{x}").stat().st_size for x in ("-wal", "-shm") if (self.base / f"gemstore.sqlite{x}").exists())
        self.capped(int(size / 0.9))                                 # 90 % of the cap: past the 80 % warning, short of the cap
        by = {r["store"]: r for r in self.w.size_audit()}
        self.assertEqual("warn", by["gemstore"]["state"])
        self.capped(size)                                            # exactly at the cap counts as over
        self.assertEqual("over", {r["store"]: r for r in self.w.size_audit()}["gemstore"]["state"])
        self.capped(size * 10)
        self.assertEqual("ok", {r["store"]: r for r in self.w.size_audit()}["gemstore"]["state"])

    def test_the_audit_counts_the_wal_and_deletes_nothing(self):
        before = sorted(p.name for p in self.base.iterdir())
        self.capped(1)
        out = self.w.size_audit()
        self.assertTrue(all(r["state"] == "over" for r in out))
        self.assertEqual(before, sorted(p.name for p in self.base.iterdir()), "nothing moved or deleted")
        wal = self.base / "gemstore.sqlite-wal"
        g = [r for r in out if r["store"] == "gemstore"][0]
        self.assertEqual(wal.stat().st_size if wal.exists() else 0, g["wal_bytes"])
        self.assertGreaterEqual(g["bytes"], (self.base / "gemstore.sqlite").stat().st_size + g["wal_bytes"])

    def test_each_store_is_an_event_and_only_ok_is_true(self):
        self.capped(1)
        self.w.size_audit()
        evs = [r for r in self.sink.records if r["kind"] == "size-audit"]
        self.assertEqual(6, len(evs))
        self.assertTrue(all(r["meta"]["ok"] is False and "over" in r["meta"]["detail"] for r in evs))


class SchemaVersions(Base):
    def test_healthy_stores_agree_with_the_code_and_the_registry(self):
        self.assertEqual([], self.w.schema_audit())
        self.assertEqual([], self.w.schema_audit(reg()))

    def test_a_store_on_another_version_is_a_finding(self):
        self.conn.close()
        c = sqlite3.connect(str(self.base / "giststore.sqlite"))
        c.execute("PRAGMA user_version=7")
        c.close()
        f = self.w.schema_audit()
        self.assertEqual(["giststore"], sorted({x["store"] for x in f}))
        self.assertTrue(any("user_version 7" in x["problem"] for x in f))

    def test_store_meta_and_user_version_must_agree(self):
        self.conn.close()
        c = sqlite3.connect(str(self.base / "nmctstore.sqlite"))
        c.execute("UPDATE store_meta SET value='9' WHERE key='schema_version'")
        c.commit()
        c.close()
        self.assertTrue(any("store_meta schema_version 9" in x["problem"] for x in self.w.schema_audit()))

    def test_a_registry_that_expects_another_version_is_a_finding_for_every_store(self):
        f = self.w.schema_audit(reg(version=2))
        self.assertEqual(sorted(lib.NAMES), sorted(x["store"] for x in f if "registry" in x["problem"]))

    def test_a_missing_or_unreadable_store_is_a_finding_not_an_exception(self):
        self.conn.close()
        (self.base / "scriptstore.sqlite").unlink()
        (self.base / "nmctstore.sqlite").write_bytes(b"not a database" * 300)
        for x in (".sqlite-wal", ".sqlite-shm"):
            (self.base / ("nmctstore" + x)).unlink(missing_ok=True)
        by = {x["store"]: x["problem"] for x in self.w.schema_audit()}
        self.assertIn("missing", by["scriptstore"])
        self.assertIn("cannot read", by["nmctstore"])

    def test_the_audit_is_one_event_per_call(self):
        self.w.schema_audit()
        self.assertEqual(1, len([r for r in self.sink.records if r["kind"] == "schema-audit"]))


class DrillAge(Base):
    """A restore drill that is not repeated is an assumption again: report the age of the last PASS per store."""

    def setUp(self):
        super().setUp()
        self.ac = stores.connect("actionstore", self.base)
        self.addCleanup(self.ac.close)
        self.real = W.DBWarden(self.base, self.snaps, self.park, self.quar, actionlog.ActionLog(actionlog.StoreSink(self.ac), ["smoother"], self.clock), self.clock)

    def drill(self, store):
        self.fill(1)
        m = self.real.snapshot(store) if store == "gemstore" else None
        if m is None:
            raise unittest.SkipTest("only the gemstore is filled here")
        return self.real.restore_drill(m["path"], self.scratch)

    def test_a_store_never_drilled_is_reported_never(self):
        by = {x["store"]: x for x in self.real.drill_audit()}
        self.assertEqual({"never"}, {x["state"] for x in by.values()})
        self.assertIsNone(by["gemstore"]["last_pass_ts"])

    def test_a_passing_drill_makes_that_store_ok_until_it_is_older_than_the_limit(self):
        self.assertTrue(self.drill("gemstore")["ok"])
        by = {x["store"]: x for x in self.real.drill_audit(max_age_s=3600)}
        self.assertEqual(("ok", 0), (by["gemstore"]["state"], by["gemstore"]["age_s"]))
        self.assertEqual("never", by["giststore"]["state"])
        self.clock.tick(3600)
        self.assertEqual("ok", {x["store"]: x for x in self.real.drill_audit(max_age_s=3600)}["gemstore"]["state"], "exactly at the limit is still ok")
        self.clock.tick(1)
        by = {x["store"]: x for x in self.real.drill_audit(max_age_s=3600)}
        self.assertEqual(("overdue", 3601), (by["gemstore"]["state"], by["gemstore"]["age_s"]))

    def test_a_failed_drill_does_not_count(self):
        m = self.real.snapshot("gemstore")
        with open(m["path"], "r+b") as fh:
            fh.seek(4096 * 2)
            fh.write(b"\x00" * 64)
        self.assertFalse(self.real.restore_drill(m["path"], self.scratch)["ok"])
        self.assertEqual("never", {x["store"]: x for x in self.real.drill_audit()}["gemstore"]["state"])

    def test_the_default_limit_comes_from_the_store_table_and_the_audit_is_one_event(self):
        self.assertEqual(129600, stores.load_spec()["restore_drill"]["max_age_s"])
        start = len(self.sink.records)
        self.w.drill_audit()
        self.assertEqual(["drill-audit"], [r["kind"] for r in self.sink.records[start:]])
        self.assertFalse(self.sink.records[-1]["meta"]["ok"])

    def test_a_missing_actionstore_reports_every_store_never_and_does_not_raise(self):
        self.ac.close()
        (self.base / "actionstore.sqlite").unlink()
        for x in ("-wal", "-shm"):
            (self.base / ("actionstore.sqlite" + x)).unlink(missing_ok=True)
        self.assertEqual({"never"}, {x["state"] for x in self.w.drill_audit()})


class NightlyDrill(Base):
    """Row 198: the restore drill runs every night and the age of the last passing drill is reported in hours."""

    def setUp(self):
        super().setUp()
        self.ac = stores.connect("actionstore", self.base)
        self.addCleanup(self.ac.close)
        self.pages = []
        self.real = W.DBWarden(self.base, self.snaps, self.park, self.quar, actionlog.ActionLog(actionlog.StoreSink(self.ac), ["smoother"], self.clock),
                               self.clock, pager=self.pages.append)

    def lose(self, store):
        for x in ("", "-wal", "-shm"):
            (self.base / (store + ".sqlite" + x)).unlink(missing_ok=True)

    def test_every_store_is_snapshotted_and_drilled_and_the_age_is_zero_hours_right_after(self):
        r = self.real.nightly_drill()
        self.assertEqual((True, [], [], []), (r["ok"], r["failed"], r["overdue"], r["never"]))
        self.assertEqual(sorted(stores.load_spec()["stores"]), sorted(d["store"] for d in r["drills"]))
        self.assertEqual({True}, {d["ok"] for d in r["drills"]})
        self.assertEqual({"ok"}, {a["state"] for a in r["audit"]})
        self.assertEqual({0.0}, {a["age_h"] for a in r["audit"]})
        self.assertEqual(0.0, r["oldest_age_h"])
        self.assertEqual([], self.pages)

    def test_a_missed_night_is_overdue_and_the_next_run_clears_it(self):
        self.real.nightly_drill()
        self.clock.tick(100 * 3600)
        self.assertEqual({"overdue"}, {a["state"] for a in self.real.drill_audit()})
        r = self.real.nightly_drill()
        self.assertEqual((True, 0.0), (r["ok"], r["oldest_age_h"]))
        self.assertEqual({"ok"}, {a["state"] for a in self.real.drill_audit()})

    def test_a_store_that_cannot_be_drilled_pages_and_the_age_of_its_last_pass_is_reported_in_hours(self):
        self.real.nightly_drill()
        self.lose("giststore")
        self.clock.tick(30 * 3600)
        r = self.real.nightly_drill()
        self.assertEqual((False, ["giststore"], [], []), (r["ok"], r["failed"], r["overdue"], r["never"]))
        self.assertEqual(30.0, r["oldest_age_h"])
        by = {a["store"]: a for a in r["audit"]}
        self.assertEqual((30.0, "ok", 0.0), (by["giststore"]["age_h"], by["giststore"]["state"], by["gemstore"]["age_h"]))
        self.assertEqual(["giststore"], [p["store"] for p in self.pages])
        self.assertIn("restore drill failed", self.pages[0]["reason"])

    def test_past_the_limit_the_same_store_is_overdue_and_pages_once_not_twice(self):
        self.real.nightly_drill()
        self.lose("giststore")
        self.clock.tick(40 * 3600)
        r = self.real.nightly_drill()
        self.assertEqual((["giststore"], ["giststore"], 40.0), (r["failed"], r["overdue"], r["oldest_age_h"]))
        self.assertEqual(1, len(self.pages))

    def test_a_run_that_leaves_every_store_overdue_is_not_ok_and_pages_each(self):
        r = self.real.nightly_drill(max_age_s=-1)                      # every drill passes, and every pass is already older than the limit
        self.assertEqual(([], 6, False), (r["failed"], len(r["overdue"]), r["ok"]))
        self.assertEqual(6, len(self.pages))
        self.assertTrue(all("overdue" in p["reason"] for p in self.pages))

    def test_a_run_whose_passes_cannot_be_read_back_is_not_ok(self):
        r = self.w.nightly_drill()                                      # this warden logs to a list, not to the action store the audit reads
        self.assertEqual(([], 6, None, False), (r["failed"], len(r["never"]), r["oldest_age_h"], r["ok"]))
        self.assertEqual(6, len([x for x in self.sink.records if x["kind"] == "page"]))

    def test_a_store_never_drilled_gives_no_age_and_is_named(self):
        self.lose("giststore")
        r = self.real.nightly_drill()
        self.assertEqual((False, ["giststore"], ["giststore"]), (r["ok"], r["failed"], r["never"]))
        self.assertIsNone(r["oldest_age_h"])
        self.assertEqual(["giststore"], [p["store"] for p in self.pages])

    def test_a_drill_that_fails_its_checks_pages_and_does_not_count_as_a_pass(self):
        orig = self.real.restore_drill
        self.real.restore_drill = lambda path, scratch: dict(orig(path, scratch), ok=False, reasons=["integrity"]) if "gemstore" in str(path) else orig(path, scratch)
        r = self.real.nightly_drill()
        self.assertEqual(["gemstore"], r["failed"])
        self.assertIn("integrity", [d for d in r["drills"] if d["store"] == "gemstore"][0]["reason"])

    def test_only_the_newest_snapshots_stay_and_older_ones_are_moved_not_deleted(self):
        for _ in range(5):
            self.real.nightly_drill(keep=3)
            self.clock.tick(3600)
        self.assertEqual(3, len(self.real.manifests("gemstore")))
        self.assertEqual(2 * 2, len(list((self.park / "gemstore").glob("*"))), "two parked snapshots with their manifests")
        self.assertEqual(40, stores.count(self.conn), "the live store was only read")

    def test_the_scratch_copies_are_not_left_behind(self):
        import unittest.mock as mock
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(tempfile, "tempdir", tmp):
                self.real.nightly_drill()
            self.assertEqual([], list(Path(tmp).iterdir()))

    def test_one_run_is_one_chain_and_logs_one_nightly_row(self):
        r = self.real.nightly_drill()
        rows = stores.query(self.ac, limit=500)
        mine = [x for x in rows if x["corr"] == r["corr"]]
        self.assertEqual(1, len([x for x in mine if x["kind"] == "nightly-drill"]))
        self.assertEqual(6, len([x for x in mine if x["kind"] == "restore-drill"]))
        self.assertEqual(6, len([x for x in mine if x["kind"] == "snapshot"]))
        self.assertIn("oldest_age_h=0.0", [x for x in mine if x["kind"] == "nightly-drill"][0]["meta"]["detail"])

    def test_the_runner_prints_one_line_and_exits_zero_when_every_store_passed(self):
        import io
        import contextlib
        from swarmdb import nightly as N
        self.ac.close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = N.main(["--base", str(self.base), "--snaps", str(self.snaps), "--park", str(self.park), "--quarantine", str(self.quar)])
        self.assertEqual(0, rc)
        self.assertRegex(out.getvalue().strip(), r"^drill-age oldest=0\.\d+h stores=6 failed=0 overdue=0 never=0 ok$")      # the real clock: a slow disk makes it a few hundredths of an hour

    def test_the_runner_exits_one_and_names_the_trouble_when_a_store_failed(self):
        import io
        import contextlib
        from swarmdb import nightly as N
        self.ac.close()
        self.lose("giststore")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = N.main(["--base", str(self.base), "--snaps", str(self.snaps), "--park", str(self.park), "--quarantine", str(self.quar), "--max-age-hours", "1"])
        self.assertEqual(1, rc)
        self.assertEqual("drill-age oldest=none stores=6 failed=1 overdue=0 never=1 NOT-OK", out.getvalue().strip())

    def test_the_hours_given_become_seconds_and_the_keep_count_goes_on(self):
        import unittest.mock as mock
        from swarmdb import nightly as N
        rep = {"ok": True, "oldest_age_h": 0.0, "drills": [], "failed": [], "overdue": [], "never": []}
        with mock.patch.object(N, "run", return_value=rep) as run:
            self.assertEqual(0, N.main(["--base", "b", "--snaps", "s", "--park", "p", "--quarantine", "q", "--keep", "2", "--max-age-hours", "1.5"]))
        self.assertEqual((2, 5400), (run.call_args.args[4], run.call_args.args[5]))

    def test_run_hands_the_keep_count_and_the_age_limit_to_the_warden(self):
        import unittest.mock as mock
        from swarmdb import nightly as N
        with mock.patch.object(N.dbwarden, "DBWarden") as warden:
            warden.return_value.nightly_drill.return_value = {"ok": True}
            N.run(self.base, self.snaps, self.park, self.quar, keep=2, max_age_s=100)
        warden.return_value.nightly_drill.assert_called_once_with(keep=2, max_age_s=100)

    def test_a_usage_error_is_exit_two(self):
        import contextlib
        import io
        from swarmdb import nightly as N
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(2, N.main(["--base", "x"]))


class PruneRememberwhen(Base):
    HOUR = 3600

    def setUp(self):
        super().setUp()
        self.rc = stores.connect("rememberwhen", self.base)
        self.addCleanup(self.rc.close)
        self.rw = RW.RememberWhen(self.rc, clock=self.clock)
        for i in range(3):
            self.rw.add({"id": f"e{i}", "ts": T0, "regions": ["smoother"], "source": "t", "weight": 0.8}, cls="ephemeral")
        for i in range(2):
            self.rw.add({"id": f"d{i}", "ts": T0, "regions": ["smoother"], "source": "t", "weight": 0.8}, cls="durable")

    def test_the_floor_prune_runs_under_dbwarden_and_removes_only_what_decayed(self):
        self.clock.tick(5 * self.HOUR)                 # ephemeral half-life 1 h: 0.8 * 0.5^5 = 0.025 < floor 0.05
        res = self.w.prune_rememberwhen()
        self.assertEqual((5, 3, 0, 2), (res["before"], res["pruned_below_floor"], res["evicted_for_cap"], res["after"]))
        self.assertEqual(["d0", "d1"], sorted(i for i, _ in self.rw.top(n=10)))

    def test_nothing_is_pruned_before_the_floor_and_the_events_say_so(self):
        self.clock.tick(2 * self.HOUR)                 # 0.8 * 0.25 = 0.2: still above the floor
        res = self.w.prune_rememberwhen()
        self.assertEqual((5, 0, 0, 5), (res["before"], res["pruned_below_floor"], res["evicted_for_cap"], res["after"]))

    def test_the_hard_cap_drops_the_lowest_weight_first(self):
        self.clock.tick(2 * self.HOUR)
        res = self.w.prune_rememberwhen(config=dict(RW.load_config(), cap_entries=3))
        self.assertEqual((5, 0, 2, 3), (res["before"], res["pruned_below_floor"], res["evicted_for_cap"], res["after"]))
        self.assertEqual(["d0", "d1"], [i for i in sorted(i for i, _ in self.rw.top(n=10)) if i.startswith("d")], "the durable ones stay")

    def test_the_removals_are_logged_by_name_under_one_chain(self):
        self.clock.tick(5 * self.HOUR)
        start = len(self.sink.records)
        self.w.prune_rememberwhen()
        mine = self.sink.records[start:]
        self.assertEqual(1, len({r["corr"] for r in mine}))
        self.assertEqual({"dbwarden", "rememberwhen"}, {r["source"] for r in mine})
        self.assertTrue(any(r["source"] == "rememberwhen" and r["kind"] == "prune" and r["meta"]["count"] == 3 for r in mine))


class VocabularyAudit(Base):
    def seeded(self):
        d = D.Dispenser(self.base, clock=self.clock)
        self.addCleanup(d.close)
        return d.seed_vocabulary()

    def test_an_unseeded_gemstore_is_missing_every_code(self):
        res = self.w.vocabulary_audit()
        self.assertFalse(res["ok"])
        self.assertEqual(sorted(schema_codes()), res["missing_in_gemstore"])

    def test_after_the_dispenser_seeds_it_the_file_and_the_gemstore_agree(self):
        self.assertEqual(schema_codes(), self.seeded())
        res = self.w.vocabulary_audit()
        self.assertEqual((True, [], []), (res["ok"], res["missing_in_gemstore"], res["extra_in_gemstore"]))

    def test_a_dropped_region_record_and_a_surplus_one_are_both_reported(self):
        self.seeded()
        self.conn.execute("DELETE FROM records WHERE id = ?", ("region:" + schema_codes()[0],))
        res = self.w.vocabulary_audit()
        self.assertEqual([schema_codes()[0]], res["missing_in_gemstore"])
        res = self.w.vocabulary_audit(codes=schema_codes()[2:])            # the file now names fewer codes than the store holds
        self.assertEqual(sorted(schema_codes()[1:2]), sorted(res["extra_in_gemstore"][:1]))
        self.assertFalse(res["ok"])

    def test_a_region_record_is_not_counted_as_a_gem_by_the_audit_of_other_kinds(self):
        self.seeded()
        self.fill(3)                                                        # ordinary gems must not look like vocabulary
        self.assertTrue(self.w.vocabulary_audit()["ok"])


def schema_codes():
    from swarmdb import schema
    return schema.load_vocabulary()[0]


class Patrol(Base):
    def setUp(self):
        super().setUp()
        self.pages = []

    def run_patrol(self, **kw):
        return self.w.patrol(probe_cfg=kw.pop("probe_cfg", PROBE), **kw)

    def test_a_healthy_set_does_not_page_and_reports_every_part_in_one_chain(self):
        self.w.pager = self.pages.append
        start = len(self.sink.records)
        rep = self.run_patrol()
        self.assertEqual(([], []), (rep["pages"], self.pages))
        self.assertEqual(sorted(lib.NAMES), sorted(r["store"] for r in rep["probe"]))
        self.assertEqual(sorted(lib.NAMES), sorted(rep["integrity"]))
        self.assertTrue({"size", "schema", "locks", "corr", "ms"} <= set(rep))
        self.assertEqual({rep["corr"]}, {r["corr"] for r in self.sink.records[start:]})
        self.assertNotIn("page", self.kinds())

    def test_a_corrupt_store_pages_by_name_with_the_chain_and_the_others_stay_quiet(self):
        self.w.pager = self.pages.append
        self.corrupt(self.base / "gemstore.sqlite")
        rep = self.run_patrol()
        self.assertEqual(["gemstore"], [p["store"] for p in rep["pages"]])
        self.assertFalse(rep["ok"])
        self.assertEqual(1, len(self.pages))
        self.assertEqual((rep["corr"], "gemstore"), (self.pages[0]["corr"], self.pages[0]["store"]))
        row = [r for r in self.sink.records if r["kind"] == "page"]
        self.assertEqual(1, len(row))
        self.assertEqual((False, "gemstore", rep["corr"]), (row[0]["meta"]["ok"], row[0]["meta"]["store"], row[0]["corr"]))

    def test_a_file_that_is_not_a_database_is_down_and_pages_without_raising(self):
        self.conn.close()
        for x in ("", "-wal", "-shm"):
            (self.base / f"giststore.sqlite{x}").unlink(missing_ok=True)
        (self.base / "giststore.sqlite").write_bytes(b"this is not a database" * 400)
        rep = self.run_patrol()
        self.assertEqual(["giststore"], [p["store"] for p in rep["pages"]])
        self.assertIn("down", rep["pages"][0]["reason"])
        down = [r for r in rep["probe"] if r["store"] == "giststore"][0]
        self.assertEqual("down", down["state"])

    def test_a_missing_store_is_down_and_pages(self):
        self.conn.close()
        (self.base / "scriptstore.sqlite").unlink()
        rep = self.run_patrol()
        self.assertEqual(["scriptstore"], [p["store"] for p in rep["pages"]])
        self.assertIn("missing", rep["pages"][0]["reason"])

    def test_a_pager_that_raises_cannot_break_the_patrol(self):
        def boom(_):
            raise RuntimeError("pager is down")
        self.w.pager = boom
        self.conn.close()
        (self.base / "scriptstore.sqlite").unlink()
        rep = self.run_patrol()
        self.assertEqual(1, len(rep["pages"]))
        self.assertIn("page-failed", self.kinds())
        self.assertIn("page", self.kinds())

    def test_slow_is_logged_as_slow_and_does_not_page(self):
        self.w.pager = self.pages.append
        rep = self.run_patrol(probe_cfg=dict(PROBE, slow_read_p95_ms=0.0))      # every read is "slow"
        self.assertEqual([], rep["pages"])
        self.assertEqual(sorted(lib.NAMES), sorted(s["store"] for s in rep["slow"]))
        self.assertEqual(6, self.kinds().count("slow-store"))
        self.assertEqual([], self.pages)
        self.assertFalse(rep["ok"])

    def test_a_schema_mismatch_makes_the_patrol_not_ok_but_does_not_page(self):
        rep = self.run_patrol(registry=reg(version=2))
        self.assertEqual([], rep["pages"])
        self.assertTrue(rep["schema"])
        self.assertFalse(rep["ok"])


if __name__ == "__main__":
    unittest.main()
