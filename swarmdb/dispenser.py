"""Dispenser v1 (TODO 5): deposit + dispense for the gemstore and giststore first. The only door to the stores.

    d = Dispenser(base_dir, roster=Roster(entries))
    packet = d.dispense("agent-a", context="tune the smoother filter", from_stores=["gemstore", "giststore"])
    d.deposit("agent-b", "giststore", record)           # every call carries a correlation id (given, or minted here) into the action log

context -> region codes (keywords in the vocabulary) -> candidates from each store -> ranked by weight x recency x region fit ->
ONE packet, bounded by a fixed token budget: one header line per record, a body only for the top hits. No agent writes a store
directly (writes need a token that only the dispenser, dbwarden, the action log and rememberwhen hold), and every dispense,
deposit and denial is logged with who, regions, count and store.
"""
import json
import math
import re
import threading
import time
from pathlib import Path

from . import actionlog, registry as registry_mod, schema, stores

CONFIG_PATH = Path(__file__).resolve().parent / "data" / "dispenser.json"


class Denied(PermissionError):
    pass


class BudgetTooSmall(ValueError):
    pass


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


class Packet:
    def __init__(self, text, tokens, budget, items, regions, counts, candidates, dropped, note=None, corr=None):
        self.text, self.tokens, self.budget, self.items = text, tokens, budget, items
        self.regions, self.counts, self.candidates, self.dropped, self.note, self.corr = regions, counts, candidates, dropped, note, corr

    def __len__(self):
        return len(self.items)

    def ids(self):
        return [i["id"] for i in self.items]


def tokens_of(text, chars_per_token):
    return math.ceil(len(text) / float(chars_per_token))


class Dispenser:
    def __init__(self, base, roster=None, config=None, clock=time.time, log_sink=None, registry=None, outbox=None, group_commit=None):
        """outbox: a deposit's log row rides the deposit's own transaction (stores.py, "the action-log outbox") and is drained to the
        actionstore in batches. Default on when the log goes to the actionstore (no log_sink given), off with a custom sink.
        group_commit: the rows that have no write to ride on (dispenses, denials, maintenance) are committed by whichever caller is first,
        together with the rows of every caller that arrived meanwhile (actionlog.GroupSink); a call returns only once its row is committed.
        Same default as outbox."""
        self.base, self.roster, self.cfg, self.clock = Path(base), roster, config or load_config(), clock
        self.outbox = (log_sink is None) if outbox is None else bool(outbox)
        self.group_commit = (log_sink is None) if group_commit is None else bool(group_commit)
        self._alock = threading.RLock()                  # one writer at a time on the actionstore connection: group leader and outbox drain
        self._connlock = threading.RLock()               # two first uses of a store must not open it twice (the lost connection is never closed)
        self._slocks, self._slocks_mu = {}, threading.Lock()   # one lock per store CONNECTION: threads share it, and a connection holds one transaction at a time
        self._pending, self._drained_at, self.drain_failures = {}, {}, 0
        self.registry = registry
        self.spec = stores.load_spec() if registry is None else registry_mod.bind(stores.load_spec(), registry)
        self.token = stores.grant_write("dispenser", self.spec)
        self._log_token = stores.grant_write("actionlog", self.spec)
        self._conns = {}
        self.codes, self._infra = stores.vocabulary()
        self._recs = {r["regions"][0]: r for r in schema.load_vocabulary()[1]}
        if log_sink is None:
            log_sink = actionlog.StoreSink(self._conn("actionstore"), self._alock)
        self.group = None
        if self.group_commit and hasattr(log_sink, "many"):
            self.group = log_sink = actionlog.GroupSink(log_sink, int(self.cfg.get("group_commit_rows", self.spec["batch_max"])))
        self.log = actionlog.ActionLog(log_sink, self._infra, clock)

    def _slock(self, store):
        """The lock for one store's shared connection. Every use of that connection (a deposit's transaction, a read, the outbox drain) holds it,
        or one thread's BEGIN lands inside another's and the commits cross. Order: take the connection FIRST (self._conn), then this lock,
        then self._alock; nothing that holds this lock asks for self._conn."""
        with self._slocks_mu:
            lk = self._slocks.get(store)
            if lk is None:
                lk = self._slocks[store] = threading.RLock()
            return lk

    def _conn(self, store):
        with self._connlock:
            if store not in self._conns:
                conn = self._conns[store] = stores.connect(store, self.base, spec=self.spec)
                if self.outbox and store != "actionstore":
                    stores.ensure_outbox(conn)
                    self.flush_log(store)                       # rows a run that stopped suddenly left behind
            return self._conns[store]

    def close(self):
        self.flush_log()
        for c in self._conns.values():
            c.close()
        self._conns = {}

    # ---- the outbox: deposit log rows travel with the deposit and reach the actionstore in batches ----
    def flush_log(self, store=None):
        """Drain the outbox of one store (or of every store this dispenser has open) to the actionstore. -> rows moved. Never raises:
        a failed drain leaves the rows where they are (they are in the store's own file) and is counted in drain_failures."""
        if not self.outbox:
            return 0
        moved, names = 0, [store] if store else [s for s in self._conns if s != "actionstore"]
        for s in names:
            try:
                conn, size, target = self._conns[s], int(self.spec["batch_max"]), self._conn("actionstore")     # opened BEFORE any lock is taken
                with self._slock(s):                                                 # two drains of one outbox would write its rows twice
                    for _ in range(-(-stores.outbox_pending(conn) // size)):          # as many batches as were waiting: a drain that removes nothing cannot loop forever
                        with self._alock:
                            moved += stores.outbox_drain(conn, s, target, self._log_token)
            except Exception:
                self.drain_failures += 1
            self._pending[s], self._drained_at[s] = 0, self.clock()
        return moved

    def _note_deposit(self, store):
        self._pending[store] = self._pending.get(store, 0) + 1
        since = self.clock() - self._drained_at.setdefault(store, self.clock())
        if self._pending[store] >= int(self.cfg["outbox_drain_rows"]) or since >= float(self.cfg["outbox_drain_s"]):
            self.flush_log(store)

    # ---- context -> regions ----
    def context_regions(self, text):
        """Region codes whose keywords (or code) appear in the text, strongest first. [] when none match."""
        low = (text or "").lower()
        hits = []
        for order, code in enumerate(self.codes):
            kws = set((self._recs[code].get("meta") or {}).get("keywords", [])) | {code}
            n = sum(len(re.findall(r"\b" + re.escape(k.lower()), low)) for k in kws)
            if n:
                hits.append((-n, order, code))
        return [c for _, _, c in sorted(hits)][: self.cfg["max_context_regions"]]

    # ---- deposit ----
    def deposit(self, who, store, record, corr=None):
        """The one door in. Stamps source (= who), ts and the correlation id; the action log gets who, regions, count, store and result."""
        if not isinstance(who, str) or not who:
            raise Denied("a deposit needs a named depositor")
        regions = list(record.get("regions") or [])
        corr = corr or record.get("corr") or actionlog.new_corr("dep", self.clock)
        if self.roster is not None and not self.roster.may_deposit(who, store, regions):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "not allowed to deposit to this store or region", corr)
            raise Denied(f"{who!r} may not deposit to {store} for regions {regions}")
        if record.get("source") not in (None, who):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "source does not match the depositor", corr)
            raise Denied("a record's source must be the depositor")
        rec = dict(record)
        rec["source"] = who
        rec["corr"] = corr
        rec.setdefault("ts", int(self.clock()))
        row = self.log.build(who, "deposit", store, rec.get("regions"), 1, True, rec.get("id"), corr) if self.outbox else None
        conn = self._conn(store)
        try:
            with self._slock(store):
                stores.put(conn, store, rec, self.token, hold_sink=self.log.event,
                           after=(lambda c: stores.outbox_put(c, row)) if row else None)
        except Exception as e:
            self.log.log(who, "deposit", store, regions or None, 0, False, type(e).__name__, corr)
            raise
        if row:
            self._note_deposit(store)
        else:
            self.log.log(who, "deposit", store, rec["regions"], 1, True, rec["id"], corr)
        return rec

    def deposit_many(self, who, store, records, corr=None):
        """The one door in, for a batch: up to batch_max records of one store in ONE transaction (one commit, one fsync, all or nothing).
        Same checks as deposit() for every record; ONE action-log row (who, union of regions, count, store, result) under one chain."""
        if not isinstance(who, str) or not who:
            raise Denied("a deposit needs a named depositor")
        corr = corr or actionlog.new_corr("dep", self.clock)
        regions = sorted({c for r in records for c in (r.get("regions") or [])})
        if self.roster is not None and not self.roster.may_deposit(who, store, regions):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "not allowed to deposit to this store or region", corr)
            raise Denied(f"{who!r} may not deposit to {store} for regions {regions}")
        if any(r.get("source") not in (None, who) for r in records):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "source does not match the depositor", corr)
            raise Denied("a record's source must be the depositor")
        now, out = int(self.clock()), []
        for r in records:
            rec = dict(r, source=who, corr=corr)
            rec.setdefault("ts", now)
            out.append(rec)
        row = self.log.build(who, "deposit", store, regions or None, len(out), True, f"batch of {len(out)}", corr) if self.outbox else None
        conn = self._conn(store)
        try:
            with self._slock(store):
                n = stores.put_many(conn, store, out, self.token, hold_sink=self.log.event, corr=corr,
                                    after=(lambda c: stores.outbox_put(c, row)) if row else None)
        except Exception as e:
            self.log.log(who, "deposit", store, regions or None, 0, False, type(e).__name__, corr)
            raise
        if row:
            self._note_deposit(store)
        else:
            self.log.log(who, "deposit", store, regions or None, n, True, f"batch of {n}", corr)
        return out

    # ---- the region vocabulary is data in the gemstore ----
    def seed_vocabulary(self, records=None, corr=None):
        """Deposit the region vocabulary into the gemstore as records of kind 'region' (id region:<code>, regions [code], weight 1.0).
        Goes through deposit() like everything else, so each one is logged. Idempotent: a code already there is left alone
        (supersede, don't edit). Returns the codes added."""
        recs = records if records is not None else schema.load_vocabulary()[1]
        corr = corr or actionlog.new_corr("vocab", self.clock)
        gconn = self._conn("gemstore")
        with self._slock("gemstore"):
            have = {r["id"] for r in stores.query(gconn, kind="region", limit=10000)}
        added = []
        for r in recs:
            code = r["regions"][0]
            if f"region:{code}" in have:
                continue
            self.deposit("dispenser", "gemstore", {"id": f"region:{code}", "regions": [code], "weight": 1.0, "kind": "region",
                                                   "body": r.get("body", ""), "meta": dict(r.get("meta") or {})}, corr=corr)
            added.append(code)
        return added

    # ---- dispense ----
    def _candidates(self, store, regions):
        conn, k = self._conn(store), self.cfg["candidates_per_store"]
        seen, out = set(), []
        for order in ("weight", "ts"):
            with self._slock(store):                                        # a read on the shared connection must not run inside another thread's transaction
                found = stores.query(conn, regions=regions, limit=k, order=order, exclude_kinds=self.cfg.get("exclude_kinds"))
            for r in found:
                if r["id"] not in seen:
                    seen.add(r["id"])
                    r["store"] = store
                    out.append(r)
        return out

    def score(self, rec, regions, now):
        w = rec["weight"] if rec.get("weight") is not None else self.cfg["default_weight"]
        age = max(0, now - rec["ts"])
        recency = 0.5 ** (age / float(self.cfg["recency_half_life_s"]))
        q, r = set(regions), set(rec["regions"])
        fit = len(q & r) / float(len(q | r)) if q else 1.0
        return w * recency * fit

    def dispense(self, who, context=None, regions=None, from_stores=None, budget=None, corr=None, max_items=None):
        stores_ = list(from_stores) if from_stores else list(self.cfg["stores_default"])
        corr = corr or actionlog.new_corr("dsp", self.clock)
        budget = int(budget if budget is not None else self.cfg["token_budget"])
        if not isinstance(who, str) or not who:
            raise Denied("a dispense needs a named requester")
        if budget < self.cfg["min_budget_tokens"]:
            raise BudgetTooSmall(f"budget {budget} is below the minimum {self.cfg['min_budget_tokens']}")
        explicit = bool(regions)
        regions = list(regions) if regions else self.context_regions(context or "")
        max_items = int(max_items if max_items is not None else (self.cfg.get("max_items") or 0))
        e = self.roster.get(who) if self.roster is not None else None
        for s in stores_:
            if s not in self.spec["stores"]:
                raise ValueError(f"unknown store {s!r}")
            if self.roster is not None and not self.roster.may_read(who, s):
                self.log.log(who, "deny-dispense", s, regions or None, 0, False, "not allowed to read this store", corr)
                raise Denied(f"{who!r} may not read {s}")
        if e is not None:                                    # perspective: an agent sees only the regions it is cleared for
            outside = [r for r in regions if r not in e["regions"]]
            if outside and explicit:
                self.log.log(who, "deny-dispense", "+".join(stores_), outside, 0, False, "region outside this agent's perspective", corr)
                raise Denied(f"{who!r} is not cleared for regions {outside}")
            regions = [r for r in regions if r in e["regions"]]
        if not regions:
            pkt = self._build(who, [], [], stores_, budget, 0, note="no region matched the context", max_items=max_items)
            pkt.corr = corr
            self.log.log(who, "dispense", "+".join(stores_), None, 0, True, "no region matched", corr)
            return pkt
        now = int(self.clock())
        cands = [r for s in stores_ for r in self._candidates(s, regions)]
        for r in cands:
            r["score"] = self.score(r, regions, now)
        cands.sort(key=lambda r: (-r["score"], r["store"], r["id"]))
        pkt = self._build(who, regions, cands, stores_, budget, len(cands), max_items=max_items)
        pkt.corr = corr
        self.log.log(who, "dispense", "+".join(stores_), regions, len(pkt.items), True,
                     f"candidates={len(cands)} tokens={pkt.tokens}/{budget}", corr,
                     extra={"ids": pkt.ids()[: int(self.cfg.get("trace_ids", 50))]})      # what the agent was shown: a vote traces to this
        return pkt

    def _header(self, r, now):
        w = r["weight"] if r.get("weight") is not None else None
        day = time.strftime("%Y-%m-%d", time.gmtime(r["ts"]))
        return f"[{r['store']}] {r['id']} | {day} | {'+'.join(r['regions'])} | {'w%.2f' % w if w is not None else 'w-'} | {r['source']} | s{r['score']:.3f}"

    def _build(self, who, regions, cands, stores_, budget, n_cand, note=None, max_items=0):
        cpt, now = self.cfg["chars_per_token"], int(self.clock())
        limit = budget * cpt
        title_fn = lambda n: f"PACKET v1 | for={who} | regions={','.join(regions) or '-'} | stores={'+'.join(stores_)} | n={n}/{n_cand}"
        lines, items, counts = [], [], {}
        # reserve the title line and the longest possible footer lines up front, so the finished text can never exceed the budget
        used = len(title_fn(len(cands))) + 1 + len(f"# {n_cand} more not shown (budget)\n") + (len(f"# {note}\n") if note else 0)
        stopped = "budget"
        for rank, r in enumerate(cands):
            if max_items and len(items) >= max_items:
                stopped = "limit"
                break
            head = self._header(r, now)
            body = ""
            if rank < self.cfg["top_bodies"] and r.get("body"):
                # one physical line per body, whatever line breaks it carries (CR, VT, FF, NEL, LS, PS too): a body must never be able to
                # start a line that looks like a header, because the headers are what an agent skims
                body = "    " + " ".join(r["body"].split())[: self.cfg["body_max_chars"]]
            cost = len(head) + 1
            if used + cost > limit:
                break
            with_body = body and used + cost + len(body) + 1 <= limit
            lines.append(head)
            if with_body:
                lines.append(body)
                cost += len(body) + 1
            used += cost
            items.append({"id": r["id"], "store": r["store"], "score": r["score"], "body": bool(with_body), "regions": r["regions"]})
            counts[r["store"]] = counts.get(r["store"], 0) + 1
        text = title_fn(len(items)) + "\n" + "\n".join(lines) + ("\n" if lines else "")
        if note:
            text += f"# {note}\n"
        if len(items) < len(cands):
            text += f"# {len(cands) - len(items)} more not shown ({stopped})\n"
        tok = tokens_of(text, cpt)
        assert tok <= budget, f"packet {tok} tokens over budget {budget}"
        return Packet(text, tok, budget, items, regions, counts, n_cand, len(cands) - len(items), note)
