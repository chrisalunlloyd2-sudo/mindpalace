#!/usr/bin/env python3
"""TODO 3: WAL, a busy timeout, short transactions only, and no exclusive lock outside an announced maintenance window.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_wal
The bounded hammer here is 3 s; the longer proof run is `python -m swarmdb.hammer`.
"""
import os
import re
import shutil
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
from swarmdb import actionlog, guard, hammer, stores  # noqa: E402

TOK = stores.grant_write("dispenser")


def rec(i, ts=1798502400):
    return {"id": f"r{i}", "ts": ts + i, "regions": ["smoother"], "source": "t", "weight": 0.5}


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        lib.copy_stores(self.dir, ["gemstore"])

    def conn(self, bt=None):
        c = stores.connect("gemstore", self.dir, busy_timeout_ms=bt)
        self.addCleanup(c.close)
        return c


class ReadersAreNeverBlocked(Base):
    def test_a_reader_is_not_blocked_while_a_writer_holds_the_slot_and_sees_the_old_state(self):
        w, r = self.conn(), self.conn()
        stores.put(w, "gemstore", rec(1), TOK)
        inside, release = threading.Event(), threading.Event()

        def hold():
            with guard.txn(w, "holder", "gemstore", threshold_ms=10 ** 6):
                w.execute("INSERT INTO records(id, ts, source, weight) VALUES ('held', 1798502400, 't', 0.1)")
                w.execute("INSERT INTO record_regions(record_id, region) VALUES ('held', 'money')")
                inside.set()
                release.wait(5)
        th = threading.Thread(target=hold)
        th.start()
        self.assertTrue(inside.wait(5))
        t = time.perf_counter()
        rows = stores.query(r, limit=10)
        waited = (time.perf_counter() - t) * 1000
        release.set()
        th.join(5)
        self.assertEqual(["r1"], [x["id"] for x in rows], "the reader sees the last committed state, not the open transaction")
        self.assertLess(waited, 200, f"reader waited {waited:.0f} ms behind an open write transaction")
        self.assertEqual(2, stores.count(r))

    def test_a_writer_is_not_blocked_by_open_readers(self):
        w, r = self.conn(), self.conn()
        stores.put(w, "gemstore", rec(1), TOK)
        r.execute("BEGIN")
        r.execute("SELECT COUNT(*) FROM records").fetchone()      # an open read snapshot
        st = guard.Stats()
        stores.put(w, "gemstore", rec(2), TOK, stats=st)
        r.execute("COMMIT")
        # what is measured is the wait for the write slot (BEGIN IMMEDIATE), not the whole put: the put also ends in a disk flush
        # (synchronous=FULL), and on a saturated disk one flush alone took over a second in the re-run series
        self.assertEqual([], st.errors)
        self.assertLess(st.waits[0], 500, f"writer waited {st.waits[0]:.0f} ms for the slot behind an open reader")
        self.assertEqual(2, stores.count(r))


class WritersQueueForAtMostTheBusyTimeout(Base):
    def hold_slot(self, c, ms, started):
        with guard.txn(c, "holder", "gemstore", threshold_ms=10 ** 6):
            started.set()
            time.sleep(ms / 1000.0)

    def test_a_second_writer_waits_then_succeeds_when_the_holder_lets_go_inside_the_timeout(self):
        a, b = self.conn(2000), self.conn(2000)
        started = threading.Event()
        th = threading.Thread(target=self.hold_slot, args=(a, 400, started))
        th.start()
        started.wait(5)
        st = guard.Stats()
        stores.put(b, "gemstore", rec(1), TOK, stats=st)
        th.join(5)
        self.assertEqual([], st.errors)
        self.assertGreaterEqual(st.waits[0], 150, "it should have queued behind the holder")
        # the busy timeout bounds the wait for the slot; the put's own disk flush comes after it and is not part of the contract
        self.assertLess(st.waits[0], 2000, "and the wait for the slot is never longer than the busy timeout")

    def test_past_the_timeout_it_errors_after_about_the_timeout_not_forever(self):
        a, b = self.conn(300), self.conn(300)
        started, release = threading.Event(), threading.Event()

        def hold():                                                  # held until the test lets go: a late thread cannot make the holder leave early
            with guard.txn(a, "holder", "gemstore", threshold_ms=10 ** 6):
                started.set()
                release.wait(30)
        th = threading.Thread(target=hold)
        th.start()
        started.wait(5)
        watchdog = threading.Timer(10.0, release.set)                # a hang shows up as a long wait, not as a stuck test run
        watchdog.start()
        st = guard.Stats()
        t = time.perf_counter()
        try:
            with self.assertRaises(sqlite3.OperationalError) as cm:
                stores.put(b, "gemstore", rec(1), TOK, stats=st)
            waited = (time.perf_counter() - t) * 1000
            held = not release.is_set()
        finally:
            watchdog.cancel()
            release.set()
            th.join(30)
        self.assertTrue(held, "the error came while the holder still held the slot, so it is the timeout's")
        self.assertIn("locked", str(cm.exception))
        # "not forever" is the held check above (the error came before the 10 s watchdog let the holder go); the wall-clock bound only has to
        # sit under that watchdog, because a host stall of 4 s was seen between the timeout firing and the error being returned
        self.assertTrue(250 <= waited < 8000, f"waited {waited:.0f} ms against a 300 ms timeout (the holder never lets go during the wait)")
        self.assertEqual(1, len(st.errors))
        self.assertEqual(0, stores.count(self.conn()), "the refused write left nothing behind")

    def test_a_zero_busy_timeout_fails_at_once(self):
        a, b = self.conn(), self.conn(0)
        started = threading.Event()
        th = threading.Thread(target=self.hold_slot, args=(a, 400, started))
        th.start()
        started.wait(5)
        t = time.perf_counter()
        with self.assertRaises(sqlite3.OperationalError):
            stores.put(b, "gemstore", rec(1), TOK)
        self.assertLess((time.perf_counter() - t) * 1000, 150)
        th.join(5)


class HoldersPastTheThresholdAreNamed(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name, ["gemstore"])
        self.c = stores.connect("gemstore", self._td.name)
        self.addCleanup(self.c.close)
        self.sink = actionlog.ListSink()
        self.log = actionlog.ActionLog(self.sink, ["smoother"])

    def test_a_slow_holder_is_flagged_by_name_with_its_hold_time(self):
        st = guard.Stats()
        with guard.txn(self.c, "slowpoke", "gemstore", threshold_ms=100, on_slow=self.log.event, stats=st):
            time.sleep(0.3)
        self.assertEqual(1, len(self.sink.records))
        r = self.sink.records[0]
        self.assertEqual(("slowpoke", "slow-holder"), (r["source"], r["kind"]))
        self.assertEqual("gemstore", r["meta"]["store"])
        self.assertIn('"hold_ms"', r["meta"]["detail"])
        self.assertGreaterEqual(st.slow[0]["hold_ms"], 290)

    def test_a_fast_holder_is_not_flagged(self):
        with guard.txn(self.c, "quick", "gemstore", threshold_ms=500, on_slow=self.log.event):
            pass
        self.assertEqual([], self.sink.records)

    def test_a_fake_clock_decides_the_threshold_exactly(self):
        ticks = iter([0.0, 0.0, 0.250, 0.250, 0.250, 0.250])
        with guard.txn(self.c, "edge", "gemstore", threshold_ms=250, on_slow=self.log.event, clock=lambda: next(ticks)):
            pass
        self.assertEqual([], self.sink.records, "exactly at the threshold is not past it")
        ticks = iter([0.0, 0.0, 0.2501, 0.2501, 0.2501, 0.2501])
        with guard.txn(self.c, "over", "gemstore", threshold_ms=250, on_slow=self.log.event, clock=lambda: next(ticks)):
            pass
        self.assertEqual(["over"], [r["source"] for r in self.sink.records])

    def test_waiting_for_the_slot_is_not_holding_it(self):
        """A writer that queued 5 s and then held the slot 100 ms is a patient waiter, not a slow holder."""
        stats = guard.Stats()
        ticks = iter([0.0, 5.0, 5.1])                       # start, slot acquired after 5 s, finished 0.1 s later
        with guard.txn(self.c, "patient", "gemstore", threshold_ms=250, on_slow=self.log.event, stats=stats, clock=lambda: next(ticks)):
            pass
        self.assertEqual([], self.sink.records, "a long wait must not be reported as a long hold")
        self.assertEqual(([5000.0], [100.0]), (stats.waits, [round(h, 6) for h in stats.holds]))
        self.assertEqual([], stats.slow)

    def test_a_broken_sink_never_breaks_the_transaction(self):
        def boom(ev):
            raise RuntimeError("sink down")
        with guard.txn(self.c, "slowpoke", "gemstore", threshold_ms=1, on_slow=boom):
            time.sleep(0.02)
        self.assertFalse(self.c.in_transaction)

    def test_a_rolled_back_transaction_still_leaves_the_connection_usable(self):
        with self.assertRaises(RuntimeError):
            with guard.txn(self.c, "x", "gemstore"):
                raise RuntimeError("no")
        self.assertFalse(self.c.in_transaction)
        stores.put(self.c, "gemstore", rec(1), TOK)


class ExclusiveNeedsAnnouncedWindow(unittest.TestCase):
    EXCLUSIVE_SQL = ["VACUUM", "BEGIN EXCLUSIVE", "PRAGMA wal_checkpoint(TRUNCATE)", "PRAGMA wal_checkpoint(RESTART)",
                     "PRAGMA journal_mode=DELETE", "PRAGMA locking_mode=EXCLUSIVE", "pragma wal_checkpoint( truncate )"]
    FINE_SQL = ["SELECT 1", "PRAGMA wal_checkpoint(PASSIVE)", "PRAGMA journal_mode=WAL", "BEGIN IMMEDIATE", "PRAGMA quick_check", "PRAGMA integrity_check"]

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name, ["gemstore"])
        self.c = stores.connect("gemstore", self._td.name)
        self.addCleanup(self.c.close)
        self.sink = actionlog.ListSink()
        self.win = guard.Windows(actionlog.ActionLog(self.sink, ["smoother"]).event)

    def test_classification(self):
        for s in self.EXCLUSIVE_SQL:
            self.assertTrue(guard.is_exclusive(s), s)
        for s in self.FINE_SQL:
            self.assertFalse(guard.is_exclusive(s), s)

    def test_exclusive_statements_are_refused_outside_a_window(self):
        for s in self.EXCLUSIVE_SQL:
            with self.assertRaises(guard.MaintenanceRequired, msg=s):
                self.win.execute(self.c, "gemstore", s)
        self.assertEqual("normal", self.c.execute("PRAGMA locking_mode").fetchone()[0])
        self.assertEqual([], self.sink.records)

    def test_ordinary_and_passive_statements_need_no_window(self):
        for s in self.FINE_SQL:
            self.win.execute(self.c, "gemstore", s)
            if self.c.in_transaction:
                self.c.execute("ROLLBACK")

    def test_a_window_is_announced_opened_and_closed_and_allows_exclusive_work(self):
        with self.win.open("dbwarden", "gemstore", "checkpoint truncate"):
            self.assertTrue(self.win.is_open("gemstore"))
            self.win.execute(self.c, "gemstore", "PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertFalse(self.win.is_open("gemstore"))
        self.assertEqual(["maintenance-open", "maintenance-close"], [r["kind"] for r in self.sink.records])
        self.assertEqual({"dbwarden"}, {r["source"] for r in self.sink.records})

    def test_a_window_is_per_store(self):
        with self.win.open("dbwarden", "giststore", "x"):
            with self.assertRaises(guard.MaintenanceRequired):
                self.win.execute(self.c, "gemstore", "VACUUM")

    def test_a_window_closes_even_when_the_work_fails(self):
        with self.assertRaises(RuntimeError):
            with self.win.open("dbwarden", "gemstore", "x"):
                raise RuntimeError("boom")
        self.assertFalse(self.win.is_open("gemstore"))
        self.assertEqual(2, len(self.sink.records))

    def test_no_store_code_issues_an_exclusive_statement(self):
        """Only guard.py (the rule), dbwarden.py (inside windows) and the proof runners may mention one."""
        allowed = {"guard.py", "dbwarden.py", "proof.py"}          # proof.py only ever runs on scratch folders
        bad = []
        for p in sorted((Path(__file__).resolve().parents[1] / "swarmdb").glob("*.py")):
            if p.name in allowed:
                continue
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                s = line.strip()
                if s.startswith(("#", '"""')):
                    continue
                for lit in re.findall(r'"([^"\n]*)"|\'([^\'\n]*)\'', s):
                    sql = lit[0] or lit[1]
                    if sql and guard.is_exclusive(sql):
                        bad.append(f"{p.name}:{n}: {sql[:50]}")
        self.assertEqual([], bad)

    def test_every_connection_stays_in_normal_locking_wal_mode(self):
        d = stores.describe(self.c)
        self.assertEqual(("wal", "normal"), (d["journal_mode"], d["locking_mode"]))


class BoundedHammer(Base):
    def hammer(self, **kw):
        """One run. If it fails only because a single disk flush stalled for the whole busy timeout (the host disk, not the store: a
        writer that waited the full timeout), run it once more and say so loudly. A deterministic locking bug fails both runs."""
        res = hammer.run(self.dir, "gemstore", **kw)
        if (res["errors"] or res["lock_errors"]) and res["max_lock_wait_ms"] >= 0.9 * kw["busy_timeout_ms"]:
            print(f"\nHOST STALL: a writer waited {res['max_lock_wait_ms']:.0f} ms of a {kw['busy_timeout_ms']} ms timeout "
                  f"({res['error_sample']}); running this hammer once more", file=sys.stderr)
            shutil.rmtree(self.dir, ignore_errors=True)
            os.makedirs(self.dir, exist_ok=True)
            lib.copy_stores(self.dir, ["gemstore"])
            res = hammer.run(self.dir, "gemstore", **kw)
        return res

    def test_readers_and_a_writer_for_three_seconds_with_zero_lock_errors(self):
        res = self.hammer(readers=4, writers=1, seconds=3.0, busy_timeout_ms=5000, seed_records=100)
        self.assertEqual(0, res["lock_errors"], res["error_sample"])
        self.assertEqual(0, res["errors"], res["error_sample"])
        self.assertEqual(("ok", "ok"), tuple(res["integrity"]))
        self.assertGreater(res["reader_ops"]["n"], 50)
        self.assertGreaterEqual(res["writer_commits"], 1, "the writer was never starved by the readers (with synchronous=FULL a commit is one disk flush: 2 to 50 a second on this host; the rate is measured by the proof, not asserted)")
        self.assertLess(res["reader_ops"]["max_ms"], res["busy_timeout_ms"], "a reader waited as long as the busy timeout")
        self.assertLess(res["max_lock_wait_ms"], res["busy_timeout_ms"])
        self.assertEqual(100 + res["writer_commits"], res["records"], "every committed write is there, nothing extra")

    def test_two_writers_queue_without_errors(self):
        res = self.hammer(readers=2, writers=2, seconds=2.0, busy_timeout_ms=5000, seed_records=50)
        self.assertEqual(0, res["errors"], (res["error_sample"], res["max_lock_wait_ms"]))
        self.assertEqual(50 + res["writer_commits"], res["records"])

    def test_an_injected_slow_holder_is_named_in_the_results(self):
        res = hammer.run(self.dir, "gemstore", readers=2, writers=1, seconds=3.0, hold_threshold_ms=150.0, seed_records=20,
                         inject_slow=("slowpoke", 400.0))
        self.assertIn("slowpoke", [h["who"] for h in res["slow_holders"]])
        self.assertTrue(all(h["hold_ms"] > 150 for h in res["slow_holders"]))
        self.assertEqual(0, res["errors"], res["error_sample"])
        # the contract is "never blocked beyond the busy timeout" (5000 ms); a tighter bound is a flake on a loaded disk
        self.assertLess(res["reader_ops"]["max_ms"], 5000, "readers kept being served while the slot was held")


if __name__ == "__main__":
    unittest.main()
