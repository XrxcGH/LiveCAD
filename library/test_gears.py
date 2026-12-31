"""Gears against the involute formulas and against each other. Run: python library/test_gears.py"""
import math
import time
import unittest

import build123d as b

from gears import contact, involute, pair, rack, ring, spur


def radii(gear):
    """The least and the largest distance of the outline from the axis."""
    points = [e.position_at(i / 8) for e in end(gear).outer_wire().edges() for i in range(9)]
    found = [math.hypot(p.X, p.Y) for p in points]
    return min(found), max(found)


def end(gear, which=0):
    return gear.faces().filter_by(b.Axis.Z).sort_by(b.Axis.Z)[which]


def span(gear, k):
    """The base tangent length over k teeth: along the tangent to the base circle at their middle, from the flank
    on one side to the flank on the other, which is what the two anvils of a micrometer touch."""
    pitch, base = 360 / gear.teeth, gear.base_diameter / 2
    middle = (k - 1) * pitch / 2
    u = b.Vector(math.cos(math.radians(middle)), math.sin(math.radians(middle)), 0)

    def touched(tooth, way):
        for e in end(gear).edges().filter_by(b.GeomType.BSPLINE):
            c = e @ 0.5
            off = (math.degrees(math.atan2(c.Y, c.X)) - tooth * pitch + 180) % 360 - 180
            low, high = (e @ 0).dot(u) - base, (e @ 1).dot(u) - base
            if 0 < off * way < pitch / 2 and low * high <= 0:
                t0, t1 = 0.0, 1.0
                for _ in range(50):
                    t = (t0 + t1) / 2
                    t0, t1 = (t, t1) if ((e @ t).dot(u) - base) * low > 0 else (t0, t)
                return e @ t0
        raise ValueError("no flank on the tangent")

    return (touched(0, -1) - touched(k - 1, 1)).length


def near(gear, point, reach):
    """The outline of an end where the gears mesh: all of it would take minutes to measure."""
    return b.Compound([e for e in end(gear).edges() if ((e @ 0.5) - point).length < reach])


def second(a, other, turn=0.0, apart=0.0):
    """The mate of `a` where `pair` puts it, after `a` has turned by `turn` degrees."""
    distance, angle = pair(a, other)
    ratio = a.teeth / other.teeth * (1 if other.internal else -1)
    x = (-distance - apart) if other.internal else distance + apart
    return other.moved(b.Location((x, 0, 0), (0, 0, angle + ratio * turn)))


def overlap(x, y, which=0):
    """The area that the two ends share. Straight gears overlap there if anywhere."""
    found = end(x, which) & end(y, which)
    return sum(f.area for f in found.faces()) if found else 0


class Gears(unittest.TestCase):
    def test_diameters(self):
        for module, teeth, shift in ((1, 20, 0), (2, 35, 0.3), (0.5, 60, -0.2), (3, 8, 0.5), (1, 8, 0), (1, 200, 0)):
            gear = spur(module, teeth, 4, shift=shift)
            self.assertTrue(gear.is_valid)
            self.assertEqual((len(gear.solids()), gear.process), (1, "gear"))
            low, high = radii(gear)
            self.assertAlmostEqual(gear.pitch_diameter, module * teeth)
            self.assertAlmostEqual(2 * high, module * (teeth + 2 + 2 * shift), 3)
            self.assertAlmostEqual(2 * low, module * (teeth - 2.5 + 2 * shift), 3)

    def test_base_tangent_length(self):
        alpha = math.radians(20)
        for module, teeth, k, shift in ((2, 20, 3, 0), (1, 40, 5, 0), (3, 25, 3, 0.4)):
            formula = module * math.cos(alpha) * (math.pi * (k - 0.5) + teeth * involute(alpha)) \
                + 2 * shift * module * math.sin(alpha)
            self.assertAlmostEqual(span(spur(module, teeth, 1, shift=shift), k), formula, 3)

    def test_every_count_builds(self):
        for teeth in (*range(8, 40), 57, 90, 137):
            for shift in (0, 0.3):
                gear = spur(1, teeth, 2, shift=shift)
                self.assertTrue(gear.is_valid, (teeth, shift))
        self.assertTrue(spur(1, 40, 2, pressure_angle=14.5).is_valid)
        self.assertTrue(spur(1, 40, 2, pressure_angle=25).is_valid)

    def test_a_pair_meshes(self):
        for first, other in ((spur(2, 20, 4), spur(2, 35, 4)),
                             (spur(1, 12, 4, shift=0.4), spur(1, 17, 4, shift=0.2)),
                             (spur(1.5, 18, 4, backlash=0.1), spur(1.5, 41, 4, backlash=0.1)),
                             (spur(1, 21, 6, helix=20), spur(1, 34, 6, helix=-20)),
                             (spur(2, 24, 4), ring(2, 60, 4, backlash=0.05)),  # a full depth ring tip needs a little
                             (spur(1, 24, 6, helix=15, backlash=0.05), ring(1, 55, 6, helix=15))):
            self.assertEqual(contact(first, other)[1], [])
            slack = first.backlash + other.backlash
            for turn in (0, 3.1, 7.7, 11.4):
                mate = second(first, other, turn)
                moved = first.moved(b.Location((0, 0, 0), (0, 0, turn)))
                self.assertLess(overlap(moved, mate), 1e-3, (first.teeth, other.teeth, turn))
                # the flanks touch or are only the backlash apart
                point = b.Vector(first.pitch_diameter / 2, 0, 0)
                reach = 4 * first.module
                gap = near(moved, point, reach).distance_to(near(mate, point, reach))
                self.assertLess(gap, slack + 0.005, (first.teeth, other.teeth, turn))
        a, c = spur(2, 20, 4), spur(2, 35, 4)
        self.assertGreater(overlap(a, second(a, c, apart=-0.2)), 0.1)  # the check can see an overlap

    def test_center_distance_and_contact(self):
        self.assertAlmostEqual(pair(spur(2, 20, 4), spur(2, 30, 4))[0], 50)
        # Maag's example of a shifted pair: more shift, more distance, less than the sum of the shifts
        distance = pair(spur(1, 12, 4, shift=0.3), spur(1, 24, 4, shift=0.3))[0]
        self.assertTrue(18 + 0.5 < distance < 18 + 0.6, distance)
        ratio, warnings = contact(spur(1, 20, 4), spur(1, 40, 4))
        self.assertAlmostEqual(ratio, 1.635, 2)
        self.assertEqual(warnings, [])
        ratio, warnings = contact(spur(1, 10, 4), spur(1, 60, 4))
        self.assertIn("Interferes", " ".join(warnings))
        ratio, warnings = contact(*[spur(1, 10, 4, shift=0.4, pressure_angle=25) for _ in range(2)])
        self.assertLess(ratio, 1.2)
        self.assertIn("under 1.2", " ".join(warnings))
        self.assertIn("Interferes", " ".join(contact(spur(1, 30, 4), ring(1, 34, 4))[1]))
        self.assertIn("a shift of 0.24 or more", " ".join(contact(spur(1, 13, 4), spur(1, 40, 4))[1]))
        self.assertEqual(contact(spur(1, 13, 4, shift=0.24), spur(1, 40, 4))[1], [])

    def test_rack(self):
        bar, pinion = rack(2, 12, 6, backlash=0.05), spur(2, 20, 6)
        self.assertTrue(bar.is_valid)
        self.assertAlmostEqual(bar.pitch, 2 * math.pi)
        self.assertEqual(contact(pinion, bar)[1], [])
        for shift in (0, 0.4, 1.7):
            roll = -math.degrees(shift / 20)  # rolling toward +X turns it clockwise
            moved = pinion.moved(b.Location((4 * bar.pitch + shift, 20, 0), (0, 0, -90 + roll)))
            self.assertLess(overlap(moved, bar), 1e-3, shift)
            point = b.Vector(4 * bar.pitch + shift, 0, 0)
            self.assertLess(near(moved, point, 8).distance_to(near(bar, point, 8)), 0.06, shift)

    def test_a_helical_rack_meshes_on_both_ends(self):
        for helix in (20, -20):
            pinion, bar = spur(2, 20, 6, helix=helix), rack(2, 12, 6, helix=-helix, backlash=0.05)
            self.assertTrue(bar.is_valid)
            self.assertEqual(contact(pinion, bar)[1], [])
            moved = pinion.moved(b.Location((4 * bar.pitch, 20 / math.cos(math.radians(20)), 0), (0, 0, -90)))
            for which in (0, -1):  # the wrong hand meshes at the lower end and cuts in at the upper
                self.assertLess(overlap(moved, bar, which), 1e-3, (helix, which))
        self.assertGreater(overlap(moved, rack(2, 12, 6, helix=-20, backlash=0.05), -1), 1)

    def test_bore_hub_and_keyway(self):
        gear = spur(2, 30, 10, bore=12, hub=(30, 8), keyway=(4, 1.8))
        self.assertTrue(gear.is_valid)
        self.assertAlmostEqual(gear.bounding_box().max.Z, 18)
        self.assertFalse(gear.is_inside((6 + 1.7, 0, 5)))
        self.assertTrue(gear.is_inside((-6 - 1.7, 0, 5)))

    def test_what_is_refused(self):
        for wrong, text in ((lambda: spur(1, 5, 4), "at least 6"), (lambda: spur(1, 20.5, 4), "whole number"),
                            (lambda: spur(0, 20, 4), "module"), (lambda: spur(1, 20, 0), "width"),
                            (lambda: spur(1, 20, 4, shift=2), "pointed"), (lambda: spur(1, 20, 4, bore=19), "bore"),
                            (lambda: spur(2, 30, 10, bore=12, hub=(16, 8), keyway=(4, 2.5)), "and the hub"),
                            (lambda: ring(1, 40, 4, outer=40), "outer"),
                            (lambda: pair(spur(1, 20, 4), spur(2, 20, 4)), "modules"),
                            (lambda: pair(spur(1, 20, 4, helix=10), spur(1, 20, 4, helix=10)), "-10 degrees")):
            self.assertRaisesRegex(ValueError, text, wrong)

    def test_speed(self):
        for teeth in (20, 60, 200):
            for name, make in (("spur", lambda: spur(1, teeth, 8, bore=5)),
                               ("helical", lambda: spur(1, teeth, 8, helix=20))):
                start = time.perf_counter()
                make()
                took = time.perf_counter() - start
                print(f"{name} {teeth}: {took:.2f} s")
                if teeth == 60:
                    self.assertLess(took, 3)  # only a guard against a big slowdown: the machine is shared


if __name__ == "__main__":
    unittest.main()
