#!/usr/bin/env python3
"""Tests for the weekly report's git pulse (#509): an unreadable git log must say so, never read as 0 commits.

No git, no network: the subprocess runner is a stub.  Run with:  python -m unittest scripts.test_scout_git_pulse
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scout_bot  # noqa: E402

TODAY = datetime(2026, 12, 29, 6, 30, 0)


def ran(stdout="", returncode=0, stderr=""):
    def run(cmd, **kw):
        run.cmd, run.kw = cmd, kw
        return SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)
    return run


def raising(exc):
    def run(cmd, **kw):
        raise exc
    return run


def pulse(run):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = scout_bot.git_pulse(TODAY, run=run)
    return res, buf.getvalue()


class GitPulse(unittest.TestCase):
    def test_counts_the_commit_lines_git_printed(self):
        (n, why), out = pulse(ran("a1 one\nb2 two\nc3 three\n"))
        self.assertEqual((3, ""), (n, why))
        self.assertEqual("", out, "a good read prints nothing")

    def test_a_real_zero_stays_a_zero(self):
        (n, why), _ = pulse(ran(""))
        self.assertEqual((0, ""), (n, why))

    def test_it_asks_git_for_the_seven_day_window(self):
        run = ran("a1 x\n")
        pulse(run)
        self.assertIn("--since=2026-12-22", run.cmd)
        self.assertEqual(30, run.kw["timeout"])

    def test_a_timeout_is_unreadable_not_zero_and_is_printed(self):
        (n, why), out = pulse(raising(subprocess.TimeoutExpired(["git"], 30)))
        self.assertIsNone(n)
        self.assertIn("timed out after 30 s", why)
        self.assertIn("git log unreadable", out)
        self.assertIn("timed out after 30 s", out)

    def test_a_nonzero_exit_is_unreadable_and_its_output_is_not_counted(self):
        (n, why), out = pulse(ran(stdout="fatal-ish line\nsecond line\n", returncode=128, stderr="fatal: dubious ownership"))
        self.assertIsNone(n, "two stdout lines on a failed run must not become 2 commits")
        self.assertIn("exit code 128", why)
        self.assertIn("exit code 128", out)

    def test_git_missing_from_the_path_is_unreadable(self):
        (n, why), out = pulse(raising(FileNotFoundError(2, "No such file", "git")))
        self.assertIsNone(n)
        self.assertIn("git not found", why)

    def test_any_other_error_names_only_its_class(self):
        (n, why), out = pulse(raising(OSError(5, r"disk error at C:\Users\someone\secret\path")))
        self.assertIsNone(n)
        self.assertIn("OSError", why)
        self.assertNotIn("someone", why + out, "the reason goes into a public report: no paths, no message text")

    def test_stderr_text_never_reaches_the_reason(self):
        (n, why), out = pulse(ran(returncode=128, stderr=r"fatal: C:\Users\someone\repo is not safe"))
        self.assertNotIn("someone", why + out)


class Line(unittest.TestCase):
    def test_a_known_count_renders_as_before(self):
        self.assertEqual("- commits (7d): 51", scout_bot.commits_line(51, ""))
        self.assertEqual("- commits (7d): 0", scout_bot.commits_line(0, ""))

    def test_an_unreadable_count_renders_n_a_with_the_reason(self):
        self.assertEqual("- commits (7d): n/a (git log timed out after 30 s)", scout_bot.commits_line(None, "git log timed out after 30 s"))

    def test_the_report_body_uses_the_line_helper(self):
        src = (Path(__file__).resolve().parent / "scout_bot.py").read_text(encoding="utf-8")
        self.assertIn("commits_line(commits, commits_why)", src)
        self.assertNotIn('f"- commits (7d): {commits}\\n"', src, "the old unconditional line must be gone")


class ReportEndToEnd(unittest.TestCase):
    """weekly_report() itself, in a temp folder (REPO, MEMDIR and METRICS_DIR patched): the line that reaches the report file."""

    def report(self, pulse_result):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "reports").mkdir()
            with mock.patch.object(scout_bot, "REPO", td), mock.patch.object(scout_bot, "MEMDIR", td), \
                    mock.patch.object(scout_bot, "METRICS_DIR", td / "m"), \
                    mock.patch.object(scout_bot, "game_alive", lambda: None), \
                    mock.patch.object(scout_bot, "model_load_lines", lambda now=None: "- model loads: stub"), \
                    mock.patch.object(scout_bot, "model_load_rate", lambda: None), \
                    mock.patch.object(scout_bot, "thrash_alert_line", lambda r: "- thrash: stub"), \
                    mock.patch.object(scout_bot, "git_pulse", lambda today, **k: pulse_result):
                with contextlib.redirect_stdout(io.StringIO()):
                    scout_bot.weekly_report(post=False)
                files = list((td / "reports").glob("*.md"))
                self.assertEqual(1, len(files))
                return files[0].read_text(encoding="utf-8")

    def test_an_unreadable_git_log_reaches_the_report_as_n_a(self):
        body = self.report((None, "git log timed out after 30 s"))
        self.assertIn("- commits (7d): n/a (git log timed out after 30 s)", body)
        self.assertNotIn("- commits (7d): 0", body)

    def test_a_good_read_is_unchanged_in_the_report(self):
        body = self.report((51, ""))
        self.assertIn("- commits (7d): 51\n", body)

    def test_no_pushes_line_is_invented(self):
        self.assertNotIn("pushes (7d)", self.report((3, "")))


class Docstring(unittest.TestCase):
    def test_the_report_does_not_promise_pushes_it_cannot_count(self):
        doc = scout_bot.weekly_report.__doc__
        self.assertNotIn("commits/pushes", doc)
        self.assertIn("pushes", doc, "say why pushes are absent, so the next reader does not re-add them")


if __name__ == "__main__":
    unittest.main()
