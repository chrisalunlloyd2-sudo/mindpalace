import re, os, sys, logging
src = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r"SPAWN_GATE_BUSY_EXIT = 75.*?\n\n\ndef dispatch_once", src, re.S)
code = m.group(0).rsplit("def dispatch_once", 1)[0]
from typing import Optional
ns = {"os": os, "Optional": Optional, "_log": logging.getLogger("t")}
exec(code, ns)
g = ns["_spawn_gate_open"]
py = sys.executable.replace("\\", "/")
def cmd(c): return py + ' -c "' + c + '"'
cases = [
 ("not configured",           None,                                  (True, "")),
 ("blank",                    "   ",                                 (True, "")),
 ("exit 0 -> open",           cmd("import sys; sys.exit(0)"),        (True, "")),
 ("exit 75 -> closed+reason", cmd("print('CPU 100 over ceiling'); import sys; sys.exit(75)"), (False, "CPU 100 over ceiling")),
 ("other exit -> open",       cmd("import sys; sys.exit(2)"),        (True, "")),
 ("missing binary -> open",   "no_such_gate_binary_xyz",             (True, "")),
]
bad = 0
for name, c, want in cases:
    got = g(c)
    ok = got == want
    bad += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + name, "" if ok else got)
print(bad, "failed")
