# Hermes dispatcher: optional spawn gate (patch, not applied)

`hermes_spawn_gate.patch` adds `kanban.spawn_gate_command` to the Hermes dispatcher. It is **not applied** to the installed
Hermes and **not sent upstream**; this is the prepared change for you to review.

**What it does.** Once per dispatch tick, before any card is claimed, the dispatcher runs the configured command.
Exit 75 means "no room, try later": nothing is claimed, so the card stays `ready` with no run, no clock and no failure counted
(it shows up in `skipped_resource_gated`). Exit 0, any other exit code, a missing binary, a crash or a 20 s timeout all mean
**go**: an unknown state never stops the board. It runs without a shell.

**Why.** On 2026-12-13 both workers were spawned while the heavy slot was refused, sat in `budget.py` DENY loops and were recorded
`timed_out` at 2 h. `tools/hermes_gate.py check` already exits 75 in exactly those conditions.

**Config** (`~/.hermes/config.yaml`, config only, no env var):

    kanban:
      spawn_gate_command: python C:\Users\viper\AIGEN_SYS\repos\mindpalace\tools\hermes_gate.py check

**Files touched (3):** `hermes_cli/kanban_db.py` (result field, `_spawn_gate_open`, new `spawn_gate_command` parameter, the check),
`hermes_cli/kanban.py` (CLI `dispatch` reads the key and reports `skipped_resource_gated` in `--json`),
`gateway/kanban_watchers.py` (the embedded dispatcher reads the key). The gateway reads config at startup, so it needs a restart.

**Apply:** from the hermes-agent root, `git apply -p2 drafts/hermes_spawn_gate.patch`.

**Checked:** applies strictly to pristine copies of the installed files; the patched copies compile;
`hermes_spawn_gate_helper_test.py <path to patched kanban_db.py>` passes all 6 cases (not configured, blank, exit 0, exit 75 with reason,
other exit code, missing binary). **Not checked:** a live dispatch tick, and the repo's own `scripts/run_tests.sh` suite; no
dispatcher test was added. A real upstream PR would need one.
