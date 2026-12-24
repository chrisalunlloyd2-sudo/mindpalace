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


if __name__ == "__main__":
    unittest.main()
