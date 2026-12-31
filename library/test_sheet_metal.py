"""Numbers worked out by hand against the sheet metal library."""
import unittest
from math import pi, radians, sin

from build123d import Circle, GeomType, Pos, Rectangle, Vector

from sheet_metal import Sheet

T, R = 2, 2
BA = pi / 2 * (R + 0.44 * T)  # one 90 degree bend
SECTOR = pi / 4 * ((R + T) ** 2 - R ** 2)  # cross section of a 90 degree bend
NOTCH = 2 * (4 - 1) + pi / 2  # width 2, depth 4, half round end of radius 1


def material(flat, x, y):
    return flat.distance_to(Vector(x, y, 0)) < 1e-6


class SheetMetal(unittest.TestCase):
    def box(self, part, low, high):
        found = part.bounding_box()
        for got, want in zip([*found.min, *found.max], [*low, *high]):
            self.assertAlmostEqual(got, want, 3)

    def sound(self, part):
        self.assertTrue(part.is_valid)
        self.assertEqual(len(part.solids()), 1)

    def test_bracket(self):
        sheet = Sheet(T, R)
        sheet.panel(Rectangle(80, 50)).flange("right", 30)
        part, flat = sheet.folded(), sheet.flat()
        self.sound(part)
        self.assertEqual(part.process, "bend")
        self.assertAlmostEqual(part.flat.area, flat.area, 6)
        self.assertAlmostEqual(part.volume, T * (80 * 50 + 30 * 50) + SECTOR * 50, 3)
        self.box(part, (-40, -25, 0), (40 + R + T, 25, T + R + 30))
        self.assertAlmostEqual(BA, 4.523893, 3)
        self.assertAlmostEqual(sheet.allowance(), 4.523893, 3)
        self.assertAlmostEqual(flat.area, 80 * 50 + 50 * BA + 50 * 30, 3)
        (line, angle, way), = part.bends
        self.assertEqual((angle, way), (90, "up"))
        self.assertAlmostEqual(line.center().X, 40 + BA / 2, 6)
        self.assertAlmostEqual(line.length, 50, 6)
        self.assertAlmostEqual(sheet.setback(), R + T, 6)
        self.assertAlmostEqual(sheet.setback(45), (R + T) * (2 ** 0.5 - 1), 6)
        self.assertAlmostEqual(sheet.setback(180), R + T, 6)

    def test_box_corner_reliefs(self):
        sheet = Sheet(T, R)
        base = sheet.panel(Rectangle(100, 60))
        for side in ("left", "right", "top", "bottom"):
            base.flange(side, 20)
        part, flat = sheet.folded(), sheet.flat()
        self.sound(part)
        # each corner: a quarter disc out of the base and of both flanges, and both bends stop 2 mm short
        area = 100 * 60 - 12 * pi * 2 ** 2 / 4 + 2 * (100 + 60) * 20
        bent = 2 * (100 + 60) - 8 * 2
        self.assertAlmostEqual(flat.area, area + bent * BA, 3)
        self.assertAlmostEqual(part.volume, T * area + SECTOR * bent, 3)
        for sx in (-1, 1):
            for sy in (-1, 1):
                self.assertFalse(material(flat, sx * 49, sy * 29))
                self.assertFalse(part.is_inside((sx * 49, sy * 29, 1)))
                self.assertTrue(material(flat, sx * 48, sy * 28))
                self.assertTrue(part.is_inside((sx * 48, sy * 28, 1)))

    def test_partial_flange_notches(self):
        sheet = Sheet(T, R)
        sheet.panel(Rectangle(80, 50)).flange("top", 20, start=10, end=15)
        part, flat = sheet.folded(), sheet.flat()
        self.sound(part)
        area = 80 * 50 - 2 * NOTCH + 55 * 20
        self.assertAlmostEqual(flat.area, area + 55 * BA, 3)
        self.assertAlmostEqual(part.volume, T * area + SECTOR * 55, 3)
        for x in (-31, 26):  # the span is -30 to 25
            self.assertFalse(material(flat, x, 21.05))
            self.assertFalse(part.is_inside((x, 21.05, 1)))
            self.assertTrue(material(flat, x, 20.95))
        self.assertTrue(material(flat, -32.05, 24))
        self.assertTrue(material(flat, 27.05, 24))
        full = Sheet(T, R)
        full.panel(Rectangle(80, 50)).flange("top", 20)
        self.assertAlmostEqual(full.flat().area, 80 * (50 + BA + 20), 3)

    def test_holes_stay_round(self):
        sheet = Sheet(T, R)
        base = sheet.panel(Rectangle(80, 50) - Pos(0, 10) * Circle(3))
        base.flange("top", outline=Pos(0, 15) * Rectangle(80, 30) - Pos(15, 8) * Circle(3))
        part, flat = sheet.folded(), sheet.flat()
        self.sound(part)
        self.assertAlmostEqual(flat.area, 80 * (50 + BA + 30) - 2 * pi * 9, 3)
        centers = sorted((e.arc_center.X, e.arc_center.Y) for e in flat.edges().filter_by(GeomType.CIRCLE))
        for got, want in zip(centers, [(0, 10), (15, 25 + BA + 8)], strict=True):
            self.assertAlmostEqual(got[0], want[0], 6)
            self.assertAlmostEqual(got[1], want[1], 6)
        rims = [e for e in part.edges().filter_by(GeomType.CIRCLE)
                if abs(e.radius - 3) < 1e-6 and e.arc_center.Z > 5]
        self.assertEqual(sorted(round(e.arc_center.Y, 6) for e in rims), [25 + R, 25 + R + T])
        for e in rims:
            self.assertAlmostEqual(e.arc_center.X, 15, 6)
            self.assertAlmostEqual(e.arc_center.Z, T + R + 8, 6)

    def test_z_section(self):
        sheet = Sheet(T, R)
        web = sheet.panel(Rectangle(40, 30)).flange("right", 20)
        web.flange("top", 15, up=False)
        part = sheet.folded()
        self.sound(part)
        self.box(part, (-20, -15, 0), (20 + 2 + 2 + 2 + 15, 15, 4 + 20 + 4))
        self.assertEqual([way for _, _, way in part.bends], ["up", "down"])
        self.assertAlmostEqual(sheet.flat().area, 30 * (40 + 20 + 15 + 2 * BA), 3)

    def test_45_degrees_and_hem(self):
        s = sin(radians(45))
        sheet = Sheet(T, R)
        sheet.panel(Rectangle(40, 30)).flange("right", 20, angle=45)
        part = sheet.folded()
        self.sound(part)
        # far end: the bottom face reaches furthest in x, the top face highest in z
        self.box(part, (-20, -15, 0), (20 + 24 * s, 15, 4 + 18 * s))
        hem = Sheet(T, R)
        hem.panel(Rectangle(40, 30)).flange("right", 10, angle=180)
        part = hem.folded()
        self.sound(part)
        self.box(part, (-20, -15, 0), (20 + R + T, 15, 2 * T + 2 * R))
        down = Sheet(T, R)
        down.panel(Rectangle(40, 30)).flange("left", 10, up=False)
        self.box(down.folded(), (-24, -15, -R - 10), (20, 15, T))

    def test_bend_radii(self):
        sheet = Sheet(T, 3)
        web = sheet.panel(Rectangle(40, 30)).flange("right", 20, angle=60)
        web.flange("top", 15, up=False)
        faces = sheet.folded().faces().filter_by(GeomType.CYLINDER)
        self.assertEqual(sorted(round(f.radius, 6) for f in faces), [3, 3, 5, 5])

    def test_sharp_bend_and_given_edge(self):
        sheet = Sheet(T, 0)
        base = sheet.panel(Rectangle(40, 30))
        base.flange(max(base.face.edges(), key=lambda e: e.center().X), 10)
        part = sheet.folded()
        self.sound(part)
        self.assertAlmostEqual(part.volume, T * 30 * 50 + pi / 4 * T ** 2 * 30, 3)

    def test_errors(self):
        sheet = Sheet(T, R)
        base = sheet.panel(Rectangle(40, 30))
        cases = [
            ('There is no edge "up"', lambda: base.flange("up", 10)),
            ("no straight top edge", lambda: Sheet(T, R).panel(Circle(10)).flange("top", 5)),
            ("only along a straight edge", lambda: base.flange(Circle(5).edges()[0], 10)),
            ("not part of this panel", lambda: base.flange(Rectangle(10, 10).edges()[0], 10)),
            ("shorter than the edge", lambda: base.flange("top", 10, start=30, end=15)),
            ("length above 0", lambda: base.flange("top", 0)),
            ("angle above 0", lambda: base.flange("top", 10, angle=0)),
            ("angle above 0", lambda: base.flange("top", 10, angle=181)),
            ("radius of 0 or more", lambda: Sheet(T, -1)),
        ]
        for message, call in cases:
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                call()
        self.assertEqual(len(sheet.panels), 1)  # a refused flange leaves nothing behind
        base.flange("top", 10)
        base.flange("top", 10)
        with self.assertRaisesRegex(ValueError, "overlaps itself"):
            sheet.flat()

    def test_tabs_fit_slots(self):
        sheet = Sheet(T, R)
        tabs = sorted(sheet.tabs(90, 3, tab=(10, 3)).faces(), key=lambda f: f.center().X)
        slots = sorted(sheet.slots(90, 3, tab=(10, T), clearance=0.1).faces(), key=lambda f: f.center().X)
        for x, tab, slot in zip((-30, 0, 30), tabs, slots, strict=True):
            self.box(tab, (x - 5, 0, 0), (x + 5, 3, 0))
            self.box(slot, (x - 5.1, -T / 2 - 0.1, 0), (x + 5.1, T / 2 + 0.1, 0))
        joined = Pos(0, 10) * Rectangle(90, 20) + Pos(0, 20) * sheet.tabs(90, 3, tab=(10, 3))
        self.assertEqual(len(joined.faces()), 1)
        self.assertAlmostEqual(joined.area, 90 * 20 + 3 * 10 * 3, 6)


if __name__ == "__main__":
    unittest.main()
