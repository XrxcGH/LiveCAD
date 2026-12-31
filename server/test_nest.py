"""python server/test_nest.py"""
import itertools
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build123d as b
import ezdxf

from cad_flat import unfold, write_sheet
from cad_nest import nest
from test_flat import bracket


def polygon(*points, holes=()):
    wire = b.Wire.make_polygon([(x, y, 0) for x, y in points], close=True)
    return b.Face(wire, [hole.outer_wire() for hole in holes])


def rect(w, h, x=0, y=0):
    return polygon((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def disk(r, x=0, y=0):
    return b.Face(b.Wire(b.Edge.make_circle(r, b.Plane(origin=(x, y, 0)))))


def mix():
    """An L, a ring, a small plate, a triangle, a slotted plate with arcs, and a spline outline."""
    ring = b.Face(disk(100).outer_wire(), [disk(80).outer_wire()])
    slot = rect(60, 16, 30, 22) + disk(8, 30, 30) + disk(8, 90, 30)
    slotted = (rect(120, 60) - slot - disk(12, 0, 30)).faces()[0]
    curve = b.Edge.make_spline([b.Vector(*p) for p in ((0, 0), (40, -25), (90, 10), (130, -5), (150, 0))])
    spline = b.Face(b.Wire([curve, *(b.Edge.make_line(p, q) for p, q in (
        ((150, 0, 0), (150, 50, 0)), ((150, 50, 0), (0, 50, 0)), ((0, 50, 0), (0, 0, 0))))]))
    ell = polygon((0, 0), (200, 0), (200, 50), (50, 50), (50, 180), (0, 180))
    return [(ell, 3), (ring, 2), (rect(30, 25), 12), (polygon((0, 0), (170, 0), (0, 110)), 4), (slotted, 3),
            (spline, 3)]


def placed(pieces, sheet):
    return [(i, pieces[i][0].moved(b.Location((x, y, 0), (0, 0, angle)))) for i, angle, x, y in sheet["places"]]


class Promise(unittest.TestCase):
    def check(self, pieces, result, size, gap, edge):
        total = [0] * len(pieces)
        for sheet in result["sheets"]:
            faces = placed(pieces, sheet)
            for i, face in faces:
                total[i] += 1
                box = face.bounding_box()
                self.assertGreaterEqual(box.min.X, edge - 1e-6)
                self.assertGreaterEqual(box.min.Y, edge - 1e-6)
                self.assertLessEqual(box.max.X, size[0] - edge + 1e-6)
                self.assertLessEqual(box.max.Y, size[1] - edge + 1e-6)
            for (_, one), (_, other) in itertools.combinations(faces, 2):
                self.assertGreaterEqual(one.distance_to(other), gap - 1e-6)
            self.assertAlmostEqual(sheet["used"], sum(f.area for _, f in faces) / (size[0] * size[1]), 6)
        self.assertEqual(total, [0 if i in result["left"] else count for i, (_, count) in enumerate(pieces)])

    def test_mixed(self):
        pieces, size = mix(), (610, 450)
        result = nest(pieces, size, gap=4, edge=8)
        self.check(pieces, result, size, 4, 8)
        self.assertEqual(result["left"], [])
        print(f" used {[round(s['used'], 2) for s in result['sheets']]}", end="", file=sys.stderr)
        self.assertEqual(nest(pieces, size, gap=4, edge=8), result)

    def test_small_parts_go_into_a_cutout(self):
        pieces = [mix()[1], (rect(30, 25), 12)]
        pieces[0] = pieces[0][0], 1
        result = nest(pieces, (300, 220), gap=4, edge=8)
        self.check(pieces, result, (300, 220), 4, 8)
        faces = placed(pieces, result["sheets"][0])
        center = faces[0][1].bounding_box().center()
        self.assertGreater(sum((f.center() - center).length < 80 for i, f in faces if i == 1), 3)

    def test_no_time_left(self):
        pieces, size = mix(), (610, 450)
        self.check(pieces, nest(pieces, size, seconds=0), size, 5, 10)

    def test_coarse_cells_and_no_gap(self):
        pieces, size = mix(), (2500, 1250)
        self.check(pieces, nest(pieces, size, gap=0, edge=0), size, 0, 0)

    def test_too_large(self):
        pieces = [(rect(700, 20), 2), (rect(50, 50), 3), (rect(400, 400), 1)]
        result = nest(pieces, (500, 300))
        self.assertEqual(sorted(result["left"]), [0, 2])
        self.check(pieces, result, (500, 300), 5, 10)

    def test_fits_only_turned(self):
        pieces = [(rect(80, 450), 1)]
        result = nest(pieces, (500, 120))
        self.assertIn(result["sheets"][0]["places"][0][1], (90, 270))
        self.check(pieces, result, (500, 120), 5, 10)

    def test_only_just_fits_between_cells(self):
        pieces = [(rect(2479.5, 1229.5), 2)]
        result = nest(pieces, (2500, 1250))
        self.assertEqual((result["left"], len(result["sheets"])), ([], 2))
        self.check(pieces, result, (2500, 1250), 5, 10)

    def test_dense(self):
        pieces = [(rect(100, 100), 55)]
        result = nest(pieces, (1220, 610))  # 11 by 5 fill it
        self.assertEqual(len(result["sheets"]), 1)
        print(f" used {result['sheets'][0]['used']:.3f}", end="", file=sys.stderr)
        self.assertGreater(result["sheets"][0]["used"], 0.73)
        self.check(pieces, result, (1220, 610), 5, 10)

    def test_hundred(self):
        shapes = [face for face, _ in mix()] + [disk(35), rect(200, 40), rect(75, 60)]
        shapes.append(polygon((0, 0), (90, 0), (45, 70)))
        pieces = [(face, 10) for face in shapes]
        start = time.perf_counter()
        result = nest(pieces, (1220, 610))
        took = time.perf_counter() - start
        used = [round(s["used"], 2) for s in result["sheets"]]
        print(f" {took:.2f} s, used {used}", end="", file=sys.stderr)
        self.assertLess(took, 10)
        self.assertEqual(sum(len(s["places"]) for s in result["sheets"]), 100)


class Sheet(unittest.TestCase):
    def test_bends_and_marks_turn_with_the_part(self):
        face, bends = unfold(bracket())
        marks = [("blind hole", (10, 8), 4, 1, "top")]
        face.marks = [("countersink", (30, 20), 6, 1, "bottom")]
        size = face.bounding_box().size
        parts = [(face, bends, marks, "arm", angle, 100 + 150 * n, 100) for n, angle in enumerate((0, 90, 180, 270))]
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sheet.dxf")
            write_sheet(path, (700, 250), parts)
            msp = ezdxf.readfile(path).modelspace()
        self.assertEqual(len(msp.query('LWPOLYLINE[layer=="SHEET"]')), 1)
        lines, circles = msp.query('LINE[layer=="BEND"]'), msp.query('CIRCLE[layer=="MARK"]')
        texts = msp.query('TEXT[text=="arm"]')
        self.assertEqual((len(lines), len(circles), len(texts)), (4, 8, 4))
        middle = bends[0][0].center()
        for n, (*_, angle, x, y) in enumerate(parts):
            def at(u, v):
                p = b.Location((x, y, 0), (0, 0, angle)) * b.Location((u, v, 0))
                return p.position.X, p.position.Y

            ends = (lines[n].dxf.start + lines[n].dxf.end) / 2
            for got, want in ((ends, at(middle.X, middle.Y)), (circles[2 * n].dxf.center, at(10, 8)),
                              (circles[2 * n + 1].dxf.center, at(30, 20))):
                self.assertAlmostEqual(got.x, want[0], 5)
                self.assertAlmostEqual(got.y, want[1], 5)
            width, height = (size.X, size.Y) if angle % 180 == 0 else (size.Y, size.X)
            where = texts[n].get_placement()[1]
            cx, cy = at(size.X / 2, size.Y / 2)
            self.assertLess(abs(where.x - cx) + abs(where.y - cy), 1e-5)
            self.assertLessEqual(texts[n].dxf.height, min(3, height, width))


if __name__ == "__main__":
    unittest.main(verbosity=2)
