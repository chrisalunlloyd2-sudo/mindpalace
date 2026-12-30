"""Elicited-action classes against plain distance classes, for a stream of attempts whose outcome (pass or fail) is learned afterwards.

Arm A (geometry only)   Rao distance to the nearest cell decides match / nudge / split; the cell's majority outcome is the call.
Arm B (elicited action) the same cells, but the CLASS is what the observation elicits:
                          positive   approach / do / repeat      (the cell's outcomes were passes)
                          negative   avoid / refuse              (the cell's outcomes were failures)
                          choose-one no clear elicitation        (mixed, too little history, or the region's use-success is poor) -> chooser
                        and an attempt that already failed here (exact shape in the refusal ledger) is REFUSED, not down-weighted.

Distance decides similarity; the elicited action decides the class; the use-success ledger keeps each class's score per region.

NMMT strength: RefusalLedger has three answers, never two. hit (this shape failed here: refuse), clear (consulted, holds entries,
nothing matched), unavailable (unreadable or empty: the gate cannot say clear, so it FAILS OPEN and allows). NMCT's twin,
AdvisoryLedger, answers the same three ways but only ever advises: it has no refusal.

Rao distance on two word-count distributions p, q is the Fisher-Rao geodesic 2 * arccos(sum sqrt(p_i q_i)): 0 for the same
distribution, pi for disjoint ones.
"""
import hashlib
import json
import math
import re
import threading
from pathlib import Path

from . import usesuccess as US

HIT, CLEAR, UNAVAILABLE = "hit", "clear", "unavailable"
POSITIVE, NEGATIVE, CHOOSE = "positive", "negative", "choose_one"
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[^\w\s]")
COMMENT = re.compile(r"#[^\n]*")


def featurize(text):
    """-> {token: sqrt(share)}: the unit-length square-root embedding of the token distribution (empty text -> {})."""
    counts = {}
    for t in TOKEN.findall((text or "").lower()):
        counts[t] = counts.get(t, 0) + 1
    n = sum(counts.values())
    return {t: math.sqrt(c / n) for t, c in counts.items()} if n else {}


def featurize_dense(text, dim=1024):
    """The same embedding as featurize, with tokens hashed into `dim` buckets (a numpy vector). Needs numpy; collisions blur it a little."""
    import zlib

    import numpy as np
    v = np.zeros(dim)
    for t in TOKEN.findall((text or "").lower()):
        v[zlib.crc32(t.encode("utf-8")) % dim] += 1.0
    n = v.sum()
    return np.sqrt(v / n) if n else v


def rao(a, b):
    """Fisher-Rao distance between two featurized distributions (sparse dicts or dense vectors), in [0, pi]. Either empty -> pi."""
    if isinstance(a, dict):
        if not a or not b:
            return math.pi
        if len(a) > len(b):
            a, b = b, a
        dot = sum(v * b.get(t, 0.0) for t, v in a.items())
    else:
        if not a.any() or not b.any():
            return math.pi
        dot = float(a.dot(b))
    return 2.0 * math.acos(min(1.0, max(-1.0, dot)))


def shape_of(*parts):
    """The identity of an attempt: lower-cased, comments dropped, whitespace collapsed, hashed. Same shape = same attempt."""
    norm = "\x1f".join(re.sub(r"\s+", " ", COMMENT.sub("", p or "")).strip().lower() for p in parts)
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


class RaoCells:
    """Cells hold a centre (a featurized distribution) and outcome counts. observe(): within `match` of a centre is a match, within
    `split` a nudge (the centre moves toward the observation), farther is a split (a new cell)."""

    def __init__(self, match, split):
        assert 0 < match < split
        self.match, self.split = match, split
        self.centres, self.n, self.passed, self.failed = [], [], [], []

    def nearest(self, vec):
        best, bd = None, math.pi + 1
        for i, c in enumerate(self.centres):
            d = rao(vec, c)
            if d < bd:
                best, bd = i, d
        return best, bd

    def observe(self, vec):
        """-> (cell index, action 'match'|'nudge'|'split', distance). Mutates the geometry; outcomes are added by record()."""
        i, d = self.nearest(vec)
        if i is None or d >= self.split:
            self.centres.append(dict(vec))
            self.n.append(1)
            self.passed.append(0)
            self.failed.append(0)
            return len(self.centres) - 1, "split", (d if i is not None else math.pi)
        if d < self.match:
            self.n[i] += 1
            return i, "match", d
        eta = 1.0 / (self.n[i] + 1)
        merged = {t: (1 - eta) * self.centres[i].get(t, 0.0) + eta * vec.get(t, 0.0) for t in set(self.centres[i]) | set(vec)}
        norm = math.sqrt(sum(v * v for v in merged.values())) or 1.0
        self.centres[i] = {t: v / norm for t, v in merged.items() if v / norm > 1e-4}
        self.n[i] += 1
        return i, "nudge", d

    def record(self, i, passed):
        if passed:
            self.passed[i] += 1
        else:
            self.failed[i] += 1

    def history(self, i):
        return self.passed[i], self.failed[i]

    def __len__(self):
        return len(self.centres)


class DenseCells(RaoCells):
    """RaoCells over hashed dense vectors (featurize_dense): the same match / nudge / split rule, with the nearest-centre search one
    matrix product instead of a loop. The centres live in one matrix; `centres` gives them back as a list of rows."""

    def __init__(self, match, split, dim=1024):
        super().__init__(match, split)
        import numpy as np
        self._np, self.dim, self.M = np, dim, np.zeros((256, dim))

    def _get_centres(self):
        return [self.M[i] for i in range(len(self.n))]

    def _set_centres(self, _value):  # RaoCells.__init__ assigns an empty list; the rows live in self.M
        pass

    centres = property(_get_centres, _set_centres)

    def nearest(self, vec):
        if not self.n:
            return None, math.pi + 1
        if not vec.any():
            return 0, math.pi
        dots = self.M[:len(self.n)].dot(vec)
        i = int(dots.argmax())
        return i, 2.0 * math.acos(min(1.0, max(-1.0, float(dots[i]))))

    def observe(self, vec):
        np = self._np
        i, d = self.nearest(vec)
        if i is None or d >= self.split:
            if len(self.n) == self.M.shape[0]:
                self.M = np.vstack([self.M, np.zeros_like(self.M)])
            self.M[len(self.n)] = vec
            self.n.append(1)
            self.passed.append(0)
            self.failed.append(0)
            return len(self.n) - 1, "split", (d if i is not None else math.pi)
        if d < self.match:
            self.n[i] += 1
            return i, "match", d
        eta = 1.0 / (self.n[i] + 1)
        row = (1 - eta) * self.M[i] + eta * vec
        self.M[i] = row / (math.sqrt(float(row.dot(row))) or 1.0)
        self.n[i] += 1
        return i, "nudge", d

    def __len__(self):
        return len(self.n)


class RefusalLedger:
    """NMMT: never make the same mistake twice. check() -> {state, allowed, held, why}. Only `hit` is allowed=False."""

    def __init__(self, path=None):
        self.path, self.shapes = path, {}

    def record_failure(self, shape):
        self.shapes[shape] = self.shapes.get(shape, 0) + 1
        if self.path is not None:
            Path(self.path).write_text(json.dumps(self.shapes), encoding="utf-8")

    def _read(self):
        if self.path is None:
            return self.shapes
        try:
            d = json.loads(Path(self.path).read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("not a mapping")
            return d
        except Exception:
            return None

    def check(self, shape):
        held = self._read()
        if held is None or len(held) == 0:
            return {"state": UNAVAILABLE, "allowed": True, "held": None if held is None else 0,
                    "why": "the ledger cannot be read or holds nothing: a clear would mean nothing, so the gate fails open"}
        if shape in held:
            return {"state": HIT, "allowed": False, "held": len(held), "why": "this shape already failed here"}
        return {"state": CLEAR, "allowed": True, "held": len(held), "why": "consulted, nothing matched"}


class LiveRefusal:
    """A READ-ONLY link from the refusal gate to a ledger of past mistakes that lives outside this package.

    `ask(shape)` is the one question that ledger answers: it returns {state, allowed, held} in the same three states as RefusalLedger.
    `held()` (optional) says how many entries the ledger holds right now, or None when that cannot be known.

    What reaches the gate, and why:
      hit          the ledger says this shape already failed (state hit AND allowed False): refuse.
      clear        the ledger was consulted, holds entries and nothing matched.
      unavailable  everything else, and the gate FAILS OPEN: the ledger raised, did not answer within `timeout_s`, answered with
                   something that is not a mapping, holds nothing (a clear from an empty ledger would mean nothing), or said hit
                   without refusing. A broken or missing ledger therefore never blocks work and is never mistaken for a clear.

    Read-only: nothing here writes to that ledger. record_failure() keeps the shapes that failed IN THIS RUN in memory, so a
    mistake made a minute ago is refused before the ledger's owner has filed it; they are not persisted, and the number of
    writes this link declined to make is counted in `skipped_writes`. The reply's free text is never passed on: only state,
    allowed and the count of entries held."""

    def __init__(self, ask, held=None, timeout_s=None):
        self.ask, self.held_fn, self.timeout_s = ask, held, timeout_s
        self.seen = {}
        self.calls = self.errors = self.timeouts = self.skipped_writes = 0

    @classmethod
    def from_ledgers(cls, module, platform="powershell", timeout_s=None):
        """Bind to a module that exposes nmmt(command, platform) -> reply and status() -> {"NMMT": {"held": n}} (the owner's own adapter).
        The shape is passed to it as the command text."""
        def held():
            return ((module.status() or {}).get("NMMT") or {}).get("held")
        return cls(lambda shape: module.nmmt(shape, platform), held, timeout_s)

    def record_failure(self, shape):
        self.skipped_writes += 1
        self.seen[shape] = self.seen.get(shape, 0) + 1

    def _call(self, fn, *args):
        if not self.timeout_s:
            return fn(*args)
        box = {}

        def run():
            try:
                box["r"] = fn(*args)
            except BaseException as e:  # a worker thread must hand every outcome back, not die silently
                box["e"] = e
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(self.timeout_s)
        if t.is_alive():
            self.timeouts += 1
            raise TimeoutError("the ledger did not answer in %s s" % self.timeout_s)
        if "e" in box:
            raise box["e"]
        return box["r"]

    def _open(self, why, held=None):
        return {"state": UNAVAILABLE, "allowed": True, "held": held, "why": why}

    def check(self, shape):
        self.calls += 1
        if shape in self.seen:
            return {"state": HIT, "allowed": False, "held": len(self.seen), "why": "this shape failed earlier in this run"}
        try:
            held = self._call(self.held_fn) if self.held_fn else None
            if self.held_fn and not held:
                return self._open("the ledger holds nothing or cannot be counted: a clear would mean nothing, so the gate fails open", held)
            reply = self._call(self.ask, shape)
        except Exception as e:
            self.errors += 1
            return self._open("the ledger could not be asked (%s): the gate fails open" % type(e).__name__)
        if not isinstance(reply, dict):
            self.errors += 1
            return self._open("the ledger's answer was not a mapping: the gate fails open")
        n = reply.get("held") if reply.get("held") else held
        if reply.get("state") == HIT and reply.get("allowed") is False:
            return {"state": HIT, "allowed": False, "held": n, "why": "the ledger says this shape already failed"}
        if reply.get("state") == CLEAR and n:
            return {"state": CLEAR, "allowed": True, "held": n, "why": "consulted, nothing matched"}
        return self._open("the ledger gave no usable answer: the gate fails open", n)


class AdvisoryLedger:
    """NMCT's twin: prior art before writing code. Same three answers, but `allowed` is always True: advice, never a refusal."""

    def __init__(self, path=None):
        self.path, self.items = path, {}

    def add(self, topic, name):
        self.items.setdefault(topic, []).append(name)

    def _read(self):
        if self.path is None:
            return self.items
        try:
            d = json.loads(Path(self.path).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    def advise(self, topic):
        held = self._read()
        if held is None or len(held) == 0:
            return {"state": UNAVAILABLE, "allowed": True, "prior": [], "why": "cannot be read or holds nothing"}
        prior = held.get(topic, [])
        return {"state": HIT if prior else CLEAR, "allowed": True, "prior": list(prior), "why": "advice only"}


Decision = dict  # {"call": "pass"|"fail"|"none", "kind": "geometry"|"class"|"refusal", "cls": ..., "cell": i, "action": ..., "dist": d, "shape": s}


class GeometryArm:
    """Arm A: nearest cell, by distance only. A cell with more passes calls pass, more failures calls fail, a tie or a new cell no call."""

    def __init__(self, match, split, dim=None):
        self.cells = RaoCells(match, split) if dim is None else DenseCells(match, split, dim)

    def decide(self, vec, shape=None, region=None):
        i, action, d = self.cells.observe(vec)
        p, f = self.cells.history(i)
        call = "none" if action == "split" or p == f else ("pass" if p > f else "fail")
        return {"call": call, "kind": "geometry", "cls": None, "cell": i, "action": action, "dist": d, "shape": shape, "region": region}

    def learn(self, decision, passed):
        self.cells.record(decision["cell"], passed)


class ElicitedArm:
    """Arm B: the same cells, classed by the action they elicit, with refusal strength for a shape that already failed here."""

    def __init__(self, match, split, p_pos=0.8, p_neg=0.8, min_support=2, floor=0.5, min_uses=25, refusal=None, ledger=None, dim=None):
        self.cells = RaoCells(match, split) if dim is None else DenseCells(match, split, dim)
        self.p_pos, self.p_neg, self.min_support, self.floor, self.min_uses = p_pos, p_neg, min_support, floor, min_uses
        self.refusal = refusal if refusal is not None else RefusalLedger()
        self.ledger = ledger if ledger is not None else US.UseLedger()

    def _class(self, i, action):
        p, f = self.cells.history(i)
        n = p + f
        if action == "split" or n < self.min_support:
            return CHOOSE
        if p / n >= self.p_pos:
            return POSITIVE
        if f / n >= self.p_neg:
            return NEGATIVE
        return CHOOSE

    def decide(self, vec, shape, region):
        i, action, d = self.cells.observe(vec)
        gate = self.refusal.check(shape)
        if gate["state"] == HIT:
            return {"call": "fail", "kind": "refusal", "cls": NEGATIVE, "cell": i, "action": action, "dist": d, "shape": shape, "region": region}
        cls = self._class(i, action)
        if cls != CHOOSE and self.ledger.uses("class:" + cls, region) >= self.min_uses and self.ledger.weight("class:" + cls, region) < self.floor:
            cls = CHOOSE  # this class has been wrong too often in this region: route it to the chooser instead
        call = {POSITIVE: "pass", NEGATIVE: "fail", CHOOSE: "none"}[cls]
        return {"call": call, "kind": "class", "cls": cls, "cell": i, "action": action, "dist": d, "shape": shape, "region": region}

    def learn(self, decision, passed):
        self.cells.record(decision["cell"], passed)
        if not passed:
            self.refusal.record_failure(decision["shape"])
        if decision["kind"] == "class" and decision["cls"] in (POSITIVE, NEGATIVE):
            self.ledger.record("class:" + decision["cls"], decision["region"], (decision["call"] == "pass") == bool(passed))
