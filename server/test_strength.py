"""The stress study against hand calculations. Needs build123d here and uv for server/strength.py."""
import os
import sys
import tempfile
import unittest
from math import pi, sqrt
from pathlib import Path

import numpy as np
from build123d import *

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "library"))
import strength
from strength import acceleration, force, pressure, solve, study, torque

E, NU, RHO = 68000.0, 0.33, 2.7
ALU = dict(E=E, nu=NU, yield_=270, density=RHO)


def field(part, points):
    """The answer, and von Mises, dx, dy, dz at each point."""
    with tempfile.TemporaryDirectory() as folder:
        brep, asked, out = (os.path.join(folder, n) for n in ("part.brep", "points", "field"))
        export_brep(part.located(Location()), brep)
        np.asarray(points, "<f4").tofile(asked)
        answer = strength.solver().ask({"brep": brep, "study": part.study, "points": asked, "field": out})
        return answer, np.fromfile(out, "<f4").reshape(-1, 4)


def ends(part, axis):
    ordered = part.faces().filter_by(GeomType.PLANE).sort_by(axis)
    return ordered[0], ordered[-1]


class Strength(unittest.TestCase):
    def test_cantilever(self):
        bar = Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER))
        wall, tip = ends(bar, Axis.X)
        study(bar, wall, [force(tip, (0, 0, -100))], deflection=1, material=ALU)
        answer, at = field(bar, [(20, 0, 5), (50, 0, 5), (100, 0, 0), (50, 0, 5.001)])
        inertia, shear = 10**4 / 12, E / (2 * (1 + NU))
        sag = 100 * 100**3 / (3 * E * inertia) + 100 * 100 / (5 / 6 * shear * 100)
        self.assertAlmostEqual(answer["deflection"], sag, delta=0.02 * sag)
        self.assertAlmostEqual(-at[2, 3], sag, delta=0.02 * sag)
        for i, x in ((0, 20), (1, 50), (3, 50)):       # the last point is just off the part
            self.assertAlmostEqual(at[i, 0], 100 * (100 - x) * 5 / inertia, delta=0.05 * 100 * (100 - x) * 5 / inertia)
        self.assertTrue(50 < answer["stress"] < 63, answer)
        self.assertAlmostEqual(answer["safety"], 270 / answer["stress"])
        np.testing.assert_allclose(answer["reactions"], [0, 0, 100], atol=1e-3)
        self.assertTrue(answer["ok"])

    def test_plate_with_a_hole(self):
        plate = Box(200, 200, 4) - Cylinder(5, 4)
        left, right = ends(plate, Axis.X)
        study(plate, left, [force(right, (8000, 0, 0))], material=ALU)
        answer = solve(plate)
        factor = answer.stress / (8000 / (200 * 4))
        self.assertAlmostEqual(factor, 3.0, delta=0.21)
        self.assertLess(answer.seconds, 30)

    def test_thick_cylinder(self):
        tube = Cylinder(20, 60) - Cylinder(10, 60)
        base, _ = ends(tube, Axis.Z)
        bore = tube.faces().filter_by(GeomType.CYLINDER).sort_by(SortBy.AREA)[0]
        study(tube, base, [pressure(bore, 10)], material=ALU)
        answer, at = field(tube, [(10, 0, 0), (0, 20, 0), (10, 0, 30)])   # the free end has no clamp effect
        hoop, radial = 10 * (20**2 + 10**2) / (20**2 - 10**2), -10
        inner = sqrt(hoop**2 + radial**2 - hoop * radial)
        outer = 2 * 10 * 10**2 / (20**2 - 10**2)
        grow = 10 * 10 / E * ((20**2 + 10**2) / (20**2 - 10**2) + NU)
        self.assertAlmostEqual(at[0, 0], inner, delta=0.05 * inner)
        self.assertAlmostEqual(at[1, 0], outer, delta=0.05 * outer)
        self.assertAlmostEqual(at[2, 1], grow, delta=0.02 * grow)
        np.testing.assert_allclose(answer["reactions"], [0, 0, 0], atol=2)

    def test_own_weight(self):
        rod = Box(10, 10, 200)
        _, top = ends(rod, Axis.Z)
        study(rod, top, [acceleration((0, 0, -1))], material=ALU)
        answer, at = field(rod, [(0, 0, -100), (5, 0, 0)])
        weight = RHO * 1e-9 * 20000 * 9806.65
        sag = RHO * 1e-9 * 9806.65 * 200**2 / (2 * E)
        self.assertAlmostEqual(-at[0, 3], sag, delta=0.02 * sag)
        self.assertAlmostEqual(at[1, 0], weight / 100 / 2, delta=0.05 * weight / 200)
        np.testing.assert_allclose(answer["reactions"], [0, 0, weight], atol=1e-6)

    def test_torque_on_a_shaft(self):
        shaft = Cylinder(10, 80)
        base, top = ends(shaft, Axis.Z)
        study(shaft, base, [torque(top, 100000, Axis.Z)], material=ALU)
        answer, at = field(shaft, [(10, 0, 0), (10, 0, 40)])
        tau = 2 * 100000 / (pi * 10**3)
        twist = 100000 * 80 / (E / (2 * (1 + NU)) * pi * 10**4 / 2)
        self.assertAlmostEqual(at[0, 0], sqrt(3) * tau, delta=0.05 * sqrt(3) * tau)
        self.assertAlmostEqual(at[1, 2], twist * 10, delta=0.02 * twist * 10)
        np.testing.assert_allclose(answer["reactions"], [0, 0, 0], atol=2)

    def test_not_held(self):
        block = Box(10, 10, 10)
        study(block, [], [force(block.faces()[0], (1, 0, 0))], material=ALU)
        with self.assertRaisesRegex(ValueError, "Nothing holds the part"):
            solve(block)
        two = Compound(children=[Box(5, 5, 5), Pos(20, 0, 0) * Box(5, 5, 5)])
        study(two, two.faces()[0], [], material=ALU)
        with self.assertRaisesRegex(ValueError, "2 solids"):
            solve(two)
        study(block, block.faces()[0], [], material=ALU)
        block.study["loads"] = [{"faces": [7], "pressure": 1}]
        with self.assertRaisesRegex(ValueError, "no face 7"):
            solve(block)
        self.assertEqual(study(block, block.faces()[0], [], material=ALU) and solve(block).stress, 0)

    def test_face_numbers_on_40_faces(self):
        # a staircase of unequal steps: every face has its own area times normal
        points, x, y = [(0, 0)], 0, 0
        for i in range(18):
            x += 3 + 0.2 * i
            points.append((x, y))
            y += 2 + 0.1 * i
            points.append((x, y))
        points += [(x, y + 5), (0, y + 5)]
        stairs = extrude(make_face(Polyline(*points, close=True)), 8)
        faces = stairs.faces()
        self.assertEqual(len(faces), 40)
        loads = [pressure(face, 0.01 * (i + 1) ** 1.5) for i, face in enumerate(faces)]
        study(stairs, faces[0], loads, material=ALU)
        expected = sum(np.array(tuple(face.normal_at())) * face.area * load["pressure"]
                       for face, load in zip(faces, loads))
        np.testing.assert_allclose(solve(stairs).reactions, expected, rtol=1e-6)

    def test_moved_part(self):
        def bar():
            made = Box(40, 10, 10)
            wall, tip = ends(made, Axis.X)
            return made, wall, tip

        flat, wall, tip = bar()
        study(flat, wall, [force(tip, (0, 0, -50)), torque(tip, 500, Axis.X)], material=ALU)
        place = Pos(30, -20, 10) * Rot(20, 35, 50)
        moved = place * flat                     # moved after the study
        self.assertEqual(moved.study, flat.study)
        there = place * bar()[0]                 # studied where it stands
        wall, tip = (there.faces()[n - 1] for n in (flat.study["fixed"][0], flat.study["loads"][0]["faces"][0]))
        turn = Location((0, 0, 0), (20, 35, 50))
        down = (turn * Pos(0, 0, -50)).position
        axis = ((place * Pos(0, 0, 0)).position, (turn * Pos(1, 0, 0)).position)
        study(there, wall, [force(tip, down), torque(tip, 500, axis)], material=ALU)
        self.assertEqual(there.study["fixed"], flat.study["fixed"])
        for a, b in zip(there.study["loads"], flat.study["loads"]):
            np.testing.assert_allclose(a.get("force", a.get("axis")), b.get("force", b.get("axis")), atol=1e-6)
        one = solve(flat)
        with tempfile.TemporaryDirectory() as keep:
            os.environ["LIVE_CAD_KEEP"] = keep
            try:
                two, again = solve(moved), solve(moved)
            finally:
                del os.environ["LIVE_CAD_KEEP"]
            self.assertEqual(len(os.listdir(keep)), 1)
        self.assertEqual(two, again)
        self.assertAlmostEqual(one.deflection, two.deflection, places=6)
        self.assertAlmostEqual(one.deflection, solve(there).deflection, delta=0.01 * one.deflection)

    def test_materials(self):
        self.assertEqual(strength.properties("PETG")["yield"], 42.8)
        made = strength.properties("alu_g6061_t6")
        for key, value in {"E": 68000, "nu": 0.335, "yield": 240, "density": 2.7}.items():
            self.assertAlmostEqual(made[key], value)
        for bad in (None, "", "oak", "unobtainium", {"E": 1}):
            with self.assertRaises(ValueError):
                strength.properties(bad)


if __name__ == "__main__":
    unittest.main()
