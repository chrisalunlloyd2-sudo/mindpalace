#!/usr/bin/env python3
"""Unit tests for scripts/check_ollama_capacity.py pure helpers (MP-014/#327).

Covers the small-box env gate and the voter-roster parser — the two checks a
rebooted `ollama serve` can drift on — without psutil, the HTTP API, or a
running server. Run with:  PYTHONPATH=. python scripts/test_check_ollama_capacity.py
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.check_ollama_capacity import (
    SMALL_MAX_LOADED,
    check_env_small,
    parse_voter_roster,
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
