"""model_residency.py - report which local Ollama models are loaded, and (only with --apply) stop the ones that should not stay resident.

  python tools/model_residency.py                      report: what is loaded, how big, and what it WOULD stop
  python tools/model_residency.py --keep NAME [--keep NAME2] [--apply]
  python tools/model_residency.py selftest

Why: on 2026-12-13 a resident local model (deepseek-r1:1.5b, 1.4 GB, 100% CPU) pushed free RAM under the heavy-slot floor, so a
--selftest was refused for hours. Cloud models (no local weights) cost no RAM and are never touched.

Rules:
  - default is REPORT ONLY. Nothing is stopped unless --apply is given.
  - --keep NAME protects a model (prefix match, so "qwen3" keeps "qwen3:8b").
  - only models listed by `ollama ps` are candidates; it never pulls, removes or deletes a model, only `ollama stop NAME`.
  - a model whose UNTIL says it is already stopping is skipped.
"""
import re, subprocess, sys


def parse_ps(text):
    """-> list of dicts(name, size_mb, processor, until) from `ollama ps` output. Tolerates ANSI codes and an empty list."""
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text or "")
    lines = [l for l in text.splitlines() if l.strip()]
    out = []
    for l in lines:
        if l.upper().startswith("NAME"):
            continue
        cols = re.split(r"\s{2,}", l.strip())
        if len(cols) < 4:
            continue
        m = re.match(r"([\d.]+)\s*(GB|MB|KB)", cols[2], re.I)
        size = 0.0
        if m:
            size = float(m.group(1)) * {"GB": 1024, "MB": 1, "KB": 1 / 1024}[m.group(2).upper()]
        out.append({"name": cols[0], "size_mb": round(size), "processor": cols[3], "until": cols[-1]})
    return out


def plan(models, keep=()):
    """PURE. -> (to_stop, kept). Keeps by prefix; skips models already stopping."""
    stop, kept = [], []
    for m in models:
        if any(m["name"].startswith(k) for k in keep) or "stopping" in m["until"].lower():
            kept.append(m)
        else:
            stop.append(m)
    return stop, kept


def selftest():
    n = 0

    def t(name, cond):
        nonlocal n
        print(("PASS " if cond else "FAIL ") + name)
        n += 0 if cond else 1

    sample = ("NAME                ID              SIZE      PROCESSOR    CONTEXT    RUNNER      UNTIL       \n"
              "deepseek-r1:1.5b    e0979632db5a    1.4 GB    100% CPU     8192       llamacpp    4 minutes from now\n"
              "qwen3:8b            aaaabbbbcccc    5.2 GB    100% GPU     8192       llamacpp    Stopping...\n")
    ms = parse_ps(sample)
    t("parses both rows", [m["name"] for m in ms] == ["deepseek-r1:1.5b", "qwen3:8b"])
    t("sizes in MB", ms[0]["size_mb"] == round(1.4 * 1024) and ms[1]["size_mb"] == round(5.2 * 1024))
    t("empty / header-only output is an empty list", parse_ps("") == [] and parse_ps("NAME ID SIZE PROCESSOR CONTEXT UNTIL\n") == [])
    t("ANSI spinner codes are ignored", len(parse_ps("\x1b[?25l\x1b[2K" + sample)) == 2)
    stop, kept = plan(ms, keep=())
    t("a model already Stopping is skipped, the other is planned", [m["name"] for m in stop] == ["deepseek-r1:1.5b"] and [m["name"] for m in kept] == ["qwen3:8b"])
    stop, kept = plan(ms, keep=("deepseek",))
    t("--keep protects by prefix", stop == [])
    print("%d failed" % n)
    return 1 if n else 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["selftest"]:
        sys.exit(selftest())
    keep = tuple(a[i + 1] for i, x in enumerate(a) if x == "--keep" and i + 1 < len(a))
    r = subprocess.run(["ollama", "ps"], capture_output=True, text=True, timeout=30)
    models = parse_ps(r.stdout)
    stop, kept = plan(models, keep)
    print("loaded: %d model(s), %d MB" % (len(models), sum(m["size_mb"] for m in models)))
    for m in kept:
        print("  keep  %-24s %6d MB  %s" % (m["name"], m["size_mb"], m["until"]))
    for m in stop:
        print("  %s %-24s %6d MB  %s" % ("STOP " if "--apply" in a else "would stop", m["name"], m["size_mb"], m["until"]))
        if "--apply" in a:
            subprocess.run(["ollama", "stop", m["name"]], capture_output=True, text=True, timeout=60)
    if stop and "--apply" not in a:
        print("report only; pass --apply to stop the models marked 'would stop'")
