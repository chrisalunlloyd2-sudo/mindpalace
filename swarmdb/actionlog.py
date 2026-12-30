"""Action log (feeds actionstore). Every dispense, deposit, maintenance step and slow holder becomes one record:
source = who, kind = verb, regions = the regions involved, corr = the correlation id of the chain it belongs to,
meta = {store, count, ok, detail} (ok is the result). Logging never raises.

A correlation id ties together everything one call caused: a dispense, the deposit behind it and any slow holder it ran into share
one `corr`; an action with no chain of its own gets its own id as the corr, so no action is ever without one."""
import itertools
import json
import sys
import threading
import time
import uuid

_seq = itertools.count(1)


def new_corr(prefix="c", clock=time.time):
    """A fresh correlation id: prefix, epoch second, process-wide counter, random tail (unique across processes)."""
    return "%s:%d:%d:%s" % (prefix, int(clock()), next(_seq), uuid.uuid4().hex[:6])


class ListSink:
    """Test/stub sink: keeps the records in memory."""

    def __init__(self):
        self.records = []

    def __call__(self, rec):
        self.records.append(rec)


class ActionLog:
    def __init__(self, sink, infra_regions, clock=time.time):
        self.sink, self.infra, self.clock = sink, list(infra_regions), clock
        self.dropped = 0

    def build(self, who, verb, store, regions=None, count=0, ok=True, detail=None, corr=None, extra=None):
        """The action record, not yet written anywhere (the dispenser puts it in the deposit's own transaction)."""
        rid = "act:%d:%d:%s" % (int(self.clock()), next(_seq), uuid.uuid4().hex[:6])
        rec = {"id": rid, "ts": int(self.clock()),
               "regions": list(regions) if regions else list(self.infra), "source": who, "kind": verb, "corr": corr or rid,
               "meta": {"store": store, "count": int(count), "ok": bool(ok)}}
        if detail is not None:
            rec["meta"]["detail"] = str(detail)[:200]
        if extra:
            rec["meta"].update({k: v for k, v in extra.items() if k not in rec["meta"]})
        return rec

    def log(self, who, verb, store, regions=None, count=0, ok=True, detail=None, corr=None, extra=None):
        rec = self.build(who, verb, store, regions, count, ok, detail, corr, extra)
        try:
            self.sink(rec)
        except Exception:
            self.dropped += 1
        return rec

    def event(self, ev):
        """Adapter for guard.txn(on_slow=...) and Windows(announce=...): one dict in, one record out."""
        extra = {k: v for k, v in ev.items() if k not in ("who", "verb", "store", "corr")}
        return self.log(ev["who"], ev["verb"], ev.get("store"), None, 0, True, json.dumps(extra, sort_keys=True) if extra else None, ev.get("corr"))


class StoreSink:
    """Sink that appends each action to the actionstore through the 'actionlog' write token.
    `lock` (optional) is held for every write, so a writer that shares the connection (the outbox drain) cannot interleave with it."""

    def __init__(self, conn, lock=None):
        from . import stores
        self.conn, self._stores, self.token = conn, stores, stores.grant_write("actionlog")
        self.lock = lock if lock is not None else threading.RLock()

    def __call__(self, rec):
        with self.lock:
            self._stores.put(self.conn, "actionstore", rec, self.token)

    def many(self, recs):
        """All the records in ONE transaction (one commit, one fsync, synchronous still FULL). All or nothing."""
        with self.lock:
            return self._stores.put_many(self.conn, "actionstore", list(recs), self.token)


class GroupSink:
    """Group commit for the action log: callers that arrive while a commit is running share the NEXT commit.

    A call returns only after its own record is committed, so nothing is promised that is not on disk and durability is not traded
    (the commit is the store's own FULL one). The first caller with no commit running becomes the leader: it takes up to `max_batch`
    waiting records, writes them in one transaction and wakes their callers; one leader at a time, so writers to the actionstore
    connection are serialised. A batch that fails as a whole is retried record by record, so one bad record fails only its own caller.
    A caller whose record is committed never waits on a later batch."""

    def __init__(self, sink, max_batch=200):
        self.sink, self.max_batch = sink, max(1, int(max_batch))
        self._cv = threading.Condition()
        self._q, self._leading = [], False
        self.commits = self.rows = self.fallbacks = self.biggest = 0

    def _write(self, batch):
        recs = [b["rec"] for b in batch]
        try:
            if len(recs) > 1 and hasattr(self.sink, "many"):
                self.sink.many(recs)
            else:
                for b in batch:
                    self.sink(b["rec"])
            self.commits += 1
            self.rows += len(recs)
            self.biggest = max(self.biggest, len(recs))
            return
        except Exception:
            if len(batch) == 1:
                batch[0]["err"] = sys.exc_info()[1]
                return
        self.fallbacks += 1
        for b in batch:
            try:
                self.sink(b["rec"])
                self.commits += 1
                self.rows += 1
            except Exception as e:
                b["err"] = e

    def __call__(self, rec):
        item = {"rec": rec, "done": False, "err": None}
        cv = self._cv
        cv.acquire()
        try:
            self._q.append(item)
            while not item["done"]:
                if self._leading:
                    cv.wait()
                    continue
                self._leading = True
                batch, self._q = self._q[:self.max_batch], self._q[self.max_batch:]
                cv.release()
                try:
                    try:
                        self._write(batch)
                    except BaseException as e:        # an interrupt must still free the waiting callers
                        for b in batch:
                            b["err"] = b["err"] or e
                finally:
                    cv.acquire()
                self._leading = False
                for b in batch:
                    b["done"] = True
                cv.notify_all()
        finally:
            cv.release()
        if item["err"] is not None:
            raise item["err"]
