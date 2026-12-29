#!/usr/bin/env python3
"""TODO 5: dispenser v1. Context -> region codes -> one bounded, ranked packet; every door logged; no agent writes a store directly.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_dispenser
"""
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import actionlog, dispenser as D, roster as R, schema, stores  # noqa: E402

NOW = 1798502400 + 30 * 86400
DAY = 86400


def ent(name, read, dep, regions, status="active"):
    return {"id": "agent:" + name, "ts": 1798502400, "regions": regions, "source": "t", "name": name, "role": "x", "lane": "Act",
            "stores_read": read, "stores_deposit": dep, "status": status}


ROSTER = R.Roster([ent("agent-a", ["gemstore", "giststore"], [], ["smoother", "hive"]),
                   ent("agent-b", ["giststore"], ["giststore", "gemstore"], ["money", "hive", "smoother"]),
                   ent("blind", [], ["giststore"], ["hive"]),
                   ent("gone", ["gemstore"], ["giststore"], ["hive"], status="retired")])


class Base(unittest.TestCase):
    cfg = None

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name)
        self.d = D.Dispenser(self._td.name, roster=ROSTER, config=self.cfg or D.load_config(), clock=lambda: NOW)
        self.addCleanup(self.d.close)

    def seed(self, store, rid, regions, weight=0.5, age_days=0, body=None, source="seed"):
        r = {"id": rid, "ts": NOW - age_days * DAY, "regions": list(regions), "source": source}
        if weight is not None:
            r["weight"] = weight
        if body is not None:
            r["body"] = body
        stores.put(self.d._conn(store), store, r, self.d.token)

    def actions(self):
        return stores.query(self.d._conn("actionstore"), limit=500, order="ts")


class RegionMatching(Base):
    def setUp(self):
        super().setUp()
        for i in range(5):
            self.seed("gemstore", f"gs{i}", ["smoother"], 0.5 + i / 20.0, body=f"smoother gem {i}")
            self.seed("gemstore", f"gm{i}", ["money"], 0.9 + i / 100.0, body=f"money gem {i}")     # heavier than every smoother gem
        for i in range(3):
            self.seed("giststore", f"ts{i}", ["smoother"], 0.4, body=f"smoother gist {i}")
            self.seed("giststore", f"tm{i}", ["money"], 0.95, body=f"money gist {i}")

    def test_a_smoother_context_returns_zero_money_region_records(self):
        pkt = self.d.dispense("agent-a", context="tune the smoother filter to denoise the signal")
        self.assertEqual(["smoother"], pkt.regions)
        self.assertEqual(8, len(pkt), "5 smoother gems + 3 smoother gists")
        money = [i for i in pkt.items if "money" in i["regions"]]
        self.assertEqual(0, len(money))
        self.assertEqual(0, len(re.findall(r"\bgm\d|\btm\d|money", pkt.text.split("\n", 1)[1])), "no money record, header or body, in the text")

    def test_exclusion_is_by_region_not_by_rank(self):
        pkt = self.d.dispense("agent-a", regions=["smoother"], budget=5000)
        self.assertEqual(8, len(pkt))
        pkt = self.d.dispense("agent-b", regions=["money"], from_stores=["giststore"], budget=5000)
        self.assertEqual(["tm0", "tm1", "tm2"], sorted(pkt.ids()))

    def test_a_mixed_record_is_kept_but_ranks_below_a_pure_fit_of_equal_weight(self):
        self.seed("gemstore", "mix", ["smoother", "money"], 0.5)
        self.seed("gemstore", "pure", ["smoother"], 0.5)
        pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=5000)
        ids = pkt.ids()
        self.assertLess(ids.index("pure"), ids.index("mix"))
        self.assertIn("money+smoother", pkt.text)

    def test_a_context_with_no_region_gives_an_empty_packet_and_says_so(self):
        pkt = self.d.dispense("agent-a", context="completely unrelated gibberish zzz")
        self.assertEqual(0, len(pkt))
        self.assertEqual("no region matched the context", pkt.note)
        self.assertIn("# no region matched", pkt.text)

    def test_context_to_regions(self):
        self.assertEqual(["smoother"], self.d.context_regions("the Smoother needs work"))
        self.assertEqual(["money", "smoother"], self.d.context_regions("money money budget and smoother"))
        self.assertEqual([], self.d.context_regions(""))
        self.assertEqual([], self.d.context_regions(None))
        many = self.d.context_regions("smoother quorum gates phone money hive release")
        self.assertEqual(3, len(many), "at most max_context_regions")


class OnePacketFromManyStores(Base):
    def test_gemstore_and_giststore_merge_into_one_ranked_packet(self):
        self.seed("gemstore", "g1", ["smoother"], 0.9, body="gem body")
        self.seed("gemstore", "g2", ["smoother"], 0.2)
        self.seed("giststore", "t1", ["smoother"], 0.6, body="gist body")
        self.seed("giststore", "t2", ["smoother"], 0.8)
        pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore", "giststore"])
        self.assertEqual(1, pkt.text.count("PACKET v1"))
        self.assertEqual(4, len(pkt))
        self.assertEqual({"gemstore": 2, "giststore": 2}, pkt.counts)
        self.assertEqual(["g1", "t2", "t1", "g2"], pkt.ids(), "interleaved by score, not store by store")
        scores = [i["score"] for i in pkt.items]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertIn("[gemstore] g1", pkt.text)
        self.assertIn("[giststore] t2", pkt.text)

    def test_a_single_store_query_only_touches_that_store(self):
        self.seed("gemstore", "g1", ["smoother"], 0.9)
        self.seed("giststore", "t1", ["smoother"], 0.9)
        self.assertEqual(["g1"], self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"]).ids())

    def test_dispensing_changes_nothing_in_any_store(self):
        self.seed("gemstore", "g1", ["smoother"], 0.9)
        before = [stores.count(self.d._conn(s)) for s in ("gemstore", "giststore")]
        self.d.dispense("agent-a", regions=["smoother"])
        self.assertEqual(before, [stores.count(self.d._conn(s)) for s in ("gemstore", "giststore")])


class Ranking(Base):
    def test_score_is_weight_times_recency_times_region_fit_with_exact_numbers(self):
        hl = D.load_config()["recency_half_life_s"] / DAY            # 7 days
        old = {"weight": 0.9, "ts": NOW - 3 * int(hl) * DAY, "regions": ["smoother"]}          # 3 half-lives: x 0.125
        fresh = {"weight": 0.5, "ts": NOW, "regions": ["smoother"]}
        mixed = {"weight": 0.5, "ts": NOW, "regions": ["smoother", "money"]}                    # fit 1/2
        self.assertAlmostEqual(0.9 * 0.125, self.d.score(old, ["smoother"], NOW), places=12)
        self.assertAlmostEqual(0.5, self.d.score(fresh, ["smoother"], NOW), places=12)
        self.assertAlmostEqual(0.25, self.d.score(mixed, ["smoother"], NOW), places=12)
        self.assertAlmostEqual(0.5 * (1 / 3.0), self.d.score(mixed, ["smoother", "quorum"], NOW), places=12)   # 1 of 3 in the union
        self.assertGreater(self.d.score(fresh, ["smoother"], NOW), self.d.score(old, ["smoother"], NOW))

    def test_a_record_without_a_weight_uses_the_configured_default(self):
        rec = {"weight": None, "ts": NOW, "regions": ["smoother"]}
        self.assertAlmostEqual(D.load_config()["default_weight"], self.d.score(rec, ["smoother"], NOW))

    def test_recent_light_beats_old_heavy_in_the_packet(self):
        self.seed("gemstore", "old", ["smoother"], 0.9, age_days=21)
        self.seed("gemstore", "new", ["smoother"], 0.5, age_days=0)
        self.assertEqual(["new", "old"], self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"]).ids())


class BoundedPacket(Base):
    def setUp(self):
        super().setUp()
        for i in range(60):
            self.seed("gemstore", f"b{i:02d}", ["smoother"], 0.3 + (i % 7) / 10.0, age_days=i % 5, body="x" * 300)

    def test_the_default_budget_holds(self):
        pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"])
        self.assertEqual(800, pkt.budget)
        self.assertLessEqual(pkt.tokens, 800)
        self.assertEqual(pkt.tokens, math.ceil(len(pkt.text) / 4.0), "the reported tokens are the real count")
        self.assertLess(len(pkt), 60)
        self.assertEqual(60, pkt.candidates)
        self.assertEqual(60 - len(pkt), pkt.dropped)
        self.assertIn("more not shown (budget)", pkt.text)

    def test_one_header_line_per_record_and_a_body_only_for_the_top_hits(self):
        pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=2000)
        lines = pkt.text.splitlines()
        heads = [l for l in lines if l.startswith("[gemstore]")]
        bodies = [l for l in lines if l.startswith("    ")]
        self.assertEqual(len(pkt), len(heads))
        self.assertEqual(3, len(bodies))
        self.assertEqual([True, True, True] + [False] * (len(pkt) - 3), [i["body"] for i in pkt.items])
        self.assertTrue(all(len(b.strip()) <= 320 for b in bodies))

    def test_every_budget_is_respected_from_the_minimum_up(self):
        for budget in (40, 60, 100, 200, 400, 800, 1600, 5000):
            pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=budget)
            self.assertLessEqual(pkt.tokens, budget, budget)
            self.assertEqual(pkt.tokens, math.ceil(len(pkt.text) / 4.0))

    def test_a_bigger_budget_never_returns_fewer_records(self):
        sizes = [len(self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=b)) for b in (100, 200, 400, 800, 1600, 5000)]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(60, sizes[-1])

    def test_the_kept_records_are_the_top_ranked_ones(self):
        small = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=200)
        big = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=5000)
        self.assertEqual(big.ids()[: len(small)], small.ids())

    def test_a_budget_below_the_minimum_is_refused(self):
        with self.assertRaises(D.BudgetTooSmall):
            self.d.dispense("agent-a", regions=["smoother"], budget=39)

    def test_the_packet_text_is_one_title_line_then_records(self):
        pkt = self.d.dispense("agent-a", regions=["smoother"], from_stores=["gemstore"], budget=400)
        first = pkt.text.splitlines()[0]
        self.assertRegex(first, r"^PACKET v1 \| for=agent-a \| regions=smoother \| stores=gemstore \| n=\d+/60$")


class Deposits(Base):
    def rec(self, rid="d1", regions=("money",), **kw):
        r = {"id": rid, "regions": list(regions), "weight": 0.5, "body": "hello"}
        r.update(kw)
        return r

    def test_a_permitted_deposit_lands_stamped_with_the_depositor_and_the_clock(self):
        out = self.d.deposit("agent-b", "giststore", self.rec())
        row = stores.get(self.d._conn("giststore"), "d1")
        self.assertEqual(("agent-b", NOW), (row["source"], row["ts"]))
        self.assertEqual("agent-b", out["source"])

    def test_a_deposit_outside_the_agents_stores_or_regions_is_denied_and_logged(self):
        for who, store, regions in (("agent-a", "giststore", ["smoother"]), ("agent-b", "nmctstore", ["money"]),
                                    ("agent-b", "giststore", ["release"]), ("nobody", "giststore", ["money"]), ("gone", "giststore", ["hive"])):
            with self.assertRaises(D.Denied, msg=(who, store)):
                self.d.deposit(who, store, self.rec(regions=regions))
        self.assertEqual(0, stores.count(self.d._conn("giststore")))
        self.assertEqual(5, len([a for a in self.actions() if a["kind"] == "deny-deposit"]))

    def test_a_spoofed_source_is_denied(self):
        with self.assertRaises(D.Denied):
            self.d.deposit("agent-b", "giststore", self.rec(source="agent-a"))
        self.assertEqual(0, stores.count(self.d._conn("giststore")))

    def test_an_invalid_record_is_refused_and_the_failure_is_logged(self):
        with self.assertRaises(schema.RecordError):
            self.d.deposit("agent-b", "giststore", self.rec(weight=2.0))
        failed = [a for a in self.actions() if a["kind"] == "deposit"]
        self.assertEqual([False], [a["meta"]["ok"] for a in failed])

    def test_a_duplicate_id_is_refused_and_logged_once_as_failed(self):
        self.d.deposit("agent-b", "giststore", self.rec())
        with self.assertRaises(stores.DuplicateId):
            self.d.deposit("agent-b", "giststore", self.rec())
        self.assertEqual([False, True], sorted(a["meta"]["ok"] for a in self.actions() if a["kind"] == "deposit"))

    def test_an_anonymous_deposit_is_refused(self):
        for who in ("", None):
            with self.assertRaises(D.Denied):
                self.d.deposit(who, "giststore", self.rec())


class ReadPermissions(Base):
    def test_a_store_outside_the_agents_read_list_is_denied_and_logged(self):
        with self.assertRaises(D.Denied):
            self.d.dispense("agent-b", regions=["money"], from_stores=["gemstore"])
        with self.assertRaises(D.Denied):
            self.d.dispense("blind", regions=["hive"])
        self.assertEqual(2, len([a for a in self.actions() if a["kind"] == "deny-dispense"]))

    def test_an_unknown_store_or_requester_is_refused(self):
        with self.assertRaises(ValueError):
            self.d.dispense("agent-a", regions=["smoother"], from_stores=["nowhere"])
        with self.assertRaises(D.Denied):
            self.d.dispense("", regions=["smoother"])
        with self.assertRaises(D.Denied):
            self.d.dispense("stranger", regions=["smoother"])


class EveryDoorIsLogged(Base):
    def test_each_dispense_deposit_and_denial_is_one_row_with_who_regions_count_and_store(self):
        self.seed("gemstore", "g1", ["smoother"], 0.9)
        self.seed("giststore", "t1", ["smoother"], 0.9)
        self.d.dispense("agent-a", regions=["smoother"])                                       # 2 records, both stores
        self.d.dispense("agent-a", context="the smoother", from_stores=["gemstore"])           # 1 record
        self.d.dispense("agent-a", context="zzz nothing")                                      # no region matched
        self.d.deposit("agent-b", "giststore", {"id": "n1", "regions": ["money"], "weight": 0.5})
        with self.assertRaises(D.Denied):
            self.d.deposit("agent-a", "giststore", {"id": "n2", "regions": ["smoother"]})
        with self.assertRaises(D.Denied):
            self.d.dispense("agent-b", regions=["money"], from_stores=["gemstore"])
        rows = sorted(self.actions(), key=lambda a: a["id"])
        self.assertEqual(6, len(rows))
        by = {(a["source"], a["kind"], a["meta"]["store"], a["meta"]["count"], tuple(a["regions"])) for a in rows}
        self.assertEqual({("agent-a", "dispense", "gemstore+giststore", 2, ("smoother",)),
                          ("agent-a", "dispense", "gemstore", 1, ("smoother",)),
                          ("agent-a", "dispense", "gemstore+giststore", 0, tuple(stores.infra_regions())),
                          ("agent-b", "deposit", "giststore", 1, ("money",)),
                          ("agent-a", "deny-deposit", "giststore", 0, ("smoother",)),
                          ("agent-b", "deny-dispense", "gemstore", 0, ("money",))}, by)

    def test_the_log_lives_in_the_actionstore_and_validates_as_records(self):
        self.d.dispense("agent-a", regions=["smoother"])
        row = self.actions()[0]
        self.assertEqual([], schema.validate_record({k: v for k, v in row.items() if v is not None}, store="actionstore"))
        self.assertIsNone(row["weight"])


class NoAgentWritesDirectly(unittest.TestCase):
    def test_put_without_the_dispensers_token_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            lib.copy_stores(td, ["gemstore"])
            c = stores.connect("gemstore", td)
            try:
                for tok in (None, "dispenser", object()):
                    with self.assertRaises(PermissionError):
                        stores.put(c, "gemstore", {"id": "x", "ts": NOW, "regions": ["smoother"], "source": "agent-a", "weight": 0.5}, tok)
                self.assertEqual(0, stores.count(c))
            finally:
                c.close()

    def test_only_the_named_modules_call_put_or_grant_a_write_token(self):
        root = Path(__file__).resolve().parents[1] / "swarmdb"
        # proof.py and hammer.py are scratch-folder harnesses that seed or load test stores; nothing else may write
        allowed = {"dispenser.py", "rememberwhen.py", "actionlog.py", "hammer.py", "proof.py", "stores.py"}
        offenders = []
        for p in sorted(root.glob("*.py")):
            src = p.read_text(encoding="utf-8")
            if p.name not in allowed and re.search(r"stores\.put\(|grant_write\(|\bput\(", src):
                offenders.append(p.name)
        self.assertEqual([], offenders)


if __name__ == "__main__":
    unittest.main()
