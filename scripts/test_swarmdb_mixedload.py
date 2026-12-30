#!/usr/bin/env python3
"""WAL never fully locked, through the real dispenser: dispenses, deposits and independent readers all at once, with group commit on.

The earlier hammer used bare store writers, and the group-commit benchmark used dispenses alone. This runs the whole door the agents use:
4 threads dispensing, 3 threads depositing (each deposit's log row rides its own commit, then drains through the same writer lock as the
group commits), and 3 readers on their OWN connections (as another process would hold them) querying three stores the whole time.

The claims are counts, not timings: no thread raised, no lock error, every dispense and every deposit is in the action log exactly once and
every deposit in its store, the action log is intact and every connection is FULL, and no reader waited past the busy timeout. Timings are
printed (module teardown) but never asserted tight: on a saturated disk a flush alone takes hundreds of milliseconds, which is what made
the earlier timing bounds flake.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_mixedload -v
"""
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import dispenser as D, roster as R, stores  # noqa: E402

DISPENSE_THREADS, DISPENSES_EACH = 4, 12
DEPOSIT_THREADS, DEPOSITS_EACH = 3, 8
BATCHES, BATCH_SIZE = 3, 5                      # one more thread depositing whole batches (deposit_many): one transaction, one log row each
READER_THREADS = 3
SEEDS = 10
NUMBERS = {}


def ent(name, read, dep, regions):
    return {"id": "agent:" + name, "ts": 1798502400, "regions": regions, "source": "t", "name": name, "role": "x", "lane": "Act",
            "stores_read": read, "stores_deposit": dep, "status": "active"}


ROSTER = R.Roster([ent("agent-a", ["gemstore", "giststore"], [], ["smoother", "hive"]),
                   ent("agent-b", ["giststore"], ["giststore"], ["money", "hive", "smoother"])])


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * (len(xs) - 1)))], 1) if xs else None


class MixedLoad(unittest.TestCase):
    """One run, many claims: the load is applied once in setUpClass and each test reads one fact out of it."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.base = cls._td.name
        lib.copy_stores(cls.base)
        cls.d = D.Dispenser(cls.base, roster=ROSTER, config=D.load_config())
        cls.spec = cls.d.spec
        for i in range(SEEDS):
            cls.d.deposit("agent-b", "giststore", {"id": "seed%02d" % i, "regions": ["smoother"], "weight": 0.5, "body": "seed %d" % i})
        cls.d.flush_log()
        cls.errors, cls.lock_errors = [], []
        cls.dispense_ms, cls.deposit_ms, cls.read_ms, cls.batch_ms = [], [], [], []
        cls.reads = 0
        cls.reader_syncs = []
        stop = threading.Event()
        mu = threading.Lock()

        def note(e, where):
            with mu:
                (cls.lock_errors if "locked" in str(e).lower() else cls.errors).append("%s: %s %s" % (where, type(e).__name__, str(e)[:80]))

        def dispenser(k):
            for _ in range(DISPENSES_EACH):
                t = time.perf_counter()
                try:
                    cls.d.dispense("agent-a", regions=["smoother"])
                except Exception as e:
                    note(e, "dispense")
                    continue
                with mu:
                    cls.dispense_ms.append((time.perf_counter() - t) * 1000)

        def depositor(k):
            for i in range(DEPOSITS_EACH):
                t = time.perf_counter()
                try:
                    cls.d.deposit("agent-b", "giststore", {"id": "w%d-%02d" % (k, i), "regions": ["smoother"], "weight": 0.5, "body": "b %d %d" % (k, i)})
                except Exception as e:
                    note(e, "deposit")
                    continue
                with mu:
                    cls.deposit_ms.append((time.perf_counter() - t) * 1000)

        def batcher():
            for b in range(BATCHES):
                t = time.perf_counter()
                try:
                    cls.d.deposit_many("agent-b", "giststore", [{"id": "b%d-%d" % (b, i), "regions": ["smoother"], "weight": 0.5, "body": "batch"}
                                                                for i in range(BATCH_SIZE)])
                except Exception as e:
                    note(e, "deposit_many")
                    continue
                with mu:
                    cls.batch_ms.append((time.perf_counter() - t) * 1000)

        def reader(k):
            conns = {s: stores.connect(s, cls.base, spec=cls.spec) for s in ("giststore", "gemstore", "actionstore")}
            with mu:
                cls.reader_syncs += [c.execute("PRAGMA synchronous").fetchone()[0] for c in conns.values()]
            try:
                while not stop.is_set():
                    for s, c in conns.items():
                        t = time.perf_counter()
                        try:
                            stores.query(c, limit=20) if s != "giststore" else stores.query(c, regions=["smoother"], limit=20)
                        except Exception as e:
                            note(e, "read " + s)
                            continue
                        with mu:
                            cls.read_ms.append((time.perf_counter() - t) * 1000)
                            cls.reads += 1
            finally:
                for c in conns.values():
                    c.close()

        ws = [threading.Thread(target=dispenser, args=(k,)) for k in range(DISPENSE_THREADS)] + \
             [threading.Thread(target=depositor, args=(k,)) for k in range(DEPOSIT_THREADS)] + [threading.Thread(target=batcher)]
        rs = [threading.Thread(target=reader, args=(k,)) for k in range(READER_THREADS)]
        t0 = time.perf_counter()
        for t in rs + ws:
            t.start()
        for t in ws:
            t.join()
        cls.write_wall = time.perf_counter() - t0
        stop.set()
        for t in rs:
            t.join()
        cls.group = cls.d.group
        cls.group_counts = (cls.group.commits, cls.group.rows, cls.group.fallbacks, cls.group.biggest) if cls.group else None
        cls.synchronous = [cls.d._conn(s).execute("PRAGMA synchronous").fetchone()[0] for s in ("giststore", "gemstore", "actionstore")]
        cls.d.close()                                         # drains the outbox: everything below is read back from disk by NEW connections
        cls.fresh = {s: stores.connect(s, cls.base, spec=cls.spec) for s in ("giststore", "gemstore", "actionstore")}
        rows = stores.query(cls.fresh["actionstore"], limit=100000, order="ts")
        cls.kinds = {}
        for r in rows:
            cls.kinds[r["kind"]] = cls.kinds.get(r["kind"], 0) + 1
        cls.corrs = [r.get("corr") for r in rows if r["kind"] in ("dispense", "deposit")]
        cls.deposited = {r["id"] for r in stores.query(cls.fresh["giststore"], limit=100000)}
        cls.integrity = {s: c.execute("PRAGMA integrity_check").fetchone()[0] for s, c in cls.fresh.items()}
        NUMBERS.update({
            "threads": {"dispense": DISPENSE_THREADS, "deposit": DEPOSIT_THREADS, "reader": READER_THREADS},
            "calls": {"dispense": len(cls.dispense_ms), "deposit": len(cls.deposit_ms), "batch": len(cls.batch_ms), "reads": cls.reads},
            "write_wall_s": round(cls.write_wall, 2),
            "errors": len(cls.errors), "lock_errors": len(cls.lock_errors),
            "dispense_ms": {"p50": pct(cls.dispense_ms, .5), "p95": pct(cls.dispense_ms, .95), "max": pct(cls.dispense_ms, 1.0)},
            "deposit_ms": {"p50": pct(cls.deposit_ms, .5), "p95": pct(cls.deposit_ms, .95), "max": pct(cls.deposit_ms, 1.0)},
            "batch_ms": {"p50": pct(cls.batch_ms, .5), "p95": pct(cls.batch_ms, .95), "max": pct(cls.batch_ms, 1.0)},
            "read_ms": {"p50": pct(cls.read_ms, .5), "p95": pct(cls.read_ms, .95), "max": pct(cls.read_ms, 1.0)},
            "group_commit": {"commits": cls.group_counts[0], "rows": cls.group_counts[1], "fallbacks": cls.group_counts[2], "biggest_batch": cls.group_counts[3]} if cls.group_counts else None,
            "log_rows": cls.kinds, "synchronous": sorted(set(cls.synchronous + cls.reader_syncs)), "integrity": cls.integrity})

    @classmethod
    def tearDownClass(cls):
        for c in cls.fresh.values():
            c.close()
        cls._td.cleanup()

    # ---- the claims ----
    def test_no_thread_raised_and_not_one_call_met_a_lock_error(self):
        self.assertEqual([], self.lock_errors)
        self.assertEqual([], self.errors)

    def test_every_call_completed(self):
        self.assertEqual(DISPENSE_THREADS * DISPENSES_EACH, len(self.dispense_ms))
        self.assertEqual(DEPOSIT_THREADS * DEPOSITS_EACH, len(self.deposit_ms))
        self.assertEqual(BATCHES, len(self.batch_ms))

    def test_every_dispense_is_in_the_action_log_exactly_once(self):
        self.assertEqual(DISPENSE_THREADS * DISPENSES_EACH, self.kinds.get("dispense", 0))

    def test_every_deposit_is_in_the_action_log_exactly_once_after_the_drain(self):
        self.assertEqual(DEPOSIT_THREADS * DEPOSITS_EACH + SEEDS + BATCHES, self.kinds.get("deposit", 0), "one row per deposit and one per batch")

    def test_no_correlation_id_is_logged_twice(self):
        self.assertEqual(len(self.corrs), len(set(self.corrs)), "a dispense or deposit row was written twice")

    def test_every_deposit_reached_its_store(self):
        want = {"w%d-%02d" % (k, i) for k in range(DEPOSIT_THREADS) for i in range(DEPOSITS_EACH)} | {"seed%02d" % i for i in range(SEEDS)} | \
               {"b%d-%d" % (b, i) for b in range(BATCHES) for i in range(BATCH_SIZE)}
        self.assertEqual(set(), want - self.deposited)

    def test_group_commit_lost_nothing_and_never_had_to_retry_row_by_row(self):
        commits, rows, fallbacks, biggest = self.group_counts
        # the sink carries every row that has no write to ride on: the dispenses, and the WAL layer's own named slow-holder events
        self.assertEqual(self.kinds.get("dispense", 0) + self.kinds.get("slow-holder", 0), rows, "the group sink carries the dispense rows and the slow-holder events")
        self.assertEqual(0, fallbacks)
        self.assertLessEqual(commits, rows)
        self.assertGreaterEqual(biggest, 1)

    def test_the_stores_are_intact_and_every_connection_is_full_durability(self):
        self.assertEqual({"giststore": "ok", "gemstore": "ok", "actionstore": "ok"}, self.integrity)
        self.assertEqual({2}, set(self.synchronous + self.reader_syncs))

    def test_readers_made_progress_and_none_waited_past_the_busy_timeout(self):
        self.assertGreater(self.reads, 3 * READER_THREADS)
        self.assertLess(max(self.read_ms), float(self.spec["pragmas"]["busy_timeout_ms"]), "a reader waited as long as the busy timeout: it was locked out")


class StoreLock(unittest.TestCase):
    """Each use of a store's shared connection holds that store's lock: take the lock here, start the operation in another thread, and it
    must not finish until the lock is let go. Deterministic: no load, no timing beyond a short 'did it stay blocked' wait."""
    HOLD = 0.4

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name)
        self.d = D.Dispenser(self._td.name, roster=ROSTER, config=D.load_config())
        self.addCleanup(self.d.close)
        for s in ("giststore", "gemstore", "actionstore"):
            self.d._conn(s)                                   # opened already: the lock under test is the use of the connection, not its opening
        self.d.deposit("agent-b", "giststore", {"id": "s0", "regions": ["smoother"], "weight": 0.5, "body": "s"})   # one outbox row pending

    def blocked_until_released(self, store, fn, spy):
        """spy names the stores.* function that touches the connection. The test watches for the CALL, not for the finish: a slow disk makes a
        finish late, but the call into the connection happens at once if nothing holds the operation back."""
        entered, done = threading.Event(), threading.Event()
        real = getattr(stores, spy)

        def watched(*a, **k):
            entered.set()
            return real(*a, **k)

        def run():
            try:
                fn()
            except Exception:
                pass                                          # what the operation does after the lock is not the question
            done.set()
        lk = self.d._slock(store)
        with mock.patch.object(stores, spy, watched):
            with lk:
                t = threading.Thread(target=run, daemon=True)
                t.start()
                self.assertFalse(entered.wait(self.HOLD), "reached %s on %s's connection while its lock was held" % (spy, store))
            self.assertTrue(done.wait(60), "did not finish after the lock was released")
        self.assertTrue(entered.is_set(), "never reached %s at all, so the test proved nothing" % spy)
        t.join(5)

    def test_a_deposit_waits_for_the_stores_connection(self):
        self.blocked_until_released("giststore", lambda: self.d.deposit("agent-b", "giststore", {"id": "x1", "regions": ["smoother"], "weight": 0.5, "body": "x"}), "put")

    def test_a_batch_deposit_waits_for_the_stores_connection(self):
        self.blocked_until_released("giststore", lambda: self.d.deposit_many("agent-b", "giststore", [{"id": "y1", "regions": ["smoother"], "weight": 0.5, "body": "y"}]), "put_many")

    def test_a_dispense_read_waits_for_the_stores_connection(self):
        self.blocked_until_released("giststore", lambda: self.d.dispense("agent-a", regions=["smoother"], from_stores=["giststore"]), "query")

    def test_the_outbox_drain_waits_for_the_stores_connection(self):
        self.assertGreaterEqual(stores.outbox_pending(self.d._conn("giststore")), 1)
        self.blocked_until_released("giststore", lambda: self.d.flush_log("giststore"), "outbox_drain")

    def test_the_vocabulary_read_waits_for_the_gemstore_connection(self):
        self.blocked_until_released("gemstore", lambda: self.d.seed_vocabulary(records=[{"regions": ["smoother"], "body": "v"}]), "query")

    def test_one_stores_lock_does_not_block_another_store(self):
        done = threading.Event()
        t = threading.Thread(target=lambda: (self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"]), done.set()), daemon=True)
        with self.d._slock("giststore"):
            t.start()
            self.assertTrue(done.wait(30), "a read of the gemstore was held up by the giststore's lock")
        t.join(5)

    def test_the_lock_is_one_object_per_store(self):
        self.assertIs(self.d._slock("giststore"), self.d._slock("giststore"))
        self.assertIsNot(self.d._slock("giststore"), self.d._slock("gemstore"))

    def test_the_lock_is_reentrant_so_a_drain_inside_a_held_lock_cannot_deadlock(self):
        """flush_log runs inside _note_deposit and inside callers that may hold the lock; the same thread must be able to take it twice.
        Asked with a timeout, so a lock that is not re-entrant FAILS here instead of hanging the run."""
        lk, got = self.d._slock("giststore"), []
        try:
            for _ in range(2):
                got.append(lk.acquire(timeout=2))
            self.assertEqual([True, True], got, "the store's lock could not be taken twice by one thread: it would deadlock")
        finally:
            for g in got:
                if g:
                    lk.release()


def tearDownModule():
    if NUMBERS:
        print("\nMIXED LOAD NUMBERS " + json.dumps(NUMBERS, sort_keys=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
