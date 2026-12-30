"""Store registry (build step 1: "registry entries, local paths first"). One entry per store: where it is and which schema version it
speaks. An agent asks the registry, it never hardcodes a location. The anchor client keeps the real registry (with tailnet
addresses); this module reads and checks the entries MindPalace needs, so the proofs run without that client.

    entries = load_registry()                       # data dir registry.jsonl (generic fixture unless SWARMDB_DATA is set)
    path = resolve(entries, "gemstore", base_dir)   # local path first
    spec = bind(stores.load_spec(), entries)        # the rules with every store at its registry path (Dispenser, DBWarden take registry=entries)
    node = tailnet(entries, "gemstore")             # None until an address is filed; "node:port" after

An entry is the record envelope (id, ts, regions, source) plus store, path (relative to the base folder), schema_version and
tailnet (null or {"node": name, "port": n}). Addresses are DATA in the file: nothing in the code names a node.
"""
import copy
import re
from pathlib import Path

from . import schema, stores

PATH_RE = re.compile(r"^(?![A-Za-z]:)(?!/)(?!.*(?:^|/)\.\.(?:/|$))[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")


class RegistryError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors[:8]) + (f" (+{len(self.errors) - 8} more)" if len(self.errors) > 8 else ""))


def _envelope_errors(e, vocab):
    sch = schema.load_schema()
    sch = dict(sch, fields=dict(sch["fields"], store={"type": "string", "required": True, "min_len": 1, "max_len": 32},
                                path={"type": "string", "required": True, "min_len": 1, "max_len": 200},
                                schema_version={"type": "int", "required": True, "min": 1, "max": 1000},
                                tailnet={"type": "object", "required": False}))
    return schema.validate_record(e, store=None, vocabulary=vocab, schema=sch, weight_policy={}, corr_policy={})


def validate_entries(entries, spec=None, vocabulary=None):
    """-> list of problems for the whole registry (empty = valid): every store exactly once, a relative path, a sane tailnet block."""
    spec = spec or stores.load_spec()
    vocab = vocabulary if vocabulary is not None else schema.load_vocabulary()[0]
    errs, seen = [], {}
    for i, e in enumerate(entries, 1):
        tag = f"entry {i} ({e.get('store', '?') if isinstance(e, dict) else '?'})"
        for p in _envelope_errors(e, vocab):
            errs.append(f"{tag}: {p}")
        if not isinstance(e, dict):
            continue
        st = e.get("store")
        if st is not None:
            if st not in spec["stores"]:
                errs.append(f"{tag}: unknown store {st!r}")
            elif st in seen:
                errs.append(f"{tag}: store {st!r} is listed twice (also entry {seen[st]})")
            seen[st] = i
        p = e.get("path")
        if isinstance(p, str) and not PATH_RE.match(p):
            errs.append(f"{tag}: path must be relative to the base folder, no drive, no '..'")
        t = e.get("tailnet")
        if t is not None:
            if not (isinstance(t, dict) and set(t) == {"node", "port"} and isinstance(t["node"], str) and t["node"]
                    and isinstance(t["port"], int) and not isinstance(t["port"], bool) and 1 <= t["port"] <= 65535):
                errs.append(f"{tag}: tailnet must be null or exactly {{node: name, port: 1-65535}}")
    for name in spec["stores"]:
        if name not in seen:
            errs.append(f"store {name!r} has no registry entry")
    return errs


def default_path():
    p = schema.data_dir() / "registry.jsonl"
    return p if p.exists() else schema.FIXTURES / "registry.jsonl"


def load_registry(path=None, spec=None, vocabulary=None):
    entries = schema.load_jsonl(path or default_path())
    errs = validate_entries(entries, spec, vocabulary)
    if errs:
        raise RegistryError(errs)
    return entries


def entry(entries, store):
    for e in entries:
        if e["store"] == store:
            return e
    raise KeyError(store)


def resolve(entries, store, base):
    """The local path of a store: the base folder plus the registry's relative path."""
    return Path(base) / entry(entries, store)["path"]


def bind(spec, entries):
    """A copy of the store rules whose store files are the registry's relative paths (local path first), so every module that takes a
    `spec` finds the stores where the registry says they are. The registry must cover every store in the rules."""
    out = copy.deepcopy(spec)
    for store in out["stores"]:
        out["stores"][store]["file"] = entry(entries, store)["path"]
    return out


def tailnet(entries, store):
    t = entry(entries, store).get("tailnet")
    return None if t is None else f"{t['node']}:{t['port']}"


def expected_schema_version(entries, store):
    return entry(entries, store)["schema_version"]
