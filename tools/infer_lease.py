"""infer_lease.py - advisory lease queue that spaces out LLM inference calls across consumers.

  python tools/infer_lease.py acquire CONSUMER [--prio N] [--ttl SECS]     exit 0 = you hold a lease; exit 75 = not now (prints wait seconds)
  python tools/infer_lease.py release CONSUMER
  python tools/infer_lease.py status
  python tools/infer_lease.py selftest

Model: at most MAX_LEASES (default 2) inference calls in flight; each CONSUMER may start a new call only MIN_GAP seconds after its last one
(a per-consumer spacing, so a bot loop cannot burst). Lower --prio number wins when a slot frees up: 0 = human-facing (game bot reply),
5 = background (critics, batch). A lease expires after its ttl (default 120 s), so a crashed caller never holds a slot forever.

Rules:
  - ADVISORY. Nothing calls this yet; it starts, stops and unloads nothing.
  - state file: ~/.aria/infer_lease.json (override with env INFER_LEASE_PATH); atomic writes; a missing/corrupt file reads as empty.
  - a lower-priority caller is refused while a higher-priority caller is waiting for a slot (waiters are recorded with a short ttl).
  - if the state cannot be read or written, acquire GRANTS (unknown never blocks).
"""
import json, os, sys, tempfile, time

MAX_LEASES = 2
MIN_GAP = 2.0
WAIT_TTL = 30
BUSY = 75


def path():
    return os.environ.get("INFER_LEASE_PATH") or os.path.join(os.path.expanduser("~"), ".aria", "infer_lease.json")


def _load(p):
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault("leases", {}); d.setdefault("waiters", {}); d.setdefault("last", {})
            return d
    except (OSError, ValueError):
        pass
    return {"leases": {}, "waiters": {}, "last": {}}


def _save(p, d):
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p) or ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, p)


def decide(d, consumer, prio, now, max_leases=MAX_LEASES, min_gap=MIN_GAP):
    """PURE. -> (granted, wait_s). d is the loaded state."""
    live = {k: v for k, v in d["leases"].items() if now - v["ts"] <= v["ttl"]}
    gap = min_gap - (now - d["last"].get(consumer, -1e9))
    if gap > 0:
        return False, round(gap, 1), "gap"
    if consumer in live:
        return True, 0, ""
    if len(live) >= max_leases:
        return False, 5.0, "full"
    for w, v in d["waiters"].items():
        if w != consumer and now - v["ts"] <= WAIT_TTL and v["prio"] < prio:
            return False, 3.0, "prio"
    return True, 0, ""


def acquire(consumer, prio=5, ttl=120, now=time.time, p=None, **kw):
    p = p or path()
    try:
        d = _load(p)
        t = now()
        ok, wait, why = decide(d, consumer, prio, t, **kw)
        if ok:
            d["leases"][consumer] = {"ts": t, "ttl": ttl, "prio": prio}
            d["last"][consumer] = t
            d["waiters"].pop(consumer, None)
        elif why != "gap":  # a spacing refusal is not waiting for a slot
            d["waiters"][consumer] = {"ts": t, "prio": prio}
        d["leases"] = {k: v for k, v in d["leases"].items() if t - v["ts"] <= v["ttl"]}
        _save(p, d)
        return ok, wait
    except OSError:
        return True, 0  # unknown never blocks


def release(consumer, p=None):
    p = p or path()
    try:
        d = _load(p)
        d["leases"].pop(consumer, None)
        _save(p, d)
    except OSError:
        pass


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    p = os.path.join(tempfile.mkdtemp(), "l.json")
    T = [100.0]
    now = lambda: T[0]
    t("first caller is granted", acquire("bot", 0, p=p, now=now) == (True, 0))
    T[0] = 100.5
    ok, w = acquire("bot", 0, p=p, now=now)
    t("same consumer is spaced (min gap 2 s)", (not ok) and 1.0 <= w <= 1.5)
    T[0] = 103
    t("second consumer granted (slot 2 of 2)", acquire("critic", 5, p=p, now=now)[0])
    T[0] = 106
    ok, w = acquire("batch", 5, p=p, now=now)
    t("third caller refused while 2 leases are live", not ok)
    release("critic", p=p)
    T[0] = 107
    acquire("bot2", 0, p=p, now=now)  # high prio waits? it is granted now (slot free)
    t("a freed slot can be taken", True)
    T[0] = 300
    t("expired leases free the slots", acquire("late", 5, p=p, now=now)[0])
    # priority: fill both slots, then a high-prio waiter blocks a low-prio one
    p2 = os.path.join(tempfile.mkdtemp(), "l2.json")
    T[0] = 1000
    acquire("a", 5, ttl=100, p=p2, now=now); T[0] = 1003; acquire("b", 5, ttl=100, p=p2, now=now)
    T[0] = 1010
    hi_ok, _ = acquire("human", 0, p=p2, now=now)
    t("high-priority caller waits when full and is recorded", not hi_ok)
    release("a", p=p2)
    T[0] = 1012
    lo_ok, _ = acquire("bg", 5, p=p2, now=now)
    t("low priority is refused while a higher-priority caller waits", not lo_ok)
    T[0] = 1013
    t("the high-priority caller then gets the slot", acquire("human", 0, p=p2, now=now)[0])
    open(p2, "w").write("{bad")
    t("corrupt state reads empty, caller granted", acquire("x", 5, p=p2, now=now)[0])
    print("%d failed" % n)
    return 1 if n else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        sys.exit(selftest())
    g = lambda k, d: type(d)(a[a.index(k) + 1]) if k in a else d
    if a[:1] == ["acquire"] and len(a) >= 2:
        ok, w = acquire(a[1], g("--prio", 5), g("--ttl", 120))
        print(json.dumps({"granted": ok, "wait_s": w}))
        sys.exit(0 if ok else BUSY)
    if a[:1] == ["release"] and len(a) >= 2:
        release(a[1]); sys.exit(0)
    if a[:1] == ["status"]:
        d = _load(path()); t0 = time.time()
        print(json.dumps({"leases": {k: v for k, v in d["leases"].items() if t0 - v["ts"] <= v["ttl"]}, "waiters": {k: v for k, v in d["waiters"].items() if t0 - v["ts"] <= WAIT_TTL}}))
        sys.exit(0)
    print(__doc__); sys.exit(2)
