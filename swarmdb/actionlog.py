"""Action log (feeds actionstore). Every dispense, deposit, maintenance step and slow holder becomes one record:
source = who, kind = verb, regions = the regions involved, corr = the correlation id of the chain it belongs to,
meta = {store, count, ok, detail} (ok is the result). Logging never raises.

A correlation id ties together everything one call caused: a dispense, the deposit behind it and any slow holder it ran into share
one `corr`; an action with no chain of its own gets its own id as the corr, so no action is ever without one."""
import itertools
import json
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
    """Sink that appends each action to the actionstore through the 'actionlog' write token."""

    def __init__(self, conn):
        from . import stores
        self.conn, self._stores, self.token = conn, stores, stores.grant_write("actionlog")

    def __call__(self, rec):
        self._stores.put(self.conn, "actionstore", rec, self.token)
