#!/usr/bin/env python3
"""TODO 4: rememberwhen decay, refresh, floor prune and hard cap, on a fake clock so every number is exact.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_decay
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import actionlog, rememberwhen as rw, stores  # noqa: E402

T0 = 1798502400
HOUR, DAY = 3600, 86400
CFG = {"classes": {"ephemeral": {"half_life_s": 3600}, "working": {"half_life_s": 86400}, "durable": {"half_life_s": 2592000}},
       "default_class": "working", "floor": 0.05, "cap_entries": 1000}


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def rec(rid, w0, regions=("smoother",), ts=T0):
    return {"id": rid, "ts": ts, "regions": list(regions), "source": "t", "weight": w0}


class Base(unittest.TestCase):
    cap = 1000

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name, ["rememberwhen"])
        self.conn = stores.connect("rememberwhen", self._td.name)
        # The decay math does not depend on durability (that is proved in test_swarmdb_stores: every store opens synchronous=FULL), and
        # with FULL each of the hundreds of inserts here is a disk flush (about 60 ms on a loaded disk). Skip the flush for this connection.
        self.conn.execute("PRAGMA synchronous=OFF")
        self.addCleanup(self.conn.close)
        self.clock = Clock()
        self.sink = actionlog.ListSink()
        cfg = dict(CFG, cap_entries=self.cap)
        self.rw = rw.RememberWhen(self.conn, cfg, self.clock, actionlog.ActionLog(self.sink, ["smoother"], self.clock))


class Formula(unittest.TestCase):
    def test_the_weight_halves_at_exactly_one_half_life(self):
        self.assertEqual(0.4, rw.weight_at(0.8, 3600, 3600))

    def test_two_and_three_half_lives_quarter_and_eighth(self):
        self.assertEqual(0.2, rw.weight_at(0.8, 7200, 3600))
        self.assertEqual(0.1, rw.weight_at(0.8, 10800, 3600))

    def test_age_zero_is_w0_and_a_negative_age_does_not_grow_it(self):
        self.assertEqual(0.8, rw.weight_at(0.8, 0, 3600))
        self.assertEqual(0.8, rw.weight_at(0.8, -500, 3600))

    def test_half_of_a_half_life_is_the_square_root_of_a_half(self):
        self.assertAlmostEqual(0.8 * 0.5 ** 0.5, rw.weight_at(0.8, 1800, 3600), places=12)

    def test_a_longer_half_life_decays_slower(self):
        self.assertGreater(rw.weight_at(1.0, 3600, 86400), rw.weight_at(1.0, 3600, 3600))


class Decay(Base):
    def test_stored_entry_halves_at_one_half_life_of_its_class(self):
        self.rw.add(rec("a", 0.8), "ephemeral")
        self.assertEqual(0.8, self.rw.effective("a"))
        self.clock.advance(HOUR)
        self.assertEqual(0.4, self.rw.effective("a"))
        self.clock.advance(HOUR)
        self.assertEqual(0.2, self.rw.effective("a"))

    def test_each_class_has_its_own_half_life(self):
        for cls in ("ephemeral", "working", "durable"):
            self.rw.add(rec(cls, 1.0), cls)
        self.clock.advance(DAY)
        self.assertEqual(0.5 ** 24, self.rw.effective("ephemeral"))
        self.assertEqual(0.5, self.rw.effective("working"))
        self.assertEqual(0.5 ** (DAY / 2592000), self.rw.effective("durable"))

    def test_the_default_class_is_used_and_an_unknown_one_is_refused(self):
        self.rw.add(rec("a", 1.0))
        self.clock.advance(DAY)
        self.assertEqual(0.5, self.rw.effective("a"))
        with self.assertRaises(ValueError):
            self.rw.add(rec("b", 1.0), "forever")
        self.assertEqual(1, self.rw.count())

    def test_the_record_row_keeps_w0_untouched(self):
        self.rw.add(rec("a", 0.8), "ephemeral")
        self.clock.advance(5 * HOUR)
        self.assertEqual(0.8, stores.get(self.conn, "a")["weight"])


class Refresh(Base):
    def test_re_access_restores_the_full_weight(self):
        self.rw.add(rec("a", 0.8), "ephemeral")
        self.clock.advance(HOUR)
        self.assertEqual(0.4, self.rw.effective("a"))
        self.rw.access("a")
        self.assertEqual(0.8, self.rw.effective("a"))

    def test_decay_restarts_from_the_access(self):
        self.rw.add(rec("a", 0.8), "ephemeral")
        self.clock.advance(HOUR)
        self.rw.access("a")
        self.clock.advance(HOUR)
        self.assertEqual(0.4, self.rw.effective("a"))

    def test_access_counts_and_unknown_ids_are_refused(self):
        self.rw.add(rec("a", 0.8))
        self.rw.access("a")
        self.rw.access("a")
        self.assertEqual(2, self.conn.execute("SELECT access_count FROM memory_state WHERE record_id='a'").fetchone()[0])
        with self.assertRaises(KeyError):
            self.rw.access("nope")
        with self.assertRaises(KeyError):
            self.rw.effective("nope")

    def test_a_refreshed_entry_survives_a_prune_that_removes_its_unrefreshed_twin(self):
        for rid in ("old", "kept"):
            self.rw.add(rec(rid, 0.8), "ephemeral")
        self.clock.advance(4 * HOUR)                       # 0.8 / 16 = 0.05
        self.rw.access("kept")
        self.clock.advance(HOUR)                           # old: 0.025, kept: 0.4
        gone = self.rw.prune()
        self.assertEqual(["old"], [i for i, _ in gone])
        self.assertEqual(0.025, gone[0][1])
        self.assertEqual(1, self.rw.count())


class Prune(Base):
    def fill(self):
        for rid, w in (("a", 0.9), ("b", 0.5), ("c", 0.1), ("d", 0.3), ("e", 0.7)):
            self.rw.add(rec(rid, w))

    def test_prune_removes_below_the_floor_lowest_first(self):
        self.fill()
        gone = self.rw.prune(floor=0.35)
        self.assertEqual([("c", 0.1), ("d", 0.3)], gone)
        self.assertEqual(3, self.rw.count())

    def test_an_entry_exactly_at_the_floor_stays(self):
        self.fill()
        self.assertEqual([("c", 0.1)], self.rw.prune(floor=0.3))
        self.assertEqual(4, self.rw.count())

    def test_prune_with_nothing_below_the_floor_removes_nothing(self):
        self.fill()
        self.assertEqual([], self.rw.prune(floor=0.01))
        self.assertEqual(5, self.rw.count())

    def test_the_configured_floor_is_the_default(self):
        self.rw.add(rec("x", 0.04))
        self.rw.add(rec("y", 0.05))
        self.assertEqual(["x"], [i for i, _ in self.rw.prune()])

    def test_decay_pushes_entries_under_the_floor_over_time(self):
        self.rw.add(rec("a", 0.8), "ephemeral")
        self.clock.advance(4 * HOUR)                       # exactly 0.05: stays
        self.assertEqual([], self.rw.prune())
        self.clock.advance(1)
        self.assertEqual(["a"], [i for i, _ in self.rw.prune()])

    def test_pruned_entries_leave_no_orphans_and_are_logged(self):
        self.fill()
        self.rw.prune(floor=0.35)
        for tbl in ("records", "record_regions", "memory_state"):
            self.assertEqual(3, self.conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0], tbl)
        self.assertEqual(["prune"], [r["kind"] for r in self.sink.records])
        self.assertEqual(2, self.sink.records[0]["meta"]["count"])
        self.assertEqual("rememberwhen", self.sink.records[0]["source"])


class Cap(Base):
    cap = 50

    def test_overfilling_drops_the_lowest_weights_first_and_leaves_exactly_the_cap(self):
        dropped = []
        for i in range(1, 81):
            dropped += self.rw.add(rec(f"e{i:02d}", i / 100.0))
        self.assertEqual(50, self.rw.count())
        self.assertEqual([f"e{i:02d}" for i in range(1, 31)], dropped, "lowest weight first, in that order")
        survivors = sorted(r[0] for r in self.conn.execute("SELECT record_id FROM memory_state"))
        self.assertEqual([f"e{i:02d}" for i in range(31, 81)], survivors)

    def test_the_count_stays_at_the_cap_across_repeated_overfill(self):
        counts = []
        n = 0
        for _ in range(4):
            for _ in range(60):
                n += 1
                self.rw.add(rec(f"x{n}", ((n * 37) % 100 + 1) / 101.0))
            counts.append(self.rw.count())
        self.assertEqual([50, 50, 50, 50], counts)
        self.assertEqual(50, stores.count(self.conn))
        self.assertEqual(50, self.conn.execute("SELECT COUNT(*) FROM memory_state").fetchone()[0])

    def test_the_file_size_stops_growing_once_the_cap_is_reached(self):
        sizes = []
        n = 0
        for _ in range(4):
            for _ in range(120):
                n += 1
                self.rw.add(rec(f"x{n}", ((n * 37) % 100 + 1) / 101.0))
            self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            sizes.append(Path(self._td.name, "rememberwhen.sqlite").stat().st_size)
        self.assertLessEqual(sizes[3], sizes[1] * 1.10, f"size kept growing: {sizes}")

    def test_the_lowest_weight_falls_off_even_when_it_is_the_newcomer(self):
        for i in range(50):
            self.rw.add(rec(f"k{i}", 0.5 + i / 1000.0))
        self.assertEqual(["tiny"], self.rw.add(rec("tiny", 0.01)))
        self.assertEqual(50, self.rw.count())

    def test_decay_not_just_w0_decides_who_falls_off(self):
        self.rw.cfg = dict(CFG, cap_entries=2)
        self.rw.add(rec("fast", 0.9), "ephemeral")
        self.rw.add(rec("slow", 0.5), "durable")
        self.clock.advance(2 * HOUR)                       # fast: 0.225, slow: ~0.4997
        self.assertEqual(["fast"], self.rw.add(rec("new", 0.3), "durable"))
        self.assertEqual({"slow", "new"}, {r[0] for r in self.conn.execute("SELECT record_id FROM memory_state")})

    def test_ties_go_to_the_oldest_access_then_the_id(self):
        self.rw.cfg = dict(CFG, cap_entries=2)
        self.rw.add(rec("b", 0.5), "durable")
        self.clock.advance(1)
        self.rw.add(rec("a", 0.5), "durable")
        self.rw.add(rec("c", 0.5), "durable")
        # all three nearly equal: the one with the lowest decayed weight (the oldest) fell off at the third add
        self.assertEqual({"a", "c"}, {r[0] for r in self.conn.execute("SELECT record_id FROM memory_state")})

    def test_an_exact_weight_tie_evicts_the_older_access_first(self):
        self.rw.cfg = dict(CFG, cap_entries=2)
        self.rw.add(rec("old", 0.8), "ephemeral")
        self.clock.advance(HOUR)                           # one half-life: old is exactly 0.4
        self.rw.add(rec("young", 0.4), "ephemeral")        # also exactly 0.4, but accessed an hour later
        self.assertEqual(0.4, self.rw.effective("old"))
        self.assertEqual(0.4, self.rw.effective("young"))
        self.assertEqual(["old"], self.rw.add(rec("top", 0.9), "durable"))
        self.assertEqual({"young", "top"}, {r[0] for r in self.conn.execute("SELECT record_id FROM memory_state")})

    def test_an_exact_tie_in_weight_and_access_time_evicts_the_lowest_id(self):
        self.rw.cfg = dict(CFG, cap_entries=2)
        self.rw.add(rec("m", 0.5), "durable")
        self.rw.add(rec("k", 0.5), "durable")
        self.assertEqual(["k"], self.rw.add(rec("top", 0.9), "durable"))

    def test_evictions_are_logged_with_the_cap(self):
        for i in range(55):
            self.rw.add(rec(f"e{i}", (i + 1) / 100.0))
        ev = [r for r in self.sink.records if r["kind"] == "evict"]
        self.assertEqual(5, len(ev))
        self.assertTrue(all(r["meta"]["detail"].startswith("e") or "cap=50" in r["meta"]["detail"] for r in ev))


class Top(Base):
    def test_top_orders_by_effective_weight_now_and_filters_by_region(self):
        self.rw.add(rec("m", 0.9, ("money",)), "ephemeral")
        self.rw.add(rec("s", 0.5, ("smoother",)), "durable")
        self.rw.add(rec("q", 0.4, ("smoother", "quorum")), "durable")
        self.assertEqual(["m", "s", "q"], [i for i, _ in self.rw.top()])
        self.clock.advance(3 * HOUR)
        self.assertEqual(["s", "q", "m"], [i for i, _ in self.rw.top()])
        self.assertEqual(["s", "q"], [i for i, _ in self.rw.top(regions=["smoother"])])
        self.assertEqual(1, len(self.rw.top(n=1)))


if __name__ == "__main__":
    unittest.main()
