#!/usr/bin/env python3
"""Unit tests for scripts/check_ollama_capacity.py pure helpers (MP-014/#327).

Covers the small-box env gate and the voter-roster parser — the two checks a
rebooted `ollama serve` can drift on — without psutil, the HTTP API, or a
running server. Run with:  PYTHONPATH=. python scripts/test_check_ollama_capacity.py
"""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import check_ollama_capacity as coc
from scripts.check_ollama_capacity import (
    SMALL_MAX_LOADED,
    THRASH_LOADS_PER_HOUR,
    api_ps,
    check_env_small,
    distinct_models_last_hour,
    distinct_models_since,
    load_events,
    loads_per_hour,
    parse_voter_roster,
    read_ps_ledger,
    record_ps,
)


def _write_model_config(repo, extras):
    java_dir = repo / "src/main/java/com/mindpalace/agent"
    java_dir.mkdir(parents=True, exist_ok=True)
    lines = ['public class Fake {']
    for field in ("FLASH_MODEL", "TIE_MODEL", "EXTRA_VOTER_A", "EXTRA_VOTER_B"):
        lines.append(f'    public static final String {field} = "{extras.get(field, "")}";')
    lines.append('}')
    (java_dir / "ModelConfig.java").write_text("\n".join(lines), encoding="utf-8")


class CheckEnvSmallTests(unittest.TestCase):
    def test_compliant_small_box_env_passes(self):
        # The 12 GB profile the Architect pinned in the user environment.
        problems = check_env_small({
            "OLLAMA_MAX_LOADED_MODELS": "2",
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_KEEP_ALIVE": "10m",
        })
        self.assertEqual([], problems)

    def test_drift_above_cap_fails(self):
        # DRIFT = going ABOVE the small-box cap (the 16 GB+ hub profile applied
        # on the small box is the fault, per the script docstring).
        self.assertEqual("DRIFT", check_env_small({"OLLAMA_MAX_LOADED_MODELS": "4"})[0][0])

    def test_under_cap_warns_but_does_not_fail(self):
        problems = check_env_small({
            "OLLAMA_MAX_LOADED_MODELS": "1",
            "OLLAMA_NUM_PARALLEL": "1",
        })
        self.assertEqual("WARN", problems[0][0], "MAX<2 means every ballot reloads, not drift")
        self.assertEqual(1, len(problems), "a WARN alone must not fail the gate")

    def test_unset_cap_is_drift(self):
        problems = check_env_small({})
        self.assertEqual("DRIFT", problems[0][0],
                         "unset means serve silently reverted to defaults")

    def test_negative_keep_alive_and_parallel_above_one_are_drift(self):
        problems = check_env_small({
            "OLLAMA_MAX_LOADED_MODELS": "2",
            "OLLAMA_KEEP_ALIVE": "-1",
            "OLLAMA_NUM_PARALLEL": "2",
        })
        self.assertEqual(2, len(problems))
        self.assertEqual({"DRIFT"}, {p[0] for p in problems})


class ParseVoterRosterTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_base_roster_with_no_extras(self):
        _write_model_config(self.repo, {})
        roster, values, err = parse_voter_roster(self.repo)
        self.assertIsNone(err)
        self.assertEqual(3, roster, "base roster is always 3 (flash + tie base + 1)")

    def test_distinct_extras_are_counted(self):
        _write_model_config(self.repo, {
            "EXTRA_VOTER_A": "tinyllama:1.1b",
            "EXTRA_VOTER_B": "gemma2:2b",
        })
        roster, values, err = parse_voter_roster(self.repo)
        self.assertIsNone(err)
        self.assertEqual(5, roster, "base 3 + two distinct extras")

    def test_duplicate_and_blank_extras_not_double_counted(self):
        _write_model_config(self.repo, {
            "EXTRA_VOTER_A": "tinyllama:1.1b",
            "EXTRA_VOTER_B": "tinyllama:1.1b",  # duplicate of A
        })
        roster, values, err = parse_voter_roster(self.repo)
        self.assertIsNone(err)
        self.assertEqual(4, roster, "duplicate extras add only one seat")

    def test_missing_java_file_is_an_error(self):
        roster, values, err = parse_voter_roster(self.repo / "elsewhere")
        self.assertIsNone(values)
        self.assertIsNotNone(err)


class MutationBoundaryTests(unittest.TestCase):
    """Survivors L90/L92/L104/L107/L123/L125: api_alive status/exception,
    serve_processes name/serve filters, _host_matches host:port semantics."""

    def test_api_alive_status_and_exception(self):
        import scripts.check_ollama_capacity as coc

        class R:
            def __init__(self, code):
                self.status = code

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        orig = coc.urllib.request.urlopen
        try:
            coc.urllib.request.urlopen = lambda *a, **k: R(200)
            self.assertTrue(coc.api_alive("http://127.0.0.1:11434"))
            coc.urllib.request.urlopen = lambda *a, **k: R(500)
            self.assertFalse(coc.api_alive("http://127.0.0.1:11434"))

            def boom(*a, **k):
                raise OSError("down")

            coc.urllib.request.urlopen = boom
            self.assertFalse(coc.api_alive("http://127.0.0.1:11434"))
        finally:
            coc.urllib.request.urlopen = orig

    def test_serve_processes_filters_name_and_serve(self):
        import types
        import scripts.check_ollama_capacity as coc

        class Proc:
            def __init__(self, pid, name, cmd):
                self.pid = pid
                self.info = {"pid": pid, "name": name}
                self._cmd = cmd

            def cmdline(self):
                return self._cmd

            def environ(self):
                return {"OLLAMA_HOST": "127.0.0.1:11434"}

        class NoSuchProcess(Exception):
            pass

        class AccessDenied(Exception):
            pass

        class ZombieProcess(Exception):
            pass

        fake = types.SimpleNamespace(
            process_iter=lambda fields=None: [
                Proc(1, "ollama.exe", ["ollama", "serve"]),
                Proc(2, "OLLAMA", ["ollama.exe", "serve"]),
                Proc(3, "python.exe", ["python", "serve"]),
                Proc(4, "ollama", ["ollama", "startup"]),
            ],
            NoSuchProcess=NoSuchProcess, AccessDenied=AccessDenied, ZombieProcess=ZombieProcess)
        orig = sys.modules.get("psutil")
        sys.modules["psutil"] = fake
        try:
            got = coc.serve_processes()
        finally:
            if orig is None:
                sys.modules.pop("psutil", None)
            else:
                sys.modules["psutil"] = orig
        self.assertEqual([1, 2], [pid for pid, _ in got])

    def test_host_matches_semantics(self):
        import scripts.check_ollama_capacity as coc
        hm = coc._host_matches
        self.assertTrue(hm({}, "http://127.0.0.1:11434"))
        self.assertTrue(hm({"OLLAMA_HOST": "   "}, "http://127.0.0.1:11434"))   # blank -> default
        self.assertTrue(hm({"OLLAMA_HOST": "127.0.0.1:11434"}, "http://127.0.0.1:11434"))
        self.assertTrue(hm({"OLLAMA_HOST": "127.0.0.1"}, "http://127.0.0.1"))   # exact match, no port
        self.assertFalse(hm({"OLLAMA_HOST": "localhost:11434"}, "http://127.0.0.1:11434"))  # same port, other host
        self.assertFalse(hm({"OLLAMA_HOST": "10.0.0.5:11434"}, "http://127.0.0.1:11434"))
        self.assertFalse(hm({"OLLAMA_HOST": "127.0.0.1:11435"}, "http://127.0.0.1:11434"))  # same host, other port


class ApiPsTests(unittest.TestCase):
    """#500: /api/ps reader + the model-load-rate ledger helpers."""

    def _fake_urlopen(self, payload, status=200, boom=None):
        class R:
            def __init__(self):
                self.status = status

            def read(self):
                return payload.encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def open_(url, timeout=None):
            if boom:
                raise boom
            open_.url = url
            return R()

        return open_

    def test_api_ps_parses_name_and_model_fields_and_dedupes(self):
        from unittest import mock
        import scripts.check_ollama_capacity as coc
        payload = '{"models":[{"name":"qwen3:8b"},{"model":"glm-4:9b"},{"name":"qwen3:8b"},{"name":""}, 7]}'
        with mock.patch.object(coc.urllib.request, "urlopen", self._fake_urlopen(payload)):
            self.assertEqual(["qwen3:8b", "glm-4:9b"], api_ps("http://127.0.0.1:11434"))

    def test_api_ps_returns_none_on_error_or_bad_shape(self):
        from unittest import mock
        import scripts.check_ollama_capacity as coc
        with mock.patch.object(coc.urllib.request, "urlopen", self._fake_urlopen("", boom=OSError("refused"))):
            self.assertIsNone(api_ps("http://127.0.0.1:11434"))
        with mock.patch.object(coc.urllib.request, "urlopen", self._fake_urlopen("[]")):
            self.assertIsNone(api_ps("http://127.0.0.1:11434"))
        with mock.patch.object(coc.urllib.request, "urlopen", self._fake_urlopen('{"models":[]}')):
            self.assertEqual([], api_ps("http://127.0.0.1:11434"))

    def test_record_and_read_roundtrip_with_bad_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            led = Path(d) / "sub" / "deep" / "ps.jsonl"   # two missing levels: parents=True is load-bearing
            self.assertIsNotNone(record_ps(["a"], ledger=led, now=100.0))
            self.assertIsNotNone(record_ps([], ledger=led, now=200.0))
            with open(led, "a", encoding="utf-8") as f:
                f.write("not json\n")
                f.write('{"ts":"x","models":[]}\n')
            rows = read_ps_ledger(led)
            self.assertEqual([{"ts": 100.0, "models": ["a"]}, {"ts": 200.0, "models": []}], rows)
            self.assertEqual([{"ts": 200.0, "models": []}], read_ps_ledger(led, since=150.0))
            self.assertEqual([], read_ps_ledger(Path(d) / "missing.jsonl"))

    def test_load_events_counts_new_names_including_first_sample(self):
        rows = [{"ts": 1.0, "models": ["a", "b"]},
                {"ts": 2.0, "models": ["a", "b", "c"]},   # c is the only new load
                {"ts": 3.0, "models": ["b"]},             # eviction: not a load
                {"ts": 4.0, "models": ["a"]}]             # a re-loads
        self.assertEqual(4, load_events(rows))
        self.assertEqual(1, load_events(rows, since=3.5))   # window starts at empty prev=row3 set

    def test_distinct_models_last_hour_window_and_since(self):
        now = 10_000.0
        rows = [{"ts": now - 7200, "models": ["old"]},
                {"ts": now - 60, "models": ["a", "b"]},
                {"ts": now, "models": ["b", "c"]}]
        self.assertEqual({"a", "b", "c"}, distinct_models_last_hour(rows, now=now))
        self.assertEqual({"old", "a", "b", "c"}, distinct_models_since(rows, 0))
        self.assertEqual(set(), distinct_models_since(rows, now + 1))

    def test_loads_per_hour_and_thrash_threshold(self):
        now = 100_000.0
        # 2 loads in the last hour -> 2.0/h; the threshold constant is 30/h
        rows = [{"ts": now - 3600, "models": ["a"]},
                {"ts": now - 1800, "models": ["b"]}]
        self.assertAlmostEqual(2.0, loads_per_hour(rows, hours=1.0, now=now))
        self.assertEqual(30.0, THRASH_LOADS_PER_HOUR)
        self.assertAlmostEqual(0.0, loads_per_hour([], hours=1.0, now=now))


    def test_weekly_report_thrash_line_and_model_load_rate(self):
        import importlib.util
        import os
        import sys
        import tempfile
        import time as _t
        repo = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("scout_bot", repo / "scripts" / "scout_bot.py")
        sb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sb)
        sys.path.insert(0, str(repo / "scripts"))   # scout_bot's runtime view
        try:
            with tempfile.TemporaryDirectory() as d:
                led = Path(d) / "ps.jsonl"
                os.environ["MP_OLLAMA_PS_LEDGER"] = str(led)
                try:
                    self.assertIn("n/a", sb.thrash_alert_line(sb.model_load_rate()))
                    now = _t.time()
                    record_ps(["a"], ledger=led, now=now - 600)
                    record_ps(["b"], ledger=led, now=now - 300)
                    rate = sb.model_load_rate()
                    self.assertIsNotNone(rate)
                    self.assertAlmostEqual(2.0 / 168.0, rate[0], places=6)
                    self.assertEqual(2, rate[1])
                    self.assertIn("ALERT", sb.thrash_alert_line((60.0, 5)))
                    self.assertIn("60.0/h", sb.thrash_alert_line((60.0, 5)))
                    self.assertNotIn("ALERT", sb.thrash_alert_line((1.0, 5)))
                finally:
                    os.environ.pop("MP_OLLAMA_PS_LEDGER", None)
        finally:
            sys.path.remove(str(repo / "scripts"))


class LogLoadsTests(unittest.TestCase):
    """#500 follow-up: model loads counted from the Ollama server log. The /api/ps sampler (every ~5 min) saw 44 of the
    774 loads the log shows in the same hours on 2026-12-28, so its 30/h alert could not fire. Run with the module's
    own tests so the mutation harness judges these lines."""

    NOW = datetime(2026, 12, 27, 20, 30, 0)
    ENV = {"OLLAMA_MAX_LOADED_MODELS": "2", "OLLAMA_KEEP_ALIVE": "10m", "OLLAMA_NUM_PARALLEL": "1"}

    @property
    def ol(self):
        return coc.ollama_loads  # the module coc really uses

    def log_with(self, n, models=("a" * 64,), age=timedelta(minutes=5), gin_only=False):
        when = self.NOW - age
        stamp = when.strftime("time=%Y-%m-%dT%H:%M:%S") + ".508-08:00 level=INFO source=x.go:1 "
        lines = [stamp + 'msg="loading model via llama-server" model=C:\\m\\sha256-' + models[i % len(models)] + "\n"
                 for i in range(n)]
        if gin_only:
            lines = [when.strftime("[GIN] %Y/%m/%d - %H:%M:%S") + ' | 200 | 0s | 127.0.0.1 | GET "/api/version"\n']
        return self.ol.parse(lines)

    def warns(self, log):
        return [m for t, m in coc.check_log_loads(log, self.NOW)[1] if t == "WARN"]

    def test_exact_limit_29_30_31_loads_an_hour(self):
        self.assertEqual([], self.warns(self.log_with(29)))
        self.assertEqual([], self.warns(self.log_with(30)))      # exactly at the limit: fine
        over = self.warns(self.log_with(31))                    # one more: the thrash signature
        self.assertEqual(1, len(over))
        self.assertIn("31 model loads in the last hour > 30/h: disk thrash signature", over[0])

    def test_summary_line_has_units_and_the_limit(self):
        line, _ = coc.check_log_loads(self.log_with(41, models=("a" * 64, "b" * 64, "c" * 64)), self.NOW)
        self.assertEqual("model loads (server log): 41 in the last hour (alert above 30/h), 3 distinct models", line)

    def test_a_missing_or_stale_log_is_never_a_zero(self):
        line, problems = coc.check_log_loads(self.ol.EMPTY, self.NOW)
        self.assertEqual("model loads (server log): not measured (no Ollama server log found)", line)
        self.assertEqual([("WARN", "model-load rate unknown: no Ollama server log found")], problems)
        line, problems = coc.check_log_loads(self.log_with(0, age=timedelta(hours=5), gin_only=True), self.NOW)
        self.assertIn("the server log is stale: its newest line is 5.0 h old", line)
        self.assertEqual(1, len(problems))

    def run_main(self, log):
        import contextlib
        import io
        import tempfile
        from unittest import mock
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as repo:  # a stand-in ModelConfig.java: nothing outside scripts/ is needed
            config = Path(repo) / coc.MODEL_CONFIG_JAVA
            config.parent.mkdir(parents=True)
            config.write_text("".join(f'public static final String {f} = "m{i}:1b";\n' for i, f in enumerate(coc.VOTER_FIELDS)))
            with mock.patch.object(sys, "argv", ["check_ollama_capacity.py", "--repo-dir", repo]), \
                    mock.patch.object(coc, "api_alive", return_value=True), mock.patch.object(coc, "api_ps", return_value=[]), \
                    mock.patch.object(coc, "serve_processes", return_value=[(7, dict(self.ENV))]), \
                    mock.patch.object(coc, "total_ram_gb", return_value=11.9), \
                    mock.patch.object(coc, "read_ps_ledger", return_value=[]), \
                    mock.patch.object(self.ol, "find_log", return_value=None), \
                    mock.patch.object(self.ol, "read", return_value=log), \
                    mock.patch.object(coc, "datetime") as clock, contextlib.redirect_stdout(out):
                clock.now.return_value = self.NOW
                code = coc.main()
        return code, out.getvalue()

    def test_41_loads_an_hour_is_a_warning_never_capacity_ok(self):
        code, text = self.run_main(self.log_with(41, models=("a" * 64, "b" * 64, "c" * 64)))
        self.assertEqual(0, code)  # a warning, never a failure: restarting the serve cannot cure it
        self.assertIn("model loads (server log): 41 in the last hour (alert above 30/h), 3 distinct models", text)
        self.assertIn("WARN  - 41 model loads in the last hour > 30/h: disk thrash signature", text)
        self.assertIn("LOAD WARNING", text)
        self.assertNotIn("CAPACITY OK", text)

    def test_79_loads_an_hour_the_busiest_hour_on_record(self):
        self.assertIn("79 model loads in the last hour > 30/h", self.run_main(self.log_with(79))[1])

    def test_30_loads_an_hour_still_says_ok(self):
        code, text = self.run_main(self.log_with(30))
        self.assertEqual(0, code)
        self.assertIn("CAPACITY OK", text)
        self.assertNotIn("LOAD WARNING", text)

    def test_an_unreadable_log_is_never_ok(self):
        code, text = self.run_main(self.ol.EMPTY)
        self.assertEqual(0, code)
        self.assertIn("model loads (server log): not measured (no Ollama server log found)", text)
        self.assertIn("LOAD WARNING", text)
        self.assertNotIn("CAPACITY OK", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
