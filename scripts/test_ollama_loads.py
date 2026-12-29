#!/usr/bin/env python3
"""Tests for scripts/ollama_loads.py and the two places that use it (#500, steps 157+158).

No server, no network, no real log. Run with:  python -m pytest -q scripts/test_ollama_loads.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ollama_loads as ol  # noqa: E402
import scout_bot  # noqa: E402

NOW = datetime(2026, 12, 27, 20, 30, 0)
A, B, C = "a" * 64, "b" * 64, "c" * 64


def stamp(when):
    return when.strftime("time=%Y-%m-%dT%H:%M:%S") + ".508-08:00 level=INFO source=x.go:1 "


def load(when, model=A):
    return stamp(when) + r'msg="loading model via llama-server" model=C:\models\blobs\sha256-' + model + "\n"


def fail(when):
    return stamp(when) + 'msg="Load failed" model=x error="timed out waiting for llama-server to start"\n'


def gin(when):
    return when.strftime("[GIN] %Y/%m/%d - %H:%M:%S") + ' | 200 | 0s | 127.0.0.1 | GET "/api/version"\n'


def loads_log(n, when=NOW - timedelta(minutes=5), models=(A,)):
    return ol.parse(load(when, models[i % len(models)]) for i in range(n))


class ParseTests(unittest.TestCase):
    def test_counts_loads_failures_models_and_quiet_hours(self):
        log = ol.parse([load(NOW, A), load(NOW, B), load(NOW, A), fail(NOW), gin(NOW - timedelta(hours=1)),
                        "srv    load_model: loading model 'x'\n", "\n"])
        self.assertEqual({"2026-12-27T20": [3, 1, 2], "2026-12-27T19": [0, 0, 0]}, ol.by_hour(log))
        self.assertEqual(NOW, log.newest)

    def test_reads_only_the_tail_and_drops_the_cut_line(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "server.log"
            lines = [load(NOW - timedelta(hours=9)), load(NOW), load(NOW)]
            path.write_bytes("".join(lines).encode())
            size = len(lines[1].encode())
            self.assertEqual(3, len(ol.read(path).loads))
            self.assertEqual(1, len(ol.read(path, max_bytes=2 * size - 10).loads))
            self.assertEqual(3, len(ol.read(path, max_bytes=path.stat().st_size).loads))  # exactly the limit: nothing is cut

    def test_a_missing_or_unreadable_log_is_empty_not_a_crash(self):
        self.assertEqual(ol.EMPTY, ol.read(None))
        self.assertEqual(ol.EMPTY, ol.read(Path("no/such/server.log")))


class FindLogTests(unittest.TestCase):
    def test_override_then_newest_then_none(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"LOCALAPPDATA": d}
            self.assertIsNone(ol.find_log(env))
            folder = Path(d) / "Ollama"
            folder.mkdir()
            for i, name in enumerate(ol.LOG_NAMES):
                (folder / name).write_text("x")
                os.utime(folder / name, (1000 + i, 1000 + i))
            self.assertEqual(folder / ol.LOG_NAMES[-1], ol.find_log(env))
            other = Path(d) / "mine.log"
            other.write_text("x")
            self.assertEqual(other, ol.find_log({**env, ol.LOG_ENV: str(other)}))
            self.assertIsNone(ol.find_log({**env, ol.LOG_ENV: str(other) + ".gone"}))


class LimitTests(unittest.TestCase):
    """Exactly at a limit is fine; one more is not."""

    def test_weekly_alert_limit(self):
        hours = {"2026-12-27T19": [ol.ALERT_PER_HOUR, 0, 2]}
        self.assertNotIn("ALERT", "\n".join(ol.report_lines(hours, NOW)))
        hours["2026-12-27T19"][0] += 1
        self.assertIn("ALERT: model loads above 30/h in 1 h", "\n".join(ol.report_lines(hours, NOW)))

    def test_the_hour_is_sixty_minutes_up_to_now(self):
        edge = NOW - timedelta(hours=1)
        self.assertEqual((0, 0), ol.last_hour(ol.parse([load(edge)]), NOW))
        self.assertEqual((1, 1), ol.last_hour(ol.parse([load(edge + timedelta(seconds=1))]), NOW))
        self.assertEqual((1, 1), ol.last_hour(ol.parse([load(NOW), load(NOW + timedelta(seconds=1))]), NOW))

    def test_stale_limit(self):
        self.assertIsNone(ol.age_problem(ol.parse([gin(NOW - ol.STALE_AFTER)]), NOW))
        self.assertIn("2.0 h old", ol.age_problem(ol.parse([gin(NOW - ol.STALE_AFTER - timedelta(seconds=1))]), NOW))


class MissingInputTests(unittest.TestCase):
    def test_no_log_is_said_out_loud_in_the_report(self):
        self.assertEqual(["- model loads (Ollama): not measured (no Ollama server log found)"],
                         ol.report_lines({}, NOW, ol.age_problem(ol.EMPTY, NOW)))

    def test_a_stale_log_never_reads_as_zero_loads(self):
        old = ol.parse([load(NOW - timedelta(hours=5))])
        self.assertIn("5.0 h old", ol.report_lines(ol.by_hour(old), NOW, ol.age_problem(old, NOW))[1])

    def test_script_exit_code_without_a_log(self):
        with mock.patch.object(ol, "find_log", return_value=None), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(2, ol.main())


class ScriptOutputTests(unittest.TestCase):
    def test_a_line_per_hour_with_units_and_the_limit_marked(self):
        day = NOW - timedelta(hours=24)
        log = ol.parse([load(NOW)] * (ol.ALERT_PER_HOUR + 1) + [load(NOW - timedelta(hours=1))] * ol.ALERT_PER_HOUR
                       + [load(day), load(day - timedelta(hours=1))])
        with mock.patch.object(ol, "read", return_value=log), mock.patch.object(ol, "datetime") as clock, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            clock.now.return_value = NOW
            self.assertEqual(0, ol.main())
        lines = out.getvalue().splitlines()
        self.assertEqual("2026-12-26 20:00    1 loads/h  1 models  0 failed", lines[0])  # 24 h back, and no further
        self.assertEqual("2026-12-27 19:00   30 loads/h  1 models  0 failed", lines[1])
        self.assertEqual("2026-12-27 20:00   31 loads/h  1 models  0 failed  ABOVE 30/h", lines[2])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "memory" / "metrics" / "h.json"  # neither folder exists yet

    def test_a_trimmed_log_never_lowers_an_hour(self):
        ol.update_history(self.path, {"2026-12-27T10": [79, 1, 4]}, NOW)
        got = ol.update_history(self.path, {"2026-12-27T10": [5, 0, 2], "2026-12-27T11": [67, 0, 4]}, NOW)
        self.assertEqual({"2026-12-27T10": [79, 1, 4], "2026-12-27T11": [67, 0, 4]}, got)
        self.assertEqual(got, json.loads(self.path.read_text()))

    def test_old_hours_are_dropped(self):
        keep, drop = (NOW - ol.KEEP).strftime(ol.HOUR), (NOW - ol.KEEP - timedelta(hours=1)).strftime(ol.HOUR)
        self.assertEqual([keep], list(ol.update_history(self.path, {keep: [1, 0, 1], drop: [9, 0, 1]}, NOW)))

    def test_a_broken_history_starts_again(self):
        self.path.parent.mkdir(parents=True)
        for bad in ("not json", "[1, 2]", '{"2026-12-27T10": "x"}'):
            self.path.write_text(bad)
            self.assertEqual({"2026-12-27T11": [1, 0, 1]}, ol.update_history(self.path, {"2026-12-27T11": [1, 0, 1]}, NOW))

    def test_a_failed_save_still_reports(self):
        with mock.patch.object(ol.os, "replace", side_effect=PermissionError("locked")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual({"2026-12-27T11": [1, 0, 1]}, ol.update_history(self.path, {"2026-12-27T11": [1, 0, 1]}, NOW))
        self.assertIn("history not saved", out.getvalue())

    def test_summary_covers_seven_days(self):
        first, old = ((NOW - timedelta(days=7, hours=h)).strftime(ol.HOUR) for h in (0, 1))
        self.assertEqual(1, ol.summary({first: [1, 0, 1], old: [9, 0, 1]}, NOW)["hours"])
        s = ol.summary({old: [500, 9, 9], "2026-12-27T10": [40, 2, 4], "2026-12-27T11": [20, 0, 4]}, NOW)
        self.assertEqual((2, 60, 2, 30.0, 40, "2026-12-27T10", 1),
                         (s["hours"], s["loads"], s["failed"], s["average"], s["peak"], s["peak_hour"], s["over"]))


class WeeklyReportTests(unittest.TestCase):
    def test_the_report_carries_the_rate_and_no_names(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            log = root / "server.log"
            log.write_text("".join(load(datetime.now().replace(microsecond=0), m) for m in (A, B) for _ in range(20)))
            with mock.patch.multiple(scout_bot, REPO=root, MEMDIR=root, METRICS_DIR=root / "metrics",
                                     game_alive=lambda: None), \
                    mock.patch.dict(os.environ, {ol.LOG_ENV: str(log), "MP_OLLAMA_PS_LEDGER": str(root / "ps.jsonl")}), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, scout_bot.weekly_report(post=False))
            text = next((root / "reports").glob("*.md")).read_text(encoding="utf-8")
            self.assertTrue((root / "metrics" / "model_loads_hourly.json").is_file())
        self.assertIn("- model load rate: n/a (no /api/ps ledger)\n- model loads (Ollama): 40 in 1 h measured, 40.0/h average, peak 40/h", text)
        self.assertIn("**ALERT: model loads above 30/h in 1 h (disk thrash signature)**\n- voice:", text)  # our lines sit between the sampled rate and the voice rates
        self.assertNotIn("sha256", text)
        self.assertNotIn(A[:12], text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
