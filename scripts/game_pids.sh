#!/usr/bin/env bash
# game_pids.sh: find and stop MindPalace's own Java processes, never other
# Java programs. Source it. A process counts only if its command line runs a
# mindpalace*.jar. If the process list cannot be read, callers get a failure or
# "unknown", never "0", so a deploy stops instead of swapping a live jar.

mindpalace_pids() {
  local out
  out=$(powershell.exe -NoProfile -Command '$ErrorActionPreference="Stop"; Get-CimInstance Win32_Process | Where-Object { $_.Name -match "^javaw?\.exe$" -and $_.CommandLine -match "mindpalace[^\\/ ]*\.jar" } | ForEach-Object { $_.ProcessId }; "listed"') || return 1
  out=$(printf '%s\n' "$out" | tr -d '\r')
  printf '%s\n' "$out" | grep -qx 'listed' || return 1
  printf '%s\n' "$out" | grep -E '^[0-9]+$' || true
}

mindpalace_count() {
  local pids
  pids=$(mindpalace_pids) || { echo unknown; return 0; }
  printf '%s\n' "$pids" | grep -c . || true
}

# Stop each one; prints the PIDs it tried. MSYS_NO_PATHCONV keeps Git Bash from
# rewriting /F into a path.
mindpalace_kill() {
  local pids pid
  pids=$(mindpalace_pids) || { echo "cannot list processes" >&2; return 1; }
  for pid in $pids; do
    MSYS_NO_PATHCONV=1 taskkill /F /PID "$pid" >/dev/null 2>&1 || true
    echo "$pid"
  done
}
