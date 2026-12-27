#!/usr/bin/env python3
"""Tests for scripts/glitch_watch.py — the incremental glitch watchdog."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import glitch_watch as gw

SCRIPT = Path(__file__).resolve().parent / "glitch_watch.py"
REPEAT = "loop line padding text\n"


class GlitchWatchTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)
        self.state = self.base / "state.json"
        self.reports = self.base / "reports"
        self.reports.mkdir()

    def tearDown(self):
        self._td.cleanup()

    def watch(self, **kw):
        return gw.watch(["reports"], base_dir=self.base, state_path=self.state, **kw)

    def append(self, name, text):
        p = self.reports / name
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write(text)
        return p

    def test_baseline_silent_then_new_line_reported(self):
        (self.reports / "a.log").write_text("ok\nSPAWN_FAILED old\n", encoding="utf-8")
        f, files, changed, _ = self.watch()
        self.assertEqual([], f)
        self.assertEqual(1, files)
        self.append("a.log", "SPAWN_FAILED new\n")
        f, _, changed, _ = self.watch()
        self.assertEqual(1, len(f))
        disp, no, rule, detail = f[0]
        self.assertEqual(("reports/a.log", 3, "spawn_failed"), (disp, no, rule))
        self.assertIn("new", detail)
        self.assertEqual(1, changed)

    def test_partial_line_waits_for_newline(self):
        (self.reports / "p.log").write_text("", encoding="utf-8")
        self.watch()
        self.append("p.log", "SPAWN_FAILED x")
        self.assertEqual([], self.watch()[0])
        self.append("p.log", "\n")
        f = self.watch()[0]
        self.assertEqual(1, len(f))
        self.assertEqual((1, "spawn_failed"), (f[0][1], f[0][2]))

    def test_idempotent_second_run_silent(self):
        (self.reports / "i.log").write_text("seed\n", encoding="utf-8")
        self.watch()
        self.append("i.log", "SPAWN_FAILED once\n")
        self.assertEqual(1, len(self.watch()[0]))
        f, _, changed, _ = self.watch()
        self.assertEqual([], f)
        self.assertEqual(0, changed)

    def test_truncated_file_restarts_from_zero(self):
        (self.reports / "r.log").write_text("seed " * 40 + "\n", encoding="utf-8")
        self.watch()
        (self.reports / "r.log").write_text("SPAWN_FAILED rot\n", encoding="utf-8")
        f = self.watch()[0]
        self.assertEqual(1, len(f))
        self.assertEqual((1, "spawn_failed"), (f[0][1], f[0][2]))

    def test_repeated_line_detected_across_chunks(self):
        (self.reports / "rep.log").write_text("", encoding="utf-8")
        self.watch()
        self.append("rep.log", REPEAT * 20)
        self.assertEqual([], self.watch()[0])
        self.append("rep.log", REPEAT * 20)
        f = self.watch()[0]
        self.assertEqual(1, len(f))
        self.assertEqual((40, "repeated_line"), (f[0][1], f[0][2]))

    def test_json_broken_reported_once_and_on_rebreak(self):
        p = self.reports / "x.json"
        p.write_text("{}", encoding="utf-8")
        self.assertEqual([], self.watch()[0])
        p.write_text("{bad", encoding="utf-8")
        f = self.watch()[0]
        self.assertEqual(1, len(f))
        self.assertEqual((1, "json_broken"), (f[0][1], f[0][2]))
        self.assertEqual([], self.watch()[0])
        p.write_text("{}", encoding="utf-8")
        self.assertEqual([], self.watch()[0])
        p.write_text("{bad2", encoding="utf-8")
        self.assertEqual(1, len(self.watch()[0]))

    def test_from_start_reports_existing(self):
        (self.reports / "old.log").write_text("SPAWN_FAILED old1\n", encoding="utf-8")
        f = self.watch(from_start=True)[0]
        self.assertEqual(1, len(f))
        self.assertEqual((1, "spawn_failed"), (f[0][1], f[0][2]))

    def test_jsonl_ok_without_card_detected_incrementally(self):
        (self.reports / "l.jsonl").write_text("", encoding="utf-8")
        self.watch()
        row = json.dumps({"ok": True, "kanban_card_id": None, "error": None})
        self.append("l.jsonl", row + "\n")
        f = self.watch()[0]
        self.assertEqual(1, len(f))
        self.assertEqual((1, "ok_without_card"), (f[0][1], f[0][2]))

    def test_cli_silent_clean_then_exit1_then_exit2(self):
        (self.reports / "c.log").write_text("ok\n", encoding="utf-8")
        r0 = subprocess.run([sys.executable, str(SCRIPT), "--base", str(self.base),
                             "--state", str(self.state), "reports"],
                            capture_output=True, text=True)
        self.assertEqual(0, r0.returncode)
        self.assertEqual("", r0.stdout.strip())
        self.append("c.log", "SPAWN_FAILED cli\n")
        r1 = subprocess.run([sys.executable, str(SCRIPT), "--base", str(self.base),
                             "--state", str(self.state), "reports"],
                            capture_output=True, text=True)
        self.assertEqual(1, r1.returncode)
        self.assertIn("SUMMARY: new=1", r1.stdout)
        r2 = subprocess.run([sys.executable, str(SCRIPT), "--base", str(self.base),
                             "--state", str(self.state), "no_such_dir"],
                            capture_output=True, text=True)
        self.assertEqual(2, r2.returncode)


    def test_save_state_sorted_compact_and_rerunnable(self):
        st = self.base / "sub" / "deep" / "state.json"
        gw._save_state(st, {"b": 1, "a": 2})
        self.assertEqual('{"a":2,"b":1}', st.read_text(encoding="utf-8"))
        gw._save_state(st, {"b": 1, "a": 2})              # parent exists now: must not raise
        self.assertEqual('{"a":2,"b":1}', st.read_text(encoding="utf-8"))
        self.assertEqual([st], [x for x in st.parent.iterdir()])   # no leftover .tmp


if __name__ == "__main__":
    unittest.main()
