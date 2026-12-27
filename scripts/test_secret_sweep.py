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
import os
import re
import shutil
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
GITHUB_PAT = "github_" + "pat_" + "1A" * 11 + "_" + "b" * 59
SK_VENDOR_KEYS = ["sk-" + kind + "-" + "a1" * 16
                  for kind in ("ant-api03", "or-v1", "proj", "svcacct", "admin")]
GOOGLE_KEY = "AI" + "za" + "B" * 35
HF_TOKEN = "hf" + "_" + "a" * 34
HOOKS = ROOT / "scripts" / "hooks"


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

    def test_github_fine_grained_pat_detected(self):
        self._assert_detected(f"token: {GITHUB_PAT}\n", "github_pat")

    def test_vendor_sk_keys_detected(self):
        for key in SK_VENDOR_KEYS:
            with self.subTest(key=key[:10]):
                self._assert_detected(f"key {key}\n", "sk_vendor_key")

    def test_google_and_hf_detected(self):
        self._assert_detected(f"key {GOOGLE_KEY}\n", "google_key")
        self._assert_detected(f"key {HF_TOKEN}\n", "hf_token")

    def test_ordinary_hyphenated_words_are_clean(self):
        text = "risk-or-reward-of-a-long-hyphenated-name task-proj-plan-for-the-whole-week\n"
        self.assertEqual(self.tool.scan_text(text), [])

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


class CommitSweepTests(unittest.TestCase):
    """--commits, --push and the real hook, against throwaway repos with a local bare remote."""

    @classmethod
    def setUpClass(cls):
        """Build one repo + remote; each test works on a copy (git init is slow on this HDD)."""
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        cls.template = Path(tmp.name) / "t"
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        cls.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                       GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        work = cls.template / "work"
        work.mkdir(parents=True)
        (work / "a.txt").write_bytes(b"one\n")
        for args in (["init", "-q", "--bare", "../remote.git"], ["init", "-q", "-b", "main"],
                     ["remote", "add", "origin", "../remote.git"], ["add", "-A"],
                     ["commit", "-q", "-m", "first"], ["push", "-q", "origin", "main"]):
            subprocess.run(["git", *args], cwd=work, env=cls.env, check=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "t"
        shutil.copytree(self.template, self.base)
        self.repo = self.base / "work"

    def git(self, *args, ok=True):
        proc = subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, encoding="utf-8")
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def commit(self, name, text, msg):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def sweep(self, *args, stdin=""):
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=self.repo, env=self.env,
                              input=stdin, capture_output=True, text=True, encoding="utf-8")

    def install_hook(self):
        self.git("config", "core.hooksPath", HOOKS.as_posix())

    # ---------------------------------------------------------------- --commits
    def test_clean_commits(self):
        self.commit("a.txt", "one\ntwo\n", "second")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(),
                         "SUMMARY: findings=0 commits_scanned=1 binary_files_skipped=0")

    def test_secret_added_then_removed_is_found_with_its_place_and_not_printed(self):
        self.commit("src/Cfg.java", f"a\nb\nString t = \"{GITHUB_PAT}\";\n", "add")
        self.commit("src/Cfg.java", "a\nb\n", "remove")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertEqual(proc.returncode, 1)
        self.assertIn(" src/Cfg.java:3: github_pat", proc.stdout)
        self.assertIn("findings=1 commits_scanned=2", proc.stdout)
        self.assertNotIn(GITHUB_PAT[:14], proc.stdout + proc.stderr)

    def test_removing_an_old_secret_is_not_a_finding(self):
        self.commit("a.txt", f"{TAILNET_IP}\n", "old leak")
        self.git("push", "-q", "origin", "main")
        self.commit("a.txt", "clean\n", "fix it")
        self.assertEqual(self.sweep("--commits", "origin/main..HEAD").returncode, 0)

    def test_commit_message_is_scanned(self):
        self.commit("b.txt", "x\n", f"subject\n\nran on {TAILNET_IP}")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("(message):3: tailnet_ip", proc.stdout)

    def test_added_line_that_looks_like_a_diff_header(self):
        self.commit("c.txt", f"++ b/other.txt\nkey {OPENAI_KEY}\n", "tricky")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertIn(" c.txt:2: openai_key", proc.stdout)

    def test_secret_written_only_in_a_merge_is_found_once(self):
        self.git("switch", "-q", "-c", "side")
        self.commit("a.txt", "side\n", "side")
        self.git("switch", "-q", "main")
        self.commit("a.txt", "main\n", "main")
        self.git("merge", "-q", "side", ok=False)
        (self.repo / "a.txt").write_text(f"both\n{TAILNET_HOST}\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "merge")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertIn(" a.txt:2: tailnet_host", proc.stdout)
        self.assertIn("findings=1 commits_scanned=3", proc.stdout)

    def test_binary_files_are_counted_not_read(self):
        self.commit("x.bin", b"\0\1" + GH_TOKEN.encode(), "binary")
        proc = self.sweep("--commits", "origin/main..HEAD")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("binary_files_skipped=1", proc.stdout)

    def test_git_failure_is_not_a_pass(self):
        self.assertEqual(self.sweep("--commits", "no-such-ref").returncode, 2)

    # ------------------------------------------------------------------- --push
    def test_push_mode_ignores_deletes_and_empty_input(self):
        zero = "0" * 40
        self.assertEqual(self.sweep("--push", "origin").returncode, 0)
        line = f"(delete) {zero} refs/heads/x {'1' * 40}\n"
        self.assertEqual(self.sweep("--push", "origin", stdin=line).returncode, 0)

    def test_push_mode_refuses_input_it_cannot_read(self):
        self.assertEqual(self.sweep("--push", "origin", stdin="garbage\n").returncode, 2)

    def test_hook_lets_a_clean_push_through_and_stays_quiet(self):
        self.install_hook()
        self.commit("a.txt", "one\ntwo\n", "second")
        proc = self.git("push", "-q", "origin", "main")
        self.assertEqual(proc.stderr, "")

    def test_hook_blocks_a_secret_and_the_remote_does_not_move(self):
        self.install_hook()
        before = self.git("ls-remote", "origin", "main").stdout
        self.commit("reports/w.md", f"host {TAILNET_IP}\n", "report")
        proc = self.git("push", "-q", "origin", "main", ok=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(proc.stderr.startswith("secret_sweep: PUSH BLOCKED, 1 finding(s)"),
                        proc.stderr)
        self.assertIn("reports/w.md:1", proc.stderr.splitlines()[0])
        self.assertNotIn(TAILNET_IP, proc.stderr)
        self.assertEqual(self.git("ls-remote", "origin", "main").stdout, before)

    def test_hook_works_with_git_bash_path_conversion_off(self):
        """The agent runner sets both of these for everything it starts, the heartbeat included."""
        self.env = dict(self.env, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")
        self.install_hook()
        self.commit("a.txt", "one\ntwo\n", "second")
        self.assertEqual(self.git("push", "-q", "origin", "main").stderr, "")
        self.commit("reports/w.md", f"host {TAILNET_IP}\n", "report")
        proc = self.git("push", "-q", "origin", "main", ok=False)
        self.assertTrue(proc.stderr.startswith("secret_sweep: PUSH BLOCKED, 1 finding(s)"),
                        proc.stderr)

    def test_hook_checks_a_new_branch_only_for_what_the_remote_lacks(self):
        self.commit("a.txt", f"{TAILNET_IP}\n", "already public")
        self.git("push", "-q", "origin", "main")
        self.install_hook()
        self.git("switch", "-q", "-c", "topic")
        self.commit("b.txt", "fine\n", "topic")
        self.git("push", "-q", "origin", "topic")
        self.commit("b.txt", f"{TAILNET_HOST}\n", "leak")
        self.assertNotEqual(self.git("push", "-q", "origin", "topic", ok=False).returncode, 0)

    def test_hook_covers_other_worktrees(self):
        self.install_hook()
        self.git("worktree", "add", "-q", "-b", "wt", str(self.base / "wt"))
        self.repo = self.base / "wt"
        self.commit("b.txt", f"{TAILNET_HOST}\n", "leak")
        self.assertNotEqual(self.git("push", "-q", "origin", "wt", ok=False).returncode, 0)


if __name__ == "__main__":
    unittest.main()
