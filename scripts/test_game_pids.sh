#!/usr/bin/env bash
# Tests for game_pids.sh. powershell.exe and taskkill are faked: nothing real is stopped.
. "$(dirname "${BASH_SOURCE[0]}")/game_pids.sh"
FAIL=0; KILLS=$(mktemp)
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1: got [$2] want [$3]"; FAIL=1; fi; }
taskkill() { echo "$*" >> "$KILLS"; }
powershell.exe() { printf '111\r\n222\r\nlisted\r\n'; }
check "count two" "$(mindpalace_count)" 2
check "kill reports pids" "$(mindpalace_kill | tr '\n' ' ')" "111 222 "
check "kill flags intact" "$(head -1 "$KILLS")" "/F /PID 111"
powershell.exe() { printf 'listed\r\n'; }
check "count none" "$(mindpalace_count)" 0
: > "$KILLS"
powershell.exe() { return 1; }
check "list failure is unknown" "$(mindpalace_count)" unknown
mindpalace_kill >/dev/null 2>&1; check "list failure fails kill" "$?" 1
powershell.exe() { printf '333\r\n'; }
check "truncated list is unknown" "$(mindpalace_count)" unknown
check "nothing killed on failure" "$(wc -c < "$KILLS" | tr -d ' ')" 0
rm -f "$KILLS"; exit $FAIL
