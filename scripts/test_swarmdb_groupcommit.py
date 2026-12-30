#!/usr/bin/env python3
"""Row 207: the action-log rows that have no write to ride on (a dispense, a denial) are committed in groups, never one fsync each,
and never before the caller's row is on disk. Fake sinks for the mechanics, real stores for the wiring.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_groupcommit
"""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import actionlog, dispenser as D, roster as R, stores  # noqa: E402

WAIT = 15.0
QUICK = 4.0          # for in-memory mechanics: a wedged sink must FAIL a test in seconds, not hang it


class FakeSink:
    """A sink whose first commit can be held, so callers pile up behind it. committed keeps records in commit order."""

    def __init__(self, hold_first=False):
        self.committed, self.batches, self.fail_ids, self.fail_all, self.interrupt_at, self.calls = [], [], set(), False, 0, 0
        self.entered, self.gate, self.hold = threading.Event(), threading.Event(), hold_first
        self.lock = threading.Lock()

    def _commit(self, recs):
        self.calls += 1
        if self.hold:
            self.hold = False
            self.entered.set()
            if not self.gate.wait(WAIT):
                raise RuntimeError("the test never released the held commit")
        if self.interrupt_at == self.calls:
            raise KeyboardInterrupt()
        if self.fail_all or any(r["id"] in self.fail_ids for r in recs):
            raise ValueError("refused")
        with self.lock:
            self.committed.extend(recs)
            self.batches.append(len(recs))

    def __call__(self, rec):
        self._commit([rec])

    def many(self, recs):
        self._commit(list(recs))

    def ids(self):
        return [r["id"] for r in self.committed]


def rec(i):
    return {"id": "r%s" % i}


def run_callers(g, ids, results, seen_at_return=None, sink=None):
    """One thread per id. results[id] = None (ok) or the exception; seen_at_return[id] = was the row committed when the call returned."""
    def one(i):
        try:
            g(rec(i))
            results[i] = None
        except BaseException as e:  # noqa: BLE001 - the test records every outcome
            results[i] = e
        if seen_at_return is not None and sink is not None:
            seen_at_return[i] = ("r%s" % i) in sink.ids()
    ts = [threading.Thread(target=one, args=(i,), daemon=True) for i in ids]
    for t in ts:
        t.start()
    return ts


def join_all(threads, secs):
    """Join every thread under ONE shared deadline (a wedged sink costs `secs` in all, not `secs` per thread). -> the ones still alive."""
    end = time.time() + secs
    for t in threads:
        t.join(max(0.0, end - time.time()))
    return [t for t in threads if t.is_alive()]


def call_bounded(g, r):
    """g(r) on its own thread: a wedged group sink FAILS the test instead of hanging the run."""
    out = []
    t = threading.Thread(target=lambda: out.append(g(r)), daemon=True)
    t.start()
    t.join(QUICK)
    assert not t.is_alive(), "the call never returned: the group sink is wedged"


def queue_behind_a_held_commit(g, sink, ids, results, seen=None):
    """Hold the first commit, queue `ids` behind it, release. Returns the joined threads' results."""
    first = run_callers(g, ["first"], results, seen, sink)
    assert sink.entered.wait(QUICK), "the first commit never started"
    rest = run_callers(g, ids, results, seen, sink)
    t0 = time.time()
    while len(g._q) < len(ids) and time.time() - t0 < QUICK:
        time.sleep(0.005)
    queued = len(g._q)
    sink.gate.set()
    return queued, join_all(first + rest, QUICK)


class Mechanics(unittest.TestCase):
    def test_one_caller_commits_alone_and_the_row_is_there_when_the_call_returns(self):
        s = FakeSink()
        g = actionlog.GroupSink(s)
        g(rec(1))
        self.assertEqual(["r1"], s.ids())
        self.assertEqual((1, 1, 1, 0), (g.commits, g.rows, g.biggest, g.fallbacks))
        call_bounded(g, rec(2))                                  # a second call after the first is not wedged either
        self.assertEqual(["r1", "r2"], s.ids())

    def test_callers_that_arrive_during_a_commit_share_the_next_one(self):
        s = FakeSink(hold_first=True)
        g = actionlog.GroupSink(s)
        res, seen = {}, {}
        queued, stuck = queue_behind_a_held_commit(g, s, range(6), res, seen)
        self.assertEqual(([], 6), (stuck, queued))
        self.assertEqual([1, 6], s.batches)                     # the held one alone, then all six in ONE commit
        self.assertEqual((2, 7, 6), (g.commits, g.rows, g.biggest))
        self.assertEqual(7, len(set(s.ids())))                  # exactly once each
        self.assertTrue(all(v is None for v in res.values()))

    def test_no_call_returns_before_its_own_row_is_committed(self):
        s = FakeSink(hold_first=True)
        g = actionlog.GroupSink(s)
        res, seen = {}, {}
        queue_behind_a_held_commit(g, s, range(5), res, seen)
        self.assertEqual(6, len(seen))
        self.assertTrue(all(seen.values()), seen)

    def test_a_batch_is_never_bigger_than_the_cap(self):
        s = FakeSink(hold_first=True)
        g = actionlog.GroupSink(s, max_batch=2)
        res = {}
        queued, stuck = queue_behind_a_held_commit(g, s, range(5), res)
        self.assertEqual([], stuck)
        self.assertEqual(6, len(set(s.ids())))
        self.assertLessEqual(max(s.batches), 2)
        self.assertEqual([1, 2, 2, 1], s.batches)
        self.assertEqual(2, g.biggest)

    def test_the_cap_is_at_least_one(self):
        self.assertEqual(1, actionlog.GroupSink(FakeSink(), max_batch=0).max_batch)

    def test_a_bad_record_fails_only_its_own_caller(self):
        s = FakeSink(hold_first=True)
        s.fail_ids = {"rbad"}
        g = actionlog.GroupSink(s)
        res = {}
        queued, stuck = queue_behind_a_held_commit(g, s, ["ok1", "bad", "ok2"], res)
        self.assertEqual(([], 3), (stuck, queued))
        self.assertIsInstance(res["bad"], ValueError)
        self.assertEqual((None, None, None), (res["ok1"], res["ok2"], res["first"]))
        self.assertEqual({"rfirst", "rok1", "rok2"}, set(s.ids()))
        self.assertEqual((1, 3, 3), (g.fallbacks, g.rows, g.commits))      # first alone, then the two good rows one by one

    def test_a_store_that_is_down_fails_every_caller_and_the_next_call_still_works(self):
        s = FakeSink(hold_first=True)
        s.fail_all = True
        g = actionlog.GroupSink(s)
        res = {}
        queued, stuck = queue_behind_a_held_commit(g, s, range(4), res)
        self.assertEqual([], stuck)
        self.assertTrue(all(isinstance(v, ValueError) for v in res.values()), res)
        self.assertEqual([], s.ids())
        s.fail_all = False
        call_bounded(g, rec("after"))                            # the leader flag was reset: the next call is not wedged
        self.assertEqual(["rafter"], s.ids())

    def test_an_interrupt_in_the_leader_frees_every_caller_in_its_batch(self):
        s = FakeSink(hold_first=True)
        s.interrupt_at = 2                                       # the second commit: the batch of three behind the held one
        g = actionlog.GroupSink(s)
        res = {}
        queued, stuck = queue_behind_a_held_commit(g, s, range(3), res)
        self.assertEqual(([], 3), (stuck, queued))               # nobody hangs
        self.assertIsNone(res["first"])
        self.assertTrue(all(isinstance(res[i], KeyboardInterrupt) for i in range(3)), res)
        call_bounded(g, rec("after"))                            # and the leader flag was reset
        self.assertIn("rafter", s.ids())

    def test_many_threads_many_calls_every_row_lands_exactly_once(self):
        s = FakeSink()
        g = actionlog.GroupSink(s, max_batch=7)
        res = {}
        ts = []
        for k in range(8):
            ts += run_callers(g, ["%d_%d" % (k, j) for j in range(10)], res)
        self.assertEqual([], join_all(ts, QUICK * 2))
        self.assertEqual(80, len(s.ids()))
        self.assertEqual(80, len(set(s.ids())))
        self.assertEqual(80, g.rows)
        self.assertTrue(all(v is None for v in res.values()))
        self.assertLessEqual(max(s.batches), 7)

    def test_a_sink_without_a_batch_method_is_written_one_row_at_a_time(self):
        got = []
        g = actionlog.GroupSink(lambda r: got.append(r["id"]))
        g(rec(1))
        self.assertEqual(["r1"], got)

    def test_a_single_record_that_fails_raises_to_its_caller(self):
        s = FakeSink()
        s.fail_ids = {"r1"}
        g = actionlog.GroupSink(s)
        with self.assertRaises(ValueError):
            g(rec(1))
        self.assertEqual(0, g.commits)


ent = lambda name, read, dep, regions: {"id": "agent:" + name, "ts": 1798502400, "regions": regions, "source": "t", "name": name,  # noqa: E731
                                        "role": "x", "lane": "Act", "stores_read": read, "stores_deposit": dep, "status": "active"}
ROSTER = R.Roster([ent("agent-a", ["gemstore", "giststore"], [], ["smoother", "hive"]),
                   ent("agent-b", ["giststore"], ["giststore", "gemstore"], ["money", "hive", "smoother"])])
NOW = 1798502400 + 30 * 86400


class SlowSink:
    """Delegates to the real sink, but each commit takes `delay` s (a loaded disk), so concurrent callers overlap."""

    def __init__(self, inner, delay):
        self.inner, self.delay = inner, delay
        self.many = self._many

    def __call__(self, rec_):
        time.sleep(self.delay)
        return self.inner(rec_)

    def _many(self, recs):
        time.sleep(self.delay)
        return self.inner.many(recs)


class Wiring(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name)

    def disp(self, **kw):
        cfg = dict(D.load_config(), **kw.pop("cfg", {}))
        d = D.Dispenser(self._td.name, roster=ROSTER, config=cfg, clock=lambda: NOW, **kw)
        self.addCleanup(d.close)
        return d

    def rows(self, d, kind):
        d.flush_log()
        return [r for r in stores.query(d._conn("actionstore"), limit=500, order="ts") if r["kind"] == kind]

    def test_the_default_dispenser_groups_its_log_commits_and_the_actionstore_stays_FULL(self):
        d = self.disp()
        self.assertIsInstance(d.group, actionlog.GroupSink)
        self.assertIs(d.log.sink, d.group)
        self.assertEqual(2, d._conn("actionstore").execute("PRAGMA synchronous").fetchone()[0])   # 2 = FULL
        for _ in range(3):
            d.dispense("agent-a", regions=["smoother"])
        self.assertEqual(3, len(self.rows(d, "dispense")))
        self.assertEqual((3, 3, 0), (d.group.rows, d.group.commits, d.log.dropped))

    def test_a_custom_sink_or_group_commit_off_is_written_row_by_row(self):
        d1 = self.disp(log_sink=actionlog.ListSink())
        self.assertIsNone(d1.group)
        d1.dispense("agent-a", regions=["smoother"])
        self.assertEqual(1, len(d1.log.sink.records))
        d2 = D.Dispenser(self._td.name, roster=ROSTER, config=D.load_config(), clock=lambda: NOW, group_commit=False)
        self.addCleanup(d2.close)
        self.assertIsNone(d2.group)
        self.assertIsInstance(d2.log.sink, actionlog.StoreSink)

    def test_the_log_sink_and_the_outbox_drain_share_one_writer_lock(self):
        d = self.disp()
        self.assertIs(d._alock, d.group.sink.lock)

    def test_an_outbox_drain_waits_for_the_writer_lock_instead_of_interleaving(self):
        d = self.disp()
        d.deposit("agent-b", "giststore", {"id": "g1", "regions": ["smoother"], "weight": 0.5, "body": "b"})
        self.assertEqual(1, stores.outbox_pending(d._conn("giststore")))
        moved = []
        t = threading.Thread(target=lambda: moved.append(d.flush_log("giststore")), daemon=True)
        with d._alock:                                              # a group leader is mid-commit on the actionstore connection
            t.start()
            t.join(0.4)
            self.assertTrue(t.is_alive(), "the drain ran while the writer lock was held")
            self.assertEqual(1, stores.outbox_pending(d._conn("giststore")))
        t.join(WAIT)
        self.assertEqual(([1], 0), (moved, stores.outbox_pending(d._conn("giststore"))))

    def test_two_first_uses_of_a_store_open_it_once(self):
        d = self.disp()
        real, opened = stores.connect, []

        def slow_connect(*a, **kw):
            opened.append(a[0])
            time.sleep(0.3)
            return real(*a, **kw)
        got = []
        orig = D.stores.connect
        D.stores.connect = slow_connect
        try:
            ts = [threading.Thread(target=lambda: got.append(d._conn("nmctstore")), daemon=True) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(WAIT)
        finally:
            D.stores.connect = orig
        self.assertEqual(["nmctstore"], opened)
        self.assertIs(got[0], got[1])

    def test_the_cap_comes_from_the_config_and_ships_at_the_stores_own_batch_limit(self):
        self.assertEqual(int(stores.load_spec()["batch_max"]), D.load_config()["group_commit_rows"])
        self.assertEqual(2, self.disp(cfg={"group_commit_rows": 2}).group.max_batch)

    def test_concurrent_dispenses_each_leave_a_row_and_share_commits(self):
        d = self.disp()
        d.group.sink = SlowSink(d.group.sink, 0.05)
        errs = []

        def work():
            try:
                for _ in range(4):
                    d.dispense("agent-a", regions=["smoother"])
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))
        ts = [threading.Thread(target=work, daemon=True) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(WAIT * 4)
        self.assertEqual([], errs)
        self.assertEqual(24, len(self.rows(d, "dispense")))
        self.assertEqual((24, 0), (d.group.rows, d.log.dropped))
        self.assertLess(d.group.commits, 24)                       # they shared commits: fewer fsyncs than rows
        self.assertGreaterEqual(d.group.biggest, 2)

    def test_an_outbox_drain_and_the_group_writer_do_not_collide_on_the_actionstore_connection(self):
        d = self.disp(cfg={"outbox_drain_rows": 2})
        d.group.sink = SlowSink(d.group.sink, 0.02)
        errs = []

        def deposits():
            try:
                for i in range(12):
                    d.deposit("agent-b", "giststore", {"id": "g%d" % i, "regions": ["smoother"], "weight": 0.5, "body": "b"})
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))

        def dispenses():
            try:
                for _ in range(8):
                    d.dispense("agent-a", regions=["smoother"])
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))
        ts = [threading.Thread(target=deposits, daemon=True)] + [threading.Thread(target=dispenses, daemon=True) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(WAIT * 4)
        self.assertEqual([], errs)
        self.assertEqual((12, 16), (len(self.rows(d, "deposit")), len(self.rows(d, "dispense"))))
        self.assertEqual((0, 0), (d.drain_failures, d.log.dropped))


if __name__ == "__main__":
    unittest.main()
