"""Dispenser v1 (TODO 5): deposit + dispense for the gemstore and giststore first. The only door to the stores.

    d = Dispenser(base_dir, roster=Roster(entries))
    packet = d.dispense("agent-a", context="tune the smoother filter", from_stores=["gemstore", "giststore"])
    d.deposit("agent-b", "giststore", record)

context -> region codes (keywords in the vocabulary) -> candidates from each store -> ranked by weight x recency x region fit ->
ONE packet, bounded by a fixed token budget: one header line per record, a body only for the top hits. No agent writes a store
directly (writes need a token that only the dispenser, dbwarden, the action log and rememberwhen hold), and every dispense,
deposit and denial is logged with who, regions, count and store.
"""
import json
import math
import re
import time
from pathlib import Path

from . import actionlog, schema, stores

CONFIG_PATH = Path(__file__).resolve().parent / "data" / "dispenser.json"


class Denied(PermissionError):
    pass


class BudgetTooSmall(ValueError):
    pass


def load_config(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


class Packet:
    def __init__(self, text, tokens, budget, items, regions, counts, candidates, dropped, note=None):
        self.text, self.tokens, self.budget, self.items = text, tokens, budget, items
        self.regions, self.counts, self.candidates, self.dropped, self.note = regions, counts, candidates, dropped, note

    def __len__(self):
        return len(self.items)

    def ids(self):
        return [i["id"] for i in self.items]


def tokens_of(text, chars_per_token):
    return math.ceil(len(text) / float(chars_per_token))


class Dispenser:
    def __init__(self, base, roster=None, config=None, clock=time.time, log_sink=None):
        self.base, self.roster, self.cfg, self.clock = Path(base), roster, config or load_config(), clock
        self.spec = stores.load_spec()
        self.token = stores.grant_write("dispenser", self.spec)
        self._conns = {}
        self.codes, self._infra = stores.vocabulary()
        self._recs = {r["regions"][0]: r for r in schema.load_vocabulary()[1]}
        if log_sink is None:
            log_sink = actionlog.StoreSink(self._conn("actionstore"))
        self.log = actionlog.ActionLog(log_sink, self._infra, clock)

    def _conn(self, store):
        if store not in self._conns:
            self._conns[store] = stores.connect(store, self.base, spec=self.spec)
        return self._conns[store]

    def close(self):
        for c in self._conns.values():
            c.close()
        self._conns = {}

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
    def deposit(self, who, store, record):
        if not isinstance(who, str) or not who:
            raise Denied("a deposit needs a named depositor")
        regions = list(record.get("regions") or [])
        if self.roster is not None and not self.roster.may_deposit(who, store, regions):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "not allowed to deposit to this store or region")
            raise Denied(f"{who!r} may not deposit to {store} for regions {regions}")
        if record.get("source") not in (None, who):
            self.log.log(who, "deny-deposit", store, regions or None, 0, False, "source does not match the depositor")
            raise Denied("a record's source must be the depositor")
        rec = dict(record)
        rec["source"] = who
        rec.setdefault("ts", int(self.clock()))
        try:
            stores.put(self._conn(store), store, rec, self.token, hold_sink=self.log.event)
        except Exception as e:
            self.log.log(who, "deposit", store, regions or None, 0, False, type(e).__name__)
            raise
        self.log.log(who, "deposit", store, rec["regions"], 1, True, rec["id"])
        return rec

    # ---- dispense ----
    def _candidates(self, store, regions):
        conn, k = self._conn(store), self.cfg["candidates_per_store"]
        seen, out = set(), []
        for order in ("weight", "ts"):
            for r in stores.query(conn, regions=regions, limit=k, order=order):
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

    def dispense(self, who, context=None, regions=None, from_stores=None, budget=None):
        stores_ = list(from_stores) if from_stores else list(self.cfg["stores_default"])
        budget = int(budget if budget is not None else self.cfg["token_budget"])
        if not isinstance(who, str) or not who:
            raise Denied("a dispense needs a named requester")
        if budget < self.cfg["min_budget_tokens"]:
            raise BudgetTooSmall(f"budget {budget} is below the minimum {self.cfg['min_budget_tokens']}")
        regions = list(regions) if regions else self.context_regions(context or "")
        for s in stores_:
            if s not in self.spec["stores"]:
                raise ValueError(f"unknown store {s!r}")
            if self.roster is not None and not self.roster.may_read(who, s):
                self.log.log(who, "deny-dispense", s, regions or None, 0, False, "not allowed to read this store")
                raise Denied(f"{who!r} may not read {s}")
        if not regions:
            pkt = self._build(who, [], [], stores_, budget, 0, note="no region matched the context")
            self.log.log(who, "dispense", "+".join(stores_), None, 0, True, "no region matched")
            return pkt
        now = int(self.clock())
        cands = [r for s in stores_ for r in self._candidates(s, regions)]
        for r in cands:
            r["score"] = self.score(r, regions, now)
        cands.sort(key=lambda r: (-r["score"], r["store"], r["id"]))
        pkt = self._build(who, regions, cands, stores_, budget, len(cands))
        self.log.log(who, "dispense", "+".join(stores_), regions, len(pkt.items), True,
                     f"candidates={len(cands)} tokens={pkt.tokens}/{budget}")
        return pkt

    def _header(self, r, now):
        w = r["weight"] if r.get("weight") is not None else None
        day = time.strftime("%Y-%m-%d", time.gmtime(r["ts"]))
        return f"[{r['store']}] {r['id']} | {day} | {'+'.join(r['regions'])} | {'w%.2f' % w if w is not None else 'w-'} | {r['source']} | s{r['score']:.3f}"

    def _build(self, who, regions, cands, stores_, budget, n_cand, note=None):
        cpt, now = self.cfg["chars_per_token"], int(self.clock())
        limit = budget * cpt
        title_fn = lambda n: f"PACKET v1 | for={who} | regions={','.join(regions) or '-'} | stores={'+'.join(stores_)} | n={n}/{n_cand}"
        lines, items, counts = [], [], {}
        # reserve the title line and the longest possible footer lines up front, so the finished text can never exceed the budget
        used = len(title_fn(len(cands))) + 1 + len(f"# {n_cand} more not shown (budget)\n") + (len(f"# {note}\n") if note else 0)
        for rank, r in enumerate(cands):
            head = self._header(r, now)
            body = ""
            if rank < self.cfg["top_bodies"] and r.get("body"):
                body = "    " + r["body"][: self.cfg["body_max_chars"]].replace("\n", " ")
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
            text += f"# {len(cands) - len(items)} more not shown (budget)\n"
        tok = tokens_of(text, cpt)
        assert tok <= budget, f"packet {tok} tokens over budget {budget}"
        return Packet(text, tok, budget, items, regions, counts, n_cand, len(cands) - len(items), note)
