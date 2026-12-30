#!/usr/bin/env python3
"""TODO 6: the agent roster is JSONL data that validates against its schema; permissions come from it.

Run with:  python -m unittest scripts.test_swarmdb_roster
SWARMDB_DATA=<dir with regions.jsonl and roster.jsonl> also checks the real (private) roster; without it that case is SKIPPED, loudly.
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import roster as R, schema  # noqa: E402

ALL = ["gemstore", "giststore", "nmctstore", "scriptstore", "rememberwhen", "actionstore"]
FIXTURE = schema.FIXTURES / "roster.jsonl"


def entry(**over):
    e = {"id": "agent:x", "ts": 1798502400, "regions": ["money"], "source": "t", "name": "x", "role": "an example", "lane": "Act",
         "stores_read": ["gemstore"], "stores_deposit": ["giststore"], "status": "proposed",
         "classification": "llm", "stage": "SUGGEST", "cadence": "20/day", "state_inputs": ["gemstore"],
         "perspective": "sees gemstore through the dispenser, region money only"}
    e.update(over)
    return e


def problems(*entries):
    return R.validate_entries(list(entries), vocabulary=schema.load_vocabulary(schema.FIXTURES / "regions.jsonl")[0])


class Fixture(unittest.TestCase):
    def test_the_fixture_roster_validates_and_the_count_is_the_line_count(self):
        entries = R.load_roster(FIXTURE) if not os.environ.get("SWARMDB_DATA") else schema.load_jsonl(FIXTURE)
        lines = [l for l in FIXTURE.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(lines), len(entries))
        self.assertEqual(4, len(entries))
        self.assertEqual([], problems(*entries))

    def test_every_entry_lists_stores_and_regions(self):
        for e in schema.load_jsonl(FIXTURE):
            self.assertTrue(e["regions"], e["name"])
            self.assertTrue(e["stores_read"] or e["stores_deposit"], e["name"])

    def test_dbwarden_and_dispenser_are_seeded_with_the_right_access(self):
        by = {e["name"]: e for e in schema.load_jsonl(FIXTURE)}
        self.assertEqual(ALL, sorted(by["dbwarden"]["stores_read"], key=ALL.index))
        self.assertEqual(["actionstore"], by["dbwarden"]["stores_deposit"])
        self.assertEqual(sorted(ALL), sorted(by["dispenser"]["stores_read"]))
        self.assertEqual(sorted(ALL), sorted(by["dispenser"]["stores_deposit"]))

    @unittest.skipUnless(os.environ.get("SWARMDB_DATA"), "SKIPPED: SWARMDB_DATA not set; the real (private) roster is not checked here")
    def test_the_real_roster_has_every_seeded_agent_and_validates(self):
        entries = R.load_roster(schema.data_dir() / "roster.jsonl")
        expected = json.loads((schema.data_dir() / "roster.expected.json").read_text(encoding="utf-8"))["names"]    # kept with the private roster
        self.assertEqual(len(expected), len(entries))
        self.assertEqual(sorted(expected), sorted(e["name"] for e in entries))
        self.assertEqual(len(expected), len(set(expected)))
        for e in entries:
            self.assertTrue(e["regions"] and (e["stores_read"] or e["stores_deposit"]), e["name"])

    @unittest.skipUnless(os.environ.get("SWARMDB_DATA"), "SKIPPED: SWARMDB_DATA not set; the real (private) roster is not checked here")
    def test_the_real_roster_carries_the_values_the_stages_spec_settles(self):
        """The stages spec settles a cadence for four agents (the expected values are kept with the private roster), a stage for others, and that BUILD is deterministic."""
        by = {e["name"]: e for e in R.load_roster(schema.data_dir() / "roster.jsonl")}
        want = json.loads((schema.data_dir() / "roster.expected.json").read_text(encoding="utf-8"))["settled"]      # kept with the private roster
        self.assertGreaterEqual(len(want), 5)
        for name, fields in want.items():
            for f, v in fields.items():
                self.assertEqual(v, by[name][f], f"{name}.{f}")
                self.assertIn(f, by[name]["meta"]["settled_by_spec"], f"{name}.{f} must be marked as settled by the spec")
        self.assertEqual(16, len(by))
        self.assertTrue(all(e["classification"] in ("llm", "deterministic") for e in by.values()))

    def test_the_fixture_entries_are_classified_and_say_what_they_knew(self):
        for e in schema.load_jsonl(FIXTURE):
            self.assertIn(e["classification"], ("llm", "deterministic"), e["name"])
            self.assertTrue(e["perspective"].strip() and e["cadence"], e["name"])
            self.assertTrue(set(e["state_inputs"]) <= set(e["stores_read"]), e["name"])


class Rejections(unittest.TestCase):
    def test_a_valid_entry_passes(self):
        self.assertEqual([], problems(entry()))

    def test_each_required_field_is_required(self):
        for f in ("name", "role", "lane", "stores_read", "stores_deposit", "status", "regions", "id", "ts", "source",
                  "classification", "stage", "cadence", "state_inputs", "perspective"):
            e = entry()
            del e[f]
            self.assertTrue(any(f"missing required field {f!r}" in p for p in problems(e)), f)

    def test_a_bad_status_an_unknown_store_and_an_unknown_region_are_refused(self):
        self.assertTrue(any("status must be one of" in p for p in problems(entry(status="asleep"))))
        self.assertTrue(any("unknown store 'banana'" in p for p in problems(entry(stores_read=["banana"]))))
        self.assertTrue(any("unknown region code" in p for p in problems(entry(regions=["nowhere"]))))

    def test_a_store_or_alias_named_twice_in_one_list_is_refused(self):
        self.assertTrue(any("repeats a name" in p for p in problems(entry(stores_read=["gemstore", "gemstore"]))))
        self.assertTrue(any("repeats a name" in p for p in problems(entry(stores_deposit=["giststore", "giststore"]))))
        self.assertEqual([], [p for p in problems(entry(stores_read=["gemstore", "giststore"]))], "two different stores are fine")

    def test_an_entry_with_no_store_at_all_is_refused(self):
        self.assertTrue(any("lists no store" in p for p in problems(entry(stores_read=[], stores_deposit=[]))))

    def test_duplicate_names_and_ids_are_refused(self):
        p = problems(entry(), entry(id="agent:y"))
        self.assertTrue(any("duplicate name 'x'" in x for x in p))
        p = problems(entry(), entry(name="y"))
        self.assertTrue(any("duplicate id 'agent:x'" in x for x in p))

    def test_aliases_must_be_a_list_of_names_and_unknown_fields_are_refused(self):
        self.assertTrue(problems(entry(aliases="Other-Name")))
        self.assertEqual([], problems(entry(aliases=["Other"])))
        self.assertTrue(any("unknown field 'mood'" in p for p in problems(entry(mood="x"))))

    def test_a_non_object_line_is_refused_not_crashed(self):
        self.assertTrue(problems("not an object"))

    def test_load_roster_raises_listing_every_problem(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "roster.jsonl"
            bad = entry(status="asleep", stores_read=["banana"])
            p.write_text(json.dumps(bad) + "\n", encoding="utf-8")
            with self.assertRaises(R.RosterError) as cm:
                R.load_roster(p)
            self.assertGreaterEqual(len(cm.exception.errors), 2)

    def test_a_line_that_is_not_json_is_named(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "roster.jsonl"
            p.write_text("{not json}\n", encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                schema.load_jsonl(p)
            self.assertIn("line 1", str(cm.exception))


class Permissions(unittest.TestCase):
    def setUp(self):
        self.r = R.Roster([entry(name="reader", id="agent:reader", stores_read=["gemstore"], stores_deposit=[], regions=["smoother"]),
                           entry(name="dep", id="agent:dep", stores_read=[], stores_deposit=["giststore"], regions=["money", "hive"],
                                 aliases=["Depper"]),
                           entry(name="gone", id="agent:gone", stores_read=["gemstore"], stores_deposit=["giststore"], status="retired")])

    def test_read_follows_the_list(self):
        self.assertTrue(self.r.may_read("reader", "gemstore"))
        self.assertFalse(self.r.may_read("reader", "giststore"))
        self.assertFalse(self.r.may_read("dep", "gemstore"))

    def test_deposit_needs_the_store_and_regions_the_agent_holds(self):
        self.assertTrue(self.r.may_deposit("dep", "giststore", ["money"]))
        self.assertTrue(self.r.may_deposit("dep", "giststore", ["money", "hive"]))
        self.assertFalse(self.r.may_deposit("dep", "giststore", ["money", "release"]))
        self.assertFalse(self.r.may_deposit("dep", "gemstore", ["money"]))
        self.assertFalse(self.r.may_deposit("reader", "giststore", ["smoother"]))

    def test_aliases_resolve_and_unknown_or_retired_agents_get_nothing(self):
        self.assertTrue(self.r.may_deposit("Depper", "giststore", ["money"]))
        self.assertFalse(self.r.may_read("nobody", "gemstore"))
        self.assertFalse(self.r.may_read("gone", "gemstore"))
        self.assertFalse(self.r.may_deposit("gone", "giststore", ["money"]))
        self.assertFalse(self.r.active("gone"))
        self.assertTrue(self.r.active("reader"))


class Stages(unittest.TestCase):
    """Stages/cycles component 7: classification, stage, cadence, state inputs, perspective; and the spec's own constraints."""

    def test_build_must_be_deterministic(self):
        self.assertEqual([], problems(entry(stage="BUILD", classification="deterministic", stores_deposit=["scriptstore"], cadence="on-demand")))
        self.assertTrue(any("BUILD must be deterministic" in p for p in problems(entry(stage="BUILD", classification="llm"))))

    def test_suggest_is_the_llm_stage(self):
        self.assertTrue(any("SUGGEST is the LLM stage" in p for p in problems(entry(stage="SUGGEST", classification="deterministic"))))
        self.assertEqual([], problems(entry(stage="SELECT", classification="deterministic", cadence="1/day")))

    def test_a_suggest_agent_never_commits_to_the_gem_or_seal_stores(self):
        for store in ("gemstore", "nmctstore"):
            self.assertTrue(any("never commits" in p and store in p for p in problems(entry(stores_deposit=[store]))), store)
        self.assertEqual([], problems(entry(stores_deposit=["giststore", "rememberwhen"])))
        self.assertEqual([], problems(entry(stage="SELECT", cadence="1/day", stores_deposit=["gemstore"])))        # the selecting stage may

    def test_a_state_input_must_be_a_store_the_agent_may_read(self):
        self.assertTrue(any("not a store this agent may read" in p for p in problems(entry(state_inputs=["actionstore"]))))
        self.assertEqual([], problems(entry(stores_read=["gemstore", "actionstore"], state_inputs=["actionstore"])))

    def test_cadence_takes_the_forms_the_spec_uses_and_nothing_loose(self):
        for good in ("on-demand", "continuous", "20/day", "1/day", "8 rounds/night"):
            self.assertEqual([], problems(entry(cadence=good)), good)
        for bad in ("", "often", "20 per day", "-1/day", "8 rounds", "1000/day", "8 rounds/night!"):
            self.assertTrue(problems(entry(cadence=bad)), repr(bad))

    def test_classification_and_stage_are_closed_sets(self):
        for f, bad in (("classification", "hybrid"), ("classification", ""), ("stage", "suggest"), ("stage", "DEPLOY"), ("perspective", ""), ("perspective", "x" * 301)):
            self.assertTrue(problems(entry(**{f: bad})), f"{f}={bad!r}")
        for st in ("SUGGEST", "SELECT", "BUILD", "VERIFY", "CORRELATE", "FEED", "SUPPORT"):
            cls = "deterministic" if st == "BUILD" else "llm"
            self.assertEqual([], problems(entry(stage=st, classification=cls, stores_deposit=["giststore"])), st)

    def test_knew_reports_the_inputs_and_regions_an_agent_could_see(self):
        r = R.Roster([entry(name="v", regions=["money", "hive"], state_inputs=["gemstore"])])
        self.assertEqual({"stores": ["gemstore"], "regions": ["money", "hive"], "perspective": "sees gemstore through the dispenser, region money only"}, r.knew("v"))
        self.assertIsNone(r.knew("nobody"))


class RegistryWiring(unittest.TestCase):
    """With a registry, every store a roster entry names must be one the registry knows."""

    VOCAB = schema.load_vocabulary(schema.FIXTURES / "regions.jsonl")[0]

    def reg(self, drop=()):
        return [e for e in schema.load_jsonl(schema.FIXTURES / "registry.jsonl") if e["store"] not in drop]

    def test_the_fixture_roster_is_valid_against_the_fixture_registry(self):
        self.assertEqual([], R.validate_entries(schema.load_jsonl(FIXTURE), self.VOCAB, registry=self.reg()))

    def test_a_store_without_a_registry_entry_is_named_for_each_field_that_uses_it(self):
        errs = R.validate_entries([entry(stores_read=["gemstore", "giststore"], stores_deposit=["giststore"], state_inputs=["gemstore", "giststore"])],
                                  self.VOCAB, registry=self.reg(drop=["giststore"]))
        self.assertEqual(3, len(errs), errs)
        self.assertTrue(all("giststore" in e and "no registry entry" in e for e in errs), errs)
        self.assertTrue(any("stores_read" in e for e in errs) and any("stores_deposit" in e for e in errs) and any("state_inputs" in e for e in errs))

    def test_no_registry_means_no_registry_check(self):
        self.assertEqual([], R.validate_entries([entry()], self.VOCAB))

    def test_load_roster_refuses_when_the_registry_lacks_a_store(self):
        with self.assertRaises(R.RosterError) as cm:
            R.load_roster(FIXTURE, registry=self.reg(drop=ALL))
        self.assertIn("no registry entry", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
