#!/usr/bin/env python3
"""Tests for scripts/extend_changelog.py (#457 tooling).

Covers: NOTABLE classification against the repo's real subject conventions,
EXCLUDE carve-outs, window-table sanity, and an end-to-end append/idempotency
run against a throwaway git repo (no network, no real repo mutation).
"""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "extend_changelog.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("extend_changelog_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ExtendChangelogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ec = load_tool()

    # ── classification (the #457 4th-recurrence root cause) ──────────────
    def test_lane_style_subjects_are_notable(self):
        for s in ("quorum: sanitize kanban spawn text",
                  "tools: finish_card.py + hermes_gate.py",
                  "tests: model pins, ollama capacity",
                  "reports: weekly self-report W50",
                  "docs/test: test_bot label fix (#462)"):
            self.assertTrue(self.ec.NOTABLE.search(s), s)
            self.assertFalse(self.ec.EXCLUDE.search(s), s)

    def test_old_style_subjects_still_notable(self):
        for s in ("feat(M-255): walk-in lab hall", "fix: doors open on Enter",
                  "perf(startup): cut the world-build freeze",
                  "MP-014: small profile law", "#464: water"):
            self.assertTrue(self.ec.NOTABLE.search(s), s)

    def test_bookkeeping_is_excluded_or_not_notable(self):
        for s in ("docs: reconcile weather sync",
                  "AGENTS.md: add rule 11",
                  "docs sync batch"):
            self.assertTrue(not self.ec.NOTABLE.search(s) or self.ec.EXCLUDE.search(s), s)

    # ── window table sanity ──────────────────────────────────────────────
    def test_windows_are_unique_and_ordered(self):
        markers = [w["marker"] for w in self.ec.WINDOWS]
        self.assertEqual(len(markers), len(set(markers)))
        sinces = [w["since"] for w in self.ec.WINDOWS]
        self.assertEqual(sorted(sinces), sinces)          # chronological
        for w in self.ec.WINDOWS:
            self.assertIsInstance(w["since"], str)
            self.assertRegex(w["since"], r"^\d{4}-\d{2}-\d{2}$")

    # ── end-to-end against a throwaway git repo ──────────────────────────
    def _git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo)] + list(args),
                              capture_output=True, text=True, check=True)

    def test_end_to_end_append_then_idempotent(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._git(repo, "init", "-q", "-b", "main")
            self._git(repo, "config", "user.email", "t@t")
            self._git(repo, "config", "user.name", "t")
            (repo / "CHANGELOG.md").write_text("# Changelog\n\nold lineage\n", encoding="utf-8")
            self._git(repo, "add", "CHANGELOG.md")
            self._git(repo, "commit", "-q", "-m", "docs: seed")
            self._git(repo, "commit", "-q", "--allow-empty", "-m",
                      "feat(999): notable thing for the window")

            r1 = subprocess.run([sys.executable, str(TOOL), "--repo", str(repo)],
                                capture_output=True, text=True)
            self.assertEqual(0, r1.returncode, r1.stderr)
            self.assertIn("appended window", r1.stdout)
            after = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
            # additive: old content still at the top, untouched
            self.assertTrue(after.startswith("# Changelog\n\nold lineage\n"))
            self.assertIn("notable thing for the window", after)
            # every marker now present
            for w in self.ec.WINDOWS:
                self.assertIn(w["marker"], after)

            # second run: no-op, byte-identical
            r2 = subprocess.run([sys.executable, str(TOOL), "--repo", str(repo)],
                                capture_output=True, text=True)
            self.assertEqual(0, r2.returncode, r2.stderr)
            self.assertIn("idempotent", r2.stdout.lower())
            self.assertEqual(after, (repo / "CHANGELOG.md").read_text(encoding="utf-8"))


class MutationBoundaryTests(unittest.TestCase):
    """Survivors L91/L107/L111: git() raises on failure, EXCLUDE beats NOTABLE,
    fix/perf subjects land under Fixed."""

    @classmethod
    def setUpClass(cls):
        cls.ec = load_tool()

    def _repo(self, td, *subjects):
        g = lambda *a: subprocess.run(["git", "-C", str(td)] + list(a), check=True, capture_output=True)
        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        for subj in subjects:
            g("commit", "-q", "--allow-empty", "-m", subj)

    def test_git_raises_when_directory_is_not_a_repo(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertRaises(subprocess.CalledProcessError, self.ec.git, td, ["status"])

    def test_exclude_subject_that_is_also_notable_is_skipped(self):
        # "fix:" is NOTABLE and "CHANGELOG" is EXCLUDE: exclude must win.
        self.assertTrue(self.ec.NOTABLE.search("fix: CHANGELOG sync"))
        self.assertTrue(self.ec.EXCLUDE.search("fix: CHANGELOG sync"))
        with tempfile.TemporaryDirectory() as td:
            self._repo(td, "fix: CHANGELOG sync")
            out = self.ec.generate_window(str(td), "2020-01-01", "t {head_date}", "<!-- m1 -->", "2026-12-25")
            self.assertEqual("", out)

    def test_fix_and_perf_subjects_land_under_fixed(self):
        with tempfile.TemporaryDirectory() as td:
            self._repo(td, "fix: one", "perf: two")
            out = self.ec.generate_window(str(td), "2020-01-01", "t {head_date}", "<!-- m1 -->", "2026-12-25")
            self.assertIn("### Fixed", out)
            self.assertIn("fix: one", out)
            self.assertIn("perf: two", out)
            self.assertNotIn("### Changed", out)


if __name__ == "__main__":
    unittest.main()
