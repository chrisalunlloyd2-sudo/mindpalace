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
  python scripts/secret_sweep.py --commits origin/main..HEAD   # what a branch adds
  python scripts/secret_sweep.py --commits origin/main         # all of history
  python scripts/secret_sweep.py --push origin                 # git pre-push hook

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
  github_pat     github_pat_... (fine-grained; the kind the agents use)
  sk_vendor_key  sk-ant-, sk-or-, sk-proj-, sk-svcacct-, sk-admin-
  google_key     AIza...
  hf_token       hf_...

--commits / --push read the commits themselves, not the working tree: every line
a commit adds, in any text file, plus the commit messages. A secret that one
commit adds and the next removes is still published by a push, so it is found.
They print "commit path:line: pattern" and never any part of the match.
Binary files are counted, not read. --push takes git's pre-push lines on stdin
and looks only at commits the remote does not have yet.

Allowlist: a match is skipped when its line (case-insensitive) contains one
of ALLOW_SUBSTRINGS (placeholder, example, redacted, <token>, xxx) or when
the matched literal itself is listed in ALLOW (empty by default).

Output:
  path:line: pattern <em-dash> <first 10 chars of match><ellipsis>
  SUMMARY: findings=N files_scanned=M

Exit: 0 = no findings, 1 = findings, 2 = usage error or git failure.
"""
import argparse
import re
import subprocess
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
    ("github_pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    (
        "sk_vendor_key",
        re.compile(r"(?<![A-Za-z0-9])sk-(?:ant|or|proj|svcacct|admin)-[A-Za-z0-9_-]{20,}"),
    ),
    ("google_key", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{30,}")),
    ("hf_token", re.compile(r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}")),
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


# Commit-log framing: control characters no diff line can start with.
MSG_START, MSG_END = "\x01", "\x02"
HUNK = re.compile(r"^(@@+) .*?\+(\d+)(?:,\d+)? @@")
ZERO_SHA = re.compile(r"^0+$")


class GitError(RuntimeError):
    pass


def parse_log(lines):
    """Yield (commit, path, line_no, text) for each added line and message line.

    path is None for a file git calls binary (line_no 0, text empty) and
    "(message)" for the commit message.
    """
    commit, path, new_no, parents = "", "", 0, 0
    in_msg, msg_no = False, 0
    for line in lines:
        if line.startswith(MSG_START):
            commit, in_msg, msg_no, parents = line[1:].strip()[:10], True, 0, 0
            continue
        if in_msg:
            if line.startswith(MSG_END):
                in_msg = False
                continue
            msg_no += 1
            yield commit, "(message)", msg_no, line
            continue
        if line.startswith("diff --"):
            path, parents = "", 0
            continue
        hunk = HUNK.match(line)
        if hunk:
            parents, new_no = len(hunk.group(1)) - 1, int(hunk.group(2))
            continue
        if not parents:  # file header, before the first hunk
            if line.startswith("+++ "):
                path = line[4:].strip().strip('"')
                path = path[2:] if path.startswith("b/") else path
            elif line.startswith("Binary files "):
                yield commit, None, 0, ""
            continue
        marks = line[:parents]
        if "-" in marks or line.startswith("\\"):
            continue
        if marks == "+" * parents:  # new in this commit relative to every parent
            yield commit, path, new_no, line[parents:]
        new_no += 1


def git_log(rev_args):
    """Stream the patch log of rev_args as text lines; GitError when git fails."""
    cmd = ["git", "-c", "core.quotepath=false", "log", "-p", "--cc", "-U0",
           "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
           "--src-prefix=a/", "--dst-prefix=b/",
           "--format=%x01%H%n%B%n%x02"] + list(rev_args) + ["--"]
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
        for raw in proc.stdout:
            yield raw.decode("utf-8", errors="replace").rstrip("\r\n")
    if proc.returncode != 0:
        raise GitError("git log failed (exit %d)" % proc.returncode)


def scan_commits(rev_args):
    """Return (findings, commits, binaries); findings = [(commit, path, line, pattern)]."""
    findings, commits, binaries = [], set(), 0
    for commit, path, line_no, text in parse_log(git_log(rev_args)):
        commits.add(commit)
        if path is None:
            binaries += 1
            continue
        for _, name, _ in scan_text(text):
            findings.append((commit, path, line_no, name))
    return findings, len(commits), binaries


def push_rev_args(stdin_lines, remote):
    """Turn git's pre-push lines into rev-list args for the commits being published."""
    tips, known = [], []
    for line in stdin_lines:
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 4:
            raise GitError("unexpected pre-push line")
        _, local_sha, _, remote_sha = parts
        if ZERO_SHA.match(local_sha):  # deleting a remote ref publishes nothing
            continue
        tips.append(local_sha)
        if not ZERO_SHA.match(remote_sha) and subprocess.run(
                ["git", "cat-file", "-e", remote_sha + "^{commit}"],
                stderr=subprocess.DEVNULL).returncode == 0:
            known.append("^" + remote_sha)
    return tips + known + ["--not", "--remotes=" + remote] if tips else []


def commits_main(rev_args, blocking):
    """Scan commits and print the result. blocking = running as the push hook."""
    if blocking and not rev_args:
        return 0
    try:
        findings, commits, binaries = scan_commits(rev_args)
    except (GitError, OSError) as err:
        print("secret_sweep: %s" % err, file=sys.stderr)
        return 2
    if blocking and findings:
        # First line carries the facts: callers often keep only the start of stderr.
        commit, path, line_no, name = findings[0]
        print("secret_sweep: PUSH BLOCKED, %d finding(s), first: %s in %s:%d (%s)"
              % (len(findings), name, path, line_no, commit), file=sys.stderr)
    for commit, path, line_no, name in findings:
        print("%s %s:%d: %s" % (commit, path, line_no, name),
              file=sys.stderr if blocking else sys.stdout)
    if findings or not blocking:
        print("SUMMARY: findings=%d commits_scanned=%d binary_files_skipped=%d"
              % (len(findings), commits, binaries),
              file=sys.stderr if blocking else sys.stdout)
    return 1 if findings else 0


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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--commits", metavar="REVS",
                      help="scan what these commits add, e.g. origin/main..HEAD")
    mode.add_argument("--push", metavar="REMOTE",
                      help="pre-push hook mode: ref lines on stdin")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if (args.commits or args.push) and args.paths:
        parser.error("paths cannot be combined with --commits or --push")
    if args.commits:
        return commits_main(args.commits.split(), blocking=False)
    if args.push:
        try:
            rev_args = push_rev_args(sys.stdin, args.push)
        except (GitError, OSError) as err:
            print("secret_sweep: %s" % err, file=sys.stderr)
            return 2
        return commits_main(rev_args, blocking=True)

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
