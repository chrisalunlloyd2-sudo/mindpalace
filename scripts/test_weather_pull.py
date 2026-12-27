#!/usr/bin/env python3
"""Unit tests for scripts/weather_pull.py (#463). No network: urlopen is faked.

Also checks every record against the game's own parse rules (the regexes and limits
copied from OutsideWorld.java), so a schema drift fails here before it reaches the game.
Run with:  PYTHONPATH=. python scripts/test_weather_pull.py
"""

import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import weather_pull as wp

# Mirrors OutsideWorld.java P_WEATHER / P_TS / P_INT, LIVE_MAX_AGE_S, the 300 s future limit and the 4096-byte cap.
P_WEATHER = re.compile(r'"weather"\s*:\s*"(CLEAR|RAIN|SNOW)"')
P_TS = re.compile(r'"ts"\s*:\s*(\d{1,12})')
P_INT = re.compile(r'"intensity"\s*:\s*([0-9]*\.?[0-9]+)')
NOW = 1_766_500_000


def game_parse(text, now_s):
    """What OutsideWorld.parseLiveWeather would return (None = ignored)."""
    if len(text.encode("utf-8")) >= 4096:
        return None
    mw, mt = P_WEATHER.search(text), P_TS.search(text)
    if not mw or not mt:
        return None
    ts = int(mt.group(1))
    if now_s - ts > 3 * 3600 or ts - now_s > 300:
        return None
    return mw.group(1)


class FakeResp:
    def __init__(self, body, status=200):
        self.status, self._b = status, body.encode("utf-8") if isinstance(body, str) else body
    def read(self):
        return self._b
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def opener_for(current=None, status=200, raw=None, exc=None):
    seen = {}
    def op(req, timeout=None):
        seen["url"], seen["ua"], seen["timeout"] = req.full_url, req.get_header("User-agent"), timeout
        if exc:
            raise exc
        return FakeResp(raw if raw is not None else json.dumps({"current": current}), status)
    op.seen = seen
    return op


class Classify(unittest.TestCase):
    def test_codes(self):
        for code, want in [(0, "CLEAR"), (3, "CLEAR"), (45, "CLEAR"), (51, "RAIN"), (61, "RAIN"), (67, "RAIN"),
                           (71, "SNOW"), (73, "SNOW"), (77, "SNOW"), (80, "RAIN"), (85, "SNOW"), (86, "SNOW"),
                           (95, "RAIN"), (99, "RAIN")]:
            self.assertEqual(wp.classify(code), want, code)


class Record(unittest.TestCase):
    def test_snow_intensity_scaled_and_clamped(self):
        self.assertEqual(wp.build_record({"weather_code": 73, "interval": 3600, "snowfall": 1.0}, NOW)["intensity"], 0.5)
        self.assertEqual(wp.build_record({"weather_code": 75, "interval": 3600, "snowfall": 9.0}, NOW)["intensity"], 1.0)

    def test_wet_floor_and_clear_zero(self):
        self.assertEqual(wp.build_record({"weather_code": 61, "precipitation": 0}, NOW)["intensity"], wp.WET_FLOOR)
        self.assertEqual(wp.build_record({"weather_code": 0, "precipitation": 5}, NOW)["intensity"], 0.0)

    def test_garbage_rates_do_not_crash(self):
        r = wp.build_record({"weather_code": 61, "precipitation": "nan?"}, NOW)
        self.assertEqual(r["intensity"], wp.WET_FLOOR)

    def test_missing_code_is_an_error(self):
        with self.assertRaises(wp.PullError):
            wp.build_record({"precipitation": 1}, NOW)

    def test_ts_is_int(self):
        self.assertIsInstance(wp.build_record({"weather_code": 0}, NOW + 0.9)["ts"], int)


class GameAcceptance(unittest.TestCase):
    """Every state the producer can write is accepted by the game's parser; the issue's old schema is not."""

    def test_each_state_accepted(self):
        for code, want in [(0, "CLEAR"), (61, "RAIN"), (73, "SNOW")]:
            text = wp.encode(wp.build_record({"weather_code": code, "interval": 3600, "snowfall": 1, "precipitation": 2}, NOW))
            self.assertEqual(game_parse(text, NOW), want, text)
            m = P_INT.search(text)
            self.assertIsNotNone(m)
            self.assertTrue(0.0 <= float(m.group(1)) <= 1.0)

    def test_issue_schema_would_have_been_ignored(self):
        self.assertIsNone(game_parse('{"condition": "snow", "intensity": 0.5, "ts": %d}' % NOW, NOW))

    def test_stale_after_three_hours(self):
        text = wp.encode(wp.build_record({"weather_code": 73}, NOW))
        self.assertIsNone(game_parse(text, NOW + 3 * 3600 + 1))


class Location(unittest.TestCase):
    def test_rounded_to_two_dp(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "loc.json"
            p.write_text('{"lat": 12.346123, "lon": 45.678912}')
            self.assertEqual(wp.load_location(p), (12.35, 45.68))

    def geo(self, *replies):
        urls = []
        def op(req, timeout=None):
            urls.append(req.full_url)
            r = replies[len(urls) - 1]
            if isinstance(r, Exception):
                raise r
            return FakeResp(r)
        return op, urls

    def live(self, *replies):
        op, urls = self.geo(*replies)
        old, wp.OVERRIDE_FILE = wp.OVERRIDE_FILE, Path("no-such-override.json")
        try:
            return wp.load_location(opener=op), urls
        finally:
            wp.OVERRIDE_FILE = old

    def test_live_lookup_rounds_and_accepts_strings(self):
        loc, urls = self.live('{"latitude": "12.346123", "longitude": "45.678912"}')
        self.assertEqual(loc, (12.35, 45.68))
        self.assertEqual(urls, [wp.GEO_URLS[0]])

    def test_second_service_used_when_first_fails(self):
        for bad in (OSError("down"), '{"latitude": "nil", "longitude": "nil"}', '{"latitude": 999, "longitude": 0}'):
            loc, urls = self.live(bad, '{"latitude": 1.5, "longitude": 2.5}')
            self.assertEqual((loc, urls), ((1.5, 2.5), list(wp.GEO_URLS)))

    def test_both_services_down_is_an_error(self):
        with self.assertRaises(wp.PullError):
            self.live(OSError("down"), OSError("down"))

    def test_override_file_wins_and_skips_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "o.json"
            p.write_text('{"lat": 3, "lon": 4}')
            old, wp.OVERRIDE_FILE = wp.OVERRIDE_FILE, p
            try:
                self.assertEqual(wp.load_location(opener=self.geo()[0]), (3.0, 4.0))
            finally:
                wp.OVERRIDE_FILE = old

    def test_bad_file_is_an_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "loc.json"
            p.write_text("{nope")
            with self.assertRaises(wp.PullError):
                wp.load_location(p)


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "sub" / "live_weather.json"
        self.loc = self.dir / "loc.json"
        self.loc.write_text('{"lat": 12.35, "lon": 45.68}')

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, *extra):
        return ["--out", str(self.out), "--location", str(self.loc), *extra]

    def test_writes_game_readable_file_and_no_tmp(self):
        op = opener_for({"weather_code": 73, "interval": 3600, "snowfall": 1.0})
        self.assertEqual(wp.run(self.args(), opener=op, now=lambda: NOW), 0)
        text = self.out.read_text(encoding="utf-8")
        self.assertEqual(json.loads(text), {"weather": "SNOW", "ts": NOW, "intensity": 0.5})
        self.assertEqual(game_parse(text, NOW), "SNOW")
        self.assertEqual(sorted(x.name for x in self.out.parent.iterdir()), ["live_weather.json", "weather_pull.log"])
        self.assertIn("OK {\"weather\": \"SNOW\"", (self.out.parent / "weather_pull.log").read_text(encoding="utf-8"))
        self.assertIn("latitude=12.35", op.seen["url"])
        self.assertIn("longitude=45.68", op.seen["url"])
        self.assertEqual(op.seen["ua"], wp.USER_AGENT)
        self.assertEqual(op.seen["timeout"], wp.TIMEOUT_S)

    def test_failures_leave_existing_file_untouched(self):
        self.out.parent.mkdir(parents=True)
        self.out.write_text('{"weather": "CLEAR", "ts": 1, "intensity": 0}')
        os.utime(self.out, (1_000_000, 1_000_000))
        before = (self.out.read_bytes(), self.out.stat().st_mtime)
        cases = [opener_for(exc=TimeoutError("timed out")), opener_for(exc=OSError("no route")),
                 opener_for({"weather_code": 0}, status=503), opener_for(raw="<html>"),
                 opener_for(raw='{"nope": 1}'), opener_for({"precipitation": 1})]
        for op in cases:
            err = io.StringIO()
            old, sys.stderr = sys.stderr, err
            try:
                rc = wp.run(self.args(), opener=op, now=lambda: NOW)
            finally:
                sys.stderr = old
            self.assertEqual(rc, 1)
            self.assertIn("left untouched", err.getvalue())
            self.assertEqual((self.out.read_bytes(), self.out.stat().st_mtime), before)
            self.assertEqual(list(self.out.parent.glob("*.tmp")), [])
        self.assertEqual((self.out.parent / "weather_pull.log").read_text(encoding="utf-8").count(" FAIL "), len(cases))

    def test_dry_run_writes_nothing(self):
        buf = io.StringIO()
        old, sys.stdout = sys.stdout, buf
        try:
            rc = wp.run(self.args("--dry-run"), opener=opener_for({"weather_code": 0}), now=lambda: NOW)
        finally:
            sys.stdout = old
        self.assertEqual(rc, 0)
        self.assertEqual(game_parse(buf.getvalue(), NOW), "CLEAR")
        self.assertFalse(self.out.exists())

    def test_no_stderr_does_not_crash(self):
        old, sys.stderr = sys.stderr, None
        try:
            rc = wp.run(self.args(), opener=opener_for(exc=OSError("down")), now=lambda: NOW)
        finally:
            sys.stderr = old
        self.assertEqual(rc, 1)

    def test_deadline_kills_a_hung_run(self):
        import subprocess
        code = ("import sys, time; sys.path.insert(0, %r); from scripts import weather_pull as wp; "
                "wp.arm_deadline(1); time.sleep(30)") % str(Path(__file__).resolve().parents[1])
        p = subprocess.run([sys.executable, "-c", code], timeout=20)
        self.assertEqual(p.returncode, 2)

    def test_fifteen_minute_sums_become_hourly_rates(self):
        r = wp.build_record({"weather_code": 65, "precipitation": 2.0, "interval": 900}, NOW)
        self.assertEqual(r["intensity"], 1.0)
        r = wp.build_record({"weather_code": 73, "snowfall": 0.25, "interval": 900}, NOW)
        self.assertEqual(r["intensity"], 0.5)

    def test_location_with_bom(self):
        self.loc.write_text('{"lat": 12.35, "lon": 45.68}', encoding="utf-8-sig")
        self.assertEqual(wp.load_location(self.loc), (12.35, 45.68))

    def test_piped_dry_run_prints_and_writes_nothing(self):
        import subprocess
        script = Path(wp.__file__).resolve()
        code = ("import io, runpy, sys, urllib.request\n"
                "class R(io.BytesIO):\n    status = 200\n"
                "urllib.request.urlopen = lambda *a, **k: R(b'{\"current\": {\"weather_code\": 0}}')\n"
                "sys.argv = [%r, '--dry-run', '--out', %r, '--location', %r]\n"
                "runpy.run_path(%r, run_name='__main__')\n") % (str(script), str(self.out), str(self.loc), str(script))
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn('"CLEAR"', p.stdout)
        self.assertFalse(self.out.parent.exists())

    def test_env_out_path(self):
        os.environ["MP_WEATHER_FILE"] = str(self.out)
        try:
            self.assertEqual(wp.default_out(), self.out)
        finally:
            del os.environ["MP_WEATHER_FILE"]


class CronProtocol(unittest.TestCase):
    """What the scheduled wrapper relies on: a line on change or failure, silence otherwise."""

    def call(self, *argv, **kw):
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = wp.run(list(argv), **kw)
        return rc, buf.getvalue().strip()

    def test_change_prints_once_then_silent(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(Path(td) / "live_weather.json")
            rc, first = self.call("--from-code", "75", "--out", out)
            self.assertEqual(0, rc)
            self.assertTrue(first.startswith("WEATHER: SNOW"), first)
            self.assertEqual((0, ""), self.call("--from-code", "75", "--out", out))
            self.assertTrue(self.call("--from-code", "0", "--out", out)[1].startswith("WEATHER: CLEAR"))

    def test_failure_is_loud_on_stdout(self):
        def down(*a, **k):
            raise OSError("no net")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "live_weather.json"
            rc, said = self.call("--out", str(out), "--location", str(Path(td) / "none.json"), opener=down)
            self.assertEqual(1, rc)
            self.assertTrue(said.startswith("WEATHER_ERR"), said)
            self.assertFalse(out.exists())


class MutationBoundaryTests(unittest.TestCase):
    """Survivor from the mutation harness: interval > 0 -> >= would divide by a
    negative interval and flip the rate."""

    def test_negative_interval_uses_fallback_rate(self):
        rec = wp.build_record({"weather_code": 73, "interval": -900, "snowfall": 2.0}, 1000)
        self.assertEqual("SNOW", rec["weather"])
        self.assertEqual(1.0, rec["intensity"])   # per_hour fallback 4.0 -> 8 cm/h -> 1.0

    def test_zero_interval_string_uses_fallback_rate(self):
        # interval "0.0" is a truthy string that floats to 0: the > 0 guard picks
        # the 4.0 fallback instead of dividing 3600 by 0 (the >= mutant raises).
        rec = wp.build_record({"weather_code": 73, "interval": "0.0", "snowfall": 2.0}, 1000)
        self.assertEqual(1.0, rec["intensity"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
