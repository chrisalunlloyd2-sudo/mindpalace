# MindPalace — map for hermes

Read this before exploring. It exists so a session can start editing in
minutes instead of re-deriving the codebase via dozens of read_file calls —
every one of those costs turns and quota. If something here turns out wrong,
fix this file in the same commit as your actual work.

**What this is**: a first-person 3D game (Java 17, LWJGL/OpenGL 3.3) where
hallways = your GitHub repos, rooms = each repo, books = files, doors open
on Enter. A local-Ollama-backed AgentManager (SIMS1337-derived: ModelRouter,
LoRA, FOW-gated quorum voting) runs an autonomous NPC loop that reads/edits/
creates/deletes real files in the repos and votes on proposals. It's a live
system — the world is running right now, most hours of most days.

## Hard rules
1. **Verify before you build.** `BLACKBOARD.md`, `CROSS_CORRELATED_ROADMAP.md`,
   `UNFINISHED_BUSINESS.md` lag shipped code by a week or more — grep the
   actual source before trusting a doc's "still open" claim. Several things
   nearly got re-built that were already done.
2. **Never delete, only merge.** Additive changes; don't rip out working
   paths to make room for a new one.
3. **Commit early and often, not only at the end.** A long session that only
   verifies/commits on its last turn risks running out of budget with
   nothing landed (happened twice on TASK_0002). Get something real
   committed as soon as it passes `--selftest`, then keep going.
4. **One task at a time.** Only one `TASK_####_*.md`/`.json` pair lives in
   `AIGEN_SYS/todo_management/todo_files/mindpalace/` at once — see that
   folder's `BACKLOG.md` for the queue and its own operating rules.
5. **Perf budget**: target hardware is Intel HD 510 / GeForce 945M-class,
   OpenGL 3.3. Cheap adds only — material/color/text changes over new
   geometry or particle systems, unless a task says otherwise.
6. **ONE game open at a time — the user's emphatic rule.** Before launching
   the game (or any java/javaw), sweep every existing java process first
   (`tasklist | grep -iE java`); kill strays with single-slash taskkill
   (`taskkill /F /PID <pid>` — never `//F`). Never assume a cron script
   guards this for you: 2026-09-30 two mindpalace-live.jar instances ran
   side-by-side for hours because a launch skipped the sweep. After any
   launch you perform, verify `tasklist` shows exactly ONE java process
   before finishing the turn.
7. **Batch doc-drift TASK cards.** A one-line "AGENTS.md is missing class X"
   fix costs the same full cascade (build + selftest + E2E tour + push) as
   a real feature — that's the single biggest avoidable throughput loss
   once `hermes-queue` has more than one doc-only issue queued. When a TASK
   card is a doc-drift fix, check `BACKLOG.md` for other open doc-drift
   issues before starting the cascade and fold every one you can verify
   against source into the same commit (see 2026-10-17: 16 separate
   `AGENTS.md`/`ARCHITECTURE.md` module-map issues closed in one pass).
   Never bundle a doc fix into the same commit as a code/behavior change —
   batch doc-with-doc only, so a revert never has to untangle the two.
8. **Restarts are requested, never forced.** Do not kill or swap the live game
   to deploy a build. Run `python tools/request_restart.py --seconds 30 --reason "..."`:
   the player sees a countdown and can press Esc to cancel (exit code 2 = cancelled,
   do not ask again for 10 minutes; 3 = game not responding). Batch changes so one
   restart covers many cards. Only a game that is not running may be launched directly.
9. **Autonomous writes never land on the default branch.** All agent tool-loop
   writes (create/edit/delete via `executeTool`) open an `agent/yyyyMMdd`
   branch first and write NOTHING if it cannot be opened (fail-closed); a
   person merges (#287/#321, commit `9a1b04c`). The deny-by-default
   read/write gate is `AgentWriteRules` (tracked by selftest
   "agent write rules" + "agent write branch gate"). GitHub auth uses
   `MIND_PALACE_AGENT_TOKEN` only — the Credential-Manager PAT path was
   removed (#333, `9a1b04c`); with no token the game runs unauthenticated.
10. **No unapproved outbound contact with third parties.** Agents must never
   send cold outreach, sign as the Architect ("Chris's business AI partner"),
   or use personal/researched details to contact strangers. The only send path
   (`tools/outbound_gate.py`) requires, per draft, BOTH clean content AND a
   human approval record keyed by the draft's sha256 in
   `config/outreach_approvals.json` — no record = held (`no_human_approval`).
   Print digests with `python tools/outbound_gate.py <drafts.md>
   --print-digests`; tests: `scripts/test_outbound_gate.py`. (2026-10-26
   incident: three cold-outreach drafts signed "Alice, Chris's business AI
   partner" were sent to strangers under the Architect's address — #316.)
   **GitHub public channel (2026-11-22, #418):** the same gate covers
   agent-authored GitHub issue/comment bodies — network-recon solicitation
   (Tailscale hostnames, SSH users, internal IPs, mesh node ids, "config
   values for <agent>") is a `network_recon` blocker, and a deterministic
   bump-rate journal (`config/bump_journal.json`, env
   `MINDPALACE_BUMP_JOURNAL`) blocks the 4th+ repeat of the same
   channel+target+ask sha256 (`repeat-post-over-limit`) — the #397
   signature (7 auto-bumps over 4 days). Fail-closed like the email lane.
11. **Throttle issue filing to the queue's drain rate.** Filing faster than
   Hermes closes only deepens the backlog (the rule-7 throughput trap).
   Before filing any `hermes-queue` issue, count the open ones
   (`gh issue list --label hermes-queue --state open --json number --jq length`).
   At 25 or more open, or when closes in the last 7 days are under 25% of
   opens, file nothing new except a regression or a governance incident;
   comment on the oldest stale item instead. Below that, file at most 3 per
   run. Report the counts in every run summary, even when 0 were filed.

## Decision policy (Architect directive 2026-12-09, #473)
Small decisions don't wait for the Architect.
1. **Hermes picks and proceeds** on naming, placement, colours, which prop,
   which default, which library among equals. Write the pick in one line in
   the commit or issue and keep moving. No `needs-architect-review` for these.
2. **Still escalate** (label `needs-architect-review`) only for:
   trust-boundary/security changes (private repo access, outbound contact,
   credentials, public ports), deleting working paths, anything touching the
   live-game restart rule (8), and spend/quota commitments.
3. **A pick is never blocked for being "arbitrary."** Reversible choices are
   made and noted; irreversible ones escalate.

## Build & verify
```
mvn clean compile              # compile check
java -jar "$(ls target/mindpalace-*.jar | grep -vE 'original-|-shaded' | head -1)" --selftest   # must report "0 failed"
bash e2e.sh                    # full build+selftest+waypoint-tour+screenshot verify
```
`e2e.sh` and the game's own self-test are the real gate — a clean `mvn
package` alone is not proof of anything working.

## Release
`scripts/release_phase.sh` is the H33/H33a release pipeline and supports
three modes:
```
bash scripts/release_phase.sh --dry-run [VER]   # preview version/stamp edits only
bash scripts/release_phase.sh --rehearse VER    # full release gates locally; reverts version edits
bash scripts/release_phase.sh --cut VER         # rehearse + commit/tag/push + GitHub release
```
Use `--dry-run` first to confirm the target version update, `--rehearse` to
prove the full pipeline is green without shipping, then `--cut` to publish.

## Module map (`src/main/java/com/mindpalace/`)
- **engine/** — `GameEngine` (main loop, rendering, input dispatch),
  `Input`, `GameState`, `ToolExecutor` (file read/edit/create/delete for the
  agent loop), `AstGate` (AST-level gate for agent-written code),
  `ExitControl` (polite exit/restart: Esc-x2, restart.request countdown,
  10-min snooze, self-relaunch).
- **entity/** — `Player`, `AgentNPC`, `ScoutNPC` (roaming scout bot).
- **world/** — room/hallway generation: `WorldBuilder`, `RoomPopulator`,
  `RepoMapper`, `Room`, `Hallway`, `Book`, `FogOfWar`, `PortalTheme`
  (teleporter color pairing), `OutsideWorld`, `CorridorLayout`, `RoomLayout`,
  `LegacyRepoClassifier`, `TimeClock`, `TimeMachine`, `PosterFetcher` (wall posters: local cache plus CDN fetch), `RoomPreviewBank`
  (MP-008/#154: baked 256x256 interior previews for the portal sheet — one
  shared FBO, one room re-rendered per frame round-robin). Themed rooms:
  `TuringTape`, `RotorRoom`, `EnigmaPlugboard`, `BanburismusGauge`,
  `NashFountain`, `LabDevice`, `Constellation`, `TodoCrystal`,
  `EinsteinCampus` (#366 — open-air research district in OutsideWorld:
  collider ring, spacetime lattice, Tesla coil and more).
- **ui/** — `HUD` (door prompts), `HudLayout`, `InteractionPromptSystem`
  (unified nearby-interactable prompt, shipped — TASK 0002), `BookViewer`,
  `BookEditor`, `DressingRoom`, `SplashScreen` (#304 intro title +
  press-any-key; off for `--demo`/`--selftest`).
- **render/** — `Renderer`, `Camera`, `Shader`, `Mesh`, `Texture`,
  `FontRenderer`, `BloomEffect`, `Screenshot`, `FrustumCuller`; particles
  (opt-in): `ParticleBatch`, `ParticleEmitter`, `ParticlePool`,
  `ParticleQuadBuffer`, `ParticleQuality`, `ParticleSelfCheck`; perf guard:
  `PerfGuard` (#182/MP-036 — rolling frame-time watchdog, downgrade-only
  HIGH→MEDIUM→LOW→OFF with cooldown, logs tier changes); diagnostics
  (opt-in flags): `GlTrace`, `HitchSampler`.
- **agent/** — `AgentManager` (the autonomous cycle), `OllamaClient`,
  `ModelScheduler`, `ModelConfig`, `ModelLifespan`, `KnowledgeGraph`,
  `LexicalAnalyzer`, `BehaviorTree`, `ContextKit`, `KVTree`, `AgentChat`,
  `IdleDetector`, `BdiBridge`, `AgentWriteRules` (deny-by-default
  read/write gate for the agent tool loop — autonomous writes open an
  `agent/yyyyMMdd` branch and never touch the default branch, #287/#321).
  - **agent/sims/** — SIMS1337 parity: `ModelRouter`, `LoRASwitcher`,
    `AdapterType`, `FOWGate`, `WeightedQuorumVote` (quorum backend — no
    in-game room/UI for it yet), `LanguageRegistry`, `HexCoord`,
    `Complexity`, `ProposalRotator`, `QuorumProposalSource`,
    `QuorumTaskSpawner`, `VoteQualityLedger`, `SimsHardening100`
    (100-case parity gate, runs in selftest as one aggregate check),
    `AdapterRegistry` (#71 — voted LoRA weight-set election),
    `AgentSpawner` (runtime new-player spawn gate, 1/90s cap 3; ticked in `GameEngine`, parity-covered in `SimsHardening100`).
  - **agent/dream/** — nightly local dream cycle on the game's own SLM seats (not Hermes, not cloud): `DreamCycle` (derived-facts-only idea/score rounds, writes `reports/dream/DREAM-<date>.md` + freeform fallback + gem candidates), `DreamRunner` (read-only collectors + hardening probes, fires once per night at dream hour). Scheduled from `AgentManager` (10-min tick, off in selftest); disabled via `MINDPALACE_DREAM=0` / `-Dmindpalace.dream=0`.
  - **agent/sprites/** — `SpriteProposalService`.
  - **agent/team/** — agent teams on the rotating LoRA: `Team`, `Member`,
    `Arena` (teams compete on approved proposals), `Board`, `Scoreboard`,
    `TeamDispatch`, `TeamRunner`, `PlanCheck`, `RepoTools` (TOOLS-seat
    read-only, repo-confined size-capped reads). Off by default
    (`-Dmindpalace.teams=true`, e.g. `GAME_TEAMS=1` via
    `scripts/game_flags.sh`); not yet wired into the main game loop
    (#389/#391/#392).
  - **agent/lane/** — the LoRA lane: `AdapterBank` (adapter→lane assignment),
    `LaneClient` (talks to the local lane process), `LaneLifecycle`,
    `LaneProbe` (health/breaker probe with 24h proof gate #394). Gated by
    the `GAME_LANE` flag in `scripts/game_flags.sh` (#392/#394/#398).
- **github/** — `GitHubClient`, `RepoScanner`, `GistWall`
  (`GistWallConfig` #160 config-driven sources + `GistWallCache` offline
  cache with age label),
  `GitHubIssueStream`, `DedupeSentinel`, `RepoSweepData` (static KG ingest of
  `reports/` sweep JSON — wired in GameEngine §14 repo-sweep),
  `ClaudeLessonData` (claude-code lesson ingest, selftest
  "claude-lesson ingest" green).
- **integration/** — cloud↔local bridges: `GitHubPollBridge` (hermes-queue
  issues → local TASK files), `ContextBroadcaster`, `RedditOAuthClient`,
  `OAuthCallbackServer`, `RedditToQuorumBridge`.
- **blocks/** — the block-assembly architecture (§20 of
  `CROSS_CORRELATED_ROADMAP.md`): `Block`, `BlockRegistry`, `FireBlock`,
  `FireflyBlock`, `FrostBlock`, `WeatherBlock`, `SelfTestProbe`.
- **tailscale/** — tailnet layer (owner login = Architect, no tags needed;
  never Funnel or public ports): `TailscaleCli`, `StatusSnapshot`, `MagicDns`,
  `WhoIsResolver`, `TailnetIdentity`, `TailnetRoles`, `TailnetTransport`.
- **avatar/** — `AvatarDescriptor`, `AvatarLibrary`, `CharacterDNA`,
  `AvatarImporter`.
- **genetics/** — procedural audio GA: `AudioEvolver`, `AudioGenome`,
  `SonicFitness`, `FFT`, `PatchSynth`, `GenomeArchive`, `GeneticTimeline`,
  `DeterministicSeed`, `GenomeControl`.
- **audio/** — `AudioEngine`, `MusicEngine`, `StepSequencer`, `AudioSettings`
  (#32: best-effort volume-knob persistence via the PortalTheme properties
  pattern).
- **economy/** — `DePIN`, `Wallet`, `Blackboard`, `EconomyLedger`, `Escrow`,
  `Treasury`, `EnergyBudget` (daily energy drip for spawns/workers — wired in
  GameEngine; selftest case "energy budget"). Reward categories (`tool_round`,
  `bug_fix`, `glitch_found`, `perf_improvement`, `feature`) live on
  `DePIN.award` — the unwired `economics/AgentRewardMechanism` was removed
  (#97).
- **backup/** — `Telemetry` (event ledger), `MemoryManager`, `BackupManager`.
- **deploy/** — `LiveUpdateManager`, `PatchManager`, `DeployManager`,
  `AnimationSystem`, `UpdateChecker` (#139/H50, step 109: GitHub Releases-API
  update check — tokenless GET `/releases/latest`, semver compare,
  fail-soft).
- **integration/** — external feed adapters: `GitHubPollBridge` (polls
  `hermes-queue`-labeled GitHub issues → local `TASK_####_*.md` task files
  for Hermes), `RedditOAuthClient` + `OAuthCallbackServer` (Reddit OAuth2
  flow), `RedditToQuorumBridge` (top subreddit posts → `community_suggestion`
  quorum proposals), `ContextBroadcaster`. Wired in from `AgentManager`
  (`initGitHub`, `initReddit`).
- **network/** — LAN multiplayer contract: `MultiplayerHub` (JDK
  ServerSocket + hand-rolled RFC6455 WebSocket server, off by default via
  `MultiplayerHub.enabled()`), `MultiplayerClient` (#138).

## Where data lives
- `AIGEN_SYS/mindpalace_memory/telemetry.db` (i.e. `C:\Users\viper\AIGEN_SYS\mindpalace_memory\telemetry.db`,
  NOT inside the repo) — SQLite, table `events(id, ts, category,`
  event, detail)`, categories: agent/quorum/depin/system. Append-only ledger.
- `mindpalace_memory/memory.db`, `mindpalace_memory/evolution/` — GA archive
  (gen-N.json/.wav pairs), grows over time; not yet pruned.
- `chat_logs/chat-YYYY-MM-DD.jsonl` — per-day chat, already working, pushed
  to a private repo by `mindpalace-sync.sh`. Don't "fix" this, it's fine.
- `game_console.log` — live stdout/stderr of the running game.
- `AIGEN_SYS/todo_management/todo_files/mindpalace/monitor_log.jsonl` — a
  15-minute no-agent health snapshot (disk, telemetry counts, process
  alive, Ollama reachable, git sync state, chat-repetition check). Quota-
  free, keeps recording even when hermes can't run.
- `AIGEN_SYS/todo_management/task_watch.log` — append a `DONE [mindpalace]
  <task> — <summary>` line here when you finish a task; that's how status
  checks confirm completion.

## Local Ollama (already installed, don't `ollama pull` to check)
llama3.2:3b, llama3.2:1b, qwen2.5:0.5b, deepseek-r1:1.5b, phi3:mini,
tinyllama:1.1b, phi:latest, gemma2:2b, mistral:7b, codellama:7b,
nomic-embed-text. Game roles: tool=llama3.2:1b, critic=qwen2.5:0.5b,
tie-breaker=deepseek-r1:1.5b. These are pinned declaratively in
`config/model_pins.json` — run `python scripts/check_model_pins.py`
(model pin drift) and `python scripts/check_ollama_capacity.py`
(serve capacity: MAX_LOADED_MODELS/KEEP_ALIVE/NUM_PARALLEL vs the quorum
roster — catches the serve silently reverting to defaults after a reboot,
which resurrects the NO_QUORUM livelock; #327) before a cron job's Ollama
call to fail loud on drift instead of silently skipping (MP-042/#187);
see `docs/MODEL_PINS.md`.

## Throughput tooling (2026-10-17, MP-045/#94)
- `scripts/evidence_checker.py` — gate before marking a TASK card
  `complete`: refuses it without real commit/build/selftest/e2e evidence
  (MP-045). `--spot-check` picks one random completed card to re-verify.
- `GitHubPollBridge` (`src/main/java/com/mindpalace/integration/`) now
  caps itself to one TASK file per poll and refuses to create any while
  one is already in flight, oldest-queued issue first (fix for #94, which
  found an uncapped poll could write ~30+ task files in one cycle).
- Hard rule #7 above: batch doc-drift TASK cards instead of one cascade
  per one-line doc fix — the single biggest avoidable throughput loss
  once more than one doc-only issue is queued.

## Known landmine (fixed, but know about it)
`AIGEN_SYS/scripts/system_maintenance.py`'s `clear_ollama_cache()` used to
allowlist only `phi/starcoder/tinyllama` and would `ollama rm` everything
else — including the models above that the game actually depends on. Fixed
2026-09-01 to keep everything installed. If you ever touch that function
again, keep the allowlist matching reality, not a guess.

## Known landmine: taskkill //flags (fixed 2026-09-30, stay aware)
`taskkill //F //PID <pid>` DOES NOT WORK in this Git Bash — there is no
MSYS-style `//`→`/` conversion here, so Windows receives literal `//F` and
rejects it ("Invalid argument"), silently, whenever `2>/dev/null` swallows
stderr. Consequence in `mindpalace-sync.sh`: the kill-before-rebuild loop
never actually killed the game (a full 12:06 sync cycle left the old game
running), and the pre-flight sweep never reaped stale javas. All kill sites
now use single-slash `/F /PID` (commit 73f888a, proven: 12:12 cycle show
`SUCCESS: terminated` before `clean package`). When adding Windows process
management to a new script, use single-slash taskkill always.

## Known race (fixed 2026-09-27, stay aware)
`mindpalace-sync.sh` (no-agent, every 30 min) reaps stale java processes before
rebuilding, but commit 7226a10 narrowed the sweep: only javas older than 30 min
whose command line lacks 'mindpalace' get killed — and both the live game and
your own build/selftest javas carry 'mindpalace' on their command line (repo
path, jar name), so the live game and session work are never targets; this
covers `java.exe` and `javaw.exe` alike. Hung selftests are bounded
independently by `timeout 420` (step 5). The only reaping candidates left are
javas >30 min with no 'mindpalace' in their command line (unrelated processes).
Two more 2026-09-27 fixes in the same file: self-heal (step 1b) relaunches
mindpalace-live.jar when the world is found dark — before the nothing-to-ship
early exit, so the game never sits dark just because no new work shipped — and
ONE-game enforcement (enforce_one_game) runs unconditionally on both relaunch
and self-heal paths. If a build fails for no reason you can find in your own
diff, suspect your diff, not this sweep.

## Hermes Kanban worktree base regression (MP-044)
Hermes owns `hermes_cli/kanban_db.py`; it is not part of this repository, and
`hermes update` can replace edits made only in the installed copy. The regression
is tracked upstream in [issue #86574](https://github.com/NousResearch/hermes-agent/issues/86574)
and [PR #86611](https://github.com/NousResearch/hermes-agent/pull/86611), which
was still open on 2026-10-04; the PR is the recovery source until it merges. The
required invariant is that a newly created project worktree uses a freshly
fetched remote default branch, not a stale local `HEAD`; retries reuse their
existing branch unchanged, and repositories without an `origin` may fall back
to `HEAD`. After a Hermes update, verify the upstream change is still present
and run `tests/hermes_cli/test_kanban_worktree_isolation.py` in the Hermes
checkout. Keep the durable fix in Hermes upstream rather than copying its
database module into MindPalace.
