#!/usr/bin/env python3
"""Player-view centering regression check.

What a player sees is held to the same bar everywhere: the block's bounding-box centre must sit within 2% of the viewport, on both axes
(percent of viewport width for x, of height for y), at every common window size. The offsets come from scripts/player_view_projection.py,
which ports the shipped camera and reads the geometry out of the Java source, so changing the source changes the numbers.

  * title splash       three billboard lines, one block (ui/SplashScreen.java over render/FontRenderer.java)
  * night-sky stars    47 constellation stars, aimed at straight on (world/Constellation.java, call site in world/WorldBuilder.java)

Each check is also run against a deliberately broken copy of the source (the splash shift removed, the star layout shift removed) to show it
fails when the thing it guards is wrong. The game cannot be launched while the live game runs, so this is a projection check, not a
framebuffer capture; the real frame it was calibrated on (a live capture of the title splash) is quoted in the module docstring of the tool.

  python scripts/test_player_view_centering.py -v
"""
import math
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import player_view_projection as pv  # noqa: E402

ROOT = Path(os.environ.get("PVC_ROOT") or HERE.parent)   # PVC_ROOT: run the same checks against another checkout (before/after)
SIZES = [(1280, 720), (1536, 844), (1920, 1055), (1024, 768)]
LIMIT_PCT = 2.0          # of viewport width / height
SRC_FILES = ["src/main/java/com/mindpalace/render/Camera.java", "src/main/java/com/mindpalace/render/FontRenderer.java",
             "src/main/java/com/mindpalace/ui/SplashScreen.java", "src/main/java/com/mindpalace/world/Constellation.java",
             "src/main/java/com/mindpalace/world/WorldBuilder.java"]


def worst_px(off, size):
    return max(abs(off["dx_px"]), abs(off["dy_px"]))


class Geometry(unittest.TestCase):
    """The projection port itself: a few facts that must hold for any camera that matches Camera.java."""

    def test_a_point_straight_ahead_lands_on_the_viewport_centre(self):
        for size in SIZES:
            q = pv.project((0, 1.6, 10), (0, 1.6, 0), 0.0, 0.0, 70.0, size[0], size[1])
            self.assertAlmostEqual(q[0], size[0] / 2.0, places=6)
            self.assertAlmostEqual(q[1], size[1] / 2.0, places=6)

    def test_the_vertical_field_of_view_is_the_half_angle_to_the_top_edge(self):
        W, H = 1536, 844
        d = 10.0
        y = 1.6 + d * math.tan(math.radians(35.0))          # exactly the top edge for fov 70
        q = pv.project((0, y, d), (0, 1.6, 0), 0.0, 0.0, 70.0, W, H)
        self.assertAlmostEqual(q[1], 0.0, places=4)

    def test_yaw_zero_looks_plus_z_and_yaw_180_looks_minus_z(self):
        self.assertIsNotNone(pv.project((0, 1.6, 5), (0, 1.6, 0), 0.0, 0.0, 70.0, 1000, 600))
        self.assertIsNone(pv.project((0, 1.6, 5), (0, 1.6, 0), 180.0, 0.0, 70.0, 1000, 600))
        self.assertIsNotNone(pv.project((0, 1.6, -5), (0, 1.6, 0), 180.0, 0.0, 70.0, 1000, 600))

    def test_screen_right_is_plus_x_when_facing_minus_z(self):
        a = pv.project((0, 1.6, -5), (0, 1.6, 0), 180.0, 0.0, 70.0, 1000, 600)
        b = pv.project((1, 1.6, -5), (0, 1.6, 0), 180.0, 0.0, 70.0, 1000, 600)
        self.assertGreater(b[0], a[0])

    def test_the_shipped_camera_numbers_are_read_from_the_source(self):
        cam = pv.read_camera(ROOT)
        self.assertEqual((cam["fov"], cam["near"], cam["far"]), (70.0, 0.1, 200.0))

    def test_a_string_anchored_at_its_left_edge_has_its_centre_half_a_width_to_the_right(self):
        # the calibration case: the shipped billboard code before the fix put glyph i at position + right * (i * size)
        n, cs = 10, 0.115
        offs = [i * cs for i in range(n)]
        centre = (min(offs) + max(offs) + cs) / 2.0
        self.assertAlmostEqual(centre, n * cs / 2.0, places=9)


class Splash(unittest.TestCase):
    def test_the_title_block_is_centred_within_the_limit_at_every_window_size(self):
        for size in SIZES:
            off = pv.splash_view(ROOT, size)["offset"]
            self.assertLessEqual(abs(off["dx_pct"]), LIMIT_PCT, "x offset %+.2f%% (%+.1f px) at %s" % (off["dx_pct"], off["dx_px"], size))
            self.assertLessEqual(abs(off["dy_pct"]), LIMIT_PCT, "y offset %+.2f%% (%+.1f px) at %s" % (off["dy_pct"], off["dy_px"], size))

    def test_each_line_is_centred_across_the_screen_not_just_the_block(self):
        for size in SIZES:
            for ln in pv.splash_view(ROOT, size)["lines"]:
                self.assertLessEqual(abs(ln["centre_x_pct"]), LIMIT_PCT, "%r centre %+.2f%% at %s" % (ln["text"], ln["centre_x_pct"], size))

    def test_no_double_shift_when_the_font_renderer_centres_by_itself(self):
        # evaluate the splash against a FontRenderer whose billboard branch centres: the splash's own shift would then stack
        tmp = _copy_tree()
        try:
            fr = Path(tmp) / "src/main/java/com/mindpalace/render/FontRenderer.java"
            s = fr.read_text(encoding="utf-8")
            m = re.search(r"float bx = position\.x \+ cameraRight\.x \* \((.*?)\);", s)
            self.assertIsNotNone(m, "FontRenderer billboard branch not found")
            fr.write_text(s.replace(m.group(0), m.group(0).replace("(" + m.group(1) + ")", "(i * charSize - totalW / 2f)")), encoding="utf-8")
            off = pv.splash_view(tmp, (1536, 844))["offset"]
            if "text.length() * size / 2f" in (ROOT / "src/main/java/com/mindpalace/ui/SplashScreen.java").read_text(encoding="utf-8"):
                self.assertGreater(abs(off["dx_pct"]), LIMIT_PCT, "the splash shift stacked on a centring renderer must be caught")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Stars(unittest.TestCase):
    def test_the_star_field_aimed_at_straight_on_is_centred_within_the_limit_at_every_window_size(self):
        for size in SIZES:
            r = pv.star_view(ROOT, size, aim="origin")
            off = r["offset"]
            self.assertLessEqual(abs(off["dx_pct"]), LIMIT_PCT, "x offset %+.2f%% (%+.1f px) at %s" % (off["dx_pct"], off["dx_px"], size))
            self.assertLessEqual(abs(off["dy_pct"]), LIMIT_PCT, "y offset %+.2f%% (%+.1f px) at %s" % (off["dy_pct"], off["dy_px"], size))

    def test_every_star_is_in_view_when_aimed_at_on_a_widescreen_window(self):
        for size in [s for s in SIZES if s[0] / float(s[1]) >= 1.7]:
            r = pv.star_view(ROOT, size, aim="origin")
            self.assertEqual((r["in_view"], r["stars"]), (47, 47), "stars in view at %s" % (size,))

    def test_a_4_by_3_window_clips_the_widest_stars_but_stays_centred(self):
        # recorded fact, not a defect of the centring: the field spans about +-44 degrees across, a 4:3 window shows +-43
        r = pv.star_view(ROOT, (1024, 768), aim="origin")
        self.assertGreaterEqual(r["in_view"], 40)
        self.assertLessEqual(abs(r["offset"]["dx_pct"]), LIMIT_PCT)

    def test_the_layout_has_47_stars_in_8_patterns(self):
        c = pv.read_constellation(ROOT)
        self.assertEqual((len(c["patterns"]), sum(len(p["stars"]) for p in c["patterns"])), (8, 47))

    def test_the_declared_shift_is_applied_to_the_layout(self):
        c = pv.read_constellation(ROOT)
        raw = pv.layout_bbox_center(dict(c, shift=(0.0, 0.0)))
        shifted = pv.layout_bbox_center(c)
        self.assertAlmostEqual(shifted[0] - raw[0], c["shift"][0], places=6)
        self.assertAlmostEqual(shifted[1] - raw[1], c["shift"][1], places=6)


class Breaks(unittest.TestCase):
    """A/B: the same measurement on deliberately broken copies must exceed the limit, or the checks above prove nothing."""

    def test_removing_the_splash_shift_is_caught(self):
        tmp = _copy_tree()
        try:
            p = Path(tmp) / "src/main/java/com/mindpalace/ui/SplashScreen.java"
            s = p.read_text(encoding="utf-8")
            if "text.length() * size / 2f" not in s:
                self.skipTest("source has no splash shift to remove (pre-fix tree)")
            p.write_text(s.replace(".sub(new Vector3f(right).mul(text.length() * size / 2f))", ""), encoding="utf-8")
            off = pv.splash_view(tmp, (1536, 844))["offset"]
            self.assertGreater(abs(off["dx_pct"]), LIMIT_PCT)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_removing_the_splash_vertical_balance_is_caught(self):
        tmp = _copy_tree()
        try:
            p = Path(tmp) / "src/main/java/com/mindpalace/ui/SplashScreen.java"
            s = p.read_text(encoding="utf-8")
            if "0.118f, 0.115f" not in s:
                self.skipTest("source has no vertical balance to remove (pre-fix tree)")
            s = s.replace("0.118f, 0.115f", "0.20f, 0.115f").replace("-0.132f, 0.042f", "-0.05f, 0.042f").replace("-0.302f, 0.055f", "-0.22f, 0.055f")
            p.write_text(s, encoding="utf-8")
            off = pv.splash_view(tmp, (1536, 844))["offset"]
            self.assertGreater(abs(off["dy_pct"]), 2.0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_removing_the_star_layout_shift_is_caught(self):
        tmp = _copy_tree()
        try:
            p = Path(tmp) / "src/main/java/com/mindpalace/world/Constellation.java"
            s = p.read_text(encoding="utf-8")
            if "LAYOUT_SHIFT_X" not in s:
                self.skipTest("source has no layout shift to remove (pre-fix tree)")
            s = re.sub(r"LAYOUT_SHIFT_X = (-?[\d.]+f?), LAYOUT_SHIFT_Y = (-?[\d.]+f?)", "LAYOUT_SHIFT_X = 0f, LAYOUT_SHIFT_Y = 0f", s)
            p.write_text(s, encoding="utf-8")
            off = pv.star_view(tmp, (1536, 844), aim="origin")["offset"]
            self.assertGreater(abs(off["dx_pct"]), LIMIT_PCT)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_layout_edit_that_moves_the_field_is_caught(self):
        tmp = _copy_tree()
        try:
            p = Path(tmp) / "src/main/java/com/mindpalace/world/Constellation.java"
            s = p.read_text(encoding="utf-8")
            s2 = s.replace("{-14f, 34f}", "{-14f, 54f}", 1)
            self.assertNotEqual(s, s2, "anchor edit did not apply")
            p.write_text(s2, encoding="utf-8")
            off = pv.star_view(tmp, (1536, 844), aim="origin")["offset"]
            self.assertGreater(max(abs(off["dx_pct"]), abs(off["dy_pct"])), 0.5, "moving an anchor must move the measured centre")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _copy_tree():
    tmp = tempfile.mkdtemp(prefix="pvc_")
    for rel in SRC_FILES:
        dst = Path(tmp) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    return tmp


if __name__ == "__main__":
    unittest.main(verbosity=2)
