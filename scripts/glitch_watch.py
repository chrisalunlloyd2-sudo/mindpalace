#!/usr/bin/env python3
"""glitch_watch.py — incremental glitch watchdog for the live artifacts.

Runs glitch_scan's rules over only the bytes appended since the last run, so a
cron can watch reports/ logs/ ledgers continuously without re-reporting the
historical hits (the 181 baseline findings in logs/live-relaunch.out are not
news). Deterministic, offline, read-only apart from its own state file.

State: ~/.mindpalace/glitch_watch_state.json (env MINDPALACE_GLITCH_STATE or
--state). Per file: byte offset, lines consumed, LineScanner prev/run, and for
.json the last parse result.

First sight of a file = baseline: its current content is NOT reported (use
--from-start to scan it). A file that shrinks (rotation/truncation) restarts
at 0. A trailing partial line (no newline yet) waits until it ends.

CLI: python scripts/glitch_watch.py [paths...] [--state PATH] [--from-start] [--reset]
Output: one `path:line: rule — detail` per NEW finding + SUMMARY line; silent
(no output) when clean — cron-friendly. Exit: 0 clean, 1 new findings, 2 usage.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import glitch_scan as gs  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


def default_state_path():
    p = os.environ.get("MINDPALACE_GLITCH_STATE")
    if p:
        return Path(p)
    return Path(os.path.expanduser("~")) / ".mindpalace" / "glitch_watch_state.json"


def _load_state(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _json_state(f):
    try:
        json.loads(Path(f).read_text(encoding="utf-8", errors="replace"))
        return ""
    except Exception as e:
        return str(e)[:80]


def watch(paths=None, base_dir=None, state_path=None, from_start=False, reset=False, save=True):
    """Scan bytes appended since the last run.

    Returns (findings[(disp, line, rule, detail)], files, changed, missing)."""
    base = Path(base_dir) if base_dir else REPO_ROOT
    raw = list(paths) if paths else list(gs.DEFAULT_PATHS)
    st_path = Path(state_path) if state_path else default_state_path()
    state = {} if reset else _load_state(st_path)
    findings, files, changed, missing = [], 0, 0, []

    for f, err in gs._iter_files(raw, base):
        if err:
            missing.append(str(f))
            continue
        suffix = f.suffix.lower()
        if suffix not in gs.SCAN_EXTENSIONS:
            continue
        files += 1
        try:
            size = f.stat().st_size
            disp = f.resolve().relative_to(base.resolve()).as_posix()
        except Exception:
            disp = f.as_posix()
            try:
                size = f.stat().st_size
            except OSError:
                continue
        ent = state.get(disp) or {}
        fresh = not ent

        if suffix == ".json":
            if fresh and not from_start:
                state[disp] = {"json": _json_state(f), "size": size}
                continue
            d = _json_state(f)
            if d != ent.get("json", ""):
                if d:
                    findings.append((disp, 1, "json_broken", d))
                state[disp] = {"json": d, "size": size}
                changed += 1
            elif ent.get("size") != size:
                state[disp] = {"json": d, "size": size}
            continue

        if fresh and not from_start:
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            state[disp] = {"offset": size, "line": text.count("\n"), "prev": None, "run": 0}
            continue

        off = int(ent.get("offset", 0))
        if size < off:                      # rotated / truncated: start over
            off, ent["line"], ent["prev"], ent["run"] = 0, 0, None, 0
        if size == off:
            if ent:
                state[disp] = ent
            continue
        try:
            with open(f, "rb") as fh:
                fh.seek(off)
                rawbytes = fh.read(size - off)
        except OSError:
            continue
        cut = rawbytes.rfind(b"\n")
        if cut < 0:                          # partial line only: wait for the newline
            if ent:
                state[disp] = ent
            continue
        complete = rawbytes[: cut + 1]
        text = complete.decode("utf-8", errors="replace")
        sc = gs.LineScanner(suffix, prev=ent.get("prev"), run=int(ent.get("run", 0)))
        start_no = int(ent.get("line", 0)) + 1
        new, sc = gs.scan_text(text, suffix, scanner=sc, start_no=start_no)
        for no, rule, detail in new:
            findings.append((disp, no, rule, detail))
        state[disp] = {"offset": off + len(complete), "line": start_no + text.count("\n") - 1,
                       "prev": sc.prev, "run": sc.run}
        changed += 1

    if save:
        _save_state(st_path, state)
    return findings, files, changed, missing


def main(argv=None):
    ap = argparse.ArgumentParser(description="incremental glitch watchdog")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--state", default=None)
    ap.add_argument("--base", default=None)
    ap.add_argument("--from-start", action="store_true")
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args(argv)
    findings, files, changed, missing = watch(
        a.paths or None, base_dir=a.base, state_path=a.state,
        from_start=a.from_start, reset=a.reset)
    if findings:
        for path, no, rule, detail in findings:
            print(f"{path}:{no}: {rule} \u2014 {detail}")
        print(f"SUMMARY: new={len(findings)} files={files} changed={changed}")
        return 1
    if missing and not files and a.paths:
        for m in missing:
            print(f"warning: path not found: {m}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
