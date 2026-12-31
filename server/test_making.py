"""Makeability rules on parts with one known fault each. Run: python server/test_making.py"""
import time
import unittest

import build123d as b

from cad_making import check

LOW = (b.Align.CENTER, b.Align.CENTER, b.Align.MIN)


def box(x, y, z, dx, dy, dz):
    return b.Pos(x, y, z) * b.Box(dx, dy, dz, align=b.Align.MIN)


def rod(x, y, z, r, h):
    return b.Pos(x, y, z) * b.Cylinder(r, h, align=LOW)


def plate(t=3, length=100, width=80):
    return box(0, 0, 0, length, width, t)


def prism(sketch, h, z=0):
    return b.Pos(0, 0, z) * b.extrude(sketch, h)


def triangle(x, y, round_=0):
    sketch = b.make_face(b.Polyline((0, 0), (20, 0), (10, 17), close=True))
    if round_:
        sketch = b.fillet(sketch.vertices(), round_)
    return b.Pos(x, y, -1) * sketch


def pocketed(round_):
    part = plate()
    for x, y in ((10, 10), (40, 10), (10, 40)):
        part -= b.extrude(triangle(x, y, round_), 5)
    return part


def bent(flange=20, width=40, start=0, span=40, r=2.0, t=2.0, relief=None, hole=None):
    """An L: a base to x = 40, a quarter bend and a standing flange of the given flat length."""
    axis = b.Pos(40, start, t + r) * b.Rot(-90, 0, 0)
    ring = axis * b.Cylinder(r + t, span, align=LOW) - axis * b.Cylinder(r, span, align=LOW)
    part = box(0, 0, 0, 40, width, t) + (ring & box(40, start, 0, r + t, span, r + t))
    part += box(40 + r, start, t + r, t, span, flange)
    if relief:
        deep, wide = relief
        part -= box(40 - deep, start - wide, -1, deep + 0.001, wide, t + 2)
        part -= box(40 - deep, start + span, -1, deep + 0.001, wide, t + 2)
    if hole is not None:
        part -= rod(40 - hole - 2, width / 2, -1, 2, t + 2)
    return part.clean()


def square_tube(length=200, wall=2.0):
    return box(0, 0, 0, length, 25, 25) - box(-1, wall, wall, length + 2, 25 - 2 * wall, 25 - 2 * wall)


def shaft():
    return (rod(0, 0, 0, 10, 30) + rod(0, 0, 30, 6, 30)).clean()


def pocket(r, depth, size=(20, 10)):
    sketch = b.Rectangle(*size)
    if r:
        sketch = b.fillet(sketch.vertices(), r)
    return box(-25, -20, 0, 50, 40, depth + 4) - prism(sketch, depth + 1, 4)


class Making(unittest.TestCase):
    def assert_rules(self, part, process, rules, *measured, **limits):
        """The same answer as built and turned by odd angles."""
        for shape in (part, b.Location((13, -7, 29), (23, 41, 67)) * part):
            found = check(shape.wrapped, process, limits or None)
            self.assertEqual([f["rule"] for f in found], rules, found)
            text = " ".join(f["text"] for f in found)
            for number in measured:
                self.assertIn(number, text)
            self.assertNotIn("—", text)
        return found

    def test_names(self):
        with self.assertRaisesRegex(ValueError, "Known processes: laser"):
            check(plate().wrapped, "cast")
        with self.assertRaisesRegex(ValueError, "Known limits: .*tool"):
            check(plate().wrapped, "router", {"bit": 2})
        self.assertEqual(check(plate().wrapped, "bought"), [])

    def test_flat(self):
        rounded = pocketed(2.5)
        for process in ("router", "laser", "waterjet"):
            self.assert_rules(rounded, process, [])
        self.assert_rules(pocketed(0), "laser", [])
        found = self.assert_rules(pocketed(0), "router", ["inside-corner"], "9 places", "4 mm tool")
        self.assertEqual(len(found[0]["faces"]), 9)
        self.assert_rules(pocketed(1), "router", ["inside-corner"], "radius is 1 mm")
        bored = plate(6) - rod(50, 40, -1, 3, 8) - rod(50, 40, 3, 6, 4)
        self.assert_rules(bored, "router", [])
        self.assert_rules(bored, "laser", ["second-operation"])
        self.assert_rules(plate() - rod(50, 40, -1, 1, 5), "laser", ["hole-size"], "2 mm wide", "3 mm")
        self.assert_rules(plate() - box(40, 40, -1, 20, 2, 5), "laser", ["hole-size"], "2 mm wide")
        self.assert_rules(plate() - rod(50, 5, -1, 4, 5), "laser", ["web"], "1 mm of material", "3 mm")
        self.assert_rules(plate(8), "laser", ["thickness"], "8 mm thick")
        self.assert_rules(plate(3, 1300, 100), "laser", ["sheet-size"], "1300 x 100")
        self.assert_rules(plate(3, 1210, 600), "laser", [])
        chamfered = b.chamfer(plate().edges().filter_by(b.Axis.X).group_by(b.Axis.Z)[-1], 1)
        self.assert_rules(chamfered, "router", ["not-flat"], "2 places")

    def test_bend(self):
        self.assert_rules(bent(), "bend", [])
        self.assert_rules(bent(width=60, start=20, span=20, relief=(4.0, 1.5)), "bend", [])
        self.assert_rules(bent(width=60, start=20, span=20), "bend", ["relief"], "no relief", "4 mm deep", "2 places")
        self.assert_rules(bent(width=60, start=20, span=20, relief=(2.0, 1.5)), "bend", ["relief"], "2 mm deep")
        self.assert_rules(bent(width=60, start=20, span=20, relief=(5.0, 0.5)), "bend", ["relief"], "0.5 mm wide")
        sharp = (box(0, 0, 0, 40, 40, 2) + box(38, 0, 0, 2, 40, 30)).clean()
        self.assert_rules(sharp, "bend", ["sharp-fold"], "2 mm or more")
        self.assert_rules(bent(r=1.0), "bend", ["bend-radius"], "radius of 1 mm")
        self.assert_rules(bent(flange=2), "bend", ["flange"], "6 mm long", "8 mm")
        self.assert_rules(bent(hole=3), "bend", ["hole-near-bend"], "3 mm from", "6 mm")
        self.assert_rules(bent(hole=8), "bend", [])
        self.assert_rules((bent() + box(0, 0, 0, 20, 40, 3)).clean(), "bend", ["thickness"], "3 mm")
        self.assert_rules(bent(), "bend", ["sheet-size"], "40 x", sheet=[50, 30])

    def test_tube(self):
        self.assert_rules(square_tube(), "tube", [])
        hole = square_tube() - rod(100, 12.5, -1, 3, 30)
        self.assert_rules(hole, "tube", [])
        self.assert_rules(square_tube() - rod(4, 12.5, 20, 3, 10), "tube", ["hole-near-end"], "1 mm from", "2 mm")
        mitered = square_tube() - b.Pos(200, 0, 12.5) * b.Rot(0, 30, 0) * b.Box(20, 80, 60)
        self.assert_rules(mitered, "tube", [])
        slant = square_tube() - b.Pos(100, 12.5, 24) * b.Rot(30, 0, 0) * b.Cylinder(3, 10)
        self.assert_rules(slant, "tube", ["cut-angle"])
        self.assert_rules(square_tube() - box(80, 8, 20, 30, 9, 10), "tube", ["inside-corner"], "4 places")
        self.assert_rules(square_tube(wall=0.8), "tube", ["wall"], "0.8 mm")
        self.assert_rules(square_tube(1500), "tube", ["length"], "1500 mm")
        taper = square_tube(wall=4) - b.Pos(100, 12.5, 27) * b.Rot(0, 1, 0) * b.Box(220, 40, 4)
        self.assert_rules(taper.clean(), "tube", ["section"])
        coped = square_tube() - b.Pos(210, 12.5, 12.5) * b.Rot(90, 0, 0) * b.Cylinder(20, 40)
        self.assertIn("ends", [f["rule"] for f in check(coped.wrapped, "tube")])
        round_ = rod(0, 0, 0, 15, 200) - rod(0, 0, -1, 13, 202)
        self.assert_rules(round_ - b.Pos(0, 0, 100) * b.Rot(0, 90, 0) * b.Cylinder(3, 40), "tube", [])

    def test_mill(self):
        good = pocket(3, 10)
        good = b.chamfer(good.edges().filter_by(b.Axis.X).group_by(b.Axis.Z)[0], 1)
        for process in ("mill", "mill5"):
            self.assert_rules(good, process, [])
            self.assert_rules(b.fillet(box(0, 0, 0, 30, 20, 10).edges(), 2), process, [])
        self.assert_rules(pocket(0, 10), "mill", ["inside-corner"], "4 places")
        self.assert_rules(pocket(1, 8), "mill", ["inside-corner"], "radius is 1 mm")
        self.assert_rules(pocket(2, 30), "mill", ["deep-pocket"], "30 mm deep", "20 mm")
        def rounded(x, y, z, dx, dy, dz):
            sketch = b.fillet(b.Rectangle(dx, dy).vertices(), 2)
            return b.Pos(x + dx / 2, y + dy / 2, z) * b.extrude(sketch, dz)

        slot = box(0, 0, 0, 60, 40, 30) - rounded(10, 16, 18, 40, 8, 13) - rounded(10, 10, 10, 40, 20, 8)
        for process in ("mill", "mill5"):
            self.assert_rules(slot, process, ["reach"])
        thin = box(0, 0, 0, 30, 20, 10) - rounded(0.5, 2, 2, 20, 16, 9)
        self.assert_rules(thin, "mill", ["thin-wall"], "0.5 mm")
        self.assert_rules(box(0, 0, 0, 20, 20, 40) - rod(10, 10, 5, 1.5, 36), "mill", ["deep-hole"], "35 mm deep")
        sides = box(-10, -10, -10, 20, 20, 20)
        for turn in ((0, 0, 0), (180, 0, 0), (90, 0, 0), (-90, 0, 0), (0, 90, 0), (0, -90, 0)):
            sides -= b.Rot(*turn) * rod(0, 0, 5, 2, 6)
        self.assert_rules(sides, "mill", ["setups"], "6 setups")

    def test_turn(self):
        self.assert_rules(shaft(), "turn", [])
        self.assert_rules(b.chamfer(shaft().edges(), 0.5), "turn", [])
        self.assert_rules(shaft() - box(4, -10, 40, 10, 20, 21), "turn", ["needs-milling"])
        self.assert_rules(rod(0, 0, 0, 5, 100), "turn", ["slender"], "10 times")

    def test_print(self):
        bridge = box(0, 0, 0, 40, 10, 10) - box(16, -1, -1, 7, 12, 8)
        self.assert_rules(bridge, "print", [])
        self.assert_rules(b.fillet(box(0, 0, 0, 30, 20, 10).edges(), 2), "print", [])
        # arms on both ends of a post: no side is free of overhang
        table = box(-5, -5, 0, 10, 10, 30) + box(-20, -20, 30, 40, 40, 4)
        table += box(-20, -20, -4, 40, 40, 4)
        self.assert_rules(table.clean(), "print", ["overhang"], "flat span")
        fin = box(0, 0, 0, 30, 30, 3) + box(10, 0, 3, 0.5, 30, 10)
        self.assert_rules(fin.clean(), "print", ["thin-wall"], "0.5 mm")
        self.assert_rules(plate(5, 30, 30) - rod(15, 15, -1, 0.5, 7), "print", ["hole-size"], "1 mm across")
        self.assert_rules(plate(5, 300, 30), "print", ["bed-size"], "300 x 30 x 5")

    def test_speed(self):
        pockets = plate(3, 300, 200)
        cutter = b.extrude(b.fillet(b.Rectangle(20, 20).vertices(), 3), 5, both=True)
        pockets -= [b.Pos(20 + 28 * i, 20 + 30 * j, 0) * cutter for i in range(10) for j in range(6)]
        housing = box(0, 0, 0, 200, 160, 20)
        inner = b.extrude(b.fillet(b.Rectangle(20, 20).vertices(), 3), 11)
        housing -= [b.Pos(20 + 27 * i, 20 + 30 * j, 10) * inner for i in range(7) for j in range(5)]
        for part, process, most in ((pockets, "router", 3), (housing, "mill", 12)):
            start = time.perf_counter()
            found = check(part.wrapped, process)
            took = time.perf_counter() - start
            print(f"{process}: {len(part.faces())} faces in {took:.2f} s")
            self.assertEqual(found, [])
            self.assertLess(took, most)  # only a guard against a big slowdown: the machine is shared


if __name__ == "__main__":
    unittest.main()
