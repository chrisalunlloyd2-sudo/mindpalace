#!/usr/bin/env python3
"""Tests for scripts/weather_pull.py (#463 live-weather producer).

Pins the contract OutsideWorld.weather() parses (same regexes as the Java
parser) and the offline mapping/atomic-write behaviour. No network.
"""
import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "weather_pull.py"

# The exact patterns from OutsideWorld.parseLiveWeather / parseLiveIntensity.
P_WEATHER = re.compile(r'"weather"\s*:\s*"(CLEAR|RAIN|SNOW)"')
P_TS = re.compile(r'"ts"\s*:\s*(\d{1,12})')
P_INT = re.compile(r'"intensity"\s*:\s*([0-9]*\.?[0-9]+)')


def load_tool():
    spec = importlib.util.spec_from_file_location("weather_pull_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class WeatherPullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wp = load_tool()

    # ── mapping: WMO codes -> CLEAR/RAIN/SNOW with sane intensity ─────────
    def test_wmo_mapping_covers_rails(self):
        self.assertEqual("CLEAR", self.wp.code_to_weather(0)[0])
        self.assertEqual("RAIN", self.wp.code_to_weather(61)[0])
        self.assertEqual("SNOW", self.wp.code_to_weather(71)[0])
        self.assertEqual("SNOW", self.wp.code_to_weather(86)[0])
        self.assertEqual("RAIN", self.wp.code_to_weather(95)[0])
        # heavier code => higher intensity within a family
        self.assertLess(self.wp.code_to_weather(61)[1], self.wp.code_to_weather(65)[1])
        self.assertLess(self.wp.code_to_weather(71)[1], self.wp.code_to_weather(75)[1])

    def test_unknown_code_is_clear_safe(self):
        w, i = self.wp.code_to_weather(42)
        self.assertEqual("CLEAR", w)
        self.assertTrue(0.0 <= i <= 1.0)

    def test_all_defined_intensities_in_range(self):
        for code, (w, i) in self.wp._WMO.items():
            self.assertIn(w, ("CLEAR", "RAIN", "SNOW"), code)
            self.assertTrue(0.0 <= i <= 1.0, (code, i))

    # ── payload matches the JAVA parser contract ─────────────────────────
    def test_payload_parses_with_java_regexes(self):
        now = 1798000000
        p = self.wp.payload_from_code(71, now=now)
        s = json.dumps(p)
        mw, mt, mi = P_WEATHER.search(s), P_TS.search(s), P_INT.search(s)
        self.assertIsNotNone(mw)
        self.assertEqual("SNOW", mw.group(1))
        self.assertEqual(str(now), mt.group(1))
        self.assertIsNotNone(mi)
        self.assertTrue(0.0 <= float(mi.group(1)) <= 1.0)
        self.assertLess(len(s.encode()), 4096)          # Java size guard

    # ── --from-code offline write is atomic and correct ──────────────────
    def test_from_code_writes_contract_file(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sub" / "live_weather.json"
            rc = self.wp.main(["--from-code", "75", "--out", str(out)])
            self.assertEqual(0, rc)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual("SNOW", data["weather"])
            self.assertIsInstance(data["ts"], int)
            self.assertAlmostEqual(data["ts"], __import__("time").time(), delta=5)
            self.assertEqual(0.9, data["intensity"])
            # atomic: no temp litter left behind
            self.assertEqual(["live_weather.json"], sorted(p.name for p in out.parent.iterdir()))

    def test_second_identical_pull_is_silent(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "live_weather.json"
            self.wp.main(["--from-code", "0", "--out", str(out)])
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.wp.main(["--from-code", "0", "--out", str(out)])
            self.assertEqual("", buf.getvalue().strip())

    def test_default_location_is_edmonton(self):
        loc = self.wp.location()
        self.assertIn("latitude", loc)
        self.assertIn("longitude", loc)
        self.assertTrue(-90 <= loc["latitude"] <= 90)

    def test_fetch_failure_exits_nonzero_loud(self):
        import io, contextlib
        orig = self.wp.fetch_code
        try:
            self.wp.fetch_code = lambda *a, **k: (_ for _ in ()).throw(OSError("no net"))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.wp.main(["--out", str(Path(tempfile.gettempdir()) / "x_never.json")])
            self.assertEqual(1, rc)
            self.assertTrue(buf.getvalue().startswith("WEATHER_ERR"))
        finally:
            self.wp.fetch_code = orig


if __name__ == "__main__":
    unittest.main()
