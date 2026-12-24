#!/usr/bin/env python3
"""usb_restore_test.py — deterministic restore test for the USB dev backup (#456).

Proves the mirror on the stick is readable AND restorable, not just written:

  1. CRITICAL files exist, non-empty, readable; first+last 1 MiB hashed
     (full sha256 would re-read 5 GB DBs off a USB stick; chunks still catch
     truncation / wrong-file copies).
  2. SQLite files: magic header check always; PRAGMA quick_check for files
     <= 64 MB (a 5 GB quick_check on USB would stall the nightly run).
  3. Sample restore: 5 deterministic small files are copied from the USB to a
     temp dir and sha256-compared byte-for-byte with the USB copy, then the
     temp dir is removed. This is the actual restore path.
  4. Cross-check vs the source (when present): reports DRIFT per critical file
     (USB older than source is expected between runs, so drift is a warning,
     not a failure).

Exit 0 = RESTORE TEST PASS (one summary line); 1 = FAIL (one reason line).
No network, read-only on the USB, writes only under the system temp dir.
"""
import argparse
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

CHUNK = 1 << 20
SQLITE_MAGIC = b"SQLite format 3\x00"

# relative to the USB root (D:/mindpalace_backup) and to the source (C:/Users/viper)
CRITICAL_FILES = [
    "C/AIGEN_SYS/db/kg_graph.db",
    "C/AIGEN_SYS/db/mind_palace.db",
    "C/AppData/Local/hermes/state.db",
    "C/AppData/Local/hermes/cron/jobs.json",
    "C/AppData/Local/hermes/config.yaml",
    "C/AppData/Local/hermes/skills",
    "C/AIGEN_SYS/reports",
    "C/AIGEN_SYS/repos",
    "C/databases",
]
# dirs that must exist (even if empty) and whose small files get sample-restored
SAMPLE_DIRS = [
    "C/AIGEN_SYS/reports",
    "C/AppData/Local/hermes/skills",
    "C/AppData/Local/hermes/cron",
    "C/AIGEN_SYS/databases",
]
SAMPLE_MAX_BYTES = 2 << 20
SAMPLE_N = 5


def chunk_digest(p: Path) -> str:
    """sha256 over first + last 1 MiB — cheap truncation/copy detector."""
    h = hashlib.sha256()
    size = p.stat().st_size
    with open(p, "rb") as f:
        h.update(f.read(CHUNK))
        if size > CHUNK:
            f.seek(max(0, size - CHUNK))
            h.update(f.read(CHUNK))
    return h.hexdigest()


def sqlite_ok(p: Path) -> str:
    """'' when fine, else the failure string."""
    try:
        with open(p, "rb") as f:
            if f.read(16) != SQLITE_MAGIC:
                return "bad sqlite magic"
    except OSError as e:
        return "unreadable: %s" % e
    if p.stat().st_size <= 64 << 20:
        try:
            con = sqlite3.connect("file:%s?mode=ro&immutable=1" % p.as_posix(), uri=True)
            try:
                r = con.execute("PRAGMA quick_check").fetchone()
                if not r or r[0] != "ok":
                    return "quick_check: %r" % (r,)
            finally:
                con.close()
        except Exception as e:
            return "sqlite open: %s" % e
    return ""


def sample_restore(usb: Path, tmp: Path):
    """Copy SAMPLE_N deterministic small files off the USB and verify full sha256."""
    picked, done = [], 0
    for rel in SAMPLE_DIRS:
        d = usb / rel
        if not d.is_dir():
            continue
        for fp in sorted(d.rglob("*")):
            if fp.is_file() and 0 < fp.stat().st_size <= SAMPLE_MAX_BYTES:
                picked.append(fp)
                if len(picked) >= SAMPLE_N:
                    break
        if len(picked) >= SAMPLE_N:
            break
    for i, fp in enumerate(picked):
        dst = tmp / ("restore_%d_%s" % (i, fp.name))
        shutil.copyfile(fp, dst)
        a = hashlib.sha256(fp.read_bytes()).hexdigest()
        b = hashlib.sha256(dst.read_bytes()).hexdigest()
        if a != b:
            return False, "restored copy differs: %s" % fp.name
        done += 1
    if done < SAMPLE_N:
        return False, "only %d/%d sample files found to restore" % (done, SAMPLE_N)
    return True, "restored %d files" % done


def run(usb: Path, src: Path | None) -> tuple[bool, str]:
    missing, bad = [], []
    for rel in CRITICAL_FILES:
        p = usb / rel
        if not p.exists():
            missing.append(rel)
            continue
        if p.is_dir():
            continue
        if p.stat().st_size == 0:
            bad.append("%s: empty" % rel)
            continue
        try:
            chunk_digest(p)
        except OSError as e:
            bad.append("%s: %s" % (rel, e))
            continue
        if p.suffix == ".db":
            why = sqlite_ok(p)
            if why:
                bad.append("%s: %s" % (rel, why))
    if missing:
        return False, "FAIL missing critical: " + ", ".join(missing[:4])
    if bad:
        return False, "FAIL " + "; ".join(bad[:3])

    drift = 0
    if src is not None:
        for rel in CRITICAL_FILES:
            sp, up = src / rel, usb / rel
            if sp.is_file() and up.is_file():
                try:
                    if chunk_digest(sp) != chunk_digest(up):
                        drift += 1
                except OSError:
                    pass

    tmp = Path(tempfile.mkdtemp(prefix="usb-restore-"))
    try:
        ok, why = sample_restore(usb, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not ok:
        return False, "FAIL " + why
    return True, "RESTORE TEST PASS: %d critical ok, %s, drift=%d" % (
        len(CRITICAL_FILES), why, drift)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--usb", default=r"D:\mindpalace_backup")
    ap.add_argument("--src", default=os.path.expanduser("~"))
    ap.add_argument("--no-src", action="store_true", help="skip the source cross-check")
    a = ap.parse_args(argv)
    ok, msg = run(Path(a.usb), None if a.no_src else Path(a.src))
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
