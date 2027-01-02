"""Drawings: python server/test_drawing.py, with the worker's packages. The PDF tests also need uv, and pypdf to
read the text back: uv run --no-project --with pypdf --with-requirements requirements.txt python server/test_drawing.py"""
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "library")]

import build123d as b
import numpy as np

import cad_drawing as d
import sheet_metal
import stock


def box(x0, x1, y0, y1, z0, z1):
    return b.Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * b.Box(x1 - x0, y1 - y0, z1 - z0)


def hole(x, y, diameter, z0=-100, z1=100):
    return b.Pos(x, y, (z0 + z1) / 2) * b.Cylinder(diameter / 2, z1 - z0)


def plate():
    s = box(0, 120, 0, 80, 0, 6)
    for x in (10, 110):
        for y in (10, 70):
            s -= hole(x, y, 5.5)
    s -= hole(60, 40, 22)
    for i in range(6):
        a = math.radians(60 * i)
        s -= hole(60 + 18 * math.cos(a), 40 + 18 * math.sin(a), 3.4)
    s -= b.extrude(b.Pos(95, 40, -1) * b.SlotCenterToCenter(14, 6, rotation=90), 10)
    return s.solids()[0]


def many_holes():
    s = box(0, 200, 0, 120, 0, 5)
    spots = [(12 + 37 * i % 179, 9 + 53 * i % 103) for i in range(30)]
    for i, (x, y) in enumerate(spots):
        s -= hole(x, y, [4.2, 5.5, 3][i % 3])
    return s.solids()[0]


def shaft():
    def step(x0, x1, diameter):
        return b.Pos((x0 + x1) / 2, 0, 0) * (b.Rot(0, 90, 0) * b.Cylinder(diameter / 2, x1 - x0))

    s = step(0, 20, 15) + step(20, 50, 22) + step(50, 58, 28) + step(58, 100, 20) + step(100, 103, 17) \
        + step(103, 115, 20)
    s = b.chamfer([e for e in s.edges() if e.geom_type == b.GeomType.CIRCLE and abs(e.radius - 7.5) < 0.01
                   and e.center().X < 1], 1)
    return (s - b.extrude(b.Pos(79, 0, 6.5) * b.SlotCenterToCenter(20, 6), 8)).solids()[0]


def bracket():
    sheet = sheet_metal.Sheet(2, 2)
    base = sheet.panel(sheet_metal.rect(0, 60, 0, 40) - sheet_metal.disc(3, 15, 20) - sheet_metal.disc(3, 45, 20))
    base.flange("right", 25)
    base.flange("left", 18)
    return sheet.folded()


def tube():
    s = b.Rot(0, 90, 0) * stock.box_tube(25, 25, 1.6, 200)
    for x in (15, 65, 115, 185):
        s -= hole(x, 0, 5)
    return s.solids()[0]


def block():
    pocket = box(20, 60, 15, 45, 17, 30)
    s = box(0, 80, 0, 60, 0, 25) - b.fillet(pocket.edges().filter_by(b.Axis.Z), 4)
    for x in (9, 71):
        for y in (9, 51):
            s = s - hole(x, y, 5.5) - hole(x, y, 9.5, 19.5, 40)
    s -= hole(40, 30, 8, 9, 40)
    s -= b.Pos(0, 30, 8) * (b.Rot(0, 90, 0) * b.Cylinder(3, 24))
    return s.solids()[0]


def printed():
    s = box(0, 50, 0, 30, 0, 4) + box(0, 6, 0, 30, 4, 28)
    s = b.fillet([e for e in s.edges().filter_by(b.Axis.Y) if abs(e.center().X - 6) < 0.1
                  and abs(e.center().Z - 4) < 0.1], 3)
    for y in (8, 22):
        s -= hole(38, y, 4.2)
    return (s - b.Pos(3, 15, 18) * (b.Rot(0, 90, 0) * b.Cylinder(4, 20))).solids()[0]


def gear(teeth=24):
    """A spur wheel with a keyed bore: flat flanks do, only the repetition matters."""
    points = []
    for i in range(teeth):
        for turn, radius in ((0, 27), (0.3, 30), (0.5, 30), (0.8, 27)):
            a = 2 * math.pi * (i + turn) / teeth
            points.append((radius * math.cos(a), radius * math.sin(a)))
    s = b.extrude(b.make_face(b.Polyline(*points, close=True)), 8)
    return (s - hole(0, 0, 10) - box(-1.5, 1.5, 0, 6.4, -1, 9)).solids()[0]


def pocket_plate():
    s = box(0, 260, 0, 200, 0, 6)
    for i in range(20):
        x, y = 30 + 50 * (i % 5), 35 + 45 * (i // 5)
        pocket = box(x - 15, x + 15, y - 12, y + 12, -1, 7)
        s -= b.fillet(pocket.edges().filter_by(b.Axis.Z), 3)
    for i in range(40):
        s -= hole(8 + 26 * (i % 10) + i // 10, 9 + 48 * (i // 10) + i % 3, [4.2, 5.5][i % 2])
    return s.solids()[0]


def part(shape, **more):
    return {"shape": shape, "label": "part", "number": None, "name": "Part", "quantity": 1, "process": "mill",
            "material": "Aluminum 6061", "mass": None, "drawing": None, **more}


def one(shape, **more):
    made = d.sheets([part(shape, **more)], {"date": "2026-01-01"})
    assert len(made) == 1
    return made[0]


def of(sheet, kind, **where):
    return [x for x in sheet["dims"] if x["kind"] == kind and all(x.get(k) == v for k, v in where.items())]


def values(sheet, kind, **where):
    return sorted(x["value"] for x in of(sheet, kind, **where))


def holes(sheet):
    """{diameter: how many are called out}"""
    found = {}
    for x in of(sheet, "hole"):
        found[x["value"]] = found.get(x["value"], 0) + x["count"]
    return found


def words(sheet):
    return [x["text"] for x in sheet["items"] if x["type"] == "text"]


class Check(unittest.TestCase):
    def assert_clean(self, sheet):
        """No text on a text, no thick or dimension line through a text, nothing outside the frame."""
        texts = [(x["text"], d.text_box(x)) for x in sheet["items"] if x["type"] == "text"]
        for i, (a, p) in enumerate(texts):
            for c, q in texts[i + 1:]:
                self.assertFalse(d.overlap(p, q, -0.05), f"{a!r} over {c!r}")
        for item in sheet["items"]:
            if item["layer"] in ("visible", "dimension") and item["type"] != "text":
                for segment in d.segments(item):
                    for text, box_ in texts:
                        inner = [box_[0] + 0.1, box_[1] + 0.1, box_[2] - 0.1, box_[3] - 0.1]
                        self.assertFalse(d.crosses(segment, inner), f"a {item['layer']} line through {text!r}")
            if item["layer"] != "frame" and not (item["type"] == "text" and len(item["text"]) <= 2):
                for x, y in d._points(item):
                    self.assertTrue(d.MARGIN <= x <= sheet["width"] - d.MARGIN
                                    and d.MARGIN <= y <= sheet["height"] - d.MARGIN, (item, x, y))
        for item in sheet["items"]:
            if item["type"] == "text":
                self.assertGreaterEqual(item["height"], 2.5)


class Parts(Check):
    def test_plate(self):
        sheet = one(plate(), process="router")
        self.assertEqual(holes(sheet), {5.5: 4, 22.0: 1, 3.4: 6})
        self.assertEqual(of(sheet, "hole", value=3.4)[0]["bolt_circle"], 36)
        self.assertEqual([(x["value"], x["length"]) for x in of(sheet, "slot")], [(6, 20)])
        self.assertEqual(values(sheet, "overall"), [6, 80, 120])
        self.assertEqual(values(sheet, "ordinate", axis="x"), [0, 10, 60, 95, 110])
        self.assertEqual(values(sheet, "ordinate", axis="y"), [0, 10, 33, 40, 70])
        self.assert_clean(sheet)

    def test_turned_away_from_the_axes(self):
        sheet = one(b.Pos(5, -9, 30) * (b.Rot(23, 41, 67) * plate()))
        self.assertEqual(holes(sheet), {5.5: 4, 22.0: 1, 3.4: 6})
        self.assertEqual(values(sheet, "overall"), [6, 80, 120])

    def test_shaft(self):
        sheet = one(shaft(), process="turn")
        self.assertEqual(values(sheet, "diameter"), [15, 17, 20, 22, 28])
        self.assertEqual(values(sheet, "ordinate", axis="x"), [0, 20, 50, 58, 69, 100, 103])
        self.assertEqual(values(sheet, "overall"), [115])
        self.assertEqual([(x["value"], x["length"]) for x in of(sheet, "slot")], [(6, 26)])
        self.assertEqual(values(sheet, "keyway_depth"), [16.5])
        self.assertEqual(values(sheet, "chamfer"), [1])
        self.assertIn("SECTION A-A", words(sheet))
        self.assert_clean(sheet)

    def test_bent(self):
        bent, flat = d.sheets([part(bracket(), process="bend")])
        self.assertEqual(values(bent, "overall"), [29, 40, 68])
        self.assertEqual(holes(bent), {})
        self.assertEqual(holes(flat), {6.0: 2})
        self.assertEqual([(x["value"], x["radius"], x["k"]) for x in of(flat, "bend")], [(90, 2, 0.44)] * 2)
        length = 60 + 25 + 18 + 2 * math.pi / 2 * (2 + 0.44 * 2)
        self.assertEqual(values(flat, "overall"), [40, round(length, 3)])
        self.assertIn("FLAT PATTERN", words(flat))
        self.assertEqual([s["fields"]["SHEET"] for s in (bent, flat)], ["1 of 2", "2 of 2"])
        self.assert_clean(bent)
        self.assert_clean(flat)

    def test_tube(self):
        sheet = one(tube(), process="tube")
        self.assertEqual(holes(sheet), {5.0: 4})
        self.assertIn("BOTH WALLS", of(sheet, "hole")[0]["text"])
        self.assertEqual(values(sheet, "overall"), [25, 25, 200])
        self.assertEqual(values(sheet, "wall"), [1.6])
        self.assertEqual(values(sheet, "radius"), [2.4])
        self.assertEqual(values(sheet, "ordinate", axis="x"), [0, 15, 65, 115, 185])
        self.assert_clean(sheet)

    def test_milled_block(self):
        sheet = one(block(), drawing={"threads": [{"diameter": 8, "text": "M10×1.5 - 6H"}]})
        self.assertEqual(holes(sheet), {5.5: 4, 8.0: 1, 6.0: 1})
        texts = {x["value"]: x["text"] for x in of(sheet, "hole")}
        self.assertIn("{cb} {d}9.5 {dp}5.5", texts[5.5])
        self.assertIn("{dp}8 / M10×1.5 - 6H", texts[8])
        self.assertIn("{dp}12", texts[6])
        self.assertEqual(values(sheet, "depth"), [8])
        self.assertEqual(values(sheet, "radius"), [4])
        self.assertEqual(values(sheet, "overall"), [25, 60, 80])
        self.assertNotIn("SECTION A-A", words(sheet))  # the right view calls out the side hole
        self.assert_clean(sheet)

    def test_printed(self):
        sheet = one(printed(), process="print")
        self.assertEqual(holes(sheet), {4.2: 2, 8.0: 1})
        self.assertEqual(values(sheet, "overall"), [28, 30, 50])
        self.assertEqual(values(sheet, "ordinate", view="right", axis="x"), [0, 4, 18])
        self.assertEqual(values(sheet, "radius"), [3])
        self.assert_clean(sheet)

    def test_boss(self):
        sheet = one((box(0, 60, 0, 60, 0, 5) + b.Pos(30, 30, 10) * b.Cylinder(10, 10)).solids()[0])
        self.assertEqual(values(sheet, "diameter"), [20])
        self.assertEqual(values(sheet, "overall"), [15, 60, 60])
        self.assert_clean(sheet)

    def test_round_tube_bore_is_its_wall(self):
        sheet = one(stock.round_tube(30, 2, 150).solids()[0], process="tube")
        self.assertEqual(holes(sheet), {})
        self.assertEqual(values(sheet, "wall"), [2])

    def test_mitered_tube(self):
        sheet = one(stock.miter(stock.box_tube(40, 20, 2, 300), "end", 30).solids()[0], process="tube")
        self.assertIn("1. END CUT 30° FROM SQUARE", words(sheet))
        self.assertFalse([w for w in words(sheet) if "MIRROR" in w])
        self.assert_clean(sheet)

    def test_thirty_holes_go_into_a_table(self):
        sheet = one(many_holes(), process="laser")
        self.assertEqual(holes(sheet), {4.2: 10, 5.5: 10, 3.0: 10})
        self.assertIn("HOLE TABLE", words(sheet))
        for tag in ("A1", "B10", "C10"):
            self.assertEqual(words(sheet).count(tag), 2, tag)  # on the view and in the table
        self.assert_clean(sheet)

    def test_datum_paper_and_first_angle(self):
        sheet = d.sheets([part(plate(), drawing={"datum": [60, 40, 0]})], {"paper": "inch", "projection": "first"})[0]
        self.assertIn(50, values(sheet, "ordinate", axis="x"))
        self.assertIn((sheet["width"], sheet["height"]), [(p[1], p[2]) for p in d.PAPER["inch"]])
        self.assertEqual(sheet["projection"], "first")

    def test_title_block_never_invents(self):
        sheet = one(plate())
        fields = sheet["fields"]
        self.assertEqual((fields["GENERAL TOLERANCE"], fields["FINISH"], fields["DRAWN BY"]), ("", "", ""))
        self.assertEqual(words(sheet).count("-"), 2)  # no revision and nobody who drew it
        self.assertGreaterEqual(words(sheet).count("Not stated"), 4)

    def test_title_block_rows_have_room(self):
        """The tails of g and y end above the line under them, also where a long value is set small."""
        canvas = d.Canvas()
        d._title_block(canvas, 0, 0, {"MASS": "107 g", "PROCESS": "Machined, 3 axes", "FINISH": "gy " * 40}, False)
        for item in canvas.items:
            if item["type"] == "text":
                above = item["at"][1] % d.TITLE_ROW - 0.3 * item["height"]
                self.assertGreater(above, 0.8, item["text"])
        self.assertIn(("Machined, 3 axes", d.H), [(x["text"], x["height"]) for x in canvas.items if x["type"] == "text"])

    def test_title_block_shows_long_materials_whole(self):
        canvas, long = d.Canvas(), "Alloy Steel 4140, Quenched and Tempered"
        d._title_block(canvas, 0, 0, {"MATERIAL": long, "PROCESS": "Turned and milled", "MASS": "123.45 kg", "QTY": "9999"}, False)
        texts = {i["text"] for i in canvas.items if i["type"] == "text"}
        self.assertLessEqual({long, "Turned and milled", "123.45 kg", "9999"}, texts)

    def test_the_parts_list_fills_the_column(self):
        self.assertEqual(sum(w for _, w in d.PARTS), d.COLUMN)

    def test_no_solid(self):
        with self.assertRaises(ValueError):
            d.sheets([part(b.Rectangle(10, 10))])


def rod(x0, x1, diameter):
    return b.Pos((x0 + x1) / 2, 0, 0) * (b.Rot(0, 90, 0) * b.Cylinder(diameter / 2, x1 - x0))


def taper(x0, x1, d0, d1):
    return b.Pos((x0 + x1) / 2, 0, 0) * (b.Rot(0, 90, 0) * b.Cone(d0 / 2, d1 / 2, x1 - x0))


def pipe():
    """A 40 square tube, 2 wall, 200 long."""
    return (b.Rot(0, 90, 0) * stock.box_tube(40, 40, 2, 200)).solids()[0].moved(b.Location((-100, 0, 0)))


def turned(shape):
    return one(shape.solids()[0], process="turn")


def calls(sheet, kind="hole"):
    return sorted(x["text"] for x in of(sheet, kind))


def said(sheet):
    """The notes, without their numbers."""
    return " | ".join(words(sheet))


class Faults(Check):
    """Cases that a review found wrong on a sheet."""

    def test_projection_symbol(self):
        for first in (False, True):
            canvas = d.Canvas()
            d._projection_symbol(canvas, 0, 0, first)
            circle = [i["center"][0] for i in canvas.items if i["type"] == "circle"][0]
            cone = [p[0] for i in canvas.items if i["type"] == "polyline" for p in i["points"]]
            # third angle: the circles are the view of the small end, on the side it is seen from, the left
            self.assertEqual(circle > max(cone), first)
            self.assertEqual(circle < min(cone), not first)

    def test_depth_from_the_face_beside_a_fillet(self):
        s = box(0, 80, 0, 40, 0, 10) + box(0, 8, 0, 40, 10, 40)
        s = b.fillet([e for e in s.edges().filter_by(b.Axis.Y)
                      if abs(e.center().X - 8) < 0.1 and abs(e.center().Z - 10) < 0.1], 6)
        self.assertEqual(calls(one((s - hole(14, 20, 8, 6, 60)).solids()[0])), ["{d}8 {dp}4"])
        sheet = one((s - hole(14, 20, 5, -1, 60) - hole(14, 20, 9, 6, 60)).solids()[0])
        self.assertEqual(calls(sheet), ["{d}5 THRU / {cb} {d}9 {dp}4"])

    def test_pocket_and_slot_depths(self):
        step = box(0, 100, 0, 60, 0, 20) + box(0, 40, 0, 60, 20, 30) - box(55, 85, 20, 40, 15, 25)
        self.assertEqual(values(one(step.solids()[0]), "depth"), [5])
        slot = box(0, 100, 0, 60, 0, 20) - box(-1, 101, 30, 61, 14, 21) \
            - b.extrude(b.Pos(50, 45, 10) * b.SlotCenterToCenter(20, 8), 20)
        sheet = one(slot.solids()[0])
        self.assertEqual([x["depth"] for x in of(sheet, "slot")], [4])
        self.assertEqual(values(sheet, "depth"), [])

    def test_only_a_walled_floor_in_reach_is_a_pocket(self):
        side = box(0, 80, 0, 50, 0, 30) - box(20, 50, 42, 60, 10, 20)
        channel = box(0, 120, 0, 40, 0, 40) - box(-1, 121, 5, 41, 5, 35)
        for shape, levels in ((side, [10, 20]), (channel, [5, 35])):
            sheet = one(shape.solids()[0])
            self.assertEqual(values(sheet, "depth"), [])
            self.assertLessEqual(set(levels), set(values(sheet, "ordinate", view="right")))

    def test_counting_walls_again(self):
        model = d.Model((pipe() - hole(0, 0, 8)).solids()[0])
        for _ in range(3):
            self.assertEqual([h["walls"] for h in d.Dimensions(model, "tube", {}).holes], [2])

    def test_which_wall(self):
        t = pipe()
        sheet = one((t - hole(-60, 0, 6, 0, 30) - hole(-20, 0, 7, -30, 0) - hole(40, 0, 8)).solids()[0],
                    process="tube")
        self.assertEqual(calls(sheet), ["{d}6 THRU NEAR WALL ONLY", "{d}7 THRU FAR WALL ONLY",
                                        "{d}8 THRU BOTH WALLS"])
        plate_ = box(0, 60, 0, 40, 0, 10) - hole(30, 20, 6) - hole(30, 20, 11, -1, 4)
        self.assertEqual(calls(one(plate_.solids()[0])), ["{d}6 THRU / {cb} {d}11 {dp}4"])  # seen from the counterbore

    def test_tube_openings(self):
        slot = pipe() - b.extrude(b.Pos(0, 0, -50) * b.SlotCenterToCenter(20, 6), 100)
        self.assertEqual(calls(one(slot.solids()[0], process="tube"), "slot"), ["SLOT 6 × 26 THRU BOTH WALLS"])
        window = pipe() - box(-10, 20, -10, 12, 0, 30)
        self.assertIn("4 FACES NOT DIMENSIONED: SEE CAD MODEL", said(one(window.solids()[0], process="tube")))

    def test_every_step_of_a_stepped_hole(self):
        stepped = rod(0, 60, 50) - rod(-1, 61, 10) - rod(35, 61, 20) - rod(50, 61, 30)
        self.assertEqual(calls(turned(stepped)), ["{d}10 THRU / {cb} {d}30 {dp}10 / {cb} {d}20 {dp}25"])
        groove = rod(0, 40, 50) - rod(-1, 41, 30) - rod(20, 22, 34)
        self.assertEqual(calls(turned(groove)), ["{d}30 THRU / GROOVE {d}34 × 2 WIDE AT {dp}18"])
        mouth = rod(0, 40, 50) - rod(-1, 41, 10) - rod(28, 41, 20) - taper(39, 40, 20, 22)
        self.assertEqual(calls(turned(mouth)), ["{d}10 THRU / {cs} {d}22 × 90° / {cb} {d}20 {dp}12"])

    def test_shoulders_beside_chamfers_and_tapers(self):
        chamfered = rod(0, 40, 20) + taper(40, 41, 28, 30) + rod(41, 60, 30) + rod(60, 100, 18)
        self.assertEqual(values(turned(chamfered), "ordinate"), [0, 40, 41, 60])
        cone = rod(0, 40, 20) + taper(40, 60, 20, 30) + rod(60, 100, 30)
        self.assertEqual(values(turned(cone), "ordinate"), [0, 40, 60])

    def test_flats_and_keyways(self):
        flat = rod(0, 100, 12) - box(70, 101, -20, 20, 4.5, 20)
        self.assertIn("FLAT 4.5 FROM AXIS", said(turned(flat)))
        keyway = rod(0, 100, 20) - box(75, 101, -3, 3, 6.5, 20)
        self.assertIn("KEYWAY 6 WIDE, FLOOR 6.5 FROM AXIS", said(turned(keyway)))
        two = rod(0, 100, 20) - b.extrude(b.Pos(30, 0, 6.5) * b.SlotCenterToCenter(14, 6), 8) \
            - b.extrude(b.Pos(75, 0, 8) * b.SlotCenterToCenter(20, 5), 8)
        texts = " ".join(calls(turned(two), "slot")) + said(turned(two))
        self.assertIn("{dp}", texts)  # each keyway says how deep it is
        self.assertEqual(len(of(turned(two), "keyway_depth")), 1)

    def test_both_sides_of_the_datum(self):
        s = box(0, 100, 0, 60, 0, 8)
        for x, y in ((10, 10), (90, 50), (80, 10), (20, 50)):
            s -= hole(x, y, 5)
        sheet = one(s.solids()[0], drawing={"datum": [50, 30, 0]})
        self.assertEqual(values(sheet, "ordinate", axis="x"), [0, 30, 30, 40, 40, 50, 50])
        off = rod(0, 60, 40) - hole(30, -8, 6)
        for shape in (off, b.Pos(0, 50, 0) * off):
            self.assertEqual(values(turned(shape), "ordinate", axis="y"), [0, 8])

    def test_a_crowded_turned_part_says_so(self):
        s = rod(0, 5, 10)
        for i in range(1, 16):
            s += rod(5 * i, 5 * i + 5, 10 + 2 * i)
        self.assertIn("PROFILE NOT DIMENSIONED: SEE CAD MODEL", said(turned(s)))

    def test_bent_notes(self):
        sheet = sheet_metal.Sheet(2, 2)
        base = sheet.panel(sheet_metal.rect(0, 80, 0, 60) - sheet_metal.disc(3, 12, 12)
                           - sheet_metal.disc(3, 12, 40))
        base.flange("right", 40)
        shape = (sheet.folded() - b.Pos(12, 12, 2) * b.Cone(3, 5, 2)).solids()[0]
        made = d.sheets([part(shape, process="bend", drawing={"notes": ["Deburr all edges"]})])
        self.assertEqual(len(made), 2)
        self.assertIn("SECOND OPERATIONS: SEE THE FLAT PATTERN", said(made[0]))
        self.assertEqual(len(of(made[1], "second")), 1)
        for one_ in made:
            self.assertIn("Deburr all edges", said(one_))
            self.assert_clean(one_)

    def test_round_cuts_slanted_slots_and_arcs(self):
        sheet = one((box(0, 80, 0, 50, 0, 20) - b.Pos(40, 25, 20) * (b.Rot(90, 0, 0) * b.Cylinder(5, 80)))
                    .solids()[0])
        self.assertEqual(calls(sheet, "radius"), ["R5"])
        self.assertNotIn("FILLETS", said(sheet))
        slot = box(0, 100, 0, 60, 0, 8) \
            - b.extrude(b.Pos(50, 30, -1) * b.SlotCenterToCenter(30, 8, rotation=30), 20)
        self.assertEqual(calls(one(slot.solids()[0]), "slot"), ["SLOT 8 × 38 THRU / AT 30°"])
        arch = b.make_face([b.Polyline((0, 40), (0, 0), (100, 0), (100, 40)),
                            b.ThreePointArc((100, 40), (50, 50), (0, 40))])
        self.assertIn(40, values(one(b.extrude(arch, 8).solids()[0]), "ordinate", axis="y"))

    def test_no_section_over_holes_seen_from_the_side(self):
        s = box(0, 70, 0, 40, 0, 20) - hole(10, 10, 6, 15, 30) - b.Pos(65, 20, 10) * (
            b.Rot(0, 90, 0) * b.Cylinder(4, 30))
        self.assertNotIn("SECTION A-A", said(one(s.solids()[0])))


    def test_each_bend_keeps_its_radius(self):
        base = box(0, 80, 0, 40, 0, 30) - box(2, 78, -1, 41, 2, 31)
        inner = lambda x: [e for e in base.edges().filter_by(b.Axis.Y)
                           if abs(e.center().X - x) < 0.1 and abs(e.center().Z - 2) < 0.1]
        outer = lambda s, x: [e for e in s.edges().filter_by(b.Axis.Y)
                              if abs(e.center().X - x) < 0.1 and abs(e.center().Z) < 0.1]
        s = b.fillet(inner(2), 2)
        s = b.fillet([e for e in s.edges().filter_by(b.Axis.Y)
                      if abs(e.center().X - 78) < 0.1 and abs(e.center().Z - 2) < 0.1], 6)
        s = b.fillet(outer(s, 0), 4)
        s = b.fillet(outer(s, 80), 8)
        made = d.sheets([part(s.solids()[0], process="bend")])
        self.assertEqual(sorted(x["radius"] for x in of(made[1], "bend")), [2, 6])
        self.assertNotIn("INSIDE BEND RADIUS", said(made[0]))

    def test_second_operation_on_its_hole_and_side(self):
        for z, far in ((2, True), (0, False)):
            sheet = sheet_metal.Sheet(2, 2)
            base = sheet.panel(sheet_metal.rect(0, 80, 0, 60) - sheet_metal.disc(3, 12, 12)
                               - sheet_metal.disc(3, 12, 40))
            base.flange("right", 40, up=False)
            cone = b.Pos(12, 12, z) * (b.Cone(3, 5, 2) if z else b.Cone(5, 3, 2))
            flat = d.sheets([part((sheet.folded() - cone).solids()[0], process="bend")])[1]
            found = of(flat, "second")
            self.assertEqual([(x["far"], x["count"]) for x in found], [(far, 1)])
            self.assertEqual("FAR SIDE" in found[0]["text"], far)
            self.assertEqual(found[0]["at"], [12, 48])  # seen from inside: y is turned over
            self.assert_clean(flat)
        blind = sheet_metal.Sheet(2, 2)
        base = blind.panel(sheet_metal.rect(0, 80, 0, 60))
        base.flange("right", 40)
        flat = d.sheets([part((blind.folded() - b.Pos(84, 30, 25) * (b.Rot(0, 90, 0) * b.Cylinder(2.5, 2))).solids()[0], process="bend")])[1]
        self.assertEqual(len(of(flat, "second")), 1)
        self.assertTrue([i for i in flat["items"] if i["type"] == "circle" and i["layer"] in ("visible", "hidden")])

    def test_slot_sides_and_through(self):
        def slot(x, length, width, z0, z1):
            return b.extrude(b.Pos(x, 30, z0) * b.SlotCenterToCenter(length - width, width), z1 - z0)

        both = box(0, 100, 0, 60, 0, 10) - slot(25, 26, 6, 7, 20) - slot(75, 26, 6, -10, 3)
        self.assertEqual(calls(one(both.solids()[0]), "slot"),
                         ["SLOT 6 × 26 / {dp}3", "SLOT 6 × 26 / {dp}3 FAR SIDE"])
        stepped = box(0, 100, 0, 60, 0, 8) - slot(50, 26, 6, -1, 9) - slot(50, 30, 10, 5, 9)
        self.assertEqual(calls(one(stepped.solids()[0]), "slot"), ["SLOT 6 × 26 THRU / {cb} SLOT 10 × 30 {dp}3"])

    def test_fits_threads_and_notes_are_not_dropped(self):
        s = box(0, 60, 0, 60, 0, 12) - hole(30, 30, 18) - hole(30, 30, 22, 5, 20)
        made = one(s.solids()[0], drawing={"fits": [{"diameter": 22, "text": "H7"}, {"diameter": 99, "text": "H7"}],
                                           "notes": [f"Note number {i}" for i in range(12)]})
        self.assertIn("{cb} {d}22 H7", calls(made)[0])
        self.assertIn("Note number 11", said(made))
        self.assertEqual(made["left"], ["part: fit H7 for diameter 99 is not on the drawing"])
        long = d.sheets([part(s.solids()[0], drawing={"notes": [f"{i} " + "long words " * 17 for i in range(60)]})])[0]
        self.assertIn("MORE NOTES NOT SHOWN", said(long))
        self.assert_clean(long)  # on paper large enough for them
        self.assertTrue(any("notes are not on the drawing" in text for text in long["left"]))
        keyed = one(gear(), drawing={"fits": [{"diameter": 10, "text": "H7"}]})
        self.assertIn("{d}10 H7 THRU", calls(keyed)[0])
        self.assertEqual(keyed["left"], [])

    def test_gear_holes_from_the_side_and_first_angle(self):
        hub = gear() + hole(0, 0, 24, 8, 18) - hole(0, 0, 10) - b.Pos(10, 0, 13) * (
            b.Rot(0, 90, 0) * b.Cylinder(2, 14))
        sheet = one(hub.solids()[0], drawing={"threads": [{"diameter": 4, "text": "M5"}]})
        self.assertIn(4, holes(sheet))
        self.assertIn("M5", " ".join(calls(sheet)))
        self.assertIn("NEAR WALL ONLY", " ".join(calls(sheet)))  # the other wall of the bore stays whole
        drilled = gear()
        for i in range(3):
            a = math.radians(47 + 120 * i)
            drilled -= hole(17 * math.cos(a), 17 * math.sin(a), 4)
        self.assertIn("FIRST AT", " ".join(calls(one(drilled.solids()[0]))))

    def test_arcs_are_placed_or_noted(self):
        notch = box(0, 80, 0, 60, 0, 6) - box(70, 81, 27, 33, -1, 7) - hole(70, 30, 6)
        self.assertIn(70, values(one(notch.solids()[0]), "ordinate", axis="x"))
        groove = rod(0, 12, 50) - b.Pos(6, 0, 0) * (b.Rot(0, 90, 0) * b.Torus(25, 3))
        self.assertIn(6, values(turned(groove), "ordinate", axis="x"))
        shoulder = rod(0, 30, 16) + rod(30, 60, 20)
        edge = [e for e in shoulder.edges() if e.geom_type == b.GeomType.CIRCLE and abs(e.radius - 8) < 0.01
                and abs(e.center().X - 30) < 0.01]
        sheet = turned(b.fillet(edge, 1.999))
        self.assertTrue({30, 32} & set(values(sheet, "ordinate", axis="x")) or "NOT DIMENSIONED" in said(sheet))


    def test_edge_chamfers_are_one_note(self):
        plate = b.extrude(b.RectangleRounded(80, 50, 8), 6)
        both = b.chamfer(plate.faces().sort_by(b.Axis.Z)[-1].edges(), 0.5)
        sheet = one(both.solids()[0])
        self.assertIn("CHAMFERS 0.5 × 45° NEAR SIDE, WHERE MODELED", said(sheet))
        self.assertNotIn("CONICAL", said(sheet))
        self.assertNotIn("NOT DIMENSIONED", said(sheet))
        self.assertFalse([x for x in of(sheet, "chamfer") if "text" in x])  # no leader says them again
        both = b.chamfer(both.faces().sort_by(b.Axis.Z)[0].edges(), 1)
        self.assertIn("CHAMFERS 0.5 × 45° NEAR SIDE, 1 × 45° FAR SIDE, WHERE MODELED", said(one(both.solids()[0])))

    def test_a_round_block_says_its_diameter_once(self):
        disc = b.extrude(b.Circle(21), 8) - hole(0, 0, 8) - hole(10, 0, 4)
        sheet = one(disc.solids()[0])
        self.assertNotIn(42, values(sheet, "overall"))
        self.assertEqual(values(sheet, "ordinate", axis="x"), [0, 10])
        self.assertEqual(said(sheet).count("42"), 1)

    def test_a_hub_behind_the_teeth_is_called_out_in_the_section(self):
        for z0, z1 in ((8, 18), (-10, 0)):  # the wheel may be turned over: one of the two is behind
            sheet = one((gear() + hole(0, 0, 24, z0, z1) - hole(0, 0, 10)).solids()[0])
            at = {i["text"]: i["at"] for i in sheet["items"] if i["type"] == "text"}
            front = next(x for text, x in at.items() if "OUTSIDE" in text)
            hub = next(x for text, x in at.items() if text.strip() == "24")
            self.assertTrue(hub[0] > front[0] + 40 or hub[1] < front[1] - 40,  # by the section, not the front view
                            (front, hub))


    def test_a_keyway_in_a_bore_has_its_size(self):
        self.assertEqual(calls(one(gear()), "keyway"), ["KEYWAY 3 WIDE, 11.4 OVER BORE THRU"])
        block = box(0, 40, 0, 40, 0, 10) - hole(20, 20, 10) - box(18.5, 21.5, 20, 26.4, -1, 11)
        self.assertEqual(calls(one(block.solids()[0]), "keyway"), ["KEYWAY 3 WIDE, 11.4 OVER BORE THRU"])
        collar = rod(0, 20, 30) - rod(-1, 21, 10) - box(-1, 12, -1.5, 1.5, 0, 6.4)
        self.assertEqual(calls(turned(collar), "keyway")[0].split(" / ")[0], "KEYWAY 3 WIDE, 11.4 OVER BORE")
        self.assertIn("12 LONG", calls(turned(collar), "keyway")[0])
        round_floor = box(0, 40, 0, 40, 0, 10) - hole(20, 20, 10) - hole(20, 25, 3)
        self.assertIn("NOT DIMENSIONED", said(one(round_floor.solids()[0])))

    def test_what_only_looks_like_a_keyway(self):
        for top in (4, 100):  # the bore opens into the pocket, or cuts into its walls too
            housing = box(0, 50, 0, 40, 0, 40) - box(10, 40, 10, 30, 4, 41) - hole(25, 20, 22, -1, top)
            self.assertEqual(calls(one(housing.solids()[0]), "keyway"), [], top)
        blind = box(0, 40, 0, 40, 0, 20) - hole(20, 20, 10, 8, 21) - box(18.5, 21.5, 20, 26.4, 8, 21)
        self.assertEqual(calls(one(blind.solids()[0]), "keyway"), ["KEYWAY 3 WIDE, 11.4 OVER BORE / 12 LONG"])

    def test_flares_and_gussets_are_not_chamfers(self):
        plate = box(0, 60, 0, 60, 0, 10) + b.Pos(30, 30, 15) * b.Cylinder(10, 10)
        flare = plate + b.Pos(30, 30, 11.5) * b.Cone(13, 10, 3)
        self.assertNotIn("CHAMFER", said(one(flare.solids()[0])))
        wedge = b.extrude(b.Plane.XZ.offset(-32) * b.make_face(b.Polyline((39, 10), (44, 10), (39, 15), close=True)), 4)
        gusset = one((plate + wedge).solids()[0])
        self.assertNotIn("CHAMFER", said(gusset))
        self.assertEqual(values(gusset, "chamfer"), [])

    def test_gears_that_are_not_plain(self):
        import gears
        from bd_warehouse.gear import SpurGear

        def notes(shape):
            sheet = one(shape.solids()[0], process="gear")
            self.assert_clean(sheet)
            return said(sheet)

        half = gears.spur(2, 24, 10, helix=20)
        herringbone = half.fuse(half.mirror(b.Plane.XY))
        self.assertEqual(len(herringbone.solids()), 1)
        found = notes(herringbone)
        self.assertIn("HELIX: SEE CAD MODEL", found)
        self.assertNotIn("STRAIGHT TEETH", found)
        stub = notes(SpurGear(module=2.5, tooth_count=24, pressure_angle=20, thickness=10, addendum=2, dedendum=2.5))
        self.assertIn("24 TEETH", stub)
        self.assertNotIn("MODULE", stub)  # as deep as module 2
        for helix, outside in ((0, "52"), (20, "55.08")):
            gear = gears.spur(2, 24, 10, helix=helix)
            blank = b.Pos(0, 0, 5) * b.Cylinder(gear.tip_diameter / 2 + 0.2, 10)
            found = notes(gear & b.chamfer(blank.edges().filter_by(b.GeomType.CIRCLE), 0.7))
            self.assertIn(f"{outside} OUTSIDE", found)
            self.assertIn("24 TEETH, MODULE 2", found)
        gear = gears.spur(2, 24, 10)  # an edge break all along the outline, at the roots too
        outline = gear.faces().sort_by(b.Axis.Z)[0].outer_wire()
        small = outline.scale(42.4 / 43, about=(0, 0, 0)).moved(b.Pos(0, 0, -0.3))
        end = b.Solid.make_loft([outline, small], ruled=True)
        found = notes(gear.fuse(end, end.mirror(b.Plane.XY.offset(5))))
        for text in ("52 OUTSIDE", "43 ROOT", "24 TEETH, MODULE 2"):
            self.assertIn(text, found)
        cluster = gears.spur(2, 48, 8).fuse(b.Solid.make_cylinder(10, 10).moved(b.Pos(0, 0, 8)),
                                            gears.spur(2, 20, 10).moved(b.Pos(0, 0, 18)))
        found = notes(cluster)
        self.assertIn("48 TEETH", found)
        self.assertIn("ANOTHER ROW OF 20 TEETH", found)
        found = notes(gears.rack(2, 10, 20) - hole(10, -5, 3.3, -1, 8))  # it moves the center of one end only
        self.assertIn("STRAIGHT TEETH", found)
        self.assertIn("FACE WIDTH 20", found)
        self.assertNotIn("NOT DIMENSIONED", notes(gears.ring(2, 60, 10)))
        self.assertIn("NOT DIMENSIONED", notes(gears.ring(2, 60, 10) - box(66, 70, -3, 3, -1, 11)))

    def test_what_the_library_says_of_its_teeth(self):
        import gears
        from cad_script import extra_of

        wheel = gears.spur(2, 24, 10, shift=0.3)
        gear = extra_of(wheel, "wheel")["gear"]
        found = said(one(wheel.solids()[0], process="gear", gear=gear)).replace(" | ", " ")  # a long note wraps
        for text in ("24 TEETH, MODULE 2", "PRESSURE ANGLE 20°, PROFILE SHIFT 0.3",
                     "INVOLUTE TEETH OF THE ISO 53 BASIC RACK: ADDENDUM 1, DEDENDUM 1.25 × MODULE"):
            self.assertIn(text, found)
        self.assertFalse([line for line in found if "SEE CAD MODEL" in line and "TOOTH" in line], found)
        other = said(one(gears.spur(2, 30, 10).solids()[0], process="gear", gear=gear))
        self.assertIn("PRESSURE ANGLE, PROFILE SHIFT, TOOTH FORM: SEE CAD MODEL", other)
        self.assertNotIn("gear", extra_of(gears.rack(2, 10, 20), "rack"))

    def test_teeth_are_stated_exactly(self):
        import gears
        from cad_script import extra_of

        def notes(wheel, **drawing):
            return said(one(wheel.solids()[0], process="gear", gear=extra_of(wheel, "wheel")["gear"], drawing=drawing))

        self.assertIn("60 TEETH, MODULE 0.79375", notes(gears.spur(25.4 / 32, 60, 8)))
        found = notes(gears.spur(2, 24, 12, pressure_angle=25, helix=20, backlash=0.1))
        self.assertIn("TEETH THINNED 0.1 mm ON THE PITCH CIRCLE, NORMAL SECTION", found)
        self.assertIn("NORMAL PRESSURE ANGLE 25°", found)
        self.assertNotIn("ISO 53", found)

    def test_the_bore_fit_is_not_on_lightening_holes(self):
        wheel = gear()
        for i in range(6):
            a = math.radians(60 * i + 30)
            wheel -= hole(18 * math.cos(a), 18 * math.sin(a), 10)
        sheet = one(wheel.solids()[0], drawing={"fits": [{"diameter": 10, "text": "H7"}],
                                                "notes": ["20° pressure angle"]}, process="gear")
        self.assertEqual(" ".join(calls(sheet)).count("10 H7"), 1, calls(sheet))
        self.assertNotIn("PRESSURE ANGLE, PROFILE", said(sheet))

    def test_a_knob_with_round_lobes_keeps_its_outside_diameter(self):
        for lobes, radius in ((10, 25), (12, 30)):
            knob = b.Cylinder(radius, 10)
            for i in range(lobes):
                a = math.tau * i / lobes
                knob += b.Pos(radius * math.cos(a), radius * math.sin(a), 0) * b.Cylinder(5, 10)
            found = said(one(knob.clean().solids()[0], process="print"))
            self.assertIn(f"{2 * radius + 10} OUTSIDE", found)
            self.assertIn(f"{lobes} TEETH, TOOTH FORM: SEE CAD MODEL", found)
            self.assertNotIn("NOT DIMENSIONED", found)

    def test_a_pinion_shaft_has_no_bore(self):
        shaft = gear() + hole(0, 0, 14, 0, 8) + hole(0, 0, 10, 8, 30) - box(-1.5, 1.5, 3, 6, 12, 24)
        self.assertNotIn("BORE", said(one(shaft.solids()[0])))

    def test_cut_gears(self):
        import gears

        def notes(shape):
            sheet = one(shape, process="gear")
            self.assert_clean(sheet)
            self.assertEqual(sheet["fields"]["PROCESS"], "Cut gear")
            return said(sheet)

        found = notes(gears.spur(2, 24, 10, bore=12, hub=(24, 8), keyway=(4, 1.8)))
        for text in ("24 TEETH, MODULE 2", "STRAIGHT TEETH", "PRESSURE ANGLE", "KEYWAY 4 WIDE, 13.8 OVER BORE"):
            self.assertIn(text, found)
        for helix, hand in ((20, "RIGHT"), (-20, "LEFT")):
            found = notes(gears.spur(2, 24, 12, bore=10, helix=helix))
            self.assertIn("24 TEETH, MODULE 2", found)
            self.assertIn(f"HELIX ANGLE 20° {hand} HAND", found)
        found = notes(gears.ring(2, 60, 10))
        for text in ("60 TEETH, MODULE 2", "STRAIGHT TEETH", "TIP", "ROOT"):
            self.assertIn(text, found)
        for helix, word in ((0, "STRAIGHT TEETH"), (20, "HELIX ANGLE 20° RIGHT HAND"),
                            (-20, "HELIX ANGLE 20° LEFT HAND")):
            found = notes(gears.rack(2, 12, 10, helix=helix))
            self.assertIn("RACK, 12 TEETH, PITCH", found)
            self.assertIn("MODULE 2", found)
            self.assertIn("FACE WIDTH 10", found)
            self.assertIn(word, found)

    def test_processes_have_their_names(self):
        plate = box(0, 40, 0, 30, 0, 5).solids()[0]
        for process, name in (("mill", "Machined, 3 axes"), ("millturn", "Turned and milled")):
            self.assertEqual(one(plate, process=process)["fields"]["PROCESS"], name)


class Ladder(Check):
    def test_gear(self):
        sheet = one(gear())
        texts = words(sheet)
        self.assertIn("1. 24 TEETH, TOOTH FORM: SEE CAD MODEL", texts)
        root, outside = values(sheet, "diameter")
        self.assertAlmostEqual(root, 54, delta=0.05)  # the flat flanks' chords dip a hair inside the circle
        self.assertAlmostEqual(outside, 60, delta=0.05)
        self.assertEqual(holes(sheet), {10.0: 1})
        self.assertIn("KEYWAY 3 WIDE, 11.4 OVER BORE THRU", texts)
        self.assertEqual(values(sheet, "ordinate"), [])
        self.assert_clean(sheet)

    def test_pockets_are_noted_and_holes_tabled(self):
        sheet = one(pocket_plate(), process="router")
        texts = words(sheet)
        self.assertEqual(holes(sheet), {4.2: 20, 5.5: 20})
        self.assertIn("HOLE TABLE", texts)
        self.assertTrue([t for t in texts if "PROFILE NOT DIMENSIONED" in t])
        self.assertTrue([t for t in texts if "INSIDE CORNERS R3" in t])
        self.assertTrue([t for t in texts if "POCKETS THRU" in t])
        self.assertEqual(values(sheet, "ordinate", view="main"), [])
        self.assertEqual(values(sheet, "overall"), [6, 200, 260])
        self.assert_clean(sheet)

    def test_time_limits(self):
        # about ten times what a calm laptop needs, for slow runners
        for shape in (gear(120), pocket_plate()):
            start = time.monotonic()
            one(shape)
            self.assertLess(time.monotonic() - start, 40)
        parts = [part(plate(), name=f"Plate {i}", quantity=None, places=[placed(0, 0, 10 * i)]) for i in range(100)]
        start = time.monotonic()
        d.assembly(parts)
        self.assertLess(time.monotonic() - start, 120)


def placed(x, y, z):
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]


class Assembly(Check):
    def test_balloons_and_parts_list(self):
        spacer = (b.Cylinder(8, 10) - b.Cylinder(3, 10)).solids()[0]
        parts = [part(plate(), name="Plate", number="LCD-101", quantity=None),
                 part(spacer, name="Spacer", quantity=None,
                      places=[placed(x, y, 11) for x in (10, 110) for y in (10, 70)]),
                 part(spacer, name="Washer", process="bought", quantity=None, places=[placed(60, 40, 30)])]
        made = d.assembly(parts, {"name": "Stack"})
        self.assertEqual(len(made), 1)
        self.assertEqual(sorted(values(made[0], "balloon")), [1, 2, 3])
        self.assertEqual([(x["value"], x["count"]) for x in of(made[0], "item")], [(1, 1), (2, 4), (3, 1)])
        self.assertIn("Bought", words(made[0]))
        self.assertEqual(values(made[0], "overall", view="front", axis="x"), [120])
        self.assertNotIn("WIRE", " ".join(words(made[0])))
        self.assert_clean(made[0])

    def test_wires_are_named(self):
        parts = [part(plate(), name=f"Plate {i}", quantity=None, places=[placed(0, 0, 10 * i)]) for i in range(2)]
        for count, said in ((1, "1 WIRE NOT SHOWN, SEE THE CUT LIST"), (12, "12 WIRES NOT SHOWN, SEE THE CUT LIST")):
            made = d.assembly(parts, {"wires": count})
            self.assertIn(said, words(made[0]))
            self.assert_clean(made[0])

    def test_long_list_goes_on(self):
        parts = [part(b.Box(10, 10, 4 + i % 5).solids()[0], name=f"Block {i}", quantity=None,
                      places=[placed(i % 9 * 25, i // 9 * 25, 0)]) for i in range(65)]
        made = d.assembly(parts)
        self.assertEqual([len(of(s, "item")) for s in made], [26, 26, 13])
        self.assertEqual(len(of(made[0], "balloon")), 65)
        for sheet in made:
            self.assert_clean(sheet)

    def test_leaders_do_not_cross(self):
        canvas = d.Canvas()
        anchors = {i: np.array((i * 37 % 60, i * 23 % 40), float) for i in range(1, 21)}
        d._balloons(canvas, anchors, [0, 0, 60, 40], 1)
        lines = [(x["a"], x["b"]) for x in canvas.items if x["type"] == "line"]
        for i, (p, q) in enumerate(lines):
            for r, s in lines[i + 1:]:
                self.assertFalse(d._intersect(p, q, r, s))


def slot(x, length, width, depth, turn=0):
    """A keyseat from above into a 20 shaft, turned about it."""
    cut = b.extrude(b.Pos(x, 0, 10 - depth) * b.SlotCenterToCenter(length - width, width), depth + 3)
    return b.Rot(turn, 0, 0) * cut


class Readable(Check):
    def test_a_thread_as_deep_as_its_hole_goes_through(self):
        s = box(0, 40, 0, 40, 0, 8) - hole(20, 20, 3.3)
        for depth, said_ in ((8, "M4 - 6H THRU"), (5, "M4 - 6H, 5 deep")):
            sheet = one(s.solids()[0], drawing={"threads": [{"diameter": 3.3, "text": "M4 - 6H", "depth": depth}]})
            self.assertEqual(calls(sheet), ["{d}3.3 THRU / " + said_])
        self.assertEqual(d._through("M4, 8 deep, 2 PLACES", 8), "M4 THRU, 2 PLACES")

    def test_no_gap_before_a_drawn_symbol(self):
        canvas = d.Canvas()
        canvas.text((0, 0), "GROOVE {d}34 WIDE AT {dp}18")
        self.assertEqual([bool(i.get("fill")) for i in canvas.items if i["type"] == "text"], [True, True, False])

    def test_the_same_hole_from_both_ends_is_said_once(self):
        post = rod(0, 40, 12) - rod(-1, 13, 4.2) - rod(27, 41, 4.2)
        sheet = turned(post)
        self.assertEqual(calls(sheet), ["{d}4.2 {dp}13 BOTH ENDS"])
        self.assertEqual(of(sheet, "hole")[0]["count"], 2)
        block = box(0, 30, 0, 30, 0, 30) - hole(15, 15, 5, -1, 8) - hole(15, 15, 5, 22, 31)
        self.assertEqual(calls(one(block.solids()[0])), ["{d}5 {dp}8 BOTH SIDES"])
        uneven = rod(0, 40, 12) - rod(-1, 10, 4.2) - rod(27, 41, 4.2)
        self.assertEqual(len(calls(turned(uneven))), 2)
        self.assert_clean(sheet)

    def test_keyways_turned_about_the_shaft_have_their_sizes(self):
        shaft = rod(0, 100, 20) - slot(25, 16, 5, 3, 3) - slot(75, 20, 6, 3.5)
        sheet = turned(shaft)
        self.assertEqual([(x["value"], x["length"]) for x in of(sheet, "slot")], [(5, 16), (6, 20)])
        self.assertIn("{dp}3", " ".join(calls(sheet, "slot")))
        self.assertEqual(sum("TURNED 3°" in t for t in calls(sheet, "slot")), 1)
        self.assertEqual(values(sheet, "keyway_depth"), [16.5])
        self.assertEqual(values(sheet, "angle"), [])
        self.assertEqual(values(sheet, "ordinate", view="right"), [])  # nothing of the turned one in the section
        self.assertNotIn("FLAT", said(sheet))
        self.assertNotIn("NOT DIMENSIONED", said(sheet))
        self.assert_clean(sheet)

    def test_a_gear_hub_the_size_of_its_root_is_called_a_hub(self):
        import gears

        root = gears.spur(2, 20, 8, bore=10)
        root = d._toothed(root.solids()[0])["root"]
        sheet = one(gears.spur(2, 20, 8, bore=10, hub=(round(root, 2), 5)).solids()[0], process="gear")
        hubs = [t for t in calls(sheet, "diameter") if t.endswith("HUB")]
        self.assertTrue(hubs and "×" not in hubs[0], calls(sheet, "diameter"))
        self.assertEqual([x["value"] for x in of(sheet, "face_width")], [8])  # the hub is no part of the teeth

    def test_title_block_values_are_one_size_and_no_cell_is_empty(self):
        long = "Alloy Steel 4140, Quenched and Tempered"
        sheet = one(plate(), material=long, process="millturn", number="LCD-101")
        heights = {i["height"] for i in sheet["items"] if i["type"] == "text"
                   and i["text"] in (long, "Turned and milled", "2026-01-01", "LCD-101", "Millimeters")}
        self.assertEqual(heights, {d.H})
        cells = d.Canvas()
        d._title_block(cells, 0, 0, sheet["fields"], False)
        names = [i["text"] for i in cells.items if i["type"] == "text" and i["height"] == d.SMALL]
        self.assertLessEqual({"DRAWN BY", "REV"}, set(names))

    def test_revision(self):
        sheet = one(plate(), rev="B")
        self.assertIn("B", words(sheet))
        made = d.assembly([part(plate(), places=None)], {"rev": "C"})
        self.assertEqual(made[0]["fields"]["REV"], "C")

    def test_views_keep_off_the_frame(self):
        for shape in (plate(), shaft(), gear()):
            sheet = one(shape)
            lines = [p for i in sheet["items"] if i["layer"] == "visible" for p in d._points(i)]
            self.assertGreater(min(x for x, _ in lines), d.MARGIN + 6)
            self.assertLess(max(y for _, y in lines), sheet["height"] - d.MARGIN - 4)

    def test_a_table_wraps_and_never_cuts(self):
        table = d._table([("MATERIAL", 40)], [["Alloy Steel 4140, Quenched and Tempered"], ["X" * 60]])
        texts = [i["text"] for i in table.items if i["type"] == "text"]
        self.assertFalse([t for t in texts if "..." in t])
        self.assertIn("Tempered", " ".join(texts))
        self.assertEqual("".join(t for t in texts if set(t) == {"X"}), "X" * 60)

    def test_balloons_point_at_a_face_that_shows(self):
        lid = box(0, 60, 0, 60, 10, 15)
        inside = box(25, 35, 25, 35, 0, 5)
        walls = box(0, 60, 0, 60, -2, 10) - box(2, 58, 2, 58, 0, 11)
        parts = [part(s.solids()[0], name=f"P{n}", places=None) for n, s in enumerate((lid, walls, inside))]
        made = d.assembly(parts)
        self.assertEqual(sorted(values(made[0], "balloon")), [1, 2])  # the closed in block gets none
        shapes = d._placed(parts)
        view = ((1, -1, 1), (1, 1, 0))
        d.BRepMesh_IncrementalMesh(b.Compound([b.Shape.cast(s) for _, s in shapes]).wrapped, 0.1, False, 0.3, False)
        seen = d._seen(shapes, view, 100)
        self.assertEqual(sorted(seen), [1, 2])
        toward, right = (np.array(v, float) / np.linalg.norm(v) for v in view)
        for item, (point, _) in seen.items():  # a look back along the view hits that part first
            start = point[0] * right + point[1] * np.cross(toward, right) + 500 * toward
            hits = [(float(np.dot(tuple(p), toward)), n) for n, s in shapes
                    for p, *_ in b.Shape.cast(s).find_intersection_points(b.Axis(tuple(start), tuple(-toward)))]
            self.assertEqual(max(hits)[1], item)


def sixty_holes():
    s = box(0, 220, 0, 140, 0, 6)
    for i in range(60):
        s -= hole(12 + 21 * (i % 10) + i // 10, 11 + 23 * (i // 10) + i % 4, [3, 4.2, 5.5][i % 3])
    return s.solids()[0]


class Template(Check):
    """Seen side by side, every sheet of a set has its frame, column, and views at the same places."""

    def test_one_template(self):
        small = (box(0, 8, 0, 6, 0, 4) - hole(4, 3, 2)).solids()[0]
        made = d.sheets([part(small), part(box(0, 900, 0, 600, 0, 10).solids()[0]), part(shaft(), process="turn"),
                         part(gear(), process="gear"), part(bracket(), process="bend"), part(sixty_holes()),
                         part(tube(), process="tube"), part(plate(), material="Alloy Steel 4140, " * 4, rev="B"),
                         part(block()), part(printed())], {"date": "2026-01-01", "drawn_by": "Someone"})
        blocks = [part(b.Box(10, 10, 4 + i % 5).solids()[0], name=f"Block {i}", quantity=None,
                       places=[placed(i % 10 * 25, i // 10 * 25, 0)]) for i in range(90)]
        many = d.assembly(blocks)
        made += d.assembly(blocks[:5]) + many
        left = made[0]["width"] - d.MARGIN - d.COLUMN
        anchors = {}

        def enlarged(sheet):
            """(how much, and how far right the column stands, in the template's own mm: A1 is not A3 twice over)"""
            f = min(sheet["width"] / 420, sheet["height"] / 297)
            return f, sheet["width"] / f - 420

        def cells(sheet):  # the lines of the frame and the title block, in the template's own mm
            f, off = enlarged(sheet)
            return {tuple(round((v / f - off if i == 0 else v / f), 1) for p in d._points(item) for i, v in enumerate(p))
                    for item in sheet["items"] if item["layer"] == "frame" and item["type"] != "text"
                    and max(y for _, y in d._points(item)) <= (d.MARGIN + d.TITLE_H) * f + 0.01
                    and min(x for x, _ in d._points(item)) >= (left + off) * f - 0.01
                    and min(y for _, y in d._points(item)) >= d.MARGIN * f - 0.01}  # zone marks follow the paper

        for n, sheet in enumerate(made):
            with self.subTest(n=n, name=sheet["title"]):
                f, off = enlarged(sheet)
                if n < len(made) - len(many):  # only ninety balloons ask for a larger paper
                    self.assertEqual((sheet["width"], sheet["height"]), (420, 297))
                self.assert_clean(sheet) if f == 1 else None
                for item in sheet["items"]:  # nothing crosses from the views into the column
                    xs = [x for x, _ in d._points(item)]
                    if item["layer"] != "frame":
                        self.assertTrue(max(xs) <= (left + off) * f + 0.01 or min(xs) >= (left + off) * f - 0.01, item)
                for item in sheet["items"]:
                    text = item.get("text", "")
                    at = [v / f for v in item.get("at", (0, 0))]
                    at[0] -= off
                    if text == "ISOMETRIC, NOT TO SCALE" and at[0] > left:
                        self.assertAlmostEqual(at[0], left + (d.COLUMN - item["width_mm"] / f) / 2, places=1)
                        self.assertAlmostEqual(at[1], 297 - d.MARGIN - d.ISO_BOX[1] - 9, places=1)
                    if text in ("HOLE TABLE", "BEND TABLE"):
                        self.assertEqual(at[0], left + 1)
                        self.assertAlmostEqual(at[1], 297 - d.MARGIN - d.TABLE_DROP - d.H - 1, places=1)
                    if text.startswith("PARTS LIST"):
                        self.assertAlmostEqual(at[1], 297 - d.MARGIN - 3 - d.H - 1, places=1)
                for name, spot in sheet["views"].items():
                    of_assembly = "assembly " if sheet["fields"]["PROCESS"] == "Assembly" else ""
                    anchors.setdefault((of_assembly + name, sheet["width"]), set()).add(tuple(spot))
                self.assertEqual(cells(sheet) ^ cells(made[0]), set())
        area = d._area(("A3", 420, 297), {})

        def spot(x, y, low=0):
            return tuple(d._xy((area[0] + x * (area[2] - area[0]), area[1] + low + y * (area[3] - area[1] - low))))

        for (name, _), found in anchors.items():
            if name.startswith("assembly"):  # the front and side views
                self.assertEqual(len(found), 1, name)
            else:  # beside, stacked, and the flat pattern
                allowed = {spot(*p[name]) for key, p in d.POINTS.items() if key.endswith("third")}
                self.assertLessEqual(found, allowed | {spot(0.48, 0.5, 6)}, name)
        self.assertEqual(len(of(made[-len(many)], "balloon")) >= 80, True)


class Files(unittest.TestCase):
    @unittest.skipUnless(shutil.which("uv"), "needs uv")
    def test_pdf(self):
        hostile = "<b>x</b> & \x00\x07\u202e " + "W" * 400
        sheets = d.sheets([part(plate(), name=hostile, material="Ø 零件", number="LCD-101",
                                drawing={"finish": "</para>\n\tbead blast", "notes": ["n\x00ote " * 90] * 12,
                                         "tolerance": "±0.1 " * 80, "fits": [{"diameter": "x"}],
                                         "threads": [None, {"text": "M5"}]}),
                           part(bracket(), process="bend", name="Bracket")])
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "in.json")
            source.write_text(json.dumps({"title": "Set", "sheets": sheets}), encoding="utf-8")

            def run(name):
                done = subprocess.run(["uv", "run", "--frozen", "--script", str(HERE / "drawing.py"), str(source),
                                       str(Path(folder, name))], capture_output=True, text=True, timeout=300,
                                      check=False)
                return json.loads(done.stdout.strip().splitlines()[-1])

            self.assertEqual(run("a.pdf"), {"pages": 3})
            run("b.pdf")
            data = Path(folder, "a.pdf").read_bytes()
            self.assertEqual(data, Path(folder, "b.pdf").read_bytes())
            source.write_text('{"sheets": [{"width": NaN, "height": 1, "items": []}]}', encoding="utf-8")
            self.assertIn("error", run("c.pdf"))
            self.assertFalse(Path(folder, "c.pdf").exists())
            try:
                from pypdf import PdfReader
            except ImportError:
                self.skipTest("pypdf is not here: the text was not read back")
            reader = PdfReader(io.BytesIO(data))
            self.assertEqual(len(reader.pages), 3)
            self.assertEqual({k: v for k, v in reader.metadata.items()
                              if v and k not in ("/CreationDate", "/ModDate", "/Trapped")}, {"/Title": "Set"})
            text = "".join(page.extract_text() for page in reader.pages)
            for wanted in ("LCD-101", "THRU", "bead blast", "FLAT PATTERN", "BEND TABLE", "<b>x</b>"):
                self.assertIn(wanted, text)


if __name__ == "__main__":
    unittest.main()
