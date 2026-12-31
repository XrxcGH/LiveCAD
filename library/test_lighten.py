import sys
import time
import types
import unittest

import numpy as np
from build123d import *

import lighten
from stock import rounded

ALU = "Alu_G6061_T6"
STEEL = {"E": 200000, "nu": 0.3, "yield": 250, "density": 7.85}


def rect(w, h, holes=()):
    face = Rectangle(w, h, align=Align.MIN).face()
    cut = [Pos(x, y) * Circle(r) for x, y, r in holes]
    return (face - cut).face() if cut else face


def left(height, step):
    return [(0, y, 0.01) for y in np.arange(0, height + step / 2, step)]


def solved(face, t, fixed, loads, h=1.0):
    grid = lighten.Grid(face, h)
    share = grid.fill(lighten.segments(face.wires()))
    return grid, lighten.analyze(grid, share, t, STEEL["E"], STEEL["nu"], fixed, loads)


class Solver(unittest.TestCase):
    def test_bar_in_tension(self):
        grid, (vm, sig, moved, _) = solved(rect(200, 20), 3, left(20, 1), [((200, y, 0.01), (600, 0)) for y in range(0, 21)])
        middle = np.abs(grid.cx - 100) < 2
        inside = middle & (vm > 0)
        self.assertAlmostEqual(vm[inside].mean(), 12600 / 60, delta=0.02 * 210)
        self.assertAlmostEqual(moved, 12600 * 200 / (60 * 200000), delta=0.03 * 0.21)

    def test_cantilever(self):
        for h in (1.0, 2.0):
            grid, (vm, _, moved, _) = solved(rect(200, 20), 4, left(20, 1), [((200, 10, 0.01), (0, -200))], h)
            inertia, shear = 4 * 20 ** 3 / 12, 200000 / 2.6
            want = 200 * 200 ** 3 / (3 * 200000 * inertia) + 200 * 200 / (5 / 6 * shear * 80)
            self.assertAlmostEqual(moved / want, 1, delta=0.05)
            column = np.abs(grid.cx - 100) <= h / 2
            self.assertAlmostEqual(vm[column].max() / (200 * (200 - 100) * 10 / inertia), 1, delta=0.05)

    def test_plate_with_hole(self):
        face = rect(200, 100, [(100, 50, 10)])
        grid, (vm, _, _, _) = solved(face, 2, left(100, 1), [((200, y, 0.01), (200, 0)) for y in range(0, 101)])
        solid = grid.fill(lighten.segments(face.wires())) >= 0.5    # the cells the safety counts
        peak = vm[(np.hypot(grid.cx - 100, grid.cy - 50) < 16) & solid].max()
        # Howland: stress concentration 2.51 on the net section for a hole of 0.2 of the width
        want = 2.51 * 20200 / (80 * 2)
        self.assertAlmostEqual(peak / want, 1, delta=0.05)


# 12 mm bolts: 8 mm ones bear 125 MPa under this load, too much for a safety of 2
HOLES = [(15, 15, 6), (15, 185, 6), (285, 15, 6), (285, 185, 6)]
FIXED = HOLES[:2]
LOADS = [(HOLES[2], (0, -1800)), (HOLES[3], (0, -1800))]


def check_tool(test, face, tool):
    """Every inside corner can be cut: rounding for the tool changes nothing."""
    test.assertAlmostEqual(rounded(face, tool).area, face.area, delta=0.05)


class Plate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outline = rect(300, 200, HOLES)
        start = time.perf_counter()
        cls.made = lighten.plate(cls.outline, 6, ALU, FIXED, LOADS)
        cls.seconds = time.perf_counter() - start
        print(f"\nbracket: {cls.seconds:.1f} s, {cls.made.before:.0f} -> {cls.made.after:.0f} g, "
              f"safety {cls.made.safety:.2f}, {len(cls.made.rounds)} rounds")
        for r in cls.made.rounds:
            print(f"  {r['mass']:.0f} g, {r['safety']:.2f}, {r['note']}")

    def test_lighter_and_passes_on_a_finer_grid(self):
        self.assertLess(self.made.after, 0.6 * self.made.before)
        finer = lighten.solve(self.made.face, 6, ALU, FIXED, LOADS, h=0.8)
        print(f"  finer grid safety {finer.safety:.2f}")
        self.assertGreaterEqual(finer.safety, 2)
        self.assertLess(self.seconds, 15)

    def test_shape(self):
        solid = extrude(self.made.face, 6, dir=(0, 0, 1))
        self.assertEqual(len(solid.solids()), 1)
        self.assertTrue(solid.solid().is_valid)
        check_tool(self, self.made.face, 4)

    def test_mirrored(self):
        flip = [(300 - x, y, r) for x, y, r in FIXED]
        loads = [((300 - x, y, r), (-fx, fy)) for (x, y, r), (fx, fy) in LOADS]
        a = lighten.solve(self.outline, 6, ALU, FIXED, LOADS)
        b = lighten.solve(self.outline, 6, ALU, flip, loads)
        self.assertAlmostEqual(a.safety / b.safety, 1, delta=0.01)
        self.assertAlmostEqual(a.deflection / b.deflection, 1, delta=0.01)
        other = lighten.plate(self.outline, 6, ALU, flip, loads)
        print(f"  mirrored {other.after:.0f} g")
        self.assertAlmostEqual(other.after / self.made.after, 1, delta=0.08)

    def test_isogrid(self):
        made = lighten.plate(self.outline, 6, ALU, FIXED, LOADS, pattern="isogrid")
        print(f"  isogrid {made.after:.0f} g, safety {made.safety:.2f}")
        self.assertLess(made.after, made.before)
        self.assertGreaterEqual(made.safety, 2)
        check_tool(self, made.face, 4)

    def test_too_much_load(self):
        with self.assertRaisesRegex(ValueError, "full plate"):
            lighten.plate(self.outline, 6, ALU, FIXED, [(HOLES[2], (0, -90000))])


class Judged(unittest.TestCase):
    def test_a_fixed_hole_counts(self):
        holes = [(10, 10, 2), (10, 30, 2)]
        found = lighten.solve(rect(250, 40, holes + [(240, 20, 6)]), 5, ALU, holes, [((240, 20, 6), (0, -600))])
        self.assertLess(found.safety, 1)    # the bolts take 6900 N each: 345 MPa of bearing

    def test_the_whole_plate_buckles(self):
        holes = [(20, 20, 6), (20, 180, 6), (280, 20, 6), (280, 180, 6)]
        loads = [(holes[2], (-1000, 0)), (holes[3], (-1000, 0))]
        with self.assertRaisesRegex(ValueError, "full plate"):
            lighten.plate(rect(300, 200, holes), 2, ALU, holes[:2], loads)

    def test_touching_pockets(self):
        squares = [Rectangle(20, 20, align=Align.MIN).face(), (Pos(20, 20) * Rectangle(20, 20, align=Align.MIN)).face()]
        cores = types.SimpleNamespace(faces=lambda: squares)
        self.assertEqual(len(lighten.rounded_pockets(cores, 3, 50)), 1)

    def test_a_slender_tube_in_compression(self):
        with self.assertRaisesRegex(ValueError, "full tube"):
            lighten.tube(20, 20, 1.5, 2000, ALU, axial=-8000)


class Tube(unittest.TestCase):
    def test_tube(self):
        start = time.perf_counter()
        made = lighten.tube(50, 40, 2, 500, ALU, bending=(70000, 25000), shear=(50, 200), torsion=10000,
                            keep=[(230, 270)])
        print(f"\ntube: {time.perf_counter() - start:.1f} s, {made.before:.0f} -> {made.after:.0f} g, "
              f"safety {made.safety:.2f}")
        self.assertLess(made.after, 0.7 * made.before)
        self.assertGreaterEqual(made.safety, 2)
        self.assertEqual(len(made.part.solids()), 1)
        self.assertTrue(made.part.solid().is_valid)
        band = Pos(0, 0, 250) * Box(60, 50, 40)
        full = lighten.box_tube(50, 40, 2, 500) & band
        self.assertAlmostEqual((made.part & band).volume, full.volume, places=1)
        with self.assertRaisesRegex(ValueError, "full tube"):
            lighten.tube(50, 40, 2, 500, ALU, bending=(9e6, 0))


class Search(unittest.TestCase):
    def test_search(self):
        calls = []

        def solve(study):
            calls.append(1)
            wall, floor = study
            safety = min(wall / 3, floor / 2) * 2
            return types.SimpleNamespace(safety=safety, deflection=0, ok=safety >= 2)

        sys.modules["strength"] = types.SimpleNamespace(solve=solve)
        self.addCleanup(sys.modules.pop, "strength")

        def make(wall, floor):
            return Box(10 * wall, 10, floor)

        def study(p):
            size = p.bounding_box().size
            return round(size.X / 10, 6), round(size.Z, 6)

        found = lighten.search(make, {"wall": (2, 8, 0.5), "floor": (1.5, 6, 0.5)}, study)
        self.assertEqual(found.values, {"wall": 3, "floor": 2})
        self.assertLessEqual(len(calls), 16)
        self.assertEqual(len(found.rounds), len(calls))
        with self.assertRaisesRegex(ValueError, "start values fail"):
            lighten.search(make, {"wall": (1, 2, 0.5), "floor": (1, 2, 0.5)}, study)


class Machined(unittest.TestCase):
    def test_pockets(self):
        part = Box(120, 80, 20) - Pos(30, 0, 0) * Cylinder(6, 20)
        top = part.faces().sort_by(Axis.Z)[-1]
        made = lighten.pockets(part, top, 3, 3, 6, 30, keep=[(-30, 0, 8)])
        self.assertTrue(made.is_valid)
        self.assertLess(made.volume, 0.6 * part.volume)
        self.assertAlmostEqual(made.bounding_box().size.Z, 20)
        floor = made.faces().filter_by(Axis.Z).sort_by(Axis.Z)[1:-1]
        self.assertTrue(floor)
        for face in floor:
            self.assertAlmostEqual(face.center().Z, -7, places=5)
            check_tool(self, Face(face.outer_wire()), 6)
        self.assertTrue(made.is_inside((-30, 0, 9)))
        with self.assertRaisesRegex(ValueError, "cell"):
            lighten.pockets(part, top, 3, 3, 30, 20)

    def test_hollow(self):
        part = Box(80, 60, 30)
        for openings in ((), [part.faces().sort_by(Axis.Z)[0]]):
            made = lighten.hollow(part, 2, 1.2, 20, openings)
            self.assertTrue(made.is_valid)
            self.assertEqual(len(made.solids()), 1)
            self.assertLess(made.volume, 0.5 * part.volume)


if __name__ == "__main__":
    unittest.main()
