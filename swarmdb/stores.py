"""The six stores (TODO 2): one SQLite file each, all in WAL mode with a busy timeout, short write transactions (TODO 3).

    spec = load_spec()
    conn = connect("gemstore", base_dir)                 # creates the file + schema on first use
    put(conn, "gemstore", record, grant_write("dispenser"))
    rows = query(conn, regions=["smoother"], limit=10)

The table (files, weight policy, extra tables, pragmas) is DATA in data/stores.json. Writes need a token from grant_write(); the
only holders are those named in the table (dispenser, dbwarden, actionlog, rememberwhen): an agent never writes a store directly.
"""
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
    """Open one store. WAL, synchronous=NORMAL, busy_timeout and foreign keys are set on every connection."""
    spec = spec or load_spec()
    path = db_path(store, base, spec)
    if not path.exists() and not create:
        raise FileNotFoundError(path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    pr = spec["pragmas"]
    bt = int(busy_timeout_ms if busy_timeout_ms is not None else pr["busy_timeout_ms"])
    conn = sqlite3.connect(str(path), timeout=bt / 1000.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={bt}")
    conn.execute(f"PRAGMA journal_mode={pr['journal_mode']}")
    conn.execute(f"PRAGMA synchronous={pr['synchronous']}")
    conn.execute(f"PRAGMA foreign_keys={pr['foreign_keys']}")
    conn.execute(f"PRAGMA wal_autocheckpoint={int(pr['wal_autocheckpoint_pages'])}")
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        ensure_schema(conn, store, spec)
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


def put(conn, store, record, token, after=None, hold_sink=None, stats=None, threshold_ms=None):
    """Validate and insert one record in one short transaction. `after(conn)` runs inside the same transaction."""
    if not isinstance(token, WriteToken):
        raise PermissionError("a store is written only through the dispenser (no write token)")
    spec = load_spec()
    codes, _ = vocabulary()
    schema.check_record(record, store=store, vocabulary=codes,
                        weight_policy={n: s["weight"] for n, s in spec["stores"].items()})
    thr = threshold_ms if threshold_ms is not None else spec["hold_threshold_ms"]
    try:
        with guard.txn(conn, token.holder, store, thr, hold_sink, stats):
            conn.execute("INSERT INTO records(id, ts, source, weight, kind, body, meta) VALUES (?,?,?,?,?,?,?)",
                         (record["id"], record["ts"], record["source"], record.get("weight"), record.get("kind"),
                          record.get("body"), json.dumps(record["meta"], sort_keys=True) if record.get("meta") is not None else None))
            conn.executemany("INSERT INTO record_regions(record_id, region) VALUES (?,?)", [(record["id"], c) for c in record["regions"]])
            if after:
                after(conn)
    except sqlite3.IntegrityError as e:
        if "records.id" in str(e) or "UNIQUE" in str(e):
            raise DuplicateId(record["id"]) from None
        raise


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


def query(conn, regions=None, since=None, source=None, kind=None, limit=50, order="ts"):
    """Records having ANY of `regions` (all when None), newest first (order='ts') or heaviest first (order='weight')."""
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
