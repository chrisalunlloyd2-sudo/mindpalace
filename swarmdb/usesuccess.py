"""Use-success weighting for triangulation voters: a voter's weight is its precision in the region where it is asked.

    ledger = UseLedger()
    ledger.record("trigram", "region-a", success=True)          # one use: the voter fired, the outcome is known
    ledger.weight("trigram", "region-a")                        # (hits + 1) / (fires + 2): precision with a mild prior
    answer, score, tied = decide(votes, ledger.weight_for("region-a"), tau)   # weighted agreement
    answer = decide_flat(votes, k=2)                            # the flat rule it is compared against

A use is a SUCCESS when the voter was right for that use OR the meaning gate scores it at 0.7 or more. The meaning gate is the
existing one (0.35 stability + 0.25 compression + 0.25 predictive + 0.15 (1 - integration cost), promote at 0.7); this module
only restates its arithmetic so the same number doubles as the success scale. No other scoring machinery lives here.

The ledger keeps counts only (voter, region, fires, hits). It never holds the text a voter looked at.
"""
import json
import math
from pathlib import Path

W_STABILITY, W_COMPRESSION, W_PREDICTIVE, W_INTEGRATION = 0.35, 0.25, 0.25, 0.15
PROMOTE = 0.7
PRIOR_HITS, PRIOR_FIRES = 1, 2  # weight of a voter never used in a region: 1/2


def _unit(x):
    x = float(x)
    return 0.0 if x != x else min(1.0, max(0.0, x))


def meaning_score(stability, compression, predictive, integration_cost):
    """The meaning gate: 0.35 stability + 0.25 compression + 0.25 predictive + 0.15 (1 - integration cost), each input clamped to [0, 1]."""
    return (W_STABILITY * _unit(stability) + W_COMPRESSION * _unit(compression) + W_PREDICTIVE * _unit(predictive)
            + W_INTEGRATION * (1.0 - _unit(integration_cost)))


def is_success(correct, meaning, promote=PROMOTE):
    """Right for this use, or the meaning gate promotes it."""
    return bool(correct) or float(meaning) >= promote


class UseLedger:
    """Per (voter, region) fires and hits. weight = (hits + PRIOR_HITS) / (fires + PRIOR_FIRES); raw precision = hits / fires."""

    def __init__(self, prior_hits=PRIOR_HITS, prior_fires=PRIOR_FIRES):
        self.prior_hits, self.prior_fires = prior_hits, prior_fires
        self.fires, self.hits = {}, {}

    def record(self, voter, region, success):
        k = (voter, region)
        self.fires[k] = self.fires.get(k, 0) + 1
        if success:
            self.hits[k] = self.hits.get(k, 0) + 1

    def weight(self, voter, region):
        k = (voter, region)
        return (self.hits.get(k, 0) + self.prior_hits) / (self.fires.get(k, 0) + self.prior_fires)

    def precision(self, voter, region):
        """hits / fires, or None before the voter has fired in the region."""
        f = self.fires.get((voter, region), 0)
        return None if f == 0 else self.hits.get((voter, region), 0) / f

    def uses(self, voter, region):
        return self.fires.get((voter, region), 0)

    def weight_for(self, region):
        """-> callable(voter) giving that voter's weight in `region`."""
        return lambda voter: self.weight(voter, region)

    def copy(self):
        c = UseLedger(self.prior_hits, self.prior_fires)
        c.fires, c.hits = dict(self.fires), dict(self.hits)
        return c

    def table(self):
        """Counts only: one row per (voter, region) that has fired."""
        return [{"voter": v, "region": r, "fires": n, "hits": self.hits.get((v, r), 0),
                 "weight": round(self.weight(v, r), 4)} for (v, r), n in sorted(self.fires.items(), key=lambda kv: str(kv[0]))]

    def save(self, path):
        Path(path).write_text(json.dumps({"prior": [self.prior_hits, self.prior_fires], "rows": [
            [v, r, n, self.hits.get((v, r), 0)] for (v, r), n in sorted(self.fires.items(), key=lambda kv: str(kv[0]))]}), encoding="utf-8")

    def _load(cls, path):
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        led = cls(*d.get("prior", [PRIOR_HITS, PRIOR_FIRES]))
        for v, r, n, h in d.get("rows", []):
            led.fires[(v, r)], led.hits[(v, r)] = int(n), int(h)
        return led

    load = classmethod(_load)      # UseLedger.load(path)


def tally(votes, weight_of):
    """votes: {voter: candidate or None}. -> {candidate: summed weight of the voters that put it forward}."""
    out = {}
    for voter, cand in votes.items():
        if cand is not None:
            out[cand] = out.get(cand, 0.0) + weight_of(voter)
    return out


def decide(votes, weight_of, tau):
    """Weighted agreement. -> (answer or None, best score, tied). A tie at the top, or a best score under tau, is no answer."""
    scores = tally(votes, weight_of)
    if not scores:
        return None, 0.0, False
    best = max(scores.values())
    leaders = [c for c, s in scores.items() if s == best]
    if len(leaders) > 1:
        return None, best, True
    return (leaders[0] if best >= tau else None), best, False


def decide_flat(votes, k=2):
    """The flat rule: answer only when at least k voters put forward the same candidate and no other candidate has as many."""
    counts = {}
    for cand in votes.values():
        if cand is not None:
            counts[cand] = counts.get(cand, 0) + 1
    if not counts:
        return None
    top = max(counts.values())
    leaders = [c for c, n in counts.items() if n == top]
    return leaders[0] if top >= k and len(leaders) == 1 else None


def entropy_bits(counts):
    """Shannon entropy in bits of a count mapping."""
    n = sum(counts)
    if n <= 0:
        return 0.0
    return -sum((c / n) * math.log2(c / n) for c in counts if c > 0)
