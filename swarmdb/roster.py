"""Agent roster (TODO 6): JSONL, one record per agent. Each line is the record envelope (id, ts, regions, source) plus name, role,
lane (home lane/node), stores it may read and deposit to (always through the dispenser), and status. The roster is DATA; this module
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


def validate_entries(entries, vocabulary=None):
    """-> list of problems across the whole roster (empty = valid)."""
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
        for k in ros["unique"]:
            v = e.get(k)
            if v is None:
                continue
            if v in seen[k]:
                errs.append(f"{tag}: duplicate {k} {v!r} (also entry {seen[k][v]})")
            seen[k][v] = i
    return errs


def load_roster(path):
    entries = schema.load_jsonl(path)
    errs = validate_entries(entries)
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
