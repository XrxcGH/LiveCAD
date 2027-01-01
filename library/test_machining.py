"""python library/test_machining.py"""
import contextlib
import io
import math
import unittest
import warnings

from build123d import Box, Circle, GeomType, Pos, Rectangle

from machining import (bore, engagement, fit_size, groove, keyway, pocket, relieved, screw_length,
                       shaft, tapped)
from printing import bridged_counterbore, clearance, gusset, insert_boss, teardrop

PI = math.pi


def radii(solid):
    return sorted({round(f.radius, 4) for f in solid.faces() if f.geom_type == GeomType.CYLINDER})


def rect(x, y):
    return Rectangle(x, y)


class Machining(unittest.TestCase):
    def raises(self, words, call, *args, **kwargs):
        with self.assertRaisesRegex(ValueError, words):
            call(*args, **kwargs)

    def test_pocket(self):
        cut = pocket(rect(20, 10), 4, 6)
        self.assertAlmostEqual(cut.volume, (200 - (4 - PI) * 9) * 4, delta=0.05)
        self.assertAlmostEqual(cut.bounding_box().max.Z, 0)
        self.assertAlmostEqual(cut.bounding_box().min.Z, -4)
        self.assertAlmostEqual(pocket(rect(20, 6), 2, 6).volume, (120 - (4 - PI) * 9) * 2, delta=0.05)
        # rounding the floor removes material from the cutter
        self.assertLess(pocket(rect(20, 10), 4, 6, floor_radius=1).volume, cut.volume)
        # an island stays
        self.assertAlmostEqual(pocket(rect(30, 30) - Circle(5), 1, 6).volume,
                               900 - (4 - PI) * 9 - PI * 25, delta=0.05)
        # a corner radius smaller than the tool is rounded up, not refused
        small = rect(20, 10).face()
        small = small.fillet_2d(1, small.vertices())
        self.assertGreater(small.area, 199)  # corners of radius 1, not 3
        self.assertAlmostEqual(pocket(small, 4, 6).volume, cut.volume, delta=0.05)

    def test_pocket_refusals(self):
        fit = "does not fit"
        self.raises(fit, pocket, rect(20, 5), 4, 6)
        self.raises(fit, pocket, rect(30, 30) + Pos(20, 0) * rect(10, 3), 4, 6)  # narrow slot
        self.raises(fit, pocket, Pos(-15, 0) * rect(20, 20) + Pos(15, 0) * rect(20, 20) + rect(12, 2), 4, 6)
        self.raises(fit, pocket, rect(30, 30) - Pos(8, 0) * Circle(5), 4, 6)  # thin gap beside an island
        self.raises("floor radius", pocket, rect(20, 10), 4, 6, floor_radius=4)
        self.raises("depth is 0", pocket, rect(20, 10), 0, 6)
        with warnings.catch_warnings(record=True) as seen:
            warnings.simplefilter("always")
            pocket(rect(20, 10), 31, 6)
        self.assertIn("5 x", str(seen[0].message))

    def test_relieved(self):
        part = Pos(0, 0, -2.5) * Box(20, 20, 5)
        self.assertAlmostEqual((part - pocket(relieved(rect(20, 20), 6), 5, 6)).volume, 0, delta=1e-3)
        self.assertGreater((part - pocket(rect(20, 20), 5, 6)).volume, 30)  # (4 - PI) * 9 * 5 = 38.6

    def test_fits(self):
        # ISO 286-2 hole limits in micrometers: H7, P7, F8
        for diameter, fit, low, high in [(10, "slide", 0, 15), (40, "slide", 0, 25),
                                         (20, "press", -35, -14), (62, "press", -51, -21),
                                         (6, "loose", 10, 28), (100, "loose", 36, 90), (3, "slide", 0, 10)]:
            got = fit_size(diameter, fit)
            self.assertAlmostEqual(got[0], diameter + low / 1000, places=6, msg=(diameter, fit))
            self.assertAlmostEqual(got[1], diameter + high / 1000, places=6, msg=(diameter, fit))
        self.assertEqual(radii(bore(10, 5, "slide")), [round((10 + 0.0075) / 2, 4)])
        self.raises("3 to 120", fit_size, 121, "slide")
        self.raises('no fit "snug"', fit_size, 10, "snug")
        self.raises("depth is -1", bore, 10, -1, "slide")

    def test_tapped(self):
        for size, drill in [("M3", 2.5), ("M4", 3.3), ("M5", 4.2), ("M6", 5.0), ("M8", 6.8)]:
            self.assertEqual(radii(tapped(size, 8)), [drill / 2], size)
        # 8 thread + 4 x 0.5 drilled past it, then the 118 degree point
        point = 1.25 / math.tan(math.radians(59))
        self.assertAlmostEqual(tapped("M3", 8).bounding_box().min.Z, -(10 + point), places=4)
        self.assertAlmostEqual(tapped("M3", 8).volume, PI * 1.25**2 * (10 + point / 3), places=3)
        self.assertAlmostEqual(tapped("M3", 6, blind=False).volume, PI * 1.25**2 * 6, places=3)
        self.assertEqual([engagement("M6", m) for m in ("steel", "aluminum", "plastic")], [6, 9, 12])
        self.raises("no thread size M7.7", tapped, "M7.7", 5)
        self.raises("no tap drill", tapped, "M3-9", 5)
        self.raises('no material "oak"', engagement, "M3", "oak")
        for size in ("1/4", "7/9-11"):
            self.raises("not a thread size", tapped, size, 10)
            self.raises("not a thread size", engagement, size, "steel")
        self.assertEqual(radii(tapped("M22-2.5", 20)), [9.75])

    def test_inch_tap_drills(self):
        """Against the 75% thread drills of https://en.wikipedia.org/wiki/Drill_and_tap_size_chart, by number or fraction."""
        for size, inch in (("#6-32", 0.1065), ("#8-32", 0.136), ("#10-24", 0.1495), ("#10-32", 0.159), ("1/4-20", 0.201),
                           ("1/4-28", 0.213), ("3/8-16", 5 / 16), ("1/2-13", 27 / 64), ("9/16-18", 33 / 64)):
            self.assertAlmostEqual(radii(tapped(size, 8))[0] * 2, inch * 25.4, delta=0.02, msg=size)
        self.assertEqual(engagement("1/4-20", "aluminum"), 6.35 * 1.5)

    def test_screw_length(self):
        self.assertEqual(screw_length("M5", 8.5, 7.5), 16)
        self.assertEqual(screw_length("M5", 9, 7.5), 20)
        self.assertEqual(screw_length("M5-0.8", 30, 7.5), 40)
        self.assertAlmostEqual(screw_length("1/4-20", 9, 9.5), 19.05)
        # a sheet under two pitches: the thread starts there, and all of it past the sheet counts
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertAlmostEqual(screw_length("1/4-20", 1.5875, 9.525), 19.05)
        self.assertIn("goes 17.46 mm past the grip: give the hole that depth", said.getvalue())
        self.assertEqual(screw_length("M5", 5, 7.5, "iso10642"), 16)
        self.assertEqual(screw_length("M10", 3, 5), 16)  # the shortest M10 that is listed
        self.raises("No standard M3", screw_length, "M3", 45, 4.5)  # M3 ends at 30
        self.raises("No standard M5", screw_length, "M5", 400, 8)
        self.raises("plain shank", screw_length, "M10", 5, 60)
        self.raises("has no M5", screw_length, "M5", 5, 5, "asme_b18.3")

    def test_shaft(self):
        steps = [(10, 20), (16, 30), (12, 10)]
        body = PI / 4 * (100 * 20 + 256 * 30 + 144 * 10)
        ends = PI * 0.25 * ((5 - 0.5 / 3) + (6 - 0.5 / 3))  # a 45 degree chamfer ring, by Pappus
        part = shaft(steps)
        self.assertAlmostEqual(part.volume, body - ends, places=3)
        self.assertAlmostEqual(part.bounding_box().size.Z, 60, places=5)
        self.assertEqual(radii(part), [5, 6, 8])
        relief = PI * ((25 - 4.7**2) + (36 - 5.7**2)) * 2
        self.assertAlmostEqual(shaft(steps, undercuts=True).volume, body - ends - relief, places=3)
        self.raises("no steps", shaft, [])
        self.raises("length is 0", shaft, [(10, 0)])
        self.raises("chamfer does not fit", shaft, [(10, 0.4)])
        self.raises("too short", shaft, [(10, 1), (16, 30)], undercuts=True)

    def test_groove_and_keyway(self):
        rod = shaft([(20, 30)], chamfer=0)
        cut = rod - groove(20, 1.3, 0.5, 5)
        self.assertAlmostEqual(rod.volume - cut.volume, PI * (100 - 9.5**2) * 1.3, places=3)
        self.assertIn(9.5, radii(cut))
        box = (rod & keyway(6, 3.5, 16, 20, 4)).bounding_box()
        self.assertAlmostEqual(box.min.X, 10 - 3.5, places=5)
        self.assertAlmostEqual(box.size.Y, 6, places=5)
        self.assertAlmostEqual(box.min.Z, 4, places=5)
        self.assertAlmostEqual(box.max.Z, 20, places=5)
        self.assertEqual(radii(keyway(6, 3.5, 16, 20, 4)), [3])  # round ends
        self.raises("cuts the shaft off", groove, 20, 1, 10, 0)
        self.raises("keyway does not fit", keyway, 6, 3, 5, 20, 0)


class Printing(unittest.TestCase):
    raises = Machining.raises

    def test_teardrop(self):
        for axis in "XY":
            for flat in (False, True):
                drop = teardrop(10, 20, axis, flat)
                self.assertTrue(drop.is_valid)
                for face in drop.faces():
                    # the cutter's up-facing normal is the hole's ceiling
                    up = max(face.normal_at(face.position_at(u / 8, v / 8)).Z
                             for u in range(9) for v in range(9))
                    top = flat and abs(face.center().Z - 5) < 1e-6 and up > 0.99
                    self.assertTrue(top or up <= math.sqrt(0.5) + 1e-6, (axis, flat, up))
                self.assertAlmostEqual(drop.bounding_box().max.Z, 5 if flat else 5 * math.sqrt(2), places=5)
                self.assertAlmostEqual(getattr(drop.bounding_box().size, axis), 20, places=5)
        # circle plus the roof: 3/4 of the disc and two 5 x 5 halves
        self.assertAlmostEqual(teardrop(10, 1).volume, 0.75 * PI * 25 + 25, places=4)
        self.raises('axis is "Z"', teardrop, 5, 5, "Z")

    def test_insert_boss(self):
        add, cut = insert_boss("M3", 8)
        hole = 0.159 * 25.4 / 2  # drill #21, the table's hole for an M3 insert
        self.assertEqual(radii(cut), [round(hole, 4)])
        self.assertAlmostEqual(cut.bounding_box().min.Z, 8 - 6.5, places=4)  # the table's depth
        self.assertAlmostEqual(cut.bounding_box().size.X / 2, hole + 0.5, places=4)
        self.assertGreaterEqual(radii(add)[0] - (hole + 0.5), 4.7 / 2 - 1e-6)  # wall of half the insert
        self.assertGreaterEqual(radii(insert_boss("M3", 8, wall=1)[0])[0] - (hole + 0.5), 1 - 1e-4)
        self.raises("no heat-set insert M12", insert_boss, "M12", 20)
        self.raises("at least that tall", insert_boss, "M3", 5)
        self.raises("wall is 0", insert_boss, "M3", 8, 0)

    def test_others(self):
        self.assertEqual([clearance(f) for f in ("tight", "slide", "loose")], [0.1, 0.25, 0.4])
        self.raises('no fit "press"', clearance, "press")
        brace = gusset(10, 3)
        self.assertAlmostEqual(brace.volume, 150, places=4)
        self.assertAlmostEqual(brace.bounding_box().min.Z, -10, places=5)
        cut = bridged_counterbore("M3", 3, length=10)
        self.assertEqual(len(cut.solids()), 1)
        self.assertTrue(cut.is_valid)
        # ISO 4762 head 5.68 and a 3.4 clearance hole; the bore adds 0.2 per side
        r, d = 3.04, 3.4
        strip = d * math.sqrt(r * r - (d / 2) ** 2) + 2 * r * r * math.asin(d / 2 / r)
        self.assertAlmostEqual(cut.volume, PI * r * r * 3 + 0.2 * (strip + d * d) + PI * d * d / 4 * 6.6, places=3)
        self.raises("larger length", bridged_counterbore, "M3", 3, length=3)


if __name__ == "__main__":
    unittest.main()
