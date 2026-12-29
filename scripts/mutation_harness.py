#!/usr/bin/env python3
"""mutation_harness.py — does the test suite actually CATCH bugs?

Mutation testing (stdlib only, deterministic, offline): take a Python gate,
apply one tiny semantic mutation at a time (comparison flip, and<->or, True<->False),
run THAT gate's test file against the mutated copy, and record whether the
tests noticed:

    killed   -> a test failed: the suite has the bug caught
    survived -> every test passed: a REAL blind spot in the tests

Each mutant runs in a temp copy (scripts/ + tools/), never in the live tree.
Report per module: total, killed, survived (with line + op), mutation score.

CLI:  python scripts/mutation_harness.py [--max-per-module N] [--module name] [--json]
"""
import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

TARGETS = [
    ("scripts/weather_pull.py", "scripts/test_weather_pull.py"),
    ("scripts/secret_sweep.py", "scripts/test_secret_sweep.py"),
    ("tools/outbound_gate.py", "scripts/test_outbound_gate.py"),
    ("scripts/usb_restore_test.py", "scripts/test_usb_restore_test.py"),
    ("scripts/card_hygiene.py", "scripts/test_card_hygiene.py"),
    ("scripts/extend_changelog.py", "scripts/test_extend_changelog.py"),
    ("scripts/glitch_scan.py", "scripts/test_glitch_scan.py"),
    ("scripts/check_model_pins.py", "scripts/test_check_model_pins.py"),
    ("scripts/check_ollama_capacity.py", "scripts/test_check_ollama_capacity.py"),
    ("scripts/ollama_loads.py", "scripts/test_ollama_loads.py"),
    ("scripts/slot_watch.py", "scripts/test_slot_watch.py"),
    ("scripts/gate_cert.py", "scripts/test_gate_cert.py"),
    ("scripts/evidence_checker.py", "scripts/test_evidence_checker.py"),
    ("scripts/glitch_watch.py", "scripts/test_glitch_watch.py"),
    ("scripts/claude_commit_watch.py", "scripts/test_claude_commit_watch.py"),
]

# Per-target overrides: secret_sweep's git/hook tests take ~6 min a run
# (15 CommitSweepTests at 12-32 s each), so its baseline needs a longer
# timeout than the 300 s default.
TARGET_LIMITS = {"scripts/secret_sweep.py": {"timeout": 900}}

_CMP_FLIP = {
    ast.Eq: (ast.NotEq, "== -> !="),
    ast.NotEq: (ast.Eq, "!= -> =="),
    ast.Lt: (ast.LtE, "< -> <="),
    ast.LtE: (ast.Lt, "<= -> <"),
    ast.Gt: (ast.GtE, "> -> >="),
    ast.GtE: (ast.Gt, ">= -> >"),
    ast.In: (ast.NotIn, "in -> not in"),
    ast.NotIn: (ast.In, "not in -> in"),
    ast.Is: (ast.IsNot, "is -> is not"),
    ast.IsNot: (ast.Is, "is not -> is"),
}


class _Mutator(ast.NodeTransformer):
    """Replace the node at pre-order index `target`; everything else untouched."""

    def __init__(self, target):
        self.target = target
        self.i = 0
        self.desc = None

    def visit(self, node):
        here = self.i
        self.i += 1
        if here == self.target:
            new = self._mutate(node)
            if new is not None:
                return new
        return self.generic_visit(node)

    def _mutate(self, node):
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            flip = _CMP_FLIP.get(type(node.ops[0]))
            if flip:
                self.desc = flip[1]
                node.ops = [flip[0]()]
                return node
        elif isinstance(node, ast.BoolOp):
            self.desc = "and <-> or"
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            return node
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            self.desc = "True <-> False"
            node.value = not node.value
            return node
        return None


def _candidate_indices(tree):
    """Pre-order indices (same counter the _Mutator trips on) of mutable nodes."""
    out, i = [], 0

    def walk(node):
        nonlocal i
        here = i
        i += 1
        if (isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _CMP_FLIP) \
                or isinstance(node, ast.BoolOp) \
                or (isinstance(node, ast.Constant) and isinstance(node.value, bool)):
            out.append(here)
        for ch in ast.iter_child_nodes(node):
            walk(ch)

    walk(tree)
    return out


def iter_mutations(source):
    """Yield (pre_order_index, description, mutated_source) — deterministic."""
    for idx in _candidate_indices(ast.parse(source)):
        m = _Mutator(idx)
        try:
            new_tree = m.visit(ast.parse(source))
        except Exception:
            continue
        if m.desc is None:
            continue
        try:
            ast.fix_missing_locations(new_tree)
            yield idx, m.desc, ast.unparse(new_tree)
        except Exception:
            continue


def _copy_python_tree(dst):
    """Copy scripts/*.py + tools/*.py + config/ into dst (the only inputs the gate tests read)."""
    dst = Path(dst)
    for sub in ("scripts", "tools", "config"):
        src = REPO_ROOT / sub
        if not src.is_dir():
            continue
        out = dst / sub
        out.mkdir(parents=True, exist_ok=True)
        for f in src.glob("*.py"):
            shutil.copy2(f, out / f.name)
        if sub == "config":
            for f in src.iterdir():
                if f.is_file():
                    shutil.copy2(f, out / f.name)
        if sub == "scripts":
            hooks = src / "hooks"
            if hooks.is_dir():  # pre-push hook tests (test_secret_sweep) need it
                hout = out / "hooks"
                hout.mkdir(exist_ok=True)
                for f in hooks.iterdir():
                    if f.is_file():
                        shutil.copy2(f, hout / f.name)
    for f in ("CHANGELOG.md",):
        if (REPO_ROOT / f).is_file():
            shutil.copy2(REPO_ROOT / f, dst / f)


def run_target(module_rel, test_rel, max_mutants=8, timeout=300, python=None):
    """Return {"module","total","killed","survived","score"}; total may be capped."""
    python = python or sys.executable
    src_path = REPO_ROOT / module_rel
    source = src_path.read_text(encoding="utf-8")
    mutants = []
    for idx, desc, text in iter_mutations(source):
        if text == source:
            continue
        mutants.append((idx, desc, text))
        if len(mutants) >= max_mutants:
            break
    result = {"module": module_rel, "total": len(mutants), "killed": 0, "survived": [], "score": None}
    if not mutants:
        return result
    with tempfile.TemporaryDirectory(prefix="mp_mut_") as td:
        _copy_python_tree(td)
        target = Path(td) / module_rel
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        # baseline: the tests must pass on the UNMUTATED copy, or a "kill" proves
        # nothing (a target that fails to collect in the temp tree would score 10/10).
        try:
            base = subprocess.run([python, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider",
                                   str(Path(td) / test_rel)],
                                  cwd=td, env=env, capture_output=True, text=True, timeout=timeout)
            base_rc, base_out = base.returncode, base.stdout + base.stderr
        except subprocess.TimeoutExpired:
            base_rc, base_out = 1, "baseline timed out after %ss" % timeout
        if base_rc != 0:
            result["baseline_failed"] = True
            result["baseline_tail"] = base_out.strip().splitlines()[-3:]
            return result
        for idx, desc, text in mutants:
            target.write_text(text, encoding="utf-8")
            try:
                r = subprocess.run([python, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider",
                                    str(Path(td) / test_rel)],
                                   cwd=td, env=env, capture_output=True, text=True, timeout=timeout)
                killed = r.returncode != 0
            except subprocess.TimeoutExpired:
                killed = True  # a mutant that hangs the suite is noticed
            if killed:
                result["killed"] += 1
            else:
                result["survived"].append({"idx": idx, "op": desc, "line": line_of(source, idx)})
        target.write_text(source, encoding="utf-8")
    result["score"] = round(result["killed"] / result["total"], 3)
    return result


def line_of(source, idx):
    """Pre-order index -> 1-based source line (same counter as _candidate_indices)."""
    tree = ast.parse(source)
    out, i = None, 0

    def walk(node):
        nonlocal out, i
        if i == idx and out is None:
            out = getattr(node, "lineno", None)
        i += 1
        for ch in ast.iter_child_nodes(node):
            walk(ch)

    walk(tree)
    return out if out is not None else idx


def main(argv=None):
    ap = argparse.ArgumentParser(description="mutation testing for the Python gates")
    ap.add_argument("--max-per-module", type=int, default=6)
    ap.add_argument("--module", help="only this module (substring)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-score", type=float, default=None,
                    help="exit 1 when any module scores below this")
    args = ap.parse_args(argv)

    targets = [t for t in TARGETS if not args.module or args.module in t[0]]
    reports = [run_target(m, t, max_mutants=args.max_per_module,
                           timeout=TARGET_LIMITS.get(m, {}).get("timeout", 300))
               for m, t in targets]

    if args.json:
        print(json.dumps(reports, indent=1))
    else:
        for r in reports:
            if r.get("baseline_failed"):
                print(f"{r['module']}: BASELINE FAILED in temp copy — not scored: {r.get('baseline_tail')}")
                continue
            print(f"{r['module']}: killed {r['killed']}/{r['total']} score={r['score']}")
            for s in r["survived"]:
                print(f"  SURVIVED [L{s.get('line')}] {s['op']} (idx {s['idx']})")
    if args.min_score is not None and any((r["score"] or 0) < args.min_score for r in reports):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
