#!/usr/bin/env python3
"""Metamorphic tests — relations that must hold across *related* inputs.

Enterprise idea: we don't know the expected finding list for arbitrary input,
but we know how it MUST change (or stay the same) when the input is transformed
(reordered, re-cased, re-numbered, scaled, renamed, prefixed with benign text).
A relation violation means a real bug even when no golden answer exists.

Run: python -m pytest -q scripts/test_metamorphic.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import extend_changelog as xc
from scripts import secret_sweep as ss
from scripts import usb_restore_test as urt
from scripts import weather_pull as wp
from tools.outbound_gate import _redact, scan_body


def sig(findings):
    """Order-insensitive signature of gate findings (category, rule) -> count."""
    out = {}
    for f in findings:
        k = (f["category"], f["rule"])
        out[k] = out.get(k, 0) + 1
    return out


class OutboundGateMetamorphic(unittest.TestCase):
    def setUp(self):
        self._saved = os.environ.pop("MINDPALACE_PRIVATE_REPOS", None)

    def tearDown(self):
        if self._saved is not None:
            os.environ["MINDPALACE_PRIVATE_REPOS"] = self._saved
        else:
            os.environ.pop("MINDPALACE_PRIVATE_REPOS", None)

    def test_benign_suffix_does_not_change_findings(self):
        core = "Hey team, please review the release notes for build 42."
        sig_a = sig(scan_body(core, "Release notes", "a@b.co"))
        for suffix in ("\n\nThanks,\nThe build bot", "\n\nPS: no action needed.", " " * 3):
            sig_b = sig(scan_body(core + suffix, "Release notes", "a@b.co"))
            self.assertEqual(sig_a, sig_b, repr(suffix))

    def test_private_name_case_position_and_boundary_invariance(self):
        os.environ["MINDPALACE_PRIVATE_REPOS"] = "secret-engine"
        # position (subject vs body) and case must not matter
        for subj, body in [("secret-engine", "clean body"), ("", "about Secret-Engine today"),
                           ("SECRET-ENGINE status", "x"), ("", "prefix secret-engine. suffix")]:
            hits = [f for f in scan_body(body, subj, "a@b.co") if f["rule"] == "private-repo-name"]
            self.assertTrue(hits, (subj, body))
        # a word boundary: the name inside a longer identifier is NOT the repo
        hits = [f for f in scan_body("about secret-engineer tools", "x", "a@b.co") if f["rule"] == "private-repo-name"]
        self.assertEqual([], hits)
        # removing the name removes the blocker (monotonicity in the trigger)
        os.environ["MINDPALACE_PRIVATE_REPOS"] = ""
        hits = [f for f in scan_body("about secret-engine today", "x", "a@b.co") if f["rule"] == "private-repo-name"]
        self.assertEqual([], hits)

    def test_redact_invariant_under_whitespace_padding(self):
        for s in ("ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "short", "  padded value  "):
            self.assertEqual(_redact(s), _redact("   " + s + "  "))


class SecretSweepMetamorphic(unittest.TestCase):
    def test_leading_blank_lines_shift_numbers_only(self):
        tok = "AKIA" + "ABCDEFGHIJKLMNOP"
        base = "intro\n" + tok + "\nend"
        f0 = ss.scan_text(base)
        for k in (1, 5, 12):
            fk = ss.scan_text("\n" * k + base)
            self.assertEqual([(ln + k, n, p) for ln, n, p in f0], fk)

    def test_allowlist_marker_toggles_finding(self):
        line = "token ghp_" + "B" * 36
        self.assertEqual(1, len(ss.scan_text(line)))
        self.assertEqual(0, len(ss.scan_text(line + " (example)")))
        self.assertEqual(0, len(ss.scan_text("placeholder: " + line)))

    def test_concatenation_matches_union_of_halves(self):
        a = "first " + "xoxb-" + "A" * 12
        b = "second " + "sk-" + "B" * 24 + "\nthird line"
        fa, fb = ss.scan_text(a), ss.scan_text(b)
        fab = ss.scan_text(a + "\n" + b)
        shifted_b = [(ln + 1, n, p) for ln, n, p in fb]
        self.assertEqual(sorted(fa + shifted_b), sorted(fab))


class WeatherMetamorphic(unittest.TestCase):
    def test_interval_doubling_halves_the_rate(self):
        now = 1_766_500_000
        snow = wp.build_record({"weather_code": 73, "interval": 900, "snowfall": 0.2}, now)
        snow2 = wp.build_record({"weather_code": 73, "interval": 1800, "snowfall": 0.2}, now)
        self.assertEqual("SNOW", snow["weather"])
        self.assertAlmostEqual(snow["intensity"] / 2.0, snow2["intensity"], places=2)
        rain = wp.build_record({"weather_code": 61, "interval": 900, "precipitation": 1.0}, now)
        rain2 = wp.build_record({"weather_code": 61, "interval": 1800, "precipitation": 1.0}, now)
        self.assertAlmostEqual(rain["intensity"] / 2.0, rain2["intensity"], places=2)

    def test_more_precipitation_never_decreases_intensity(self):
        now = 1_766_500_000
        prev = 0.0
        for p in (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 32.0):
            cur = wp.build_record({"weather_code": 61, "interval": 900, "precipitation": p}, now)
            self.assertGreaterEqual(cur["intensity"], prev, f"p={p}")
            prev = cur["intensity"]


class DigestAndChangelogMetamorphic(unittest.TestCase):
    def test_chunk_digest_path_invariance_and_edge_sensitivity(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "one.bin"
            b = Path(td) / "sub" / "two.bin"
            b.parent.mkdir()
            a.write_bytes(b"x" * (3 << 20))
            b.write_bytes(b"x" * (3 << 20))
            self.assertEqual(urt.chunk_digest(a), urt.chunk_digest(b))
            # flipping the very first or the very last byte must change the digest
            c = Path(td) / "flip.bin"
            c.write_bytes(b"y" + b"x" * ((3 << 20) - 1))
            self.assertNotEqual(urt.chunk_digest(a), urt.chunk_digest(c))
            d = Path(td) / "fliplast.bin"
            d.write_bytes(b"x" * ((3 << 20) - 1) + b"y")
            self.assertNotEqual(urt.chunk_digest(a), urt.chunk_digest(d))
            # documented limit: the 1 MiB chunks are a cheap truncation detector,
            # so a middle-byte flip of a >2 MiB file is NOT seen (kept as a
            # characterization test — change chunk_digest if that bar rises).
            e = Path(td) / "mid.bin"
            buf = bytearray(b"x" * (3 << 20))
            buf[1 << 20] = ord("z")
            e.write_bytes(bytes(buf))
            self.assertEqual(urt.chunk_digest(a), urt.chunk_digest(e))

    def test_changelog_notable_lane_prefix_relation(self):
        self.assertTrue(xc.NOTABLE.search("fix(#472): guard private names"))
        self.assertTrue(xc.NOTABLE.search("feat(ui): bloom slider"))
        self.assertTrue(xc.NOTABLE.search("quorum: sanitize spawn text"))
        self.assertTrue(xc.NOTABLE.search("docs/test: add property fuzz"))
        self.assertFalse(xc.NOTABLE.search("heartbeat: pick up bot reports"))
        self.assertIn("docs sync", "docs sync")
        self.assertTrue(xc.EXCLUDE.search("docs sync round 4"))


if __name__ == "__main__":
    unittest.main()
