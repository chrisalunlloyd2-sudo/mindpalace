# swarmdb: multi-store proving ground

Design-only description of the `swarmdb` package. Nothing here is wired to a live service: it is the proving ground for a
region-tagged, multi-store memory layer, with every rule held in an editable file so it can be reconciled without touching code.

## Layout

| Piece | Files | What it proves |
| --- | --- | --- |
| Record envelope + region vocabulary | `schema.py`, `record.schema.json`, `fixtures/regions.jsonl` | every record carries id, ts, regions, source (weight where the store uses it, a correlation id where the store requires one); a record missing any is rejected |
| Six stores | `stores.py`, `stores.json` | one SQLite file per store, same envelope, integrity and quick checks pass, writes need a token, `synchronous=FULL` (durability wins), one commit per batch of up to 200 |
| Registry | `registry.py`, `fixtures/registry.jsonl` | one entry per store: relative local path, schema version, tailnet address (a plain field in the file, empty until filed); nothing in the code names a node |
| Never fully locked | `guard.py`, `hammer.py` | WAL, busy timeout, short `BEGIN IMMEDIATE` transactions, slow holders named, exclusive SQL only inside an announced window |
| Decay and prune | `rememberwhen.py`, `decay.json` | `w(t) = w0 * 0.5^(age / half_life)` per class, refresh on access, floor prune, hard cap evicts lowest first |
| Dispenser | `dispenser.py`, `dispenser.json` | context -> region codes -> one ranked packet (at most 20 headers inside 600 tokens); the only door to the stores; every call logged with a correlation id and the ids it showed; an agent sees only its own regions; a body is one physical line, so it can never start a line that looks like a header |
| Roster | `roster.py`, `roster.schema.json`, `fixtures/roster.jsonl` | one JSONL record per agent: lane, stores it may read or deposit to, regions, status, plus classification (llm or deterministic), stage, cadence, state inputs and perspective |
| dbwarden | `dbwarden.py` | integrity, dated snapshots, restore drill and its age, lock audit, size caps, schema-version audit, rememberwhen prune, region-vocabulary audit, checkpoints, rotation and quarantine by moving, heal from the newest verified snapshot, patrol that pages on a down store; one correlation chain per call |
| Probe | `probe.py`, `probe.json` | a slow store is flagged before it is down, with a limit per store (250 ms write slot for the four stores written in batches, 750 ms for the two written one record at a time, read p95 100 ms for all, down at the 5000 ms busy timeout); an unreadable file is down, never a crash |
| Action-log outbox | `stores.py` (`outbox_*`), `dispenser.py`, `dispenser.json` | a deposit's log row is written inside the deposit's own commit (one fsync, `synchronous=FULL` kept) and drained to the action log in batches of up to 200 per commit; a crash loses nothing and writes nothing twice |
| Action-log group commit | `actionlog.py` (`GroupSink`), `dispenser.py`, `dispenser.json` (`group_commit_rows`) | the action-log rows that have no write to ride on (a dispense, a denial, a maintenance step) are committed in groups: the caller that finds no commit running commits its own row with every row that arrived meanwhile (up to 200 a commit) and each call returns only after its own row is committed, so nothing is buffered past a return and `synchronous=FULL` is kept; a batch that fails is retried row by row so one bad row fails only its own caller |
| Shared connections under load | `dispenser.py` (`_slock`), `test_swarmdb_mixedload.py` | the dispenser shares one connection per store between threads, and every use of it (a deposit, a batch deposit, a dispense read, the outbox drain) holds that store's re-entrant lock; lock order is connection, store lock, action-store writer lock. A mixed load of 4 dispensing, 3 depositing, 1 batch-depositing and 3 reading threads on one dispenser with group commit finishes every call, logs every deposit and dispense exactly once, shows no lock error and keeps `synchronous=FULL`; the first run (before the lock) lost 6 of 24 deposits to crossed transactions |
| Nightly restore drill | `dbwarden.py` (`nightly_drill`), `nightly.py` | one command snapshots every store, restores each into a throwaway scratch folder and proves it, parks old snapshots by moving, prints the age in hours of the oldest passing drill, and pages on a failed, overdue or never-run store |
| Use-success ledger and triangulation | `usesuccess.py`, `triangulate.py` | per-use, per-region precision (hits over fires) for three voters (trigram, skip-bigram, window co-occurrence); success is right-for-this-use or a meaning score of 0.7 or more on the existing four-term scale; the weighted vote is measured head to head against the flat two-must-agree rule on accuracy when answering and on coverage, on a chronological and a random split |
| Elicited-action classes | `elicit.py` | observations are classed by the action they elicit (approach, avoid, choose-one) and scored per region by use success; the avoid class refuses a repeat of an attempt that already failed (a three-state fail-open ledger, the advisory twin never refuses); `LiveRefusal` is the read-only link that lets that gate read a ledger kept elsewhere: it asks, never writes, fails open on any error, timeout, empty ledger or unusable answer, and passes on only the state, the allowed flag and the count held; measured against the match / nudge / split geometry rule on accuracy when answering, coverage and repeat mistakes |
| Proof runs | `proof.py` | scratch-only runs that print the numbers: stores, drill, packet, stalls, growth, sizes; `spot` dispenses one packet for a named region and prints its header lines only, with a check that every header carries the region (exit 0 fit, 1 not, 2 unknown region) |

Rule files (`*.json`) and sample records (`*.jsonl`) sit beside the code in the package folders. The fixtures are generic. A real vocabulary, roster and registry live outside the repository and are selected with the
`SWARMDB_DATA` environment variable; without it the tests use the fixtures and say so when a check is skipped.

## Running

Each `test_swarmdb_*` module is a plain unittest module (schema, stores, wal, decay, roster, dispenser, dbwarden, probe, registry, usesuccess, elicit, groupcommit, spot, mixedload).
Run them from the repository root with `python -m unittest <module>`. Independent modules own disjoint files, so they can
run in parallel processes. With `synchronous=FULL` every commit is a disk flush (about 60 ms on the loaded disk the numbers were
taken on), so tests that are not about durability skip the flush on their own connection and the durability tests do not.
The bounded hammer tests rerun once, loudly, when a writer waited the whole busy timeout (a stalled disk flush); a locking bug fails both runs.

## Spec reconciliation (2026-12-29)

The store table and the stages/cycles component arrived inline after the first build. Each early pick was re-derived against it:
**changed** (the spec said otherwise or more), **proven** (the spec text settles it, no change needed), **kept** (the spec is silent, the pick stays and stays editable).

| # | Pick | Verdict | Spec source and what changed |
| --- | --- | --- | --- |
| 1 | `ts` is integer epoch seconds | kept | the field is required; its format is not stated |
| 2 | the field is `regions`, a list of 1 to 8 unique codes | proven | "region codes" is a list; the bound of 8 stays a pick |
| 3 | the vocabulary is eight fixed codes | changed | the eight words are the spec's; the vocabulary is now also stored as records in the gemstore (kind `region`), seeded through the dispenser, audited by dbwarden, never dispensed as a gem |
| 4 | weight policy per store | kept | "weight where used"; which stores use it is not stated |
| 5 | unknown fields rejected | kept | not stated |
| 6 | what each store holds, and how it is queried | changed | the spec states all six: the holds text was rewritten; script records are indexed by name, purpose and language; seals and failures answer "proven or failed"; gems carry preferences, procedures and decisions |
| 7 | rank by weight x recency x region fit | proven | the product form is the spec's; Jaccard as the fit measure stays a pick |
| 8 | recency half-life 7 days, default weight 0.5 | kept | not stated |
| 9 | one header per record, body for the top hits, a fixed token budget | changed | structure proven; the numbers were measured: a header is about 69 characters, top-20 is 496-533 tokens, so at most 20 headers inside 600 tokens (was 800 and 36 headers); the body cap is 160 characters (was 320): the worst case, every id long, shows 16 headers instead of 12 with the 600 token budget and the 20 header cap untouched (headers 431 tokens, whole packet 583) |
| 10 | no region match gives an empty packet | kept | not stated |
| 11 | the dispenser stamps source, a spoofed source is denied | proven | "stamps ts/source/regions/weight, one door, no agent writes a store directly"; denial of a spoof is the strict reading, kept |
| 12 | decay classes, floor, hard cap | proven | per-class half-life, floor prune, lowest weight falls off first, size constant after the cap are the spec's; the class names and values stay picks |
| 13 | re-access refreshes to `w0` | proven | "re-access refreshes"; the tie-break (oldest access, then id) stays a pick |
| 14 | the action record | changed | the spec asks for correlation ids, who, what, when, result: added `corr` (required in the action store, indexed, queryable), the dispense row now names the ids it showed, and slow holders and maintenance windows join the chain of the call that caused them |
| 15 | roster: one entry per agent | proven | the seeded list in the brief is 16 names; the count is checked against a private expected file |
| 16 | roster field is `lane` | kept | the spec names a lane or a node for each agent; the field is called `lane` |
| 17 | probe thresholds | kept | not stated; one change: an unreadable file is now reported down, not raised (the spec: unreadable = down) |
| 18 | snapshots, rotation, quarantine, heal | changed | mechanisms proven (dated, restore drill, move never delete, newest verified); added what the spec lists and was missing: size caps, schema-version audit, rememberwhen prune run by dbwarden, restore-drill age, a patrol that pages on a down store. Retention of 3 snapshots stays a pick |
| 19 | registry conventions unknown | changed | the shape is now the spec's (store, local path first, schema version, tailnet address); built as `registry.py` plus a scan that no address is written in code |

Language policy: the spec says new routing and store code is written in other languages and existing Python is carried until touched.
This package is Python and is the reference model with its proofs; the ports are separate work and are not claimed here.

## Picks still open (each lives in an editable file)

| Pick | Where it lives |
| --- | --- |
| Weight is required for two stores, optional for two, absent for two | `stores.json` |
| Region fit is the Jaccard overlap of query regions and record regions; recency half-life is 7 days | `dispenser.json` |
| Token estimate is `ceil(chars / 4)`; at most 20 headers inside 600 tokens; bodies for the top 3 hits only (measured, see above) | `dispenser.json` |
| A context that matches no region returns an empty packet | `dispenser.py` |
| Region classes, half-lives, floor 0.05 and cap 10,000 | `decay.json` |
| Pruned and evicted entries are deleted by design and logged; snapshots, parked files and quarantined files are never deleted | `rememberwhen.py`, `dbwarden.py` |
| Size caps per store (128 MiB, 16 MiB for the decaying store), warn at 80 percent | `stores.json` |
| The action log is rotated by moving at 96 MiB (75 percent of its cap, 25 percent headroom) after a verified snapshot; nothing is deleted | `stores.json`, `dbwarden.py` |
| Probe thresholds per store: write slot 250 ms (four stores) or 750 ms (the action log and the decaying store), read p95 100 ms, down at the 5000 ms busy timeout | `probe.json` |
| No store trades durability: `synchronous=FULL` on all six; group commit may batch (200 records a commit) but never turns it down | `stores.json` |
| A deposit's log row drains to the action log after 50 deposits to that store or 10 seconds | `dispenser.json` |
| Use-success promotion level 0.7, prior of one hit in two fires, class thresholds 0.8 and 0.8 with two observations of support, demotion floor 0.5 after 25 uses | `usesuccess.py`, `elicit.py` |
| A restore drill older than 36 hours is overdue | `stores.json` |
| Roster values for classification, stage, cadence, state inputs and perspective are picks unless the spec states them | the roster file |

## What is not proven

* Behaviour on a machine other than the one the numbers were taken on (the disk was saturated, so commit times are pessimistic).
* Thread-mode hammer numbers are inflated by the interpreter lock; process mode is the authoritative one.
* No live store, service or agent is connected to any of this.
* The ports to the languages the spec names (the reference implementations stay Python; the order is wrappers in Go, routing and comms in Rust functions with Fortran for the numeric and frame kernels, interfaces in Haskell, Perl and Ruby, with the existing Python carried later by a bridge that is spec-only so far).
* The triangulation and elicited-action numbers come from a local two-role model-conversation corpus used as a stand-in; they are not the numbers of the corpus the spec was written against, which was not available. The meaning-score inputs are logged proxies (top share of the voter's evidence, one minus normalised entropy, whether the answer was right, the share of other firing voters that disagree), because the scale exists only as a policy note.
* The link to the live ledger of past mistakes is built and was exercised through the owner's real adapter, but that ledger is not on the machine the numbers were taken on, and the owner's module opens its database write-capable (it creates the file and runs schema statements on every call), so a read-only live connection needs a read-only open on the owner's side first. The avoid class was run against a three-state ledger built from the stand-in corpus's own failures, not against the live ledger of past mistakes; its zero repeat mistakes holds by construction and is paid for in coverage.
* Group commit shares one fsync between callers that overlap; a lone caller still pays one commit for its row (40 commits for 40 rows in one thread), and the gain was measured on one saturated disk (3 threads: 6.1 and 5.3 calls a second off, 9.1 and 6.6 on; 6 threads: 3.3 off, 16.8 on).
* The outbox needs the dispenser to drain it; a store whose outbox is never opened again keeps its rows in its own file (nothing is lost, the action log just does not see them yet). Rotation of a store needs its handle closed by the dispenser; that is not proven live.
* The mixed load runs 11 threads in one process through one dispenser. Several dispenser processes on the same store files are covered at the store level (process-mode hammer), not through the dispenser. Its latencies (a deposit p50 0.3 to 1.0 s, a read p50 2 ms) come from a disk saturated by other jobs.
