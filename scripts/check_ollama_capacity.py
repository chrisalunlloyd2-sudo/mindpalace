#!/usr/bin/env python3
"""MP-014/#327 ollama-server capacity validator.

The quorum-livelock fix (385ddf5) depends on the LIVE `ollama serve` process
carrying the env block:

    OLLAMA_MAX_LOADED_MODELS=4 OLLAMA_KEEP_ALIVE=-1 OLLAMA_NUM_PARALLEL=2 OLLAMA_FLASH_ATTENTION=1

Nothing else in the repo sets or verifies those — if the server restarts
(machine reboot, Ollama auto-update, someone running `ollama serve` manually
per DEV_SETUP.md) it silently reverts to defaults and the NO_QUORUM livelock
recurs (MAX_LOADED_MODELS=1 LRU-evicts every other voter's model each ballot;
cold loads blow the vote timeout; every cycle reads ok:0 abstain:3 real:0
visible:[]).

This is the check_model_pins.py pattern applied to the server's own resident
capacity: read the serve process env directly (psutil) and fail LOUD when the
capacity is below the voter roster, instead of silently falling back into
cold-load-abort behavior.

Checks:
  1. A serve process is running and answers on its OLLAMA_HOST (default
     http://127.0.0.1:11434).
  2. OLLAMA_MAX_LOADED_MODELS >= voter-roster size parsed from ModelConfig.java
     (FLASH/TIE/EXTRA_VOTER_A/EXTRA_VOTER_B + the base voters the quorum reads).
  3. OLLAMA_KEEP_ALIVE is negative (infinity pin — what the fix prescribed).
  4. OLLAMA_NUM_PARALLEL >= 2 (serialized ballots are the freeze pattern).
  5. Model loads in the last hour, counted from the server log (scripts/ollama_loads.py): above 30/h is the
     disk-thrash signature. WARN only: restarting the serve does not cure it.

SMALL BOX PROFILE (2026-11-07, Architect's game law "max 2 resident models"): on a machine with less than
SMALL_BOX_GB of RAM the block above is not the spec, it is the fault. On the 12 GB HDD worker it pinned four
voters forever, NUM_PARALLEL=2 doubled every runner's KV cache (-c 16384), the box paged to a crawl and Claude
Code's memory reaper killed every job. There the spec is the user environment (HKCU) the Aria-Ollama-Serve task
inherits:

    OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=10m OLLAMA_FLASH_ATTENTION=1
    OLLAMA_KV_CACHE_TYPE=q8_0 OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_NO_CLOUD=1

and DRIFT means going ABOVE it. Ballots reload voters inside the raised vote timeout instead (slower, proven
workable on MAX=3 on 11-04). The game still sends keep_alive -1 per request; the server cap is what holds.

psutil is optional-but-expected on the dev box; without it the env checks are
reported as skipped (exit 2, distinguishable from drift's exit 1) so a cron
job without psutil still gets the API-level liveness check.

Usage:
    python scripts/check_ollama_capacity.py [--repo-dir .]
Exit 0 = capacity OK; 1 = drift found (fix the serve env and restart);
2 = cannot fully verify (psutil missing / serve not running).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ollama_loads  # noqa: E402  (sits next to this script)

MODEL_CONFIG_JAVA = "src/main/java/com/mindpalace/agent/ModelConfig.java"
FIELD_RE = re.compile(r'public static final String (\w+)\s*=\s*"([^"]+)"')

# The quorum's voter roster, in the order WeightedQuorumVote assembles it:
# base voters (flash + tie) plus the two MP-014 extra voters. Keep in sync
# with ModelConfig/AgentManager — this list is deliberately explicit so a
# roster change that forgets this script is visible here at review time.
VOTER_FIELDS = ["FLASH_MODEL", "TIE_MODEL", "EXTRA_VOTER_A", "EXTRA_VOTER_B"]
BASE_VOTER_COUNT = 3  # pre-MP-014 base roster WeightedQuorumVote always reads

DEFAULT_HOST = "http://127.0.0.1:11434"
SMALL_BOX_GB = 16
SMALL_MAX_LOADED = 2


def parse_voter_roster(repo_dir):
    """Voter count = base roster + distinct non-null extras parsed from ModelConfig.java."""
    path = Path(repo_dir) / MODEL_CONFIG_JAVA
    if not path.is_file():
        return None, None, f"{MODEL_CONFIG_JAVA} not found under {repo_dir}"
    values = dict(FIELD_RE.findall(path.read_text(encoding="utf-8")))
    extras = [values.get(f) for f in VOTER_FIELDS[2:]]
    extras = [m for m in extras if m]
    roster = BASE_VOTER_COUNT + len(set(extras))
    return roster, values, None


def api_alive(host):
    """/api/version answers -> True."""
    try:
        with urllib.request.urlopen(host.rstrip("/") + "/api/version", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False


def api_ps(host, timeout=3):
    """Loaded-model names from GET <host>/api/ps; None when the call fails."""
    try:
        with urllib.request.urlopen(host.rstrip("/") + "/api/ps", timeout=timeout) as r:
            if r.status != 200:
                return None
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return None
    names = []
    for m in models:
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("model")
        if name and str(name) not in names:
            names.append(str(name))
    return names


# --- model-load-rate telemetry (#500, NEXT_STEPS 157/158) -------------------
# /api/ps samples are appended to a small jsonl ledger; callers (the weekly
# report, this check) turn that into model-loads/hour and distinct-models-in-
# the-last-hour, alerting above the disk-thrash signature (30 loads/h).
PS_LEDGER = Path(r"C:/Users/viper/AIGEN_SYS/mindpalace_memory/metrics/ollama_ps.jsonl")
THRASH_LOADS_PER_HOUR = 30.0


def ps_ledger_path(ledger=None):
    return Path(ledger or os.environ.get("MP_OLLAMA_PS_LEDGER") or PS_LEDGER)


def record_ps(names, ledger=None, now=None):
    """Append one {ts, models} sample to the ps ledger (best-effort)."""
    rec = {"ts": round(time.time() if now is None else now, 3), "models": list(names)}
    try:
        path = ps_ledger_path(ledger)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")
    except OSError:
        return None
    return rec


def read_ps_ledger(ledger=None, since=None):
    """[{ts, models}] from the ledger; bad lines skipped; optional epoch `since`."""
    try:
        lines = ps_ledger_path(ledger).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        ts, ms = (d.get("ts"), d.get("models")) if isinstance(d, dict) else (None, None)
        if not isinstance(ts, (int, float)) or not isinstance(ms, list):
            continue
        if since is not None and ts < since:
            continue
        rows.append({"ts": float(ts), "models": [str(x) for x in ms]})
    return rows


def distinct_models_since(rows, since):
    """Distinct model names seen in samples with ts >= since."""
    return {name for r in rows if r["ts"] >= since for name in r["models"]}


def distinct_models_last_hour(rows, now=None):
    """Distinct model names seen in the hour ending at `now` (NEXT_STEPS 158)."""
    return distinct_models_since(rows, (time.time() if now is None else now) - 3600)


def load_events(rows, since=None):
    """Model-load events: each name that appears in a sample and was not loaded
    in the previous sample (the first sample's names each count as a load)."""
    events, prev = 0, set()
    for r in sorted(rows, key=lambda x: x["ts"]):
        cur = set(r["models"])
        if since is None or r["ts"] >= since:
            events += len(cur - prev)
        prev = cur
    return events


def loads_per_hour(rows, hours=1.0, now=None):
    """Average model loads per hour over the trailing `hours` window."""
    end = time.time() if now is None else now
    return load_events(rows, since=end - hours * 3600) / max(float(hours), 1e-9)


def check_log_loads(log, now):
    """(summary line, problems) for model loads in the last hour, counted from the server log (#500 follow-up).

    The /api/ps ledger above takes one sample every ~5 minutes. Models swap every few seconds, so on 2026-12-28 it
    counted 44 loads in hours where the server log shows 774: it sees about 6%, and its 30/h alert cannot fire."""
    stale = ollama_loads.age_problem(log, now)
    if stale:
        return f"model loads (server log): not measured ({stale})", [("WARN", f"model-load rate unknown: {stale}")]
    loads, distinct = ollama_loads.last_hour(log, now)
    problems = []
    if loads > ollama_loads.ALERT_PER_HOUR:
        problems.append(("WARN", f"{loads} model loads in the last hour > {ollama_loads.ALERT_PER_HOUR}/h: "
                         "disk thrash signature"))
    return (f"model loads (server log): {loads} in the last hour (alert above {ollama_loads.ALERT_PER_HOUR}/h), "
            f"{distinct} distinct models"), problems


def serve_processes():
    """[(pid, env)] for every ollama serve process we can read env from."""
    try:
        import psutil
    except ImportError:
        return None
    procs = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if (p.info["name"] or "").lower() != "ollama.exe" and (p.info["name"] or "").lower() != "ollama":
                continue
            cmd = " ".join(p.cmdline())
            if "serve" not in cmd:
                continue
            procs.append((p.pid, p.environ()))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return procs


def _host_matches(env, host):
    """True if this serve process is the one bound to the host we're checking.

    OLLAMA_HOST env is scheme-less ('127.0.0.1:11434'); --host may carry a
    scheme. Compare on host:port; an unset OLLAMA_HOST means the default
    (127.0.0.1:11434). Other serves on other ports are a different box-level
    service (e.g. an MPBox mirror) — not the game's server, not our drift.
    """
    bound = str(env.get("OLLAMA_HOST", "127.0.0.1:11434")).strip() or "127.0.0.1:11434"
    target = host.replace("http://", "").replace("https://", "").rstrip("/")
    return bound == target or bound.endswith(":" + target.split(":")[-1]) and target.split(":")[0] in bound


def total_ram_gb():
    """Physical RAM in GB, or None without psutil."""
    try:
        import psutil
    except ImportError:
        return None
    return psutil.virtual_memory().total / 2**30


def check_env_small(env):
    """Problem list on a small box: over the cap is DRIFT (it thrashes the machine), under it only a WARN."""
    problems = []
    def geti(key):
        try:
            return int(str(env.get(key, "")).strip())
        except ValueError:
            return None
    cap = geti("OLLAMA_MAX_LOADED_MODELS")
    if cap is None or cap > SMALL_MAX_LOADED:
        problems.append(("DRIFT", f"OLLAMA_MAX_LOADED_MODELS={cap if cap is not None else 'unset (default 3 on CPU)'}"
                         f" on a small box: over the cap of {SMALL_MAX_LOADED} resident models"))
    elif cap < SMALL_MAX_LOADED:
        problems.append(("WARN", f"OLLAMA_MAX_LOADED_MODELS={cap} < {SMALL_MAX_LOADED}: every ballot reloads"))
    if str(env.get("OLLAMA_KEEP_ALIVE", "")).strip().startswith("-"):
        problems.append(("DRIFT", "OLLAMA_KEEP_ALIVE is negative on a small box: idle models never give their RAM back"))
    par = geti("OLLAMA_NUM_PARALLEL")
    if par is None or par > 1:
        problems.append(("DRIFT", f"OLLAMA_NUM_PARALLEL={par if par is not None else 'unset (auto)'} on a small box: "
                         "each parallel slot multiplies the runner's KV cache"))
    return problems


def check_env(env, roster):
    """Problem list for one serve process env. Empty list = clean.

    Tiers, calibrated on live evidence (2026-11-05):
      DRIFT (the proven freeze): MAX_LOADED_MODELS<=1 — every voter but one
        is LRU-evicted per ballot, cold loads blow the vote timeout, the
        NO_QUORUM livelock (#158/385ddf5) recurs. Same tier for KEEP_ALIVE
        unpinned (voters unload between ballots -> cold-load abstains) —
        that exact pattern was live on the 11436 mirror serve.
      WARN (under-capacity but proven workable): MAX < roster — mid-ballot
        LRU eviction; ballots still complete via reload inside the raised
        timeout (the 11-04 15:58 telemetry shows a healthy 5-voter
        APPROVE cycle on MAX=3), so warn loudly instead of failing the gate.
      WARN: NUM_PARALLEL<2 — serialized ballots stretch cycle wall-clock.
    """
    problems = []
    def geti(key):
        try:
            return int(str(env.get(key, "")).strip())
        except ValueError:
            return None
    cap = geti("OLLAMA_MAX_LOADED_MODELS")
    if cap is None:
        problems.append(("DRIFT", "OLLAMA_MAX_LOADED_MODELS not set (default 1) — "
                          f"below the {roster}-voter roster; the NO_QUORUM livelock WILL recur"))
    elif cap <= 1:
        problems.append(("DRIFT", f"OLLAMA_MAX_LOADED_MODELS={cap} — the #158 freeze "
                          "pattern (LRU evicts every other voter each ballot)"))
    elif cap < 4:
        problems.append(("WARN", f"OLLAMA_MAX_LOADED_MODELS={cap} < 4 (below the 385ddf5 "
                        f"prescribed block; voter roster is {roster} — mid-ballot LRU eviction, "
                        "ballots survive via reload inside the raised timeout, proven workable "
                        "11-04 on MAX=3 but below spec)"))
    elif cap < roster:
        # The 385ddf5 spec itself: 4 residents, 5 voters, reload pads the 5th
        # (12GB-box RAM budget) — spec-conformant, report informationally only.
        print(f"  note: MAX_LOADED_MODELS={cap} < roster {roster} — spec-conformant "
              "(385ddf5 accepts reload-padded ballots above MAX=4)")
    keep = str(env.get("OLLAMA_KEEP_ALIVE", "")).strip()
    # Keep-alive is judged against the game's 5-minute autonomous cycle: any
    # value >= 6 min (or -1/infinity) keeps voters resident ACROSS cycles.
    # The sanctioned small profile on the 12GB HDD box is 10m — warm by this
    # rule, and intentional (bigger profiles thrash the box). Only unset/0/short
    # keep-alives guarantee unloads between ballots (the cold-load abstain path).
    if keep.startswith("-"):
        pass
    else:
        mins = None
        m = re.fullmatch(r"(\d+)\s*(s|m|h)?", keep or "")
        if m:
            n, unit = int(m.group(1)), (m.group(2) or "s")
            mins = n / 60.0 if unit == "s" else (n if unit == "m" else n * 60)
        if mins is None or mins < 6:
            problems.append(("WARN", f"OLLAMA_KEEP_ALIVE={keep or 'unset'} < 6 min — voters unload "
                            "between the 5-min cycles (cold-load abstains); 10m+ or -1 is warm"))
    par = geti("OLLAMA_NUM_PARALLEL")
    if par is not None and par < 2:
        problems.append(("WARN", f"OLLAMA_NUM_PARALLEL={par} < 2 — serialized ballots on a "
                        "CPU-only box stretch cycle wall-clock toward the timeout"))
    return problems


def main():
    """Main (function)."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-dir", default=".")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--record-ps", action="store_true",
                    help="append the /api/ps sample to the model-load ledger (#500)")
    args = ap.parse_args()

    roster, values, err = parse_voter_roster(args.repo_dir)
    if err:
        print(f"CONFIG ERROR: {err}")
        return 2
    print(f"voter roster parsed from ModelConfig.java: {roster} "
          f"(base {BASE_VOTER_COUNT} + extras "
          f"{[values.get(f) for f in VOTER_FIELDS[2:] if values.get(f)]})")

    if not api_alive(args.host):
        print(f"DRIFT: no ollama server answering at {args.host} — "
              "serve is down or listening elsewhere")
        return 1
    print(f"api alive at {args.host}")
    ps = api_ps(args.host)
    if ps is not None:
        print("api/ps loaded now: %d (%s)" % (len(ps), ", ".join(ps) or "none"))
        if args.record_ps:
            record_ps(ps)

    procs = serve_processes()
    if procs is None:
        print("SKIP: psutil not installed — cannot read serve process env; "
              "install psutil for the full capacity check")
        return 2
    if not procs:
        print("DRIFT: API answers but no readable `ollama serve` process env found "
              "(tray-app service model) — verify the serve env manually per DEV_SETUP.md")
        return 1

    ram = total_ram_gb()
    small = ram is not None and ram < SMALL_BOX_GB
    if small:
        print(f"small box: {ram:.1f} GB RAM < {SMALL_BOX_GB} GB, checking against the small-box profile")
    drift = False
    warn = False
    checked = 0
    for pid, env in procs:
        if not _host_matches(env, args.host):
            continue
        checked += 1
        problems = check_env_small(env) if small else check_env(env, roster)
        host = env.get("OLLAMA_HOST", DEFAULT_HOST)
        if problems:
            print(f"problems in serve pid {pid} (OLLAMA_HOST={host}):")
            for tier, msg in problems:
                if tier == "DRIFT":
                    drift = True
                    print(f"  DRIFT - {msg}")
                else:
                    warn = True
                    print(f"  WARN  - {msg}")
        else:
            print(f"OK serve pid {pid} (OLLAMA_HOST={host}): capacity "
                  f"MAX_LOADED_MODELS={env.get('OLLAMA_MAX_LOADED_MODELS')} "
                  f"KEEP_ALIVE={env.get('OLLAMA_KEEP_ALIVE')} "
                  f"NUM_PARALLEL={env.get('OLLAMA_NUM_PARALLEL')} >= roster {roster}")
    if ps is not None:
        rows = read_ps_ledger()
        cap = SMALL_MAX_LOADED if small else roster
        dist = distinct_models_last_hour(rows)
        if len(dist) > cap:
            warn = True
            print("  WARN  - DISTINCT_MODELS_PER_HOUR %d > cap %d: %s"
                  % (len(dist), cap, ", ".join(sorted(dist))))
        else:
            print(f"distinct models last hour: {len(dist)} <= cap {cap}")
    load_warn = False
    line, load_problems = check_log_loads(ollama_loads.read(ollama_loads.find_log()), datetime.now())
    print(line)
    for tier, msg in load_problems:
        load_warn = True
        print(f"  {tier:<5} - {msg}")
    if not checked:
        print(f"DRIFT: no serve process bound to {args.host} found (API answered, "
              "so the owner may be a service we can't read env from) — verify the "
              "serve env manually per DEV_SETUP.md")
        return 1
    if drift and small:
        print("Fix: set the small-box profile in the user environment (see the docstring), then stop the serve and "
              "run the Aria-Ollama-Serve task. Never start `ollama serve` by hand with an env block on this box.")
        return 1
    if drift:
        print("Fix: restart the serve with the DEV_SETUP.md env block "
              "(OLLAMA_MAX_LOADED_MODELS=4 OLLAMA_KEEP_ALIVE=-1 "
              "OLLAMA_NUM_PARALLEL=2 OLLAMA_FLASH_ATTENTION=1 ollama serve)")
        return 1
    if warn or load_warn:
        if warn:
            print("CAPACITY WARNING — no freeze-pattern drift, but the serve is below "
                  "the 385ddf5 spec; expect slower (reload-padded) ballots.")
        if load_warn:
            print("LOAD WARNING — the serve env is right, but see the load line above. Restarting the serve will not help; "
                  "fewer models have to take turns.")
        return 0
    print("CAPACITY OK — no drift found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
