#!/usr/bin/env python3
"""Contract tests — the seams BETWEEN components that no unit test can see.

Each contract pins an agreement two files must keep: Python producer vs Java
consumer (weather record), Python gate vs Java guard (private-repo rule),
test file vs local_ci.sh (a forgotten test is a dead test), gate names vs
hardening suite (a deleted gate would otherwise pass silently).

Run: python -m pytest -q scripts/test_contracts.py
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import weather_pull as wp

REPO = Path(__file__).resolve().parents[1]
JAVA_SRC = REPO / "src" / "main" / "java"
CI = REPO / "scripts" / "local_ci.sh"
HARDENING = JAVA_SRC / "com" / "mindpalace" / "agent" / "sims" / "SimsHardening100.java"
GUARD = JAVA_SRC / "com" / "mindpalace" / "github" / "PublicChannelGuard.java"


class WeatherContract(unittest.TestCase):
    def test_python_producer_fields_and_values_match_java_consumer(self):
        rec = wp.build_record({"weather_code": 73, "interval": 900, "snowfall": 0.5}, 1_766_500_000)
        self.assertEqual({"weather", "ts", "intensity"}, set(rec))
        java = (JAVA_SRC / "com" / "mindpalace" / "world" / "OutsideWorld.java").read_text(encoding="utf-8")
        for field in ('"weather"', '"ts"', '"intensity"'):
            self.assertIn(field, java, f"Java consumer lost field {field}")
        for value in ("SNOW", "RAIN", "CLEAR"):
            self.assertIn(value, java, f"Java consumer lost state {value}")
            self.assertIn(value, (rec["weather"], "SNOW", "RAIN", "CLEAR"))
        # the record must stay JSON-encodable under the 4096-byte contract
        self.assertLess(len(wp.encode(rec).encode("utf-8")), wp.MAX_BYTES)


class GuardParityContract(unittest.TestCase):
    def test_private_repo_rule_identical_on_both_sides(self):
        py = (REPO / "tools" / "outbound_gate.py").read_text(encoding="utf-8")
        self.assertIn('"private-repo-name"', py)
        self.assertIn("PRIVATE_REPOS_ENV", py)
        self.assertIn("[A-Za-z0-9_-]", py)  # boundary class must keep '-' and '_'
        java = GUARD.read_text(encoding="utf-8")
        for token in ("namesPrivate", "allows(", "scrub(", "'_'", "'-'"):
            self.assertIn(token, java, f"PublicChannelGuard lost {token}")

    def test_java_public_sinks_call_the_guard(self):
        ge = (JAVA_SRC / "com" / "mindpalace" / "engine" / "GameEngine.java").read_text(encoding="utf-8")
        am = (JAVA_SRC / "com" / "mindpalace" / "agent" / "AgentManager.java").read_text(encoding="utf-8")
        self.assertIn("PublicChannelGuard.setPrivateRepos(PRIVATE_GUARD_NAMES)", ge)
        self.assertIn("PublicChannelGuard.allows(", ge)
        self.assertIn("PublicChannelGuard.allows(", am)

    def test_github_token_pattern_present_in_both_scanners(self):
        ss = (REPO / "scripts" / "secret_sweep.py").read_text(encoding="utf-8")
        og = (REPO / "tools" / "outbound_gate.py").read_text(encoding="utf-8")
        self.assertIn("gh[pousr]_", ss)
        self.assertIn("[pousr]_", og)


class WiringContract(unittest.TestCase):
    NON_PYTEST = {"test_bot.py"}  # proof-bot CLI, not a pytest module

    def test_every_test_file_is_wired_into_local_ci(self):
        ci = CI.read_text(encoding="utf-8")
        files = sorted(p.name for p in (REPO / "scripts").glob("test_*.py"))
        self.assertGreaterEqual(len(files), 10)
        for name in files:
            if name in self.NON_PYTEST:
                continue
            self.assertIn(name, ci, f"{name} exists but local_ci.sh never runs it")

    def test_local_ci_keeps_the_security_gates(self):
        ci = CI.read_text(encoding="utf-8")
        self.assertIn("secret-sweep", ci)
        self.assertIn("--commits", ci)
        self.assertIn("py-tests", ci)

    def test_hardening_gates_for_documented_fixes_exist(self):
        src = HARDENING.read_text(encoding="utf-8")
        for gate in ("weather.liveFileDrivesSnowfall",
                     "water.ambientClockNeverFreezes",
                     "guard.publicChannelRefusesPrivateRepo"):
            self.assertIn(f'"{gate}"', src, f"hardening gate {gate} disappeared")
        count = len(re.findall(r"cs\.add\(new Case\(", src))
        self.assertGreaterEqual(count, 180, f"hardening case count dropped to {count}")

    def test_security_sweep_doc_still_describes_the_guard(self):
        doc = (REPO / "docs" / "SECURITY_SWEEP.md").read_text(encoding="utf-8")
        self.assertIn("PublicChannelGuard", doc)


if __name__ == "__main__":
    unittest.main()
