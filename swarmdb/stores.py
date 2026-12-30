"""The six stores (TODO 2): one SQLite file each, all in WAL mode with a busy timeout, short write transactions (TODO 3).

    spec = load_spec()
    conn = connect("gemstore", base_dir)                 # creates the file + schema on first use
    put(conn, "gemstore", record, grant_write("dispenser"))
    rows = query(conn, regions=["smoother"], limit=10)

The table (files, weight policy, extra tables, pragmas) is DATA in data/stores.json. Writes need a token from grant_write(); the
only holders are those named in the table (dispenser, dbwarden, actionlog, rememberwhen): an agent never writes a store directly.
"""
import hashlib
import json
import sqlite3
import time
from pathlib import Path

from . import SCHEMA_VERSION, guard, schema

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "data" / "stores.json"
_vocab_cache = {}


class DuplicateId(ValueError):
    pass


class WriteToken:
    __slots__ = ("holder",)

    def __init__(self, holder):
        self.holder = holder

    def __repr__(self):
        return f"WriteToken({self.holder})"


def load_spec(path=None):
    with open(path or SPEC_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def grant_write(holder, spec=None):
    spec = spec or load_spec()
    if holder not in spec["writers"]:
        raise PermissionError(f"{holder!r} may not write a store directly; deposit through the dispenser")
    return WriteToken(holder)


def vocabulary():
    key = str(schema.data_dir())
    p = schema.data_dir() / "regions.jsonl"
    stamp = p.stat().st_mtime_ns
    hit = _vocab_cache.get(key)
    if not hit or hit[0] != stamp:
        codes, recs = schema.load_vocabulary(p)
        infra = [r["regions"][0] for r in recs if (r.get("meta") or {}).get("infra")]
        _vocab_cache[key] = hit = (stamp, codes, infra)
    return hit[1], hit[2]


def infra_regions():
    return vocabulary()[1]


def db_path(store, base, spec=None):
    return Path(base) / (spec or load_spec())["stores"][store]["file"]


def connect(store, base, busy_timeout_ms=None, create=True, spec=None):
    """Open one store. WAL, synchronous (FULL: durability wins), busy_timeout and foreign keys are set on every connection."""
    spec = spec or load_spec()
    path = db_path(store, base, spec)
    if not path.exists() and not create:
        raise FileNotFoundError(path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    pr = spec["pragmas"]
    bt = int(busy_timeout_ms if busy_timeout_ms is not None else pr["busy_timeout_ms"])
    conn = sqlite3.connect(str(path), timeout=bt / 1000.0, isolation_level=None, check_same_thread=False)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={bt}")
        conn.execute(f"PRAGMA journal_mode={pr['journal_mode']}")
        conn.execute(f"PRAGMA synchronous={pr['synchronous']}")
        conn.execute(f"PRAGMA foreign_keys={pr['foreign_keys']}")
        conn.execute(f"PRAGMA wal_autocheckpoint={int(pr['wal_autocheckpoint_pages'])}")
        if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            ensure_schema(conn, store, spec)
    except BaseException:
        conn.close()                      # an unreadable file must not leave a handle behind (Windows would then refuse to move it)
        raise
    return conn


def ensure_schema(conn, store, spec=None):
    spec = spec or load_spec()
    s = spec["stores"][store]
    with guard.txn(conn, "stores", store):
        for ddl in spec["common_tables"] + s["extra_tables"]:
            conn.execute(ddl)
        for k, v in (("schema_version", str(SCHEMA_VERSION)), ("store", store), ("created_ts", str(int(time.time())))):
            conn.execute("INSERT OR IGNORE INTO store_meta(key, value) VALUES (?, ?)", (k, v))
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


def describe(conn):
    """Tables, schema version and the settings that matter for locking."""
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {"tables": tables, "user_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
            "busy_timeout_ms": conn.execute("PRAGMA busy_timeout").fetchone()[0],
            "synchronous": conn.execute("PRAGMA synchronous").fetchone()[0],
            "locking_mode": conn.execute("PRAGMA locking_mode").fetchone()[0],
            "records": conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] if "records" in tables else None}


class ScriptIndexError(ValueError):
    pass


def _script_row(record):
    """(name, version, language, purpose, sha256) from a scriptstore record: a script nobody can find by name is not stored."""
    m = record.get("meta") or {}
    name, version, language, purpose = m.get("name"), m.get("version"), m.get("language"), m.get("purpose", "")
    bad = [k for k, v, t in (("name", name, str), ("language", language, str), ("purpose", purpose, str)) if not isinstance(v, t) or (k != "purpose" and not v)]
    if not (isinstance(version, int) and not isinstance(version, bool) and version >= 1):
        bad.append("version")
    if bad:
        raise ScriptIndexError("a script record needs meta.name, meta.version (>=1), meta.language and a text meta.purpose; bad: " + ", ".join(sorted(bad)))
    return name, version, language, purpose, hashlib.sha256((record.get("body") or "").encode("utf-8")).hexdigest()


def _check(store, record, spec, codes):
    schema.check_record(record, store=store, vocabulary=codes,
                        weight_policy={n: s["weight"] for n, s in spec["stores"].items()},
                        corr_policy={n: s.get("corr", "optional") for n, s in spec["stores"].items()})
    return _script_row(record) if spec["stores"][store].get("script_index") else None


def _insert(conn, record, script):
    conn.execute("INSERT INTO records(id, ts, source, weight, corr, kind, body, meta) VALUES (?,?,?,?,?,?,?,?)",
                 (record["id"], record["ts"], record["source"], record.get("weight"), record.get("corr"), record.get("kind"),
                  record.get("body"), json.dumps(record["meta"], sort_keys=True) if record.get("meta") is not None else None))
    conn.executemany("INSERT INTO record_regions(record_id, region) VALUES (?,?)", [(record["id"], c) for c in record["regions"]])
    if script:
        conn.execute("INSERT INTO script_versions(record_id, name, version, language, purpose, sha256) VALUES (?,?,?,?,?,?)", (record["id"],) + script)


def _duplicate(e, script):
    if "records.id" in str(e):
        return DuplicateId("a record id already exists")
    if script and "script_versions.name" in str(e):
        return DuplicateId(f"script {script[0]} version {script[1]} already exists (supersede with a new version)")
    if "UNIQUE" in str(e):
        return DuplicateId("a record id already exists")
    return None


def put(conn, store, record, token, after=None, hold_sink=None, stats=None, threshold_ms=None):
    """Validate and insert one record in one short transaction. `after(conn)` runs inside the same transaction.
    A scriptstore record is also indexed by name, version, language and purpose in the same transaction."""
    if not isinstance(token, WriteToken):
        raise PermissionError("a store is written only through the dispenser (no write token)")
    spec = load_spec()
    codes, _ = vocabulary()
    script = _check(store, record, spec, codes)
    thr = threshold_ms if threshold_ms is not None else spec["hold_threshold_ms"]
    sink = hold_sink
    if hold_sink is not None and record.get("corr"):
        sink = lambda ev, _c=record["corr"]: hold_sink(dict(ev, corr=_c))          # a slow holder carries the chain it was part of
    try:
        with guard.txn(conn, token.holder, store, thr, sink, stats):
            _insert(conn, record, script)
            if after:
                after(conn)
    except sqlite3.IntegrityError as e:
        dup = _duplicate(e, script)
        if dup is None:
            raise
        raise DuplicateId(record["id"] if "script" not in str(dup) else str(dup)) from None


def put_many(conn, store, records, token, hold_sink=None, stats=None, threshold_ms=None, corr=None, after=None):
    """Insert up to `batch_max` records in ONE short transaction: one commit, so one fsync however many records, and durability
    is not traded for it (synchronous stays FULL). All or nothing: every record is validated before the write slot is taken,
    and a duplicate id rolls the whole batch back. Returns the number written."""
    if not isinstance(token, WriteToken):
        raise PermissionError("a store is written only through the dispenser (no write token)")
    spec = load_spec()
    limit = int(spec["batch_max"])
    if len(records) > limit:
        raise ValueError(f"a batch is at most {limit} records (the write slot is held for the whole batch); got {len(records)}")
    codes, _ = vocabulary()
    scripts = [_check(store, r, spec, codes) for r in records]
    if len({r["id"] for r in records}) != len(records):
        raise DuplicateId("the same id twice in one batch")
    if not records:
        return 0
    thr = threshold_ms if threshold_ms is not None else spec["hold_threshold_ms"]
    sink = hold_sink
    if hold_sink is not None and corr:
        sink = lambda ev, _c=corr: hold_sink(dict(ev, corr=_c))
    try:
        with guard.txn(conn, token.holder, store, thr, sink, stats):
            for r, sc in zip(records, scripts):
                _insert(conn, r, sc)
            if after:
                after(conn)
    except sqlite3.IntegrityError as e:
        dup = _duplicate(e, None)
        if dup is None:
            raise
        raise DuplicateId("an id in the batch already exists; nothing was written") from None
    return len(records)


# ---- the action-log outbox: a log row written in the SAME transaction as the deposit it describes ----
# The action log is a store of its own (its own file, cap and rotation), so a second commit per deposit costs a second fsync, and an
# ATTACHed second file in one transaction does not help: in WAL mode each file commits (and syncs) on its own, and holding two write
# slots at once made calls fail with "database is locked" in the measurement. The outbox is a small table in the deposit's OWN file:
# one commit, one fsync, synchronous stays FULL, and the row exists if and only if the deposit committed. A drain later moves outbox
# rows to the actionstore in batches (one commit per batch of up to batch_max rows) and then removes them from the outbox.
OUTBOX = "action_outbox"


def ensure_outbox(conn):
    """Create the outbox table in a store file if it is not there (idempotent; a no-op without a write lock when it exists)."""
    conn.execute(f"CREATE TABLE IF NOT EXISTS {OUTBOX}(id TEXT PRIMARY KEY, rec TEXT NOT NULL)")


def outbox_put(conn, rec):
    """Add one action-log record to the outbox. Call it inside the deposit's own transaction (the `after` hook of put)."""
    conn.execute(f"INSERT INTO {OUTBOX}(id, rec) VALUES (?, ?)", (rec["id"], json.dumps(rec, sort_keys=True)))


def outbox_pending(conn):
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {OUTBOX}").fetchone()[0]
    except sqlite3.OperationalError:
        return 0                                                  # no outbox table yet: nothing is waiting


def outbox_drain(conn, store, action_conn, token, limit=None, threshold_ms=None):
    """Move up to `limit` (default batch_max) outbox rows of one store to the actionstore: ONE commit there, then ONE commit here that
    removes them. The order is the crash-safety: a crash between the two leaves a row in both places, and the next drain finds its id
    already in the actionstore and only removes the outbox copy. A row is never lost and never written twice. -> number moved."""
    spec = load_spec()
    limit = min(int(limit or spec["batch_max"]), int(spec["batch_max"]))
    rows = conn.execute(f"SELECT id, rec FROM {OUTBOX} ORDER BY rowid LIMIT ?", (limit,)).fetchall()
    if not rows:
        return 0
    recs = [json.loads(r["rec"]) for r in rows]
    marks = ",".join("?" * len(recs))
    have = {r[0] for r in action_conn.execute(f"SELECT id FROM records WHERE id IN ({marks})", [r["id"] for r in recs])}
    fresh = [r for r in recs if r["id"] not in have]
    if fresh:
        put_many(action_conn, "actionstore", fresh, token)
    thr = threshold_ms if threshold_ms is not None else spec["hold_threshold_ms"]
    with guard.txn(conn, token.holder, store, thr):
        conn.execute(f"DELETE FROM {OUTBOX} WHERE id IN ({marks})", [r["id"] for r in recs])
    return len(recs)


def put_chunks(conn, store, records, token, **kw):
    """Seed or load many records: put_many in chunks of batch_max (each chunk is atomic; the whole call is not). Returns the count."""
    n, limit = 0, int(load_spec()["batch_max"])
    for i in range(0, len(records), limit):
        n += put_many(conn, store, records[i:i + limit], token, **kw)
    return n


def _rows(conn, ids_sql, params):
    out = []
    for r in conn.execute(ids_sql, params).fetchall():
        d = {k: r[k] for k in r.keys()}
        d["meta"] = json.loads(d["meta"]) if d.get("meta") else None
        out.append(d)
    if out:
        marks = ",".join("?" * len(out))
        by = {}
        for rid, reg in conn.execute(f"SELECT record_id, region FROM record_regions WHERE record_id IN ({marks}) ORDER BY region", [d["id"] for d in out]):
            by.setdefault(rid, []).append(reg)
        for d in out:
            d["regions"] = by.get(d["id"], [])
    return out


def query(conn, regions=None, since=None, source=None, kind=None, limit=50, order="ts", corr=None, exclude_kinds=None):
    """Records having ANY of `regions` (all when None), newest first (order='ts') or heaviest first (order='weight').
    `corr` keeps one correlation chain; `exclude_kinds` leaves out bookkeeping kinds (the region vocabulary)."""
    where, params = [], []
    if regions:
        where.append(f"EXISTS (SELECT 1 FROM record_regions g WHERE g.record_id = r.id AND g.region IN ({','.join('?' * len(regions))}))")
        params += list(regions)
    if since is not None:
        where.append("r.ts >= ?")
        params.append(int(since))
    if source:
        where.append("r.source = ?")
        params.append(source)
    if kind:
        where.append("r.kind = ?")
        params.append(kind)
    if corr:
        where.append("r.corr = ?")
        params.append(corr)
    if exclude_kinds:
        where.append(f"(r.kind IS NULL OR r.kind NOT IN ({','.join('?' * len(exclude_kinds))}))")
        params += list(exclude_kinds)
    ob = "r.weight DESC, r.ts DESC" if order == "weight" else "r.ts DESC, r.id"
    sql = "SELECT r.* FROM records r" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {ob} LIMIT ?"
    return _rows(conn, sql, params + [int(limit)])


def get(conn, rid):
    rows = _rows(conn, "SELECT * FROM records WHERE id = ?", (rid,))
    return rows[0] if rows else None


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]


def integrity(conn):
    """('ok'|problem text, quick_check result): both PRAGMAs."""
    full = [r[0] for r in conn.execute("PRAGMA integrity_check")]
    quick = [r[0] for r in conn.execute("PRAGMA quick_check")]
    return ("ok" if full == ["ok"] else "; ".join(full)[:200]), ("ok" if quick == ["ok"] else "; ".join(quick)[:200])


def find_scripts(conn, name=None, purpose=None, language=None, latest_only=False, limit=50):
    """scriptstore: scripts by name, purpose (substring) and language. Newest version first; latest_only keeps one row per name."""
    where, params = [], []
    if name:
        where.append("v.name = ?")
        params.append(name)
    if purpose:
        where.append("v.purpose LIKE ?")
        params.append("%" + purpose.replace("%", "").replace("_", "") + "%")
    if language:
        where.append("v.language = ?")
        params.append(language)
    if latest_only:
        where.append("v.version = (SELECT MAX(v2.version) FROM script_versions v2 WHERE v2.name = v.name)")
    sql = ("SELECT v.name, v.version, v.language, v.purpose, v.sha256, r.id, r.ts, r.source FROM script_versions v JOIN records r ON r.id = v.record_id"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY v.name, v.version DESC LIMIT ?")
    return [dict(r) for r in conn.execute(sql, params + [int(limit)])]


def proof_status(conn, subject):
    """nmctstore: has `subject` been proven or has it failed? The newest verdict decides; at the same second a failure wins.
    -> {'status': 'proven'|'failed'|'unknown', 'seals': n, 'failures': n, 'latest': record id or None}"""
    rows = conn.execute("SELECT id, kind, ts FROM records WHERE kind IN ('seal', 'failure') AND json_extract(meta, '$.subject') = ? "
                        "ORDER BY ts DESC, (kind = 'failure') DESC, id DESC", (subject,)).fetchall()
    if not rows:
        return {"status": "unknown", "seals": 0, "failures": 0, "latest": None}
    return {"status": "proven" if rows[0]["kind"] == "seal" else "failed", "seals": sum(r["kind"] == "seal" for r in rows),
            "failures": sum(r["kind"] == "failure" for r in rows), "latest": rows[0]["id"]}
