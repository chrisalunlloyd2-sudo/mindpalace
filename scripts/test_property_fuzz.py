#!/usr/bin/env python3
"""Property + seeded-fuzz tests for the pure-Python gates (enterprise layer).

Strategy: seeded generators (deterministic; every failure message carries its
seed), properties not examples — totality (never raises on any input), range
invariants, detector soundness on generated positives, specificity on
generated negatives. No network, no writes outside tempfile dirs.

Run: python -m pytest -q scripts/test_property_fuzz.py
"""
import json
import math
import os
import random
import string
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import card_hygiene as ch
from scripts import evidence_checker as ec
from scripts import secret_sweep as ss
from scripts import weather_pull as wp
from tools.outbound_gate import MAX_BODY_CHARS, _redact, scan_body, shannon, verdict

SEED = 20261225


def rng(seed=SEED, tag=""):
    return random.Random(f"{seed}:{tag}")


def unicode_junk(r, n):
    """Random printable + control-ish + astral text (no lone surrogates: must encode)."""
    pools = [
        string.printable,
        "éüñ中文字🙂🚀\u200b\ufeff",
        "\n\t\r \"'`$\\/{}[]()<>:;,.!?-=+_#@%^&*~|",
    ]
    out = []
    for _ in range(n):
        pool = r.choice(pools)
        out.append(r.choice(pool))
    return "".join(out)


class OutboundGatePropertyTests(unittest.TestCase):
    def test_scan_body_total_on_seeded_unicode(self):
        r = rng(tag="og-total")
        for i in range(200):
            body = unicode_junk(r, r.randint(0, 220))
            subject = unicode_junk(r, r.randint(0, 30))
            to = r.choice(["", "a@b.co", "bad", "a@b.co; c@d.co"])
            f = scan_body(body, subject, to)
            self.assertIsInstance(f, list, f"seed i={i}")
            for x in f:
                self.assertEqual({"category", "severity", "rule", "line", "preview", "length"}, set(x), f"i={i}")
                self.assertIn(x["severity"], ("blocker", "warning"), f"i={i}")
                self.assertGreaterEqual(x["line"], 1, f"i={i}")

    def test_verdict_invariants_on_random_findings(self):
        r = rng(tag="verdict")
        for i in range(80):
            findings = [
                {"category": r.choice(["credential", "override", "private_repo", "advisory"]),
                 "severity": r.choice(["blocker", "warning"]), "rule": "r", "line": 1,
                 "preview": "", "length": 0}
                for _ in range(r.randint(0, 8))
            ]
            approved = r.random() < 0.5
            v = verdict(findings, approved=approved)
            blockers = [f for f in findings if f["severity"] == "blocker"]
            self.assertEqual({"send", "approved", "blockers", "warnings", "categories", "hold_reasons"}, set(v))
            self.assertEqual(v["send"], (not blockers) and approved, f"i={i}")
            self.assertEqual(v["blockers"], len(blockers))
            self.assertEqual(("no_human_approval" in v["hold_reasons"]), not approved)
            self.assertEqual(("content_blockers" in v["hold_reasons"]), bool(blockers))
            self.assertEqual(v["categories"], sorted({f["category"] for f in blockers}))

    def test_shannon_entropy_bounds(self):
        self.assertEqual(0.0, shannon(""))
        self.assertEqual(0.0, shannon("a" * 50))
        r = rng(tag="shannon")
        for i in range(120):
            s = unicode_junk(r, r.randint(1, 200))
            h = shannon(s)
            self.assertGreaterEqual(h, 0.0, f"i={i}")
            self.assertLessEqual(h, math.log2(len(s)) + 1e-9, f"i={i}")
        # a long uniform-alphabet sample approaches but never exceeds log2(26)
        s = "".join(r.choice(string.ascii_lowercase) for _ in range(20000))
        self.assertLessEqual(shannon(s), math.log2(26) + 1e-9)
        self.assertGreater(shannon(s), math.log2(26) - 0.05)

    def test_redact_idempotent_and_length_safe(self):
        r = rng(tag="redact")
        for i in range(120):
            s = unicode_junk(r, r.randint(0, 80))
            once = _redact(s)
            self.assertEqual(_redact(once), once, f"i={i}")
            if len(s.strip()) > 11:
                self.assertLess(len(once), len(s.strip()), f"i={i}")
                self.assertIn("...", once)
        self.assertEqual(_redact("short"), "short")

    def test_body_length_boundary_exact(self):
        r = rng(tag="len")
        base = "This is a normal status note about the build. "
        pad = lambda n: (base * ((n // len(base)) + 2))[:n]
        f_ok = scan_body(pad(MAX_BODY_CHARS), "subject", "a@b.co")
        f_over = scan_body(pad(MAX_BODY_CHARS + 1), "subject", "a@b.co")
        self.assertNotIn("body-too-long", [x["rule"] for x in f_ok])
        self.assertIn("body-too-long", [x["rule"] for x in f_over])


class SecretSweepPropertyTests(unittest.TestCase):
    names = {n for n, _ in ss.PATTERNS}

    def test_detects_every_generated_pattern(self):
        r = rng(tag="ss-pos")
        alnum = string.ascii_letters + string.digits
        gens = [
            ("github_token", lambda: "ghp_" + "".join(r.choice(alnum) for _ in range(r.randint(36, 48)))),
            ("aws_key", lambda: "AKIA" + "".join(r.choice(string.ascii_uppercase + string.digits) for _ in range(16))),
            ("private_key", lambda: "-----BEGIN RSA " + "PRIVATE KEY-----"),
            ("tailnet_host", lambda: "".join(r.choice(string.ascii_lowercase + "-") for _ in range(8)) + ".ts.net"),
            ("tailnet_ip", lambda: "100.%d.%d.%d" % (r.randint(64, 127), r.randint(0, 255), r.randint(0, 255))),
            ("bearer", lambda: "Authorization: Bearer " + "".join(r.choice(alnum + "._-") for _ in range(24))),
            ("pat_in_url", lambda: "https://user:" + "".join(r.choice(alnum) for _ in range(14)) + "@github.com/x/y"),
            ("slack_token", lambda: "xoxb-" + "".join(r.choice(alnum + "-") for _ in range(16))),
            ("openai_key", lambda: "sk-" + "".join(r.choice(alnum) for _ in range(24))),
        ]
        for name, make in gens:
            self.assertIn(name, self.names)
            for j in range(5):
                text = ("line one ok\n" + "context %d " % j + make() + " tail\nline three")
                found = ss.scan_text(text)
                self.assertIn(name, [n for _, n, _ in found], f"{name} j={j} -> {found}")

    def test_specificity_on_random_word_salad(self):
        r = rng(tag="ss-neg")
        words = ["build", "report", "commit", "water", "weather", "canvas", "river", "window",
                 "the", "and", "for", "with", "clean", "green", "test", "patch", "review"]
        for i in range(120):
            text = " ".join(r.choice(words) for _ in range(r.randint(1, 30)))
            self.assertEqual([], ss.scan_text(text), f"i={i} text={text[:60]}")

    def test_never_raises_on_binaryish_text(self):
        r = rng(tag="ss-bin")
        for i in range(60):
            s = unicode_junk(r, r.randint(0, 200)) + "\x00\n" + unicode_junk(r, 40)
            self.assertIsInstance(ss.scan_text(s), list, f"i={i}")

    def test_line_numbers_and_order_are_correct(self):
        tok = "ghp_" + "A" * 36
        text = "clean\n\nclean again " + tok + "\nstill clean"
        found = ss.scan_text(text)
        self.assertEqual([(3, "github_token", tok[:10])], found)


class WeatherPropertyTests(unittest.TestCase):
    def test_classify_partition_is_total_and_disjoint(self):
        self.assertEqual(set(), set(wp.SNOW_CODES) & set(wp.RAIN_CODES))
        for code in range(-10, 200):
            self.assertIn(wp.classify(code), ("CLEAR", "RAIN", "SNOW"))
        for c in wp.SNOW_CODES:
            self.assertEqual("SNOW", wp.classify(c))
        for c in wp.RAIN_CODES:
            self.assertEqual("RAIN", wp.classify(c))

    def test_build_record_range_invariants(self):
        r = rng(tag="wp-rec")
        weird = [0, 0.0, -5, 2.5, 1000, float("nan"), float("inf"), None, "abc", 1e-9]
        for i in range(200):
            cur = {"weather_code": r.randint(0, 99)}
            if r.random() < 0.9:
                cur["interval"] = r.choice([0, 900, 1800, -5, None, "x", 300])
            if r.random() < 0.85:
                cur["precipitation"] = r.choice(weird)
            if r.random() < 0.85:
                cur["snowfall"] = r.choice(weird)
            now = r.choice([0, 1_766_500_000, 1_766_500_000.9, 2e9])
            rec = wp.build_record(cur, now)
            self.assertEqual({"weather", "ts", "intensity"}, set(rec), f"i={i}")
            self.assertIn(rec["weather"], ("CLEAR", "RAIN", "SNOW"))
            self.assertEqual(rec["ts"], int(now))
            self.assertIsInstance(rec["intensity"], float)
            self.assertGreaterEqual(rec["intensity"], 0.0, f"i={i}")
            self.assertLessEqual(rec["intensity"], 1.0, f"i={i}")
            if rec["weather"] == "CLEAR":
                self.assertEqual(0.0, rec["intensity"], f"i={i}")
            else:
                self.assertGreaterEqual(rec["intensity"], wp.WET_FLOOR, f"i={i}")
            json.dumps(rec)  # must stay JSON-safe (no NaN)
            wp.encode(rec)    # and fit the game's contract encoder

    def test_build_record_rejects_garbage(self):
        for bad in (None, [], {}, {"weather_code": None}, {"weather_code": "abc"},
                    {"weather_code": float("nan")}):
            with self.assertRaises(wp.PullError, msg=repr(bad)):
                wp.build_record(bad, 1_766_500_000)

    def test_coords_rejects_out_of_range_and_non_finite(self):
        r = rng(tag="wp-coords")
        for lat, lon in [(90.0001, 0), (0, 180.01), (-90.1, 0), (0, -180.1),
                         (float("nan"), 0), (0, float("inf"))]:
            with self.assertRaises(ValueError):
                wp.coords({"a": lat, "b": lon}, "a", "b")
        for i in range(60):
            lat, lon = r.uniform(-90, 90), r.uniform(-180, 180)
            out = wp.coords({"a": lat, "b": lon}, "a", "b")
            self.assertEqual(2, len(out))
            self.assertAlmostEqual(out[0], round(lat, 2))
            self.assertAlmostEqual(out[1], round(lon, 2))


class CardGatesPropertyTests(unittest.TestCase):
    def test_evidence_validate_is_total(self):
        r = rng(tag="ev-total")
        statuses = ["done", "completed", "in_progress", "claimed", "Complete", "", None, "weird"]
        for i in range(150):
            card = {"status": r.choice(statuses)}
            if r.random() < 0.7:
                card["evidence"] = {"commit": r.choice(["", "abc1234", "nope", None]),
                                    "build": r.choice(["", "ok", None]),
                                    "selftest": r.choice(["", "104 passed, 0 failed", "1 failed"]),
                                    "e2e": r.choice(["", "VERIFY-PASS", "boom"])}
            if r.random() < 0.3:
                card["evidence"] = r.choice([None, "x", [], 3])
            ok, reasons = ec.validate_evidence(card, repo_dir=None, strict=bool(r.getrandbits(1)))
            self.assertIsInstance(ok, bool, f"i={i}")
            self.assertIsInstance(reasons, list, f"i={i}")

    def test_card_hygiene_scan_is_total_on_malformed_dir(self):
        r = rng(tag="ch-total")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i in range(25):
                p = root / f"TASK_{i:04d}.json"
                roll = r.random()
                if roll < 0.2:
                    p.write_text(r.choice(["{truncated", "", "[]", "null"]), encoding="utf-8")
                elif roll < 0.2 + 0.6:
                    p.write_text(json.dumps({"id": f"t_{i:04d}", "status": r.choice(["claimed", "in_progress", "done", "blocked"]),
                                             "updated_at": r.choice(["2026-12-24T00:00:00Z", "", None, "garbage"]),
                                             "retry_count": r.choice([0, 1, 99, "x"])}), encoding="utf-8")
                else:
                    p.write_text(json.dumps(r.choice([3, "x", [], None])), encoding="utf-8")
            rep = ch.scan_cards(root, stale_hours=24, quality_tier="observe")
            self.assertEqual({"date", "quality_tier", "scanned", "stranded", "infra_unblocked", "max_retry_blocks", "errors"}, set(rep))
            self.assertIsInstance(rep["scanned"], int)
            # every file contributes at least once (a card can be scanned AND later error out)
            self.assertGreaterEqual(rep["scanned"] + len(rep["errors"]), 25)
            self.assertLessEqual(rep["scanned"] + len(rep["errors"]), 50)
            self.assertGreaterEqual(rep["scanned"], 1)
            self.assertGreaterEqual(len(rep["errors"]), 1)


if __name__ == "__main__":
    unittest.main()
