"""dbwarden v1 (TODO 7): the health keeper for the six stores. It never deletes anything: old snapshots are PARKED, a corrupt
store is QUARANTINED (moved), and every step is an event in the action log.

    w = DBWarden(base, snaps, park, quarantine, log=ActionLog(...))
    w.integrity("gemstore")                 # integrity_check + quick_check
    m = w.snapshot("gemstore")              # dated, online (sqlite backup API: writers keep going), sha256 manifest
    w.verify_snapshot(m["path"])            # hash + integrity + row count against the manifest
    w.restore_drill(m["path"], scratch)     # restore to scratch and verify: proven, not assumed
    w.lock_audit()                          # WAL mode, WAL size, write slot held?, recent slow holders by name
    w.checkpoint("gemstore")                # PASSIVE anywhere; TRUNCATE/RESTART only inside an announced window
    w.rotate_snapshots("gemstore", keep=3)  # older ones moved to the park folder
    w.heal("gemstore")                      # corrupt -> quarantine -> restore the newest VERIFIED snapshot -> verify
"""
import hashlib
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from . import actionlog, guard, stores

WHO = "dbwarden"


class QuarantineBlocked(OSError):
    """A store file is held open elsewhere and cannot be moved; nothing was moved."""

SNAP_RE = r"^(?P<store>[a-z]+)-(?P<ts>\d{8}T\d{6}Z)(?:-(?P<n>\d+))?\.sqlite$"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000.0, 1)


class DBWarden:
    def __init__(self, base, snaps, park, quarantine, log=None, clock=time.time, windows=None, wal_warn_bytes=8 << 20):
        self.base, self.snaps, self.park, self.quar = Path(base), Path(snaps), Path(park), Path(quarantine)
        self.clock, self.wal_warn = clock, wal_warn_bytes
        self.spec = stores.load_spec()
        self.log = log or actionlog.ActionLog(actionlog.ListSink(), stores.infra_regions(), clock)
        self.windows = windows or guard.Windows(self.log.event)

    def _say(self, verb, store, count=0, ok=True, detail=None):
        self.log.log(WHO, verb, store, None, count, ok, detail)

    def _stamp(self):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(self.clock()))

    # ---- integrity ----
    def integrity(self, store, path=None):
        """{'ok', 'integrity', 'quick', 'ms'}; a file that cannot even be opened as a database is a failure, not an exception."""
        t0 = time.perf_counter()
        path = Path(path) if path else stores.db_path(store, self.base, self.spec)
        try:
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                full = [r[0] for r in conn.execute("PRAGMA integrity_check")]
                quick = [r[0] for r in conn.execute("PRAGMA quick_check")]
            finally:
                conn.close()
        except sqlite3.Error as e:
            res = {"ok": False, "integrity": f"{type(e).__name__}: {str(e)[:80]}", "quick": "n/a", "ms": _ms(t0)}
        else:
            ok = full == ["ok"] and quick == ["ok"]
            res = {"ok": ok, "integrity": "ok" if full == ["ok"] else "; ".join(full)[:120],
                   "quick": "ok" if quick == ["ok"] else "; ".join(quick)[:120], "ms": _ms(t0)}
        self._say("integrity", store, 0, res["ok"], f"{res['integrity']} {res['ms']}ms")
        return res

    # ---- snapshots ----
    def snapshot_dir(self, store):
        return self.snaps / store

    def snapshot(self, store, backup_pages=256, backup_sleep=0.0):
        """Online dated copy via the backup API (readers and writers keep going), one self-contained file, with a sha256 manifest."""
        t0 = time.perf_counter()
        d = self.snapshot_dir(store)
        d.mkdir(parents=True, exist_ok=True)
        stamp, n = self._stamp(), 0
        while (d / f"{store}-{stamp}{'' if not n else '-' + str(n)}.sqlite").exists():
            n += 1
        name = f"{store}-{stamp}{'' if not n else '-' + str(n)}.sqlite"
        final, tmp = d / name, d / (name + ".tmp")
        src = stores.connect(store, self.base, spec=self.spec, create=False)
        try:
            dst = sqlite3.connect(str(tmp))
            try:
                src.backup(dst, pages=backup_pages, sleep=backup_sleep)
                dst.execute("PRAGMA journal_mode=DELETE")
                full = [r[0] for r in dst.execute("PRAGMA integrity_check")]
                records = dst.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                uv = dst.execute("PRAGMA user_version").fetchone()[0]
            finally:
                dst.close()
        finally:
            src.close()
        if full != ["ok"]:
            os.replace(tmp, d / (name + ".BAD"))
            self._say("snapshot", store, 0, False, "snapshot failed its own integrity check")
            raise RuntimeError(f"snapshot of {store} failed integrity_check: {full[:2]}")
        os.replace(tmp, final)
        man = {"store": store, "file": name, "path": str(final), "ts": int(self.clock()), "iso": stamp, "bytes": final.stat().st_size,
               "sha256": _sha256(final), "records": records, "user_version": uv, "integrity": "ok", "ms": _ms(t0)}
        mtmp = d / (name + ".json.tmp")
        mtmp.write_text(json.dumps(man, sort_keys=True, indent=1), encoding="utf-8")
        os.replace(mtmp, d / (name + ".json"))
        self._say("snapshot", store, records, True, f"{name} {man['bytes']}B {man['ms']}ms")
        return man

    def manifests(self, store):
        """Manifests for the store's snapshots, newest first."""
        out = []
        for p in sorted(self.snapshot_dir(store).glob("*.sqlite.json"), reverse=True):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return sorted(out, key=lambda m: (m["ts"], m["file"]), reverse=True)

    def verify_snapshot(self, path):
        """(ok, reasons). Hash, integrity, row count and schema version must all match the manifest."""
        path = Path(path)
        reasons = []
        mpath = path.with_name(path.name + ".json")
        if not path.exists():
            return False, ["snapshot file is missing"]
        if not mpath.exists():
            return False, ["manifest is missing"]
        try:
            man = json.loads(mpath.read_text(encoding="utf-8"))
        except ValueError:
            return False, ["manifest is not valid JSON"]
        if path.stat().st_size != man["bytes"]:
            reasons.append(f"size {path.stat().st_size} != manifest {man['bytes']}")
        if _sha256(path) != man["sha256"]:
            reasons.append("sha256 differs from the manifest")
        chk = self.integrity(man["store"], path)
        if not chk["ok"]:
            reasons.append("integrity_check: " + chk["integrity"])
        else:
            try:
                c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
                try:
                    n = c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
                    uv = c.execute("PRAGMA user_version").fetchone()[0]
                finally:
                    c.close()
                if n != man["records"]:
                    reasons.append(f"{n} records != manifest {man['records']}")
                if uv != man["user_version"]:
                    reasons.append(f"schema version {uv} != manifest {man['user_version']}")
            except sqlite3.Error as e:
                reasons.append(f"cannot read the snapshot: {type(e).__name__}")
        ok = not reasons
        self._say("verify", man["store"], man["records"], ok, "; ".join(reasons) or path.name)
        return ok, reasons

    # ---- restore drill ----
    def restore_drill(self, snapshot_path, scratch):
        """Restore a snapshot into a scratch folder and prove it works. Never touches the live store."""
        t0 = time.perf_counter()
        snapshot_path, scratch = Path(snapshot_path), Path(scratch)
        scratch.mkdir(parents=True, exist_ok=True)
        ok, reasons = self.verify_snapshot(snapshot_path)
        man = json.loads(snapshot_path.with_name(snapshot_path.name + ".json").read_text(encoding="utf-8")) if ok else None
        res = {"ok": False, "snapshot": snapshot_path.name, "reasons": list(reasons), "checks": {}}
        if ok:
            store = man["store"]
            target = stores.db_path(store, scratch, self.spec)
            shutil.copyfile(snapshot_path, target)
            checks = res["checks"]
            checks["copy_sha256"] = _sha256(target) == man["sha256"]
            conn = stores.connect(store, scratch, spec=self.spec, create=False)
            try:
                checks["integrity"] = stores.integrity(conn) == ("ok", "ok")
                checks["records"] = stores.count(conn) == man["records"]
                checks["schema_version"] = conn.execute("PRAGMA user_version").fetchone()[0] == man["user_version"]
                checks["wal_mode"] = stores.describe(conn)["journal_mode"] == "wal"
                checks["readable"] = isinstance(stores.query(conn, limit=5), list)
            finally:
                conn.close()
            res["ok"] = all(checks.values())
            res["restored_records"] = man["records"]
            res["store"] = store
            if not res["ok"]:
                res["reasons"] = [k for k, v in checks.items() if not v]
        res["duration_ms"] = _ms(t0)
        self._say("restore-drill", res.get("store") or snapshot_path.name.split("-")[0], res.get("restored_records", 0), res["ok"],
                  f"{'PASS' if res['ok'] else 'FAIL'} {res['duration_ms']}ms")
        return res

    # ---- locks ----
    def lock_audit(self, window_s=3600):
        """Per store: WAL mode, WAL size, whether the write slot is held right now, and slow holders seen recently (by name)."""
        findings, now = [], int(self.clock())
        for store in self.spec["stores"]:
            path = stores.db_path(store, self.base, self.spec)
            if not path.exists():
                findings.append({"store": store, "problem": "store file is missing"})
                continue
            # a raw connection: the audit must look, never repair (stores.connect would switch the file back to WAL)
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=rw", uri=True, timeout=0, isolation_level=None)
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                locking = conn.execute("PRAGMA locking_mode").fetchone()[0]
                if mode != "wal":
                    findings.append({"store": store, "problem": f"journal_mode is {mode}, not wal"})
                if locking != "normal":
                    findings.append({"store": store, "problem": f"locking_mode is {locking}"})
                wal = Path(str(path) + "-wal")
                if wal.exists() and wal.stat().st_size > self.wal_warn:
                    findings.append({"store": store, "problem": f"WAL is {wal.stat().st_size} bytes (over {self.wal_warn})"})
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("ROLLBACK")
                except sqlite3.OperationalError as e:
                    findings.append({"store": store, "problem": "the write slot is held right now" if "locked" in str(e) else str(e)[:60]})
            finally:
                conn.close()
        try:
            ac = stores.connect("actionstore", self.base, spec=self.spec, create=False)
            try:
                for r in stores.query(ac, since=now - window_s, kind="slow-holder", limit=200):
                    findings.append({"store": (r["meta"] or {}).get("store"), "problem": "slow holder " + r["source"], "holder": r["source"],
                                     "detail": (r["meta"] or {}).get("detail")})
            finally:
                ac.close()
        except (FileNotFoundError, sqlite3.Error):
            pass
        self._say("lock-audit", None, len(findings), not findings, f"{len(findings)} finding(s)")
        return findings

    def checkpoint(self, store, mode="PASSIVE"):
        """PASSIVE never blocks anyone. TRUNCATE and RESTART need an announced maintenance window."""
        conn = stores.connect(store, self.base, spec=self.spec, create=False)
        try:
            t0 = time.perf_counter()
            if mode.upper() == "PASSIVE":
                row = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
                res = {"busy": row[0], "log_frames": row[1], "checkpointed": row[2]}
            else:
                with self.windows.open(WHO, store, f"wal_checkpoint({mode})"):
                    row = self.windows.execute(conn, store, f"PRAGMA wal_checkpoint({mode.upper()})").fetchone()
                    res = {"busy": row[0], "log_frames": row[1], "checkpointed": row[2]}
            res["ms"] = _ms(t0)
        finally:
            conn.close()
        self._say("checkpoint", store, res["checkpointed"], res["busy"] == 0, f"{mode} {res['ms']}ms")
        return res

    # ---- rotation (move, never delete) ----
    def rotate_snapshots(self, store, keep=3):
        """Keep the newest `keep` snapshots in place; MOVE the rest (and their manifests) to the park folder."""
        moved = []
        pdir = self.park / store
        for m in self.manifests(store)[keep:]:
            pdir.mkdir(parents=True, exist_ok=True)
            for fname in (m["file"], m["file"] + ".json"):
                src = self.snapshot_dir(store) / fname
                if src.exists():
                    dst = pdir / fname
                    if dst.exists():
                        dst = pdir / (f"{int(self.clock())}-" + fname)
                    shutil.move(str(src), str(dst))
            moved.append(m["file"])
        self._say("rotate", store, len(moved), True, f"keep={keep} parked={len(moved)}")
        return moved

    # ---- quarantine + restore ----
    def quarantine(self, store):
        """MOVE a store's files (db, -wal, -shm) to a dated quarantine folder. Nothing is deleted."""
        base = stores.db_path(store, self.base, self.spec)
        qdir = self.quar / f"{store}-{self._stamp()}"
        n = 0
        while qdir.exists():
            n += 1
            qdir = self.quar / f"{store}-{self._stamp()}-{n}"
        qdir.mkdir(parents=True)
        moved = []
        try:
            for suffix in ("", "-wal", "-shm"):
                f = Path(str(base) + suffix)
                if f.exists():
                    self._move_with_retry(f, qdir / f.name)
                    moved.append(f.name)
        except OSError as e:
            for name in reversed(moved):                      # all or nothing: put back what was already moved
                shutil.move(str(qdir / name), str(base.parent / name))
            self._say("quarantine", store, 0, False, f"blocked: {type(e).__name__}; nothing moved")
            raise QuarantineBlocked(f"{store} is held open by another process (Windows will not move an open file); nothing was moved") from e
        self._say("quarantine", store, len(moved), True, str(qdir.name))
        return {"dir": str(qdir), "moved": moved}

    @staticmethod
    def _move_with_retry(src, dst, tries=3, pause=0.2):
        for i in range(tries):
            try:
                shutil.move(str(src), str(dst))
                return
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(pause)

    def restore_from_newest_verified(self, store):
        """Copy the newest snapshot that VERIFIES to the live path (skipping any that fail) and check the result."""
        t0 = time.perf_counter()
        skipped = []
        for m in self.manifests(store):
            ok, reasons = self.verify_snapshot(m["path"])
            if not ok:
                skipped.append({"snapshot": m["file"], "reasons": reasons})
                continue
            live = stores.db_path(store, self.base, self.spec)
            live.parent.mkdir(parents=True, exist_ok=True)
            tmp = live.with_name(live.name + ".restoring")
            shutil.copyfile(m["path"], tmp)
            os.replace(tmp, live)
            conn = stores.connect(store, self.base, spec=self.spec, create=False)
            try:
                good = stores.integrity(conn) == ("ok", "ok") and stores.count(conn) == m["records"]
            finally:
                conn.close()
            self._say("restore", store, m["records"], good, f"{m['file']} {_ms(t0)}ms")
            return {"ok": good, "from": m["file"], "records": m["records"], "skipped": skipped, "ms": _ms(t0), "snapshot_iso": m["iso"]}
        self._say("restore", store, 0, False, "no verified snapshot")
        return {"ok": False, "from": None, "records": 0, "skipped": skipped, "ms": _ms(t0)}

    def heal(self, store):
        """Check the live store; if it is bad, quarantine it and restore the newest verified snapshot. Returns a report with timings."""
        t0 = time.perf_counter()
        before = self.integrity(store)
        rep = {"store": store, "before": before, "healed": False}
        if before["ok"]:
            rep["action"] = "none (healthy)"
        else:
            rep["quarantine"] = self.quarantine(store)
            rep["restore"] = self.restore_from_newest_verified(store)
            rep["healed"] = rep["restore"]["ok"]
            rep["after"] = self.integrity(store) if rep["healed"] else None
            rep["action"] = "quarantined and restored" if rep["healed"] else "quarantined; NO verified snapshot to restore from"
        rep["duration_ms"] = _ms(t0)
        self._say("heal", store, 0, rep["healed"] or before["ok"], rep["action"])
        return rep
