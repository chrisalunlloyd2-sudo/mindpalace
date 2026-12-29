#!/usr/bin/env python3
"""Store registry (build step 1): one entry per store with its local path and schema version; tailnet addresses are data, never code.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_registry
"""
import copy
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from swarmdb import registry as G, schema, stores  # noqa: E402

FIX_VOCAB = schema.load_vocabulary(schema.FIXTURES / "regions.jsonl")[0]
NAMES = ["gemstore", "giststore", "nmctstore", "scriptstore", "rememberwhen", "actionstore"]


def entries():
    return copy.deepcopy(schema.load_jsonl(schema.FIXTURES / "registry.jsonl"))


def problems(es):
    return G.validate_entries(es, vocabulary=FIX_VOCAB)


class Fixture(unittest.TestCase):
    def test_the_fixture_has_one_valid_entry_per_store(self):
        es = entries()
        self.assertEqual(6, len(es))
        self.assertEqual(sorted(NAMES), sorted(e["store"] for e in es))
        self.assertEqual([], problems(es))

    def test_the_default_registry_loads_with_the_data_directory_in_use(self):
        es = G.load_registry(vocabulary=schema.load_vocabulary()[0])
        self.assertEqual(sorted(NAMES), sorted(e["store"] for e in es))

    def test_a_path_resolves_under_the_base_folder_and_matches_the_store_table(self):
        es = entries()
        for n in NAMES:
            self.assertEqual(Path("/base") / stores.load_spec()["stores"][n]["file"], G.resolve(es, n, "/base"))

    def test_no_tailnet_address_is_filed_yet_and_one_reads_back_as_node_port(self):
        es = entries()
        self.assertIsNone(G.tailnet(es, "gemstore"))
        es[0]["tailnet"] = {"node": "node-1", "port": 7001}
        self.assertEqual([], problems(es))
        self.assertEqual("node-1:7001", G.tailnet(es, es[0]["store"]))

    def test_the_schema_version_is_read_from_the_entry(self):
        self.assertEqual(1, G.expected_schema_version(entries(), "gemstore"))
        with self.assertRaises(KeyError):
            G.entry(entries(), "nope")


class Rejections(unittest.TestCase):
    def test_a_missing_store_a_duplicate_and_an_unknown_store_are_refused(self):
        es = entries()
        self.assertTrue(any("has no registry entry" in p for p in problems(es[1:])))
        self.assertTrue(any("listed twice" in p for p in problems(es + [dict(es[0], id="store:dup")])))
        bad = dict(es[0], id="store:x", store="nostore")
        self.assertTrue(any("unknown store" in p for p in problems(es + [bad])))

    def test_paths_must_be_relative_and_stay_inside_the_base_folder(self):
        for bad in ("C:/x/gemstore.sqlite", "/abs/gemstore.sqlite", "../gemstore.sqlite", "a/../../b.sqlite", "a b.sqlite", "", "\\\\host\\share\\g.sqlite"):
            es = entries()
            es[0]["path"] = bad
            self.assertTrue(problems(es), repr(bad))
        es = entries()
        es[0]["path"] = "stores/live/gemstore.sqlite"
        self.assertEqual([], problems(es))

    def test_a_tailnet_block_is_null_or_exactly_node_and_port(self):
        for bad in ({"node": "n"}, {"node": "", "port": 5}, {"node": "n", "port": 0}, {"node": "n", "port": 70000}, {"node": "n", "port": True},
                    {"node": "n", "port": 5, "extra": 1}, "n:5", 5):
            es = entries()
            es[0]["tailnet"] = bad
            self.assertTrue(problems(es), repr(bad))

    def test_the_schema_version_must_be_a_positive_integer(self):
        for bad in (0, -1, "1", 1.5, True, None):
            es = entries()
            es[0]["schema_version"] = bad
            self.assertTrue(problems(es), repr(bad))

    def test_unknown_fields_and_a_missing_envelope_are_refused(self):
        es = entries()
        es[0]["address"] = "x"
        self.assertTrue(any("unknown field" in p for p in problems(es)))
        es = entries()
        del es[0]["regions"]
        self.assertTrue(any("regions" in p for p in problems(es)))

    def test_load_registry_raises_listing_every_problem(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "registry.jsonl"
            f.write_text("\n".join(json.dumps(e) for e in entries()[2:]) + "\n", encoding="utf-8")
            with self.assertRaises(G.RegistryError) as cm:
                G.load_registry(f, vocabulary=FIX_VOCAB)
            self.assertGreaterEqual(len(cm.exception.errors), 2)


class AgentsNeverHardcodeANode(unittest.TestCase):
    """Spec: agents never hardcode a node. No source or data file under swarmdb/ carries an address or a tailnet host name."""

    ADDR = re.compile(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\.ts\.net\b|\bhttps?://|\b[A-Za-z0-9-]+\.local\b")

    def test_no_address_is_written_anywhere_in_the_package(self):
        hits = []
        for p in sorted((Path(__file__).resolve().parents[1] / "swarmdb").rglob("*")):
            if p.is_file() and p.suffix in (".py", ".json", ".jsonl", ".md"):
                for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                    if self.ADDR.search(line):
                        hits.append(f"{p.name}:{n}")
        self.assertEqual([], hits)


if __name__ == "__main__":
    unittest.main()
