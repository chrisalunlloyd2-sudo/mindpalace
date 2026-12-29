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
         "stores_read": ["gemstore"], "stores_deposit": ["giststore"], "status": "proposed"}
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


class Rejections(unittest.TestCase):
    def test_a_valid_entry_passes(self):
        self.assertEqual([], problems(entry()))

    def test_each_required_field_is_required(self):
        for f in ("name", "role", "lane", "stores_read", "stores_deposit", "status", "regions", "id", "ts", "source"):
            e = entry()
            del e[f]
            self.assertTrue(any(f"missing required field {f!r}" in p for p in problems(e)), f)

    def test_a_bad_status_an_unknown_store_and_an_unknown_region_are_refused(self):
        self.assertTrue(any("status must be one of" in p for p in problems(entry(status="asleep"))))
        self.assertTrue(any("unknown store 'banana'" in p for p in problems(entry(stores_read=["banana"]))))
        self.assertTrue(any("unknown region code" in p for p in problems(entry(regions=["nowhere"]))))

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


if __name__ == "__main__":
    unittest.main()
