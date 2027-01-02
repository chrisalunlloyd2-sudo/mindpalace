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
    w.size_audit()                          # per-store byte caps (db + wal), warn before over
    w.drill_audit()                         # when did a restore drill last PASS per store; overdue or never is reported
    w.nightly_drill()                       # the nightly run: snapshot + restore drill per store, then the drill age in hours; pages on trouble
    w.schema_audit(registry)                # live schema version vs the code and the registry entry
    w.prune_rememberwhen()                  # the decaying store's floor prune and hard cap
    w.vocabulary_audit()                    # the region vocabulary lives in the gemstore as data (the dispenser seeds it)
    w.patrol(pager=fn)                      # probe + integrity + size + schema + locks; a down or unreadable store PAGES

Every public call is one correlation chain: all the events it logs share one `corr`, so who did what and the result trace together.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import SCHEMA_VERSION, actionlog, guard, probe, rememberwhen, schema, stores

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


def _chained(fn):
    """Run the method inside one correlation chain (see DBWarden._chain)."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self._chain(fn.__name__):
            return fn(self, *a, **kw)
    return wrapper


class DBWarden:
    def __init__(self, base, snaps, park, quarantine, log=None, clock=time.time, windows=None, wal_warn_bytes=None, pager=None, registry=None):
        self.base, self.snaps, self.park, self.quar = Path(base), Path(snaps), Path(park), Path(quarantine)
        self.clock = clock
        self.registry = registry
        self.spec = stores.load_spec() if registry is None else _registry().bind(stores.load_spec(), registry)
        self.wal_warn = wal_warn_bytes if wal_warn_bytes is not None else self.spec["size_caps"]["wal_warn_bytes"]
        self.log = log or actionlog.ActionLog(actionlog.ListSink(), stores.infra_regions(), clock)
        self.pager, self._corr = pager, None
        self.windows = windows or guard.Windows(lambda ev: self.log.event(dict(ev, corr=self._corr)))

    @contextmanager
    def _chain(self, op):
        """One correlation chain per outermost call; a nested call (heal -> integrity) joins its caller's chain."""
        if self._corr is not None:
            yield self._corr
            return
        self._corr = actionlog.new_corr("dbw-" + op, self.clock)
        try:
            yield self._corr
        finally:
            self._corr = None

    def _say(self, verb, store, count=0, ok=True, detail=None):
        self.log.log(WHO, verb, store, None, count, ok, detail, self._corr)

    def _stamp(self):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(self.clock()))

    # ---- integrity ----
    @_chained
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

    @_chained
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

    @_chained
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
    @_chained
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
    @_chained
    def lock_audit(self, window_s=3600):
        """Per store: WAL mode, WAL size, whether the write slot is held right now, and slow holders seen recently (by name)."""
        findings, now = [], int(self.clock())
        for store in self.spec["stores"]:
            path = stores.db_path(store, self.base, self.spec)
            if not path.exists():
                findings.append({"store": store, "problem": "store file is missing"})
                continue
            # a raw connection: the audit must look, never repair (stores.connect would switch the file back to WAL)
            try:
                conn = sqlite3.connect(f"file:{path.as_posix()}?mode=rw", uri=True, timeout=0, isolation_level=None)
                conn.execute("PRAGMA schema_version").fetchone()                  # the first read: an unreadable file fails here
            except sqlite3.Error as e:
                findings.append({"store": store, "problem": f"cannot read the store: {type(e).__name__}"})
                try:
                    conn.close()
                except (NameError, sqlite3.Error):
                    pass
                continue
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

    @_chained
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
    @_chained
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

    @_chained
    def rotate_store(self, store, threshold=None):
        """Rotate a store that has reached its rotate_bytes: take a snapshot and verify it, then inside an announced maintenance window
        checkpoint it, MOVE the live files to the park folder under a dated name and start a fresh empty store in the same place.
        Nothing is deleted, and nothing moves unless the snapshot verified. A file another process holds open is not moved
        (the owner closes its handle inside the window): -> {'rotated': False, 'why': ...} and the store is left as it was."""
        thr = threshold if threshold is not None else self.spec["stores"][store].get("rotate_bytes")
        base = stores.db_path(store, self.base, self.spec)
        total = sum(Path(str(base) + suf).stat().st_size for suf in ("", "-wal", "-shm") if Path(str(base) + suf).exists())
        if thr is None:
            return {"rotated": False, "why": "this store has no rotate_bytes", "bytes": total}
        if total < int(thr):
            return {"rotated": False, "why": "below the threshold", "bytes": total, "threshold": int(thr)}
        snap = self.snapshot(store)
        ok, why = self.verify_snapshot(Path(snap["path"]))
        if not ok:
            self._say("rotate-store", store, total, False, "snapshot did not verify: " + "; ".join(why)[:80])
            return {"rotated": False, "why": "the snapshot did not verify", "problems": why, "bytes": total}
        pdir = self.park / store
        pdir.mkdir(parents=True, exist_ok=True)
        parked = pdir / f"{store}-rotated-{self._stamp()}.sqlite"
        n = 0
        while parked.exists():
            n += 1
            parked = pdir / f"{store}-rotated-{self._stamp()}-{n}.sqlite"
        moved = []
        with self.windows.open(WHO, store, "rotate"):
            conn = stores.connect(store, self.base, spec=self.spec, create=False)
            try:
                self.windows.execute(conn, store, "PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            finally:
                conn.close()
            try:
                for suf in ("", "-wal", "-shm"):
                    f = Path(str(base) + suf)
                    if f.exists():
                        dst = Path(str(parked) + suf)
                        shutil.move(str(f), str(dst))
                        moved.append((f, dst))
            except OSError as e:
                for f, dst in reversed(moved):          # put back what was moved: a half-rotated store is worse than an unrotated one
                    shutil.move(str(dst), str(f))
                self._say("rotate-store", store, total, False, f"not moved: {type(e).__name__}")
                return {"rotated": False, "why": f"the store files could not be moved ({type(e).__name__})", "bytes": total}
            stores.connect(store, self.base, spec=self.spec).close()
        self._say("rotate-store", store, total, True, f"parked {parked.name}")
        return {"rotated": True, "bytes": total, "threshold": int(thr), "parked": str(parked), "snapshot": snap["file"]}

    # ---- quarantine + restore ----
    @_chained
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

    @_chained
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

    @_chained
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

    # ---- restore-drill age: a drill that is not repeated is an assumption again ----
    @_chained
    def drill_audit(self, max_age_s=None):
        """Per store: when did a restore drill last PASS (read from the action log), and is it older than max_age_s?
        -> list of {'store', 'last_pass_ts', 'age_s', 'state'} with state ok | overdue | never. Reports; it does not run a drill."""
        limit = int(max_age_s if max_age_s is not None else self.spec["restore_drill"]["max_age_s"])
        now, newest = int(self.clock()), {}
        try:
            ac = stores.connect("actionstore", self.base, spec=self.spec, create=False)
            try:
                for r in stores.query(ac, kind="restore-drill", limit=2000):
                    m = r["meta"] or {}
                    if m.get("ok") and m.get("store") and m["store"] not in newest:
                        newest[m["store"]] = r["ts"]
            finally:
                ac.close()
        except (FileNotFoundError, sqlite3.Error):
            pass
        out = []
        for store in self.spec["stores"]:
            ts = newest.get(store)
            age = None if ts is None else max(0, now - ts)
            out.append({"store": store, "last_pass_ts": ts, "age_s": age, "state": "never" if ts is None else "overdue" if age > limit else "ok"})
        bad = [x for x in out if x["state"] != "ok"]
        self._say("drill-audit", None, len(bad), not bad, f"{len(bad)} of {len(out)} stores not drilled within {limit}s")
        return out

    @_chained
    def nightly_drill(self, keep=3, max_age_s=None):
        """The nightly run: per store take a verified snapshot, restore it into a throwaway scratch folder and prove it (restore_drill),
        park snapshots beyond `keep` (moved, never deleted), then audit the drill age. A store whose snapshot or drill fails, or that is
        still overdue or never drilled afterwards, PAGES with its reason. The live stores are only read (the backup API).
        -> {'corr', 'drills': [{'store', 'ok', 'reason', 'ms'}], 'audit': [... + 'age_h'], 'oldest_age_h', 'failed', 'overdue', 'never', 'ok', 'ms'}
        oldest_age_h = hours since the OLDEST store's last passing drill (None while any store has never passed)."""
        t0, drills, failed = time.perf_counter(), [], []
        for store in self.spec["stores"]:
            t1 = time.perf_counter()
            try:
                man = self.snapshot(store)
                with tempfile.TemporaryDirectory(prefix="swarmdb-drill-") as scratch:
                    res = self.restore_drill(man["path"], scratch)
                ok, why = bool(res["ok"]), ",".join(res["reasons"])
                self.rotate_snapshots(store, keep=keep)
            except Exception as e:                                   # a store that cannot be snapshotted is a failed drill, not a crash
                ok, why = False, f"{type(e).__name__}: {str(e)[:80]}"
            drills.append({"store": store, "ok": ok, "reason": why, "ms": _ms(t1)})
            if not ok:
                failed.append(store)
                self._page(store, "restore drill failed: " + why)
        audit = self.drill_audit(max_age_s)
        now = int(self.clock())
        for row in audit:
            row["age_h"] = None if row["age_s"] is None else round(row["age_s"] / 3600.0, 2)
            if row["state"] != "ok" and row["store"] not in failed:
                self._page(row["store"], f"restore drill {row['state']}")
        overdue = [r["store"] for r in audit if r["state"] == "overdue"]
        never = [r["store"] for r in audit if r["state"] == "never"]
        ages = [r["age_s"] for r in audit if r["age_s"] is not None]
        oldest = None if never or not ages else round(max(ages) / 3600.0, 2)
        rep = {"corr": self._corr, "drills": drills, "audit": audit, "oldest_age_h": oldest, "failed": failed, "overdue": overdue, "never": never,
               "ok": not failed and not overdue and not never, "ms": _ms(t0)}
        self._say("nightly-drill", None, len(drills), rep["ok"],
                  f"stores={len(drills)} failed={len(failed)} overdue={len(overdue)} never={len(never)} oldest_age_h={oldest} {rep['ms']}ms")
        return rep

    # ---- size caps ----
    @_chained
    def size_audit(self):
        """Per store: bytes on disk (db + wal + shm) against its cap from the store table. state = ok | warn (>= warn_fraction) | over.
        Nothing is deleted here: an over-cap store is reported, and the owner of the data decides (the decaying store is pruned by
        prune_rememberwhen; the others are rotated by move)."""
        warn_at, out = float(self.spec["size_caps"]["warn_fraction"]), []
        for store, s in self.spec["stores"].items():
            base = stores.db_path(store, self.base, self.spec)
            total = sum(Path(str(base) + suf).stat().st_size for suf in ("", "-wal", "-shm") if Path(str(base) + suf).exists())
            cap = int(s["max_bytes"])
            rot = s.get("rotate_bytes")
            due = rot is not None and total >= int(rot)
            state = "over" if total >= cap else "warn" if (total >= warn_at * cap or due) else "ok"
            wal = Path(str(base) + "-wal")
            out.append({"store": store, "bytes": total, "max_bytes": cap, "fraction": round(total / cap, 4), "state": state,
                        "wal_bytes": wal.stat().st_size if wal.exists() else 0, "rotate_bytes": rot, "rotate_due": due})
            self._say("size-audit", store, total, state == "ok", f"{state} {total}B of {cap}B")
        return out

    # ---- schema versions ----
    @_chained
    def schema_audit(self, registry=None):
        """Per store: the live schema version (PRAGMA user_version and store_meta) must equal the code's, and the registry's entry if given.
        -> list of findings (empty = all agree). A store that cannot be read is a finding, not an exception."""
        registry = self.registry if registry is None else registry
        findings = []
        for store in self.spec["stores"]:
            path = stores.db_path(store, self.base, self.spec)
            if not path.exists():
                findings.append({"store": store, "problem": "store file is missing"})
                continue
            try:
                conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=5)
                try:
                    uv = conn.execute("PRAGMA user_version").fetchone()[0]
                    mv = conn.execute("SELECT value FROM store_meta WHERE key='schema_version'").fetchone()
                finally:
                    conn.close()
            except sqlite3.Error as e:
                findings.append({"store": store, "problem": f"cannot read the schema version: {type(e).__name__}"})
                continue
            want = SCHEMA_VERSION if registry is None else registry_expected(registry, store)
            if uv != SCHEMA_VERSION:
                findings.append({"store": store, "problem": f"user_version {uv} != code schema version {SCHEMA_VERSION}"})
            if mv is None or str(mv[0]) != str(uv):
                findings.append({"store": store, "problem": f"store_meta schema_version {mv[0] if mv else None} != user_version {uv}"})
            if registry is not None and uv != want:
                findings.append({"store": store, "problem": f"user_version {uv} != registry schema version {want}"})
        self._say("schema-audit", None, len(findings), not findings, f"{len(findings)} finding(s)")
        return findings

    # ---- rememberwhen prune (dbwarden runs it; the math lives in rememberwhen.py) ----
    @_chained
    def prune_rememberwhen(self, config=None):
        """Floor prune then hard cap. Returns the counts and timings; every removal is logged by name under this call's chain."""
        t0 = time.perf_counter()
        conn = stores.connect("rememberwhen", self.base, spec=self.spec, create=False)
        try:
            rw = rememberwhen.RememberWhen(conn, config=config, clock=self.clock, log=self.log)
            rw.corr = self._corr
            before = rw.count()
            floor_gone = rw.prune()
            cap_gone = rw.enforce_cap()
            res = {"before": before, "pruned_below_floor": len(floor_gone), "evicted_for_cap": len(cap_gone), "after": rw.count(), "ms": _ms(t0)}
        finally:
            conn.close()
        self._say("prune", "rememberwhen", res["pruned_below_floor"] + res["evicted_for_cap"], True,
                  f"{res['before']}->{res['after']} floor={res['pruned_below_floor']} cap={res['evicted_for_cap']} {res['ms']}ms")
        return res

    # ---- the region vocabulary lives in the gemstore as data (the dispenser seeds it; dbwarden only checks) ----
    @_chained
    def vocabulary_audit(self, codes=None):
        """The vocabulary file and the gemstore must name the same codes. -> {'ok', 'missing_in_gemstore', 'extra_in_gemstore'}."""
        want = set(codes if codes is not None else schema.load_vocabulary()[0])
        conn = stores.connect("gemstore", self.base, spec=self.spec, create=False)
        try:
            have = {r["regions"][0] for r in stores.query(conn, kind="region", limit=10000)}
        finally:
            conn.close()
        res = {"ok": want == have, "missing_in_gemstore": sorted(want - have), "extra_in_gemstore": sorted(have - want)}
        self._say("vocabulary-audit", "gemstore", len(res["missing_in_gemstore"]) + len(res["extra_in_gemstore"]), res["ok"],
                  f"missing={res['missing_in_gemstore']} extra={res['extra_in_gemstore']}")
        return res

    # ---- the patrol: an unreadable store is down, and down pages ----
    def _page(self, store, reason):
        """A page is an action-log record (kind 'page', ok false) and, when a pager was given, a call to it. Never raises."""
        self._say("page", store, 0, False, reason)
        if self.pager is not None:
            try:
                self.pager({"store": store, "reason": reason, "corr": self._corr, "ts": int(self.clock())})
            except Exception:
                self._say("page-failed", store, 0, False, "the pager raised")

    @_chained
    def patrol(self, registry=None, probe_cfg=None):
        """One sweep: read-latency probe, integrity of every store, size caps, schema versions and lock audit, all under one chain.
        A store that is down (missing, unreadable, or the probe step took as long as the busy timeout) or fails integrity pages;
        a slow store is logged as slow. -> {'corr', 'probe', 'integrity', 'size', 'schema', 'locks', 'pages', 'slow', 'ok'}"""
        t0 = time.perf_counter()
        pr = probe.probe_all(self.base, probe_cfg, self.spec)
        pages, slow, integ = [], [], {}
        for r in pr:
            if r["state"] == "down":
                pages.append({"store": r["store"], "reason": "down: " + r["reason"]})
            elif r["state"] == "slow":
                slow.append({"store": r["store"], "reason": r["reason"]})
                self._say("slow-store", r["store"], 0, False, r["reason"])
        down = {p["store"] for p in pages}
        for store in self.spec["stores"]:
            if store in down:
                continue
            integ[store] = self.integrity(store)
            if not integ[store]["ok"]:
                pages.append({"store": store, "reason": "integrity: " + integ[store]["integrity"]})
        size, sch, locks = self.size_audit(), self.schema_audit(registry), self.lock_audit()
        for p in pages:
            self._page(p["store"], p["reason"])
        rep = {"corr": self._corr, "probe": pr, "integrity": integ, "size": size, "schema": sch, "locks": locks, "pages": pages, "slow": slow,
               "ok": not pages and not slow and not sch and all(x["state"] != "over" for x in size), "ms": _ms(t0)}
        self._say("patrol", None, len(pages), rep["ok"], f"pages={len(pages)} slow={len(slow)} schema={len(sch)} {rep['ms']}ms")
        return rep


def _registry():
    from . import registry as reg
    return reg


def registry_expected(registry, store):
    return _registry().expected_schema_version(registry, store)
