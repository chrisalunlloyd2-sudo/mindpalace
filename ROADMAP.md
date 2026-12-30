# MindPalace — Master Development Plan

> The full vision, phased. Current state is Phase 1.x (complete). Everything
> below is the plotted path to the self-maintaining code universe.

---

## ACTIVE — The Autonomous Finishing Program (2026-09-06)

The palace now finishes itself. `HYPOTHESES_50.md` (steps 1–50) +
`NEXT_100_STEPS.md` (steps 51–150) run as one-hypothesis-per-cycle
TASK files executed by the hourly watcher and quota-free bots, each
shipping through the full cascade (build → selftest → E2E → commit →
push → step-log evidence on issue #9).

**Shipped so far**: H01–H03, H08 (cognition), steps 59–61+63 (walls,
roofs, forest ×3) — see the step-log for machine-verified evidence.
**Release policy**: version bump per phase, installer exe on every green
phase (v1.1.0-beta1 is live).


---

## Current State (Phase 1.x — COMPLETE)

- 3D first-person engine (LWJGL 3 + OpenGL 3.3, Phong lighting + distance fog)
- 145 rooms / 9 hallways, mapped to real GitHub repos (sorted by size)
- Wooden bookcases (3 walls), books grouped by language, color-coded spines
- Readable neon signs (cyan=public, pink=private), glowing neon door frames
- Teleporter pads (pulsing cyan portals) between floors
- Hardwood floors, wallpaper, exit signs, crown molding, baseboard, ornaments
- Retro terminal book editor (view/edit/create/delete/suggest), full GitHub CRUD
- GitHub auth via `MIND_PALACE_AGENT_TOKEN` env var (Credential-Manager PAT removed, #333)
- Frustum + distance culling, acceleration/friction, wall collision, noclip (F3)
- Font renderer (bitmap atlas, wall/floor/billboard), HUD, minimap, F1 help
- Synthesized audio, search/filter (`/`)
- Fog of War (hex reveal), live updates (construction animation)
- Agent NPCs (Explorer + Critic) with SLM brains, state machines, KV personalities
- Knowledge Graph, TODO crystals, lab devices
- Always-on chat HUD, backup (C:→D:), memory DBs (never-make-code/mistakes-twice)
- Model Lifespan (bounded context, drift correction, rolling summary, RAG)
- Live patching (rooms/books/texts/graphics hot-applied, no restart)
- Autodrive tour + screenshot capture (agent "sees" the world)

---

## Phase E — Procedural Music & Beats StudioLab (DONE)

- [x] Procedural music engine (`MusicEngine`) — endless ambient soundtrack, no audio files
- [x] Step-sequencer: pad (chord tones + LFO), arpeggio, bass line, optional beat (kick + hat)
- [x] Live-tunable: key, tempo (BPM), scale (minor/major/dorian/lydian/mixolydian), beat on/off, volume
- [x] Mood presets (calm / mysterious / energetic / dreamy) — one call sets tempo+scale+beat
- [x] Beats StudioLab menu page (ESC → Music) — tune everything live in-game
- [x] Self-test check 17 (procedural engine + live tuning + moods)

---

## Phase F — Outside World Streaming (PARTIAL)

- [x] Day/night cycle — sun (day), sunset (dusk), moon + stars (night), driven by the real clock hour
- [x] Render the outside world in small chunks at once (streaming, not all-at-once) — WorldBuilder.chunkVisibleAt (WorldBuilder.java:75) + OutsideWorld chunked draw
- [ ] Diablo/Zelda-style top-down view (low overhead)
- [ ] Trees (Fibonacci), water, lake, sun, sunset, moon, day/night cycle
- [x] Local weather sync (real weather → in-game weather) — shipped d6203e7 (2026-12-01): `OutsideWorld.weather()` prefers a live weather file (`~/.mindpalace/live_weather.json`, re-read ≤30 s, >3 h stale falls back to the seasonal day-of-year clock); SNOW draws falling flakes. The feed is `scripts/weather_pull.py` (#463), run every 15 min outside the game; it looks the location up live, so none is stored in this repo, and the game itself makes no network call

---

## Phase G — Teleporter Graphics Upgrade (DONE)

- [x] Particle swirl — 10-orb spiral column rising and tapering
- [x] Rotating glow ring — two sweeping bars
- [x] Animated pad — concentric rings + white-hot core
- [x] Shimmer — alternating cyan/white/green orbs

---

## Phase H — Exe Installer

- [x] jpackage native .exe installer (v1.0.0-coldshot SUPERSEDED — see Releases
      Notes; current = v1.1.0-beta1 on Releases;
      icon Windows-path fix in build-installer.sh)
- [x] Auto-updater (checks Releases API) — SHIPPED #139 (commit `a8e11ce`):
      `src/main/java/com/mindpalace/deploy/UpdateChecker.java` reads the jar's
      `Implementation-Version` manifest attribute, does a tokenless GET against
      `https://api.github.com/repos/chrisalunlloyd2-sudo/mindpalace/releases/latest`,
      compares semver, fail-soft to "unknown" (never blocks boot).

---

## Phase 2 — Options Panel & Interactivity (partial — see below)

### 2.1 Exhaustive Options Panel (ESC)
- [ ] Look sensitivity, invert Y, rebindable keys
- [ ] Assign hotkeys to automations
- [ ] Video: resolution (super-low → super-high), fullscreen, VSync, MSAA, quality presets, render scale
- [ ] Audio: master/music/SFX volume, per-sound toggles
- [ ] Agents: create/delete, model select, model downloader, LoRA settings, KG node list, cellular automata methods, email triggers, Gmail app-password entry
- [ ] Multiplayer: UDP setup, SSH key display + entry (named), API link (OpenAI/Gemini/DeepSeek-compatible) for cloud-model players (optional, nothing entered by default), private-repo sharing
- [ ] Email: in-game client, me-to-me sync, emails → books in a notes room (cabinets + folders)

### 2.2 Book Interaction
- [x] Hover → neon glow highlight + tooltip (filename | language | size) (248e698 amber glow highlight, bb2a90c tooltip)
- [x] Hover → content preview (first line, lazily loaded+cached) (d38f8de, ancestor of HEAD — crosshair tooltip + HUD paths, previewLine)
- [x] Click → sound + open editor (audio.playBookOpen + bookEditor.open, in-place editor; live-add sketch superseded)
- [x] Tested headless (selftest #8 "editor opens on book click"; 99/0 @ f66dbf7)

### 2.3 GitHub Posters
- [x] Repo images reach the wall posters (RoomPopulator.java:83-84 picks the repo's
      first image file → WorldBuilder.getPosterTexture lazy async decode + cache,
      language-diagram fallback — #349)
- [x] Pull directly from the remote (network download) — SHIPPED 1806d0a: rooms
      with no local image get the repo's GitHub social-preview PNG (not a file from
      the repo), fetched once by PosterFetcher and cached on disk
- [x] Advanced 3D texture mapping (avoid the usual 3D texture distortion) —
      SHIPPED #449: WorldBuilder.fitPosterQuad letterbox-fits the drawn quad to
      the SOURCE image's aspect ratio inside the 1.9x0.6 slot (no squash/stretch;
      aspect-exact sources unchanged); gate poster.fitQuadMatchesSourceAspect
      pins wide/square/tall/exact shapes + within-slot & aspect-preservation
      invariants (8cb1fc7)

---

## Phase 3 — The Laboratory (Half-Life Style)

- [x] Industrial aesthetic, microscope, lab tables, terminals, server racks
- [ ] "Create Repo" terminal, "Fork Repo" station
- [ ] Code analysis microscope (zoom into code structure)
- [ ] CI/CD pipeline visualization

---

## Phase 4 — The Courtyard (core DONE — rotor/Nash/Banburismus/Tape + audio coupling; polish queued in NEXT_100 Phase B)

- [x] Glass ceiling, fountain, couches, TV screens, bar, hotel safe
- [x] Password-protected safe, AES-256, visual combination lock

---

## Phase 5 — The Outside (Top-Down Roleplay World)

### 5.1 Environment
- [ ] Diablo/Zelda-style top-down view (low overhead, like Pokémon)
- [ ] Emaculately beautiful: trees (Fibonacci sequence), water, lake, sun, sunset
- [x] Moon + day/night cycle synced to the real clock (b8f2f9e sun/moon/stars billboarded on the sky dome; phase from the real hour, 64a141c)
- [x] Local weather sync (real weather → in-game weather) — shipped d6203e7 (2026-12-01): `OutsideWorld.weather()` prefers a live weather file (`~/.mindpalace/live_weather.json`, re-read ≤30 s, >3 h stale falls back to the seasonal day-of-year clock); SNOW draws falling flakes. The feed is `scripts/weather_pull.py` (#463), run every 15 min outside the game; it looks the location up live, so none is stored in this repo, and the game itself makes no network call

### 5.2 Block Building
> **Not built, and not the `blocks/` package** (#375). `com.mindpalace.blocks` (`Block`, `BlockRegistry`, `FireBlock`, `FireflyBlock`, `FrostBlock`, `WeatherBlock`) is the MP-20 ambient visual-effect layers composed at the bloom-apply seam; one `Block` is one visual sector, not a player-placeable object. Phase 5.2 needs its own package (e.g. `com.mindpalace.build`). Until a TASK card asks for it, these three items are **DEFERRED**.
- [ ] Build with blocks (Lego-like), assign attributes → blocks morph into materials
- [ ] Load textures, BMPs, everything
- [ ] All other nodes/agents/services live here as places

### 5.3 Economy
- [x] Real DePIN wallets, blackboard TODOs, massive TOC tree (#455) — `economy/Blackboard.java` (job board; topic is the TOC-tree key), `economy/Wallet.java`/`DePIN.java`, walkable TOC tree in `world/OutsideWorld.java` (`tocTreePos`, `renderTocTree`). Note: claim eligibility is gated by skill tier (`difficulty <= tier`), not literal hex fog-of-war.
- [x] Models get jobs + money, spend to earn more (#455) — `AgentManager.runDePINWork()` claims/completes a Blackboard job per cycle and pays credits; compute tax debits wallets (`DePIN.computeTaxCost`, #130); idle skill decay before eligibility (#131).
- [ ] Player inventory, skills, programming languages, deployment types — deferred as wishlist (#360, closed not-planned 2026-12-19)
- [ ] Skill = success (more success → more skill) — deferred as wishlist (#360)

---

## Phase 6 — Curie the Cat (queued — overlaps NEXT_100 step 73 forest wildlife)

> Deferred as wishlist (#368, closed not-planned 2026-12-19).

- [ ] Separate repo `chrisalunlloyd2-sudo/Curie`
- [ ] Calico cat, walking animation, cat doors, roaming AI, meows/purrs

---

## Phase 7 — Forge Room & 3D Creator — deferred as wishlist (#363, closed not-planned 2026-12-19)

- [ ] Object creation station, import Unreal/Godot assets, 3D viewer, texture editor
- [ ] Edit room visuals in-game, save/load configs

---

## Phase 8 — Multiplayer

- [ ] UDP connection (PC-to-PC), position sync, room state sync
- [ ] View-only access to granted private repos (no edit access either way)
- [ ] Collaborative editing, voice chat, friends — deferred as wishlist (#452, closed not-planned 2026-12-19)

### Tailscale mesh epics (plan `2026-09-30_tailscale_mesh_and_depth_pass.md`, uses 1–20 in docs/TAILSCALE.md)

Foundation shipped (`com.mindpalace.tailscale`, docs/TAILSCALE_FOUNDATION.md):
tailnet bind, WhoIs identity, tag-based role gates, fail-closed — reuse it,
never re-derive the invariants. Bind, never Funnel; no cloud inference.

- [ ] **T2 — Quorum vote transport over the tailnet**: FOW votes carried on
      authenticated mesh identity (votes attributable to real machines),
      tailnet lock/device-approval as quorum anti-cheat (uses 3, 18)
- [ ] **T3 — Remote admin API + read-only spectator pages**:
      architect-tagged world control (spawn/weather/rooms) from phone/laptop,
      LIVE-HUD page served read-only over the tailnet (uses 5, 9, 13)
- [ ] **T4 — Mesh utility scripts (Architect-provided 2026-10-01)**:
      `git-credential-tailscale` (zero-cleartext git creds),
      `tailscale_todo_sync.py` (Taildrop triplet sync),
      `ragnet_mesh.py` (P2P RAGNet vector gossip, core-0, memory-budgeted),
      `aria-tailscale-mesh.service` (uses 8, 12, 15)

---

## Phase 9 — Code Mining Engine (the core loop)

> **Unbuilt and too large for one card** (#376). Only the Tree-of-Knowledge line below is tracked (#192, MP-048). Split at the next planning pass into separate issues (candidate-cycling UI, genetic fitness ranking for generated code, per-turn LoRA/KV updates on tool-round completion) the way Phases 3/4 were split. Do not attempt "the core loop" in one pass.

- [ ] Endless agent conversations about repo files (in programming languages)
- [ ] Capture code + conversation → ship to dev editor
- [ ] Up/Down keys cycle working, tested code candidates (genetic fitness ranking)
- [ ] 2–3 SLMs + mdi-fsm clone + sophia symbolic AI all playing
- [ ] Telemetry: sample every few minutes, silent when good
- [ ] Performance: fastmem single-shot calls, one inference at a time, chat handoff between models
- [ ] Per-turn LoRA/KG/KV-affine updates (pick a strong algorithm — e.g. PPO or GRPO)
- [ ] Never-make-code-twice / never-make-mistakes-twice tree DBs — partial: both halves are live as flat
      SQLite tables (MemoryManager.java:43 `code_seen`, :46 `mistakes`); the mistakes half has had callers
      since #498 (c5fe2ed: AgentManager.noteToolOutcome, AgentManager.java:1661; selftest 61). Open: the tree shape
- [ ] Tree of Knowledge: Google webcrawl (Qwen 3B + cross-correlation RNNs), catalogued by Squigly (worm agent)

---

## Phase 10 — Live Everything (bytecode/scripting)

- [ ] Embed a scripting engine (GraalVM/JS) so game *logic* is hot-reloadable — deferred as wishlist (#361, closed not-planned 2026-12-19)
- [ ] (Java cannot hot-swap new classes at runtime — scripting is the real path)
- [ ] Template system for live-editable game behavior

---

## Phase 11 — Polish, Release & Beautiful GitHub

- [x] Windows installer (Inno Setup / jpackage), auto-updater — SHIPPED: build-installer.sh (jpackage) + build-warm-installer.sh (Inno Setup), UpdateChecker auto-updater (#139, a8e11ce; Phase H above + #300)
- [ ] Real textures, VR mode (OpenXR), gamepad support — **two different "VR"s** (#377): the F4 3D-tunnel/2D-readable-text toggle is SHIPPED (a flat-screen text-readability feature, see BLACKBOARD.md); headset VR via OpenXR is **NOT PLANNED** (no OpenXR code; the Intel HD 510 / GeForce 945M target, AGENTS.md hard rule #5, cannot drive stereoscopic rendering) unless split into its own explicitly-deferred line. Gamepad was tracked in #362, which is closed not-planned (wishlist, 2026-12-19).
- [ ] GitHub: embedded CSS, visuals, graphs, benchmarks, TODOs, thoughts
- [x] Binary releases on GitHub — SHIPPED: scripts/release_phase.sh --cut runs gh release create (step 89, H33)
- [x] CI/CD, test suite, performance benchmarks — SHIPPED: .github/workflows/ci.yml (headless --demo --selftest under Xvfb) + e2e.sh/cascade_dev.sh perf gate (MP-004 worst-frame)

---

## Tech Debt & Infrastructure

- [x] Automated checkpoint releases — SHIPPED: scripts/release_phase.sh bumps pom.xml version + stamps INSTALLER.md on phase completion (step 90, H33a)
- [x] CI/CD for builds, test suite, performance benchmarks — SHIPPED: same .github/workflows/ci.yml as Phase 11 (duplicate line, ticked to match)
- [x] Asset pipeline documentation — SHIPPED: docs/ASSET_PIPELINE.md (#369)

---

*Last updated: November 2026*
*Repo: https://github.com/chrisalunlloyd2-sudo/mindpalace*
