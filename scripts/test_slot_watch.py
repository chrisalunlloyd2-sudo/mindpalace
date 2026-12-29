#!/usr/bin/env python3
"""Tests for scripts/slot_watch.py. Log lines are the exact shapes Hermes writes. No Hermes, no network."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import slot_watch as sw  # noqa: E402

NOW = datetime(2026, 12, 28, 19, 15, 0)


def start(t, name):
    return "%s,558 INFO cron.scheduler: Running job '%s' (ID: f57fba3ef4e8)\n" % (t, name)


def end(t, name, how="completed successfully"):
    return "%s,601 INFO cron.scheduler: Job '%s' %s\n" % (t, name, how)


def skip(t, name):
    return "%s,100 INFO cron.scheduler: Job '%s' already running \u2014 skipping\n" % (t, name)


class ParseTests(unittest.TestCase):
    def test_pairs_starts_and_ends_and_counts_skips(self):
        runs, skips = sw.parse([start("2026-12-28 17:48:55", "TODO_Harvest_6h"), skip("2026-12-28 18:00:01", "MP heartbeat"),
                                skip("2026-12-28 18:30:01", "MP heartbeat"), end("2026-12-28 19:44:23", "TODO_Harvest_6h"),
                                "garbage line\n", "\n"])
        self.assertEqual([("TODO_Harvest_6h", datetime(2026, 12, 28, 17, 48, 55), datetime(2026, 12, 28, 19, 44, 23))], runs)
        self.assertEqual({"MP heartbeat": 2}, dict(skips))

    def test_a_failed_job_ends_its_run(self):
        runs, _ = sw.parse([start("2026-12-28 10:00:00", "A"), end("2026-12-28 10:05:00", "A", "failed: RuntimeError: x")])
        self.assertEqual(datetime(2026, 12, 28, 10, 5), runs[0][2])

    def test_a_start_with_no_end_stays_open_and_a_second_start_closes_the_first_as_a_crash(self):
        runs, _ = sw.parse([start("2026-12-28 10:00:00", "A"), start("2026-12-28 16:00:00", "A")])
        self.assertEqual([("A", datetime(2026, 12, 28, 10), None), ("A", datetime(2026, 12, 28, 16), None)], runs)

    def test_an_end_for_a_job_never_seen_starting_is_ignored(self):
        runs, skips = sw.parse([end("2026-12-28 10:00:00", "Z")])
        self.assertEqual(([], {}), (runs, dict(skips)))


class HolderTests(unittest.TestCase):
    def test_the_job_still_running_holds_the_slot(self):
        runs, _ = sw.parse([start("2026-12-28 17:48:55", "TODO_Harvest_6h")])
        self.assertEqual(("TODO_Harvest_6h", 86), sw.holder(runs, NOW))

    def test_nobody_holds_it_once_the_job_has_ended(self):
        runs, _ = sw.parse([start("2026-12-28 17:48:55", "A"), end("2026-12-28 19:00:00", "A")])
        self.assertIsNone(sw.holder(runs, NOW))

    def test_a_start_six_hours_old_is_a_crash_not_a_holder(self):
        runs = [("A", NOW - sw.STALE_RUN, None)]
        self.assertEqual(("A", 360), sw.holder(runs, NOW))                       # exactly at the limit: still counted
        self.assertIsNone(sw.holder([("A", NOW - sw.STALE_RUN - timedelta(seconds=1), None)], NOW))


class HeldTests(unittest.TestCase):
    def test_sums_runs_inside_the_window_and_counts_a_running_job_up_to_now(self):
        runs = [("A", NOW - timedelta(hours=3), NOW - timedelta(hours=1)), ("A", NOW - timedelta(hours=1), None),
                ("B", NOW - timedelta(minutes=30), NOW - timedelta(minutes=10))]
        self.assertEqual({"A": [2, 180.0], "B": [1, 20.0]}, sw.held(runs, NOW))

    def test_a_run_that_began_before_the_window_counts_only_its_inside_part(self):
        runs = [("A", NOW - timedelta(hours=26), NOW - timedelta(hours=23))]
        self.assertEqual({"A": [1, 60.0]}, sw.held(runs, NOW))

    def test_a_job_exactly_six_hours_old_is_still_running_one_second_older_is_a_crash(self):
        self.assertEqual({"A": [1, 360.0]}, sw.held([("A", NOW - sw.STALE_RUN, None)], NOW))
        self.assertEqual({}, sw.held([("A", NOW - sw.STALE_RUN - timedelta(seconds=1), None)], NOW))

    def test_a_run_of_zero_length_is_not_a_run(self):
        t = NOW - timedelta(hours=2)
        self.assertEqual({}, sw.held([("A", t, t)], NOW))
        self.assertEqual({"A": [1, 1.0]}, sw.held([("A", t, t + timedelta(minutes=1))], NOW))

    def test_a_run_wholly_before_the_window_and_a_crashed_start_count_for_nothing(self):
        runs = [("A", NOW - timedelta(hours=30), NOW - timedelta(hours=25)), ("B", NOW - timedelta(hours=7), None)]
        self.assertEqual({}, sw.held(runs, NOW))


class OverdueTests(unittest.TestCase):
    def job(self, minutes_late, enabled=True, name="J"):
        due = (NOW - timedelta(minutes=minutes_late)).astimezone().isoformat()
        return {"name": name, "enabled": enabled, "next_run_at": due}

    def test_exactly_the_grace_is_not_late_one_second_more_is(self):
        self.assertEqual([], sw.overdue([self.job(2)], NOW))
        late = sw.overdue([dict(self.job(2), next_run_at=(NOW - timedelta(minutes=2, seconds=1)).astimezone().isoformat())], NOW)
        self.assertEqual([("J", 2)], late)

    def test_paused_jobs_and_jobs_without_a_time_are_never_late(self):
        self.assertEqual([], sw.overdue([self.job(500, enabled=False), {"name": "x", "enabled": True},
                                         {"name": "y", "enabled": True, "next_run_at": "not a time"}], NOW))

    def test_the_latest_comes_first(self):
        self.assertEqual([("b", 90), ("a", 10)], sw.overdue([self.job(10, name="a"), self.job(90, name="b")], NOW))


class ReportTests(unittest.TestCase):
    def test_the_evening_of_2026_12_28(self):
        runs, skips = sw.parse([start("2026-12-28 17:48:55", "TODO_Harvest_6h")] + [skip("2026-12-28 18:00:01", "MP heartbeat")] * 3)
        jobs = [{"name": "MP heartbeat", "enabled": True,
                 "next_run_at": (NOW - timedelta(minutes=95)).astimezone().isoformat()}]
        text = "\n".join(sw.report(runs, skips, jobs, NOW))
        self.assertIn("slot: held by TODO_Harvest_6h for 86 min", text)
        self.assertIn("agent jobs held the slot 1.4 h of the last 24 h (6%)", text)
        self.assertIn("MP heartbeat                       3", text)
        self.assertIn("overdue now: 1 job, oldest 95 min late", text)

    def test_a_free_slot_and_nothing_overdue_say_so(self):
        text = "\n".join(sw.report([], {}, [], NOW))
        self.assertIn("slot: free", text)
        self.assertIn("overdue now: 0 jobs", text)


class MainTests(unittest.TestCase):
    def test_reads_both_logs_and_the_jobs_file_and_exits_2_without_a_log(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"HERMES_HOME": d}
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(2, sw.main(env, NOW))
            self.assertIn("no agent.log", out.getvalue())
            (Path(d) / "logs").mkdir()
            (Path(d) / "cron").mkdir()
            (Path(d) / "logs" / "agent.log.1").write_text(start("2026-12-28 10:00:00", "A") + end("2026-12-28 10:30:00", "A"))
            (Path(d) / "logs" / "agent.log").write_text(start("2026-12-28 18:30:00", "B"))
            (Path(d) / "cron" / "jobs.json").write_text(json.dumps({"jobs": []}))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, sw.main(env, NOW))
            self.assertIn("slot: held by B for 45 min", out.getvalue())
            self.assertIn("A                                  1 run, 0.5 h", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
