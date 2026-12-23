# MindPalace — Roadmap to Completion

Status: **draft for the Architect's tap** (2026-12-23). Built from (a) the Step-0 scan below and
(b) the Architect's roadmap input of 2026-12-23 (seven items). Every item ends in a **testable
done-state**: a selftest/hardening case, a measured number, or a reproducible artifact. Nothing
here is "done" until its done-state passes on the real build.

The roadmap ends at **two shippable builds: a Windows EXE and an Android APK** (M7).

Standing rules apply throughout (AGENTS.md): restarts only via `tools/request_restart.py`;
autonomous writes never land on `main`; one game at a time; never bundle docs with code; the
hermes-queue throttle (25 open) holds; heavy jobs go through the budget gate. Parked items stay
parked (see §9).

---

## 0. Step-0 scan — unfinished business (2026-12-23, `main` = `b1bcc01`)

| Source | Count | Notes |
|---|---|---|
| Open issues (all) | **33** | 21 hermes-queue, 6 needs-architect-review, 3 planned epics (#414-416), #483, #484, #485 |
| hermes-queue open | **21** | under the 25 throttle |
| Open PRs | **4** | #218 (MP-041 backup encryption, stale), #420, #421 (verified fixes, stale — #460), #481 (spawn-gate draft) |
| Unmerged remote branches | **105** | **97** older than 30 days; 88 unmerged local branches |
| `ROADMAP.md` unchecked | **45** (33 checked) | §2.1 options, §3 lab, §5 outside, §6 Curie, §7 forge, §8 multiplayer, §9 code mining, §10 scripting, §11 polish |
| `NEXT_STEPS_151_250.md` open | **109** (12 done) | mostly ops/telemetry/voice-kit steps |
| Real TODO/FIXME comments in code | **0** | the 68 raw hits are the in-game *TODO crystal* feature, not debt markers |
| Designed-not-built | `docs/LABS_AND_VIPEROS.md` | "Nothing here is built yet" — LAB-0..9, 50 functions, ViperOS track |
| Undeployed fix | #485 | fix on `main` (`4de3955`), live jar still the old build |

### Half-built features the scan found (named, with evidence)
- **Player wallets are not persistent.** `economy/` (Wallet, EconomyLedger, DePIN, Escrow,
  Treasury — 765 lines) writes nothing to disk; the player's 100-credit wallet
  (`DePIN.java:102`) resets every launch.
- **Labs are decoration.** `LabDevice` guesses a colour from a test file name; no LabRunner,
  SandboxBackend or ABEngine exists.
- **Options panel** (#341): ESC menu has Resume/Video/Controls/Audio/Agents/Quit
  (`GameEngine.java:4047-4055`); ROADMAP §2.1 lines 93-99 unbuilt.
- **Player lifecycle**: `Player.java` (634 lines) is movement/collision only — no profile, save/load,
  or session state.
- **Posters**: repo images reach walls from the local clone; remote fetch (PR #421) stale.
- **Graphics**: frozen water (#464 — lake clock only ticks in PLAYING, frozen behind menus),
  empty houses (#465), bloom invisible (#466), unbuilt click shockwaves (#357), spatial memory
  (#475), performance slice (#476), Memory Hall (#483); QUAL-2/3/4/5 branches (doors, hex water,
  portal dissolve) never merged.
- **Bots**: no glitch detector or soak gate (#467); DePIN already has `REASON_GLITCH_FOUND`
  (`DePIN.java:181`) with nothing producing it from a detector.
- **Sound**: music default volume 0.5 (`MusicEngine.java:35`), pure-sine melody lead at level
  0.20 (`MusicEngine.java:43,212-223`), evolved genomes spliced live (`applyGenome`). There is no
  TTS in the game, so "voices" must be one of these synth parts — see W3.1.
- **Mini-games / casino**: zero gambling or casino code; existing interactive exhibits
  (RotorRoom, EnigmaPlugboard, BanburismusGauge, NashFountain, TuringTape, Beats sequencer, model
  shops) are not wired to wagers.
- **Ship**: EXE pipeline exists (jpackage + Inno, `INSTALLER.md`, v1.1.0-beta1); APK is plan-only
  (#484, route undecided).

---

## 1. Critical path

```
W1 Agents WORKING ──> W1 Agent lifecycles + game cycles ──> W1 Agent PACKAGES ──> W1 ViperOS forge
        │                                                         │
        └──> W2 glitch bots / labs / reply trees                   └──> M7 ship (EXE + APK)
W3 sound, W4 posters+graphics, W5 menus+player, W6 mini-games run in parallel off the path,
all gated by selftest 0 failed + the hardening suite.
```

Milestones: **M1** agents verifiably working → **M2** lifecycles + cycles → **M3** packages →
**M4** game-complete (W2-W6) → **M5** ViperOS forge spike → **M6** release candidate →
**M7** shippable EXE + APK.

---

## W1 — Agents → Packages → ViperOS (Architect item 1, critical path)

**W1.1 Agents verifiably WORKING (M1).**
Done-state: a 24-hour soak report (`reports/agents/soak-<date>.json`) showing every agent seat
completed ≥1 real cycle (chat → quorum → task → result) with zero stuck seats, plus a hardening
case `agents.everySeatCompletesACycle` on a stub Ollama. Evidence the spawner runs: a
`[Spawner]` log line in live play (none seen since 2026-12-21 while the Dressing Room was open).

**W1.2 Agent lifecycle state machine (M2).**
States: `SPAWNED → IDLE → WORKING → REPORTING → DREAMING → RETIRED` (+ `FAILED`, recoverable).
Build on what exists: `LaneLifecycle` (cellular mic), `ModelLifespan` (context drift),
`EnergyBudget` (scout respawn/retire), `AgentSpawner`, the dream cycle.
Done-state: one `AgentLifecycle` enum + transition table; hardening case asserting every legal
transition and rejecting illegal ones; HUD shows each agent's state; a retired agent never
re-enters WORKING without a respawn charge.

**W1.3 Concrete game cycles and timing (M2).**
Today: autonomous cycle 5 min (`AgentManager.java:154`), dream timer 120 s then 600 s, backup crawl
5 min, live-update poll 60 s, nightly dream 02:00 — scattered constants.
Done-state: one documented `GameClock` table (tick, in-game hour, day, season, agent cycle, dream,
backup) in `docs/CYCLES.md`; every scheduler reads it; hardening case: a simulated 24 h advances
each cycle the expected number of times (±1).

**W1.4 Agent PACKAGES (M3).** Each agent ships as a separate downloadable wrapper package.
Manifest: id, version, model seat, LoRA adapter ref, KV traits, tool allow-list
(`AgentWriteRules`-bounded), lifecycle hooks, checksum. **One active at a time** under the
cellular mic (`LaneLifecycle`).
Done-state: `agent-package` format spec in `docs/AGENT_PACKAGES.md`; install/uninstall/activate
from the in-game Agents menu; hardening cases: corrupt checksum refused, second activation
releases the first, tool calls outside the manifest refused; one reference package built from an
existing seat.

**W1.5 ViperOS forge (M5).** Port packages to ViperOS as the endgame forge
(`docs/LABS_AND_VIPEROS.md` track; QEMU guest, no host share).
Done-state: a ViperOS guest boots in the sandbox and runs one agent package end-to-end
(load → activate → one cycle → report) with the trace archived; the Forge Room (ROADMAP §7)
shows it.

---

## W2 — Glitch-hunting bots, science labs, reply trees (Architect item 2)

**W2.1 Glitch detector + soak gate** (#467). Seeded 5,000-tick soak per NPC type over rooms,
hallways and outside; detect stuck, oscillating, inside-collider, out-of-bounds.
Done-state: hardening case passes on `main`; each detection pays `REASON_GLITCH_FOUND` to the
finding bot's wallet; a planted collider bug is caught in the A/B check (detector must fail it).

**W2.2 Bots actually find glitches in live play.** Scouts roam with the detector on.
Done-state: weekly report lists detections with repro seeds; ≥1 real glitch found and filed as a
regression with a seed that reproduces it.

**W2.3 Science labs fully hardened** (LAB-0..9). Build LabRunner + Script tier first
(AstGate allow-list), then Wasm; QEMU last (shared with W1.5).
Done-state: per-lab caps (CPU, RAM, wall clock, output, files) enforced by hardening cases;
kill switch tested; deterministic replay — same seed gives a byte-identical trace.

**W2.4 Distilled reply trees** so bots are fun. Programmatic reply/branch trees distilled from
logged chats (ContextKit voice kit; NEXT_STEPS 167-172: echo filter, mood line, dialect words).
Done-state: ≥1 reply tree per bot role, loaded from data, not code; hardening case: every node
reachable, no dead ends; chat-quality report shows the parrot/echo rate below the 2026-11-19
baseline.

---

## W3 — Sound (Architect item 3)

**W3.1 Identify the "too high" voice.** No TTS exists, so the candidates are the sine melody lead,
evolved genome patches (`applyGenome`), and the 8-bit SFX (rotor chime/bell, quorum chimes).
Done-state: offline render (`MusicEngine.renderOffline`) of each part with measured fundamental
and spectral centroid in `reports/audio/pitch-<date>.json`; the Architect confirms which one by
ear (a listening A/B, one tap).

**W3.2 Pitch caps.** Done-state: melody lead capped at a documented ceiling (proposal C5, 523 Hz),
genome pitch genes clamped to the same range; hardening case renders 100 random genomes and
asserts every fundamental is under the cap.

**W3.3 Levels.** Done-state: music default lowered (proposal 0.25 from 0.5), music "off" and
per-part sliders in Audio options (ties to W5.1); a loudness check: music RMS at least 6 dB under
SFX at defaults.

**W3.4 Less annoying music.** Done-state: phrase variation — no identical 4-bar phrase repeats
within 2 minutes (hardening case on the sequencer output); Architect listening sign-off.

---

## W4 — Posters, graphics pass, finish additions (Architect item 4)

**W4.1 GitHub pictures on hallway posters.** Land the remote fetch (PR #421 via #460, a Chris
decision) or rebuild it on `main`.
Done-state: E2E shot `18_poster_wall` shows a remote-fetched repo image on a hallway poster;
selftest case 12b2 still passes; no private repo image reaches a poster (#472 gate).

**W4.2 Graphics nit-picking pass.** One checklist screenshot per area (hall, rooms, courtyard,
outside, lake, houses, sky) at two times of day.
Done-state: `docs/screenshots/nitpass-<date>/` with each nit filed or fixed; zero open "looks
wrong" items in the checklist.

**W4.3 Additions to finish (named by the scan).**
| Item | Done-state |
|---|---|
| Water never frozen (#464) | wave phase advances in every rendered state incl. menus and winter; hardening case |
| Furnished houses (#465) | every house has ≥N furniture pieces; hardening case counts them |
| Bloom visible (#466) | bloom engaged by default; E2E luminance check on the campus shot |
| Click shockwaves (#357) | click spawns a shockwave; selftest case |
| Weather producer (#463) | `live_weather.json` written + staleness gate; case |
| Spatial memory (#475), Memory Hall (#483) | room renders memory nodes; E2E shot |
| Performance slice (#476) | instancing/culling; FPS ≥ target on the small box, measured |
| QUAL-2/3/4/5 branches | each merged behind its flag or archived with a reason (never deleted) |

---

## W5 — Menus, screens, players, player lifecycles (Architect item 5)

**W5.1 Options panel complete** (#341, ROADMAP §2.1). Look sensitivity, invert Y, rebinding,
video presets/render scale, audio sliders (W3.3), agents page (W1.4).
Done-state: every option persists across a restart; selftest round-trips each setting.

**W5.2 Screens.** Splash → main menu (New / Continue / Load / Options / Quit) → loading → play →
pause → credits.
Done-state: every screen reachable and escapable; selftest walks the full screen graph.

**W5.3 Player lifecycle.** Profile create → play → save → quit → continue; persisted position,
floor, wallet, settings.
Done-state: save/load round-trip hardening case; the wallet survives a restart (depends on W6.0).
Note: inventory and skills were deferred as wishlist (#360, closed not-planned 2026-12-19) —
whether "player lifecycles" re-opens them is an Architect call (§9).

---

## W6 — Ten mini-games with real DePIN wallets and a casino (Architect item 6)

**W6.0 Persistent wallets (prerequisite).** EconomyLedger persists to a local store with an
append-only transaction log.
Done-state: balances survive restart; hardening cases: no negative balances, every credit has a
matching debit (Treasury/Escrow), replaying the log reproduces balances.
**All stakes are in-game DePIN credits — no real money, no crypto** (Wallet design). Anything
involving real currency is out of scope unless the Architect decides otherwise.

Each game: fully interactive, a wallet stake, a house rake to the Treasury, a selftest case, and a
**useful** output (feeds real system data back).

| # | Game | Fun | Useful output |
|---|---|---|---|
| 1 | **Fuel & Flagons** (invented, D&D-style fuel game) | party of agent-adventurers crawls a dungeon generated from a repo; every action burns *fuel* (inference energy from `EnergyBudget`); seeded d20 checks; loot = credits | teaches the energy budget; the quest picked is the TODO crystal that gets funded |
| 2 | **Quorum Roulette** (casino) | bet APPROVED/REJECTED/TIE on live quorum proposals | calibration score of player vs quorum |
| 3 | **Build Slots** (casino) | reels of commit hashes; bet on the next selftest pass/fail count | surfaces flaky tests |
| 4 | **Merge-Jack** (casino) | blackjack vs a dealer bot; cards are diff hunks scored by size | none beyond fun — the casino's pure game |
| 5 | **Model Derby** (casino) | bet which local model answers a benchmark prompt fastest and correct | live model benchmark table |
| 6 | **Glitch Bounty** | race the bots to find glitches; payouts via `REASON_GLITCH_FOUND` | feeds W2.1/W2.2 |
| 7 | **Enigma Cracker** | RotorRoom + Plugboard decode-for-stakes | exercises the courtyard exhibits |
| 8 | **Nash Duel** | iterated prisoner's dilemma vs agents at the NashFountain | agent cooperation metrics |
| 9 | **Turing Golf** | fewest-steps program on the TuringTape | teaching tool; leaderboard |
| 10 | **Beat Battle** | Beats Studio duel; wager on which genome wins the fitness vote | drives AudioEvolver selection (W3) |
| 11 | **Crystal Derby** (spare) | bet which agent closes a TODO crystal first | agent throughput metric |

Done-state for W6: ≥10 games playable from the world; each has a selftest case (start → stake →
resolve → wallet delta matches the ledger); the casino room exists with house odds documented.

---

## W7 — Ship as EXE and APK (Architect item 7) — the finish line

**W7.1 EXE release candidate.** Existing pipeline (`build-warm-installer.sh`, Inno Setup).
Done-state: version bump to 1.2.0; installer built from a tagged commit; clean-machine smoke test
(install → first launch → selftest 0 failed → uninstall leaves nothing behind); published as a
GitHub Release with checksums.

**W7.2 APK.** #484's plan first: pick route A (Termux jar), B (GLES 3.0 Android app) or C (thin
client) with a measured probe — an Architect decision (§9).
Done-state: `docs/PHONE_PLAN.md` approved; an APK that installs on the reference phone, reaches
30 FPS sustained in the read-only world viewer, passes its own smoke test, and is attached to the
same Release.

**M7 = both artifacts on one GitHub Release, each with a passing smoke test.**

---

## 8. Backlog hygiene (from the scan)

- **Branches:** 105 unmerged remote, 97 older than 30 days. Done-state: each is merged, or tagged
  `archive/<name>` with a one-line reason, then removed from the active list (never deleted
  without an archive tag — rule 2).
- **Stale PRs:** #218, #420, #421, #481 each get a decision (land, rebuild, or close with reason).
- **Planning docs:** `NEXT_STEPS_151_250.md` (109 open) and `ROADMAP.md` (45 open) — each item
  mapped into W1-W7, marked superseded, or kept as wishlist. Done-state: no orphan open item.
- **#485:** deploy the backup fix via `tools/request_restart.py`; done when the backup-abort count
  stops rising.

## 9. Parked / Architect decisions (not decided here)

- Ice-bots and ack-stub-finder definitions — parked; W1/W2 do not assume them.
- #472 privacy items (third-party emails; sync-script route) — parked.
- `dcd3e53` keep/revert (A vs B) and the four taskkill scripts' scope.
- Local-model pause for builds (#485 verification).
- #406 done-definition; #450 superseded vs scoped down; duplicate pairs; #468-#471 scope.
- New calls this roadmap needs: APK route (W7.2); whether player lifecycles re-open
  inventory/skills (#360); confirm the "too high" voice by ear (W3.1); real-money anything stays
  out unless decided.
