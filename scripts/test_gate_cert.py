#!/usr/bin/env python3
"""Tests for scripts/gate_cert.py: every limit at its exact value, the flap guard, and the file loader."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate_cert as gc  # noqa: E402


def s(gib=10.5, ram=3000, queue=3):
    return {"c_free_gib": gib, "ram_free_mb": ram, "queue_max": queue}


GOOD, BAD = s(), s(gib=9.8)


class ExactLimits(unittest.TestCase):
    def test_c_free_exactly_10_passes_and_just_under_fails(self):
        self.assertEqual([], gc.failures(s(gib=10.0)))
        self.assertEqual([], gc.failures(s(gib=10.01)))
        self.assertEqual(["C: short 0.01 GiB"], gc.failures(s(gib=9.99)))
        self.assertEqual(["C: short 1.22 GiB"], gc.failures(s(gib=8.78)))

    def test_ram_exactly_2000_passes_and_1999_fails(self):
        self.assertEqual([], gc.failures(s(ram=2000)))
        self.assertEqual(["RAM short 1 MB"], gc.failures(s(ram=1999)))
        self.assertEqual(["RAM short 725 MB"], gc.failures(s(ram=1275)))

    def test_queue_7_passes_and_8_fails(self):
        self.assertEqual([], gc.failures(s(queue=0)))
        self.assertEqual([], gc.failures(s(queue=7)))
        self.assertEqual(["queue over by 1"], gc.failures(s(queue=8)))
        self.assertEqual(["queue over by 31"], gc.failures(s(queue=38)))

    def test_every_failure_is_listed_together(self):
        self.assertEqual(["C: short 1.20 GiB", "queue over by 21"], gc.failures(s(gib=8.8, queue=28)))

    def test_a_missing_reading_fails_rather_than_passes(self):
        self.assertEqual(["C: not read", "RAM not read", "queue not read"], gc.failures({}))
        self.assertEqual(["queue not read"], gc.failures({"c_free_gib": 11, "ram_free_mb": 3000}))
        self.assertEqual(["C: not read"], gc.failures({"c_free_gib": None, "ram_free_mb": 3000, "queue": 1}))

    def test_a_queue_list_uses_its_highest_read(self):
        self.assertEqual(["queue over by 1"], gc.failures({"c_free_gib": 11, "ram_free_mb": 3000, "queue": [2, 8, 1]}))
        self.assertEqual([], gc.failures({"c_free_gib": 11, "ram_free_mb": 3000, "queue": [2, 7, 1]}))
        self.assertEqual(["queue not read"], gc.failures({"c_free_gib": 11, "ram_free_mb": 3000, "queue": []}))


class FlapGuard(unittest.TestCase):
    def test_opens_after_exactly_three_passing_samples_in_a_row(self):
        self.assertEqual("CLOSED", gc.verdict([GOOD, GOOD]))
        self.assertEqual("OPEN", gc.verdict([GOOD, GOOD, GOOD]))
        self.assertEqual("CLOSED", gc.verdict([GOOD, GOOD, BAD, GOOD, GOOD]))

    def test_a_reading_that_flips_every_sample_never_opens(self):
        self.assertEqual("CLOSED", gc.verdict([GOOD, BAD] * 20))
        self.assertEqual("CLOSED", gc.verdict([GOOD, GOOD, BAD] * 20))

    def test_one_bad_sample_does_not_close_an_open_gate_but_two_do(self):
        self.assertEqual("OPEN", gc.verdict([GOOD, BAD, GOOD], state="OPEN"))
        self.assertEqual("CLOSED", gc.verdict([GOOD, BAD, BAD], state="OPEN"))
        self.assertEqual("OPEN", gc.verdict([BAD, GOOD, BAD, GOOD], state="OPEN"))

    def test_no_samples_leaves_the_state_alone(self):
        self.assertEqual("CLOSED", gc.verdict([]))
        self.assertEqual("OPEN", gc.verdict([], state="OPEN"))

    def test_the_six_samples_of_2026_12_28_18_13_to_18_31_were_closed(self):
        run = [s(8.78, 2788, 38), s(8.77, 3500, 27), s(8.81, 2959, 27), s(8.80, 3206, 28), s(8.80, 3963, 22), s(8.80, 3223, 28)]
        self.assertEqual("CLOSED", gc.verdict(run))
        self.assertEqual(6, sum(1 for x in run if gc.failures(x)))


class Certificate(unittest.TestCase):
    def test_the_line_carries_counts_and_the_reason(self):
        line = gc.certificate([GOOD, s(8.8, 3223, 28)], "t")
        self.assertEqual("GATE CERT t: CLOSED; 2 samples, 1 passing; last C: 8.8 GiB, RAM 3223 MB, queue 28; "
                         "failing: C: short 1.20 GiB, queue over by 21", line)

    def test_an_open_line_has_no_failing_part(self):
        line = gc.certificate([GOOD] * 3, "t")
        self.assertEqual("GATE CERT t: OPEN; 3 samples, 3 passing; last C: 10.5 GiB, RAM 3000 MB, queue 3", line)

    def test_no_samples_is_said_plainly(self):
        self.assertEqual("GATE CERT -: CLOSED; 0 samples, 0 passing; last C: ? GiB, RAM ? MB, queue ?; failing: no samples",
                         gc.certificate([]))


class Loading(unittest.TestCase):
    def write(self, text, bom=False):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "cert.json"
        p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
        return str(p)

    def run_main(self, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gc.main(args)
        return code, out.getvalue().strip()

    def test_the_powershell_shape_with_a_bom_loads(self):
        p = self.write(json.dumps({"samples": [dict(GOOD, queue=[1, 2, 3])] * 3, "verdict": "x"}), bom=True)
        self.assertEqual(3, len(gc.load(p)))
        self.assertEqual(0, self.run_main([p])[0])

    def test_a_plain_list_loads_and_a_closed_gate_exits_3(self):
        code, text = self.run_main([self.write(json.dumps([BAD] * 3))])
        self.assertEqual(3, code)
        self.assertIn("CLOSED; 3 samples, 0 passing", text)

    def test_unreadable_input_exits_2_and_says_why(self):
        for text in ("not json", '{"samples": 5}', '{"samples": [1, 2]}', "[]x"):
            code, line = self.run_main([self.write(text)])
            self.assertEqual((2, True), (code, line.startswith("GATE CERT: unreadable")), text)
        self.assertEqual(2, self.run_main(["no/such/file.json"])[0])

    def test_wrong_argument_count_prints_usage(self):
        code, text = self.run_main([])
        self.assertEqual(2, code)
        self.assertIn("gate_cert.py cert.json", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
