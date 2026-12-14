"""status_bus.py - one small JSON file where each system publishes its own load, so the others can back off their inference.

  python tools/status_bus.py publish NAME KEY=VALUE [KEY=VALUE ...] [--ttl SECS]
  python tools/status_bus.py read [NAME]
  python tools/status_bus.py selftest

Publishers: the game ("frame_budget_degraded"), hermes_gate ("heavy_ok", "reason"), budget-aware wrappers ("disk_q", "cpu").
Readers: anything that is about to start LLM work and can wait.

Rules:
  - file: ~/.aria/status_bus.json (override with env STATUS_BUS_PATH). Each publisher owns only its own NAME key.
  - every entry has a timestamp and a ttl (default 120 s). A stale entry reads as ABSENT, and absent never blocks (a dead publisher
    cannot freeze the system).
  - writes are atomic (temp file + replace); a corrupt or missing file reads as empty.
  - advisory only: nothing here starts, stops or unloads anything.
"""
import json, os, sys, tempfile, time

DEFAULT_TTL = 120


def path():
    return os.environ.get("STATUS_BUS_PATH") or os.path.join(os.path.expanduser("~"), ".aria", "status_bus.json")


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def publish(name, fields, ttl=DEFAULT_TTL, now=time.time, p=None):
    p = p or path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    d = _load(p)
    d[name] = {"ts": now(), "ttl": ttl, "data": fields}
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p) or ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def read(name=None, now=time.time, p=None):
    """-> {name: data} of LIVE entries only (stale ones are dropped), or just one entry's data ({} if absent/stale)."""
    d = _load(p or path())
    t = now()
    live = {k: v["data"] for k, v in d.items() if isinstance(v, dict) and t - v.get("ts", 0) <= v.get("ttl", DEFAULT_TTL)}
    return live.get(name, {}) if name else live


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    d = tempfile.mkdtemp()
    p = os.path.join(d, "bus.json")
    t("missing file reads empty", read(p=p) == {})
    publish("game", {"frame_budget_degraded": True}, p=p, now=lambda: 1000)
    publish("gate", {"heavy_ok": False}, ttl=30, p=p, now=lambda: 1000)
    t("both publishers visible while fresh", read(p=p, now=lambda: 1010) == {"game": {"frame_budget_degraded": True}, "gate": {"heavy_ok": False}})
    t("a publisher only replaces its own entry", read("game", p=p, now=lambda: 1010) == {"frame_budget_degraded": True})
    t("stale entry reads as absent (gate ttl 30)", read("gate", p=p, now=lambda: 1100) == {} and "game" in read(p=p, now=lambda: 1100))
    open(p, "w").write("{not json")
    t("corrupt file reads empty, never raises", read(p=p) == {})
    publish("game", {"x": 1}, p=p, now=lambda: 5)
    t("publish recovers a corrupt file", read("game", p=p, now=lambda: 6) == {"x": 1})
    print("%d failed" % n)
    return 1 if n else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        sys.exit(selftest())
    if a[:1] == ["read"]:
        print(json.dumps(read(a[1] if len(a) > 1 else None)))
        sys.exit(0)
    if a[:1] == ["publish"] and len(a) >= 3:
        ttl = int(a[a.index("--ttl") + 1]) if "--ttl" in a else DEFAULT_TTL
        kv = {}
        for x in a[2:]:
            if "=" in x and not x.startswith("--"):
                k, v = x.split("=", 1)
                kv[k] = v
        publish(a[1], kv, ttl)
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
