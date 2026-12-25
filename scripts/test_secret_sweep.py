#!/usr/bin/env python3
"""Tests for scripts/secret_sweep.py (#472 deliverable 3).

Covers: each named pattern detected in a temp file, clean file -> exit 0,
allowlisted placeholder line skipped, exit codes 1/2 via main()/subprocess,
and a default-paths run against the real repo (records the SUMMARY line; does
not fail on real findings -- those are reported by the caller, not auto-edited).

Synthetic tokens are assembled at runtime so no literal in this file looks
like a live credential to push protection.
"""
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "secret_sweep.py"

# Runtime-assembled fake credentials (never commit literal token shapes).
GH_TOKEN = "ghp_" + "A" * 36
AWS_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
PRIVATE_KEY = "-----BEGIN RSA " + "PRIVATE KEY-----"
TAILNET_HOST = "mybox" + ".ts.net"
TAILNET_IP = "100." + "101.5.7"
BEARER = "Authorization: Bearer " + "a" * 24
PAT_IN_URL = "https://user:" + "abcdefghijklmnop" + "@github.com/o/r.git"
SLACK_TOKEN = "xoxb-" + "1234567890ab"
OPENAI_KEY = "sk-" + "B" * 24


def load_tool():
    spec = importlib.util.spec_from_file_location("secret_sweep_t", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SecretSweepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def _tmpfile(self, content):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = Path(tmpdir.name) / "sample.txt"
        path.write_text(content, encoding="utf-8")
        return path

    def _assert_detected(self, content, pattern_name):
        path = self._tmpfile(content)
        findings = self.tool.scan_text(path.read_text(encoding="utf-8"))
        names = [name for _, name, _ in findings]
        self.assertIn(pattern_name, names, f"{pattern_name} not in {names}")
        return findings

    # ---------------------------------------------------------- each pattern
    def test_github_token_detected(self):
        self._assert_detected(f"token: {GH_TOKEN}\n", "github_token")

    def test_aws_key_detected(self):
        self._assert_detected(f"aws: {AWS_KEY}\n", "aws_key")

    def test_private_key_detected(self):
        self._assert_detected(f"{PRIVATE_KEY}\nMIIEow==\n", "private_key")

    def test_tailnet_host_detected(self):
        self._assert_detected(f"host {TAILNET_HOST}\n", "tailnet_host")

    def test_tailnet_ip_detected(self):
        self._assert_detected(f"ip {TAILNET_IP}\n", "tailnet_ip")

    def test_bearer_detected(self):
        self._assert_detected(f"{BEARER}\n", "bearer")

    def test_pat_in_url_detected(self):
        self._assert_detected(f"remote {PAT_IN_URL}\n", "pat_in_url")

    def test_slack_token_detected(self):
        self._assert_detected(f"slack {SLACK_TOKEN}\n", "slack_token")

    def test_openai_key_detected(self):
        self._assert_detected(f"key {OPENAI_KEY}\n", "openai_key")

    # ------------------------------------------------------- behavior / exit
    def test_clean_file_exit_zero(self):
        path = self._tmpfile("nothing sensitive here\njust prose\n")
        rc = self.tool.main([str(path)])
        self.assertEqual(rc, 0)

    def test_placeholder_line_is_skipped(self):
        path = self._tmpfile(
            f"this is a placeholder token: {GH_TOKEN}\n"
            f"example only: {AWS_KEY}\n"
            f"redacted: {BEARER}\n"
        )
        rc = self.tool.main([str(path)])
        self.assertEqual(rc, 0)

    def test_findings_exit_one_via_main(self):
        path = self._tmpfile(f"leak {GH_TOKEN}\n")
        self.assertEqual(self.tool.main([str(path)]), 1)

    def test_subprocess_exit_codes_and_summary(self):
        leak = self._tmpfile(f"leak {OPENAI_KEY}\n")
        clean = self._tmpfile("all clear\n")
        proc = subprocess.run(
            [sys.executable, str(TOOL), str(leak)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("SUMMARY: findings=1 files_scanned=1", proc.stdout)
        self.assertIn("openai_key", proc.stdout)

        proc_clean = subprocess.run(
            [sys.executable, str(TOOL), str(clean)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_clean.returncode, 0)
        self.assertIn("SUMMARY: findings=0 files_scanned=1", proc_clean.stdout)

    def test_missing_path_exit_two(self):
        rc = self.tool.main([str(ROOT / "no" / "such" / "path_xyz")])
        self.assertEqual(rc, 2)

    def test_directory_walk_filters_extensions(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        base = Path(tmpdir.name)
        (base / "sub").mkdir()
        (base / "sub" / "a.md").write_text(f"k {GH_TOKEN}\n", encoding="utf-8")
        (base / "sub" / "skip.bin").write_text(f"k {GH_TOKEN}\n", encoding="utf-8")
        findings = []
        files, missing = self.tool.collect_files([str(base)], ROOT, True)
        self.assertEqual(missing, [])
        self.assertEqual([p.name for p in files], ["a.md"])
        for path in files:
            findings.extend(self.tool.scan_file(path))
        self.assertEqual(len(findings), 1)

    # ---------------------------------------------------- real default paths
    def test_default_paths_real_repo_summary(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=300,
        )
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        summary = re.findall(r"^SUMMARY: findings=(\d+) files_scanned=(\d+)$",
                             proc.stdout, flags=re.MULTILINE)
        self.assertEqual(len(summary), 1, proc.stdout[-2000:])
        findings, scanned = int(summary[0][0]), int(summary[0][1])
        self.assertGreater(scanned, 0)
        # Record the real-repo SUMMARY for the caller (hits are reported, not
        # silently edited away).
        print(f"\nREAL_REPO_SUMMARY: findings={findings} files_scanned={scanned}")
        if findings:
            for line in proc.stdout.splitlines():
                if line.startswith("SUMMARY:"):
                    continue
                print("REAL_FINDING: " + line)


if __name__ == "__main__":
    unittest.main()
