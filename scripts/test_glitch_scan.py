#!/usr/bin/env python3
"""Tests for scripts/glitch_scan.py — one fixture per glitch class + clean negatives.

Run: python -m pytest -q scripts/test_glitch_scan.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import glitch_scan as gs

SCRIPT = Path(__file__).resolve().parent / "glitch_scan.py"


class GlitchScanRules(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def write(self, name, text):
        p = self.td / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def rules(self, text, name="x.log"):
        return [r for _, r, _ in gs.scan_file(self.write(name, text))]

    def test_traceback_and_exception_banner(self):
        self.assertEqual(["traceback"], self.rules("ok\nTraceback (most recent call last):\n  File x\n"))
        self.assertEqual(["traceback"], self.rules("Exception in thread main java.lang.NullPointerException\n"))
        self.assertEqual([], self.rules("nothing wrong here, a normal line\n"))

    def test_spawn_failed_row(self):
        self.assertEqual(["spawn_failed"], self.rules("QUORUM_SPAWN -> kanban:SPAWN_FAILED t_abc\n"))
        self.assertEqual([], self.rules("QUORUM_SPAWN -> kanban:SPAWNED t_abc\n"))

    def test_json_broken_file_and_jsonl_line(self):
        self.assertEqual(["json_broken"], self.rules('{"a": 1', name="bad.json"))
        self.assertEqual([], self.rules('{"a": 1}', name="good.json"))
        lines = '{"ok": true}\n{broken\n{"also": "fine"}\n'
        got = gs.scan_file(self.write("mixed.jsonl", lines))
        self.assertEqual([2], [no for no, r, _ in got if r == "json_broken"])

    def test_ok_without_card_ledger_signature(self):
        rows = "\n".join([
            json.dumps({"ts": 1, "ok": True, "error": None, "kanban_card_id": "t_1234"}),
            json.dumps({"ts": 2, "ok": True, "error": None, "kanban_card_id": None}),
            json.dumps({"ts": 3, "ok": True, "error": "boom", "kanban_card_id": None}),
            json.dumps({"ts": 4, "ok": True, "kanban_card_id": None}),
        ]) + "\n"
        got = gs.scan_file(self.write("ledger.jsonl", rows))
        self.assertEqual([2, 4], [no for no, r, _ in got if r == "ok_without_card"])

    def test_nan_inf_in_artifacts(self):
        self.assertEqual(["nan_inf"], self.rules("score=NaN\n", name="metrics.txt"))
        self.assertEqual(["nan_inf"], self.rules("x = -Infinity\n", name="metrics.out"))
        self.assertEqual([], self.rules("an infinite loop in prose is fine without digits\n2.0\n", name="notes.md"))

    def test_repeated_line_threshold(self):
        spam = "the exact same line repeated forever\n"
        self.assertEqual(["repeated_line"], self.rules(spam * gs.REPEATED_MIN, name="loop.log"))
        self.assertEqual([], self.rules(spam * (gs.REPEATED_MIN - 1), name="loop.log"))
        self.assertEqual([], self.rules("x\n" * 100, name="short.log"))  # trivial lines ignored

    def test_collect_walks_tree_and_reports_missing(self):
        self.write("sub/a.log", "Traceback (most recent call last):\n")
        self.write("sub/skip.bin", "Traceback ignored by suffix\n")
        findings, scanned, missing = gs.collect(["sub", "nope"], base_dir=self.td)
        self.assertEqual(1, scanned)
        self.assertEqual(1, len(findings))
        self.assertEqual("sub/a.log", findings[0][0])
        self.assertEqual(1, len(missing))

    def test_cli_exit_codes_and_summary(self):
        self.write("clean.log", "all good\n")
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.td)], capture_output=True, text=True)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("SUMMARY: findings=0", r.stdout)
        self.write("dirty.log", "SPAWN_FAILED here\n")
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.td)], capture_output=True, text=True)
        self.assertEqual(1, r.returncode)
        self.assertIn("spawn_failed", r.stdout)
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.td / "missing")], capture_output=True, text=True)
        self.assertEqual(2, r.returncode)

    def test_scan_file_never_raises_on_binary(self):
        p = self.td / "bin.log"
        p.write_bytes(b"\x00\xff\xfe trace\x80" * 50)
        self.assertIsInstance(gs.scan_file(p), list)


class MutationBoundaryTests(unittest.TestCase):
    """Survivors L62/L64/L68 in _ok_without_card."""

    def test_ok_without_card_rejects_non_dict_and_missing_key(self):
        self.assertFalse(gs._ok_without_card("just a string"))
        self.assertFalse(gs._ok_without_card([1, 2]))
        self.assertFalse(gs._ok_without_card({"ok": True, "error": None}))   # no kanban_card_id key

    def test_ok_without_card_nullish_error_strings(self):
        for err in (None, "", "none", "None", "null", " NULL "):
            self.assertTrue(gs._ok_without_card({"kanban_card_id": None, "error": err}), err)
        for err in ("boom", "timeout", "1"):
            self.assertFalse(gs._ok_without_card({"kanban_card_id": None, "error": err}), err)


if __name__ == "__main__":
    unittest.main()
