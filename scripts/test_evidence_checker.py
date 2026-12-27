#!/usr/bin/env python3
"""Tests for scripts/evidence_checker.py — mutation-harness boundary layer.

The property fuzz only calls validate_evidence(repo_dir=None), so the git
check, the strict default and the _field/_status helpers were invisible to it
(mutation score 0/10 before this file). Each case here pins one of those.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import evidence_checker as ec

GOOD_CARD = {
    "status": "complete",
    "evidence": {"commit": "abc1234", "build": "ok",
                 "selftest": "12 passed, 0 failed", "e2e": "green"},
}


class EvidenceCheckerMutationTests(unittest.TestCase):
    def test_field_and_status_helpers(self):
        self.assertEqual("status", ec._field({"status": "x"}, "status", "state"))
        self.assertEqual("state", ec._field({"state": "x"}, "status", "state"))
        self.assertEqual("complete", ec._status({"status": " Complete "}))
        self.assertEqual("", ec._status({}))

    def test_commit_exists_locally_quiet_git_check(self):
        seen = {}

        class R:
            def __init__(self, rc):
                self.returncode = rc

        def fake_run(args, **kw):
            seen["args"] = args
            seen.update(kw)
            return R(0 if "cat-file" in args else 1)

        orig = ec.subprocess.run
        ec.subprocess.run = fake_run
        try:
            self.assertTrue(ec.commit_exists_locally("abc1234", "."))
            self.assertTrue(seen.get("capture_output"))
            ec.subprocess.run = lambda args, **kw: R(1)
            self.assertFalse(ec.commit_exists_locally("abc1234", "."))
        finally:
            ec.subprocess.run = orig

    def test_strict_default_is_off_and_strict_true_flags_unverifiable(self):
        orig = ec.commit_exists_locally
        ec.commit_exists_locally = lambda c, r: None
        try:
            ok, reasons = ec.validate_evidence(GOOD_CARD, repo_dir=".")
            self.assertEqual((True, []), (ok, reasons))
            ok2, reasons2 = ec.validate_evidence(GOOD_CARD, repo_dir=".", strict=True)
            self.assertFalse(ok2)
            self.assertIn("could not be verified", reasons2[0])
        finally:
            ec.commit_exists_locally = orig

    def test_non_complete_card_is_not_gated(self):
        self.assertEqual((True, []), ec.validate_evidence({"status": "claimed"}))
        self.assertEqual((True, []), ec.validate_evidence({}))

    def test_complete_without_evidence_object_fails(self):
        ok, reasons = ec.validate_evidence({"status": "complete"})
        self.assertFalse(ok)
        self.assertIn("no 'evidence' object present", reasons[0])

    def test_blank_fields_are_reported_and_valid_card_passes(self):
        ok, reasons = ec.validate_evidence(GOOD_CARD)
        self.assertEqual((True, []), (ok, reasons))
        bad = {"status": "complete", "evidence": dict(GOOD_CARD["evidence"], commit="   ")}
        ok, reasons = ec.validate_evidence(bad)
        self.assertFalse(ok)
        self.assertEqual(["evidence.commit missing or empty"], reasons)
        with tempfile.TemporaryDirectory() as td:
            ok, reasons = ec.validate_evidence(bad, repo_dir=td)
            self.assertFalse(ok)
            self.assertEqual(["evidence.commit missing or empty"], reasons)

    def test_bad_commit_shape_is_reported(self):
        bad = {"status": "complete", "evidence": dict(GOOD_CARD["evidence"], commit="not-a-sha")}
        ok, reasons = ec.validate_evidence(bad)
        self.assertFalse(ok)
        self.assertTrue(any("doesn't look like a git sha" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
