#!/usr/bin/env python3
"""Chaos / fault-injection tests — what the gates do when the world misbehaves.

Each test injects one concrete fault (corrupt JSON, undecodable bytes, missing
tree, failing os.replace, oversize payload, non-object card JSON) and asserts
the documented contract: fail closed OR degrade gracefully, never crash and
never silently report success.

Run: python -m pytest -q scripts/test_chaos.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import evidence_checker as ec
from scripts import secret_sweep as ss
from scripts import usb_restore_test as urt
from scripts import weather_pull as wp
from tools import outbound_gate as og


class CorruptInputChaos(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.get(og.PRIVATE_REPOS_ENV)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(og.PRIVATE_REPOS_ENV, None)
        else:
            os.environ[og.PRIVATE_REPOS_ENV] = self._saved

    def test_private_repo_names_survives_corrupt_json(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "latest.json"
            os.environ[og.PRIVATE_REPOS_ENV] = str(bad)
            # isolate the fallback chain (real sweep file / config) from the test
            with mock.patch.object(og, "DEFAULT_PRIVATE_REPOS_JSON", Path(td) / "none1.json"), \
                 mock.patch.object(og, "CONFIG_PRIVATE_REPOS", Path(td) / "none2.json"):
                bad.write_text("{not json at all", encoding="utf-8")
                self.assertEqual([], og.private_repo_names())
                bad.write_text("null", encoding="utf-8")
                self.assertEqual([], og.private_repo_names())
                bad.write_text('{"items": [{"repo": "ok-priv", "private": true}, {"repo": "pub", "private": false}, "plain-name"]}',
                               encoding="utf-8")
                self.assertEqual(["ok-priv", "plain-name"], og.private_repo_names())

    def test_secret_sweep_scan_file_undecodable_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "binary.md"
            p.write_bytes(b"\xff\xfe\x00garbage\x80\x81" * 40)
            res = ss.scan_file(p)
            self.assertIsInstance(res, list)
            self.assertIsNone(ss.scan_file(Path(td) / "nope.md"))

    def test_evidence_checker_corrupt_card_json_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "TASK_bad.json"
            p.write_text("{broken", encoding="utf-8")
            ok, reasons = ec.check_card(p)
            self.assertFalse(ok)
            self.assertTrue(any("could not parse" in r for r in reasons))
            p.write_text("[]", encoding="utf-8")
            ok, reasons = ec.check_card(p)
            self.assertFalse(ok)
            self.assertTrue(any("must be an object" in r for r in reasons))


class WeatherChaos(unittest.TestCase):
    def test_write_atomic_no_tmp_left_and_old_content_kept_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "live_weather.json"
            wp.write_atomic(out, '{"weather": "CLEAR"}')
            self.assertEqual('{"weather": "CLEAR"}', out.read_text(encoding="utf-8"))
            with mock.patch.object(wp.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    wp.write_atomic(out, '{"weather": "SNOW"}')
            self.assertEqual('{"weather": "CLEAR"}', out.read_text(encoding="utf-8"))
            self.assertEqual([], sorted(p.name for p in Path(td).iterdir() if p.name.endswith(".tmp")))

    def test_encode_rejects_oversize_record(self):
        rec = {"weather": "SNOW" * 2000, "ts": 1, "intensity": 0.5}
        with self.assertRaises(wp.PullError):
            wp.encode(rec)


class RestoreChaos(unittest.TestCase):
    def test_missing_usb_tree_returns_false_not_raises(self):
        with tempfile.TemporaryDirectory() as td:
            ok, msg = urt.run(Path(td) / "no-such-usb", None)
            self.assertFalse(ok)
            self.assertTrue(msg)

    def test_sqlite_ok_rejects_garbage_and_empty(self):
        with tempfile.TemporaryDirectory() as td:
            g = Path(td) / "garbage.db"
            g.write_bytes(b"not a database at all")
            self.assertEqual("bad sqlite magic", urt.sqlite_ok(g))
            e = Path(td) / "empty.db"
            e.write_bytes(b"")
            self.assertEqual("bad sqlite magic", urt.sqlite_ok(e))
            miss = urt.sqlite_ok(Path(td) / "missing.db")
            self.assertTrue(miss.startswith("unreadable:"))

    def test_sqlite_ok_accepts_real_db_and_catches_truncation(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "real.db"
            con = sqlite3.connect(p)
            con.execute("create table t(x)")
            con.execute("insert into t values (1)")
            con.commit()
            con.close()
            self.assertEqual("", urt.sqlite_ok(p))
            # truncate the middle -> magic still fine, the sqlite layer must complain
            raw = p.read_bytes()
            p.write_bytes(raw[:16] + b"\x00" * (len(raw) - 16))
            res = urt.sqlite_ok(p)
            self.assertTrue(res.startswith("sqlite open") or "quick_check" in res, res)


if __name__ == "__main__":
    unittest.main()
