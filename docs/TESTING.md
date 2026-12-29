# Testing strategy — enterprise layer (2026-12-25)

The old suite proved *known* behaviours on *chosen* inputs. The 2026-12-25 layer
adds the strategies that find the bugs nobody wrote a test for: **property
fuzz**, **metamorphic relations**, **chaos injection**, **cross-language
contracts**, **live-artifact glitch scanning**, and **mutation testing**.

## Layers

| # | Layer | File(s) | Catches | Gate |
|---|-------|---------|---------|------|
| 1 | Unit / regression (existing) | `scripts/test_*.py` (11 files) | known behaviours | `local_ci.sh` py-tests |
| 2 | Property + seeded fuzz | `scripts/test_property_fuzz.py` (13) | totality bugs (crashes on any input), range invariants, detector soundness & specificity | py-tests |
| 3 | Metamorphic relations | `scripts/test_metamorphic.py` (10) | wrong answers nobody tabulated: suffix/position/case invariance, line renumbering, concatenation soundness, interval scaling, digest edge sensitivity | py-tests |
| 4 | Chaos / fault injection | `scripts/test_chaos.py` (9) | what happens when JSON is corrupt, files undecodable, `os.replace` fails, sqlite truncated, trees missing — must fail closed (or degrade), never crash or lie | py-tests |
| 5 | Contracts | `scripts/test_contracts.py` (7) | cross-language seams: Python weather producer ↔ Java consumer, Python guard ↔ Java `PublicChannelGuard`, every `test_*.py` wired into `local_ci.sh`, hardening gate names still present | py-tests |
| 6 | Glitch scanner | `scripts/glitch_scan.py` + `test_glitch_scan.py` (9) | known bug signatures in real artifacts: tracebacks, `SPAWN_FAILED`, broken JSONL, success-rows without a card, NaN/Infinity, runaway repeated lines | `glitch-scan` step + py-tests |
| 7 | Mutation testing | `scripts/mutation_harness.py` + `test_mutation_harness.py` (5) | tests that *pass* while the code is wrong: AST mutants (compare flip, and↔or, True↔False) of the Python gates, each run against its own test file in a temp copy | opt-in (see below) |
| 8 | Java side | `--selftest` (104) + `SimsHardening100` (187 cases) | game logic, world, guards | local_ci + deploy watchdog |

## Novel strategies (why they add signal)

- **Seeded fuzz** — generators are deterministic (`SEED=20261225`, per-tag RNG);
  a failure message carries its iteration index. Tests assert *properties*:
  never raises, values in range, detectors fire on generated positives and stay
  silent on generated word-salad.
- **Metamorphic testing** — no golden answer needed: `scan_body(text + "\nThanks")`
  must equal `scan_body(text)`; doubling the weather interval must halve the
  rate until the clamp; prefixing blank lines must shift line numbers and
  nothing else; `chunk_digest` is path-invariant and sensitive to first/last
  byte (and a middle flip is documented as *not* detected — characterization,
  not a promise).
- **Chaos** — the fault is injected (corrupt file, failing `os.replace`, zeroed
  sqlite) and the assertion is the *contract*: fail closed, keep old content,
  leave no temp file, record the error.
- **Contracts** — the seam tests: `test_every_test_file_is_wired_into_local_ci`
  makes an orphaned test file impossible; `test_private_repo_rule_identical_on
  _both_sides` stops Python and Java guards from drifting apart.
- **Glitch scan** — the live system already writes evidence (reports, JSONL
  ledgers, console logs). The scanner turns it into findings. `.md` is prose
  (dream reports naming a check are not glitches) — signatures apply to
  artifacts only.
- **Mutation score** — measures whether the tests would *notice* a bug. Every
  survivor names a blind spot (`--json` lists op + node idx).

## Running

```bash
# full Python gate (local_ci does the same list + secret/glitch sweeps)
python -m pytest -q scripts/test_card_hygiene.py scripts/test_check_model_pins.py \
  scripts/test_check_ollama_capacity.py scripts/test_ollama_loads.py scripts/test_slot_watch.py scripts/test_gate_cert.py scripts/test_claude_commit_watch.py \
  scripts/test_outbound_gate.py scripts/test_extend_changelog.py scripts/test_weather_pull.py \
  scripts/test_usb_restore_test.py scripts/test_secret_sweep.py scripts/test_property_fuzz.py \
  scripts/test_metamorphic.py scripts/test_chaos.py scripts/test_contracts.py \
  scripts/test_glitch_scan.py scripts/test_mutation_harness.py

# glitch scan on live artifacts (exit 1 on findings)
python scripts/glitch_scan.py reports logs

# mutation score (opt-in; ~1-2 min; runs in a temp copy, never the live tree)
python scripts/mutation_harness.py --max-per-module 4
```

## Rules for new tests

1. Deterministic: seeded RNGs, fixed `now`/`ts`, temp dirs only.
2. Assert contracts and invariants, not incidental strings.
3. Never write the live tree; the mutation harness copies into `TemporaryDirectory`.
4. A new `scripts/test_*.py` must be added to `local_ci.sh` — the contract test enforces it.
5. Found a real bug while writing a test? Fix the product, keep the test as the proof.

## Mutation score (2026-12-25, `--max-per-module 10`)

Measured on the Python gates; the suite is deterministic and offline.

| Module | Killed | Score | Note |
| --- | --- | --- | --- |
| `scripts/secret_sweep.py` | 10/10 | **1.0** | |
| `tools/outbound_gate.py` | 10/10 | **1.0** | fixed `+/=` substring bug + 8 boundary tests |
| `scripts/usb_restore_test.py` | 10/10 | **1.0** | chunk / 64 MiB / sample-count boundaries |
| `scripts/card_hygiene.py` | 10/10 | **1.0** | retry-count boundaries + non-ASCII literal |
| `scripts/extend_changelog.py` | 10/10 | **1.0** | git() raises; EXCLUDE beats NOTABLE; fix/perf under Fixed |
| `scripts/glitch_scan.py` | 10/10 | **1.0** | `_ok_without_card` non-dict / missing key / nullish error |
| `scripts/check_model_pins.py` | 10/10 | **1.0** | ollama_list text+capture flags; returncode; :latest edges |
| `scripts/check_ollama_capacity.py` | 10/10 | **1.0** | api_alive, serve_processes filters, _host_matches |
| `scripts/evidence_checker.py` | 10/10 | **1.0** | strict default, status gating, blank fields, commit shape |
| `scripts/glitch_watch.py` | 10/10 | **1.0** | incremental watchdog: baseline/offset/rotation/repeat state |
| `scripts/claude_commit_watch.py` | 10/10 | **1.0** | 12-27: 32 tests already kill all sampled mutants |
| `scripts/weather_pull.py` | 8/10 | **0.8** | 2 survivors are **equivalent mutants** (L121 `v == v and v > 0`: every flipped variant maps to the same intensity through `max(WET_FLOOR, min(1.0, rate/…))`) |

Twelve targets, 120 mutants, **118 killed (0.983)** (12th target 12-27: claude_commit_watch 10/10). `run_target` now runs a
**baseline** on the unmutated temp copy first and refuses to score a target
whose tests fail there (`BASELINE FAILED in temp copy — not scored`), so a
collection error can no longer masquerade as 10/10.

What the first sweep found and what the new boundary tests pin:

- **A real gate bug**: `_entropy_tokens` tested `"+/=" not in tok` — a *substring* check, so a lowercase+digit token containing only `+`, `/` or `=` slipped past the case requirement. Now `not any(c in tok for c in "+/=")`.
- **`outbound_gate`**: exact `MAX_BODY_CHARS`, `MAX_SUBJECT_CHARS`, `MAX_RECIPIENTS`, `_redact` cut at `keep*2+3`, `MIN_TOKEN_ENTROPY` equality (monkeypatched), token case/symbol combos.
- **`usb_restore_test`**: `chunk_digest` at exactly one CHUNK, a file of exactly 64 MiB still checked, a `quick_check` non-ok row honoured, `sample_restore` ignores zero-byte files, picks exactly `SAMPLE_N` (stops after the first dir).
- **`card_hygiene`**: `retry_count` 0 valid, `max_retries` 0 valid, negatives rejected, `ensure_ascii=False` keeps `é` literal.
- **`weather_pull`**: `interval == 0.0` (string `"0.0"`) and negative interval use the 4.0 fallback instead of dividing by it.
- **`mutation_harness.py`**: survivor reports now name the real source **line** (`L114 > -> >=`), not the pre-order node index; baseline gate added.
- **Round 2 (10 targets)**: `extend_changelog` 0.7, `glitch_scan` 0.7, `check_model_pins` 0.5, `check_ollama_capacity` **0.0**, `evidence_checker` **0.0** — every survivor was an untested path (git error, EXCLUDE/NOTABLE overlap, `serve_processes` name filter, `_host_matches` precedence, `strict` default, `_field`) and is now pinned; `scripts/test_evidence_checker.py` is new and wired into `local_ci.sh`.

## Live glitch watch (2026-12-26)

`scripts/glitch_watch.py` turns `glitch_scan` into a running watchdog: it scans only the bytes
APPENDED since the last run (byte-offset state in `~/.mindpalace/glitch_watch_state.json`), so the
181 historical hits in `logs/live-relaunch.out` are a baseline, not noise. First sight of a file
is a silent baseline; a shrunk file restarts at 0; a trailing partial line waits for its newline;
`LineScanner` state (prev/run) is carried across chunks so a 40x repeat split over two runs still
fires. `.json` files report a parse break once (and again only if it re-breaks); jsonl rows are
scanned incrementally. Silent when clean, one line per NEW finding + SUMMARY when not, exit 0/1/2.

Wired: cron `9c89a5da292d` (30 m, no_agent, `glitch_watch_cron.py`) over `reports/ logs/`; tests
`scripts/test_glitch_watch.py` (10) are in `local_ci.sh`, the module is the 11th mutation target.**12-27 harness fixes** (found by the weekly mutation-drift watchdog): (a) `_copy_python_tree` now also copies `scripts/hooks/` — `test_secret_sweep`'s git/hook tests (`CommitSweepTests`, 15 tests, ~6 min: 12-32 s each) need `pre-push` in the temp tree, without it the baseline gate failed and secret_sweep could not be scored; (b) the baseline pytest run is wrapped in try/TimeoutExpired (`baseline timed out after Ns`, baseline_failed) instead of crashing the harness; (c) `TARGET_LIMITS = {'scripts/secret_sweep.py': {'timeout': 900}}` + default per-mutant timeout 180→300 s. secret_sweep is still 10/10 but is skipped in the weekly rotation (too slow per run).


