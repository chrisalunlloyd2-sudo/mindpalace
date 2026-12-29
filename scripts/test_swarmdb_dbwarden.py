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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import actionlog, dbwarden as W, guard, stores  # noqa: E402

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
        for i in range(n):
            stores.put(self.conn, "gemstore", {"id": f"g{base + i}", "ts": T0 + base + i, "regions": ["smoother"], "source": "t", "weight": 0.5}, self.tok)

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


if __name__ == "__main__":
    unittest.main()
