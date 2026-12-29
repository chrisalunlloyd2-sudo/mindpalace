#!/usr/bin/env python3
"""TODO 2: six separate SQLite stores built from the store table (data/stores.json), each healthy and WAL.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_stores
"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from swarmdb import SCHEMA_VERSION, schema, stores  # noqa: E402
import swarmdb_testlib as lib  # noqa: E402

NAMES = ["gemstore", "giststore", "nmctstore", "scriptstore", "rememberwhen", "actionstore"]
TOK = stores.grant_write("dispenser")


def rec(i, regions=("smoother",), ts=1798502400, weight=0.5, source="t", **kw):
    r = {"id": f"r{i}", "ts": ts + i, "regions": list(regions), "source": source}
    if weight is not None:
        r["weight"] = weight
    r.update(kw)
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        self.conns = {}

    def open(self, name):
        if not (self.dir / f"{name}.sqlite").exists():
            lib.copy_stores(self.dir, [name])          # cached empty store; creation itself is proved in Real
        c = stores.connect(name, self.dir)
        self.addCleanup(c.close)
        return c


class Real(unittest.TestCase):
    """The six stores created from nothing, for real, once per class (about 3 s each on a loaded disk)."""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._td.name)
        cls.conns = {n: stores.connect(n, cls.dir) for n in NAMES}

    @classmethod
    def tearDownClass(cls):
        for c in cls.conns.values():
            c.close()
        cls._td.cleanup()

    def open(self, name):
        return self.conns[name]


class Table(Base):
    def test_the_table_names_exactly_the_six_stores_each_with_its_own_file(self):
        spec = stores.load_spec()
        self.assertEqual(sorted(NAMES), sorted(spec["stores"]))
        files = [s["file"] for s in spec["stores"].values()]
        self.assertEqual(6, len(set(files)))

    def test_every_store_names_what_it_holds_and_its_query_surface(self):
        for n, s in stores.load_spec()["stores"].items():
            self.assertTrue(s["holds"], n)
            self.assertTrue(s["query_surface"], n)



class Health(Real):
    def test_six_files_appear_and_nothing_else(self):
        self.assertEqual(sorted(f"{n}.sqlite" for n in NAMES), sorted(p.name for p in self.dir.glob("*.sqlite")))

    def test_integrity_and_quick_check_pass_on_all_six(self):
        for n in NAMES:
            self.assertEqual(("ok", "ok"), stores.integrity(self.open(n)), n)


    def test_schema_version_is_set_in_both_places(self):
        for n in NAMES:
            c = self.open(n)
            self.assertEqual(SCHEMA_VERSION, c.execute("PRAGMA user_version").fetchone()[0], n)
            self.assertEqual(str(SCHEMA_VERSION), c.execute("SELECT value FROM store_meta WHERE key='schema_version'").fetchone()[0], n)
            self.assertEqual(n, c.execute("SELECT value FROM store_meta WHERE key='store'").fetchone()[0], n)

    def test_common_and_extra_tables_exist(self):
        for n in NAMES:
            tabs = stores.describe(self.open(n))["tables"]
            for t in ("records", "record_regions", "store_meta"):
                self.assertIn(t, tabs, n)
        self.assertIn("memory_state", stores.describe(self.open("rememberwhen"))["tables"])
        self.assertIn("script_versions", stores.describe(self.open("scriptstore"))["tables"])
        self.assertNotIn("memory_state", stores.describe(self.open("gemstore"))["tables"])



class Locking(Real):
    def test_every_store_opens_in_wal_with_a_busy_timeout_and_normal_locking(self):
        for n in NAMES:
            d = stores.describe(self.open(n))
            self.assertEqual("wal", d["journal_mode"], n)
            self.assertEqual(5000, d["busy_timeout_ms"], n)
            self.assertEqual("normal", d["locking_mode"], n)
            self.assertEqual(1, d["synchronous"], n)



class Reopen(Base):
    def test_integrity_still_passes_after_writes(self):
        c = self.open("gemstore")
        for i in range(50):
            stores.put(c, "gemstore", rec(i), TOK)
        self.assertEqual(("ok", "ok"), stores.integrity(c))

    def test_reopening_keeps_data_and_does_not_rebuild_the_schema(self):
        c = self.open("gemstore")
        stores.put(c, "gemstore", rec(1), TOK)
        made = c.execute("SELECT value FROM store_meta WHERE key='created_ts'").fetchone()[0]
        c.close()
        c2 = stores.connect("gemstore", self.dir)
        self.addCleanup(c2.close)
        self.assertEqual(1, stores.count(c2))
        self.assertEqual(made, c2.execute("SELECT value FROM store_meta WHERE key='created_ts'").fetchone()[0])

    def test_a_missing_store_is_not_created_when_create_is_false(self):
        with self.assertRaises(FileNotFoundError):
            stores.connect("gemstore", self.dir, create=False)
        self.assertEqual([], list(self.dir.glob("*.sqlite")))

    def test_the_busy_timeout_can_be_set_per_connection(self):
        c = stores.connect("gemstore", self.dir, busy_timeout_ms=1234)
        self.addCleanup(c.close)
        self.assertEqual(1234, stores.describe(c)["busy_timeout_ms"])


class Writes(Base):
    def test_a_write_without_a_token_is_refused(self):
        c = self.open("gemstore")
        with self.assertRaises(PermissionError):
            stores.put(c, "gemstore", rec(1), None)
        self.assertEqual(0, stores.count(c))

    def test_only_named_writers_get_a_token(self):
        for who in ("some-agent", "agent-x", ""):
            with self.assertRaises(PermissionError):
                stores.grant_write(who)
        for who in ("dispenser", "dbwarden", "actionlog", "rememberwhen"):
            self.assertEqual(who, stores.grant_write(who).holder)

    def test_an_invalid_record_writes_nothing(self):
        c = self.open("gemstore")
        for bad in (rec(1, regions=("nowhere",)), rec(2, weight=None), {"id": "x"}):
            with self.assertRaises(schema.RecordError):
                stores.put(c, "gemstore", bad, TOK)
        self.assertEqual(0, stores.count(c))
        self.assertEqual(0, c.execute("SELECT COUNT(*) FROM record_regions").fetchone()[0])

    def test_the_store_table_sets_the_weight_rule(self):
        with self.assertRaises(schema.RecordError):
            stores.put(self.open("scriptstore"), "scriptstore", rec(1, weight=0.3), TOK)
        stores.put(self.open("scriptstore"), "scriptstore", rec(2, weight=None), TOK)
        stores.put(self.open("giststore"), "giststore", rec(3, weight=None), TOK)

    def test_a_duplicate_id_is_refused_and_leaves_the_store_unchanged(self):
        c = self.open("gemstore")
        stores.put(c, "gemstore", rec(1, regions=("money", "quorum")), TOK)
        with self.assertRaises(stores.DuplicateId):
            stores.put(c, "gemstore", rec(1, regions=("hive",)), TOK)
        self.assertEqual(1, stores.count(c))
        self.assertEqual(["money", "quorum"], stores.get(c, "r1")["regions"])

    def test_a_failure_inside_the_transaction_rolls_everything_back(self):
        c = self.open("gemstore")

        def boom(conn):
            raise RuntimeError("extra step failed")
        with self.assertRaises(RuntimeError):
            stores.put(c, "gemstore", rec(1), TOK, after=boom)
        self.assertEqual(0, stores.count(c))
        self.assertEqual(0, c.execute("SELECT COUNT(*) FROM record_regions").fetchone()[0])
        self.assertFalse(c.in_transaction)

    def test_stores_do_not_see_each_others_records(self):
        stores.put(self.open("gemstore"), "gemstore", rec(1), TOK)
        self.assertEqual(0, stores.count(self.open("giststore")))

    def test_deleting_a_record_removes_its_regions(self):
        c = self.open("gemstore")
        stores.put(c, "gemstore", rec(1, regions=("money", "hive")), TOK)
        c.execute("DELETE FROM records WHERE id='r1'")
        self.assertEqual(0, c.execute("SELECT COUNT(*) FROM record_regions").fetchone()[0])


class Queries(Base):
    def setUp(self):
        super().setUp()
        self.c = self.open("gemstore")
        for i, (regs, w, src) in enumerate([(("smoother",), 0.2, "a"), (("money",), 0.9, "b"), (("smoother", "money"), 0.5, "a"),
                                            (("hive",), 0.7, "c"), (("quorum", "hive"), 0.1, "b")]):
            stores.put(self.c, "gemstore", rec(i, regs, weight=w, source=src), TOK)

    def ids(self, rows):
        return [r["id"] for r in rows]

    def test_any_of_the_regions_matches(self):
        self.assertEqual(["r2", "r0"], self.ids(stores.query(self.c, regions=["smoother"])))
        self.assertEqual(["r4", "r3", "r2", "r1"], self.ids(stores.query(self.c, regions=["money", "hive"])))

    def test_no_region_filter_returns_everything_newest_first(self):
        self.assertEqual(["r4", "r3", "r2", "r1", "r0"], self.ids(stores.query(self.c)))

    def test_order_by_weight_and_limit(self):
        self.assertEqual(["r1", "r3"], self.ids(stores.query(self.c, order="weight", limit=2)))

    def test_since_and_source_filters(self):
        self.assertEqual(["r4", "r3"], self.ids(stores.query(self.c, since=1798502400 + 3)))
        self.assertEqual(["r2", "r0"], self.ids(stores.query(self.c, source="a")))

    def test_a_returned_record_carries_all_its_regions_sorted(self):
        self.assertEqual(["money", "smoother"], stores.query(self.c, regions=["smoother"])[0]["regions"])

    def test_an_unknown_region_in_a_query_matches_nothing(self):
        self.assertEqual([], stores.query(self.c, regions=["nowhere"]))


if __name__ == "__main__":
    unittest.main()
