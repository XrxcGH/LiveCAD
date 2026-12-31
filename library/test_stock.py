import time
import unittest
from itertools import combinations
from math import cos, pi, radians, sin, sqrt, tan

from build123d import *

from stock import (angle, box_tube, channel, cope, gusset, holes_along, isogrid, miter, plate, round_tube,
                   rounded, truss)

FILLET = 1 - pi / 4          # area between a square corner and its arc, per r squared


def arcs(face):
    return [e for e in face.edges() if e.geom_type == GeomType.CIRCLE]


def concave(face, edge):
    """An arc whose center is in the void is an inside corner of the material."""
    return not face.is_inside(edge.arc_center)


def rect_with_holes():
    return (Rectangle(400, 300, align=Align.MIN) - [Pos(x, y) * Circle(4) for x, y, *_ in NODES]).face()


NODES = [(x, y, 12) for x in (30, 115, 200, 285, 370) for y in (30, 90, 150, 210, 270)]


class Rounded(unittest.TestCase):
    def test_l_outline_and_square_cutout(self):
        outline = make_face(Polyline((0, 0), (100, 0), (100, 40), (40, 40), (40, 100), (0, 100), close=True))
        face = (outline - Pos(20, 20) * Rectangle(16, 16)).face()
        made = rounded(face, 6)
        # one concave corner of the L and four of the cutout, each adding (1 - pi/4) r^2
        self.assertAlmostEqual(made.area, face.area + 5 * FILLET * 9, places=3)
        self.assertEqual(len(arcs(made)), 5)
        for edge in arcs(made):
            self.assertAlmostEqual(edge.radius, 3, places=4)
        points = [(v.X, v.Y) for v in made.vertices()]
        for corner in ((0, 0), (100, 0), (100, 40), (40, 100), (0, 100)):
            self.assertTrue(any(abs(x - corner[0]) + abs(y - corner[1]) < 1e-6 for x, y in points), corner)

    def test_many_cutouts_arcs_and_round_holes(self):
        holes = [Pos(x, y) * Rectangle(20, 12) for x in (30, 70, 110) for y in (20, 60)]
        holes += [Pos(150, 40) * Circle(3), Pos(180, 40) * SlotOverall(30, 10)]
        face = (Rectangle(220, 80, align=Align.MIN) - holes).face()
        made = rounded(face, 6)
        self.assertAlmostEqual(made.area, face.area + 24 * FILLET * 9, places=2)
        for edge in arcs(made):
            self.assertGreaterEqual(edge.radius, 3 - 1e-6)

    def test_already_rounded_is_unchanged(self):
        face = RectangleRounded(80, 50, 10).face()
        self.assertAlmostEqual(rounded(face, 6).area, 4000 - 4 * FILLET * 100, places=3)

    def test_does_not_fit(self):
        for cut in (Rectangle(5, 30), Circle(2), Pos(-15, 0) * Rectangle(20, 20) + Pos(15, 0) * Rectangle(20, 20)
                    + Rectangle(12, 4)):
            with self.assertRaisesRegex(ValueError, "does not fit"):
                rounded((Rectangle(100, 60) - cut).face(), 6)


class Pockets(unittest.TestCase):
    def check(self, face, made, rib, corner, zones):
        self.assertEqual(len(made.faces()), 1)
        out = made.face()
        solid = plate(out, 5)
        self.assertTrue(solid.is_valid)
        self.assertAlmostEqual(solid.volume, 5 * out.area, places=2)
        self.assertLess(out.area, 0.8 * face.area)
        holes = [Face(w) for w in face.inner_wires()]
        found = [Face(w) for w in out.inner_wires()]
        found = [f for f in found if not any(abs(f.area - h.area) < 1e-6 and
                 (f.center() - h.center()).length < 1e-6 for h in holes)]
        self.assertGreater(len(found), 10)
        for pocket in found:
            for edge in arcs(pocket):
                # convex arcs of a pocket are the cutter radius; concave ones bend around a pad or the border
                if pocket.is_inside(edge.arc_center):
                    self.assertAlmostEqual(edge.radius, corner, places=4)
            # every vertex is tangent, so no inside corner is sharp
            wire = pocket.outer_wire()
            edges = wire.order_edges()
            for a, b in zip(edges, edges[1:] + edges[:1]):
                turn = a.tangent_at(1).get_signed_angle(b.tangent_at(0))
                sharp = abs(turn) > 0.1
                if sharp:
                    self.assertFalse(pocket.is_inside(a @ 1 - (a.tangent_at(1) - b.tangent_at(0)) * 0.05))
        closest = min(a.outer_wire().distance_to(b.outer_wire()) for a, b in combinations(found, 2)
                      if (a.center() - b.center()).length < 150)
        self.assertAlmostEqual(closest, rib, delta=1e-3)
        border = min(p.outer_wire().distance_to(face.outer_wire()) for p in found)
        self.assertGreaterEqual(border, rib - 1e-3)
        for x, y, r in zones:
            spot = Vertex(x, y, 0)
            self.assertGreaterEqual(min(p.distance_to(spot) for p in found), r - 1e-3)

    def test_truss(self):
        face = rect_with_holes()
        start = time.perf_counter()
        made = truss(face, NODES, 8, 4)
        took = time.perf_counter() - start
        print(f"\ntruss 400 x 300, 25 nodes: {took:.2f} s")
        self.check(face, made, 8, 4, NODES)

    def test_isogrid(self):
        face = Rectangle(300, 200, align=Align.MIN).face()
        keep = [(100, 100, 30), (220, 60, 15)]
        start = time.perf_counter()
        made = isogrid(face, 45, 4, 3, keep=keep)
        print(f"\nisogrid 300 x 200, side 45: {time.perf_counter() - start:.2f} s")
        self.check(face, made, 4, 3, keep)

    def test_truss_with_cutouts(self):
        big = [Pos(150, 150) * Rectangle(60, 50), Pos(300, 100) * Circle(25)]
        face = (Rectangle(400, 300, align=Align.MIN) - big).face()
        made = truss(face, [(30, 30), (370, 30), (370, 270), (30, 270), (200, 200)], 8, 4)
        self.assertTrue(plate(made, 3).is_valid)
        self.assertAlmostEqual(plate(made, 3).volume, 3 * made.face().area, places=2)
        holes = [Face(w) for w in face.inner_wires()]
        cut = [w for w in made.face().inner_wires() if all(abs(Face(w).area - h.area) > 1e-6 for h in holes)]
        self.assertEqual(len(made.face().inner_wires()), len(cut) + 2)
        self.assertGreater(len(cut), 3)
        self.assertGreaterEqual(min(w.distance_to(h.outer_wire()) for w in cut for h in holes), 8 - 1e-3)

    def test_too_thick(self):
        with self.assertRaisesRegex(ValueError, "no room"):
            truss(Rectangle(20, 20), [], 12, 4)


class Tubes(unittest.TestCase):
    def test_box(self):
        tube = box_tube(40, 20, 2, 100)
        # outside radius 3, inside radius 1
        area = (40 * 20 - 4 * FILLET * 9) - (36 * 16 - 4 * FILLET * 1)
        self.assertAlmostEqual(tube.volume, area * 100, places=2)
        self.assertEqual(sorted({round(e.radius, 6) for e in tube.edges() if e.geom_type == GeomType.CIRCLE}),
                         [1, 3])
        box = tube.bounding_box()
        for got, want in zip((box.size.X, box.size.Y, box.size.Z, box.min.Z), (40, 20, 100, 0)):
            self.assertAlmostEqual(got, want, places=5)
        self.assertAlmostEqual(box_tube(25, 25, 2, 10, corner=0).volume, (625 - 441) * 10, places=4)

    def test_other_sections(self):
        self.assertAlmostEqual(round_tube(30, 2, 50).volume, pi * (15**2 - 13**2) * 50, places=3)
        self.assertAlmostEqual(angle(30, 20, 3, 10).volume, (30 * 3 + 17 * 3) * 10, places=4)
        self.assertAlmostEqual(channel(30, 20, 3, 10).volume, (30 * 20 - 24 * 17) * 10, places=4)

    def test_holes(self):
        tube = box_tube(40, 20, 2, 100, corner=0)
        one = pi * 2.5**2 * 2                                   # one 5 mm hole in one 2 mm wall
        for through, walls in ((True, 2), (False, 1)):
            cutters = holes_along(tube, "top", 5, 20, 10, rows=2, row_pitch=16, through=through)
            solids = cutters.solids()
            self.assertEqual(len(solids), 10)                   # 10, 30, 50, 70, 90, two rows
            self.assertEqual(sorted({round(s.center().Z, 6) for s in solids}), [10, 30, 50, 70, 90])
            self.assertEqual(sorted({round(s.center().X, 6) for s in solids}), [-8, 8])
            made = tube - cutters
            self.assertAlmostEqual(tube.volume - made.volume, 10 * walls * one, places=3)
        self.assertFalse(made.solid().is_inside((8, 9, 10)))
        self.assertTrue(made.solid().is_inside((8, -9, 10)))
        side = tube - holes_along(tube, "left", 5, 200, 10, through=False)
        self.assertFalse(side.solid().is_inside((-19, 0, 10)))
        self.assertTrue(side.solid().is_inside((19, 0, 10)))

    def test_miter(self):
        for end in ("start", "end"):
            made = miter(box_tube(40, 20, 2, 100, corner=0), end, 30)
            for y, want in ((10, 100), (-10, 100 - 20 * tan(radians(30)))):
                line = [v.Z for v in made.vertices() if abs(v.Y - y) < 1e-6]
                self.assertAlmostEqual(max(line) - min(line), want, places=5)
            # the cut is through the middle of the section, so the average length is what remains
            self.assertAlmostEqual(made.volume, (800 - 576) * (100 - 10 * tan(radians(30))), places=2)

    def test_cope(self):
        for end, z, way in (("end", 200, 1), ("start", 0, -1)):
            for degrees in (90, 45, 135):
                made = cope(round_tube(30, 2, 200), end, 40, angle=degrees)
                self.assertEqual(len(made.solids()), 1)
                axis = Vector(sin(radians(degrees)), 0, way * cos(radians(degrees)))
                points = [e @ (i / 40) for e in made.edges() for i in range(41)]
                gaps = [(p - Vector(0, 0, z)).cross(axis).length for p in points]
                # nothing is inside the other tube, and the end lies on it
                self.assertAlmostEqual(min(gaps), 20, delta=1e-3)
                self.assertGreater(sum(abs(g - 20) < 1e-3 for g in gaps), 40)
                for i in range(12):
                    spot = Vector(14 * cos(i * pi / 6), 14 * sin(i * pi / 6), z - way * 120)
                    self.assertTrue(made.solid().is_inside(spot))


class Gusset(unittest.TestCase):
    def test_margin(self):
        points = [(0, 0), (60, 0), (0, 40), (20, 10)]
        flat = gusset(points, 5, margin=7)
        outer = flat.face().outer_wire()
        for x, y in points[:3]:
            self.assertAlmostEqual(outer.distance_to(Vertex(x, y, 0)), 9.5, places=4)
        self.assertGreaterEqual(outer.distance_to(Vertex(20, 10, 0)), 9.5)
        # hull of equal circles: triangle + perimeter * R + pi R^2, less the holes
        area = 1200 + (60 + 40 + sqrt(60**2 + 40**2)) * 9.5 + pi * 9.5**2 - 4 * pi * 2.5**2
        self.assertAlmostEqual(flat.area, area, places=2)
        self.assertAlmostEqual(gusset(points, 5, 3, margin=7).volume, 3 * area, places=1)


class Errors(unittest.TestCase):
    def test_errors(self):
        tube = box_tube(40, 20, 2, 100)
        for call in (lambda: plate(Rectangle(10, 10), 0), lambda: rounded(Rectangle(10, 10), 0),
                     lambda: box_tube(20, 20, 10, 50), lambda: box_tube(20, 20, 2, 50, corner=10),
                     lambda: holes_along(tube, "front", 5, 20, 10), lambda: holes_along(tube, "top", 5, 20, 1),
                     lambda: holes_along(tube, "top", 5, 20, 10, rows=2),
                     lambda: miter(tube, "end", 90), lambda: miter(tube, "middle", 30),
                     lambda: cope(round_tube(30, 2, 100), "end", 40, angle=0),
                     lambda: gusset([(0, 0)], [4, 5])):
            with self.assertRaises(ValueError):
                call()

    def test_plate_goes_up(self):
        clockwise = make_face(Polyline((0, 0), (0, 10), (10, 10), (10, 0), close=True))
        self.assertAlmostEqual(plate(clockwise, 3).bounding_box().max.Z, 3)


if __name__ == "__main__":
    unittest.main()
