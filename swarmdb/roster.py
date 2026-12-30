"""Agent roster (TODO 6): JSONL, one record per agent. Each line is the record envelope (id, ts, regions, source) plus name, role,
lane (home lane/node), stores it may read and deposit to (always through the dispenser), status, and (stages/cycles spec)
classification (llm | deterministic), stage, cadence, state inputs and perspective: what the agent knew when it voted or acted. The roster is DATA; this module
only validates and answers permission questions for the dispenser.

    entries = load_roster(path)            # raises RosterError listing every problem
    r = Roster(entries); r.may_read("agent-a", "gemstore")
"""
import json
from pathlib import Path

from . import schema

SCHEMA_PATH = Path(__file__).resolve().parent / "data" / "roster.schema.json"


class RosterError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors[:8]) + (f" (+{len(self.errors) - 8} more)" if len(self.errors) > 8 else ""))


def merged_schema():
    base = schema.load_schema()
    ros = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    merged = dict(base)
    merged["fields"] = dict(base["fields"], **ros["extra_fields"])
    return merged, ros


def validate_entries(entries, vocabulary=None, registry=None):
    """-> list of problems across the whole roster (empty = valid). With a registry, every store an entry names must have a registry entry."""
    sch, ros = merged_schema()
    errs, seen = [], {k: {} for k in ros["unique"]}
    vocab = vocabulary if vocabulary is not None else schema.load_vocabulary()[0]
    for i, e in enumerate(entries, 1):
        tag = f"entry {i} ({e.get('name', '?') if isinstance(e, dict) else '?'})"
        for p in schema.validate_record(e, store=None, vocabulary=vocab, schema=sch, weight_policy={}):
            errs.append(f"{tag}: {p}")
        if not isinstance(e, dict):
            continue
        if not (e.get("stores_read") or e.get("stores_deposit")):
            errs.append(f"{tag}: lists no store to read or deposit to")
        errs += [f"{tag}: {m}" for m in _stage_rules(e)]
        if registry is not None:
            known = {r.get("store") for r in registry if isinstance(r, dict)}
            for field in ("stores_read", "stores_deposit", "state_inputs"):
                errs += [f"{tag}: {field} names {s!r}, which has no registry entry" for s in (e.get(field) or []) if isinstance(s, str) and s not in known]
        for k in ros["unique"]:
            v = e.get(k)
            if v is None:
                continue
            if v in seen[k]:
                errs.append(f"{tag}: duplicate {k} {v!r} (also entry {seen[k][v]})")
            seen[k][v] = i
    return errs


NO_COMMIT_STORES = ("gemstore", "nmctstore")


def _stage_rules(e):
    """The spec's own constraints on a roster entry (stages/cycles, component 7)."""
    out = []
    stage, cls = e.get("stage"), e.get("classification")
    if stage == "BUILD" and cls is not None and cls != "deterministic":
        out.append("stage BUILD must be deterministic")
    if stage == "SUGGEST":
        if cls is not None and cls != "llm":
            out.append("stage SUGGEST is the LLM stage (classification must be llm)")
        bad = [s for s in (e.get("stores_deposit") or []) if s in NO_COMMIT_STORES]
        if bad:
            out.append("a SUGGEST agent never commits: it may not deposit to " + ", ".join(bad))
    ins, rd = e.get("state_inputs"), e.get("stores_read")
    if isinstance(ins, list) and isinstance(rd, list):
        out += [f"state input {s!r} is not a store this agent may read" for s in ins if s in schema_store_names() and s not in rd]
    return out


def schema_store_names():
    from . import stores
    return set(stores.load_spec()["stores"])


def load_roster(path, registry=None):
    entries = schema.load_jsonl(path)
    errs = validate_entries(entries, registry=registry)
    if errs:
        raise RosterError(errs)
    return entries


class Roster:
    def __init__(self, entries):
        self.by_name = {e["name"]: e for e in entries}
        for e in entries:
            for a in e.get("aliases", []):
                self.by_name.setdefault(a, e)

    def get(self, who):
        return self.by_name.get(who)

    def active(self, who):
        e = self.get(who)
        return bool(e) and e["status"] != "retired"

    def may_read(self, who, store):
        e = self.get(who)
        return bool(e) and e["status"] != "retired" and store in e["stores_read"]

    def may_deposit(self, who, store, regions):
        e = self.get(who)
        return (bool(e) and e["status"] != "retired" and store in e["stores_deposit"]
                and set(regions) <= set(e["regions"]))


    def knew(self, who):
        """What the agent could see through the dispenser: (stores it takes as state inputs, regions it is cleared for)."""
        e = self.get(who)
        return None if e is None else {"stores": list(e["state_inputs"]), "regions": list(e["regions"]), "perspective": e["perspective"]}
