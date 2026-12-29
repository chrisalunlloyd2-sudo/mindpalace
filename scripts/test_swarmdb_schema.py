#!/usr/bin/env python3
"""TODO 1: the record envelope and the region vocabulary are DATA, and a record missing id, ts, regions or source is refused.

No network, no real stores.  Run with:  python -m unittest scripts.test_swarmdb_schema
SWARMDB_DATA=<dir with regions.jsonl> also checks the real (private) vocabulary; without it that case is SKIPPED, loudly.
"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import schema as S  # noqa: E402

POLICY = {"gemstore": "required", "giststore": "optional", "nmctstore": "optional",
          "scriptstore": "none", "rememberwhen": "required", "actionstore": "none"}
CORR = {"gemstore": "optional", "giststore": "optional", "nmctstore": "optional",
        "scriptstore": "optional", "rememberwhen": "optional", "actionstore": "required"}
SPEC_CODES = ["smoother", "quorum", "gates", "phone", "money", "hive", "release"]   # plus one more: the private code, or a stand-in in the public fixture
GOOD = {"id": "gem:2026-12-29:1", "ts": 1798502400, "regions": ["smoother", "quorum"], "source": "dispenser", "weight": 0.8,
        "kind": "gem", "body": "a short body", "meta": {"k": 1}}


def rec(**over):
    r = copy.deepcopy(GOOD)
    r.update(over)
    return r


def errs(r, store="gemstore"):
    return S.validate_record(r, store=store, weight_policy=POLICY, corr_policy=CORR)


class Required(unittest.TestCase):
    def test_a_complete_record_is_valid(self):
        self.assertEqual([], errs(GOOD))

    def test_missing_id_is_refused(self):
        r = rec(); del r["id"]
        self.assertIn("missing required field 'id'", errs(r))

    def test_missing_ts_is_refused(self):
        r = rec(); del r["ts"]
        self.assertIn("missing required field 'ts'", errs(r))

    def test_missing_regions_is_refused(self):
        r = rec(); del r["regions"]
        self.assertIn("missing required field 'regions'", errs(r))

    def test_missing_source_is_refused(self):
        r = rec(); del r["source"]
        self.assertIn("missing required field 'source'", errs(r))

    def test_null_counts_as_missing(self):
        for f in ("id", "ts", "regions", "source"):
            self.assertIn(f"missing required field {f!r}", errs(rec(**{f: None})), f)

    def test_all_four_missing_reports_all_four(self):
        e = errs({"body": "x", "weight": 0.5})
        for f in ("id", "ts", "regions", "source"):
            self.assertIn(f"missing required field {f!r}", e)

    def test_check_record_raises_with_every_problem(self):
        with self.assertRaises(S.RecordError) as cm:
            S.check_record({"weight": 7}, store="gemstore", weight_policy=POLICY)
        self.assertGreaterEqual(len(cm.exception.errors), 5)
        self.assertIn("missing required field 'id'", str(cm.exception))

    def test_a_non_object_is_refused_not_crashed(self):
        for bad in (None, [], "x", 3):
            self.assertEqual(["record is not an object"], errs(bad))


class Regions(unittest.TestCase):
    def test_empty_region_list_is_refused(self):
        self.assertIn("regions needs at least 1 region code", errs(rec(regions=[])))

    def test_unknown_region_code_is_refused(self):
        self.assertTrue(any("unknown region code 'banana'" in e for e in errs(rec(regions=["smoother", "banana"]))))

    def test_repeated_region_code_is_refused(self):
        self.assertIn("regions repeats a region code", errs(rec(regions=["money", "money"])))

    def test_regions_must_be_a_list_of_strings(self):
        for bad in ("money", ["money", 3], {"a": 1}, 5):
            self.assertIn("regions must be a list of region codes", errs(rec(regions=bad)), repr(bad))

    def test_the_vocabulary_is_a_parameter_not_baked_in(self):
        r = rec(regions=["alpha"])
        self.assertTrue(errs(r))
        self.assertEqual([], S.validate_record(r, store="gemstore", weight_policy=POLICY, vocabulary=["alpha"]))


class Types(unittest.TestCase):
    def test_ts_must_be_an_integer_not_text_float_or_bool(self):
        for bad in ("1798502400", 1798502400.5, True):
            self.assertIn("ts must be an integer", errs(rec(ts=bad)), repr(bad))

    def test_ts_range_is_enforced(self):
        self.assertTrue(any("below" in e for e in errs(rec(ts=5))))
        self.assertTrue(any("above" in e for e in errs(rec(ts=9999999999))))

    def test_id_and_source_must_be_plain_names(self):
        self.assertTrue(errs(rec(id="")))
        self.assertTrue(errs(rec(id=" spaced id")))
        self.assertTrue(errs(rec(source="")))
        self.assertTrue(errs(rec(source="has space")))
        self.assertTrue(errs(rec(id="x" * 129)))

    def test_unknown_fields_are_refused(self):
        self.assertIn("unknown field 'extra'", errs(rec(extra=1)))

    def test_meta_must_be_an_object_and_body_a_string(self):
        self.assertIn("meta must be an object", errs(rec(meta=[1])))
        self.assertIn("body must be a string", errs(rec(body=5)))


class SchemaCache(unittest.TestCase):
    """load_schema is cached by file time stamp so a batch is not re-parsed per record; the cache must hand out copies."""

    def test_editing_a_loaded_schema_in_place_does_not_change_the_next_load(self):
        a = S.load_schema()
        a["fields"]["regions"]["max_items"] = 1
        a["fields"].pop("weight")
        b = S.load_schema()
        self.assertEqual(8, b["fields"]["regions"]["max_items"])
        self.assertIn("weight", b["fields"])
        self.assertIsNot(a, b)

    def test_a_changed_schema_file_is_read_again(self):
        import json
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "s.json"
            f.write_text(json.dumps({"fields": {"a": 1}}), encoding="utf-8")
            self.assertEqual({"a": 1}, S.load_schema(f)["fields"])
            f.write_text(json.dumps({"fields": {"b": 2}}), encoding="utf-8")
            os.utime(f, ns=(1, f.stat().st_mtime_ns + 5_000_000))
            self.assertEqual({"b": 2}, S.load_schema(f)["fields"])


class Corr(unittest.TestCase):
    """Spec: every agent/system action carries a correlation id; the store table says where it is required."""

    def test_it_is_required_in_the_actionstore_only(self):
        r = rec(); r.pop("corr", None); del r["weight"]
        self.assertIn("missing required field 'corr'", errs(r, "actionstore"))
        for store in ("gemstore", "giststore", "nmctstore", "scriptstore", "rememberwhen"):
            self.assertNotIn("missing required field 'corr'", errs(r, store), store)

    def test_the_real_store_table_makes_exactly_the_actionstore_require_it(self):
        self.assertEqual({"actionstore"}, {n for n, v in S.load_corr_policy().items() if v == "required"})

    def test_a_corr_is_a_plain_bounded_id(self):
        for bad in ("", " ", "a b", "x" * 65, 5, ["a"], "-a"):
            self.assertTrue(errs(rec(corr=bad)), repr(bad))
        for good in ("a", "dsp:1798502400:7:ab12cd", "chain/1.2_x", "x" * 64):
            self.assertEqual([], errs(rec(corr=good)), good)


class Weight(unittest.TestCase):
    def test_weight_is_required_where_the_store_uses_it(self):
        r = rec(); del r["weight"]
        self.assertIn("missing required field 'weight'", errs(r, "gemstore"))
        self.assertIn("missing required field 'weight'", errs(r, "rememberwhen"))

    def test_weight_is_optional_in_optional_stores_and_absent_in_none_stores(self):
        r = rec(); del r["weight"]
        self.assertEqual([], errs(r, "giststore"))
        r["corr"] = "chain-1"
        self.assertEqual([], errs(r, "actionstore"))
        self.assertIn("weight is not used by this store", errs(rec(weight=0.5, corr="chain-1"), "actionstore"))

    def test_weight_range_and_type(self):
        for bad in (1.5, -0.1, float("nan"), float("inf"), True, "0.5"):
            self.assertTrue(errs(rec(weight=bad)), repr(bad))
        for good in (0, 1, 0.0, 1.0, 0.37):
            self.assertEqual([], errs(rec(weight=good)), repr(good))


class Vocabulary(unittest.TestCase):
    def test_fixture_vocabulary_has_the_named_codes_and_every_entry_is_a_valid_record(self):
        codes, recs = S.load_vocabulary(S.FIXTURES / "regions.jsonl")
        for c in SPEC_CODES:
            self.assertIn(c, codes)
        self.assertEqual(8, len(codes))
        for r in recs:
            self.assertEqual([], S.validate_record(r, store="gemstore", weight_policy=POLICY, vocabulary=codes), r["id"])

    def test_a_duplicate_code_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "regions.jsonl"
            line = json.dumps(dict(id="region:x", ts=1798502400, regions=["x"], source="s", weight=1.0))
            p.write_text(line + "\n" + line.replace("region:x", "region:y") + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                S.load_vocabulary(p)

    def test_a_region_record_naming_two_regions_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "regions.jsonl"
            p.write_text(json.dumps(dict(id="region:x", ts=1798502400, regions=["x", "y"], source="s")) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                S.load_vocabulary(p)

    def test_the_rules_are_data_changing_the_schema_file_changes_the_verdict(self):
        sch = S.load_schema()
        sch["fields"]["regions"]["max_items"] = 1
        self.assertTrue(any("more than 1" in e for e in S.validate_record(rec(), store="gemstore", weight_policy=POLICY, schema=sch)))
        self.assertEqual([], errs(rec()))

    def test_the_schema_file_names_the_envelope_fields(self):
        self.assertEqual({"id", "ts", "regions", "source", "weight", "corr", "kind", "body", "meta"}, set(S.load_schema()["fields"]))

    @unittest.skipUnless(os.environ.get("SWARMDB_DATA"), "SKIPPED: SWARMDB_DATA not set; the real (private) vocabulary is not checked here")
    def test_the_real_vocabulary_has_all_eight_codes(self):
        codes, recs = S.load_vocabulary()
        expected = json.loads((S.data_dir() / "regions.expected.json").read_text(encoding="utf-8"))["codes"]     # kept with the private vocabulary
        self.assertEqual(8, len(expected))
        for c in expected:
            self.assertIn(c, codes)
        self.assertEqual(len(expected), len(codes))
        for c in SPEC_CODES:
            self.assertIn(c, expected)
        for r in recs:
            self.assertEqual([], S.validate_record(r, store="gemstore", weight_policy=POLICY, vocabulary=codes), r["id"])


if __name__ == "__main__":
    unittest.main()
