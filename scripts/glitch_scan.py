#!/usr/bin/env python3
"""glitch_scan.py — scan logs / reports / ledgers for known bug signatures.

Enterprise idea: unit tests only see inputs you thought of; the live system
leaves artifacts (reports, JSONL ledgers, console logs) that carry the bugs you
did NOT think of. This scanner turns those artifacts into findings, deterministically:

  traceback        a Python traceback / uncaught-exception banner in a log
  spawn_failed     a "SPAWN_FAILED" row (quorum -> kanban spawn refused)
  json_broken      a .json file or a .jsonl line that does not parse
  nan_inf          NaN / Infinity / -Infinity in a JSON-ish artifact
  ok_without_card  a success-looking ledger row (error null) with kanban_card_id null
  repeated_line    one non-trivial line repeated >= 40x consecutively (loop/livelock)

CLI: python scripts/glitch_scan.py [paths...]   (default: reports/ logs/)
Output: `path:line: rule — detail` per finding, then `SUMMARY: findings=N files_scanned=M`.
Exit: 0 clean, 1 findings, 2 usage error. No network, read-only.
"""
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCAN_EXTENSIONS = {".log", ".out", ".txt", ".json", ".jsonl"}
# .md is prose (dream reports describe the checks); signatures are for artifacts only.
SIGNATURE_SUFFIXES = {".log", ".out", ".txt", ".jsonl"}
DEFAULT_PATHS = ["reports", "logs"]
TRACEBACK_RX = re.compile(r"Traceback \(most recent call last\)|Exception in thread")
NAN_INF_RX = re.compile(r"(?<![\w\"])-?(?:NaN|Infinity)(?![\w\"])")
REPEATED_MIN = 40
REPEATED_MIN_LEN = 12


def _iter_files(raw_paths, base_dir):
    """Yield files under the given paths (dirs walked; unknown suffixes skipped)."""
    seen = set()
    for raw in raw_paths:
        p = Path(raw)
        if not p.is_absolute():
            p = base_dir / p
        if p.is_file():
            cand = [p]
        elif p.is_dir():
            cand = [f for f in sorted(p.rglob("*")) if f.is_file()]
        else:
            yield p, "missing"
            continue
        for f in cand:
            if f.suffix.lower() not in SCAN_EXTENSIONS:
                continue
            key = str(f.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            yield f, None


def _ok_without_card(obj):
    """Ledger success row without a card id: the spawn-bug signature."""
    if not isinstance(obj, dict):
        return False
    if "kanban_card_id" not in obj:
        return False
    if obj.get("kanban_card_id") is not None:
        return False
    err = obj.get("error")
    return err is None or str(err).strip().lower() in ("", "none", "null")


class LineScanner:
    """Stateful per-line rule engine: scan_file feeds a whole file; glitch_watch
    feeds only the newly appended chunk and carries prev/run across chunks."""

    def __init__(self, suffix, prev=None, run=0):
        self.suffix = suffix
        self.sig = suffix in SIGNATURE_SUFFIXES
        self.prev = prev
        self.run = run

    def feed(self, no, line):
        findings = []
        stripped = line.strip()
        if self.suffix == ".jsonl" and stripped:
            try:
                obj = json.loads(stripped)
                if _ok_without_card(obj):
                    findings.append((no, "ok_without_card", "error=null and kanban_card_id=null"))
            except Exception as e:
                findings.append((no, "json_broken", str(e)[:80]))
        if self.sig:
            if TRACEBACK_RX.search(line):
                findings.append((no, "traceback", stripped[:70]))
            if "SPAWN_FAILED" in line:
                findings.append((no, "spawn_failed", stripped[:70]))
            if NAN_INF_RX.search(line):
                findings.append((no, "nan_inf", stripped[:70]))
        if stripped == self.prev and len(stripped) >= REPEATED_MIN_LEN:
            self.run += 1
        elif len(stripped) >= REPEATED_MIN_LEN:
            self.run = 1
        else:
            self.run = 0
        if self.run == REPEATED_MIN:
            findings.append((no, "repeated_line", f"x{REPEATED_MIN}: {stripped[:50]}"))
        self.prev = stripped
        return findings


def scan_text(text, suffix, scanner=None, start_no=1):
    """Scan a text block with the shared line rules. Returns (findings, scanner)."""
    sc = scanner or LineScanner(suffix)
    out = []
    for i, line in enumerate(text.splitlines()):
        out += sc.feed(start_no + i, line)
    return out, sc


def scan_file(path):
    """Return [(line_no, rule, detail)] for one file. Never raises."""
    findings = []
    suffix = path.suffix.lower()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return [(0, "unreadable", type(e).__name__)]

    if suffix == ".json":
        try:
            json.loads(text)
        except Exception as e:
            findings.append((1, "json_broken", str(e)[:80]))
        return findings

    findings, _ = scan_text(text, suffix)
    return findings


def collect(raw_paths=None, base_dir=None):
    """(findings, files_scanned, missing_paths)."""
    base = Path(base_dir) if base_dir else REPO_ROOT
    raw = list(raw_paths) if raw_paths else list(DEFAULT_PATHS)
    findings, scanned, missing = [], 0, []
    for f, err in _iter_files(raw, base):
        if err:
            missing.append(str(f))
            continue
        scanned += 1
        for no, rule, detail in scan_file(f):
            try:
                disp = f.resolve().relative_to(base.resolve()).as_posix()
            except Exception:
                disp = f.as_posix()
            findings.append((disp, no, rule, detail))
    return findings, scanned, missing


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    findings, scanned, missing = collect(args or None)
    for path, no, rule, detail in findings:
        print(f"{path}:{no}: {rule} \u2014 {detail}")
    for m in missing:
        print(f"warning: path not found: {m}", file=sys.stderr)
    print(f"SUMMARY: findings={len(findings)} files_scanned={scanned}")
    if missing and not scanned and not findings and args:
        return 2
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
