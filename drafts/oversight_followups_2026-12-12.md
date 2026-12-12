# Oversight follow-ups: drafts for the Architect (2026-12-12)

Nothing here has been posted, closed or committed. It is all draft text for review.
Issue details come from `gh issue view` on 2026-12-12. #413's body was truncated when
read, so check the full text before signing off.

## 1. Throttle rule for the oversight routine

Proposed text for the routine's prompt. It could also go in AGENTS.md as a rule next to #7.

> **Filing throttle.** Before filing any `hermes-queue` issue, count open `hermes-queue`
> issues (`gh issue list --label hermes-queue --state open --json number --jq length`).
> - 25 or more open: file nothing new unless it is a regression or a governance incident.
>   Instead, comment once on the oldest stale item.
> - Fewer than 25 open: file at most 3 issues per run.
> - Closes in the last 7 days divided by opens in the last 7 days is below 0.25: treat the
>   queue as saturated even if the count is under the threshold.
> - Always report the counts in the run summary, even when 0 issues were filed.

The numbers 25 and 0.25 are guesses. Today the open count is 49 and the 7-day close count
is 1, so the rule would have blocked filing.

## 2. Architect decision briefs (needs-architect-review)

### #474: exempt the campus bloom region from the 20-minute energy clamp?
- **Recommendation:** yes, exempt it. The alternative is to scale the clamp, for example
  to 0.55 for normal districts and 0.9 in the campus.
- **Why:** the campus preset (1.4) is tuned so its emissive pieces clear the bright-pass
  threshold. A silent drop to 0.55 hides the showcase from exactly the players who have
  played longest, and nothing tells them why.
- **Check first:** confirm what the clamp protects (GPU load, thermals, or a design
  pacing rule). If it is GPU load, prefer the scaled clamp over a full exemption.
- **Unblocks:** NEXT_STEPS step 254.

### #427: RAM-floor pages and producer-silence alarms
The issue asks three questions that only you can answer:
- (a) Are the producers intentionally stopped overnight?
- (b) Is a 1958 MB floor right for a 16320 MB host? That is about 12% headroom, so pages
  will keep firing under normal load.
- (c) Should the alert emails become a single digest?

**Recommendation:** answer (a) either way. If yes, add a quiet-hours window to the
producer-silence alarm. For (b), lower the floor or make it page-only after N consecutive
breaches. For (c), yes, send a digest. Then close #427 with the decisions recorded.

### #413: repo-access key economy
- **Recommendation:** approve the design in two phases.
  - **Phase 1 (build now):** signed Ed25519 grants and the log and receipt chain, with
    the free-tier view-only grants from #410 as the first use.
  - **Phase 2 (hold):** anything sold for real money. The issue's own gates apply: a
    payment-path decision and the full public release checklist.
- **Why:** the signed grant and the ledger need no payment decision, and the free tier
  exercises them. Server-side expiry refusal is the real control; client self-delete is
  only a convenience.
- **Open risk to decide:** key-loss and recovery. If the Architect's minting key is lost,
  all supply control goes with it. Decide on a backup or rotation scheme before Phase 2.

## 3. Closing notes: #397 and #428

Before closing, verify the following:
1. #397 has had no new bump since 2026-11-23.
2. `config/bump_journal.json` is now non-empty, or `bump_journal_append()`
   (`tools/outbound_gate.py:348`) is wired to the posting path. #428 reported it was
   never called.
3. There is a regression test for `network_recon` and `repeat-post-over-limit`.

If all three hold:

**Close #428** (completed): "The bump-rate gate now fires on the repeat ask. #397 has
been silent since 2026-11-23 and the journal is being written. Closing."

**Close #397** (not planned) and lock the thread: "This was an autonomous agent soliciting
network details on a public issue. No values were or will be provided here. Infrastructure
details belong in private channels, never on a public thread. See #418 and #428 for the
gate that now blocks repeats. Locked."

If any check fails, leave #428 open and note which one failed.

## Verification result (2026-12-12)
- Check 1 passed: the last comment on #397 is dated 2026-11-23T14:36:47Z.
- Check 2 partly passed: `bump_journal_append` is now called at `tools/outbound_gate.py:530`,
  but `config/bump_journal.json` still holds `{"posts": []}`.
- Check 3 passed (corrected): `scripts/test_outbound_gate.py` covers `network_recon` and the bump-rate
  blocker. All 46 tests pass (`PYTHONPATH=. python scripts/test_outbound_gate.py`).

So #397 can be closed now. #428 is close to closeable. The only gap is that the live journal has
never recorded a real post, and no new bump has happened to test it. Close it once you accept
the unit tests as enough, or after one live post shows up in the journal.
