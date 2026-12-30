#!/usr/bin/env python3
"""TODO 8: the latency probe flags a slow store before it is down.  Run with:  python -m unittest scripts.test_swarmdb_probe"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import probe as P  # noqa: E402

CFG = {"samples": 5, "slow_read_p95_ms": 50.0, "slow_slot_ms": 100.0, "down_ms": 5000.0}


class FakeTimer:
    """Each read_fn/slot_fn call advances the fake time by the next scripted duration (ms)."""

    def __init__(self, durations):
        self.t, self.d = 0.0, list(durations)

    def __call__(self):
        return self.t

    def op(self):
        self.t += self.d.pop(0) / 1000.0


def run(read_ms, slot_ms, cfg=CFG):
    f = FakeTimer(list(read_ms) + [slot_ms])
    return P.probe_store("gemstore", f.op, f.op, cfg, timer=f)


class Classification(unittest.TestCase):
    def test_fast_reads_and_a_fast_slot_are_ok(self):
        r = run([1, 1, 2, 1, 1], 0.5)
        self.assertEqual("ok", r["state"])
        self.assertEqual((5, 1.0, 0.5), (r["samples"], r["read_p50_ms"], r["slot_ms"]))

    def test_slow_reads_flag_slow_not_down(self):
        r = run([10, 10, 60, 70, 80], 1)
        self.assertEqual("slow", r["state"])
        self.assertIn("read p95", r["reason"])

    def test_a_slow_write_slot_flags_slow(self):
        r = run([1, 1, 1, 1, 1], 150)
        self.assertEqual("slow", r["state"])
        self.assertIn("write slot", r["reason"])

    def test_the_limits_are_inclusive_of_the_limit_value(self):
        self.assertEqual("slow", run([1, 1, 1, 1, 50], 1)["state"])
        self.assertEqual("ok", run([1, 1, 1, 1, 49.9], 1)["state"])
        self.assertEqual("slow", run([1] * 5, 100.0)["state"])
        self.assertEqual("ok", run([1] * 5, 99.9)["state"])

    def test_a_step_as_long_as_the_busy_timeout_is_down(self):
        self.assertEqual("down", run([1, 1, 1, 1, 5000], 1)["state"])
        self.assertEqual("down", run([1] * 5, 5000)["state"])
        self.assertEqual("slow", run([1, 1, 1, 1, 4999], 1)["state"], "slow is reported well before down")

    def test_an_error_is_down_with_the_reason(self):
        def boom():
            raise RuntimeError("database is locked")
        r = P.probe_store("gemstore", boom, lambda: None, CFG)
        self.assertEqual("down", r["state"])
        self.assertIn("RuntimeError", r["reason"])


class Real(unittest.TestCase):
    def test_a_healthy_set_of_stores_probes_ok_and_a_missing_one_is_down(self):
        with tempfile.TemporaryDirectory() as td:
            lib.copy_stores(td, ["gemstore", "giststore"])
            res = {r["store"]: r for r in P.probe_all(td)}
            self.assertEqual("ok", res["gemstore"]["state"], res["gemstore"])
            self.assertEqual("ok", res["giststore"]["state"])
            self.assertEqual("down", res["scriptstore"]["state"])
            self.assertIn("missing", res["scriptstore"]["reason"])

    def test_a_store_that_is_not_a_database_is_down_not_a_crash(self):
        with tempfile.TemporaryDirectory() as td:
            lib.copy_stores(td)
            for x in ("", "-wal", "-shm"):
                (Path(td) / f"gemstore.sqlite{x}").unlink(missing_ok=True)
            (Path(td) / "gemstore.sqlite").write_bytes(b"this is not a database" * 400)
            res = {r["store"]: r for r in P.probe_all(td, CFG)}
            self.assertEqual("down", res["gemstore"]["state"])
            self.assertIn("cannot open", res["gemstore"]["reason"])
            self.assertEqual("ok", res["giststore"]["state"])

    def test_the_probe_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            lib.copy_stores(td, ["gemstore"])
            from swarmdb import stores
            c = stores.connect("gemstore", td)
            before = (stores.count(c), c.execute("PRAGMA data_version").fetchone()[0])
            c.close()
            P.probe_all(td)
            c = stores.connect("gemstore", td)
            try:
                self.assertEqual(before[0], stores.count(c))
            finally:
                c.close()

    def test_a_held_write_slot_makes_the_probe_wait_and_report_it(self):
        import threading
        from swarmdb import guard, stores
        with tempfile.TemporaryDirectory() as td:
            lib.copy_stores(td, ["gemstore"])
            c = stores.connect("gemstore", td)
            started, release = threading.Event(), threading.Event()

            def hold():
                with guard.txn(c, "holder", "gemstore", 10 ** 6):
                    started.set()
                    release.wait(5)
            th = threading.Thread(target=hold)
            th.start()
            started.wait(5)
            threading.Timer(0.4, release.set).start()
            r = [x for x in P.probe_all(td, dict(CFG, down_ms=3000.0)) if x["store"] == "gemstore"][0]
            th.join(5)
            c.close()
            self.assertEqual("slow", r["state"], r)
            self.assertGreaterEqual(r["slot_ms"], 100)

    def test_the_line_is_one_compact_row(self):
        self.assertEqual(1, len(P.line(run([1] * 5, 1)).splitlines()))
        self.assertTrue(P.line({"store": "x", "state": "down", "reason": "store file is missing", "samples": 0}).startswith("x"))


class PerStore(unittest.TestCase):
    """Backlog (i): thresholds per store from the measured latency."""

    SHIPPED = P.load_config()

    def timed(self, store, read_ms, slot_ms, cfg=None):
        f = FakeTimer(list(read_ms) + [slot_ms])
        return P.probe_store(store, f.op, f.op, cfg or self.SHIPPED, timer=f)

    def test_the_shipped_table_is_250_ms_for_batch_stores_and_750_for_one_record_stores(self):
        t = {r["store"]: r for r in P.table(self.SHIPPED)}
        self.assertEqual({"gemstore": 250.0, "giststore": 250.0, "nmctstore": 250.0, "scriptstore": 250.0, "rememberwhen": 750.0, "actionstore": 750.0},
                         {s: r["slow_slot_ms"] for s, r in t.items()})
        self.assertEqual({100.0}, {r["slow_read_p95_ms"] for r in t.values()})
        self.assertEqual({5000.0}, {r["down_ms"] for r in t.values()})

    def test_a_300_ms_slot_is_slow_for_a_batch_store_and_fine_for_the_action_log(self):
        self.assertEqual("slow", self.timed("gemstore", [1] * 7, 300)["state"])
        self.assertEqual("ok", self.timed("actionstore", [1] * 7, 300)["state"])
        self.assertEqual("ok", self.timed("rememberwhen", [1] * 7, 300)["state"])

    def test_even_the_action_log_is_slow_at_750_and_down_at_the_busy_timeout(self):
        self.assertEqual("slow", self.timed("actionstore", [1] * 7, 750)["state"])
        self.assertEqual("down", self.timed("actionstore", [1] * 7, 5000)["state"])
        self.assertEqual("down", self.timed("gemstore", [1] * 7, 5000)["state"])

    def test_read_p95_is_100_ms_for_every_store(self):
        for s in ("gemstore", "actionstore"):
            self.assertEqual("ok", self.timed(s, [1, 1, 1, 1, 1, 1, 60], 1)["state"], s)
            self.assertEqual("slow", self.timed(s, [1, 1, 1, 1, 1, 1, 100], 1)["state"], s)

    def test_the_reason_names_the_limit_of_that_store(self):
        self.assertIn("limit 750.0", self.timed("actionstore", [1] * 7, 800)["reason"])
        self.assertIn("limit 250.0", self.timed("gemstore", [1] * 7, 800)["reason"])

    def test_the_read_reason_names_the_limit_of_that_store_too(self):
        cfg = dict(CFG, per_store={"gemstore": {"slow_read_p95_ms": 500.0}})
        slow = [1, 1, 1, 1, 600]
        self.assertIn("limit 500.0", self.timed("gemstore", slow, 1, cfg)["reason"])
        self.assertIn("limit 50.0", self.timed("giststore", slow, 1, cfg)["reason"])

    def test_a_store_without_an_entry_uses_the_default_and_a_config_without_per_store_still_works(self):
        self.assertEqual((100.0, 250.0), P.limits(self.SHIPPED, "some-new-store"))
        self.assertEqual((50.0, 100.0), P.limits(CFG, "actionstore"))
        self.assertEqual("slow", run([1] * 5, 150)["state"])

    def test_an_override_can_set_the_read_limit_too_and_only_for_its_store(self):
        cfg = dict(CFG, per_store={"gemstore": {"slow_read_p95_ms": 500.0}})
        self.assertEqual((500.0, 100.0), P.limits(cfg, "gemstore"))
        self.assertEqual((50.0, 100.0), P.limits(cfg, "giststore"))
        slow_read = [1, 1, 1, 1, 200]
        f, g = FakeTimer(slow_read + [1]), FakeTimer(slow_read + [1])
        self.assertEqual("ok", P.probe_store("gemstore", f.op, f.op, cfg, timer=f)["state"])
        self.assertEqual("slow", P.probe_store("giststore", g.op, g.op, cfg, timer=g)["state"])


if __name__ == "__main__":
    unittest.main()
