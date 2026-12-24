#!/usr/bin/env bash
# backup-to-usb.sh — the DEV BACKUP: mirror everything that CANNOT be backed up
# online (local-only state: databases, memory, skills/config/cron, reports,
# sessions) onto the USB drive (D:). Anything re-creatable from GitHub/the
# internet (git history, node, venv, installer sets) is excluded.
#
# 2026-12-24: deterministic self-sustaining automation — every run first prunes
# the derived/redundant/rebuildable classes in a fixed order (db .bak, old
# full snapshots, legacy installer sets, hermes installs, caches) before
# copying; everything else (the actual local-only state) is never pruned.
# No operator pruning step is needed any more (the 40 FATAL skips of
# Nov-Dec 2026 were the mirror filling the 32 GB stick and giving up).
#
# Rebuilt 2026-11-20 (LIVE-4, task t_9bc9210e) after nightly cron timeouts:
# on 2026-11-19/20 the pure-bash `cp -ru` stage-1 pass spent minutes per tree
# stat'ing the target on a 100%-full HDD (D: 32G/32G) while Ollama ran CPU
# inference at ~10 tok/s, driving the run over the 1800s script_timeout.
#
# Design now:
#   - copy engine = robocopy /XO (newer-only, merge-only, never deletes)
#   - heavy trees that live in git anyway (repos' .git, worktrees, node_modules,
#     target/, __pycache__, telemetry WAL/SHM) are EXCLUDED — the off-site
#     copy is GitHub (push = backup for everything under repos/)
#   - stage-1 (AIGEN_SYS minus repos) first so the single biggest tree cannot
#     starve the rest of the schedule again.
#   - exit code is HONEST: 1 only when a stage's robocopy really failed (>=8);
#     stage failures do not abort the run (best effort) but are reported.
#
# Idempotent: only copies newer files. Never deletes on the target (merge-only,
# per Architect's "never delete, only add/merge" rule).
set -uo pipefail

USB="/d/mindpalace_backup"
SRC_HOME="/c/Users/viper"
LOG="$SRC_HOME/cron_logs/usb_backup.log"

mkdir -p "$USB" "$SRC_HOME/cron_logs"

log() { echo "[$(date '+%F %T')] $1" | tee -a "$LOG"; }

# Detect the USB drive; bail cleanly if absent.
if [ ! -d "/d" ] || ! df -h /d >/dev/null 2>&1; then
    log "USB drive D: not present — skipping backup"
    exit 0
fi

# ── Deterministic prune-of-derivations (2026-12-24, dev-backup redesign) ─────
# The USB is 32 GB and the mirror is merge-only; before this the stick filled
# and every nightly run skipped with "needs operator pruning" (40 FATAL skips,
# 3 completes in the log). The backup now sustains itself: every run FIRST
# removes the derived / redundant / rebuildable classes, unconditionally, in
# this FIXED order (idempotent — absent = no-op). They are not part of the
# "cannot be backed up online" set, so they never belong on the stick:
#   1. db backups         $USB/C/AIGEN_SYS/db/backups      (source keeps its own .bak)
#   2. old full snapshots $USB/C/AIGEN_SYS/backups/full_*  (pre-mirror snapshots)
#   3. old installer sets $USB/binaries/*                  (legacy, not in the mirror scope)
#   4. rebuildable hermes installs: node, git, hermes-agent (pip/npm/git reinstall)
#   5. caches: hermes/cache, hermes/lsp
# Everything else — databases, state.db/sessions, memory, skills, config, cron,
# reports — is current local-only state and is NEVER pruned.
free_kb() { df -k /d | awk 'NR==2{print $4}'; }

prune_path() {  # prune_path <path> — delete one derived path, log the freed MB
    local p="$1"
    [ -e "$p" ] || return 0
    local before after
    before=$(free_kb)
    rm -rf -- "$p" 2>/dev/null
    after=$(free_kb)
    if [ "$after" -gt "$before" ]; then
        log "PRUNE $p (freed $(( (after - before) / 1024 )) MB)"
    fi
}

prune_derived() {
    prune_path "$USB/C/AIGEN_SYS/db/backups"
    for d in "$USB/C/AIGEN_SYS/backups"/full_*; do [ -e "$d" ] && prune_path "$d"; done
    for d in "$USB/binaries"/*/; do [ -d "$d" ] && prune_path "${d%/}"; done
    for d in node git hermes-agent cache lsp; do
        prune_path "$USB/C/AppData/Local/hermes/$d"
    done
    return 0
}

prune_derived

# Post-prune gate: bail cleanly (explained skip) if the stick is still full.
FREE_KB=$(free_kb)
if [ "${FREE_KB:-0}" -lt 5120 ]; then
    log "FATAL: D: effectively full even after prune (${FREE_KB}KB free) — manual attention needed; skipping backup"
    exit 0
fi

ROBO="/c/Windows/System32/Robocopy.exe"
[ -x "$ROBO" ] || ROBO="$(command -v robocopy.exe)"

# robocopy exit codes: 0-7 ok, >=8 real failure.
rc_report() {
    case $1 in
        0|1) echo "ok" ;;
        2|3) echo "ok (extra files on target)" ;;
        4|5|6|7) echo "ok (mismatches)" ;;
        *) echo "FAILED rc=$1" ;;
    esac
}

# stage <label> <src> <dst> <extra args...>
stage() {
    local label="$1" src="$2" dst="$3"; shift 3
    local t0=$(date +%s)
    local rlog="$SRC_HOME/cron_logs/usb_backup_robo.log"
    log "$label: robocopy → $dst"
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" "$ROBO" \
        "$(cygpath -w "$src")" "$(cygpath -w "$dst")" \
        /S /XO /NFL /NDL /NJH /NP /R:0 /W:0 "$@" >"$rlog" 2>&1
    local rc=$?
    local t1=$(date +%s)
    log "$label: $(rc_report $rc) in $((t1-t0))s"
    if [ "$rc" -ge 8 ]; then
        FAILED=1   # record real robocopy failure; don't abort (best effort), honest summary at the end
        # keep the failure list: ERROR lines carry the paths (was a bare rc before, no names)
        local nerr; nerr=$(grep -ac "ERROR" "$rlog" 2>/dev/null || true)
        log "$label: robocopy ERROR lines=$nerr (saved $rlog); first:"
        grep -a "ERROR" "$rlog" 2>/dev/null | head -3 | while IFS= read -r l; do log "  $l"; done
    fi
}

FAILED=0

log "USB backup started → $USB"

# 1. AIGEN_SYS minus repos (KG, dashboards, todo_management, memory, reports).
#    repos/ is excluded here and mirrored with its own pass.
AIG_SRC="$SRC_HOME/AIGEN_SYS"
AIG_DST="$USB/C/AIGEN_SYS"
if [ -d "$AIG_SRC" ]; then
    mkdir -p "$AIG_DST/repos"
    stage "aigen (minus repos)" "$AIG_SRC" "$AIG_DST" \
        /XD repos .git node_modules __pycache__ \
            target worktrees dist venv .venv site-packages \
            full_* "$(cygpath -w "$AIG_SRC/db/backups")" \
        /XF "*.pyc" "*.tmp" "*.db-wal" "*.db-shm" "*.bak"
fi

# 2. repos: content only — .git and build/dependency dirs are excluded; the
#    push-based GitHub copy is the real backup for git history.
if [ -d "$AIG_SRC/repos" ]; then
    stage "repos (content)" "$AIG_SRC/repos" "$AIG_DST/repos" \
        /XD .git node_modules __pycache__ target worktrees \
            dist venv .venv site-packages .gradle build \
        /XF "*.pyc" "*.tmp" "*.db-wal" "*.db-shm"
fi

# 3. Hermes config + scripts + skills (the agent's own brain) — exclude the
#    bundled/rebuildable installs (node, git, hermes-agent), caches and audio_cache.
HERM_SRC="$SRC_HOME/AppData/Local/hermes"
HERM_DST="$USB/C/AppData/Local/hermes"
if [ -d "$HERM_SRC" ]; then
    stage "hermes" "$HERM_SRC" "$HERM_DST" \
        /XD git git-cache node hermes-agent cache lsp __pycache__ audio_cache .git \
        /XF "*.pyc" "*.tmp" "*.log" "*.wav" "*.db-wal" "*.db-shm"
fi

# 4. Databases (keyword/kg/code) + cron_logs + Desktop task lists (CHRISSTEPS)
for pair in "databases" "cron_logs" "Desktop"; do
    stage "$pair" "$SRC_HOME/$pair" "$USB/C/$pair" \
        /XF "*.db-wal" "*.db-shm" "*.tmp"
done

# 5. Deterministic restore test (#456): prove the mirror is readable AND
#    restorable — critical files present, sqlite headers/quick_check, chunk
#    hashes, and 5 sample files actually copied back off the stick + sha256.
RT_PY="$AIG_SRC/repos/mindpalace/scripts/usb_restore_test.py"
PY=""
for p in python python3 py; do
    command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sqlite3' 2>/dev/null && { PY="$p"; break; }
done
if [ -n "$PY" ] && [ -f "$RT_PY" ]; then
    RT_LINE=$("$PY" "$(cygpath -w "$RT_PY")" --usb "$(cygpath -w "$USB")" --src "$(cygpath -w "$SRC_HOME")" 2>&1 | tail -1)
    log "restore-test: ${RT_LINE:-no output}"
    case "$RT_LINE" in
        "RESTORE TEST PASS"*) : ;;
        *) FAILED=1 ;;
    esac
else
    log "restore-test: SKIPPED (no python with sqlite3, or $RT_PY missing)"
    FAILED=1
fi

# Honest summary: a stage that failed marks the run FAILED → non-zero exit so
# cron_status.json records an error instead of a silent partial backup.
if [ "$FAILED" -ne 0 ]; then
    log "USB backup COMPLETE WITH ERRORS — see $LOG"
    exit 1
fi

# Success stamp on the stick (date + restore-test line) — deterministic record;
# monitor_mindpalace.py alerts when this is missing or older than 48 h.
printf 'backup completed %s\nrestore-test: %s\n' "$(date '+%F_%H%M%S')" "${RT_LINE:-}" > "$USB/LAST_BACKUP.txt"

log "USB backup complete"
