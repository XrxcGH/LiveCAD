"""python server/test_flat.py"""
import math
import os
import re
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build123d as b
import ezdxf

from cad_flat import cut_list, flat_of, second_operations, unfold, write_dxf

T, R, K = 2, 2, 0.44
ALLOWANCE = math.pi / 2 * (R + K * T)  # 4.523893


def box(x0, x1, y0, y1, z0, z1):
    return b.Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * b.Box(x1 - x0, y1 - y0, z1 - z0)


def hole(x, y, d, z0=-100, z1=100):
    return b.Pos(x, y, (z0 + z1) / 2) * b.Cylinder(d / 2, z1 - z0)


def bend(x, z, qx, qz, y0=0, y1=30):
    """A quarter of a bend about the line along Y through (x, z), in the quadrant toward (qx, qz)."""
    ring = hole(0, 0, 2 * (R + T), 0, y1 - y0) - hole(0, 0, 2 * R, 0, y1 - y0)
    quarter = ring & box(*sorted((0, 10 * qx)), *sorted((0, 10 * qz)), -1, 100)
    # built along Z, then laid along Y: local (u, v, w) becomes (u, w, v)
    return b.Pos(x, y0, z) * b.mirror(quarter, b.Plane(origin=(0, 0, 0), z_dir=(0, 1, -1)))


def turned(shape):
    return b.Pos(17, -40, 9) * (b.Rot(23, 41, 67) * shape)


def bracket():
    """An L: 40 mm flat with a hole, a 90 degree bend, then a 25 mm flange."""
    base = box(0, 40, 0, 30, 0, T) - hole(10, 8, 5)
    return base + bend(40, T + R, 1, -1) + box(40 + R, 40 + R + T, 0, 30, T + R, T + R + 25)


def hat():
    """Flange 15, wall 20, top 40, wall 20, flange 15: four bends."""
    w1 = 15 + R  # inner x of the first wall's outer face
    parts = [box(0, 15, 0, 30, 0, T), bend(15, T + R, 1, -1), box(w1, w1 + T, 0, 30, T + R, T + R + 20)]
    top_z = T + R + 20
    x = w1 + T + R
    parts += [bend(x, top_z, -1, 1), box(x, x + 40, 0, 30, top_z + R, top_z + R + T), bend(x + 40, top_z, 1, 1)]
    w2 = x + 40 + R
    parts += [box(w2, w2 + T, 0, 30, T + R, top_z), bend(w2 + T + R, T + R, -1, -1),
              box(w2 + T + R, w2 + T + R + 15, 0, 30, 0, T)]
    return parts[0].fuse(*parts[1:]).clean()


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def dxf(self, *args, **kwargs):
        path = os.path.join(self.folder.name, "part.dxf")
        write_dxf(path, *args, **kwargs)
        with open(path, encoding="utf-8") as f:
            return ezdxf.readfile(path), f.read()


class Plates(Files):
    def plate(self):
        corners = [e for e in box(0, 120, 0, 80, 0, 6).edges().filter_by(b.Axis.Z)]
        plate = b.fillet(corners, 8)
        for x, y, d in ((15, 15, 4), (105, 15, 4), (15, 65, 6), (105, 65, 6), (60, 60, 10)):
            plate -= hole(x, y, d)
        slot = box(40, 70, 25, 35, -1, 7) + hole(40, 30, 10) + hole(70, 30, 10)
        return plate - slot

    def test_flat_and_dxf(self):
        shape = turned(self.plate())
        area = 120 * 80 - (4 - math.pi) * 64 - math.pi * (4 + 4 + 9 + 9 + 25) - (30 * 10 + math.pi * 25)
        face = flat_of(shape)
        self.assertAlmostEqual(face.area, area, 4)
        self.assertAlmostEqual(face.area, shape.volume / 6, 4)
        size, low = face.bounding_box().size, face.bounding_box().min
        for got, want in zip((size.X, size.Y, size.Z, low.X, low.Y, low.Z), (120, 80, 0, 0, 0, 0)):
            self.assertAlmostEqual(got, want, 4)
        doc, text = self.dxf(face, text="plate")
        self.assertEqual(doc.dxfversion, "AC1024")
        self.assertEqual(doc.units, ezdxf.units.MM)
        self.assertTrue({"CUT", "BEND", "MARK"} <= {layer.dxf.name for layer in doc.layers})
        msp = doc.modelspace()
        self.assertEqual(sorted(round(c.dxf.radius, 4) for c in msp.query("CIRCLE")), [2, 2, 3, 3, 5])
        outlines = msp.query("LWPOLYLINE")
        self.assertEqual(len(outlines), 2)  # outline and slot
        self.assertTrue(all(o.closed and o.dxf.layer == "CUT" for o in outlines))
        for bulge in (p[2] for o in outlines for p in o.get_points("xyb") if p[2]):
            self.assertIn(round(abs(bulge), 5), (round(math.tan(math.pi / 8), 5), 1.0))  # quarter and half turns
        from ezdxf import bbox
        extents = bbox.extents(msp.query("LWPOLYLINE CIRCLE"))
        for got, want in zip((*extents.extmin, *extents.extmax), (0, 0, 0, 120, 80, 0)):
            self.assertAlmostEqual(got, want, 4)
        again = self.dxf(flat_of(shape), text="plate")[1]
        self.assertEqual(text, again)

    def test_spline_outline(self):
        curve = b.Spline((60, 10), (40, 25), (0, 20))
        arc = b.ThreePointArc((50, 0), (60 - 10 * math.cos(math.pi / 4), 10 * math.sin(math.pi / 4)), (60, 10))
        outline = b.Wire([b.Line((0, 20), (0, 0)), b.Line((0, 0), (50, 0)), arc, curve])
        face = flat_of(b.extrude(b.Face(outline), 4))
        msp = self.dxf(face)[0].modelspace()
        self.assertEqual((len(msp.query("LINE")), len(msp.query("ARC")), len(msp.query("SPLINE"))), (2, 1, 1))
        [found] = msp.query("ARC")
        self.assertAlmostEqual(found.dxf.radius, 10, 4)
        self.assertAlmostEqual((found.dxf.end_angle - found.dxf.start_angle) % 360, 90, 4)

    def test_second_operations(self):
        plate = box(0, 100, 0, 50, 0, 10)
        plate -= hole(20, 25, 5)
        plate -= hole(20, 25, 9, 6, 11)  # counterbore, 4 deep from the top
        plate -= hole(70, 25, 4, 3, 11)  # blind, 7 deep from the top
        plate -= hole(50, 25, 3)
        plate -= b.Pos(50, 25, 1) * b.Cone(3.5, 1.5, 2)  # countersink on the bottom
        shape = turned(plate)
        ops = {o[0]: o for o in second_operations(shape)}
        self.assertEqual(set(ops), {"counterbore", "blind hole", "countersink"})
        for kind, diameter, depth, side in (("counterbore", 9, 4, "top"), ("blind hole", 4, 7, "top"),
                                            ("countersink", 7, 2, "bottom")):
            self.assertAlmostEqual(ops[kind][2], diameter, 4)
            self.assertAlmostEqual(ops[kind][3], depth, 4)
            self.assertEqual(ops[kind][4], side)
        # distances between centers hold whichever way the plate was laid down
        gap = math.dist(ops["counterbore"][1], ops["blind hole"][1])
        self.assertAlmostEqual(gap, 50, 4)
        face = flat_of(shape)
        self.assertAlmostEqual(face.area, 5000 - math.pi * (2.5**2 + 1.5**2), 4)
        msp = self.dxf(face, marks=second_operations(shape))[0].modelspace()
        self.assertEqual(sorted(c.dxf.radius for c in msp.query('CIRCLE[layer=="CUT"]')), [1.5, 2.5])
        self.assertEqual(len(msp.query('CIRCLE[layer=="MARK"]')), 3)

    def test_a_bore_in_three_steps(self):
        plate = box(0, 60, 0, 60, 0, 12)
        plate -= hole(30, 30, 10, -1, 13)
        plate -= hole(30, 30, 30, 8, 13)  # 4 from the top
        plate -= hole(30, 30, 20, 5, 13)  # 7 from the top
        plate -= hole(30, 30, 16, -1, 2)  # 2 from the bottom
        ops = sorted((o[4], round(o[2], 3), round(o[3], 3)) for o in second_operations(plate))
        self.assertEqual(ops, [("bottom", 16, 2), ("top", 20, 7), ("top", 30, 4)])
        groove = box(0, 60, 0, 60, 0, 12) - hole(30, 30, 10, -1, 13) - hole(30, 30, 20, 9, 13) - hole(30, 30, 24, 6, 9)
        with self.assertRaisesRegex(ValueError, "pocket"):
            flat_of(groove)

    def test_a_cone_that_widens_inward_is_no_countersink(self):
        plate = box(0, 60, 0, 60, 0, 12) - hole(30, 30, 10, -1, 13) - hole(30, 30, 30, 8, 13)
        plate -= b.Pos(30, 30, 6.5) * b.Cone(12, 5, 3)  # under the counterbore, 24 wide at Z 5 and 10 at Z 8
        with self.assertRaisesRegex(ValueError, "pocket"):
            flat_of(plate)

    def test_refusals(self):
        for shape, words in ((box(0, 50, 0, 40, 0, 10) - box(10, 20, 10, 20, 5, 11), "pocket"),
                             (box(0, 50, 0, 40, 0, 5) + box(10, 20, 10, 20, 5, 9), "flat profile"),
                             (b.Sphere(10), "no flat face"),
                             (b.Cone(20, 5, 15), "flat profile")):
            for call in (flat_of, unfold):
                with self.assertRaisesRegex(ValueError, words):
                    call(shape)
        with self.assertRaises(ValueError):  # a bracket is a prism from its side, but it is not a plate
            flat_of(bracket())
        with self.assertRaisesRegex(ValueError, "one solid"):
            flat_of(b.Compound([box(0, 1, 0, 1, 0, 1), box(5, 6, 0, 1, 0, 1)]))


class EdgeBreaks(unittest.TestCase):
    def test_a_chamfer_on_the_outline_is_named_with_its_face(self):
        plate = box(0, 40, 0, 30, 0, 6)
        plate = plate.chamfer(0.5, None, plate.faces().sort_by(b.Axis.Z)[-1].edges())
        with self.assertRaisesRegex(ValueError, r"face #face\d+ is slanted, a 0.5 mm high chamfer"):
            flat_of(plate)


    def test_a_chamfer_on_a_round_edge_too(self):
        disc = b.Solid.make_cylinder(20, 6)
        disc = disc.chamfer(0.5, None, [disc.edges().sort_by(b.Axis.Z)[-1]])
        with self.assertRaisesRegex(ValueError, r"face #face\d+ is slanted, a 0.5 mm high chamfer"):
            flat_of(disc)


class Bent(Files):
    def test_bracket(self):
        face, bends = unfold(turned(bracket()))
        length = 40 + ALLOWANCE + 25
        size = face.bounding_box().size
        self.assertAlmostEqual(size.X, length, 4)
        self.assertAlmostEqual(size.Y, 30, 4)
        self.assertAlmostEqual(face.area, length * 30 - math.pi * 2.5**2, 3)
        [(line, angle, way)] = bends
        self.assertAlmostEqual(angle, 90, 4)
        self.assertEqual(way, "up")
        # the flat may be laid either end first
        x = line.center().X
        flipped = abs(x - (40 + ALLOWANCE / 2)) > 1e-3
        self.assertAlmostEqual(x, length - (40 + ALLOWANCE / 2) if flipped else 40 + ALLOWANCE / 2, 4)
        [wire] = face.inner_wires()
        center = wire.edges()[0].arc_center
        self.assertAlmostEqual(center.X, length - 10 if flipped else 10, 4)
        # seen from the top, turning the flat end for end also turns it across
        self.assertAlmostEqual(center.Y, 22 if flipped else 8, 4)
        doc, text = self.dxf(face, bends=bends)
        again, same = unfold(turned(bracket()))
        self.assertEqual(text, self.dxf(again, bends=same)[1])
        msp = doc.modelspace()
        [dashed] = msp.query('LINE[layer=="BEND"]')
        self.assertEqual(msp.query("TEXT")[0].dxf.text, "UP 90")
        self.assertAlmostEqual(dashed.dxf.start.x, x, 4)

    def test_hat(self):
        face, bends = unfold(turned(hat()))
        length = 15 + 20 + 40 + 20 + 15 + 4 * ALLOWANCE
        size = face.bounding_box().size
        self.assertAlmostEqual(size.X, length, 3)
        self.assertAlmostEqual(size.Y, 30, 3)
        self.assertAlmostEqual(face.area, length * 30, 2)
        middles = [15, 15 + 20 + ALLOWANCE, 15 + 20 + 40 + 2 * ALLOWANCE, 15 + 20 + 40 + 20 + 3 * ALLOWANCE]
        for (line, angle, _), at in zip(bends, middles):
            self.assertAlmostEqual(line.center().X, at + ALLOWANCE / 2, 3)
            self.assertAlmostEqual(angle, 90, 4)
        ways = [way for *_, way in bends]
        self.assertEqual(ways[0], ways[3])
        self.assertEqual(ways[1], ways[2])
        self.assertNotEqual(ways[0], ways[1])

    def test_tray_corner(self):
        """Two flanges from two edges of a base, with a square relief at their corner."""
        base = box(0, 40, 0, 30, 0, T)
        right = bend(40, T + R, 1, -1, 3, 30) + box(40 + R, 40 + R + T, 3, 30, T + R, T + R + 20)
        # the same bend turned to run along X, on the base's front edge
        front = b.Rot(0, 0, -90) * (bend(0, T + R, 1, -1, 3, 40) + box(R, R + T, 3, 40, T + R, T + R + 10))
        shape = base.fuse(right, front).clean()
        self.assertEqual(len(shape.solids()), 1)
        face, bends = unfold(turned(shape))
        self.assertEqual([way for *_, way in bends], ["up", "up"])
        area = 40 * 30 + 27 * (ALLOWANCE + 20) + 37 * (ALLOWANCE + 10)
        self.assertAlmostEqual(face.area, area, 3)
        size = face.bounding_box().size
        self.assertAlmostEqual(size.X, 40 + ALLOWANCE + 20, 3)
        self.assertAlmostEqual(size.Y, 30 + ALLOWANCE + 10, 3)

    def test_closed_loop(self):
        outer = b.fillet(box(0, 40, 0, 40, 0, 100).edges().filter_by(b.Axis.Z), R + T)
        inner = b.fillet(box(T, 40 - T, T, 40 - T, -1, 101).edges().filter_by(b.Axis.Z), R)
        with self.assertRaisesRegex(ValueError, "closed loop"):
            unfold(outer - inner)


class Radii(unittest.TestCase):
    def test_each_bend_carries_its_radius(self):
        base = box(0, 80, 0, 40, 0, 30) - box(2, 78, -1, 41, 2, 31)
        for x, z, r in ((2, 2, 2), (78, 2, 6), (0, 0, 4), (80, 0, 8)):
            base = b.fillet([e for e in base.edges().filter_by(b.Axis.Y)
                             if abs(e.center().X - x) < 0.1 and abs(e.center().Z - z) < 0.1], r)
        face, bends = unfold(base.solids()[0])
        self.assertEqual([len(found) for found in bends], [3, 3])
        self.assertEqual(sorted(round(r, 3) for r in face.bend_radii), [2, 6])


    def test_mostly_down_is_seen_from_the_other_side(self):
        _, bends = unfold(b.mirror(bracket(), b.Plane.XY))
        self.assertEqual({way for *_, way in bends}, {"up"})


    def test_blind_hole_in_the_base(self):
        for z0, z1, side in ((1, 5, "top"), (-1, 1, "bottom")):
            shape = bracket() - hole(10, 15, 5, z0, z1)
            face, bends = unfold(shape)
            self.assertEqual([(m[0], m[2], m[3]) for m in face.marks], [("blind hole", 5, 1)])
            path = os.path.join(tempfile.gettempdir(), "blind-flat.dxf")
            write_dxf(path, face, bends)
            drawn = ezdxf.readfile(path).modelspace()
            self.assertTrue([e for e in drawn if e.dxftype() == "CIRCLE" and e.dxf.layer not in ("CUT", "BEND")])
            os.remove(path)


class BentCuts(Files):
    def test_countersink_on_bent_part(self):
        for z, side in ((T - 0.5, "top"), (0.5, "bottom")):
            cone = b.Cone(1.7, 3.4, 1) if side == "top" else b.Cone(3.4, 1.7, 1)
            shape = bracket() - hole(25, 15, 3.4) - b.Pos(25, 15, z) * cone
            face, bends = unfold(turned(shape))
            msp = self.dxf(face, bends=bends)[0].modelspace()
            self.assertIn(1.7, [round(c.dxf.radius, 3) for c in msp.query('CIRCLE[layer=="CUT"]')])
            self.assertNotIn(3.4, [round(c.dxf.radius, 3) for c in msp.query('CIRCLE[layer=="CUT"]')])
            self.assertEqual([round(c.dxf.radius, 3) for c in msp.query('CIRCLE[layer=="MARK"]')], [3.4])


class CutList(unittest.TestCase):
    def test_k_and_ends(self):
        [row] = cut_list([("ear", "brake", "5052", bracket(), 0.33)])
        self.assertEqual(row["flat"][0], round(40 + math.pi / 2 * (R + 0.33 * T) + 25, 1))
        tube = hole(0, 0, 30, 0, 200) - hole(0, 0, 26, -1, 201)
        coped = tube - b.Pos(0, 0, 200) * (b.Rot(90, 0, 0) * b.Cylinder(20, 80))
        square = box(0, 25, 0, 25, 0, 300) - box(2, 23, 2, 23, -1, 301)

        def mitered(low, high):
            cut = square
            for z, angle, z0, z1 in ((20, low, -100, 0), (280, high, 0, 100)):
                cut -= b.Pos(12.5, 12.5, z) * (b.Rot(0, angle, 0) * box(-100, 100, -100, 100, z0, z1))
            return cut

        parallel, mirrored = mitered(45, 45), mitered(-45, 45)
        rows = cut_list([("leg", "saw", "6061", coped), ("rail", "saw", "6061", parallel),
                         ("rail", "saw", "6061", mirrored)])
        self.assertCountEqual([list(r["ends"]) for r in rows], [[0, "coped"], [45, 45], [45, 45, "mirrored"]])

    def test_rows(self):
        tube = box(0, 400, 0, 50, 0, 25) - box(-1, 401, 3, 47, 3, 22)
        tube -= b.Pos(400, 25, 0) * (b.Rot(0, -45, 0) * box(0, 100, -50, 50, -100, 100))  # miter one end
        round_ = hole(0, 0, 20, 0, 100) - hole(0, 0, 16, 0, 100)
        plate = box(0, 100, 0, 60, 0, 4) - hole(10, 10, 5)
        rows = cut_list([("rail", "saw", "6061", turned(tube)) for _ in range(2)]
                        + [("rail", "saw", "6061", tube) for _ in range(2)]
                        + [("side", "router", "6061", plate), ("top", "router", "6061", turned(box(0, 80, 0, 50, 0, 3))),
                           ("ear", "brake", "5052", turned(bracket())), ("axle", "saw", "6061", round_),
                           ("knob", "print", "PETG", box(0, 10, 0, 20, 0, 30)),
                           ("tilted", "print", "PETG", turned(box(0, 10, 0, 20, 0, 60))),
                           ("disk", "print", "PETG", hole(0, 0, 20, 0, 5)),
                           ("stepped", "turn", "6061", hole(0, 0, 12, 0, 30) + hole(0, 0, 8, 30, 34) - hole(0, 0, 5, 0, 40))])
        found = {row["label"]: row for row in rows}
        self.assertEqual(found["rail"]["count"], 4)
        self.assertEqual((found["rail"]["section"], found["rail"]["wall"]), ([50, 25, 3], 3))
        self.assertEqual((found["rail"]["length"], found["rail"]["ends"]), (400, [0, 45]))
        self.assertEqual((found["axle"]["section"], found["axle"]["length"]), ([20, 2], 100))
        self.assertEqual((found["side"]["thickness"], found["side"]["flat"]), (4, [100, 60]))
        self.assertEqual((found["top"]["thickness"], found["top"]["flat"]), (3, [80, 50]))
        self.assertEqual((found["ear"]["thickness"], found["ear"]["bends"]), (2, 1))
        self.assertEqual(found["ear"]["flat"], [round(40 + ALLOWANCE + 25, 1), 30])
        self.assertEqual(found["knob"]["size"], [30, 20, 10])
        self.assertEqual(found["tilted"]["size"], [60, 20, 10])
        self.assertEqual(found["disk"]["size"], [20, 20, 5])
        self.assertEqual((found["stepped"]["section"], found["stepped"]["size"]), ([], [34, 12, 12]))
        keys = [(row["process"], row["material"], row["section"]) for row in rows]
        self.assertEqual(keys, sorted(keys))


class Speed(unittest.TestCase):
    def test_sixty_pockets(self):
        cutters = [b.Pos(15 + 20 * i, 15 + 20 * j, 0) * b.Box(12, 12, 20) for i in range(10) for j in range(6)]
        plate = box(0, 220, 0, 140, 0, 6) - b.Compound(cutters)
        start = time.perf_counter()
        face = flat_of(plate)
        took = time.perf_counter() - start
        print(f" 60 pockets: {took:.2f} s", end="", file=sys.stderr)
        self.assertEqual(len(face.inner_wires()), 60)
        self.assertLess(took, 0.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
