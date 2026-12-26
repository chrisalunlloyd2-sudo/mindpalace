#!/usr/bin/env python3
"""Tests for scripts/release_phase.sh and test_bot.py --jar.

The whole release script runs, but against throwaway git repos. Maven, Java,
jpackage, gh, the process list and taskkill are bash functions, so nothing is
built, launched, stopped or published.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VER = "9.9.9-beta1"

DRIVER = r'''
T="$1"; shift
timeout() {
  local limit="$1"; shift
  case "$1" in
    cmd.exe)
      [ "${FAIL:-}" = build ] && return 1
      mkdir -p target/classes && echo junk > target/classes/junk.class
      echo new > "target/mindpalace-$(sed -n 's|.*<version>\(.*\)</version>.*|\1|p' pom.xml | head -1).jar" ;;
    *java)
      echo "$limit $*" > "$T/tour"
      [ "${FAIL:-}" != tour ] ;;
  esac
}
python() {
  echo "$*" >> "$T/python"
  case "$*" in
    *--run-selftest*)
      [ "${FAIL:-}" = selftest ] && return 1
      echo '{"result": "===== RESULT: 104 passed, 0 failed ===="}' > target/selftest_result.json
      if [ -n "${ADVANCE_MAIN:-}" ]; then
        ( cd "$T/other" && echo hb > heartbeat.txt && git add . && git commit -qm heartbeat && git push -q origin HEAD:main )
      fi ;;
  esac
}
fake_jpackage() {
  local in="" out="" num=""
  while [ $# -gt 0 ]; do
    case "$1" in --input) in="$2" ;; --dest) out="$2" ;; --app-version) num="$2" ;; esac
    shift
  done
  ls -A "$(cygpath -u "$in")" > "$T/packaged"
  truncate -s 43000000 "$(cygpath -u "$out")/MindPalace-$num.exe"
}
nohup() { cat mindpalace-live.jar >> "$T/launches"; echo up > "$T/running"; }
powershell.exe() { [ -e "$T/running" ] && printf '111\r\n'; printf 'listed\r\n'; }
taskkill() { echo killed >> "$T/kills"; rm -f "$T/running"; }
gh() { echo "$*" >> "$T/gh"; echo "https://example.invalid/release"; }
sleep() {   # no waiting, except for the background launch the script checks after 8 s
  [ "$1" = 8 ] || return 0
  local i; for i in $(seq 60); do [ -e "$T/running" ] && return 0; command sleep 0.5; done
}
. "$T/$TREE/scripts/release_phase.sh" "$@"
'''


def find_bash():
    if os.name != "nt":
        return shutil.which("bash")
    p = subprocess.run(["git", "--exec-path"], capture_output=True, text=True)
    cand = Path(p.stdout.strip()) / ".." / ".." / ".." / "bin" / "bash.exe"
    return str(cand.resolve()) if cand.exists() else None


BASH = find_bash()


@unittest.skipUnless(BASH and os.name == "nt", "needs Git Bash on Windows")
class ReleasePhaseTests(unittest.TestCase):

    def setUp(self):
        td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(td.cleanup)
        self.t = Path(td.name).resolve()
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
                        GIT_CONFIG_GLOBAL=str(self.t / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
        for k in ("GAME_LANE", "GAME_TEAMS", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.env.pop(k, None)
        (self.t / "gitconfig").write_text("[core]\n\tautocrlf = false\n[init]\n\tdefaultBranch = main\n")
        live = self.t / "live"
        (live / "scripts").mkdir(parents=True)
        for f in ("release_phase.sh", "game_pids.sh", "game_flags.sh"):
            shutil.copy(ROOT / "scripts" / f, live / "scripts" / f)
        w = lambda name, text: (live / name).write_text(text, encoding="utf-8", newline="\n")
        w("pom.xml", "<project>\n<artifactId>mindpalace</artifactId>\n<version>1.0.0</version>\n</project>\n")
        w("INSTALLER.md", "Get MindPalace-1.0.0.exe\n")
        w("README.md", "Now at **v1.0.0**\n")
        w(".gitignore", "target/\ninstaller/\nmindpalace-live.jar\ngame_console.log\n")
        self.git("init", "-q", "--bare", "origin.git", cwd=self.t)
        self.git("init", "-q", cwd=live)
        self.git("add", ".", cwd=live)
        self.git("commit", "-qm", "base", cwd=live)
        self.git("remote", "add", "origin", str(self.t / "origin.git"), cwd=live)
        self.git("push", "-q", "origin", "HEAD:main", cwd=live)
        self.git("clone", "-q", str(self.t / "origin.git"), "other", cwd=self.t)
        self.git("fetch", "-q", "origin", cwd=live)
        self.git("worktree", "add", "-q", "--detach", str(self.t / "rel"), "origin/main", cwd=live)
        (live / "mindpalace-live.jar").write_text("old\n", newline="\n")
        (self.t / "running").write_text("up")
        self.live, self.rel = live, self.t / "rel"
        self.base = self.main()

    def git(self, *a, cwd):
        r = subprocess.run(["git", *a], cwd=cwd, env=self.env, capture_output=True, text=True)
        self.assertEqual(0, r.returncode, f"git {a}: {r.stderr}")
        return r.stdout.strip()

    def main(self):
        return self.git("rev-parse", "main", cwd=self.t / "origin.git")

    def run_script(self, mode="--rehearse", tree="rel", **env):
        driver = self.t / "driver.sh"
        driver.write_text(DRIVER, encoding="utf-8", newline="\n")
        u = lambda p: "/" + p.drive[0].lower() + p.as_posix()[2:]
        r = subprocess.run([BASH, u(driver), u(self.t), mode, VER], cwd=self.t, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300,
                           env=dict(self.env, TREE=tree, MP_LIVE_REPO=u(self.live),
                                    RELEASE_JPACKAGE="fake_jpackage", **env))
        self.out = r.stdout + r.stderr
        return r.returncode

    def read(self, name):
        p = self.t / name
        return p.read_text(encoding="utf-8").split("\n") if p.exists() else []

    def wait_for(self, name):   # the script launches the game in the background
        end = time.time() + 30
        while time.time() < end and not any(self.read(name)):
            time.sleep(0.2)
        return self.read(name)

    def assert_versions_reverted(self):
        self.assertEqual("", self.git("status", "--porcelain", cwd=self.rel), self.out)

    # ── the whole pipeline ──
    def test_green_rehearsal(self):
        self.assertEqual(0, self.run_script(), self.out)
        with self.subTest("versions reverted, nothing written remotely"):
            self.assert_versions_reverted()
            self.assertEqual(self.base, self.main())
            self.assertEqual([], self.read("gh"))
        with self.subTest("the new build becomes the live jar"):
            self.assertEqual("new\n", (self.live / "mindpalace-live.jar").read_text())
        with self.subTest("self-test runs the fresh jar with enough time"):
            call = next(l for l in self.read("python") if "--run-selftest" in l)
            self.assertIn(f"--jar target/mindpalace-{VER}.jar", call)
            self.assertGreaterEqual(int(call.split("--timeout ")[1].split()[0]), 600)
        with self.subTest("the tour gets the measured time"):
            self.assertEqual("2400", self.read("tour")[0].split()[0])
        with self.subTest("the installer contains only the jar"):
            self.assertEqual([f"mindpalace-{VER}.jar"], [l for l in self.read("packaged") if l])

    # ── refusals happen before the game is touched ──
    def assert_refused(self, why):
        self.assertIn(why, self.out)
        self.assertEqual([], self.read("kills"))
        self.assertTrue((self.t / "running").exists())

    def test_refuses_the_live_checkout(self):
        self.assertEqual(1, self.run_script(tree="live"))
        self.assert_refused("this is the live checkout")

    def test_refuses_a_dirty_tree(self):
        (self.rel / "stray.txt").write_text("x")
        self.assertEqual(1, self.run_script())
        self.assert_refused("uncommitted or untracked")

    def test_refuses_a_stale_tree(self):
        other = self.t / "other"
        (other / "n.txt").write_text("x")
        self.git("add", ".", cwd=other)
        self.git("commit", "-qm", "newer", cwd=other)
        self.git("push", "-q", "origin", "HEAD:main", cwd=other)
        self.assertEqual(1, self.run_script())
        self.assert_refused("not at origin/main")

    # ── failures: nothing ships, versions revert, the old game comes back ──
    def test_failures_revert_and_restore_the_old_game(self):
        for stage in ("build", "selftest", "tour"):
            with self.subTest(stage):
                (self.t / "running").write_text("up")
                (self.t / "launches").unlink(missing_ok=True)
                self.assertEqual(1, self.run_script("--cut", FAIL=stage), self.out)
                self.assert_versions_reverted()
                self.assertEqual(self.base, self.main())
                self.assertEqual([], self.read("gh"))
                self.assertEqual(["old", ""], self.wait_for("launches"))

    # ── cut ──
    def test_cut_survives_a_heartbeat_commit_and_tags_the_tested_tree(self):
        self.assertEqual(0, self.run_script("--cut", ADVANCE_MAIN="1"), self.out)
        origin = self.t / "origin.git"
        tag = f"v{VER}"
        self.assertNotIn("heartbeat.txt", self.git("ls-tree", "--name-only", tag, cwd=origin))
        self.assertIn("heartbeat.txt", self.git("ls-tree", "--name-only", "main", cwd=origin))
        self.assertIn(VER, self.git("show", "main:pom.xml", cwd=origin))
        self.git("merge-base", "--is-ancestor", tag, "main", cwd=origin)
        self.assertTrue(self.read("gh")[0].startswith(f"release create {tag} "))


class SelftestJarTests(unittest.TestCase):
    """test_bot.run_selftest(jar=...) tests that jar and reports beside it."""

    def test_named_jar_is_run_and_reported_beside_it(self):
        from scripts import test_bot
        with tempfile.TemporaryDirectory() as td:
            jar = Path(td).resolve() / "target" / "mindpalace-1.jar"
            jar.parent.mkdir()
            jar.write_bytes(b"x")
            done = subprocess.CompletedProcess([], 0, b"===== RESULT: 5 passed, 0 failed ====", b"")
            with mock.patch.object(test_bot.subprocess, "run", return_value=done) as run, \
                    mock.patch("builtins.print"):
                self.assertEqual(0, test_bot.run_selftest(jar=str(jar), timeout=7))
            self.assertIn(str(jar), run.call_args.args[0])
            self.assertEqual(7, run.call_args.kwargs["timeout"])
            self.assertTrue(json.loads((jar.parent / "selftest_result.json").read_text())["ok"])

    def test_missing_jar_fails_without_falling_back(self):
        from scripts import test_bot
        with mock.patch.object(test_bot.subprocess, "run") as run, mock.patch("builtins.print"):
            self.assertEqual(1, test_bot.run_selftest(jar="no/such.jar"))
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
