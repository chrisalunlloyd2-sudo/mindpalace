"""rememberwhen decay and prune math (TODO 4).

    w(t) = w0 * 0.5 ** (age / half_life)      age = now - last_access, half_life per entry class
    access(id)      refreshes: last_access = now, so the weight is w0 again
    prune()         removes entries whose weight fell below the floor, lowest first
    enforce_cap()   hard cap on entries: the lowest effective weight falls off first, so the count stays at the cap

Time comes from an injected clock (integer epoch seconds), so every number is reproducible. Classes, floor and cap are DATA
(data/decay.json). Writes go through the store's write token ("rememberwhen"); every eviction and prune is logged.
"""
import json
import sqlite3
import time
from pathlib import Path

from . import guard, schema, stores

CONFIG_PATH = Path(__file__).resolve().parent / "data" / "decay.json"
STORE = "rememberwhen"


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def weight_at(w0, age_s, half_life_s):
    """The decay formula. A negative age (clock skew) counts as no decay."""
    return w0 * 0.5 ** (max(0, age_s) / float(half_life_s))


class RememberWhen:
    def __init__(self, conn, config=None, clock=time.time, log=None):
        self.conn, self.cfg, self.clock, self.log = conn, config or load_config(), clock, log
        self.corr = None                       # set by the caller (dbwarden) so the prune/evict events join its chain
        self.token = stores.grant_write("rememberwhen")
        self._hl = {k: float(v["half_life_s"]) for k, v in self.cfg["classes"].items()}
        order = sorted(self._hl)
        self._case = "CASE class " + " ".join("WHEN ? THEN ?" for _ in order) + " END"
        self._case_args = [x for k in order for x in (k, self._hl[k])]
        conn.create_function("ew", 4, lambda w0, last, now, hl: weight_at(w0, now - last, hl), deterministic=True)

    def _now(self):
        return int(self.clock())

    def _say(self, verb, ids, detail=None):
        if self.log and ids:
            self.log.log("rememberwhen", verb, STORE, None, len(ids), True, detail or ",".join(map(str, ids[:5])), self.corr)

    def add(self, record, cls=None):
        """Insert one entry (record envelope + class). Returns the ids that fell off to keep the cap (may include this one)."""
        cls = cls or self.cfg["default_class"]
        if cls not in self._hl:
            raise ValueError(f"unknown entry class {cls!r}")
        now = self._now()

        def state(conn):
            conn.execute("INSERT INTO memory_state(record_id, class, w0, last_access_ts, access_count) VALUES (?,?,?,?,0)",
                         (record["id"], cls, float(record["weight"]), now))
        stores.put(self.conn, STORE, record, self.token, after=state)
        return self.enforce_cap()

    def _ranked_sql(self):
        return (f"SELECT record_id, ew(w0, last_access_ts, ?, {self._case}) AS w, last_access_ts FROM memory_state")

    def effective(self, rid, now=None):
        now = self._now() if now is None else now
        row = self.conn.execute(f"SELECT ew(w0, last_access_ts, ?, {self._case}) AS w FROM memory_state WHERE record_id = ?",
                                [now] + self._case_args + [rid]).fetchone()
        if row is None:
            raise KeyError(rid)
        return row[0]

    def access(self, rid):
        """Re-access: the entry's age restarts, so its weight is w0 again."""
        now = self._now()
        with guard.txn(self.conn, "rememberwhen", STORE):
            cur = self.conn.execute("UPDATE memory_state SET last_access_ts = ?, access_count = access_count + 1 WHERE record_id = ?", (now, rid))
            if cur.rowcount != 1:
                raise KeyError(rid)

    def count(self):
        return self.conn.execute("SELECT COUNT(*) FROM memory_state").fetchone()[0]

    def _lowest(self, n, below=None):
        now = self._now()
        sql = self._ranked_sql()
        args = [now] + self._case_args
        if below is not None:
            sql += " WHERE ew(w0, last_access_ts, ?, " + self._case + ") < ?"
            args += [now] + self._case_args + [below]
        sql += " ORDER BY w ASC, last_access_ts ASC, record_id ASC"
        if n is not None:
            sql += " LIMIT ?"
            args.append(int(n))
        return [(r[0], r[1]) for r in self.conn.execute(sql, args)]

    def _remove(self, ids):
        if not ids:
            return
        with guard.txn(self.conn, "rememberwhen", STORE):
            self.conn.executemany("DELETE FROM records WHERE id = ?", [(i,) for i in ids])     # cascades to regions and state

    def prune(self, floor=None):
        """Remove every entry below the floor (strictly below). Returns [(id, weight)] lowest first."""
        floor = self.cfg["floor"] if floor is None else floor
        gone = self._lowest(None, below=floor)
        self._remove([i for i, _ in gone])
        self._say("prune", [i for i, _ in gone], f"floor={floor}")
        return gone

    def enforce_cap(self, cap=None):
        """Drop the lowest-weight entries until the count equals the cap. Returns the ids dropped, lowest first."""
        cap = self.cfg["cap_entries"] if cap is None else cap
        over = self.count() - cap
        if over <= 0:
            return []
        gone = [i for i, _ in self._lowest(over)]
        self._remove(gone)
        self._say("evict", gone, f"cap={cap}")
        return gone

    def top(self, regions=None, n=10):
        """The n heaviest entries now, optionally restricted to any of `regions`. [(id, weight)]"""
        now = self._now()
        sql = f"SELECT m.record_id, ew(m.w0, m.last_access_ts, ?, {self._case.replace('class', 'm.class', 1)}) AS w FROM memory_state m"
        args = [now] + self._case_args
        if regions:
            sql += f" WHERE EXISTS (SELECT 1 FROM record_regions g WHERE g.record_id = m.record_id AND g.region IN ({','.join('?' * len(regions))}))"
            args += list(regions)
        sql += " ORDER BY w DESC, m.last_access_ts DESC, m.record_id ASC LIMIT ?"
        return [(r[0], r[1]) for r in self.conn.execute(sql, args + [int(n)])]
