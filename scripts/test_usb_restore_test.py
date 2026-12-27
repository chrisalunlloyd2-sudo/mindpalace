#!/usr/bin/env python3
"""Tests for scripts/usb_restore_test.py (#456 deterministic restore test)."""
import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "usb_restore_test.py"


def load():
    spec = importlib.util.spec_from_file_location("usb_restore_t", TOOL)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def make_tree(base: Path, drop=None, corrupt=None, empty=None):
    """Build a valid fake USB tree; drop/corrupt/empty a relative path."""
    for rel in ("C/AIGEN_SYS/db/kg_graph.db", "C/AIGEN_SYS/db/mind_palace.db",
                "C/AppData/Local/hermes/state.db"):
        if rel == drop:
            continue
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel == corrupt:
            p.write_bytes(b"NOT A SQLITE FILE" * 20)
        elif rel == empty:
            p.write_bytes(b"")
        else:
            con = sqlite3.connect(p)
            con.execute("CREATE TABLE t(x)")
            con.execute("INSERT INTO t VALUES (1)")
            con.commit()
            con.close()
    for rel in ("C/AppData/Local/hermes/cron/jobs.json", "C/AppData/Local/hermes/config.yaml"):
        if rel == drop:
            continue
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if rel == empty:
            p.write_bytes(b"")
        else:
            p.write_text('{"ok": true}\n' if rel.endswith(".json") else "key: v\n", encoding="utf-8")
    for d in ("C/AppData/Local/hermes/skills", "C/AIGEN_SYS/reports",
              "C/AppData/Local/hermes/cron", "C/AIGEN_SYS/databases",
              "C/AIGEN_SYS/repos", "C/databases"):
        if d == drop:
            continue
        dd = base / d
        dd.mkdir(parents=True, exist_ok=True)
        (dd / ("sample_%s.txt" % dd.name)).write_text("hello " + dd.name, encoding="utf-8")
    return base


class UsbRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_good_tree_passes(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb")
            ok, msg = self.m.run(usb, None)
            self.assertTrue(ok, msg)
            self.assertIn("RESTORE TEST PASS", msg)
            self.assertIn("restored 5 files", msg)

    def test_missing_critical_fails(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb", drop="C/AIGEN_SYS/db/kg_graph.db")
            ok, msg = self.m.run(usb, None)
            self.assertFalse(ok)
            self.assertIn("missing critical", msg)

    def test_corrupt_sqlite_fails(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb", corrupt="C/AppData/Local/hermes/state.db")
            ok, msg = self.m.run(usb, None)
            self.assertFalse(ok)
            self.assertIn("state.db", msg)

    def test_empty_critical_fails(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb", empty="C/AppData/Local/hermes/cron/jobs.json")
            ok, msg = self.m.run(usb, None)
            self.assertFalse(ok)
            self.assertIn("empty", msg)

    def test_restore_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb")
            orig = self.m.shutil.copyfile

            def evil(src, dst):
                orig(src, dst)
                with open(dst, "ab") as f:
                    f.write(b"X")  # tamper the "restored" file

            self.m.shutil.copyfile = evil
            try:
                ok, msg = self.m.run(usb, None)
            finally:
                self.m.shutil.copyfile = orig
            self.assertFalse(ok)
            self.assertIn("restored copy differs", msg)

    def test_drift_reported_but_passes(self):
        with tempfile.TemporaryDirectory() as td:
            usb = make_tree(Path(td) / "usb")
            src = make_tree(Path(td) / "src")
            con = sqlite3.connect(src / "C/AppData/Local/hermes/state.db")
            con.execute("INSERT INTO t VALUES (2)")
            con.commit()
            con.close()
            ok, msg = self.m.run(usb, src)
            self.assertTrue(ok, msg)
            self.assertIn("drift=", msg)
            self.assertNotIn("drift=0", msg)


class MutationBoundaryTests(unittest.TestCase):
    """Boundary/condition cases from the mutation harness (L62/L76/L81/L98/L100/L102)."""

    def setUp(self):
        self.m = load()

    def test_chunk_digest_exact_chunk_size(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "one.bin"
            data = b"x" * self.m.CHUNK
            p.write_bytes(data)
            self.assertEqual(hashlib.sha256(data).hexdigest(), self.m.chunk_digest(p))
            q = Path(td) / "more.bin"
            data2 = b"y" * self.m.CHUNK + b"z"
            q.write_bytes(data2)
            want = hashlib.sha256(data2[:self.m.CHUNK] + data2[-self.m.CHUNK:]).hexdigest()
            self.assertEqual(want, self.m.chunk_digest(q))

    def test_sqlite_ok_64mib_size_is_still_checked(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "big.db"
            with open(p, "wb") as f:
                f.write(self.m.SQLITE_MAGIC)
                f.seek((64 << 20) - 1)
                f.write(b"\x00")
            self.assertEqual(64 << 20, p.stat().st_size)
            self.assertNotEqual("", self.m.sqlite_ok(p))   # exactly 64 MiB is inside the check

    def test_sqlite_ok_quick_check_row_is_honoured(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hdr.db"
            p.write_bytes(self.m.SQLITE_MAGIC + b"\x00" * 100)

            class Cur:
                def fetchone(self):
                    return ("*** in database main ***",)

            class Con:
                def execute(self, *a):
                    return Cur()

                def close(self):
                    pass

            orig = self.m.sqlite3.connect
            self.m.sqlite3.connect = lambda *a, **k: Con()
            try:
                out = self.m.sqlite_ok(p)
            finally:
                self.m.sqlite3.connect = orig
            self.assertIn("quick_check", out)

    def test_sample_restore_ignores_empty_files(self):
        with tempfile.TemporaryDirectory() as td:
            usb = Path(td) / "usb"
            out = Path(td) / "out"
            out.mkdir()
            d = usb / self.m.SAMPLE_DIRS[0]
            d.mkdir(parents=True)
            for i in range(self.m.SAMPLE_N):
                (d / ("empty%d.txt" % i)).write_bytes(b"")
            ok, msg = self.m.sample_restore(usb, out)
            self.assertFalse(ok)
            self.assertIn("only 0/%d" % self.m.SAMPLE_N, msg)

    def test_sample_restore_picks_exactly_sample_n(self):
        with tempfile.TemporaryDirectory() as td:
            usb = Path(td) / "usb"
            out = Path(td) / "out"
            out.mkdir()
            for rel, n in ((self.m.SAMPLE_DIRS[0], self.m.SAMPLE_N + 2),
                           (self.m.SAMPLE_DIRS[1], 3)):
                d = usb / rel
                d.mkdir(parents=True)
                for i in range(n):
                    (d / ("f%d.txt" % i)).write_bytes(("data-%d" % i).encode())
            ok, msg = self.m.sample_restore(usb, out)
            self.assertTrue(ok, msg)
            self.assertEqual("restored %d files" % self.m.SAMPLE_N, msg)


if __name__ == "__main__":
    unittest.main()
