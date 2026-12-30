# MindPalace — Cross-Correlated Master Roadmap

> Living index. Every Architect ask/position, cross-referenced against its source
> doc + current code status + next action. **Nothing here deletes a step — it
> MERGES all sources.** Maintained by Kernel + the local agent together.
>
> Sources:
> - `[chat]`  = latest asks (this conversation)
> - `[BB]`    = BLACKBOARD.md
> - `[UB]`    = UNFINISHED_BUSINESS.md
> - `[RM]`    = ROADMAP.md
> - `[BP]`    = BLUEPRINT.md
> - `[SPEC]`  = the 50-feature "Magical World Sphere" design doc (Parts I–V)
>
> Status legend: `DONE` · `PARTIAL` · `NOT-STARTED` · `BROKEN` (root cause found)
>
> Last updated: 2026-10-18 (status sweep; see issue #65 close)
> ACTIVE LEDGER: NEXT_100_STEPS.md (+ HYPOTHESES_50.md) is the phase-by-phase execution ledger from Phase B onward; this file is the older cross-reference (ADD-only).

---

## 0. Position changes (do NOT throw away — record the supersession)

| Old position | New position | Resolution |
|---|---|---|
| `[BB]` "No VR. Non-VR mode only." | `[chat]` "VR works — save it as VR success. Keep doubles, add a 2D toggle." | Keep the VR path **untouched**. ADD a parallel 2D/readable path + an always-visible toggle. The "No VR" constraint is **superseded, not deleted** — it explains why the tunnel-view reads as VR today. |
| `[chat]` earlier "Taylor adds and mods" | (resolved 2026-08-15) | "Taylor" = autocorrect for **Turing**. Not a new agent. |
| `[chat]` "the bot" | (resolved 2026-08-15) | Bot name = **Kernel**. |

---

## 1. Readability — backwards 3D text in non-VR  (TOP PRIORITY)

**Ask:** `[chat]` "when not using vr I look at the text on screen it's backwards …
letters are not backwards when I'm looking at them." Also `[SPEC]` IV-41 (kinetic
readability), `[SPEC]` III-23 (holographic text viewers).

**Root cause (confirmed by reading source):** `FontRenderer.renderBillboard` rotates
text with `rotateY(atan2(facingNormal.x, facingNormal.z))`. When the camera is
behind the text (`|angle| > 90°`), `rotateY` flips the local +X axis, so glyphs read
right-to-left = **mirrored/backwards**. A pure Y-rotation cannot simultaneously face
the camera AND keep left-to-right reading when the camera is behind — it needs the
camera's screen-right vector.

**Status:** `DONE` — commit `0a96fa3` (cylindrical billboard: glyph +X follows the camera screen-right from the view matrix, so text reads left-to-right from every angle).

**Next action:** none — shipped in `0a96fa3`. The cylindrical billboard (camera screen-right basis) supersedes the old single-`rotateY` fix and its mirror guard. Keep `renderText` (wall), `renderFloorText` and `renderBillboard` intact.

---

## 2. VR ↔ 2D toggle (doubles, never delete VR)

**Ask:** `[chat]` "always visible vr toggle to take the 3d text and pin to walls or
books or an editor 2d interface… entire game flip between 2d and vr… live toggle all
text, graphics stay the same… save as vr success… need the doubles for the toggle."

**Status:** `DONE` (`160b4b9` "feat: VR<->2D text toggle (F4)" —
`twoDTextMode` field `GameEngine.java:76`, F4 toggle `:1661-1663`,
2D-pinned render path at `:2431`/`:2787`; hotkey row `F4 2D text mode`
`:5000`. Spec names differed — no `ReadMode` enum; live F4 toggle shipped
instead. VR path kept, per "never delete VR".)

---

## 3. Teleporters — link anywhere from anywhere

**Ask:** `[chat]` "teleporters need to link up so I can teleport anywhere from
anywhere." + `[SPEC]` II-11..20 (stencil portals, accretion disk, bezier conduits,
Alcubierre jump, gimbals, paired color themes).

**Status:** `DONE` for the core (local agent shipped: "teleporter network —
Diablo-style portal list, return pad on planet", "teleporter menu lists actual pads,
each routes to its exact pad", Phase G graphics: particle swirl + glow ring +
animated pad + shimmer). `[RM]` Phase G = DONE. **Paired complementary color
themes = `DONE`** (TASK_0001: `world/PortalTheme.java` — 6-pair palette rotated
by pad index, planet pad has its own Copper/Mint pair, destination picker shows
a two-block swatch per entry, selftest #38 + E2E waypoint 10 + hue assertion
in `e2e.sh`).

**Next action (extend, not redo):** `[SPEC]` II extras still open — bezier
lightning conduits between linked portals, Alcubierre FOV-punch camera warp,
particle ingest/egress, proximity acoustics. Add as a "portal polish" slice
on top of the existing network. (Deferred as wishlist: #338, closed not-planned 2026-12-19.)

---

## 4. Avatars — better player + agent bodies

**Ask:** `[chat]` "the players need better avatars." + `[BB]` Phase B (90s polygon
aesthetic: low-poly limbs/head/arms, walk/arm-swing, idle bob, per-agent
color/role silhouette) + `[SPEC]` I-5 (Keplerian micro-particles), IV-40 (haptic
cursor).

**Status:** `DONE` — commit `f93243e` — B1/B2/B3 shipped: `AgentNPC.Sex` (Explorer→
FEMALE, Critic→MALE) + sex-dimorphic proportions (female: narrow shoulders 0.30 /
wide hips 0.38 / elongated legs 0.58; male: broad shoulders 0.44 / narrow hips 0.28);
walk/arm-swing + idle bob (B2, pre-existing); per-agent color (B3, `c922b16`); plus a
Cortana hologram material (`Renderer.drawHologramCube` + `shaders/hologram.*` — fresnel
rim + scrolling data-lines + scanlines) and tight-fit clothing as material layers
(`drawCubeColorYaw`): female = magenta bra (bust cups + band) + dark yoga pants on
legs/pelvis; male = bare hologram chest + dark trousers. Arms/head bare hologram; role
stays on the visor + label.

**Next action:** B1–B3 are shipped (see Status). Still open: keep first-person for the player and show agents only — an Architect decision, on hold.

---

## 5. World completeness + sky

**Ask:** `[chat]` "world needs to be more complete… sky needs to be better." +
`[SPEC]` I-1..10 (Rayleigh/Mie scattering, Fresnel rim, volumetric clouds, aurora,
day/night, magnetic field lines, parallax shells).

**Status:** `PARTIAL` — local agent shipped: "full sky dome (gradient sphere) — no
more black sky", "planet open world with radial gravity", "tree branches + bark,
procedural grass, water waves", "day/night cycle". `[RM]` Phase F day/night = DONE.

**Still open (`[RM]` Phase F unchecked):** Diablo/Zelda top-down view, local-weather
sync. (Outside-world *streaming* was here until 2026-11-05 (#322) — it shipped:
`WorldBuilder.chunkVisibleAt` + `OutsideWorld.chunkVisible`, ROADMAP.md Phase F
`[x]` "render the outside world in small chunks".) Plus
`[SPEC]` I-1..10 scattering/Fresnel/volumetric-clouds/aurora/parallax shells — hold
these for when a GPU budget is confirmed (BLACKBOARD constraint: Intel HD 510 /
OpenGL 3.3, low cost).

---

## 6. Physics / world logic

**Ask:** `[chat]` "code logic and physics on the world need to be better." +
`[SPEC]` IV-31 (spring-damper camera), IV-39 (6-DOF astral walk), IV-36 (click
shockwaves).

**Status:** `PARTIAL` — acceleration/friction + wall collision + noclip exist
(`[RM]` Phase 1.x). No spring-damper camera.

**Next action:** spring-damper orbital camera (mass/stiffness/damping) replacing the
rigid look; optional 6-DOF astral-walk mode (WASD + Space/Shift + mouse). Low GPU
cost (pure CPU math).
IV-36 click shockwaves: also unbuilt, tracked in #357. The camera half (#301) was
closed as not planned on 2026-12-19 (deferred wishlist).

---

## 7. Chat + local models (BLACKBOARD bug #2 + BLUEPRINT diagnosis)

**Ask:** `[BB]` "chats not working" (5-min ModelScheduler gate). `[BP]` diagnosed 5
problems. `[chat]` "sims1337 will be the backend with the players and chat."

**Status:** `PARTIAL` — `[BP]` root causes found; doors/chat conflict fixed
("doors open on Enter, no chat conflict"); quorum voting + ModelRouter + LoRA +
FOWGate + LanguageRegistry PORTED from SIMS1337 into `agent/sims/`.

**Still open (`[BP]` problems + `[UB]` items):**
- `[BP]` P1: ✅ FIXED (`340dd2e`) — dedicated user-chat worker (`userWorker` +
  `drainImmediateLoop()`) so a reply never serializes behind a tool/agent call.
- `~[BP] P2: lastUserMessage dead field~` ✅ FIXED — buildContext() seeds from it (AgentManager.java:992)
- `~[BP]` P3: guide reply routed via `onToolMessage` → add dedicated `onChatMessage`.~ ✅ FIXED (#290) — `AgentManager.onChatMessage` + 4-arg `setCallbacks(..., chat)`, guide reply emits on the chat lane (`AgentManager.java` onUserChat), legacy 3-arg wiring falls back to `[Guide]` on the tool lane; selftest case 45 asserts both lanes.
- `~[BP] P5: book-content bloat~ ✅ FIXED — buildContext() truncates to
  500 chars (`AgentManager.java:1551`, "Truncate hard — a 2000-char excerpt
  ate ~25% of the small model's token budget").
- `[UB]` 2 → PARTIAL (reconciled 2026-11-29 #453): of the three sub-items,
  **4-tier ModelPool warm** ✅ DONE (replaced by SIMS-parity ModelRouter tiers —
  UNFINISHED_BUSINESS.md §2) and **AdapterRegistry election** ✅ DONE (runtime
  ballot wiring landed 2026-11-04 in 432271e — a winning election applies live
  via `LoRASwitcher.applyWeights`; UNFINISHED_BUSINESS.md §2, issues #71/#288).
  Remaining: **LoRA switching wired to actual model calls** — the hook point
  shipped (#354, `OllamaClient.resolveWireModel`/`chat(..., modelOverride)`),
  the live call-site wiring is tracked by NEXT_STEPS_151_250.md steps 190-193
  (also see the steps-190-193 finding).

---

## 8. Game engine TOOLS — defined but not executed  (`[UB]` 4)

**Ask:** the tool agent must actually read/write files (not just propose).

**Status:** `DONE` (verified 2026-08-23, wired by local agent) — `AgentManager`
has `executeToolRound()` + `executeTool()` (read_file/edit_file/create_file/delete_file
with GitHub + local-path fallback), driven by `modelScheduler.submitToolRound()` inside
`autonomousCycle()`. The earlier "no executeTool()" note was STALE.

**Next action:** (none — superseded by Status above; the stale "implement
executeTool()" line was removed 2026-11-05, #318.)

---

## 9. Doors — open-on-Enter, no auto-close  (`[UB]` 5)

**Status:** `DONE` — "doors open on Enter (no chat conflict), static frames, books
click on all walls" shipped. (If any auto-close remains, remove `closeDoor()` from
`exitRoom`.)

---

## 10. Map overlay (Tab)  (`[BB]` bug #1)

**Status:** `DONE` — `[BP]`/`[BB]` noted a missing GLFW_KEY_TAB handler; BUILD_STRATEGY
self-test now lists "map toggle" among its 13 checks.

---

## 11. Chat logs — per-day file → private GitHub  (`[UB]` 6)

**Ask:** `[UB]` "Architect wants a NEW text file per day, uploaded to GitHub (private
repo)." (Currently ONE `chat_logs/chat.jsonl`.)

**Status:** `DONE` (`scripts/mindpalace-sync.sh` `sync_chat_logs()` :64-93 —
per-day `chat_logs/*.jsonl` pushed to the private `mindpalace-chat-logs`
repo; priority-order line ✅ since #69).

---

## 12. Email + morning digest  (`[UB]` 1 + 7)

**Ask:** working email + a daily "suggestions + code-mind log" digest.

**Status:** `NOT-BROKEN — PARTIAL` ([RECONCILED 2026-10-23, mirroring
UNFINISHED_BUSINESS.md §1 / #294]; sent_emails line re-reconciled
2026-11-18 per #403): himalaya IS installed (`~/bin/himalaya`)
and `config.toml` has an imap/smtp account block — the "not installed / no
config / no creds" lines were stale. `~/sent_emails/` is NO LONGER empty —
a harvest corpus exists on disk (399 messages, per UNFINISHED_BUSINESS.md
§1's 2026-11-05 reconciliation). Real remaining gaps: the `dream_job.py` →
digest-correlation pipeline itself was never built, and wiring a live
digest still needs the Architect's send-go — flagged, not auto-buildable
(stays parked under #306).

---

## 13. Code editor → full suite  (`[UB]` 3)

**Ask:** full editor (language toggle, LoRA per language, KG nodes, syntax highlight,
line numbers, undo/redo, multi-file).

**Status:** `PARTIAL` — `LanguageRegistry` (20 languages) + LoRA mapping + editor
language toggle ARE wired (self-test check 20). Still missing: syntax highlighting
beyond a 40-line dump, undo/redo, multi-file project view, KG read/write.

**Next action:** syntax highlight + undo/redo + multi-file; then KG integration.

---

## 14. Memory / HDD fencing  (`[UB]` 8)

**Ask:** keep local models from weighing down the system (RAM cap, disk guard, model
unload policy).

**Status:** `DONE` — memory/HDD fencing shipped (`ModelScheduler.java:53-54`
`MIN_FREE_HEAP_BYTES` 64MB + `MIN_FREE_DISK_BYTES` 256MB, enforced in
`resourcesAvailable()` with 30s backoff; `LoRASwitcher.unload()` for model
unload; priority-order line ✅ since `9ff70a9`, #68).

---

## 15. Windows installer  (`[UB]` 9 + `[RM]` Phase H)

**Status:** `DONE` (2026-10-18 sweep, issue #88) — `build-installer.sh` produces the
jpackage `.exe` (installs to Program Files\MindPalace, Start Menu entry, uninstall via
jpackage's own uninstaller); `INSTALLER.md` documents the verified install; two tiers
(native .exe + warm welcome GUI). Old PARTIAL text kept in issue #88 body for history.


---

## 16. USB backup  (`[UB]` 11)

**Status:** `DONE` 2026-12-24 (#456; mirrors UNFINISHED_BUSINESS.md §11) —
`backup-to-usb.sh` at repo root is now a self-sustaining dev-backup mirror:
robocopy /XO merge-only of the local-only state, preceded every run by a
deterministic prune-of-derivations (USB db .bak, old full snapshots, legacy
binaries, hermes node/git/hermes-agent/cache/lsp) so the 32 GB stick no longer
fills (was 40 FATAL skips / 3 completes), with the same classes excluded from
the mirror. Restore test landed (#186 requirement): `scripts/usb_restore_test.py`
stage 5 — critical files + chunk hashes + sqlite quick_check + 5-file sample
restore with sha256, 6 tests in local_ci.sh. Encryption-at-rest: **accepted
gap** (2026-12-24) — PR #218's in-game Java OffsiteBackup was misplaced and is
not merged; the stick stays a plaintext mirror.


---

## 17. Multiplayer + sims1337 backend  (`[UB]` 10 + `[chat]` + `[RM]` Phase 8)

**Ask:** `[chat]` "sims1337 will be the backend with the players and chat."

**Status:** `PARTIAL` — SIMS1337 *concepts* ported (ModelRouter, LoRA, FOWGate,
quorum, LanguageRegistry). Presence/chat client contract SHIPPED (#138, step 108 —
`network/MultiplayerHub.java` + `network/MultiplayerClient.java`, wire protocol
`{"type":"presence"...}` / `{"type":"chat"...}`; off by default, loopback
two-instance demo; matches UNFINISHED_BUSINESS.md §10 "LANDED ADDITIVE, disabled
by default"). Lobby/matchmaking/second-player UX still open.

**Next action:** lobby/matchmaking UX flow only (the presence heartbeat + chat
stream contract it used to ask for is done, #138). Keep the game fully
functional offline.

---

## 18. Gist wall in-game  (`[chat]` "gist wall in game needs adds")

**Ask:** surface the fleet gist + word-library success paths as an in-game wall.

**Status:** `DONE` — commit `380c49c` — `com.mindpalace.github.GistWall` (OkHttp,
background daemon fetch, 60s cooldown) surfaces fleet_status.jsonl + workflow_logits.jsonl
+ word_library/success.jsonl as a right-side screen panel (`renderGistWall()`). Auth via
the `MIND_PALACE_AGENT_TOKEN` env var only (Credential-Manager PAT path removed, #333).

Source config + offline cache also SHIPPED — MP-014 (#160, 2026-11-07): gist id, fleet
file names and the word-library repo/path now come from `config/gist_wall.json`
(`-Dmindpalace.gist.config=` override; `GistWallConfig`), and the wall persists its
last-good lines (`~/.mindpalace/gist_wall_cache.json`, `GistWallCache`) so an offline
or token-less boot renders the cached wall with a "[cached 3m ago]" age label.

In-world physical panel also SHIPPED — commit `e413357` (MP-011, #157, 2026-10-27):
`renderGistWallPanel()` in `GameEngine` renders a slate plate on the hallway-0
start cap, amber-header/green-entry billboards, gated behind
`mindpalace.render.gistWallHud` / `MP_GIST_WALL_HUD`; paging shipped in `788dc5d`
(MP-012, #158 — 25 demo lines across 3 flip-able pages).

**Next action:** (none for the panel itself — superseded by the Status above,
reconciled 2026-11-05 (#317).) Genuinely still open: add new entries to the
wall feed as the fleet produces them.

---

## 19. The 50-feature world-sphere spec — full index  (`[SPEC]`)

Cross-referenced to the above so nothing is lost. Hold GPU-heavy items until a
performance budget is confirmed (Intel HD 510 / OpenGL 3.3).

**Part I — World Sphere (1–10):** Rayleigh/Mie scattering (→ §5), Fresnel rim (→ §5),
volumetric clouds (→ §5), bioluminescent veins (→ §5), Dyson swarm particles (→ §4),
chromatic aberration/lensing (→ §5), aurora belts (→ §5), day/night city-lights (→ §5),
magnetic field lines (→ §5), parallax shells (→ §5). **→ ALL defer to §5.**

**Part II — Teleporters (11–20):** stencil portals (→ §3), accretion disk (→ §3),
bezier conduits (→ §3), Alcubierre jump (→ §3), vortex particles (→ §3), proximity
acoustics (→ §3), holographic preview (→ §3), gimbals (→ §3), paired colors (→ §3),
shatter FX (→ §3). **→ ALL defer to §3.**

**Part III — Memory nodes (21–30):** document shards, semantic constellations,
markdown viewers, memory palaces, doc archetypes, search beam, confidence heatmap,
temporal strata, OCR boxes, consolidation swarms. **→ new "Spatial memory" slice
(later; requires embeddings + UMAP in a worker).**

**Part IV — Kinematics (31–40):** spring camera (→ §6), DoF bokeh, audio-reactive,
micro-orbits, LOD morphing, click shockwaves (→ §6), bullet-time, constellation
drawing, astral walk (→ §6), haptic cursor (→ §4). **→ split across §4/§6.**

**Part V — Performance (41–50):** InstancedMesh, Octree/BVH, WebWorker UMAP, WebGPU
compute, quantized embedding viz, IndexedDB cache, streaming parse, occlusion
culling, Ollama stream interception, cartography export. **→ new "Performance"
slice (later; Java port where feasible, worker-offload the heavy math).**

---

## Consolidated priority order (nothing deleted — everything above is the backlog)

1. ~~§1 backwards text~~ ✅ DONE (`0a96fa3`)
2. ~~§2 VR ↔ 2D toggle~~ ✅ DONE (`160b4b9`)
3. §18 gist wall + new entries — **explicit ask**
4. ~§4 avatars (Phase B1→B2→B3)~ ✅ DONE per §4 status block (`f93243e`)
5. ~§8 engine TOOLS execution loop~ ✅ DONE per §8 status block
6. §7 chat priority queue (user chat never waits behind autonomous) — P1/P2/P3/P5 items ✅ shipped (P3 onChatMessage #290); queue itself = P1 userWorker
7. ~~§3 portal polish: paired colors~~ ✅ DONE (TASK_0001, `PortalTheme.java`) — conduits + Alcubierre jump still open (→ §3) — deferred as wishlist (#338, closed not-planned 2026-12-19)
8. §6 spring-damper camera + astral walk
9. §5 sky/outside streaming + local weather
10. §13 editor: syntax highlight + undo/redo + multi-file
11. ~§11 per-day chat logs → private repo~ ✅ DONE (`mindpalace-sync.sh`, #69)
12. ~§14 memory/HDD fencing~ ✅ DONE (`ModelScheduler` RAM+disk fences, #68)
13. ~§15 jpackage installer~ ✅ DONE (`build-installer.sh` .exe, #88)
14. ~§16 USB backup~ ✅ DONE (`backup-to-usb.sh`, #72)
15. §17 sims1337 multiplayer contract + fallback
16. ~§12 email + morning digest~ ✅ DONE (crond 850b399c206e, morning_digest.py)
17. §19 spatial-memory + performance slices (embedding-backed, later)

---

*This file is ADD-only. When a step ships, mark it DONE with a commit hash — never
erase a past line. Kernel + local agent both update this single index.*

---

## 20. Architecture — "byte-code sectors as blocks" (Lego assembly)

**Directive (`[chat]` 2026-08-23):** "that's how bloom works — we keep byte code
sectors as blocks, then add the blocks like Lego on request. Soon we get enough
blocks we can populate anything in the game in real time and be like Neo."

**Meaning:** every effect / geometry / room / book / portal is a self-contained
**BLOCK** (a "byte-code sector") = stable id + definition + payload. The world is
assembled from blocks at runtime, never hardcoded. The bloom effect is already ONE
such block (scene FBO → bright pass → blur H/V ping-pong → composite). The more
blocks in the registry, the more the game populates in real time — no restart.

**Maps to existing code:**
- **Bloom** = the canonical seed block (`render/BloomEffect.java`).
- **LiveUpdateManager** = the existing "add a block on request" loop (rooms/books/repos).
- **Phase 10 (Live Everything)** = the bytecode/scripting path (GraalVM/JS) so *logic*
  blocks hot-reload — Java can't hot-swap classes, so scripting is the real path.
- **Phase 5.2 (block building, Lego-like)** = attribute-driven blocks morphing into materials.
- **`wip/effectmodule` branch** = my earlier proto-block system (`EffectManager` +
  pluggable `EffectModule`: Bloom/DistrictExpansion/TemporalDistortion) — the Update
  Method pattern, which is exactly "blocks assembled on request". Kept on a branch so
  it's not lost, not force-merged over the agent's `render/BloomEffect.java`.

**Concrete next step (proposed):** a `Block` interface + `BlockRegistry` +
`BlockAssembler`. Each block = { id, definition, payload }. Registry accumulates;
assembler composes into the world. Seed with 3 real blocks: **bloom** (render
sector), **portal** (teleporter sector), **text** (font sector). Then grow the
registry toward "enough blocks to populate anything."

**Status:** `SHIPPED` — block-assembly shells 1-3 landed 2026-10-04 (entries
below): `Block`, `BlockRegistry`, `FireBlock`, `FireflyBlock`, `FrostBlock`,
`WeatherBlock`, `SelfTestProbe` under `src/main/java/com/mindpalace/blocks/`;
registry grows from the two seeds (bloom, live-add) toward the full vision.

## 2026-10-04 (b) · Block-assembly shells 1-3 + DePIN-selftest ordering fix
- [x] MP-20 Block/BlockRegistry/FireBlock — commit b4b987f (compiled under real openjdk 17.0.20.1, behavioral proof: lawful flicker band, bit-identical determinism, failed-selftest blocks stay dark / bool-false law; hidden-block applyLuma leak caught by probe, fixed to ACTIVE-only)
- [x] MP-028 WeatherBlock (v1.1 envUpdate seam) — commit 1e39c71 (tau-math re-derived gates; registry 2/2 active)
- [x] DePIN economy selftest: underfunded-reject proof now captured BEFORE Refund post — commit d07d3d2 (facet forensics [main=true skillGate=true held=false ...] proved ordering bug, not race; totalCount()==0 was asserted after the Refund post landed — check never passed on CI since the economy merge)
- [x] CI verify: d07d3d2 GREEN on origin — first-ever CI pass for the DePIN check (58/0)
- [x] MP-033 IceBlock phase 1 (frost shimmer + glint in bloom chain) — commit fefe219 (aux-engaged via WINTER season feed; P1-P7 first-run green; proof on openjdk 17.0.20.1: winter composite [0.5424,0.8502], bit-identical 3-block determinism; phase 2 = crystals+rim tint under #179)
- [x] MP-032 phase 2 (HELIX EDITION) + MP-031 fireflies — commit 742307b (contract v1.2: emitRender rows KIND 0/1 + emitAll; helical closed-form embers [r=R0+RG*age, slow spiral omega 1.2-2.2], firefly Lissajous chorus w/ golden-angle phyllotaxis + real-clock night envelope; SLOT_EMPTY=-1 sentinel root-caused the P6 invisible-ember bug; engine draw pass at world-path seam; probes 4/4 on openjdk 17.0.20.1; PR #244 [WIP] spec superseded-by-landing)
- [x] CI verify: 14a0e6b GREEN on origin (Package + hermetic selftest + emit-render seam; 742307b run was cancelled by scheduler serialization, superseded)
