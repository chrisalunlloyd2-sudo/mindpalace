#!/usr/bin/env python3
"""secret_sweep.py -- deterministic, offline secret scanner (#472 deliverable 3).

Why this exists: agent-written docs, reports, changelogs and chat logs have
leaked credential-shaped strings (tokens, PATs in remote URLs, private-key
headers, private tailnet hostnames/IPs) in the past. This tool is the cheap
pre-commit / pre-publish sweep: stdlib only, no network, no model calls, no
ANSI colors, stable output ordering.

Usage:
  python scripts/secret_sweep.py                # repo defaults
  python scripts/secret_sweep.py docs reports   # explicit files/dirs

With no paths it scans the repo's defaults (relative to the repo root):
  reports/, docs/, CHANGELOG.md (if present), chat_logs/ (if present)

Directories are walked recursively over:
  .md .txt .json .yml .yaml .sh .py .csv

Detected patterns (one regex each, named):
  github_token   ghp_/gho_/ghu_/ghs_/ghr_ + 36+ alnum
  aws_key        AKIA + 16 [0-9A-Z]
  private_key    -----BEGIN [A-Z ]*PRIVATE KEY-----
  tailnet_host   <label>.ts.net
  tailnet_ip     100.64.0.0/10 addresses
  bearer         Authorization: Bearer <token>
  pat_in_url     https://user:<secret>@github.com
  slack_token    xox[baprs]-...
  openai_key     sk-...

Allowlist: a match is skipped when its line (case-insensitive) contains one
of ALLOW_SUBSTRINGS (placeholder, example, redacted, <token>, xxx) or when
the matched literal itself is listed in ALLOW (empty by default).

Output:
  path:line: pattern <em-dash> <first 10 chars of match><ellipsis>
  SUMMARY: findings=N files_scanned=M

Exit: 0 = no findings, 1 = findings, 2 = usage error.
"""
import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SCAN_EXTENSIONS = {".md", ".txt", ".json", ".yml", ".yaml", ".sh", ".py", ".csv"}

# Default scan targets, relative to REPO_ROOT; missing ones are skipped.
DEFAULT_PATHS = ["reports", "docs", "CHANGELOG.md", "chat_logs"]

# Literal matched strings that are benign and should never be reported.
# Empty by default -- add entries only with a comment explaining why.
ALLOW = [
]

# Case-insensitive line substrings that mark a line as documentation/placeholder.
ALLOW_SUBSTRINGS = ("placeholder", "example", "redacted", "<token>", "xxx")

PATTERNS = [
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("tailnet_host", re.compile(r"[A-Za-z0-9-]+\.ts\.net")),
    (
        "tailnet_ip",
        re.compile(r"100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}"),
    ),
    ("bearer", re.compile(r"Authorization:\s*Bearer\s+[A-Za-z0-9._-]{20,}")),
    ("pat_in_url", re.compile(r"https?://[^/\s:@]+:[^/\s@]{10,}@github\.com")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("openai_key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
]

EM_DASH = "\u2014"
ELLIPSIS = "\u2026"


def is_allowlisted_line(line, match_text):
    """True when the line marks a placeholder/example or the literal is allowed."""
    if match_text in ALLOW:
        return True
    lowered = line.lower()
    return any(token in lowered for token in ALLOW_SUBSTRINGS)


def scan_text(text):
    """Return [(line_no, pattern_name, first_10_chars)] for one blob of text."""
    findings = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if "\x00" in line:
            continue
        for order, (name, regex) in enumerate(PATTERNS):
            for match in regex.finditer(line):
                literal = match.group(0)
                if is_allowlisted_line(line, literal):
                    continue
                findings.append((line_no, order, name, literal[:10]))
    findings.sort(key=lambda item: (item[0], item[1]))
    return [(line_no, name, prefix) for line_no, _, name, prefix in findings]


def scan_file(path):
    """Read a file (utf-8, replacement chars) and return its findings."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return scan_text(text)


def display_path(path):
    """Stable display path: repo-relative when under the repo, else as given."""
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def collect_files(raw_paths, base_dir, strict):
    """Resolve explicit inputs into (files, missing). Dirs walk recursively."""
    files = []
    missing = []
    seen = set()

    def add(candidate):
        key = candidate.resolve()
        if key not in seen:
            seen.add(key)
            files.append(candidate)

    for raw in raw_paths:
        path = Path(raw)
        if not path.is_absolute():
            path = base_dir / path
        if not path.exists():
            if strict:
                missing.append(raw)
            continue
        if path.is_file():
            add(path)
        elif path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and child.suffix.lower() in SCAN_EXTENSIONS:
                    add(child)
        elif strict:
            missing.append(raw)
    return files, missing


def build_parser():
    parser = argparse.ArgumentParser(
        prog="secret_sweep.py",
        description="Deterministic offline secret sweep for repo docs/reports.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="files or directories to scan (default: repo reports/, docs/, "
        "CHANGELOG.md, chat_logs/)",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.paths:
        raw_paths = args.paths
        base_dir = Path.cwd()
        strict = True
    else:
        raw_paths = DEFAULT_PATHS
        base_dir = REPO_ROOT
        strict = False

    files, missing = collect_files(raw_paths, base_dir, strict)
    if missing:
        for raw in missing:
            print("secret_sweep: path not found: %s" % raw, file=sys.stderr)
        return 2

    lines = []
    total_findings = 0
    files_scanned = 0

    for path in files:
        findings = scan_file(path)
        if findings is None:
            continue
        files_scanned += 1
        shown = display_path(path)
        for line_no, name, prefix in findings:
            total_findings += 1
            lines.append(
                "%s:%d: %s %s %s%s" % (shown, line_no, name, EM_DASH, prefix, ELLIPSIS)
            )

    for line in lines:
        print(line)
    print("SUMMARY: findings=%d files_scanned=%d" % (total_findings, files_scanned))
    return 1 if total_findings else 0


if __name__ == "__main__":
    sys.exit(main())
