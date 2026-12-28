#!/usr/bin/env python3
"""Tests for scripts/voice_rates.py — weekly refusal/echo rates (#501)."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.voice_rates import voice_rate_line, voice_rates


def _db(path, rows):
    """rows: [(ts, category, event)]"""
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE events (ts INTEGER, category TEXT, event TEXT)")
    c.executemany("INSERT INTO events (ts, category, event) VALUES (?,?,?)", rows)
    c.commit()
    c.close()


class VoiceRatesTests(unittest.TestCase):
    def test_counts_and_rates_over_window(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "telemetry.db"
            _db(str(p), [
                (101, "chat", "reply"), (150, "chat", "refusal"),
                (200, "chat", "reply"), (210, "chat", "echo"),
                (250, "chat", "reply"), (260, "chat", "echo"),
                (99, "chat", "refusal"),                    # before the window
                (120, "quorum", "APPROVED"), (130, "agent", "cycle"),
            ])
            v = voice_rates(str(p), 100)
            self.assertEqual(3, v["replies"])
            self.assertEqual(2, v["echoes"])
            self.assertEqual(1, v["refusals"])
            self.assertAlmostEqual(1 / 3.0, v["refusal_rate"])
            self.assertAlmostEqual(2 / 3.0, v["echo_rate"])
            self.assertIn("3 replies, 1 refusals (33%)", voice_rate_line(v))
            self.assertIn("2 echoes (67%)", voice_rate_line(v))

    def test_no_replies_gives_none_rates_and_na_line(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "telemetry.db"
            _db(str(p), [(120, "chat", "echo")])
            v = voice_rates(str(p), 100)
            self.assertEqual(0, v["replies"])
            self.assertIsNone(v["refusal_rate"])
            self.assertIsNone(v["echo_rate"])
            self.assertIn("0 guide replies", voice_rate_line(v))
            self.assertIn("n/a", voice_rate_line(v))

    def test_missing_or_broken_db_is_all_zeros(self):
        with tempfile.TemporaryDirectory() as d:
            v = voice_rates(str(Path(d) / "absent.db"), 100)
            self.assertEqual({"replies": 0, "echoes": 0, "refusals": 0,
                              "refusal_rate": None, "echo_rate": None}, v)
            bad = Path(d) / "bad.db"
            bad.write_text("not a database", encoding="utf-8")
            self.assertEqual(0, voice_rates(str(bad), 100)["replies"])

    def test_non_chat_categories_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "telemetry.db"
            _db(str(p), [(200, "chat", "reply"), (210, "quorum", "refusal"),
                         (220, "chat", "refusal"), (230, "system", "echo")])
            v = voice_rates(str(p), 100)
            self.assertEqual(1, v["refusals"])
            self.assertEqual(0, v["echoes"])


if __name__ == "__main__":
    unittest.main()
