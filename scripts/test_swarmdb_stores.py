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
SCRIPT = {"name": "nightly-prune", "version": 1, "language": "python", "purpose": "prune the decaying store"}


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

    def test_durability_wins_every_store_opens_with_synchronous_full(self):
        """Pre-answered pick (a): synchronous=FULL (2) for all six. Latency is measured, never bought by trading durability."""
        self.assertEqual("FULL", stores.load_spec()["pragmas"]["synchronous"])
        for n in NAMES:
            self.assertEqual(2, stores.describe(self.open(n))["synchronous"], n)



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
            stores.put(self.open("scriptstore"), "scriptstore", rec(1, weight=0.3, meta=SCRIPT), TOK)
        stores.put(self.open("scriptstore"), "scriptstore", rec(2, weight=None, meta=SCRIPT), TOK)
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


class Correlation(Base):
    """Spec: every agent/system action in the actionstore carries a correlation id."""

    def test_the_actionstore_requires_a_corr_and_no_other_store_does(self):
        c = self.open("actionstore")
        with self.assertRaises(schema.RecordError) as cm:
            stores.put(c, "actionstore", rec(1, weight=None, kind="dispense"), TOK)
        self.assertIn("corr", str(cm.exception))
        stores.put(c, "actionstore", rec(2, weight=None, kind="dispense", corr="dsp:1"), TOK)
        for n in ("gemstore", "giststore", "nmctstore"):
            stores.put(self.open(n), n, rec(3, weight=0.5), TOK)

    def test_a_corr_is_stored_queried_and_must_be_a_plain_id(self):
        c = self.open("giststore")
        stores.put(c, "giststore", rec(1, weight=None, corr="chain-a"), TOK)
        stores.put(c, "giststore", rec(2, weight=None, corr="chain-b"), TOK)
        stores.put(c, "giststore", rec(3, weight=None, corr="chain-a"), TOK)
        self.assertEqual(["r3", "r1"], [r["id"] for r in stores.query(c, corr="chain-a")])
        self.assertEqual("chain-b", stores.get(c, "r2")["corr"])
        for bad in ("", "has space", "x" * 65, "-lead"):
            with self.assertRaises(schema.RecordError, msg=repr(bad)):
                stores.put(c, "giststore", rec(9, weight=None, corr=bad), TOK)

    def test_a_slow_hold_event_carries_the_chain_of_the_record_being_written(self):
        c = self.open("giststore")
        seen = []
        stores.put(c, "giststore", rec(1, weight=None, corr="chain-z"), TOK, hold_sink=seen.append, threshold_ms=-1)
        self.assertEqual(["chain-z"], [e.get("corr") for e in seen])


class ScriptIndex(Base):
    """Spec: scriptstore is indexed by name, purpose and language."""

    def add(self, c, i, name, version, language, purpose, body="print(1)"):
        stores.put(c, "scriptstore", rec(i, weight=None, kind="script", body=body,
                                          meta={"name": name, "version": version, "language": language, "purpose": purpose}), TOK)

    def test_scripts_are_found_by_name_language_and_purpose(self):
        c = self.open("scriptstore")
        self.add(c, 1, "prune", 1, "python", "prune the decaying store")
        self.add(c, 2, "prune", 2, "python", "prune the decaying store, faster")
        self.add(c, 3, "snap", 1, "perl", "make a dated snapshot")
        self.add(c, 4, "probe", 1, "ruby", "latency probe")
        self.assertEqual(["prune", "prune"], [r["name"] for r in stores.find_scripts(c, name="prune")])
        self.assertEqual([2, 1], [r["version"] for r in stores.find_scripts(c, name="prune")])
        self.assertEqual(["snap"], [r["name"] for r in stores.find_scripts(c, language="perl")])
        self.assertEqual(["probe"], [r["name"] for r in stores.find_scripts(c, purpose="latency")])
        self.assertEqual([("probe", 1), ("prune", 2), ("snap", 1)], [(r["name"], r["version"]) for r in stores.find_scripts(c, latest_only=True)])
        self.assertEqual([], stores.find_scripts(c, name="prune", language="perl"))

    def test_a_script_without_a_findable_name_version_or_language_is_refused_and_writes_nothing(self):
        c = self.open("scriptstore")
        for meta in (None, {}, {"name": "x", "version": 1}, {"name": "x", "language": "go", "version": 0},
                     {"name": "", "version": 1, "language": "go"}, {"name": "x", "version": True, "language": "go"}):
            with self.assertRaises(stores.ScriptIndexError, msg=repr(meta)):
                stores.put(c, "scriptstore", rec(1, weight=None, **({"meta": meta} if meta is not None else {})), TOK)
        self.assertEqual(0, stores.count(c))
        self.assertEqual(0, c.execute("SELECT COUNT(*) FROM script_versions").fetchone()[0])

    def test_the_same_name_and_version_cannot_be_stored_twice_supersede_with_a_new_version(self):
        c = self.open("scriptstore")
        self.add(c, 1, "prune", 1, "python", "p")
        with self.assertRaises(stores.DuplicateId):
            self.add(c, 2, "prune", 1, "python", "p changed")
        self.assertEqual(1, stores.count(c))
        self.add(c, 3, "prune", 2, "python", "p changed")
        self.assertEqual(2, stores.count(c))

    def test_the_index_row_goes_with_the_record_and_hashes_the_body(self):
        import hashlib
        c = self.open("scriptstore")
        self.add(c, 1, "prune", 1, "python", "p", body="echo hi")
        self.assertEqual(hashlib.sha256(b"echo hi").hexdigest(), stores.find_scripts(c, name="prune")[0]["sha256"])
        c.execute("DELETE FROM records WHERE id='r1'")
        self.assertEqual(0, c.execute("SELECT COUNT(*) FROM script_versions").fetchone()[0])

    def test_other_stores_do_not_index_scripts(self):
        c = self.open("giststore")
        stores.put(c, "giststore", rec(1, weight=None), TOK)        # no meta needed
        self.assertNotIn("script_versions", stores.describe(c)["tables"])


class ProofStatus(Base):
    """Spec: nmctstore answers has-this-been-proven / has-it-failed."""

    def seal(self, c, i, kind, subject, ts_off):
        stores.put(c, "nmctstore", rec(i, weight=None, kind=kind, ts=1798502400 + ts_off, meta={"subject": subject}), TOK)

    def test_unknown_proven_and_failed(self):
        c = self.open("nmctstore")
        self.assertEqual("unknown", stores.proof_status(c, "claim-a")["status"])
        self.seal(c, 1, "seal", "claim-a", 10)
        self.assertEqual({"status": "proven", "seals": 1, "failures": 0, "latest": "r1"}, stores.proof_status(c, "claim-a"))
        self.seal(c, 2, "failure", "claim-a", 20)
        self.assertEqual("failed", stores.proof_status(c, "claim-a")["status"])
        self.seal(c, 3, "seal", "claim-a", 30)
        got = stores.proof_status(c, "claim-a")
        self.assertEqual(("proven", 2, 1, "r3"), (got["status"], got["seals"], got["failures"], got["latest"]))

    def test_a_failure_wins_a_same_second_tie_and_subjects_do_not_mix(self):
        c = self.open("nmctstore")
        stores.put(c, "nmctstore", {"id": "s1", "ts": 1798502500, "regions": ["gates"], "source": "t", "kind": "seal", "meta": {"subject": "x"}}, TOK)
        stores.put(c, "nmctstore", {"id": "f1", "ts": 1798502500, "regions": ["gates"], "source": "t", "kind": "failure", "meta": {"subject": "x"}}, TOK)
        self.assertEqual("failed", stores.proof_status(c, "x")["status"])
        self.assertEqual("unknown", stores.proof_status(c, "y")["status"])

    def test_other_kinds_do_not_count_as_a_verdict(self):
        c = self.open("nmctstore")
        stores.put(c, "nmctstore", rec(1, weight=None, kind="note", meta={"subject": "z"}), TOK)
        self.assertEqual("unknown", stores.proof_status(c, "z")["status"])


class VocabularyKind(Base):
    def test_exclude_kinds_leaves_bookkeeping_records_out_of_a_query(self):
        c = self.open("gemstore")
        stores.put(c, "gemstore", rec(1, kind="region"), TOK)
        stores.put(c, "gemstore", rec(2, kind="gem"), TOK)
        stores.put(c, "gemstore", rec(3), TOK)
        self.assertEqual(["r3", "r2"], [r["id"] for r in stores.query(c, exclude_kinds=["region"])])
        self.assertEqual(3, len(stores.query(c)))


class Batches(Base):
    """#516: one commit per batch. Durability stays FULL; the cost of a commit is shared by up to batch_max records."""

    def batch(self, n, start=0, **kw):
        return [rec(start + i, weight=0.5, **kw) for i in range(n)]

    def test_a_batch_is_written_in_one_transaction_and_counted(self):
        c = self.open("gemstore")
        self.assertEqual(50, stores.put_many(c, "gemstore", self.batch(50), TOK))
        self.assertEqual(50, stores.count(c))
        self.assertEqual(50, c.execute("SELECT COUNT(*) FROM record_regions").fetchone()[0])

    def test_one_commit_for_the_whole_batch(self):
        c = self.open("gemstore")
        before = c.execute("PRAGMA data_version").fetchone()[0]
        seen = []
        c.set_trace_callback(lambda sql: seen.append(sql.strip().upper()))
        stores.put_many(c, "gemstore", self.batch(30), TOK)
        c.set_trace_callback(None)
        self.assertEqual(1, sum(1 for q in seen if q == "COMMIT"), "one COMMIT, hence one fsync, for 30 records")
        self.assertEqual(1, sum(1 for q in seen if q.startswith("BEGIN")))

    def test_a_bad_record_anywhere_writes_nothing(self):
        c = self.open("gemstore")
        bad = self.batch(5) + [rec(99, regions=("nowhere",))]
        with self.assertRaises(schema.RecordError):
            stores.put_many(c, "gemstore", bad, TOK)
        self.assertEqual(0, stores.count(c))

    def test_a_duplicate_rolls_the_whole_batch_back(self):
        c = self.open("gemstore")
        stores.put(c, "gemstore", rec(3), TOK)
        with self.assertRaises(stores.DuplicateId):
            stores.put_many(c, "gemstore", self.batch(6), TOK)          # r3 exists
        self.assertEqual(1, stores.count(c))
        with self.assertRaises(stores.DuplicateId):
            stores.put_many(c, "gemstore", [rec(50), rec(50)], TOK)     # twice in the batch itself
        self.assertEqual(1, stores.count(c))
        self.assertFalse(c.in_transaction)

    def test_the_batch_is_bounded_because_it_holds_the_write_slot(self):
        c = self.open("gemstore")
        limit = stores.load_spec()["batch_max"]
        self.assertEqual(200, limit)
        stores.put_many(c, "gemstore", self.batch(limit), TOK)
        with self.assertRaises(ValueError):
            stores.put_many(c, "gemstore", self.batch(limit + 1, start=1000), TOK)
        self.assertEqual(limit, stores.count(c))

    def test_put_chunks_loads_more_than_one_batch(self):
        c = self.open("gemstore")
        self.assertEqual(450, stores.put_chunks(c, "gemstore", self.batch(450), TOK))
        self.assertEqual(450, stores.count(c))

    def test_an_empty_batch_is_a_no_op_and_a_token_is_still_needed(self):
        c = self.open("gemstore")
        self.assertEqual(0, stores.put_many(c, "gemstore", [], TOK))
        with self.assertRaises(PermissionError):
            stores.put_many(c, "gemstore", self.batch(1), "not-a-token")

    def test_scripts_in_a_batch_are_indexed_too_and_a_slow_hold_carries_the_chain(self):
        c = self.open("scriptstore")
        recs = [rec(i, weight=None, meta={"name": f"s{i}", "version": 1, "language": "go", "purpose": "p"}) for i in range(3)]
        seen = []
        stores.put_many(c, "scriptstore", recs, TOK, hold_sink=seen.append, threshold_ms=-1, corr="batch-1")
        self.assertEqual(3, len(stores.find_scripts(c)))
        self.assertEqual(["batch-1"], [e.get("corr") for e in seen])


if __name__ == "__main__":
    unittest.main()
