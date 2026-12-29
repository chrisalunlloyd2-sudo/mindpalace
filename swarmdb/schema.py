"""Record schema validation (TODO 1). The rules are DATA (data/record.schema.json); region codes come from a vocabulary
file (regions.jsonl, itself in record shape). No third-party dependency.

    errors = validate_record(rec, store="gemstore")      # [] when valid
    check_record(rec, store="gemstore")                  # raises RecordError listing every problem

Data directory: env SWARMDB_DATA if set, else swarmdb/fixtures (generic codes, safe to publish). The real vocabulary and
roster stay outside the public repo and are selected with SWARMDB_DATA.
"""
import copy
import json
import math
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "data" / "record.schema.json"
FIXTURES = HERE / "fixtures"


class RecordError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def data_dir():
    env = os.environ.get("SWARMDB_DATA")
    return Path(env) if env else FIXTURES


_schema_cache = {}


def load_schema(path=None):
    """The envelope rules. Cached by file time stamp: validating a batch must not re-read and re-parse the file for every record."""
    path = Path(path or SCHEMA_PATH)
    stamp = path.stat().st_mtime_ns
    hit = _schema_cache.get(str(path))
    if hit is None or hit[0] != stamp:
        with open(path, encoding="utf-8") as fh:
            hit = _schema_cache[str(path)] = (stamp, json.load(fh))
    return copy.deepcopy(hit[1])                   # a copy: a caller that edits the rules in place must not change them for everyone else


def _store_names():
    path = HERE / "data" / "stores.json"
    with open(path, encoding="utf-8") as fh:
        return set(json.load(fh)["stores"])


def load_weight_policy(path=None):
    """store -> required | optional | none, from the store table (data/stores.json)."""
    path = Path(path) if path else HERE / "data" / "stores.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        return {name: s.get("weight", "optional") for name, s in json.load(fh)["stores"].items()}


def load_corr_policy(path=None):
    """store -> required | optional, from the store table: does a record in this store need a correlation id?"""
    path = Path(path) if path else HERE / "data" / "stores.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fh:
        return {name: s.get("corr", "optional") for name, s in json.load(fh)["stores"].items()}


def load_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise ValueError(f"{Path(path).name} line {n}: not JSON ({e.msg})") from None
    return out


def load_vocabulary(path=None):
    """-> (codes in file order, records). Each region is a record whose regions == [its own code]."""
    recs = load_jsonl(path or (data_dir() / "regions.jsonl"))
    codes = []
    for r in recs:
        regs = r.get("regions")
        if not (isinstance(regs, list) and len(regs) == 1 and isinstance(regs[0], str)):
            raise ValueError(f"region record {r.get('id')!r}: regions must be exactly its own code")
        codes.append(regs[0])
    if len(set(codes)) != len(codes):
        raise ValueError("duplicate region code in the vocabulary file")
    return codes, recs


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_record(rec, store=None, vocabulary=None, schema=None, weight_policy=None, corr_policy=None):
    """Return a list of problems (empty = valid). Never raises on bad input."""
    schema = schema or load_schema()
    if not isinstance(rec, dict):
        return ["record is not an object"]
    fields = schema["fields"]
    errs = []
    if schema.get("unknown_fields") == "reject":
        for k in rec:
            if k not in fields:
                errs.append(f"unknown field {k!r}")
    vocab = set(vocabulary if vocabulary is not None else load_vocabulary()[0])
    if weight_policy is None:
        weight_policy = load_weight_policy()
    if corr_policy is None:
        corr_policy = load_corr_policy()
    policy = weight_policy.get(store, "optional") if store else "optional"
    cpolicy = corr_policy.get(store, "optional") if store else "optional"
    for name, spec in fields.items():
        req = spec.get("required", False)
        if req == "per_store":
            req = (cpolicy if spec.get("policy") == "corr" else policy) == "required"
        present = name in rec and rec[name] is not None
        if not present:
            if req:
                errs.append(f"missing required field {name!r}")
            continue
        v, t = rec[name], spec["type"]
        if name == "weight" and policy == "none":
            errs.append("weight is not used by this store")
            continue
        if t == "string":
            if not isinstance(v, str):
                errs.append(f"{name} must be a string")
                continue
            if len(v) < spec.get("min_len", 0):
                errs.append(f"{name} is too short")
            if len(v) > spec.get("max_len", 10 ** 9):
                errs.append(f"{name} is longer than {spec['max_len']}")
            if "pattern" in spec and v and not re.match(spec["pattern"], v):
                errs.append(f"{name} has characters outside the allowed set")
        elif t == "int":
            if not _is_int(v):
                errs.append(f"{name} must be an integer")
            else:
                if v < spec.get("min", -(10 ** 18)):
                    errs.append(f"{name} is below {spec['min']}")
                if v > spec.get("max", 10 ** 18):
                    errs.append(f"{name} is above {spec['max']}")
        elif t == "float":
            if not _is_num(v):
                errs.append(f"{name} must be a finite number")
            else:
                if v < spec.get("min", -math.inf):
                    errs.append(f"{name} is below {spec['min']}")
                if v > spec.get("max", math.inf):
                    errs.append(f"{name} is above {spec['max']}")
        elif t == "object":
            if not isinstance(v, dict):
                errs.append(f"{name} must be an object")
        elif t == "enum":
            if v not in spec["values"]:
                errs.append(f"{name} must be one of {', '.join(spec['values'])}")
        elif t in ("string_list", "store_list"):
            if not (isinstance(v, list) and all(isinstance(c, str) and c for c in v)):
                errs.append(f"{name} must be a list of names")
                continue
            if len(set(v)) != len(v):
                errs.append(f"{name} repeats a name")
            if t == "store_list":
                known = _store_names()
                for c in v:
                    if c not in known:
                        errs.append(f"{name}: unknown store {c!r}")
        elif t == "region_list":
            if not (isinstance(v, list) and all(isinstance(c, str) for c in v)):
                errs.append(f"{name} must be a list of region codes")
                continue
            if len(v) < spec.get("min_items", 0):
                errs.append(f"{name} needs at least {spec['min_items']} region code")
            if len(v) > spec.get("max_items", 10 ** 9):
                errs.append(f"{name} has more than {spec['max_items']} region codes")
            if spec.get("unique") and len(set(v)) != len(v):
                errs.append(f"{name} repeats a region code")
            for c in v:
                if c not in vocab:
                    errs.append(f"{name}: unknown region code {c!r}")
    return errs


def check_record(rec, **kw):
    errs = validate_record(rec, **kw)
    if errs:
        raise RecordError(errs)
    return rec
