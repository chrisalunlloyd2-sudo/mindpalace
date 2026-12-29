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


if __name__ == "__main__":
    unittest.main()
