"""The stress study against hand calculations. Needs build123d here and uv for server/strength.py."""
import os
import subprocess
import sys
import tempfile
import unittest
from math import cos, pi, sin, sqrt
from pathlib import Path

import numpy as np
from build123d import *

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "library"))
import strength
from strength import acceleration, carried, force, pressure, solve, study, torque

E, NU, RHO = 68000.0, 0.33, 2.7
ALU = dict(E=E, nu=NU, yield_=270, density=RHO)


def field(part, points):
    """The answer, and von Mises, dx, dy, dz at each point of the surface, or the point of it that is closest."""
    with tempfile.TemporaryDirectory() as folder:
        brep, out = (os.path.join(folder, n) for n in ("part.brep", "field"))
        export_brep(part.located(Location()), brep)
        answer = strength.solver().ask({"brep": brep, "study": part.study, "field": out})
        raw = Path(out).read_bytes()
    count, sides = np.frombuffer(raw, "<u4", 2)
    vertices = np.frombuffer(raw, "<f4", 7 * count, 8).reshape(-1, 7).astype(float)
    triangles = np.frombuffer(raw, "<u4", 3 * sides, 8 + 28 * count).reshape(-1, 3)
    at = []
    for point in points:
        a, b, c = (vertices[triangles[:, k]] for k in range(3))
        u, v, w = b[:, :3] - a[:, :3], c[:, :3] - a[:, :3], np.asarray(point, float) - a[:, :3]
        uu, vv, uv, wu, wv = (np.einsum("ij,ij->i", p, q) for p, q in ((u, u), (v, v), (u, v), (w, u), (w, v)))
        s = (vv * wu - uv * wv) / (uu * vv - uv * uv)
        t = (uu * wv - uv * wu) / (uu * vv - uv * uv)
        s, t = np.clip(s, 0, 1), np.clip(t, 0, 1)
        over = np.maximum(1, s + t)
        s, t = (s / over)[:, None], (t / over)[:, None]
        there = a + s * (b - a) + t * (c - a)
        at.append(there[np.linalg.norm(there[:, :3] - point, axis=1).argmin(), 3:])
    return answer, np.array(at)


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

    def test_force_away_from_the_end(self):
        bar = Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER))
        wall, tip = ends(bar, Axis.X)
        study(bar, wall, [force(tip, (0, 0, -100), at=(140, 30, 0))], material=ALU)     # 40 on, and 30 to the side
        answer, at = field(bar, [(100, 0, 0), (100, 5, 0), (100, -5, 0)])
        inertia, shear = 10**4 / 12, E / (2 * (1 + NU))
        sag = (100 * 100**3 / 3 + 100 * 40 * 100**2 / 2) / (E * inertia) + 100 * 100 / (5 / 6 * shear * 100)    # 0.95
        self.assertAlmostEqual(-at[0, 3], sag, delta=0.02 * sag)
        twist = 100 * 30 * 100 / (shear * 0.1406 * 10**4)
        # down on the side of the force
        self.assertAlmostEqual(at[2, 3] - at[1, 3], twist * 10, delta=0.03 * twist * 10)
        np.testing.assert_allclose(answer["reactions"], [0, 0, 100], atol=1e-3)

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

    def test_a_part_that_turns(self):
        """As from_run gives it: the pull at one point, and how fast the part turns about Z at its clamped end."""
        bar = Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER))
        wall, tip = ends(bar, Axis.X)
        own, still = 100 * 100 * RHO * 1e-9, (0, 0, 0)    # tonnes
        spin = {**acceleration(still), "about": still, "turning": (0, 0, 1000), "speeding": still}
        study(bar, wall, [spin, carried(tip, 0.1, at=(120, 0, 0))], material=ALU)
        thrown = 1000**2 * (own * 50 + 1e-4 * 120)
        np.testing.assert_allclose(solve(bar).reactions, (-thrown, 0, 0), atol=1e-3 * thrown)
        # speeding up, every piece lags in proportion to how far out it is, which bends the bar more than one even pull
        start = {**acceleration((0, -1e5 * 50 / 9806.65, 0)), "about": (50, 0, 0), "turning": still, "speeding": (0, 0, 1e5)}
        answer = solve(study(bar, wall, [start], material=ALU))
        np.testing.assert_allclose(answer.reactions, (0, 1e5 * own * 50, 0), atol=1e-3 * 1e5 * own * 50)
        most = 1e5 * own    # N/mm at the tip
        sag = 11 * most * 100**4 / (120 * E * 10**4 / 12) + most * 100**2 / (3 * 5 / 6 * E / (2 * (1 + NU)) * 100)
        self.assertAlmostEqual(answer.deflection, sag, delta=0.03 * sag)    # 0.44 mm, 0.30 under an even pull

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

    def column(self, z, at=None, **options):
        """A square column of 10 x 10 x 200 about the origin, clamped below, with z newtons on top, or at a point."""
        post = Box(10, 10, 200)
        base, top = ends(post, Axis.Z)
        return solve(study(post, base, [force(top, (0, 0, z), at)], material=ALU, **options))

    def test_column_buckles(self):
        inertia = 10**4 / 12
        critical = pi**2 * E * inertia / (4 * 200**2)     # Euler, one end clamped and one free: 3495 N, twice over
        first = 1.875104**2 / (2 * pi * 200**2) * sqrt(E * inertia / (RHO * 1e-9 * 100))     # 202.7 Hz
        answer = self.column(-1000)
        self.assertAlmostEqual(answer.buckling, critical / 1000, delta=0.02 * critical / 1000)
        first *= sqrt(1 - 1000 / critical)                # the load takes this part of the stiffness: 171.3 Hz
        self.assertAlmostEqual(answer.frequency, first, delta=0.02 * first)
        self.assertTrue(answer.ok, answer)
        heavy = self.column(-2500)                        # strong enough, but too near buckling
        self.assertAlmostEqual(heavy.buckling, critical / 2500, delta=0.02 * critical / 2500)
        self.assertGreater(heavy.safety, 2)
        self.assertFalse(heavy.ok)
        # a point in the center of the face is no arm
        post = Box(10, 10, 200)
        base, top = ends(post, Axis.Z)
        self.assertNotIn("at", force(top, (0, 0, -1000)))
        middle = (0, 0, 100)
        same = solve(study(post, base, [force(top, (0, 0, -1000), middle), carried(top, 1, middle)], material=ALU))
        # netgen meshes on several threads, so the same part gets another mesh each time: the peak stress moves by 0.3 %
        for key, share in (("buckling", 1e-3), ("stress", 1e-2), ("deflection", 1e-3)):
            self.assertAlmostEqual(getattr(same, key), getattr(answer, key), delta=share * getattr(answer, key))
        own = 10 * 10 * 200 * RHO * 1e-9                  # tonnes
        first = sqrt(3 * E * inertia / 200**3 / (1e-3 + 0.2427 * own)) / (2 * pi)
        first *= sqrt(1 - 1000 / critical)                # 19.4 Hz
        self.assertAlmostEqual(same.frequency, first, delta=0.02 * first)

    def arm(self, height):
        """The load that buckles that column when it stands this far above its top, on a rigid arm."""
        # k h tan(k L) = 1 for k^2 = P / EI, written without its poles: one root of x = k L lies between 0 and pi
        low, high = 0, pi
        for _ in range(60):
            x = (low + high) / 2
            low, high = (x, high) if cos(x) > x * height / 200 * sin(x) else (low, x)
        return low**2 * E * 10**4 / 12 / 200**2

    def test_column_with_its_load_on_an_arm(self):
        self.assertAlmostEqual(self.arm(0), pi**2 * E * 10**4 / 12 / (4 * 200**2), places=6)     # Euler
        for height in (40, -40):                          # 0.70 and 1.53 times the load without an arm
            critical = self.arm(height)
            answer = self.column(-1000, (0, 0, 100 + height))
            self.assertAlmostEqual(answer.buckling, critical / 1000, delta=0.02 * critical / 1000)

    def test_pulled_column_and_least_frequency(self):
        answer = self.column(1000, above=150)
        self.assertIsNone(answer.buckling)
        self.assertFalse([note for note in answer.notes if note.startswith("Buckling")])
        self.assertAlmostEqual(answer.frequency, 202.7, delta=4)     # without what the pull adds
        self.assertTrue(answer.ok, answer)
        self.assertTrue(any("carried(faces, kg)" in note for note in answer.notes))
        self.assertFalse(self.column(1000, above=300).ok)

    def test_what_the_part_carries(self):
        post = Box(10, 10, 200)
        base, top = ends(post, Axis.Z)
        own = 10 * 10 * 200 * RHO * 1e-9                  # tonnes
        first = sqrt(3 * E * 10**4 / 12 / 200**3 / (1e-3 + 0.2427 * own)) / (2 * pi)     # 23 Hz, a ninth of the bare 203
        study(post, base, [acceleration((0, 0, -1)), carried(top, 1)], material=ALU, above=150)
        answer = solve(post)
        self.assertAlmostEqual(answer.frequency, first, delta=0.02 * first)
        self.assertAlmostEqual(answer.reactions[2], (1e-3 + own) * 9806.65, delta=0.01)     # it is pulled on too
        self.assertFalse(answer.ok)
        self.assertFalse(any("carried(faces, kg)" in note for note in answer.notes))
        self.assertRaisesRegex(ValueError, "above 0 kg", carried, top, 0)

    def test_what_stands_above_the_part(self):
        post = Box(10, 10, 200)
        base, top = ends(post, Axis.Z)
        study(post, base, [acceleration((0, 0, -1)), carried(top, 1, at=(0, 0, 140))], material=ALU)
        answer = solve(post)
        stiff, own = E * 10**4 / 12, 10 * 10 * 200 * RHO * 1e-9
        # deflection and turn of the end, from a force and a moment there; the arm adds up both
        bend = np.array([[200**3 / 3, 200**2 / 2], [200**2 / 2, 200]]) / stiff
        first = 1 / (2 * pi * sqrt(np.array([1, 40]) @ bend @ np.array([1, 40]) * 1e-3))     # 17.7 Hz, 23 with no arm
        self.assertAlmostEqual(answer.frequency, first, delta=0.02 * first)
        self.assertAlmostEqual(answer.reactions[2], (1e-3 + own) * 9806.65, delta=0.01)
        # the weight on the arm, and a little of the column's own, whose limit is 7.837 EI / L^2
        share = 1e-3 * 9806.65 / self.arm(40) + own * 9806.65 / (7.837 * stiff / 200**2)
        self.assertAlmostEqual(answer.buckling, 1 / share, delta=0.02 / share)     # 246, 350 with no arm
        self.assertTrue(any("turns about its own center" in note for note in answer.notes))

    def test_what_a_joint_carries_counts_for_the_frequency_alone(self):
        """As from_run gives it: a force at a point, and the mass that it is the weight of."""
        post = Box(10, 10, 200)
        base, top = ends(post, Axis.Z)
        own, middle = 10 * 10 * 200 * RHO * 1e-9, (0, 0, 100)
        push, loads = force(top, (0, 0, -1e-3 * 9806.65), middle), [acceleration((0, 0, -1))]
        alone, moved, by_hand = (solve(study(post, base, [*loads, one], material=ALU, above=150))
                                 for one in (push, {**push, "inert": 1}, carried(top, 1, middle)))
        first = sqrt(3 * E * 10**4 / 12 / 200**3 / (1e-3 + 0.2427 * own)) / (2 * pi)     # 23 Hz, and 203 without it
        self.assertAlmostEqual(moved.frequency, first, delta=0.02 * first)
        self.assertAlmostEqual(moved.frequency, by_hand.frequency, delta=1e-3 * first)
        self.assertEqual((alone.ok, moved.ok), (True, False))
        np.testing.assert_allclose(moved.reactions, [0, 0, (1e-3 + own) * 9806.65], atol=1e-3)    # once, not twice
        for key, share in (("buckling", 1e-3), ("stress", 1e-2), ("deflection", 1e-3)):    # as in test_column_buckles
            self.assertAlmostEqual(getattr(moved, key), getattr(alone, key), delta=share * getattr(alone, key))
        self.assertTrue(any("carried(faces, kg)" in note for note in alone.notes))
        self.assertFalse(any("carried(faces, kg)" in note for note in moved.notes))
        self.assertTrue(any("as carried() says, in a study without from_run." in note for note in moved.notes))
        self.assertEqual([any("leaves out a loose part" in note for note in one.notes) for one in (alone, moved, by_hand)],
                         [False, True, False])
        self.assertTrue(any(note.endswith("as carried() says.") for note in by_hand.notes))

    def test_what_stands_on_a_wide_face(self):
        post = Box(10, 10, 40) + Pos(0, 0, 25) * Box(100, 100, 10)
        base, top = ends(post, Axis.Z)
        spread, middle = (solve(study(post, base, [acceleration((0, 0, -1)), carried(top, 1, at)], material=ALU))
                          for at in (None, (0, 0, 30)))
        # A point in the center of the face changes nothing: the mass stays as wide as the face, and twists the post at
        # about 104 Hz. As a bare point it could only bend it, at about 158 Hz.
        self.assertAlmostEqual(middle.frequency, spread.frequency, delta=0.005 * spread.frequency)

    def test_strip_buckles_sideways(self):
        strip = Box(200, 2, 20)
        wall, tip = ends(strip, Axis.X)
        study(strip, wall, [force(tip, (0, 0, -20))], material=ALU)
        weak = 20 * 2**3 / 12
        twisting = 20 * 2**3 / 3 * (1 - 0.63 * 2 / 20)
        critical = 4.013 * sqrt(E * weak * E / (2 * (1 + NU)) * twisting) / 200**2     # 108 N, end load on a cantilever
        # the clamp also holds the end against warping, which raises it by 5 percent
        warping = E * 20**3 * 2**3 / 144
        critical /= (1 - sqrt(warping / (E / (2 * (1 + NU)) * twisting)) / 200) ** 2     # 113 N
        self.assertAlmostEqual(solve(strip).buckling, critical / 20, delta=0.04 * critical / 20)
        # the same load 100 beyond the tip: twist'' + (P s)^2 / (EI GJ) twist = 0, with s from the load, no slope at the
        # tip, and no twist at the wall, which the warping brings nearer by the same length as above
        clear = sqrt(warping / (E / (2 * (1 + NU)) * twisting))
        low, high, step = 0, critical, (200 - clear) / 2000
        for _ in range(40):
            load = (low + high) / 2
            twist, slope = 1, 0
            for i in range(2000):
                bent = load * (100 + (i + 0.5) * step)
                slope -= step * bent**2 / (E * weak * E / (2 * (1 + NU)) * twisting) * twist
                twist += step * slope
            low, high = (load, high) if twist > 0 else (low, load)
        study(strip, wall, [force(tip, (0, 0, -20), at=(200, 0, 0))], material=ALU)
        self.assertAlmostEqual(solve(strip).buckling, low / 20, delta=0.04 * low / 20)     # 52 N

    def test_pressure_all_round_does_not_buckle(self):
        strip = Box(500, 20, 2)
        faces = strip.faces().sort_by(Axis.X)
        # taken as keeping its direction, this pressure would buckle the strip at 1.1 times itself
        answer = solve(study(strip, faces[0], [pressure(faces[1:], 0.1)], material=ALU))
        self.assertIsNone(answer.buckling)
        self.assertTrue(answer.ok, answer)

    def test_largest_eigenvalue(self):
        server = str(Path(__file__).parent)
        code = (f"import sys; sys.path.insert(0, {server!r}); import strength as s; import numpy as np\n"
                "def of(d): return s.largest(lambda x: d * x, lambda r: r.copy(), len(d), 1e-3)\n"
                # double, and negative ones twenty times its size
                "value, sure = of(np.r_[0.5, 0.5, np.linspace(-10, -1, 500)])\n"
                "assert sure and abs(value - 0.5) < 5e-5, (value, sure)\n"
                "assert of(np.linspace(-10, -1, 500))[0] < 1e-3\n"
                # one that has not settled counts as over the floor
                "for d in (np.linspace(-10, 5e-4, 4000), np.linspace(-1, 9.9e-4, 9000)):\n"
                "    value, sure = of(d); assert sure or value >= 1e-3, (value, sure)\n"
                "value, sure = of(np.array([0.25, -1.0, 0.1]))\n"
                "assert sure and abs(value - 0.25) < 1e-12, (value, sure)")
        done = subprocess.run(["uv", "run", "--quiet", "--no-project", "--with", "ngsolve==6.2.2608", "--with",
                               "numpy", "python", "-c", code], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_not_held(self):
        block = Box(10, 10, 10)
        study(block, [], [force(block.faces()[0], (1, 0, 0))], material=ALU)
        with self.assertRaisesRegex(ValueError, "Nothing holds the part"):
            solve(block)
        with self.assertRaisesRegex(ValueError, "assembly"):
            study(Compound(children=[Box(5, 5, 5)]), [], [], material=ALU)
        two = Compound([Box(5, 5, 5), Pos(20, 0, 0) * Box(5, 5, 5)])
        study(two, two.faces()[0], [], material=ALU)
        with self.assertRaisesRegex(ValueError, "2 solids"):
            solve(two)
        study(block, block.faces()[0], [], material=ALU)
        block.study["loads"] = [{"faces": [7], "pressure": 1}]
        with self.assertRaisesRegex(ValueError, "no face 7"):
            solve(block)
        wall, tip = ends(block, Axis.X)
        for loads, message in (([], "No loads"), ([force(wall, (0, 0, -1e5)), force(tip, (0, 0, -1))], "fixed face"),
                               ([force(tip, (0, 0, 0))], "without stress")):
            with self.assertRaisesRegex(ValueError, message):
                solve(study(block, wall, loads, material=ALU))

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
        loads = [pressure(face, 0.01 * (i + 1) ** 1.5) for i, face in enumerate(faces)][1:]    # not the fixed one
        study(stairs, faces[0], loads, material=ALU)
        expected = sum(np.array(tuple(face.normal_at())) * face.area * load["pressure"]
                       for face, load in zip(faces[1:], loads))
        np.testing.assert_allclose(solve(stairs).reactions, expected, rtol=1e-6)

    def test_moved_part(self):
        def bar():
            made = Box(40, 10, 10)
            wall, tip = ends(made, Axis.X)
            return made, wall, tip

        flat, wall, tip = bar()
        study(flat, wall, [force(tip, (0, 0, -50), at=(30, 8, 6)), torque(tip, 500, Axis.X), acceleration((0, 0, -1)),
                           carried(tip, 0.1, at=(35, 0, 10))], material=ALU)
        place = Pos(30, -20, 10) * Rot(20, 35, 50)
        moved = place * flat                     # moved after the study
        self.assertEqual(moved.study, flat.study)
        there = place * bar()[0]                 # studied where it stands
        wall, tip = (there.faces()[n - 1] for n in (flat.study["fixed"][0], flat.study["loads"][0]["faces"][0]))
        turn = Location((0, 0, 0), (20, 35, 50))
        down, fall = ((turn * Pos(0, 0, z)).position for z in (-50, -1))
        load, body = ((place * Pos(*point)).position for point in ((30, 8, 6), (35, 0, 10)))
        axis = ((place * Pos(0, 0, 0)).position, (turn * Pos(1, 0, 0)).position)
        study(there, wall, [force(tip, down, load), torque(tip, 500, axis), acceleration(fall), carried(tip, 0.1, body)],
              material=ALU)
        self.assertEqual(there.study["fixed"], flat.study["fixed"])
        for a, b in zip(there.study["loads"], flat.study["loads"]):
            self.assertEqual(a.keys(), b.keys())
            for key in {"force", "axis", "acceleration", "at"} & b.keys():
                np.testing.assert_allclose(a[key], b[key], atol=1e-6)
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
        stood = solve(there)
        for key in ("deflection", "frequency"):
            self.assertAlmostEqual(getattr(one, key), getattr(stood, key), delta=0.01 * getattr(one, key))

    def test_clamped_disc(self):
        disc = Cylinder(50, 8)
        _, top = ends(disc, Axis.Z)
        study(disc, disc.faces().filter_by(GeomType.CYLINDER), [pressure(top, 1)], material=ALU)
        rim = 3 / 4 * (50 / 8) ** 2 * sqrt(1 - NU + NU * NU)    # plate theory: radial, NU times it around
        self.assertAlmostEqual(solve(disc).stress, rim, delta=0.1 * rim)

    def test_too_detailed_or_too_narrow(self):
        server = str(Path(__file__).parent)
        code = (f"import sys; sys.path.insert(0, {server!r}); import strength as s\n"
                "from netgen.occ import Box\n"
                "Box((0, 0, 0), (10, 10, 10)).WriteBrep('a.brep')\n"
                "def says(**load):\n"
                "    try: s.analyze({'brep': 'a.brep', 'study': {'fixed': [1], 'loads': [{'faces': [2], **load}], "
                "'E': 1, 'nu': 0.3, 'yield': 1, 'density': 1}})\n"
                "    except ValueError as e: return str(e)\n"
                "s.NARROW = 1\n"
                "assert 'too narrow' in says(force=[0, 0, 1], at=[0, 0, 20])\n"
                "s.LIMIT = 30\n"
                "assert 'too detailed' in says(pressure=1)")
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(["uv", "run", "--quiet", "--no-project", "--with", "ngsolve==6.2.2608", "--with",
                                   "numpy", "python", "-c", code], cwd=folder, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_materials(self):
        self.assertEqual(strength.properties("PETG")["yield"], 42.8)
        part = Box(1, 1, 1)
        part.material = "ASA"
        self.assertEqual(strength.properties(part.material)["yield"], 32)
        with self.assertRaisesRegex(ValueError, "no yield_strength"):
            strength.properties("tpu")
        made = strength.properties("alu_g6061_t6")
        for key, value in {"E": 68000, "nu": 0.335, "yield": 240, "density": 2.7}.items():
            self.assertAlmostEqual(made[key], value)
        for bad in (None, "", "oak", "unobtainium", {"E": 1}):
            with self.assertRaises(ValueError):
                strength.properties(bad)


if __name__ == "__main__":
    unittest.main()
