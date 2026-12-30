#!/usr/bin/env python3
"""Elicited-action classes, the refusal ledger (NMMT strength) and its advisory twin (NMCT), against plain Rao distance cells.

Synthetic attempts only. Run with:  python -m unittest scripts.test_swarmdb_elicit
"""
import json
import math
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import elicit as E, usesuccess as US  # noqa: E402

ONE = E.featurize("alpha beta gamma delta")
NEAR = E.featurize("alpha beta gamma delta epsilon")
FAR = E.featurize("one two three four")


class Geometry(unittest.TestCase):
    def test_a_featurized_text_has_unit_length(self):
        self.assertAlmostEqual(sum(v * v for v in ONE.values()), 1.0)
        self.assertEqual(E.featurize(""), {})
        self.assertEqual(E.featurize(None), {})

    def test_rao_is_zero_for_the_same_text_and_pi_for_disjoint_text_or_nothing(self):
        self.assertAlmostEqual(E.rao(ONE, ONE), 0.0, places=6)
        self.assertAlmostEqual(E.rao(ONE, FAR), math.pi, places=6)
        self.assertEqual(E.rao({}, ONE), math.pi)
        self.assertEqual(E.rao(ONE, {}), math.pi)

    def test_rao_is_symmetric_and_known_for_two_points(self):
        a, b = {"x": math.sqrt(0.5), "y": math.sqrt(0.5)}, {"x": 1.0}
        self.assertAlmostEqual(E.rao(a, b), math.pi / 2)          # 2 * arccos(sqrt(1/2))
        self.assertAlmostEqual(E.rao(a, b), E.rao(b, a))
        self.assertAlmostEqual(E.rao(ONE, NEAR), E.rao(NEAR, ONE))

    def test_nearer_text_is_a_smaller_distance(self):
        self.assertLess(E.rao(ONE, NEAR), E.rao(ONE, FAR))

    def test_shape_ignores_case_whitespace_and_comments_but_not_content_or_order(self):
        a = E.shape_of("Do   THE thing", "x = 1  # note")
        self.assertEqual(a, E.shape_of("do the thing", "x = 1"))
        self.assertNotEqual(a, E.shape_of("do the thing", "x = 2"))
        self.assertNotEqual(E.shape_of("a", "b"), E.shape_of("b", "a"))
        self.assertNotEqual(E.shape_of("ab", ""), E.shape_of("a", "b"))


class Cells(unittest.TestCase):
    def test_the_first_observation_makes_a_cell(self):
        c = E.RaoCells(0.2, 0.9)
        self.assertEqual(c.observe(ONE)[:2], (0, "split"))
        self.assertEqual(len(c.centres), 1)

    def test_the_same_observation_matches_and_leaves_the_centre_alone(self):
        c = E.RaoCells(0.2, 0.9)
        c.observe(ONE)
        before = dict(c.centres[0])
        self.assertEqual(c.observe(ONE)[:2], (0, "match"))
        self.assertEqual(c.centres[0], before)

    def test_a_middling_distance_nudges_the_centre_toward_the_observation_and_keeps_it_unit_length(self):
        c = E.RaoCells(0.05, 1.5)
        c.observe(ONE)
        d0 = E.rao(c.centres[0], NEAR)
        i, action, d = c.observe(NEAR)
        self.assertEqual((i, action), (0, "nudge"))
        self.assertAlmostEqual(d, d0)
        self.assertLess(E.rao(c.centres[0], NEAR), d0)
        self.assertAlmostEqual(E.rao(c.centres[0], NEAR), d0 / 2, places=6)           # the second observation moves the centre half way
        self.assertAlmostEqual(sum(v * v for v in c.centres[0].values()), 1.0)

    def test_a_far_observation_splits_into_a_new_cell(self):
        c = E.RaoCells(0.2, 0.9)
        c.observe(ONE)
        self.assertEqual(c.observe(FAR)[:2], (1, "split"))
        self.assertEqual(len(c.centres), 2)

    def test_thresholds_must_be_ordered(self):
        with self.assertRaises(AssertionError):
            E.RaoCells(0.9, 0.2)

    def test_outcomes_are_counted_per_cell(self):
        c = E.RaoCells(0.2, 0.9)
        i = c.observe(ONE)[0]
        c.record(i, True)
        c.record(i, False)
        c.record(i, False)
        self.assertEqual(c.history(i), (1, 2))


class Refusal(unittest.TestCase):
    def test_an_empty_ledger_cannot_say_clear_so_it_allows(self):
        r = E.RefusalLedger().check("s")
        self.assertEqual((r["state"], r["allowed"], r["held"]), (E.UNAVAILABLE, True, 0))

    def test_a_shape_that_failed_is_refused_and_another_is_clear(self):
        led = E.RefusalLedger()
        led.record_failure("bad")
        hit, clear = led.check("bad"), led.check("good")
        self.assertEqual((hit["state"], hit["allowed"]), (E.HIT, False))
        self.assertEqual((clear["state"], clear["allowed"], clear["held"]), (E.CLEAR, True, 1))

    def test_an_unreadable_ledger_fails_open(self):
        with tempfile.TemporaryDirectory() as d:
            missing = E.RefusalLedger(Path(d) / "nope.json").check("bad")
            self.assertEqual((missing["state"], missing["allowed"], missing["held"]), (E.UNAVAILABLE, True, None))
            p = Path(d) / "corrupt.json"
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(E.RefusalLedger(p).check("bad")["allowed"], True)
            p.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(E.RefusalLedger(p).check("bad")["state"], E.UNAVAILABLE)

    def test_a_ledger_on_disk_refuses_after_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ledger.json"
            E.RefusalLedger(p).record_failure("bad")
            again = E.RefusalLedger(p).check("bad")
            self.assertEqual((again["state"], again["allowed"]), (E.HIT, False))
            self.assertEqual(set(json.loads(p.read_text())), {"bad"})

    def test_the_advisory_twin_never_refuses_in_any_state(self):
        a = E.AdvisoryLedger()
        self.assertEqual((a.advise("t")["state"], a.advise("t")["allowed"]), (E.UNAVAILABLE, True))
        a.add("t", "prior-one")
        hit, clear = a.advise("t"), a.advise("other")
        self.assertEqual((hit["state"], hit["prior"], hit["allowed"]), (E.HIT, ["prior-one"], True))
        self.assertEqual((clear["state"], clear["allowed"]), (E.CLEAR, True))
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(E.AdvisoryLedger(Path(d) / "gone.json").advise("t")["allowed"], True)


class ArmA(unittest.TestCase):
    def test_a_new_cell_gives_no_call_and_a_cell_calls_its_majority(self):
        arm = E.GeometryArm(0.2, 0.9)
        d = arm.decide(ONE, "s1", "r")
        self.assertEqual((d["call"], d["action"]), ("none", "split"))
        arm.learn(d, False)
        d = arm.decide(ONE, "s2", "r")
        self.assertEqual((d["call"], d["action"]), ("fail", "match"))
        arm.learn(d, True)
        arm.learn(d, True)
        self.assertEqual(arm.decide(ONE, "s3", "r")["call"], "pass")

    def test_a_tied_cell_gives_no_call(self):
        arm = E.GeometryArm(0.2, 0.9)
        d = arm.decide(ONE, "s", "r")
        arm.learn(d, True)
        arm.learn(d, False)
        self.assertEqual(arm.decide(ONE, "s", "r")["call"], "none")


def feed(arm, vec, shape, region, outcomes):
    for ok in outcomes:
        d = arm.decide(vec, shape, region)
        arm.learn(d, ok)


class ArmB(unittest.TestCase):
    def arm(self, **kw):
        return E.ElicitedArm(0.2, 0.9, **kw)

    def test_too_little_history_is_choose_one(self):
        arm = self.arm()
        self.assertEqual(arm.decide(ONE, "s", "r")["cls"], E.CHOOSE)
        arm.learn(arm.decide(ONE, "s", "r"), True)
        self.assertEqual(arm.decide(ONE, "s2", "r")["cls"], E.CHOOSE)        # one outcome is under min_support

    def test_a_cell_of_passes_elicits_positive_and_a_cell_of_failures_negative(self):
        arm = self.arm()
        feed(arm, ONE, "p1", "r", [True, True, True])
        d = arm.decide(ONE, "p2", "r")
        self.assertEqual((d["cls"], d["call"], d["kind"]), (E.POSITIVE, "pass", "class"))
        feed(arm, FAR, "f1", "r", [False, False, False])
        d = arm.decide(FAR, "f2", "r")
        self.assertEqual((d["cls"], d["call"]), (E.NEGATIVE, "fail"))

    def test_a_mixed_cell_is_choose_one_where_geometry_alone_would_call_the_majority(self):
        a, b = E.GeometryArm(0.2, 0.9), self.arm()
        for arm in (a, b):
            feed(arm, ONE, "m", "r", [True, True, False])
        self.assertEqual(a.decide(ONE, "x", "r")["call"], "pass")
        self.assertEqual(b.decide(ONE, "x", "r")["cls"], E.CHOOSE)

    def test_a_shape_that_already_failed_is_refused_even_when_its_cell_is_mostly_passes(self):
        a, b = E.GeometryArm(0.2, 0.9), self.arm()
        for arm in (a, b):
            feed(arm, ONE, "other-1", "r", [True, True, True, True])
            feed(arm, ONE, "the-bad-one", "r", [False])
        da, db = a.decide(ONE, "the-bad-one", "r"), b.decide(ONE, "the-bad-one", "r")
        self.assertEqual(da["call"], "pass")                                  # arm A would run it again
        self.assertEqual((db["call"], db["kind"], db["cls"]), ("fail", "refusal", E.NEGATIVE))

    def test_refusal_does_not_wait_for_history_support_or_a_good_region_score(self):
        arm = self.arm()
        arm.refusal.record_failure("seen-before")
        d = arm.decide(FAR, "seen-before", "brand-new-region")
        self.assertEqual((d["kind"], d["call"]), ("refusal", "fail"))

    def test_an_unreadable_refusal_ledger_fails_open_to_the_class_rule(self):
        with tempfile.TemporaryDirectory() as d:
            arm = self.arm(refusal=E.RefusalLedger(Path(d) / "gone.json"))
            feed(arm, ONE, "p", "r", [True, True, True])
            dec = arm.decide(ONE, "p", "r")
            self.assertEqual((dec["kind"], dec["cls"]), ("class", E.POSITIVE))

    def test_learning_a_failure_files_it_so_the_same_shape_is_refused_next_time(self):
        arm = self.arm()
        arm.learn(arm.decide(ONE, "boom", "r"), False)
        self.assertEqual(arm.decide(FAR, "boom", "r")["kind"], "refusal")
        self.assertEqual(arm.decide(FAR, "fresh", "r")["kind"], "class")

    def test_a_class_is_not_demoted_before_it_has_been_used_enough_times_in_the_region(self):
        arm = self.arm(min_uses=5, floor=0.5)
        feed(arm, ONE, "p", "r", [True, True, True])
        for _ in range(2):                                                      # weight 1/4, but only two uses of six needed
            arm.ledger.record("class:" + E.POSITIVE, "weak", False)
        self.assertLess(arm.ledger.weight("class:" + E.POSITIVE, "weak"), 0.5)
        self.assertEqual(arm.decide(ONE, "z1", "weak")["cls"], E.POSITIVE)
        for _ in range(4):
            arm.ledger.record("class:" + E.POSITIVE, "weak", False)
        self.assertEqual(arm.decide(ONE, "z2", "weak")["cls"], E.CHOOSE)

    def test_a_class_that_keeps_being_wrong_in_one_region_is_sent_to_the_chooser_there_only(self):
        arm = self.arm(min_uses=5, floor=0.5)
        for region in ("weak", "strong"):
            feed(arm, ONE, "p-" + region, region, [True, True, True])
        self.assertEqual(arm.decide(ONE, "z0", "weak")["cls"], E.POSITIVE)       # before the failures it still calls
        for _ in range(8):                                                      # positive calls in "weak" keep failing
            arm.ledger.record("class:" + E.POSITIVE, "weak", False)
        self.assertEqual(arm.decide(ONE, "z1", "weak")["cls"], E.CHOOSE)
        self.assertEqual(arm.decide(ONE, "z2", "strong")["cls"], E.POSITIVE)

    def test_only_calls_that_were_made_are_scored(self):
        arm = self.arm()
        d = arm.decide(ONE, "s", "r")                                           # choose-one: no call
        arm.learn(d, True)
        self.assertEqual(arm.ledger.table(), [])
        feed(arm, ONE, "s", "r", [True, True])                                  # the second of these is a right positive call
        row = arm.ledger.table()[0]
        self.assertEqual((row["voter"], row["fires"], row["hits"]), ("class:positive", 1, 1))
        d = arm.decide(ONE, "t", "r")
        arm.learn(d, False)                                                     # a positive call that turned out wrong
        row = arm.ledger.table()[0]
        self.assertEqual((row["fires"], row["hits"]), (2, 1))

    def test_negative_calls_are_scored_right_when_the_attempt_fails(self):
        arm = self.arm()
        feed(arm, FAR, "f", "r", [False, False])
        d = arm.decide(FAR, "g", "r")
        self.assertEqual(d["cls"], E.NEGATIVE)
        arm.learn(d, False)
        self.assertEqual(arm.ledger.precision("class:negative", "r"), 1.0)

    def test_the_geometry_is_shared_in_kind_with_arm_a(self):
        a, b = E.GeometryArm(0.2, 0.9), self.arm()
        for vec in (ONE, NEAR, FAR, ONE):
            self.assertEqual(a.decide(vec, "s", "r")["action"], b.decide(vec, "s", "r")["action"])

    def test_use_success_ledger_is_the_same_class_as_the_voters(self):
        self.assertIsInstance(self.arm().ledger, US.UseLedger)

try:
    import numpy  # noqa: F401
    HAVE_NUMPY = True
except ImportError:  # the dense backend is optional
    HAVE_NUMPY = False

DIM = 1 << 14


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed: the dense backend is optional")
class Dense(unittest.TestCase):
    TEXTS = ["alpha beta gamma delta", "alpha beta gamma delta", "alpha beta gamma delta epsilon", "one two three four", "alpha beta gamma",
             "alpha alpha alpha beta", "alpha beta beta beta"]

    def test_the_dense_distance_matches_the_sparse_one_when_nothing_collides(self):
        for a in self.TEXTS:
            for b in self.TEXTS:
                self.assertAlmostEqual(E.rao(E.featurize_dense(a, DIM), E.featurize_dense(b, DIM)), E.rao(E.featurize(a), E.featurize(b)), places=6)

    def test_dense_cells_take_the_same_actions_as_sparse_cells(self):
        for match, split in ((0.2, 0.9), (0.05, 1.5)):
            sparse, dense = E.RaoCells(match, split), E.DenseCells(match, split, DIM)
            for t in self.TEXTS:
                a, b = sparse.observe(E.featurize(t)), dense.observe(E.featurize_dense(t, DIM))
                self.assertEqual(a[:2], b[:2])
                self.assertAlmostEqual(a[2], b[2], places=6)
            self.assertEqual((len(sparse), len(dense)), (len(sparse.centres), len(dense.centres)))

    def test_a_dense_nudge_keeps_unit_length_and_moves_toward_the_observation(self):
        c = E.DenseCells(0.05, 1.5, DIM)
        c.observe(E.featurize_dense(self.TEXTS[0], DIM))
        near = E.featurize_dense(self.TEXTS[2], DIM)
        d0 = E.rao(c.centres[0], near)
        self.assertEqual(c.observe(near)[1], "nudge")
        self.assertLess(E.rao(c.centres[0], near), d0)
        self.assertAlmostEqual(E.rao(c.centres[0], near), d0 / 2, places=6)
        self.assertAlmostEqual(float(c.centres[0].dot(c.centres[0])), 1.0)

    def test_the_matrix_grows_past_its_first_allocation(self):
        c = E.DenseCells(0.01, 0.02, 64)
        import numpy as np
        for k in range(300):
            v = np.zeros(64)
            v[k % 64] = 1.0
            v[(k * 7 + 1) % 64] += 0.5 * (k // 64)
            v /= np.sqrt(v @ v)
            c.observe(v)
        self.assertGreater(len(c), 256)
        self.assertGreaterEqual(c.M.shape[0], len(c))

    def test_empty_text_is_pi_away_from_everything(self):
        c = E.DenseCells(0.2, 0.9, DIM)
        c.observe(E.featurize_dense("alpha beta", DIM))
        self.assertEqual(c.nearest(E.featurize_dense("", DIM))[1], math.pi)
        self.assertEqual(E.rao(E.featurize_dense("", DIM), E.featurize_dense("alpha", DIM)), math.pi)

    def test_both_arms_run_on_dense_cells(self):
        a, b = E.GeometryArm(0.2, 0.9, dim=DIM), E.ElicitedArm(0.2, 0.9, dim=DIM)
        vec = E.featurize_dense(self.TEXTS[0], DIM)
        for arm in (a, b):
            for k in range(3):
                arm.learn(arm.decide(vec, "p%d" % k, "r"), True)
        self.assertEqual(a.decide(vec, "x", "r")["call"], "pass")
        self.assertEqual(b.decide(vec, "x", "r")["cls"], E.POSITIVE)
        b.refusal.record_failure("bad")
        self.assertEqual(b.decide(vec, "bad", "r")["kind"], "refusal")


class LiveLink(unittest.TestCase):
    """Row 206: the refusal gate reads a ledger of past mistakes that lives outside this package. Read-only, and it fails open."""

    def link(self, reply=None, held=5, exc=None, **kw):
        self.asked = []

        def ask(shape):
            self.asked.append(shape)
            if exc is not None:
                raise exc
            return reply
        return E.LiveRefusal(ask, (lambda: held) if not isinstance(held, Exception) else self._raise(held), **kw)

    @staticmethod
    def _raise(e):
        def f():
            raise e
        return f

    def test_a_hit_that_refuses_is_a_hit_and_carries_the_count_held(self):
        r = self.link({"state": "hit", "allowed": False, "held": 104}).check("x")
        self.assertEqual(("hit", False, 104), (r["state"], r["allowed"], r["held"]))

    def test_a_hit_that_does_not_refuse_is_not_a_refusal(self):
        r = self.link({"state": "hit", "allowed": True, "held": 104}).check("x")
        self.assertEqual(("unavailable", True), (r["state"], r["allowed"]))

    def test_a_clear_counts_only_when_the_ledger_holds_something(self):
        r = self.link({"state": "clear", "allowed": True, "held": 104}).check("x")
        self.assertEqual(("clear", True, 104), (r["state"], r["allowed"], r["held"]))
        self.assertEqual("clear", self.link({"state": "clear", "allowed": True}, held=7).check("x")["state"])   # the count may come from held()
        self.assertEqual("unavailable", self.link({"state": "clear", "allowed": True}, held=None).check("x")["state"])

    def test_without_a_count_a_clear_still_needs_the_reply_to_say_how_many_it_holds(self):
        for reply, want in (({"state": "clear", "allowed": True}, "unavailable"), ({"state": "clear", "allowed": True, "held": 0}, "unavailable"),
                            ({"state": "clear", "allowed": True, "held": 3}, "clear")):
            self.assertEqual(want, E.LiveRefusal(lambda s, r=reply: r).check("x")["state"], reply)

    def test_an_empty_ledger_fails_open_and_is_not_even_asked(self):
        for held in (0, None):
            lk = self.link({"state": "hit", "allowed": False, "held": 9}, held=held)
            r = lk.check("x")
            self.assertEqual(("unavailable", True), (r["state"], r["allowed"]))
            self.assertEqual([], self.asked)

    def test_a_ledger_that_cannot_be_counted_or_asked_fails_open_and_is_counted_as_an_error(self):
        lk = self.link({"state": "hit", "allowed": False}, held=RuntimeError("boom"))
        self.assertEqual(("unavailable", True), tuple(lk.check("x")[k] for k in ("state", "allowed")))
        lk2 = self.link(exc=OSError("gone"))
        r = lk2.check("x")
        self.assertEqual(("unavailable", True, 1), (r["state"], r["allowed"], lk2.errors))
        self.assertIn("OSError", r["why"])

    def test_an_answer_that_is_not_a_mapping_fails_open(self):
        for bad in (None, "hit", ["hit"], 3):
            lk = self.link(bad)
            self.assertEqual(("unavailable", True, 1), (lk.check("x")["state"], True, lk.errors), bad)

    def test_an_unknown_state_fails_open(self):
        self.assertEqual("unavailable", self.link({"state": "maybe", "allowed": False, "held": 3}).check("x")["state"])

    def test_a_ledger_that_does_not_answer_in_time_fails_open_and_does_not_hold_the_caller(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(shape):
            release.wait(10)
            return {"state": "hit", "allowed": False, "held": 1}
        lk = E.LiveRefusal(slow, lambda: 5, timeout_s=0.05)
        t0 = time.time()
        r = lk.check("x")
        self.assertLess(time.time() - t0, 2.0)
        self.assertEqual(("unavailable", True, 1, 1), (r["state"], r["allowed"], lk.timeouts, lk.errors))

    def test_nothing_is_ever_written_to_the_ledger_and_a_failure_is_refused_for_the_rest_of_the_run(self):
        lk = self.link({"state": "clear", "allowed": True, "held": 5})
        self.assertEqual("clear", lk.check("s")["state"])
        lk.record_failure("s")
        self.assertEqual(1, lk.skipped_writes)
        before = len(self.asked)
        r = lk.check("s")
        self.assertEqual(("hit", False), (r["state"], r["allowed"]))
        self.assertEqual(before, len(self.asked))                     # answered from this run's memory, the ledger was not asked again
        self.assertEqual("clear", lk.check("other")["state"])
        self.assertEqual(3, lk.calls)

    def test_the_replys_free_text_and_lesson_do_not_travel(self):
        reply = {"state": "hit", "allowed": False, "held": 9, "why": "SECRET-TEXT", "lesson": {"shape": "SECRET-TEXT", "workaround": "SECRET-TEXT"}}
        r = self.link(reply).check("x")
        self.assertEqual({"state", "allowed", "held", "why"}, set(r))
        self.assertNotIn("SECRET-TEXT", json.dumps(r))

    def test_it_binds_to_a_module_with_the_owners_own_adapter_and_passes_the_shape_as_the_command(self):
        calls = []

        class Mod:
            @staticmethod
            def nmmt(command, platform):
                calls.append((command, platform))
                return {"axiom": "NMMT", "state": "hit", "allowed": False, "held": 104}

            @staticmethod
            def status():
                return {"NMCT": {"held": 1}, "NMMT": {"held": 104}}
        r = E.LiveRefusal.from_ledgers(Mod, platform="posix").check("git push --force")
        self.assertEqual([("git push --force", "posix")], calls)
        self.assertEqual(("hit", 104), (r["state"], r["held"]))

        class Broken:
            @staticmethod
            def status():
                raise RuntimeError("no ledger")
        self.assertEqual("unavailable", E.LiveRefusal.from_ledgers(Broken).check("x")["state"])

    def test_the_arm_refuses_on_a_live_hit_and_decides_as_usual_when_the_ledger_is_down(self):
        vec = E.featurize("alpha beta gamma delta")
        down = E.ElicitedArm(0.2, 0.9, refusal=self.link(exc=OSError("gone")))
        plain = E.ElicitedArm(0.2, 0.9)
        for arm in (down, plain):
            for k in range(3):
                arm.learn(arm.decide(vec, "p%d" % k, "r"), True)
        a, b = down.decide(vec, "new", "r"), plain.decide(vec, "new", "r")
        self.assertEqual((b["call"], b["cls"], b["kind"]), (a["call"], a["cls"], a["kind"]))
        live = E.ElicitedArm(0.2, 0.9, refusal=self.link({"state": "hit", "allowed": False, "held": 104}))
        d = live.decide(vec, "known-bad", "r")
        self.assertEqual(("fail", "refusal", E.NEGATIVE), (d["call"], d["kind"], d["cls"]))

    def test_a_failure_the_arm_learns_is_remembered_without_touching_the_ledger(self):
        lk = self.link({"state": "clear", "allowed": True, "held": 104})
        arm = E.ElicitedArm(0.2, 0.9, refusal=lk)
        vec = E.featurize("alpha beta gamma delta")
        first = arm.decide(vec, "shape-1", "r")
        arm.learn(first, False)
        again = arm.decide(vec, "shape-1", "r")
        self.assertEqual(("refusal", 1), (again["kind"], lk.skipped_writes))

    def test_the_real_owner_adapter_when_one_is_given_is_read_only_and_answers_in_the_three_states(self):
        src = os.environ.get("SWARMDB_LEDGER_SRC")
        if not src or not os.path.isfile(os.path.join(src, "ledgers.py")):
            self.skipTest("SWARMDB_LEDGER_SRC is not set to a folder holding the owner's ledgers.py: the real adapter was NOT exercised")
        os.environ["VIPERCLI_METRICS_OFF"] = "1"
        sys.path.insert(0, src)
        self.addCleanup(lambda: sys.path.remove(src))
        import ledgers

        def tree(root):
            out = set()
            for d, _dirs, files in os.walk(root):
                out.update(os.path.join(d, f) for f in files)
            return out
        root = str(ledgers.VIPER)
        before = tree(root) if os.path.isdir(root) else set()
        lk = E.LiveRefusal.from_ledgers(ledgers, timeout_s=20)
        r = lk.check("git push --force origin main")
        self.assertIn(r["state"], (E.HIT, E.CLEAR, E.UNAVAILABLE))
        self.assertEqual(r["state"] != E.HIT, r["allowed"])
        after = tree(root) if os.path.isdir(root) else set()
        self.assertEqual(before, after)                               # asking created and removed nothing


if __name__ == "__main__":
    unittest.main()
