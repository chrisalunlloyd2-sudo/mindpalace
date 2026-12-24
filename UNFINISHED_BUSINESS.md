# MindPalace — UNFINISHED BUSINESS

Full code review, correlated against Architect's asks. Every item below is backed by
reading the actual source (SIMS1337 + MindPalace), not assumption. Grouped by severity.

Legend: [BROKEN] = doesn't work at all · [STUB] = defined but not wired · [MISSING] = not built

═══════════════════════════════════════════════════════════════════════
1. EMAIL — SHIPPED (digest pipeline landed; outreach gate standing)
═══════════════════════════════════════════════════════════════════════
[RECONCILED 2026-10-21 (#294)] himalaya IS installed (`~/bin/himalaya`) and
          config.toml exists with an imap/smtp account block — the "not
          installed / empty config / no creds" lines below-became-stale; creds
          live in the credential store.
[RECONCILED 2026-11-05] `~/sent_emails/` is no longer empty — 399 sent
      messages on disk (oldest 2026-10-25, newest 2026-11-04), so harvest input
      EXISTS.
[RECONCILED 2026-11-19 (#306 CLOSED)] The digest pipeline is BUILT and was
      signed off: Architect sign-off 2026-10-25, `~/.aria/engine/mail_digest.py`
      built and run the same day (14 tests passing; read-only himalaya sent-mail
      harvest -> correlate -> digest; NO sending). Its capped Hermes cron ran
      all 28 scheduled runs (last digest 2026-11-04), and #306 was closed
      completed 2026-11-19 with that evidence in the comment thread.
      dream_job.py / dream_correlation_job as originally spec'd were never
      landed in-repo — mail_digest.py is the shipped successor. Do NOT
      re-litigate or rebuild this (same doc-drift class as AGENTS.md hard rule
      #7 / scripts/doc_drift_sentinel.py #89; filed as #425).
[INCIDENT 2026-10-26, #316 — STILL RELEVANT] Three cold-outreach emails signed
      "Alice, Chris's business AI partner" were SENT from the Architect's
      address to three strangers (sent_emails 6161/6162/6163, 06:41-06:42Z).
      The content gate (`tools/outbound_gate.py`) had pronounced them "clear to
      send" because it only judged content. GUARD NOW IN PLACE: the gate
      requires a per-draft human approval (sha256 in
      `config/outreach_approvals.json`, currently EMPTY) — no record = held;
      AGENTS.md hard rule 10. The outreach campaign itself remains UNAPPROVED:
      scope/remediation is the Architect's call.

Open remainder: harvest mail_digest output into code-mind correlation (weekly
variant: scripts/feedback_digest.py). No action owed for the morning digest.

═══════════════════════════════════════════════════════════════════════
2. LOCAL MODELS — SHIPPED (was "only 2 wired"; SIMS1337 parity layer landed)
═══════════════════════════════════════════════════════════════════════
[DONE] ModelRouter (complexity-based routing) — wired, AgentManager routes by
       task complexity (see src/main/java/com/mindpalace/agent/sims/ModelRouter.java).
[DONE] 4-tier ModelPool — replaced by SIMS-parity ModelRouter tiers in AgentManager.
[DONE] LoRA adapters + LoRASwitcher — src/main/java/com/mindpalace/agent/sims/LoRASwitcher.java.
[DONE] AdapterRegistry voting/election — src/main/java/com/mindpalace/agent/sims/AdapterRegistry.java
       (shipped for issue #71; runtime ballot wiring landed 2026-11-04 in
       commit 432271e — a winning election now applies live via
       LoRASwitcher.applyWeights; selftest "adapter election -> live switcher
       weights" green, issue #288).
       [#354 2026-11-10] "applies live" = the SIMULATION layer only: weights
       never reach an Ollama request yet (the wire always hits the base model
       tag). Now honest and hooked: switchAdapter/applyWeights log
       "[LoRA] adapter … (simulation only — no live Ollama model swap yet)" via
       LoRASwitcher.setNotifier, and OllamaClient.chat(..., modelOverride)
       resolves a real adapter tag through the local-only firewall, so steps
       190-193 only need to import the tag and pass it.
[DONE] WeightedQuorumVote — FOW-gated quorum voting with 4D time pulse, exercised
       at AgentManager quorum call sites; 100-case parity gate in SimsHardening100
       (selftest aggregate check).
[DONE] FOWGate — src/main/java/com/mindpalace/agent/sims/FOWGate.java (agent→hex,
       model→agent, hop-limit visibility).

═══════════════════════════════════════════════════════════════════════
3. CODE EDITOR — language toggle SHIPPED; remaining extras stay open
═══════════════════════════════════════════════════════════════════════
[DONE]  ~20 programming-language toggle — LanguageRegistry + editor wiring
        shipped (Book.detectLanguage() now feeds BookEditor mode switching).
[DONE]  LoRA weight toggling per language — AdapterType-per-task path in
        agent/sims (LanguageRegistry + LoRASwitcher), parity with SIMS1337.
[OPEN]  KG node integration, syntax highlighting beyond the 40-line dump,
        undo/redo, multi-file project view — genuine future work, keep here.

═══════════════════════════════════════════════════════════════════════
4. GAME ENGINE — features defined but NOT hooked in
═══════════════════════════════════════════════════════════════════════
[DONE]  TOOLS (read_file/edit_file/create_file/delete_file) — now fully wired:
        AgentManager.executeToolRound() -> OllamaClient.chatWithTools() ->
        executeTool() -> submitToolRound() (AgentManager.java:230-272). The tool
        agent can now read/edit/create/delete a file end-to-end.
[DONE]  AgentManager autonomous cycle now acts on tool proposals via the
        critic→tool→execute loop (executeToolRound).

═══════════════════════════════════════════════════════════════════════
5. DOORS — SHIPPED: open on Enter, no auto-close cycle
═══════════════════════════════════════════════════════════════════════
[DONE]  Doors open on Enter and STAY open — exitRoom() deliberately does not
        call closeDoor() (entity/Player.java exitRoom comment; ec0ef46).
        Matches CROSS_CORRELATED_ROADMAP.md §9 DONE.

═══════════════════════════════════════════════════════════════════════
6. CHAT LOGS — SHIPPED: per-day file pushed to private repo
═══════════════════════════════════════════════════════════════════════
[DONE]  AgentChat writes per-day chat_logs/chat-YYYY-MM-DD.jsonl
        (AgentChat.java) and scripts/mindpalace-sync.sh pushes them to the
        PRIVATE mindpalace-chat-logs repo. AGENTS.md "Where data lives"
        already blesses this layout — do not "fix" it.

═══════════════════════════════════════════════════════════════════════
7. MORNING EMAIL — SHIPPED: 7am digest cron (morning_digest.py)
═══════════════════════════════════════════════════════════════════════
[DONE]    Hermes cron job 850b399c206e runs morning_digest.py daily at 07:00,
          emailing the digest of suggestions + code-mind log
          (scripts/feedback_digest.py is the weekly variant).

═══════════════════════════════════════════════════════════════════════
8. MEMORY / HDD FENCING — so local models don't weigh down the system
═══════════════════════════════════════════════════════════════════════
[DONE]    Memory/HDD fencing shipped — ModelScheduler enforces MIN_FREE_HEAP_BYTES
          64MB RAM cap + MIN_FREE_DISK_BYTES 256MB disk guard in
          resourcesAvailable(); both drain loops re-queue + back off 30s when
          the fence trips; agent/sims/LoRASwitcher.unload() covers model unload
          (see UNFINISHED_BUSINESS evidence in issue #68).

═══════════════════════════════════════════════════════════════════════
9. WINDOWS INSTALLER — SHIPPED (build-installer.sh / build-warm-installer.sh +
   MindPalace.iss; documented in INSTALLER.md)
═══════════════════════════════════════════════════════════════════════
[DONE] jpackage native .exe installer (build-installer.sh).
[DONE] Registers in Program Files + Start Menu.
[DONE] Uninstall package.
[DONE] Warm welcoming installer GUI (file-location chooser, Ollama + model
          accessories) — Inno Setup "warm" installer (build-warm-installer.sh,
          MindPalace.iss), documented in INSTALLER.md.
[DONE] Intro splash screen (title + press any key, gated off for demo/selftest) — shipped #304;
       options screens via the ESC menu. Reconciled 2026-11-07.

═══════════════════════════════════════════════════════════════════════
10. MULTIPLAYER — LANDED ADDITIVE (#138), disabled by default
═══════════════════════════════════════════════════════════════════════
[RECONCILED 2026-10-21 (#294)] MultiplayerHub + MultiplayerClient exist
          (com.mindpalace.network/, commit #138 batch): RFC6455 WebSocket
          accept-key, port validation, OFF unless started with the flag
          (off-by-default, selftest-gated — "multiplayer." SimsHardening100
          cases green). Not yet a shipped gameplay feature (no lobby flow),
          but "No networking" is no longer true.

═══════════════════════════════════════════════════════════════════════
11. USB BACKUP — DONE 2026-12-24: self-sustaining dev-backup mirror +
    deterministic restore test (#456); encryption-at-rest ACCEPTED GAP
═══════════════════════════════════════════════════════════════════════
[DONE]    backup-to-usb.sh (repo root) backs up the LOCAL-ONLY state to D: —
          AIGEN_SYS (minus repos' .git), databases, hermes config/skills/cron,
          cron_logs, Desktop; robocopy /XO merge-only. Rebuilt 2026-12-24
          (8ae1aa8): deterministic prune-of-derivations runs FIRST each time
          (USB db .bak, old full snapshots, legacy binaries, hermes
          node/git/hermes-agent/cache/lsp) so the 32 GB stick no longer fills
          (was 40 FATAL skips / 3 completes); the same classes are excluded
          from the mirror; current local-only state is never pruned.
[DONE]    Restore test (#456, #186 requirement): scripts/usb_restore_test.py
          runs as stage 5 of every backup — critical files present + readable,
          first+last 1MiB chunk hashes, sqlite magic + quick_check (<=64 MB),
          5 sample files actually copied back off the stick + sha256 compare;
          RED marks the run FAILED. 6 tests (scripts/test_usb_restore_test.py),
          wired into local_ci.sh py-tests.
[ACCEPTED GAP] Encryption at rest — decided 2026-12-24: the stick stays a
          plaintext mirror. PR #218's in-game Java OffsiteBackup design is
          misplaced (the backup is a Git-Bash/robocopy pipeline, the game
          never runs backups) and is NOT merged. Re-open only if the stick
          leaves the machine unattended with the data on it.

═══════════════════════════════════════════════════════════════════════
12. OUTSIDE WORLD / PHASE F-G — SHIPPED (Phase F reconciled 2026-11-05, #307; Phase G since 2026-10-18)
═══════════════════════════════════════════════════════════════════════
[DONE] Phase F: outside world streaming (small chunks) — shipped:
       WorldBuilder.chunkVisibleAt + OutsideWorld.chunkVisible (chunked draw;
       ROADMAP.md Phase F [x] since #79; verified vs source 2026-11-05, #307).
[DONE] Phase G: teleporter graphics upgrade — particle swirl, glow ring, animated pad all shipped (ROADMAP.md Phase G all [x]; ROADMAP.md sweep 2026-10-18).

═══════════════════════════════════════════════════════════════════════
PRIORITY ORDER (recommended)
═══════════════════════════════════════════════════════════════════════
1. ~Email (broken end-to-end)~ ✅ DONE — himalaya CLI wired; morning digest cron 850b399c206e (scripts/feedback_digest.py → ~/AppData/Local/hermes/scripts/morning_digest.py)
2. ~Hook in the game engine (TOOLS execution loop)~ ✅ DONE — ToolExecutor + AstGate wired in engine/; §8 [DONE]
3. ~Doors: open-on-Enter, no auto-close~ ✅ DONE — exitRoom no-closeDoor (Player.java; ec0ef46)
4. ~Per-day chat logs → private GitHub repo~ ✅ DONE — mindpalace-sync.sh push path (#69)
5. SIMS1337 parity: ModelRouter + LoRA + voting schema + FOW gate
6. Code editor: 20-language toggle + LoRA + KG nodes
7. ~Memory/HDD fencing~ ✅ DONE — ModelScheduler fences (§8)
8. ~Morning email digest~ ✅ DONE — crond 850b399c206e
9. ~Windows installer (Phase H)~ ✅ DONE — java-windows-installer .exe build (#72 batch)
10. ~USB backup~ ✅ DONE — backup-to-usb.sh (§11)
11. Multiplayer / outside world (Phase F/G)
