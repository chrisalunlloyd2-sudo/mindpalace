#!/usr/bin/env python3
"""Use-success weighting and the three-voter triangulation (synthetic word ids only, no corpus).

Run with:  python -m unittest scripts.test_swarmdb_usesuccess
"""
import itertools
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import triangulate as T, usesuccess as US  # noqa: E402


class Meaning(unittest.TestCase):
    def test_the_four_weights_sum_to_one_and_a_perfect_use_scores_one(self):
        self.assertAlmostEqual(US.W_STABILITY + US.W_COMPRESSION + US.W_PREDICTIVE + US.W_INTEGRATION, 1.0)
        self.assertAlmostEqual(US.meaning_score(1, 1, 1, 0), 1.0)
        self.assertAlmostEqual(US.meaning_score(0, 0, 0, 1), 0.0)

    def test_each_input_carries_its_own_weight(self):
        self.assertAlmostEqual(US.meaning_score(1, 0, 0, 1), 0.35)
        self.assertAlmostEqual(US.meaning_score(0, 1, 0, 1), 0.25)
        self.assertAlmostEqual(US.meaning_score(0, 0, 1, 1), 0.25)
        self.assertAlmostEqual(US.meaning_score(0, 0, 0, 0), 0.15)

    def test_inputs_are_clamped_and_nan_is_zero(self):
        self.assertAlmostEqual(US.meaning_score(5, 5, 5, -3), 1.0)
        self.assertAlmostEqual(US.meaning_score(float("nan"), 0, 0, 1), 0.0)

    def test_a_wrong_but_fully_settled_use_with_no_dissent_still_clears_the_gate(self):
        self.assertGreaterEqual(US.meaning_score(1, 1, 0, 0), US.PROMOTE)          # 0.75

    def test_one_dissenting_peer_in_two_takes_that_use_back_under_the_gate(self):
        self.assertLess(US.meaning_score(1, 1, 0, 0.5), US.PROMOTE)                # 0.675

    def test_success_is_correct_or_promoted(self):
        self.assertTrue(US.is_success(True, 0.0))
        self.assertTrue(US.is_success(False, 0.7))
        self.assertFalse(US.is_success(False, 0.6999))
        self.assertFalse(US.is_success(False, 0.0))


class Ledger(unittest.TestCase):
    def test_a_voter_never_used_in_a_region_weighs_one_half_and_has_no_precision(self):
        led = US.UseLedger()
        self.assertEqual(led.weight("v", "r"), 0.5)
        self.assertIsNone(led.precision("v", "r"))
        self.assertEqual(led.uses("v", "r"), 0)

    def test_weight_is_hits_over_fires_with_the_prior(self):
        led = US.UseLedger()
        for ok in [True] * 8 + [False] * 2:
            led.record("v", "r", ok)
        self.assertAlmostEqual(led.weight("v", "r"), 9 / 12)
        self.assertAlmostEqual(led.precision("v", "r"), 0.8)

    def test_regions_and_voters_are_scored_apart(self):
        led = US.UseLedger()
        for _ in range(10):
            led.record("v", "weak", False)
            led.record("v", "strong", True)
            led.record("w", "weak", True)
        self.assertLess(led.weight("v", "weak"), 0.15)
        self.assertGreater(led.weight("v", "strong"), 0.9)
        self.assertGreater(led.weight("w", "weak"), 0.9)
        self.assertEqual(led.weight("v", "elsewhere"), 0.5)

    def test_a_copy_does_not_share_counts(self):
        led = US.UseLedger()
        led.record("v", "r", True)
        c = led.copy()
        c.record("v", "r", False)
        self.assertEqual(led.uses("v", "r"), 1)
        self.assertEqual(c.uses("v", "r"), 2)

    def test_the_table_is_counts_and_weights_only(self):
        led = US.UseLedger()
        led.record("v", "r", True)
        row = led.table()[0]
        self.assertEqual(set(row), {"voter", "region", "fires", "hits", "weight"})

    def test_save_and_load_round_trip(self):
        led = US.UseLedger()
        for ok in (True, False, True):
            led.record("v", "r", ok)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ledger.json"
            led.save(p)
            back = US.UseLedger.load(p)
            self.assertEqual(back.table(), led.table())
            self.assertEqual(set(json.loads(p.read_text())), {"prior", "rows"})


class Deciding(unittest.TestCase):
    def test_weights_of_voters_that_agree_add_up(self):
        w = {"a": 0.9, "b": 0.6, "c": 0.4}.get
        self.assertEqual(US.tally({"a": "x", "b": "x", "c": "y"}, w), {"x": 1.5, "y": 0.4})

    def test_best_score_under_tau_is_no_answer(self):
        w = {"a": 0.9, "b": 0.6, "c": 0.4}.get
        self.assertEqual(US.decide({"a": "x", "b": "x", "c": "y"}, w, 1.6), (None, 1.5, False))
        self.assertEqual(US.decide({"a": "x", "b": "x", "c": "y"}, w, 1.5), ("x", 1.5, False))

    def test_a_tie_at_the_top_is_no_answer_whatever_tau_is(self):
        self.assertEqual(US.decide({"a": "x", "b": "y"}, lambda v: 1.0, 0.0), (None, 1.0, True))

    def test_nobody_voting_is_no_answer(self):
        self.assertEqual(US.decide({"a": None, "b": None}, lambda v: 1.0, 0.0), (None, 0.0, False))

    def test_a_single_heavy_voter_can_carry_the_answer_alone(self):
        self.assertEqual(US.decide({"a": "x", "b": "y"}, {"a": 0.9, "b": 0.3}.get, 0.5)[0], "x")

    def test_flat_needs_two_to_agree(self):
        self.assertEqual(US.decide_flat({"a": "x", "b": "x", "c": "y"}), "x")
        self.assertIsNone(US.decide_flat({"a": "x", "b": "y", "c": "z"}))
        self.assertIsNone(US.decide_flat({"a": "x", "b": None, "c": None}))
        self.assertIsNone(US.decide_flat({}))
        self.assertEqual(US.decide_flat({"a": "x", "b": None}, k=1), "x")
        self.assertIsNone(US.decide_flat({"a": "x", "b": "y"}, k=1))

    def test_equal_weights_with_tau_two_is_exactly_the_flat_rule(self):
        for votes in itertools.product(["x", "y", None], repeat=3):
            v = dict(zip("abc", votes))
            self.assertEqual(US.decide(v, lambda _v: 1.0, 2.0)[0], US.decide_flat(v), votes)

    def test_entropy_bits(self):
        self.assertAlmostEqual(US.entropy_bits([5, 5, 5, 5]), 2.0)
        self.assertAlmostEqual(US.entropy_bits([9]), 0.0)
        self.assertEqual(US.entropy_bits([]), 0.0)


CORPUS = [[1, 2, 3, 4], [1, 2, 3, 4], [1, 2, 3, 5], [9, 2, 3, 4]]


def trio(ledgers=None, tamper=None):
    return T.Triangulator({"trigram": T.TrigramVoter(), "skip": T.SkipBigramVoter(), "window": T.WindowTableVoter()},
                          ledgers, tamper).fit(CORPUS)


class Voters(unittest.TestCase):
    def test_trigram_uses_the_two_words_before(self):
        v = T.TrigramVoter().fit(CORPUS)
        self.assertEqual(v.vote([1, 2, 3, 0], 3).cand, 4)      # context (2,3) was followed by 4 three times, by 5 once
        self.assertEqual(v.vote([9, 2, 0], 2).cand, 3)         # context (9,2)
        self.assertIsNone(v.vote([8, 2, 0], 2))                # context (8,2) was never seen

    def test_trigram_answer_and_evidence(self):
        v = T.TrigramVoter().fit(CORPUS)
        vote = v.vote([2, 3, 0], 2)                              # context (2,3): 4 three times, 5 once
        self.assertEqual((vote.cand, vote.n), (4, 4))
        self.assertAlmostEqual(vote.stability, 0.75)
        self.assertAlmostEqual(vote.compression, 1 - US.entropy_bits([3, 1]) / math.log2(5))

    def test_a_context_seen_with_one_answer_is_fully_stable_and_compressed(self):
        vote = T.TrigramVoter().fit(CORPUS).vote([1, 2, 0], 2)   # context (1,2): always 3
        self.assertEqual((vote.cand, vote.n, vote.stability, vote.compression), (3, 3, 1.0, 1.0))

    def test_trigram_tells_apart_two_contexts_that_share_their_first_word(self):
        v = T.TrigramVoter().fit([[1, 2, 3], [1, 5, 4]])
        self.assertEqual((v.vote([1, 2, 0], 2).cand, v.vote([1, 5, 0], 2).cand), (3, 4))

    def test_skip_bigram_skips_the_word_just_before(self):
        v = T.SkipBigramVoter().fit(CORPUS)
        self.assertEqual(v.vote([1, 77, 0], 2).cand, 3)          # word two back is 1, which was followed by 3, whatever came between
        self.assertEqual(v.vote([1, 2, 0], 2).cand, 3)
        self.assertIsNone(v.vote([55, 2, 0], 2))

    def test_context_voters_need_two_words_of_history(self):
        for v in (T.TrigramVoter().fit(CORPUS), T.SkipBigramVoter().fit(CORPUS)):
            self.assertIsNone(v.vote([1, 2, 3], 0))
            self.assertIsNone(v.vote([1, 2, 3], 1))

    def test_window_table_sums_what_each_recent_word_points_at(self):
        v = T.WindowTableVoter(window=2).fit([[1, 2, 3], [1, 2, 3], [4, 2, 5]])
        vote = v.vote([1, 2], 2)
        self.assertEqual(vote.cand, 3)
        self.assertGreater(vote.stability, 0.5)

    def test_window_table_is_silent_when_no_recent_word_is_known(self):
        self.assertIsNone(T.WindowTableVoter().fit(CORPUS).vote([60, 61, 62], 3))

    def test_ties_go_to_the_smaller_word_id(self):
        v = T.TrigramVoter().fit([[1, 2, 7], [1, 2, 6]])
        self.assertEqual(v.vote([1, 2, 0], 2).cand, 6)

    def test_integration_cost_is_the_share_of_other_firing_voters_that_disagree(self):
        vote = T.Vote(1, 1, 1.0, 1.0)
        votes = {"a": vote, "b": T.Vote(1, 1, 1.0, 1.0), "c": T.Vote(2, 1, 1.0, 1.0), "d": None}
        self.assertEqual(T.integration_cost("a", votes), 0.5)
        self.assertEqual(T.integration_cost("c", votes), 1.0)
        self.assertEqual(T.integration_cost("a", {"a": vote, "b": None}), 0.0)


class Stepping(unittest.TestCase):
    def test_two_voters_agreeing_gives_the_flat_answer(self):
        tri = trio()
        step = tri.step([1, 2, 3, 4], 3, "r", 4)
        self.assertEqual((step.votes["trigram"].cand, step.votes["skip"].cand), (4, 4))
        self.assertEqual(step.flat, 4)

    def test_only_firing_voters_are_scored_and_only_in_that_region(self):
        tri = trio()
        tri.step([60, 61, 62, 63], 3, "r", 63)                   # nobody knows these words
        self.assertEqual(tri.ledgers["meaning"][0].table(), [])
        tri.step([1, 2, 3, 4], 3, "r", 3)
        rows = {(r["voter"], r["region"]) for r in tri.ledgers["meaning"][0].table()}
        self.assertIn(("trigram", "r"), rows)
        self.assertNotIn(("trigram", "other"), rows)

    def test_learn_false_changes_no_ledger(self):
        tri = trio()
        tri.step([1, 2, 3, 4], 3, "r", 3, learn=False)
        self.assertEqual(tri.ledgers["meaning"][0].table(), [])
        self.assertEqual(tri.ledgers["correct"][0].table(), [])

    def test_the_meaning_clause_credits_a_wrong_use_that_is_settled_and_undisputed_the_correct_only_ledger_does_not(self):
        tri = T.Triangulator({"trigram": T.TrigramVoter()}).fit([[1, 2, 3]] * 3)
        tri.step([1, 2, 99], 2, "r", 99)                         # trigram says 3 with full stability, truth is 99, nobody dissents
        self.assertEqual(tri.ledgers["meaning"][0].precision("trigram", "r"), 1.0)
        self.assertEqual(tri.ledgers["correct"][0].precision("trigram", "r"), 0.0)

    def test_a_dissenting_peer_denies_that_credit(self):
        tri = T.Triangulator({"trigram": T.TrigramVoter(), "skip": T.SkipBigramVoter()}).fit([[1, 2, 3]] * 3 + [[1, 5, 4]] * 7)
        tri.step([1, 2, 99], 2, "r", 99)                         # trigram (1,2) -> 3 but skip (1) -> 4: they disagree
        self.assertEqual(tri.ledgers["meaning"][0].precision("trigram", "r"), 0.0)

    def test_weights_follow_use_so_the_weighted_rule_can_overrule_two_weak_voters(self):
        led = US.UseLedger()
        for _ in range(30):
            led.record("trigram", "r", True)
            led.record("skip", "r", False)
            led.record("window", "r", False)
        votes = {"trigram": 3, "skip": 4, "window": 4}
        self.assertEqual(US.decide_flat(votes), 4)
        w = led.weight_for("r")
        self.assertGreater(w("trigram"), w("skip") + w("window"))
        self.assertEqual(US.decide(votes, w, 0.5)[0], 3)

    def test_positions_walk_every_word_from_the_third_on(self):
        got = list(T.positions([[1, 2, 3, 4], [5, 6]], ["a", "b"]))
        self.assertEqual(got, [("a", [1, 2, 3, 4], 2, 3), ("a", [1, 2, 3, 4], 3, 4)])


class Variants(unittest.TestCase):
    """Per-region weights decide by region; the pooled ablation keeps one weight per voter for everyone."""

    CORPUS = [[1, 2, 3], [1, 2, 3], [7, 2, 3], [1, 5, 4], [1, 5, 4]]

    def tri(self, ledgers):
        return T.Triangulator({"trigram": T.TrigramVoter(), "skip": T.SkipBigramVoter()}, ledgers).fit(self.CORPUS)

    def test_the_same_disagreement_is_settled_differently_in_two_regions(self):
        led = US.UseLedger()
        for _ in range(20):
            led.record("trigram", "r1", True)
            led.record("skip", "r1", False)
            led.record("trigram", "r2", False)
            led.record("skip", "r2", True)
        tri = self.tri({"meaning": (led, True)})
        a = tri.step([1, 5, 9], 2, "r1", None, learn=False)         # trigram (1,5) -> 4, skip (1) -> 3 (three of five)
        b = tri.step([1, 5, 9], 2, "r2", None, learn=False)
        self.assertEqual((a.votes["trigram"].cand, a.votes["skip"].cand), (4, 3))
        self.assertEqual((a.weighted["meaning"][0], b.weighted["meaning"][0]), (4, 3))

    def test_a_pooled_ledger_keeps_one_weight_per_voter_across_regions(self):
        led = US.UseLedger()
        tri = self.tri({"pooled": (led, False, True)})
        tri.step([1, 2, 3], 2, "r1", 3)
        tri.step([1, 2, 3], 2, "r2", 9)
        self.assertEqual({row["region"] for row in led.table()}, {T.POOL})
        self.assertEqual(led.uses("trigram", T.POOL), 2)
        self.assertEqual(led.precision("trigram", T.POOL), 0.5)
        self.assertEqual(led.weight_for("anywhere")("trigram"), 0.5)

    def test_a_pooled_weight_reaches_the_decision_in_every_region(self):
        led = US.UseLedger()
        for _ in range(20):
            led.record("trigram", T.POOL, True)
            led.record("skip", T.POOL, False)
        tri = self.tri({"pooled": (led, False, True)})
        for region in ("r1", "r2"):
            self.assertEqual(tri.step([1, 5, 9], 2, region, None, learn=False).weighted["pooled"][0], 4)


class Weakening(unittest.TestCase):
    """Degrade one voter in one region only: its weight falls there and holds in the region where it is still good."""

    def run_stream(self, tamper):
        import random
        rng = random.Random(3)
        seqs = [[rng.randrange(1, 6) for _ in range(6)] for _ in range(300)]
        tri = T.Triangulator({"trigram": T.TrigramVoter(), "skip": T.SkipBigramVoter()}, tamper=tamper).fit(seqs)
        for k, (region, seq, i, truth) in enumerate(T.positions(seqs, ["weak" if n % 2 else "strong" for n in range(len(seqs))])):
            tri.step(seq, i, region, truth)
        return tri.ledgers["correct"][0]

    def test_the_weakened_voter_falls_in_the_weak_region_and_holds_in_the_strong_one(self):
        def tamper(name, region, vote):
            if name == "trigram" and region == "weak" and vote is not None:
                return T.Vote(99, vote.n, vote.stability, vote.compression)   # always a word nobody said
            return vote

        clean, weak = self.run_stream(None), self.run_stream(tamper)
        self.assertLess(weak.weight("trigram", "weak"), clean.weight("trigram", "weak") - 0.15)
        self.assertAlmostEqual(weak.weight("trigram", "strong"), clean.weight("trigram", "strong"), places=9)
        self.assertAlmostEqual(weak.weight("skip", "weak"), clean.weight("skip", "weak"), places=9)

    def test_a_tamper_that_returns_nothing_makes_the_voter_silent_not_wrong(self):
        clean, silent = self.run_stream(None), self.run_stream(lambda n, r, v: None if (n, r) == ("trigram", "weak") else v)
        self.assertEqual(silent.uses("trigram", "weak"), 0)
        self.assertEqual(silent.uses("trigram", "strong"), clean.uses("trigram", "strong"))


if __name__ == "__main__":
    unittest.main()
