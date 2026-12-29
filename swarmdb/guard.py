"""Lock discipline (TODO 3): short write transactions only, every hold timed, announced maintenance windows for anything exclusive.

    with guard.txn(conn, who="dispenser", store="gemstore", on_slow=sink, stats=stats):
        conn.execute(...)

A hold longer than the threshold is reported by name (who, store, hold ms) through on_slow. An exclusive operation (VACUUM,
BEGIN EXCLUSIVE, wal_checkpoint(TRUNCATE|RESTART), leaving WAL, locking_mode=EXCLUSIVE) is refused unless a maintenance window
is open for that store; opening one is announced through the same sink.
"""
import re
import threading
import time
from contextlib import contextmanager

DEFAULT_THRESHOLD_MS = 250.0

EXCLUSIVE = re.compile(
    r"\bVACUUM\b|\bBEGIN\s+EXCLUSIVE\b|wal_checkpoint\s*\(\s*(TRUNCATE|RESTART)\s*\)|"
    r"journal_mode\s*=\s*(?!WAL\b)\w+|locking_mode\s*=\s*EXCLUSIVE", re.I)


class MaintenanceRequired(PermissionError):
    pass


def is_exclusive(sql):
    return bool(EXCLUSIVE.search(sql))


class Stats:
    """Thread-safe collector of lock waits and holds, in ms."""

    def __init__(self):
        self._lock = threading.Lock()
        self.waits, self.holds, self.errors, self.slow = [], [], [], []

    def add(self, wait_ms, hold_ms):
        with self._lock:
            self.waits.append(wait_ms)
            self.holds.append(hold_ms)

    def error(self, who, store, exc):
        with self._lock:
            self.errors.append((who, store, type(exc).__name__ + ": " + str(exc)[:80]))

    def flag(self, ev):
        with self._lock:
            self.slow.append(ev)


class Windows:
    """Announced maintenance windows, per store."""

    def __init__(self, announce=None):
        self._open = {}
        self._lock = threading.Lock()
        self._announce = announce

    @contextmanager
    def open(self, who, store, reason):
        with self._lock:
            self._open[store] = self._open.get(store, 0) + 1
        if self._announce:
            self._announce({"who": who, "store": store, "verb": "maintenance-open", "detail": reason})
        try:
            yield
        finally:
            with self._lock:
                self._open[store] -= 1
                if not self._open[store]:
                    del self._open[store]
            if self._announce:
                self._announce({"who": who, "store": store, "verb": "maintenance-close", "detail": reason})

    def is_open(self, store):
        with self._lock:
            return store in self._open

    def execute(self, conn, store, sql, params=()):
        """Run sql; an exclusive statement needs an open window for the store."""
        if is_exclusive(sql) and not self.is_open(store):
            raise MaintenanceRequired(f"{sql.strip()[:40]!r} on {store} needs an announced maintenance window")
        return conn.execute(sql, params)


@contextmanager
def txn(conn, who, store, threshold_ms=DEFAULT_THRESHOLD_MS, on_slow=None, stats=None, clock=time.perf_counter):
    """A short write transaction. BEGIN IMMEDIATE takes the single write slot (readers are never blocked in WAL)."""
    t0 = clock()
    try:
        conn.execute("BEGIN IMMEDIATE")
    except Exception as e:
        if stats:
            stats.error(who, store, e)
        raise
    t1 = clock()
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        t2 = clock()
        wait_ms, hold_ms = (t1 - t0) * 1000.0, (t2 - t1) * 1000.0
        if stats:
            stats.add(wait_ms, hold_ms)
        if hold_ms > threshold_ms:
            ev = {"who": who, "store": store, "verb": "slow-holder", "hold_ms": round(hold_ms, 1),
                  "threshold_ms": threshold_ms}
            if stats:
                stats.flag(ev)
            if on_slow:
                try:
                    on_slow(ev)
                except Exception:
                    pass
