import json
import random
import time
import unittest
from math import hypot, pi, sqrt

from build123d import GeomType, Pos, Rot, Vector
from OCP.BRepAdaptor import BRepAdaptor_Surface

from wiring import (Harness, _pack, bend_radius, block, cable, chain, gauge_data, pins, ribbon, route, wire)


def one_good_solid(test, part):
    test.assertTrue(part.is_valid)
    test.assertEqual(len(part.solids()), 1)
    test.assertGreater(part.volume, 0)


def star():
    """A trunk along X with five branches and thirty wires."""
    h = Harness([(0, 0, 0), (600, 0, 0), (600, 300, 0)])
    for i, at in enumerate((100, 200, 300, 400, 500)):
        h.branch(f"b{i}", [(at, 0, 0), (at + 60, 120, 0), (at + 60, 200, 40)])
    ends = ["b0", "b1", "b2", "b3", "b4", "end"]
    for i in range(30):
        h.add(f"w{i}", 22 if i % 2 else 18, "start", ends[i % 6], "red" if i % 2 else "black")
    return h


class Routes(unittest.TestCase):
    def test_length_against_hand_calculation(self):
        r = 20
        path = route([(0, 0, 0), (100, 0, 0), (100, 100, 0), (100, 100, 100)], r)
        self.assertAlmostEqual(path.length, 300 - 2 * (2 * r - r * pi / 2), 4)

    def test_direction_leaves_straight(self):
        path = route([((0, 0, 0), (0, 0, 1)), ((100, 0, 0), (0, 0, 1))], 10)
        self.assertAlmostEqual((path % 0 - Vector(0, 0, 1)).length, 0, 6)
        self.assertAlmostEqual((path % 1 - Vector(0, 0, -1)).length, 0, 6)
        self.assertAlmostEqual((path @ 1 - Vector(100, 0, 0)).length, 0, 6)

    def test_refuses_and_names_the_corner(self):
        with self.assertRaisesRegex(ValueError, r"corner at point 1 \(10.0, 0.0, 0.0\) has no room"):
            route([(0, 0, 0), (10, 0, 0), (10, 100, 0)], 20)
        with self.assertRaisesRegex(ValueError, "doubles back"):
            route([(0, 0, 0), (100, 0, 0), (50, 0, 0)], 5)

    def test_bend_radius_on_the_solid(self):
        part = cable([(0, 0, 0), (100, 0, 0), (100, 100, 0), (100, 100, 100)], 6, bend=18)
        radii = [BRepAdaptor_Surface(f.wrapped).Torus() for f in part.faces() if f.geom_type == GeomType.TORUS]
        self.assertEqual(len(radii), 2)
        for torus in radii:
            self.assertAlmostEqual(torus.MajorRadius(), 18, 6)
            self.assertAlmostEqual(torus.MinorRadius(), 3, 6)

    def test_thirty_random_routes(self):
        random.seed(1)
        made = 0
        while made < 30:
            points = [(0, 0, 0)]
            for _ in range(random.randint(2, 7)):
                points.append(tuple(c + random.choice((-1, 1)) * random.uniform(40, 120) for c in points[-1]))
            try:
                path = route(points, 12)
            except ValueError:
                continue
            part = cable(path, 4)
            one_good_solid(self, part)
            self.assertAlmostEqual(part.volume, pi * 4 * path.length, delta=part.volume * 0.002)
            made += 1


class Wires(unittest.TestCase):
    def test_gauge_table(self):
        data = gauge_data(22)
        self.assertAlmostEqual(data["resistance"] * 1000, 52.94, delta=0.1)  # ohm per km, powerstream
        self.assertAlmostEqual(data["diameter"], 0.062 * 25.4, 6)
        self.assertEqual(data["amps"], 7)
        metric = gauge_data("0.5 mm2")
        self.assertTrue(gauge_data(22)["diameter"] < metric["diameter"] < gauge_data(20)["diameter"])
        self.assertRaisesRegex(ValueError, "outside 30 to 4 AWG", gauge_data, 2)
        self.assertRaisesRegex(ValueError, "Unknown gauge", gauge_data, "thick")
        self.assertEqual(bend_radius(2), 8)
        self.assertEqual(bend_radius(2, moving=True), 30)

    def test_part(self):
        part = wire(18, [(0, 0, 0), (200, 0, 0)], "M1+", "board", "motor", allowance=30)
        one_good_solid(self, part)
        self.assertEqual(part.label, "M1+")
        self.assertEqual(part.process, "wire")
        self.assertEqual(part.wire["length"], 260)
        self.assertAlmostEqual(part.wire["resistance"], gauge_data(18)["resistance"] * 0.26, 6)
        json.dumps(part.wire)
        grams = part.volume * part.material.material.density / 1e9 * 1000
        od, area = 0.080 * 25.4, gauge_data(18)["area"]
        self.assertAlmostEqual(grams, 200 * (area * 8.9e-3 + (pi * od * od / 4 - area) * 1.3e-3), 3)

    def test_twelve_corners_are_fast(self):
        points = [(i * 40, (i % 2) * 60, (i % 3) * 30) for i in range(14)]
        start = time.perf_counter()
        part = wire(20, points, "long")
        spent = time.perf_counter() - start
        print(f"wire with 12 corners: {spent:.3f} s")
        one_good_solid(self, part)
        self.assertLess(spent, 0.3)

    def test_ribbon(self):
        made = ribbon([(0, 0, 0), (80, 0, 0), (80, 0, 60)], 6)
        self.assertEqual(len(made.children), 6)
        for part in made.children:
            one_good_solid(self, part)
        self.assertEqual(len({p.wire["length"] for p in made.children}), 1)  # a bend out of the plane of the flat

    def test_service_loop(self):
        ends = [(((0, 0, 0), (1, 0, 0)), ((120, 0, 0), (-1, 0, 0)), (0, 0, 1)),
                (((0, 0, 0), (1, 0, 0)), ((60, 80, 0), (0, -1, 0)), (0, 0, 1)),
                (((0, 0, 0), (0, 0, 1)), ((90, 0, 0), (0, 0, 1)), None)]
        for start, end, up in ends:
            path = chain(start, end, 350, 15, up)
            self.assertAlmostEqual(path.length, 350, delta=3.5)
            self.assertAlmostEqual((path @ 0 - Vector(*start[0])).length, 0, 6)
            self.assertAlmostEqual((path @ 1 - Vector(*end[0])).length, 0, 6)
            one_good_solid(self, cable(path, 5))
        with self.assertRaisesRegex(ValueError, "does not fit"):
            chain(ends[0][0], ends[0][1], 100, 15)

    def test_connector_pins(self):
        part = Pos(100, 0, 0) * Rot(90, 0, 0) * block((20, 8, 10), 4, 2.5)
        places = pins(part)
        self.assertEqual(len(places), 4)
        self.assertAlmostEqual((places[0][1] - Vector(0, -1, 0)).length, 0, 6)
        self.assertAlmostEqual((places[0][0] - Vector(96.25, -10, 0)).length, 0, 6)
        one_good_solid(self, wire(24, [places[0], (130, -80, 50)], "sig"))
        self.assertRaisesRegex(ValueError, "do not fit", block, (5, 5, 5), 4, 2.5)


class Harnesses(unittest.TestCase):
    def test_bundle_diameter(self):
        h = Harness([(0, 0, 0), (100, 0, 0)], sleeve=0.5)
        one, two = {"diameter": 2.0}, {"diameter": 1.0}
        self.assertAlmostEqual(h.diameter([one]), 3)
        self.assertAlmostEqual(h.diameter([one, two]), 4)
        self.assertAlmostEqual(h.diameter([one] * 7), sqrt(28 / 0.7) + 1)
        self.assertAlmostEqual(h.diameter([one] * 3), 2 * 2.155 + 1)
        self.assertLess(2 * max(hypot(*p) for p in _pack([1, 1, 1])) + 1, 2.2)

    def test_five_branches(self):
        h = star()
        start = time.perf_counter()
        made = h.build()
        print(f"harness of 30 wires: {time.perf_counter() - start:.2f} s")
        self.assertLess(time.perf_counter() - start, 5)
        for part in made.children:
            one_good_solid(self, part)
        segments = {s["name"]: s for s in h.segments()}
        self.assertEqual(len(segments), 11)  # six trunk runs and five branches
        self.assertEqual([len(segments[f"trunk {i}"]["wires"]) for i in range(1, 7)], [30, 25, 20, 15, 10, 5])
        self.assertEqual(len(segments["b0"]["wires"]), 5)
        big = segments["trunk 1"]
        self.assertAlmostEqual(big["diameter"], sqrt((15 * (.062 * 25.4) ** 2 + 15 * (.080 * 25.4) ** 2) / .7), 6)
        rows = {r["name"]: r for r in h.wires(current=2)}
        # w0 goes to b0, w1 to b1, one trunk tap 100 mm further on
        self.assertAlmostEqual(rows["w6"]["length"], rows["w0"]["length"])
        self.assertAlmostEqual(rows["w0"]["drop"], 2 * gauge_data(18)["resistance"] * rows["w0"]["length"] / 1000, 3)
        self.assertGreater(h.mass(), 0)
        clips = h.clips(100)
        self.assertGreaterEqual(len(clips), 11)
        self.assertTrue(all(abs(d.length - 1) < 1e-6 for _, d, _ in clips))

    def test_detail_one_solid_per_wire(self):
        h = star()
        h.add("back", 22, "b2", "start").add("across", 22, "b3", "b1").add("in", 22, "b4", "end")
        start = time.perf_counter()
        made = h.build(detail=True)
        print(f"harness of 33 wires in detail: {time.perf_counter() - start:.2f} s")
        self.assertEqual(len(made.children), 33)
        for part in made.children:
            one_good_solid(self, part)
        rows = {r["name"]: r for r in h.wires()}
        self.assertEqual(made.children[-1].wire["length"], rows["in"]["length"])

    def test_wire_length_by_hand(self):
        h = Harness([(0, 0, 0), (300, 0, 0)], bend=10, allowance=0)
        h.branch("side", [(100, 0, 0), (200, 100, 0)]).add("a", 22, "start", "side")
        branch = route([((100, 0, 0), (1, 0, 0)), (200, 100, 0)], 10).length
        self.assertAlmostEqual(h.wires()[0]["length"], 100 + branch, delta=0.06)
        self.assertRaisesRegex(ValueError, "away from the trunk", lambda: Harness([(0, 0, 0), (50, 0, 0)])
                               .branch("far", [(10, 40, 0), (10, 90, 0)]).add("a", 22, "start", "far").wires())


if __name__ == "__main__":
    unittest.main()
