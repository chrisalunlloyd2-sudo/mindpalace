#!/usr/bin/env python3
"""Tests for the private-name freshness rule in tools/outbound_gate.py (#472).

The sweep's latest.json is the list of private repo names the gate keeps out of public posts. A list that stopped being
refreshed protects less every day, so a public (github) post is held when that list is older than the limit.
The refusal is one finding in the gate's usual shape (category, severity, rule, line, preview, length) and names the stale
input, its age and the limit. Hand-written lists (env var, config file) carry no date and are never judged.
Zero network. Pure file and date logic.
"""
import contextlib
import datetime
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import outbound_gate as og

TODAY = datetime.date(2026, 12, 29)
SCHEMA_KEYS = {"category", "severity", "rule", "line", "preview", "length"}
ENV_KEYS = (og.PRIVATE_REPOS_ENV, og.NAMES_MAX_AGE_ENV, "MINDPALACE_BUMP_JOURNAL", "MINDPALACE_BUMP_CHANNEL",
            "MINDPALACE_BUMP_TARGET", "MINDPALACE_OUTREACH_APPROVALS")


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}

        def restore():
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v
        self.addCleanup(restore)
        self.sweep = self.dir / "latest.json"
        self.config = self.dir / "config_private_repos.json"
        for name, val in (("DEFAULT_PRIVATE_REPOS_JSON", self.sweep), ("CONFIG_PRIVATE_REPOS", self.config),
                          ("_today", lambda: TODAY)):
            p = mock.patch.object(og, name, val)
            p.start()
            self.addCleanup(p.stop)
        os.environ["MINDPALACE_BUMP_JOURNAL"] = str(self.dir / "bump.json")
        os.environ["MINDPALACE_OUTREACH_APPROVALS"] = str(self.dir / "approvals.json")

    def days_old(self, n):
        return (TODAY - datetime.timedelta(days=n)).isoformat()

    def write_sweep(self, generated="__none__", items=None):
        d = {"repos": 2, "items": items if items is not None else
             [{"repo": "Ghost-Private", "private": True}, {"repo": "open-one", "private": False}]}
        if generated != "__none__":
            d["generated"] = generated
        self.sweep.write_text(json.dumps(d), encoding="utf-8")

    def run_cli(self, channel="github-issue"):
        draft = self.dir / "d.md"
        draft.write_text("## Draft 1 (n)\nTo: t@e.com\nSubject: s\nBody:\nA plain note about the weather today.\n", encoding="utf-8")
        argv = ["outbound_gate.py", str(draft), "--json", "--channel", channel, "--target", "#1"]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = og.main(argv)
        return rc, json.loads(buf.getvalue())[0]["findings"]


class FreshnessRule(Base):
    def test_a_list_made_today_is_fresh(self):
        self.write_sweep(self.days_old(0))
        self.assertIsNone(og.private_names_freshness())

    def test_exactly_at_the_limit_is_still_fresh(self):
        self.write_sweep(self.days_old(7))
        self.assertIsNone(og.private_names_freshness())

    def test_one_day_over_the_limit_is_refused(self):
        self.write_sweep(self.days_old(8))
        self.assertIsNotNone(og.private_names_freshness())

    def test_the_finding_has_exactly_the_gate_schema(self):
        self.write_sweep(self.days_old(9))
        f = og.private_names_freshness()
        self.assertEqual(SCHEMA_KEYS, set(f))
        self.assertEqual(("private_repo", "blocker", "private-names-stale", 1), (f["category"], f["severity"], f["rule"], f["line"]))
        self.assertEqual(len(f["preview"]), f["length"])

    def test_the_refusal_names_the_input_its_age_and_the_limit(self):
        self.write_sweep(self.days_old(9))
        p = og.private_names_freshness()["preview"]
        self.assertEqual("REFUSED class=stale-input input=latest.json age=9d threshold=7d generated=2026-12-20", p)

    def test_a_list_with_no_date_is_refused(self):
        self.write_sweep()
        p = og.private_names_freshness()["preview"]
        self.assertIn("age=undated", p)
        self.assertIn("generated=none", p)

    def test_a_date_that_cannot_be_read_is_refused(self):
        self.write_sweep("not-a-date")
        self.assertIn("age=undated", og.private_names_freshness()["preview"])

    def test_a_list_dated_in_the_future_is_refused(self):
        self.write_sweep((TODAY + datetime.timedelta(days=1)).isoformat())
        self.assertIn("age=future", og.private_names_freshness()["preview"])

    def test_the_limit_can_be_changed_by_env_and_a_bad_value_falls_back_to_seven(self):
        self.write_sweep(self.days_old(2))
        os.environ[og.NAMES_MAX_AGE_ENV] = "1"
        self.assertIn("threshold=1d", og.private_names_freshness()["preview"])
        for bad in ("abc", "-3", ""):
            os.environ[og.NAMES_MAX_AGE_ENV] = bad
            self.assertIsNone(og.private_names_freshness(), "bad value %r must fall back to 7 days" % bad)

    def test_the_default_limit_is_seven_days(self):
        self.assertEqual(7, og.NAMES_MAX_AGE_DAYS)


class WhereTheRuleDoesNotApply(Base):
    def test_an_env_list_is_never_judged_by_age(self):
        self.write_sweep(self.days_old(40))
        os.environ[og.PRIVATE_REPOS_ENV] = "zz-fixture-private"
        self.assertIsNone(og.private_names_freshness())

    def test_a_config_file_list_is_never_judged_by_age(self):
        self.write_sweep(self.days_old(40))
        self.config.write_text(json.dumps({"items": [{"repo": "cfg-private", "private": True}]}), encoding="utf-8")
        self.assertIsNone(og.private_names_freshness())

    def test_no_list_at_all_is_left_to_the_existing_rule(self):
        self.assertFalse(self.sweep.exists())
        self.assertIsNone(og.private_names_freshness())
        self.assertEqual([], og.private_repo_names())

    def test_a_stale_list_still_supplies_its_names_to_the_scan(self):
        self.write_sweep(self.days_old(40))
        self.assertEqual(["ghost-private"], og.private_repo_names())


class ThroughTheCommandLine(Base):
    def test_a_github_post_is_held_when_the_list_is_stale(self):
        self.write_sweep(self.days_old(9))
        rc, findings = self.run_cli("github-issue")
        self.assertEqual(1, rc)
        self.assertIn("private-names-stale", [f["rule"] for f in findings])

    def test_a_github_post_is_not_held_for_age_when_the_list_is_fresh(self):
        self.write_sweep(self.days_old(1))
        rc, findings = self.run_cli("github-issue")
        self.assertNotIn("private-names-stale", [f["rule"] for f in findings])

    def test_an_email_is_not_held_for_age(self):
        self.write_sweep(self.days_old(40))
        rc, findings = self.run_cli("email")
        self.assertNotIn("private-names-stale", [f["rule"] for f in findings])


if __name__ == "__main__":
    unittest.main()
