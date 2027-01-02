"""Triangulation of three next-word voters, flat versus weighted by use success.

Three voters look at the same position in a message and each puts forward at most one next word:

    trigram        the two words just before (exact pair)
    skip-bigram    the word two back, skipping the one just before
    window-table   every word in the last few, each pointing at the words that tend to follow it within a window

    tri = Triangulator({"trigram": TrigramVoter(), "skip": SkipBigramVoter(), "window": WindowTableVoter()}, ledgers)
    tri.fit(train_messages)                     # messages are lists of word ids; fitted tables are counts, never text
    step = tri.step(message, i, region, truth)  # votes, the flat answer, the weighted answer, and the ledgers updated

The flat rule answers when two voters agree. The weighted rule answers when the agreeing voters' region weights sum to tau. Each
ledger variant keeps its own weights: "meaning" counts a use as a success when the voter was right OR the meaning gate scores it
0.7 or more (the rule being measured); "correct" counts only right answers (the control that shows what the meaning clause adds).

Meaning inputs per use, all from things the voter already holds, no new scoring machinery:
  stability         the share of the voter's evidence that sits on its answer
  compression       1 - entropy of that evidence / log2(support + 1): how far from spread-out the evidence is
  predictive        1 when the answer was right for this use, else 0
  integration cost  the share of the other firing voters that put forward a different word
"""
import math
from collections import namedtuple

from . import usesuccess as US

POOL = "*"
Vote = namedtuple("Vote", "cand n stability compression")
Step = namedtuple("Step", "truth votes flat weighted")  # weighted: {variant: (cand, score, tied)}


def _settle(counts):
    """{word: count} -> (answer, support, stability, compression); ties go to the smaller word id."""
    n = sum(counts.values())
    best = min(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    h = US.entropy_bits(counts.values())
    return best[0], n, best[1] / n, 1.0 - h / math.log2(n + 1)


class _ContextVoter:
    """One exact context -> next word table."""

    def __init__(self):
        self.raw, self.best = {}, {}

    def ctx(self, seq, i):  # pragma: no cover - overridden
        raise NotImplementedError

    def fit(self, messages):
        raw = self.raw
        for seq in messages:
            for i in range(2, len(seq)):
                c = self.ctx(seq, i)
                d = raw.get(c)
                if d is None:
                    raw[c] = {seq[i]: 1}
                else:
                    d[seq[i]] = d.get(seq[i], 0) + 1
        self.best = {c: Vote(*_settle(d)) for c, d in raw.items()}
        self.raw = {}
        return self

    def vote(self, seq, i):
        return self.best.get(self.ctx(seq, i)) if i >= 2 else None

    def size(self):
        return len(self.best)


class TrigramVoter(_ContextVoter):
    def ctx(self, seq, i):
        return (seq[i - 2], seq[i - 1])


class SkipBigramVoter(_ContextVoter):
    def ctx(self, seq, i):
        return seq[i - 2]


class WindowTableVoter:
    """For each word a: how often b appears within `window` positions after it. A vote sums those shares over the last `window` words."""

    def __init__(self, window=4, topk=8):
        self.window, self.topk = window, topk
        self.raw, self.table = {}, {}

    def fit(self, messages):
        raw, w = self.raw, self.window
        for seq in messages:
            for j in range(1, len(seq)):
                b = seq[j]
                for a in seq[max(0, j - w):j]:
                    d = raw.get(a)
                    if d is None:
                        raw[a] = {b: 1}
                    else:
                        d[b] = d.get(b, 0) + 1
        for a, d in raw.items():
            tot = sum(d.values())
            top = sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[:self.topk]
            self.table[a] = [(b, c / tot) for b, c in top]
        self.raw = {}
        return self

    def vote(self, seq, i):
        scores = {}
        for a in seq[max(0, i - self.window):i]:
            for b, p in self.table.get(a, ()):
                scores[b] = scores.get(b, 0.0) + p
        if not scores:
            return None
        total = sum(scores.values())
        best = min(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        h = -sum((s / total) * math.log2(s / total) for s in scores.values())
        return Vote(best[0], len(scores), best[1] / total, 1.0 - h / math.log2(len(scores) + 1))

    def size(self):
        return len(self.table)


def _pooled(spec):
    return len(spec) > 2 and bool(spec[2])


def integration_cost(name, votes):
    """Share of the OTHER firing voters whose word differs from this voter's. 0 when it fired alone."""
    mine = votes[name].cand
    others = [v.cand for n, v in votes.items() if n != name and v is not None]
    return 0.0 if not others else sum(1 for c in others if c != mine) / len(others)


class Triangulator:
    """voters: {name: voter}; ledgers: {variant: (UseLedger, use_meaning) or (UseLedger, use_meaning, pooled)}; tamper: optional
    callable(name, region, vote) -> vote used by the weakening check to degrade one voter in one region only. A pooled ledger
    keeps one weight per voter for all regions (the ablation that shows what the per-region part adds)."""

    def __init__(self, voters, ledgers=None, tamper=None):
        self.voters = dict(voters)
        self.ledgers = ledgers if ledgers is not None else {"meaning": (US.UseLedger(), True), "correct": (US.UseLedger(), False)}
        self.tamper = tamper

    def fit(self, messages):
        for v in self.voters.values():
            v.fit(messages)
        return self

    def cast(self, seq, i, region):
        votes = {}
        for name, v in self.voters.items():
            vote = v.vote(seq, i)
            if self.tamper is not None:
                vote = self.tamper(name, region, vote)
            votes[name] = vote
        return votes

    def step(self, seq, i, region, truth=None, learn=True):
        votes = self.cast(seq, i, region)
        cands = {n: (v.cand if v is not None else None) for n, v in votes.items()}
        flat = US.decide_flat(cands)
        weighted = {name: US.decide(cands, led.weight_for(POOL if _pooled(spec) else region), 0.0)
                    for name, spec in self.ledgers.items() for led in [spec[0]]}
        if learn and truth is not None:
            for name, v in votes.items():
                if v is None:
                    continue
                correct = v.cand == truth
                meaning = US.meaning_score(v.stability, v.compression, 1.0 if correct else 0.0, integration_cost(name, votes))
                for spec in self.ledgers.values():
                    led, use_meaning = spec[0], spec[1]
                    led.record(name, POOL if _pooled(spec) else region, US.is_success(correct, meaning) if use_meaning else correct)
        return Step(truth, votes, flat, weighted)


def positions(messages, regions, start=2):
    """Yield (region, message, i, truth) for every word position from `start` on."""
    for seq, region in zip(messages, regions):
        for i in range(start, len(seq)):
            yield region, seq, i, seq[i]
