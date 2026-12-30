#!/usr/bin/env python3
"""I3: dispense one packet for a named region and show its header lines only, proving the region fit. The check must be able to FAIL:
a header that carries another region, a packet whose printed headers and item list disagree, an empty packet and an unknown region all fail.

Temp folders only.  Run with:  python -m unittest scripts.test_swarmdb_spot
"""
import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import swarmdb_testlib as lib  # noqa: E402
from swarmdb import dispenser as D, proof, roster as R, stores  # noqa: E402

NOW = 1798502400 + 30 * 86400
ent = lambda name, read, dep, regions: {"id": "agent:" + name, "ts": 1798502400, "regions": regions, "source": "t", "name": name,  # noqa: E731
                                        "role": "x", "lane": "Act", "stores_read": read, "stores_deposit": dep, "status": "active"}
ROSTER = R.Roster([ent("agent-a", ["gemstore", "giststore"], [], ["smoother", "money", "hive"])])


class Stub:
    """A dispenser that returns a packet we wrote by hand, so a wrong packet can be shown to be caught."""

    def __init__(self, lines, items, tokens=40):
        self.pkt = types.SimpleNamespace(text="\n".join(lines) + "\n", items=items, tokens=tokens, budget=600, candidates=len(items))

    def dispense(self, who, regions=None):
        return self.pkt


TITLE = "PACKET v1 | for=agent-a | regions=smoother | stores=gemstore+giststore | n=2/2"
H1 = "[giststore] g1 | 2026-12-29 | smoother | w0.50 | seed | s0.500"
H2 = "[gemstore] m1 | 2026-12-28 | hive+smoother | w0.60 | seed | s0.400"
BAD = "[gemstore] x1 | 2026-12-28 | money | w0.60 | seed | s0.300"
BODY = "    [looks like a header] the first sentence of a body"


class Check(unittest.TestCase):
    def test_a_packet_whose_headers_all_carry_the_region_fits_and_the_body_and_footer_are_left_out(self):
        r = proof.spot(Stub([TITLE, H1, BODY, H2, "# 3 more not shown (budget)"], [{"regions": ["smoother"]}, {"regions": ["hive", "smoother"]}]), "agent-a", "smoother")
        self.assertEqual([H1, H2], r["headers"])
        self.assertEqual((TITLE, [True, True], [True, True], True), (r["title"], r["printed_fit"], r["listed_fit"], r["fit_ok"]))

    def test_a_header_that_carries_another_region_does_not_fit(self):
        r = proof.spot(Stub([TITLE, H1, BAD], [{"regions": ["smoother"]}, {"regions": ["money"]}]), "agent-a", "smoother")
        self.assertEqual(([True, False], False), (r["printed_fit"], r["fit_ok"]))

    def test_a_region_name_that_is_only_part_of_another_is_not_a_fit(self):
        h = "[gemstore] x1 | 2026-12-28 | smoothers+money | w0.60 | seed | s0.300"
        r = proof.spot(Stub([TITLE, h], [{"regions": ["smoothers", "money"]}]), "agent-a", "smoother")
        self.assertEqual(([False], False), (r["printed_fit"], r["fit_ok"]))

    def test_printed_headers_and_the_item_list_must_agree(self):
        r = proof.spot(Stub([TITLE, H1, H2], [{"regions": ["smoother"]}, {"regions": ["money"]}]), "agent-a", "smoother")
        self.assertEqual(([True, True], [True, False], False), (r["printed_fit"], r["listed_fit"], r["fit_ok"]))

    def test_a_printed_header_naming_another_region_fails_even_when_the_item_list_says_fit(self):
        r = proof.spot(Stub([TITLE, H1, BAD], [{"regions": ["smoother"]}, {"regions": ["smoother"]}]), "agent-a", "smoother")
        self.assertEqual(([True, False], [True, True], False), (r["printed_fit"], r["listed_fit"], r["fit_ok"]))

    def test_a_header_with_no_item_behind_it_does_not_fit(self):
        r = proof.spot(Stub([TITLE, H1, H2], [{"regions": ["smoother"]}]), "agent-a", "smoother")
        self.assertFalse(r["fit_ok"])

    def test_an_empty_packet_is_not_a_fit(self):
        r = proof.spot(Stub([TITLE], []), "agent-a", "smoother")
        self.assertEqual(([], False), (r["headers"], r["fit_ok"]))

    def test_an_unknown_region_is_refused_with_the_known_ones_named(self):
        with self.assertRaises(ValueError) as cm:
            proof.spot(Stub([TITLE], []), "agent-a", "no-such-region")
        self.assertIn("smoother", str(cm.exception))


class Report(unittest.TestCase):
    def run_report(self, r, region="smoother"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = proof.print_spot(r, region)
        return rc, out.getvalue().splitlines()

    def result(self, printed, listed, headers=None):
        hs = headers if headers is not None else [H1, H2][:len(printed)]
        return {"title": TITLE, "headers": hs, "printed_fit": printed, "listed_fit": listed, "tokens": 40, "budget": 600, "candidates": 7,
                "fit_ok": bool(hs) and all(printed) and all(listed) and len(hs) == len(listed)}

    def test_a_fit_prints_the_headers_and_exits_zero(self):
        rc, lines = self.run_report(self.result([True, True], [True, True]))
        self.assertEqual(0, rc)
        self.assertEqual([TITLE, H1, H2], lines[1:4])
        self.assertEqual("region-fit: 2 of 2 headers carry 'smoother' (printed field) | packet item list agrees: yes | tokens 40/600 | candidates 7 | FIT", lines[-1])

    def test_a_header_that_does_not_fit_exits_one_and_the_count_shows_it(self):
        rc, lines = self.run_report(self.result([True, False], [True, False]))
        self.assertEqual(1, rc)
        self.assertIn("1 of 2 headers", lines[-1])
        self.assertTrue(lines[-1].endswith("NOT FIT"))
        self.assertIn("agrees: NO", lines[-1])

    def test_no_headers_exits_one_and_says_so(self):
        rc, lines = self.run_report(self.result([], [], headers=[]))
        self.assertEqual(1, rc)
        self.assertTrue(lines[-1].endswith("NO HEADERS"))


class Real(unittest.TestCase):
    """A real dispenser over seeded temp stores: the headers it prints for a region are that region's."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        lib.copy_stores(self._td.name)
        self.d = D.Dispenser(self._td.name, roster=ROSTER, config=D.load_config(), clock=lambda: NOW)
        self.addCleanup(self.d.close)
        for i, (store, regions) in enumerate((("gemstore", ["smoother"]), ("giststore", ["smoother"]), ("gemstore", ["money"]),
                                              ("giststore", ["hive", "smoother"]), ("giststore", ["money", "hive"]))):
            stores.put(self.d._conn(store), store, {"id": "r%d" % i, "ts": NOW - i * 3600, "regions": regions, "source": "seed", "weight": 0.5,
                                                     "body": "body of record %d " % i * 5}, self.d.token)

    def test_a_named_region_gets_only_its_own_records_in_the_header_lines(self):
        r = proof.spot(self.d, "agent-a", "smoother")
        self.assertEqual(3, len(r["headers"]))                           # r0, r1, r3 carry smoother; r2 and r4 do not
        self.assertTrue(r["fit_ok"], r)
        self.assertTrue(all(h.startswith("[") and not h.startswith(" ") for h in r["headers"]))
        self.assertFalse(any("body of record" in h for h in r["headers"]))
        self.assertTrue(all("money" not in h.split(" | ")[2].split("+") or "smoother" in h.split(" | ")[2].split("+") for h in r["headers"]))

    def test_the_command_prints_the_headers_and_exits_zero_on_a_fit_and_two_on_an_unknown_region(self):
        base = tempfile.mkdtemp(prefix="spot_")
        self.addCleanup(lambda: __import__("shutil").rmtree(base, ignore_errors=True))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = proof.main(["spot", "--dir", base, "--region", "smoother", "--records", "40"])
        lines = out.getvalue().splitlines()
        heads = [ln for ln in lines if ln.startswith("[")]
        self.assertEqual(0, rc)
        self.assertTrue(heads)
        self.assertTrue(all("smoother" in ln.split(" | ")[2].split("+") for ln in heads))
        self.assertTrue(lines[-1].startswith("region-fit: %d of %d headers carry 'smoother'" % (len(heads), len(heads))) and lines[-1].endswith("FIT"))
        self.assertFalse([ln for ln in lines if ln.startswith("    ")])         # no body line
        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2):
            rc2 = proof.main(["spot", "--dir", base + "2", "--region", "no-such-region", "--records", "40"])
        self.addCleanup(lambda: __import__("shutil").rmtree(base + "2", ignore_errors=True))
        self.assertEqual(2, rc2)
        self.assertIn("unknown region", out2.getvalue())


if __name__ == "__main__":
    unittest.main()
