# swarmdb: multi-store proving ground

Design-only description of the `swarmdb` package. Nothing here is wired to a live service: it is the proving ground for a
region-tagged, multi-store memory layer, with every rule held in an editable file so it can be reconciled without touching code.

## Layout

| Piece | Files | What it proves |
| --- | --- | --- |
| Record envelope + region vocabulary | `schema.py`, `record.schema.json`, `fixtures/regions.jsonl` | every record carries id, ts, regions, source (weight where the store uses it); a record missing any is rejected |
| Six stores | `stores.py`, `stores.json` | one SQLite file per store, same envelope, integrity and quick checks pass, writes need a token |
| Never fully locked | `guard.py`, `hammer.py` | WAL, busy timeout, short `BEGIN IMMEDIATE` transactions, slow holders named, exclusive SQL only inside an announced window |
| Decay and prune | `rememberwhen.py`, `decay.json` | `w(t) = w0 * 0.5^(age / half_life)` per class, refresh on access, floor prune, hard cap evicts lowest first |
| Dispenser | `dispenser.py`, `dispenser.json` | context -> region codes -> one ranked packet under a fixed token budget; the only door to the stores; every call logged |
| Roster | `roster.py`, `roster.schema.json`, `fixtures/roster.jsonl` | one JSONL record per agent: lane, stores it may read or deposit to, regions, status |
| dbwarden | `dbwarden.py` | integrity, dated snapshots, restore drill, lock audit, checkpoints, rotation by moving, quarantine by moving, heal from the newest verified snapshot |
| Probe | `probe.py`, `probe.json` | a slow store is flagged before it is down |
| Proof runs | `proof.py` | scratch-only runs that print the numbers |

Rule files (`*.json`) and sample records (`*.jsonl`) sit beside the code in the package folders. The fixtures are generic. A real vocabulary and roster live outside the repository and are selected with the
`SWARMDB_DATA` environment variable; without it the tests use the fixtures and say so when a check is skipped.

## Running

Each `test_swarmdb_*` module is a plain unittest module (schema, stores, wal, decay, roster, dispenser, dbwarden, probe).
Run them from the repository root with `python -m unittest <module>`. Independent modules own disjoint files, so they can
run in parallel processes.

## Picks (each lives in an editable file; reconcile by editing that file)

The design brief for this work was not available to the author; these choices were made from the task statement and are
listed so they can be corrected cheaply.

| Pick | Where it lives |
| --- | --- |
| `ts` is integer epoch seconds (UTC); the region field is `regions` (a list of 1 to 8 unique codes) | `record.schema.json` |
| Weight is required for two stores, optional for two, absent for two | `stores.json` |
| Unknown fields are rejected; `meta` is a strict object | `record.schema.json` |
| Region fit is the Jaccard overlap of query regions and record regions; recency half-life is 7 days | `dispenser.json` |
| Token estimate is `ceil(chars / 4)`; default budget 800 tokens; bodies for the top 3 hits only | `dispenser.json` |
| A context that matches no region returns an empty packet | `dispenser.py` |
| The dispenser stamps `source` with the depositor and rejects a spoofed source | `dispenser.py` |
| Re-access resets `last_access`, so the weight returns to `w0`; ties evict the oldest access first, then by id | `rememberwhen.py` |
| Pruned and evicted entries are deleted by design and logged; snapshots, parked files and quarantined files are never deleted | `rememberwhen.py`, `dbwarden.py` |
| Action log rows: who is `source`, the verb is `kind`, `meta` carries store, count, ok, detail | `actionlog.py` |
| Region classes, half-lives, floor and cap | `decay.json` |
| Probe thresholds: slow at read p95 50 ms or slot 100 ms, down at the 5000 ms busy timeout | `probe.json` |

## What is not proven

* Behaviour on a machine other than the one the numbers were taken on (the disk was saturated, so commit times are pessimistic).
* Thread-mode hammer numbers are inflated by the interpreter lock; process mode is the authoritative one.
* No live store, service or agent is connected to any of this.
