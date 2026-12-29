#!/usr/bin/env python3
"""Tests for scripts/repo_sweep.py's shrink stop (#472 step C): the nightly sweep must not replace latest.json with a list that
has more than 10% fewer private repos, because that list is what the public-channel guard learns its private names from.
A GH_TOKEN in the environment outranks the owner's login, and a limited token sees fewer repos.

Run from the repo root:  python -m unittest scripts.test_repo_sweep
No network, no GitHub token: gh_list_repos is replaced, and every file goes to a temporary folder.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import repo_sweep as rs


def repos(private, public=3):
    out = [{"name": "p%d" % i, "private": True, "open_issues_count": 0, "pushed_at": "2026-12-01T00:00:00Z"} for i in range(private)]
    out += [{"name": "q%d" % i, "private": False, "open_issues_count": 1, "pushed_at": "2026-12-01T00:00:00Z"} for i in range(public)]
    return out


class ShrinkStop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.latest = self.d / "latest.json"

    def run_sweep(self, raw):
        with mock.patch.object(rs, "gh_list_repos", return_value=raw):
            return rs.sweep("tok", out_dir=str(self.d))

    def seed(self, private):
        """A previous sweep on disk with this many private repos."""
        self.run_sweep(repos(private))
        return self.latest.read_bytes()

    # ---- the rule ----
    def test_rule_is_exact_at_ten_percent(self):
        self.assertFalse(rs.shrink_stops(100, 90), "a drop of exactly 10% passes")
        self.assertTrue(rs.shrink_stops(100, 89), "11% stops")
        self.assertFalse(rs.shrink_stops(125, 113), "12 of 125 is 9.6%")
        self.assertTrue(rs.shrink_stops(125, 112), "13 of 125 is 10.4%")
        self.assertFalse(rs.shrink_stops(100, 150), "growth never stops")
        self.assertFalse(rs.shrink_stops(0, 0), "no private repos on disk: no baseline")
        self.assertTrue(rs.shrink_stops(5, 0), "all private repos vanishing stops")

    def test_only_private_repos_count(self):
        self.assertEqual(rs.private_count([{"private": True}, {"private": False}, {}, "x", None, {"private": 1}]), 2)

    # ---- the files ----
    def test_first_run_writes_both_files(self):
        recs = self.run_sweep(repos(10))
        self.assertEqual(len(recs), 13)
        self.assertTrue(self.latest.exists())
        self.assertEqual(len(list(self.d.glob("sweep_*.json"))), 1)
        self.assertFalse(list(self.d.glob("*.tmp")), "no temporary file may be left behind")

    def test_exactly_ten_percent_fewer_private_repos_is_accepted(self):
        self.seed(100)
        self.run_sweep(repos(90))
        self.assertEqual(rs.private_count(json.loads(self.latest.read_text(encoding="utf-8"))["items"]), 90)

    def test_eleven_percent_fewer_keeps_latest_unchanged_and_saves_the_rejected_list(self):
        before = self.seed(100)
        with self.assertRaises(rs.ShrinkStop) as cm:
            self.run_sweep(repos(89))
        self.assertEqual(self.latest.read_bytes(), before, "latest.json must be byte-for-byte what it was")
        self.assertIn("fell from 100 to 89", str(cm.exception))
        rejected = list(self.d.glob("rejected_sweep_*.json"))
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rs.private_count(json.loads(rejected[0].read_text(encoding="utf-8"))["items"]), 89)
        self.assertEqual(len(list(self.d.glob("sweep_*.json"))), 1, "the rejected list must not look like a sweep file (sweep_*.json is what the game reads)")

    def test_a_corrupt_old_file_is_replaced_not_trusted(self):
        self.latest.write_text("{not json", encoding="utf-8")
        self.run_sweep(repos(4))
        self.assertEqual(rs.private_count(json.loads(self.latest.read_text(encoding="utf-8"))["items"]), 4)

    def test_a_crash_while_replacing_leaves_the_old_file_whole(self):
        before = self.seed(10)
        with mock.patch.object(rs.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.run_sweep(repos(12))
        self.assertEqual(self.latest.read_bytes(), before)
        json.loads(self.latest.read_text(encoding="utf-8"))

    # ---- the command line ----
    def test_main_exits_2_on_a_shrink_and_0_otherwise(self):
        self.seed(100)
        with mock.patch.object(rs, "load_token", return_value="tok"), mock.patch.object(sys, "argv", ["repo_sweep.py", "--out", str(self.d)]):
            with mock.patch.object(rs, "gh_list_repos", return_value=repos(50)):
                self.assertEqual(rs.main(), 2)
            with mock.patch.object(rs, "gh_list_repos", return_value=repos(95)):
                self.assertEqual(rs.main(), 0)


if __name__ == "__main__":
    unittest.main()
