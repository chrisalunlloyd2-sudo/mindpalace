# ~/Viper canonical-root merge: PLAN ONLY (Windows node)

Chris, 2026-12-20, superseding tell: the canonical root is the literal `~/Viper` on every node. On this
machine that is `C:\Users\viper\Viper`, which does not exist yet. Existing roots merge into it **once**.
This file is the plan. **No moves happen until this plan exists and the dream cycle is live.** The dream
cycle went live 2026-12-20 15:17 (pid 13876, jar with `agent/dream/*`).

## 1. Inventory of hard-coded references (2026-12-20)

Counts marked ≥ come from searches that hit a time limit, so they are lower bounds. Re-count at step 2.

| Where | What | Count |
|---|---|---|
| `%LOCALAPPDATA%\hermes\cron\jobs.json` | cron job commands/cwds naming `AIGEN_SYS` | 26 refs in 16 of 39 jobs |
| `%LOCALAPPDATA%\hermes\scripts\*` | Hermes helper scripts | 30 files |
| `%LOCALAPPDATA%\hermes` (skills, kanban workspaces, tmp) | snapshots/notes, mostly stale card workspaces | ≥ 298 refs / 11 files |
| `~/.aria/engine/*.py` | engine bots (`game_selfheal`, `watchdog`, `lane_keeper`, `tape_bridge`, `swarm_guard`, …) | ≥ 34 refs / 20 files |
| MindPalace `src/` (main) | Java defaults (`AgentManager`, `RepoMapper`, `QuorumTaskSpawner`, …) | 12 files |
| MindPalace scripts/docs | `backup-to-usb.sh`, `build-installer.sh`, `evolve-ctl.sh`, `voting_diversity_report.py`, docs | ≥ 70 refs / 20 files |
| Windows Scheduled Tasks | actions touching AIGEN/.aria/mindpalace: Aegis_Every3Hours, Aria-DamageScan, Aria-GameSelfHeal, Aria-MatchWhenIdle, Aria-Ollama-Serve, Aria-PrGateBot, Aria-Watchdog, Aria-Watchdog-Guard, SophiaBots, Unify-NodePoller, Unify-Ollama-Orchestrator, Unify-Sophia | 12 tasks |
| User env vars | none name AIGEN today | 0 |
| Git worktrees | absolute `gitdir:` paths under `repos/*/.worktrees/` | re-count at step 2 |

Other roots that merge in: `C:\Users\viper\AIGEN_SYS` (the big one, 21.5 GB in the last backup mirror),
`C:\Users\viper\.aria`, and the stale Sept copy `C:\Users\viper\mindpalace` (per memory: don't work there).

**Existing lever:** several readers already resolve the root as `aigen.home` property, then `AIGEN_HOME`
env, then `user.home/AIGEN_SYS`. These are QuorumTaskSpawner, DreamRunner, card_hygiene and the AgentManager
paths at lines ~2055/2085. The plan widens that lever before anything moves.

## 2. Order of moves (each step is its own change, verified before the next)

Preconditions for every step: quiet hour (not 01:30–03:30, the dream window); a fresh, verified backup in
`C:\mindpalace_backup` (`LAST_BACKUP.txt` newer than 24 h); game stopped politely
(`tools/request_restart.py`, then a clean close); Hermes gateway stopped; the 12 scheduled tasks above disabled
(`Disable-ScheduledTask`), and their names recorded so they can be re-enabled.

| Step | Action | Verify | Rollback |
|---|---|---|---|
| 0 | Re-run the inventory with no time limit and write the exact file list into this doc. | Counts no longer marked ≥ | n/a (read-only) |
| 1 | Create `C:\Users\viper\Viper` (empty). | Exists, empty | `rmdir` |
| 2 | **Code pass, no moves:** every hard-coded reader honors `AIGEN_HOME` (Java defaults, `.aria/engine`, Hermes scripts; cron jobs pass it). One commit per repo, on a branch, person-merged. | Selftest 0 failed; engine `selftest`s; grep shows no bare literal left in a code path | `git revert` the commits |
| 3 | **The one move:** rename `C:\Users\viper\AIGEN_SYS` → `C:\Users\viper\Viper\AIGEN_SYS` (same volume, so it's an atomic rename), then create the junction `mklink /J C:\Users\viper\AIGEN_SYS C:\Users\viper\Viper\AIGEN_SYS`, so every unconverted reference keeps working. | `dir` through the junction; `git -C` status on 3 repos | Remove the junction, rename back |
| 4 | `git worktree repair` in every repo that has `.worktrees/` (absolute paths changed). | `git worktree list` clean in each | Re-run repair after rolling back step 3 |
| 5 | Set user env `AIGEN_HOME=C:\Users\viper\Viper\AIGEN_SYS`; restart the Hermes gateway; re-enable the scheduled tasks; launch the game via `game_selfheal.py` (sources `game_flags.sh`). | One game; `hermes kanban --board mindpalace list` works; each task's next run succeeds; selftest 100/0 | Unset `AIGEN_HOME` (the junction still resolves the old path) |
| 6 | Same pattern for `~/.aria` → `~/Viper/.aria` + junction; then the stale `~/mindpalace` → `~/Viper/attic/mindpalace-sept` (no junction; nothing should read it, and we confirm that first). | Engine bots run; nothing logs a missing path for 48 h | Junction/rename back |
| 7 | **Retire the junctions** only after a full no-time-limit grep finds 0 literal `AIGEN_SYS`/`.aria` paths in code paths, plus 7 days with no breakage. | grep = 0 | Recreate the junction |

## 3. Out of scope here

Other nodes (phone/Termux, other hosts) get the same pattern from their own sessions. This plan covers only
the Windows desktop. Deleting anything is never part of this plan: old locations become junctions or move
into `~/Viper/attic`.
