"""hermes_gate.py - ask the resource budget "is there room to start a heavy job now?" WITHOUT taking the slot.

  python tools/hermes_gate.py check [--class heavy] [--job NAME]     exit 0 = room, exit 75 = not now (prints why + wait seconds)
  python tools/hermes_gate.py wait  [--class heavy] [--max SECS]     poll until there is room (default 600 s), exit 0 / 75
  python tools/hermes_gate.py selftest

Why: a Hermes worker that is spawned while the heavy slot is refused sits in budget.py DENY loops until its 2 h limit and is recorded
as timed_out (t_97dd6124, 2026-12-13). Callers (a dispatcher wrapper, a card's first step) can call `check` first and not start at all.

Read-only: it reuses budget.decide() and the budget's own probes (free RAM, CPU, disk queue). It never starts a job, takes a slot,
unloads a model or changes a limit. If budget.py cannot be imported it reports "unknown" and exits 0 (unknown never blocks).
"""
import importlib.util, json, os, sys, time

ENGINE = os.path.join(os.path.expanduser("~"), ".aria", "engine", "budget.py")
BUSY = 75


def load_budget(path=ENGINE):
    spec = importlib.util.spec_from_file_location("aria_budget", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    spec.loader.exec_module(mod)
    return mod


def check(cls="heavy", job="gate-probe", bud=None, probes=None, now=time.time):
    """-> dict(ok, reason, wait_s). `probes` may supply free/cpu/disk callables (tests)."""
    try:
        bud = bud or load_budget()
    except Exception as e:  # unknown never blocks
        return {"ok": True, "reason": "unknown: budget.py not loadable (%s)" % e, "wait_s": 0}
    p = probes or {}
    b = bud.budget_for(cls)
    free = p.get("free", bud.free_ram_mb)()
    cpu = p.get("cpu", bud.cpu_pct)()
    dq = p.get("disk", bud.disk_queue)() if b["class"] == "heavy" else None
    ok, why, wait = bud.decide(bud.history(job), now(), b, free, cpu, disk_q=dq)
    return {"ok": bool(ok), "reason": why, "wait_s": int(wait or 0), "free_mb": free, "disk_q": dq}


def wait(cls="heavy", max_s=600, poll_s=20, **kw):
    t0 = time.time()
    while True:
        r = check(cls, **kw)
        if r["ok"] or time.time() - t0 >= max_s:
            return r
        time.sleep(min(poll_s, max(1, r["wait_s"] or poll_s)))


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    class FakeBud:
        def __init__(self, allow, why="", wait=0):
            self.a = (allow, why, wait)
        def budget_for(self, cls): return {"class": cls, "ram": 1000, "ttl": 60}
        def free_ram_mb(self): return 5000
        def cpu_pct(self): return 10.0
        def disk_queue(self): return 2.0
        def history(self, job): return []
        def decide(self, *a, **k): return self.a

    r = check(bud=FakeBud(True))
    t("room -> ok", r["ok"] and r["wait_s"] == 0)
    r = check(bud=FakeBud(False, "RAM: 1959 MB free", 60))
    t("denied -> not ok with reason and wait", (not r["ok"]) and "RAM" in r["reason"] and r["wait_s"] == 60)
    r = check(bud=FakeBud(False, "disk: queue 11 over ceiling 8", 120), probes={"free": lambda: 9, "cpu": lambda: 1.0, "disk": lambda: 11.0})
    t("probes are injectable and reported", r["disk_q"] == 11.0 and r["free_mb"] == 9)
    import tempfile
    bad = os.path.join(tempfile.gettempdir(), "no_such_budget.py")
    try:
        load_budget(bad); loaded = True
    except Exception:
        loaded = False
    t("missing budget.py raises in loader (check() turns it into unknown/ok)", not loaded)
    print("%d failed" % n)
    return 1 if n else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        sys.exit(selftest())
    cls = a[a.index("--class") + 1] if "--class" in a else "heavy"
    job = a[a.index("--job") + 1] if "--job" in a else "gate-probe"
    if a[:1] == ["check"]:
        r = check(cls, job)
    elif a[:1] == ["wait"]:
        r = wait(cls, int(a[a.index("--max") + 1]) if "--max" in a else 600, job=job)
    else:
        print(__doc__); sys.exit(2)
    try:  # advisory: publish so other systems can back off; never fails the gate
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import status_bus
        status_bus.publish("hermes_gate", {"heavy_ok": r["ok"], "reason": r["reason"], "free_mb": r.get("free_mb"), "disk_q": r.get("disk_q")}, ttl=180)
    except Exception:
        pass
    print(json.dumps(r))
    sys.exit(0 if r["ok"] else BUSY)
