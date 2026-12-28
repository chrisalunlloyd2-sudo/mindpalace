#!/usr/bin/env python3
"""Self-test for scripts/mutation_harness.py (the harness itself must be trusted).

Uses a tiny synthetic repo in a temp dir: a strong test suite must kill every
mutant (score 1.0) and a weak one must let them survive (score 0.0), and the
real repo tree must stay byte-identical.

Run: python -m pytest -q scripts/test_mutation_harness.py
"""
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import mutation_harness as mh

MODULE = '''\
def ok(x):
    return x > 0 and x < 10


def flag():
    return True
'''

STRONG_TEST = '''\
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import calc


def test_ok():
    assert calc.ok(5) is True
    assert calc.ok(0) is False
    assert calc.ok(10) is False
    assert calc.ok(-1) is False
    assert calc.flag() is True
'''

WEAK_TEST = '''\
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import calc


def test_ok_only():
    assert calc.ok(5) is True
'''


class MutationHarnessTests(unittest.TestCase):
    def make_repo(self, test_src):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        (root / "scripts").mkdir()
        (root / "scripts" / "calc.py").write_text(MODULE, encoding="utf-8")
        (root / "scripts" / "test_calc.py").write_text(test_src, encoding="utf-8")
        return root

    def test_iter_mutations_is_deterministic_and_compiles(self):
        a = list(mh.iter_mutations(MODULE))
        b = list(mh.iter_mutations(MODULE))
        self.assertEqual([x[1] for x in a], [x[1] for x in b])
        self.assertGreaterEqual(len(a), 4)
        for _, desc, text in a:
            self.assertNotEqual(text, MODULE)
            compile(text, "calc.py", "exec")  # every mutant must still be valid Python
            self.assertTrue(desc)

    def test_strong_suite_kills_every_mutant(self):
        root = self.make_repo(STRONG_TEST)
        with mock.patch.object(mh, "REPO_ROOT", root):
            r = mh.run_target("scripts/calc.py", "scripts/test_calc.py", max_mutants=20, timeout=120)
        self.assertEqual(4, r["total"], r)
        self.assertEqual(4, r["killed"], r)
        self.assertEqual(1.0, r["score"])
        self.assertEqual([], r["survived"])

    def test_weak_suite_leaves_survivors(self):
        root = self.make_repo(WEAK_TEST)
        with mock.patch.object(mh, "REPO_ROOT", root):
            r = mh.run_target("scripts/calc.py", "scripts/test_calc.py", max_mutants=20, timeout=120)
        self.assertEqual(4, r["total"], r)
        self.assertGreaterEqual(len(r["survived"]), 3, r)
        self.assertLess(r["score"], 0.5)
        self.assertEqual(r["total"], r["killed"] + len(r["survived"]))

    def test_real_repo_untouched(self):
        root = self.make_repo(STRONG_TEST)
        watch = [Path(mh.__file__), mh.REPO_ROOT / "tools" / "outbound_gate.py"]
        before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in watch if p.is_file()}
        with mock.patch.object(mh, "REPO_ROOT", root):
            mh.run_target("scripts/calc.py", "scripts/test_calc.py", max_mutants=4, timeout=120)
        after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in watch if p.is_file()}
        self.assertEqual(before, after)

    def test_real_targets_listed_exist(self):
        for module_rel, test_rel in mh.TARGETS:
            self.assertTrue((mh.REPO_ROOT / module_rel).is_file(), module_rel)
            self.assertTrue((mh.REPO_ROOT / test_rel).is_file(), test_rel)


    def test_copy_tree_carries_pre_push_hook(self):
        # the pre-push hook tests in test_secret_sweep need scripts/hooks/pre-push
        # in the temp copy -- an absent hook made the baseline gate fail (12-27).
        with tempfile.TemporaryDirectory() as d:
            mh._copy_python_tree(d)
            self.assertTrue((Path(d) / "scripts" / "hooks" / "pre-push").is_file())

    def test_target_limits_reference_real_targets(self):
        names = {m for m, _ in mh.TARGETS}
        for module in mh.TARGET_LIMITS:
            self.assertIn(module, names)

if __name__ == "__main__":
    unittest.main()
