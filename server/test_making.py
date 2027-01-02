"""Makeability rules on parts with one known fault each. Run: python server/test_making.py"""
import csv
import os
import sys
import tempfile
import time
import types
import unittest

import build123d as b
import numpy as np
from OCP.TopAbs import TopAbs_State
from OCP.gp import gp_Pnt2d
from bd_warehouse.gear import InvoluteToothProfile, SpurGear
from bd_warehouse.thread import IsoThread

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library"))

import machining as pocketing
from cad_making import Part, check, upright
from gears import rack, ring, spur
from sheet_metal import Sheet
from stock import cope, round_tube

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

    def test_a_study_or_wire_made_by_hand_is_refused(self):
        from cad_script import extra_of
        part = b.Box(1, 1, 1)
        for key, value in (("study", 5), ("study", {"safety": 2}), ("wire", {"name": "W1"})):
            setattr(part, key, value)
            self.assertRaisesRegex(ValueError, f"a {key} that lacks", extra_of, part, "p")
            delattr(part, key)

    def test_threads_or_fits_that_are_not_a_list_are_refused(self):
        from cad_script import extra_of
        part = b.Box(1, 1, 1)
        for key in ("threads", "fits"):
            for value in (True, 5, {"diameter": 8}, "M8"):
                part.drawing = {key: value}
                self.assertRaisesRegex(ValueError, f"p has a drawing whose {key} is not a list", extra_of, part, "p")
            for value in (None, (), []):
                part.drawing = {key: value}
                extra_of(part, "p")

    def test_what_is_set_on_a_builder_counts(self):
        from cad_script import collect, fake_ocp_vscode, parts_of
        study = {"fixed": [1], "loads": [], "E": 1, "nu": 0.3, "yield": 1, "density": 1, "safety": 2}
        script = '''
from build123d import *
with BuildPart(Plane.XY.offset(5)) as p:
    with BuildSketch() as face:
        with BuildLine() as line:
            Polyline((0, 0), (9, 0), (9, 9), close=True)
        make_face()
    extrude(amount=1)
'''

        def found(more):
            fake_ocp_vscode()  # forgets what the script before showed
            names = {"STUDY": study}
            exec(script + more, names)
            parts, _, limits, _ = parts_of(collect(names))
            return [(label, color and tuple(round(v, 2) for v in tuple(color)[:3]), material, extra) for _, label, color, (material, _), _, extra in parts], limits

        bare = found("")
        self.assertEqual(bare, ([("p", None, None, {})], []))  # nothing of the builder's own
        told = '''.label, {0}.material, {0}.color = "TST-101 Wedge", "petg", "red"
{0}.process, {0}.k, {0}.max_mass, {0}.drawing = "print", 0.4, 2, {{"finish": "Raw"}}
{0}.study = STUDY
{0}.order = {{"vendor": "Acme", "stock": 900, "cut": 9}}
{0}.joint = {{"kind": "slide", "name": "Lift", "point": [0, 0, 0], "direction": [0, 0, 1], "limits": None, "on": None, "follows": None}}
'''
        everything = found("p.part" + told.format("p.part"))
        [(label, color, material, extra)], limits = everything
        self.assertEqual((label, color, material, limits), ("TST-101 Wedge", (1, 0, 0), "petg_generic", [{"ref": label, "max": 2000}]))
        self.assertEqual(set(extra), {"process", "k", "drawing", "study", "order", "joint", "limits", "painted"})
        self.assertEqual(found("p" + told.format("p")), everything)
        # also in a list, a dict, and a Compound that has only the shape
        for shown in ("result = [p]", "result = {'other': p}", "show(p)", "result = Compound(children=[p.part])"):
            [(label, color, material, _)], limits = found("p" + told.format("p") + shown)
            self.assertEqual((label, color, material, len(limits)), ("TST-101 Wedge", (1, 0, 0), "petg_generic", 1), shown)
        for thing in ("face", "line"):
            [(label, color, *_)], _ = found(f"{thing}.label, {thing}.color = 'Outline', 'red'\nresult = {thing}")
            self.assertEqual((label, color), ("Outline", (1, 0, 0)))
        # what stands on the shape itself wins, and a color over the one that a material brings
        own = "p.part.label, p.part.process, p.part.color = 'Own', 'mill', 'blue'\np.label, p.process, p.material = 'B', 'print', 'petg'"
        [(label, color, material, extra)], _ = found(own)
        self.assertEqual((label, color, material, extra), ("Own", (0, 0, 1), "petg_generic", {"process": "mill", "painted": True}))
        self.assertEqual(found("p.part.material, p.color = 'petg', 'red'")[0][0][1:3], ((1, 0, 0), "petg_generic"))
        self.assertRaisesRegex(ValueError, "Write its limit in kg", found, "p.max_mass = 0")
        self.assertRaisesRegex(ValueError, "a wire that lacks", found, "p.wire = {'name': 'W1'}")
        self.assertEqual(found("p.max_mass = 2\np.max_mass = None")[1], [])
        # in a loop or a function too, whether its shape was taken before or is moved after, and over a label of before
        many = '''
taken = []
def plate(n):
    with BuildPart() as q:
        q.label = "Draft"
        Box(n, 1, 1)
    taken.append(q.part)
    q.label, q.material, q.color, q.max_mass = f"TST-10{n} Plate", "petg", "red", 2
    return Pos(0, 9, 0) * q.part
moved = [plate(n) for n in (1, 2, 3)]
'''
        for shown in "taken", "moved":
            parts, limits = found(f"{many}result = Compound(label='M', children={shown})")
            self.assertEqual([part[:3] for part in parts], [(f"TST-10{n} Plate", (1, 0, 0), "petg_generic") for n in (1, 2, 3)], shown)
            self.assertEqual(limits, [{"ref": f"M/TST-10{n} Plate", "max": 2000} for n in (1, 2, 3)], shown)

    def test_an_order_is_checked_and_stands_on_bought_parts(self):
        from cad_script import extra_of, parts_of
        part = b.Box(1, 1, 1)
        part.process, part.order = "bought", {"vendor": " Acme ", "price": 2}
        self.assertEqual(extra_of(part, "p")["order"], {"vendor": "Acme", "price": 2.0, "currency": "USD"})
        for wrong, said in (("Acme", "not a dict"), ({}, "without a vendor"), ({"vendor": "A", "sku": 1}, "unknown key 'sku'"),
                            ({"vendor": "A\nB"}, "whose vendor"), ({"vendor": "A", "number": 5}, "whose number"),
                            ({"vendor": "A", "price": -1}, "whose price"), ({"vendor": "A", "price": float("nan")}, "whose price"),
                            ({"vendor": "A", "price": float("inf")}, "whose price"), ({"vendor": "A", "pack": 0}, "whose pack"), ({"vendor": "A", "pack": 10**400}, "whose pack"), ({"vendor": "A", "price": 1e300}, "whose price"),
                            ({"vendor": "A", "pack": 2.5}, "whose pack"), ({"vendor": "A", "currency": "usd"}, "whose currency"),
                            ({"vendor": "A", "link": "=1+1"}, "whose link")):
            part.order = wrong
            self.assertRaisesRegex(ValueError, f"{said}.*Write it as part.order", extra_of, part, "p")
        part.process, part.order = "mill", {"vendor": "A"}
        self.assertRaisesRegex(ValueError, "not bought", extra_of, part, "p")

        # What comes in one piece carries the order of the assembly.
        inside = b.Box(1, 1, 1)
        inside.label, inside.order = "Ball", {"vendor": "Elsewhere"}
        unit = b.Compound(label="Bearing", children=[inside])
        unit.process, unit.order = "bought", {"vendor": "A", "number": "7"}
        found, *_ = parts_of([(unit, "Model", None)])
        self.assertEqual([(extra["unit"], extra["order"]["vendor"]) for *_, extra in found], [("Bearing", "A")])
        bare = b.Compound(label="Bearing", children=[inside])
        bare.process = "bought"
        self.assertRaisesRegex(ValueError, "on that assembly", parts_of, [(bare, "Model", None)])
        loose = b.Compound(label="Frame", children=[b.Box(1, 1, 1)])
        loose.order = {"vendor": "A"}
        self.assertRaisesRegex(ValueError, "not bought", parts_of, [(loose, "Model", None)])

    def test_what_a_script_sets_inside_an_assembly_of_open_builds(self):
        from bd_warehouse.flange import BlindFlange
        from bd_warehouse.open_builds import LockCollar
        from cad_orders import listed
        from cad_script import parts_of
        from motion import slide
        def walked(change=lambda unit: None):
            unit = LockCollar("8mm")
            change(unit)
            return {ref.split("/")[-1]: extra for ref, *_, extra in parts_of([(unit, None, None)])[0]}

        def add(unit):
            plate = b.Box(50, 50, 5)
            plate.label, plate.process = "Plate", "mill"
            unit.children = [*unit.children, plate]

        whole = {"process": "bought", "unit": "LockCollar8mm"}
        self.assertEqual([{k: e.get(k) for k in whole} for e in walked().values()], [whole, whole])
        found = walked(add)
        self.assertEqual(found.pop("Plate"), {"process": "mill"})
        self.assertEqual([{k: e.get(k) for k in whole} for e in found.values()], [whole, whole])
        for child in (0, 1):  # a plain part, and one that is bought by itself
            one, other = [walked(lambda unit: setattr(unit.children[child], "order", {"vendor": "A"}))[name]
                          for name in (("Collar", "SetScrew(M5-0.8, 4.00, iso4026)")[::1 - 2 * child])]
            self.assertEqual((one["process"], one.get("unit"), one["order"]["vendor"]), ("bought", None, "A"))
            self.assertEqual((other["unit"], other.get("order")), ("LockCollar8mm", None))

        def moving(unit):  # the checks tell it apart by its joint, and it is still ordered with the rest
            unit.order = {"vendor": "A", "number": "7"}
            slide(unit.children[0], b.Axis.Z, "Lift")
        found = walked(moving)
        self.assertEqual({(e["unit"], e["kit"]) for e in found.values()}, {("LockCollar8mm", True)})
        self.assertEqual(found["Collar"]["joint"], "Lift")
        order = listed([{"label": ref, **e} for ref, e in found.items()])
        self.assertEqual(([[line["part"], line["needed"]] for section in order["vendors"] for line in section["lines"]], order["without"]),
                         ([["LockCollar8mm", 1]], []))

        def own(unit):  # one that the script calls bought stays whole
            unit.process, unit.children[0].order = "bought", {"vendor": "A"}
        self.assertRaisesRegex(ValueError, "on that assembly", walked, own)
        self.assertNotIn("kit", walked(lambda unit: setattr(unit, "process", "bought"))["Collar"])
        self.assertEqual(parts_of([(BlindFlange("2", 150), None, None)])[0][0][-1]["process"], "bought")

    def test_the_order_list_of_a_cut_list(self):
        from cad_query import table
        def bought(label, **order):
            return {"label": label, "process": "bought", "material": None,
                    **({"order": {"pack": 1, "currency": "USD", **order}} if order else {})}

        screw = bought("=Screw", vendor="beta", number="-1", price=2.5, pack=4)
        ball = {**bought("Ball", vendor="Acme", number="7"), "unit": "M/=Bearing~1"}
        parts = [screw] * 4 + [{**screw, "label": "Same screw"}] + [
            bought("Nut", vendor="beta", price=1.0, currency="EUR"), bought("Pin", vendor="beta"),
            ball, ball, {**ball, "unit": "M/=Bearing~2"}, bought("=Clip"), bought("=Clip")]
        model = types.SimpleNamespace(part=parts.__getitem__, raw=lambda ref: b.Box(1, 1, 1).wrapped)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "list.csv")
            table(model, range(len(parts)), path)
            with open(path, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
        head = ["Vendor", "Part", "Number", "Needed", "Pack", "Packs to order", "Price of a pack", "Total", "Currency", "Link"]
        no = "Not stated"
        self.assertEqual(rows[rows.index(head):], [
            head,
            ["Acme", "'=Bearing", "7", "2", "1", "2", no, no, "USD", no],
            ["beta", "'=Screw", "'-1", "5", "4", "2", "2.5", "5.0", "USD", no],
            ["beta", "Nut", no, "1", "1", "1", "1.0", "1.0", "EUR", no],
            ["beta", "Pin", no, "1", "1", "1", no, no, "USD", no],
            [no, "'=Clip", no, "2", no, no, no, no, "n/a", no]])

    def test_every_cell_of_the_tables_says_something(self):
        from cad_query import tables
        def part(label, process, material="Steel", density=7.84, **more):
            return {"label": label, "process": process, "material": material, "density": density, **more}

        shapes = [b.Box(100, 60, 6), b.Box(100, 60, 6), b.Cylinder(6, 33) - b.Cylinder(2, 33), b.Box(1, 1, 1), b.Box(10, 10, 10),
                  b.Box(1, 1, 1)]
        parts = [part("GBX-101 Plate", "laser"), part("GBX-101 Plate", "laser"), part("GBX-103 Post", "turn"),
                 part("=Screw", "bought", None, None), part("GBX-400 Motor", "bought", unit="GBX-400 Motor"),
                 part("Lead", None, wire={"name": "Lead", "gauge": 18, "color": "red", "start": "A", "end": "",
                                           "length": 120.4})]
        model = types.SimpleNamespace(part=parts.__getitem__, raw=lambda ref: shapes[ref].wrapped)
        found = tables(model, range(len(parts)))
        for name, (head, *rows) in found.items():
            for row in rows:
                self.assertEqual(len(row), len(head), name)
                self.assertTrue(all(cell != "" and cell is not None for cell in row), row)
        head, *rows = found["parts"]
        rows = {row[1]: dict(zip(head, row)) for row in rows}
        plate, post, screw, motor = rows["Plate"], rows["Post"], rows["'=Screw"], rows["Motor"]
        self.assertEqual((plate["Number"], plate["Quantity"], plate["Make or buy"], plate["Bends"], plate["Ends (degrees)"]),
                         ("GBX-101", 2, "Make", 0, "n/a"))
        self.assertEqual((plate["Mass each (g)"], plate["Mass total (g)"]), (282.2, 564.5))
        self.assertEqual((post["Bends"], post["Ends (degrees)"]), ("n/a", "Square"))
        self.assertEqual((screw["Number"], screw["Make or buy"], screw["Bends"], screw["Material"], screw["Mass each (g)"]),
                         ("Not stated", "Buy", "n/a", "Not stated", "Not stated"))
        self.assertEqual((motor["Number"], motor["Make or buy"], motor["Mass total (g)"]), ("GBX-400", "Buy", 7.8))
        self.assertEqual(found["wires"][1], ["Lead", "18", "red", "A", "Not stated", 120])
        self.assertEqual(tables(model, [])["orders"][1:], [])

    def test_order_lines(self):
        from cad_orders import listed
        def bought(label, **order):
            return {"label": label, "process": "bought", "order": {"vendor": "V", "pack": 1, "currency": "USD", **order}}

        lead = {**bought("Lead", number="L"), "wire": {}}  # a bought wire is ordered too
        found = listed([bought("Screw", price=1.0), bought("Screw", price=4.0), bought("Washer", number="1"),
                        bought("Other", number="1", price=9.0, pack=50, link="https://v.com"), lead])
        lines = [(line["part"], line["needed"], line["pack"], line["total"], line["link"])
                 for line in found["vendors"][0]["lines"]]
        self.assertEqual(lines, [("Lead", 1, 1, None, ""), ("Screw", 1, 1, 1.0, ""), ("Screw", 1, 1, 4.0, ""),
                                 ("Washer", 2, 50, 9.0, "https://v.com")])

    def test_a_price_goes_with_its_pack(self):
        from cad_orders import checked, listed

        def line(*orders):
            parts = [{"label": "Screw", "process": "bought", "order": checked({"vendor": "V", "number": "1", **o}, "p")} for o in orders]
            [one] = listed(parts)["vendors"][0]["lines"]
            return one["pack"], one["packs"], one["total"]

        self.assertEqual(line({"pack": 100}, {"pack": 100}, {"price": 9}), (100, 1, 9.0))
        self.assertEqual(line({"price": 5}, {"pack": 100, "price": 9}), (100, 1, 9.0))
        self.assertEqual(line({}, {"pack": 100}), (100, 1, None))
        self.assertEqual(line({"price": 5}, {}), (1, 2, 10.0))

    def test_a_made_part_may_order_the_length_it_is_cut_from(self):
        from cad_script import extra_of
        part = b.Box(1, 1, 1)
        part.process, part.order = "tube", {"vendor": "A", "stock": 1000, "cut": 250, "name": "Tube"}
        self.assertEqual(extra_of(part, "p")["order"], {"vendor": "A", "name": "Tube", "stock": 1000.0, "cut": 250.0,
                                                        "currency": "USD"})
        for wrong, said in (({"stock": 1000}, "only one of"), ({"cut": 5}, "only one of"),
                            ({"stock": 0, "cut": 1}, "whose stock"), ({"stock": 9, "cut": True}, "whose cut"),
                            ({"stock": float("inf"), "cut": 1}, "whose stock"), ({"stock": 9, "cut": 10}, "longer"),
                            ({"stock": 9, "cut": 1, "pack": 1}, "with a pack"), ({"name": " "}, "whose name")):
            part.order = {"vendor": "A", **wrong}
            self.assertRaisesRegex(ValueError, f"{said}.*Write it as part.order", extra_of, part, "p")

    def test_wrong_supplies(self):
        from cad_orders import supplied
        entry = {"name": "Glue", "needed": 1, "vendor": "A"}
        for wrong, said in (({}, "not a list"), ([5], "not a dict"), ([{**entry, "stock": 9, "cut": 1}], "only a part"),
                            ([{"needed": 1, "vendor": "A"}], "no name"), ([{**entry, "needed": 0}], "above 0"),
                            ([{**entry, "needed": "2"}], "above 0"), ([{**entry, "needed": 1e300}], "above 0"), ([{**entry, "needed": 1.5}], "no pack"),
                            ([entry, {**entry, "sku": 1}], "Entry 2 .*unknown key 'sku'"),
                            ([{"name": "Glue", "needed": 1}], "without a vendor")):
            self.assertRaisesRegex(ValueError, f"{said}.*Write supplies.json as", supplied, wrong)

    def test_lengths_of_stock(self):
        from cad_orders import bars, checked, listed
        self.assertEqual(bars([200] * 8, 914.4), 2)
        self.assertEqual(bars([600] * 3, 1000), 3)  # the sum, 1800, would say 2
        self.assertEqual(bars([500, 497], 1000), 1)
        self.assertEqual(bars([500, 498], 1000), 2)  # the saw takes 3 mm
        self.assertEqual(bars([1000], 1000), 1)

        def cut(label, length, stock=1000.0, **order):
            return {"label": label, "process": "tube", "order": {"vendor": "V", "pack": 1, "currency": "USD",
                                                                "stock": stock, "cut": length, **order}}

        found = listed([cut("Post", 600.0, number="T"), cut("Rail", 300.0, number="T", price=10.0, name="Tube"),
                        cut("Long", 600.0, stock=2000.0, number="T"), cut("Arm", 100.0, name="Bar"),
                        cut("Leg", 200.0, name="Bar"), {"label": "Cover", "process": "print"}])
        self.assertEqual([(x["part"], x["needed"], x["pack"], x["packs"], x["total"]) for x in found["vendors"][0]["lines"]],
                         [("Bar", 2, "1000 mm", 1, None), ("Long", 1, "2000 mm", 1, None),
                          ("Tube", 2, "1000 mm", 1, 10.0)])
        self.assertEqual(found["without"], [])
        # lengths calculated in two ways are one, and a given name is the same as a label
        kept = [checked({"vendor": "V", "number": "T", "stock": s, "cut": 3 * 304.8}, "p") for s in (914.4, 3 * 304.8)]
        [one] = listed({"label": "Post", "process": "tube", "order": o} for o in kept)["vendors"][0]["lines"]
        self.assertEqual((one["pack"], one["packs"]), ("914.4 mm", 2))
        tie = {"vendor": "V", "pack": 100, "currency": "USD"}
        [one] = listed([{"label": "Strap", "process": "bought", "order": {**tie, "name": "Tie"}}],
                       [({**tie, "name": "Tie"}, 4)])["vendors"][0]["lines"]
        self.assertEqual((one["needed"], one["packs"]), (5, 1))

    def test_supplies_in_the_order_list(self):
        from cad_orders import listed, supplied
        from cad_query import table
        screw = {"label": "Screw", "process": "bought", "material": None,
                 "order": {"vendor": "V", "number": "S", "pack": 100, "currency": "USD", "price": 5.0}}
        supplies = supplied([{"name": "Spare screws", "needed": 4, "vendor": "V", "number": "S"},
                             {"name": "=Tape", "needed": 12.5, "vendor": "W", "pack": 100, "price": 8},
                             {"name": "Glue", "needed": 2.0, "vendor": "W"}])
        self.assertEqual(listed([], []), {"vendors": [], "without": []})
        unpriced = {**screw, "order": {key: value for key, value in screw["order"].items() if key != "price"}}
        [line] = listed([unpriced] * 100, supplies[:1])["vendors"][0]["lines"]
        self.assertEqual((line["needed"], line["pack"], line["packs"]), (104, 100, 2))
        model = types.SimpleNamespace(part=[screw].__getitem__, raw=lambda ref: b.Box(1, 1, 1).wrapped)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "list.csv")
            table(model, range(1), path, supplies)
            with open(path, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
        no = "Not stated"
        for row in (["V", "Screw", "S", "5", "100", "1", "5.0", "5.0", "USD", no],
                    ["W", "'=Tape", no, "12.5", "100", "1", "8.0", "8.0", "USD", no],
                    ["W", "Glue", no, "2", "1", "2", no, no, "USD", no]):
            self.assertIn(row, rows)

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
        thick = plate(19.05).wrapped
        self.assertEqual([[f["rule"] for f in check(thick, "router", limits, material)] for limits, material in (
            (None, "hardwood_birch"), (None, "alu_g6061_t6"), ({"max_thickness": 15}, "hardwood_birch"))],
            [[], ["thickness"], ["thickness"]])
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
        found = check(bent().wrapped, "bend", None, "alu_g6061_t6")
        self.assertEqual([f["rule"] for f in found], ["bend-radius"], "6061-T6 needs 2.5 times a thickness of 2 mm")
        self.assertIn("Use 5 mm or more", found[0]["text"])
        self.assertEqual(check(bent().wrapped, "bend", {"min_radius": 1}, "alu_g6061_t6"), [], "the shop has the last word")
        self.assert_rules(bent(flange=2), "bend", ["flange"], "6 mm long", "10 mm")
        self.assert_rules(bent(hole=3), "bend", ["hole-near-bend"], "3 mm from", "6 mm")
        self.assert_rules(bent(hole=8), "bend", [])
        self.assert_rules((bent() + box(0, 0, 0, 20, 40, 3)).clean(), "bend", ["thickness"], "3 mm")
        self.assert_rules(bent(), "bend", ["sheet-size"], "x 40", sheet=[50, 30])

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

    def test_turned_and_milled(self):
        self.assert_rules(shaft() - box(4, -10, 40, 10, 20, 21), "millturn", [])
        hexagon = b.extrude(b.RegularPolygon(5, 6, major_radius=False), 60, both=True)
        self.assert_rules(rod(0, 0, 0, 12, 25) - hexagon, "millturn", [])  # a broach cuts it
        self.assert_rules(rod(0, 0, 0, 12, 25) - hexagon, "mill", [])
        self.assert_rules(rod(0, 0, 0, 12, 25) - b.Pos(Z=70) * hexagon, "millturn", ["inside-corner"])  # not through
        self.assert_rules(rod(0, 0, 0, 12, 40) - hexagon, "millturn", ["inside-corner"])  # too long
        self.assert_rules(rod(0, 0, 0, 12, 25) - b.extrude(b.Rectangle(10, 14), 60, both=True), "mill", ["inside-corner"])

    def test_gear(self):
        small = SpurGear(module=1, tooth_count=20, pressure_angle=20, thickness=8, root_fillet=0.25).solids()[0]
        self.assertIn("narrow-slot", self.rules(small, "millturn"))  # an end mill cannot cut these teeth
        for part in (small, spur(2, 30, 10, bore=12, hub=(30, 8), keyway=(4, 1.8)), spur(1, 30, 8, helix=20),
                     ring(2, 45, 10), spur(2, 12, 10, shift=0.4)):
            self.assert_rules(part, "gear", [])
        self.assert_rules(rack(2, 10, 10), "gear", [])
        # the rest of the part is checked as for millturn
        pocketed_ = spur(2, 30, 10) - box(-8, -8, 6, 16, 16, 10)
        self.assert_rules(pocketed_, "gear", ["inside-corner"], "Inside corner is sharp")
        cross_hole = spur(2, 30, 10, bore=12, hub=(30, 10)) - b.Pos(0, 0, 15) * b.Rot(0, 90, 0) * rod(0, 0, 0, 0.4, 20)
        self.assert_rules(cross_hole, "gear", ["deep-hole"])
        self.assert_rules(spur(2, 12, 10), "gear", ["undercut"], "12 teeth", "17 teeth")
        self.assert_rules(spur(1, 12, 8, helix=20), "gear", ["undercut"], "14 teeth")
        self.assert_rules(spur(12, 20, 40), "gear", ["module"], "about 12")
        self.assert_rules(spur(1, 30, 8), "gear", ["face-width"], "8 mm wide", max_width=5)

    def test_a_flat_in_a_bore_is_broached(self):
        for process, blank in (("gear", spur(1, 20, 10)), ("millturn", rod(0, 0, 0, 10, 10))):
            hole = rod(0, 0, -1, 4, 12) - box(-5, 3.5, -2, 10, 5, 14)
            self.assert_rules(blank - hole, process, [])
            self.assert_rules(blank - b.Pos(0, 0, 4) * hole, process, ["inside-corner"])  # blind: no broach gets out

    def test_gear_run_out(self):
        def cluster(between):
            neck = b.Pos(0, 0, 8) * b.Solid.make_cylinder(4, between)
            return (spur(1, 20, 8) + neck + b.Pos(0, 0, 8 + between) * spur(1, 48, 6)).solids()[0]

        self.assert_rules(cluster(12), "gear", [])
        self.assert_rules(cluster(3), "gear", ["run-out"], "3 mm past", "shaper needs only 1.5 mm")
        self.assert_rules(cluster(3), "gear", [], cutter="shaper")
        self.assert_rules(cluster(1), "gear", ["run-out"], "shaper needs 1.5 mm", cutter="shaper")
        shoulder = (spur(2, 30, 10) + b.Pos(0, 0, 10) * b.Solid.make_cylinder(35, 5)).solids()[0]
        self.assert_rules(shoulder, "gear", ["run-out"], "0 mm past")

    def test_gear_with_split_tips(self):
        """Tooth by tooth without cleaning, each tip and each root is two faces, which are not evenly spaced."""
        tooth = InvoluteToothProfile(1, 20, 20, root_fillet=0.25)
        outline = b.Wire([edge for turn in b.PolarLocations(0, 20) * tooth for edge in turn.edges()])
        gear = b.Rot(90, 0, 0) * b.Pos(30, 7, 3) * b.Solid.extrude(b.Face(outline, [b.Wire.make_circle(4)]), (0, 0, 8))
        self.assertGreater(len(gear.faces()), 200)
        self.assert_rules(gear, "gear", [])

    def test_a_thin_wall_between_a_keyway_and_the_teeth(self):
        self.assertNotIn("thin-wall", self.rules(spur(2, 24, 10, bore=12, keyway=(4, 1.8)), "gear"))
        self.assertIn("thin-wall", self.rules(spur(2, 18, 10, bore=24, keyway=(6, 2.8)), "gear"))

    def test_ribs_are_not_teeth(self):
        def tube(z, height):
            return rod(0, 0, z, 48, height) - rod(0, 0, z - 1, 20, height + 2)

        ribs = [b.Rot(0, 0, 60 * i) * box(0, -3, 7, 60, 6, 11) for i in range(6)]
        rules = self.rules((spur(3, 40, 20, bore=20) - tube(16, 5) - (tube(8, 8) - ribs)).solids()[0], "gear")
        self.assertIn("inside-corner", rules)
        self.assertNotIn("module", rules)
        self.assertNotIn("no-teeth", rules)

    def test_gear_without_teeth(self):
        for part in (rod(0, 0, 0, 10, 10), b.extrude(b.RegularPolygon(10, 6), 5) - rod(0, 0, -1, 3, 9),
                     b.extrude(b.RegularPolygon(10, 8), 5)):
            self.assert_rules(part, "gear", ["no-teeth"], "No ring or row of teeth")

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
        self.assert_rules(plate(5, 400, 30), "print", ["bed-size"], "400 x 30 x 5")
        self.assert_rules(plate(5, 300, 30), "print", [])  # turned on the bed
        self.assert_rules(box(0, 0, 0, 80, 80, 80) - rod(40, 40, -1, 30, 82) - b.Pos(40, 40, 40) * b.Rot(0, 90, 0)
                          * b.Cylinder(30, 82), "print", ["overhang"])

    def test_what_looks_turned_or_broached(self):
        shaft = rod(0, 0, 0, 10, 50)
        for notch in (box(3, -10, 20, 10, 20, 1), box(-1, -10, 20, 20, 20, 1)):
            self.assertIn("narrow-slot", self.rules(shaft - notch, "millturn"))
        self.assert_rules(shaft - (rod(0, 0, 20, 11, 1) - rod(0, 0, 20, 8, 1)), "millturn", [])  # all around: a turned groove
        chamber = box(-20, -20, 0, 40, 40, 40) - rod(0, 0, -1, 3, 42) - rod(0, 0, 10, 15, 20)
        for process in ("mill", "mill5"):
            self.assertIn("reach", self.rules(chamber, process))
        window = box(-50, -50, 0, 100, 100, 10)
        self.assert_rules(window - box(-25, -25, -1, 50, 50, 12), "mill", ["inside-corner"])
        self.assert_rules(window - box(-10, -10, -1, 20, 20, 12), "mill", [])

    def test_the_best_side_up(self):
        def up(part, **limits):
            return tuple(int(round(v)) for v in upright(part.wrapped, limits))

        self.assertIn(up(box(0, 0, 0, 40, 3, 30)), ((0, 1, 0), (0, -1, 0)))  # a plate that stands lies down
        self.assertEqual(up((box(0, 0, 0, 10, 10, 30) + box(-20, -20, 30, 50, 50, 4)).clean()), (0, 0, -1))
        self.assertIn(up(box(0, 0, 0, 30, 30, 200), bed=[100, 100, 250]), ((0, 0, 1), (0, 0, -1)))  # too long to lie

    def rules(self, part, process):
        return sorted({f["rule"] for f in check(part.wrapped, process)})

    def test_library_reliefs(self):
        partial = Sheet(2, 2)
        partial.panel(b.Rectangle(80, 50)).flange("top", 20, start=10, end=15)
        tray = Sheet(2, 2)
        base = tray.panel(b.Rectangle(100, 60))
        for side in ("left", "right", "top", "bottom"):
            base.flange(side, 20)
        for sheet in (partial, tray):
            self.assertEqual(self.rules(sheet.folded(), "bend"), [])

    def test_more_bent(self):
        self.assertIn("thickness", self.rules(bent(t=8, r=8, flange=50), "bend"))
        self.assertIn("hole-size", self.rules(bent(hole=10) + rod(28, 20, 0, 2, 2) - rod(28, 20, -1, 0.4, 4), "bend"))
        edge = bent() - rod(20, 2.3, -1, 2, 4)  # 0.3 mm from the side
        self.assertEqual(self.rules(edge, "bend"), ["web"])
        notch = bent() - box(35, -1, -1, 4, 11, 4)  # open to the side, 1 mm before the bend
        self.assertIn("hole-near-bend", self.rules(notch, "bend"))
        u = Sheet(2, 2)
        base = u.panel(b.Rectangle(14, 40))
        for side in ("left", "right"):
            base.flange(side, 60)
        self.assertEqual(self.rules(u.folded(), "bend"), ["channel"])

    def test_more_flat(self):
        fingers = plate(3, 60, 40)
        for x in (10, 13.5):
            fingers -= box(x, 20, -1, 3, 21, 5)
        self.assertEqual(self.rules(fingers, "laser"), ["web"])
        holes = plate(6) - [rod(x, 20, -1, 1.7, 8) for x in (20, 40)]
        self.assertEqual(self.rules(holes, "router"), [])

    def test_more_mill(self):
        block = box(0, 0, 0, 40, 40, 15)
        self.assertIn("thin-wall", self.rules(block - rod(37.2, 12, -1, 2.5, 17), "mill"))
        boss = (block + rod(20, 20, 15, 8, 4)).clean() - rod(32.4, 20, 10, 4, 5)  # 0.4 mm of floor between them
        self.assertEqual(self.rules(boss, "mill"), [])
        self.assertIn("thin-wall", self.rules(boss - rod(32.4, 20, 5, 4, 20) + rod(20, 20, 0, 8, 15) - rod(20, 20, -1, 7.8, 21), "mill"))
        ears = box(0, 0, 0, 50, 30, 30) - box(20, -1, 5, 10, 32, 30)
        bore = b.Pos(25, 15, 20) * b.Rot(0, 90, 0) * b.Cylinder(1.75, 60)
        self.assertEqual(self.rules(ears - bore, "mill"), [])
        self.assertIn("narrow-slot", self.rules(block - box(19, -1, 5, 1, 42, 11), "mill"))
        self.assertIn("deep-pocket", self.rules(box(0, 0, 0, 40, 40, 40) - box(18, -1, 5, 4, 42, 36), "mill"))
        cutter = b.Pos(0, 0, 15) * pocketing.pocket(b.Rectangle(40, 25), 8, 6, floor_radius=1)
        self.assertEqual(self.rules(box(-30, -20, 0, 60, 40, 15) - cutter, "mill"), [])
        bearing = box(-25, -25, 0, 50, 50, 20) - rod(0, 0, -1, 16, 22) - (rod(0, 0, 8, 16.85, 1.3) - rod(0, 0, 7, 16, 4))
        for process in ("mill", "mill5"):
            self.assertEqual(self.rules(bearing, process), [])

    def test_threads(self):
        ring = IsoThread(major_diameter=10, pitch=1.5, length=12, end_finishes=("fade", "fade"))
        stud = rod(0, 0, 0, ring.min_radius, 12) + ring
        self.assertEqual(self.rules(stud, "turn"), [])
        inner = IsoThread(major_diameter=10, pitch=1.5, length=10, external=False, end_finishes=("fade", "fade"))
        nut = box(-15, -15, 0, 30, 30, 10) - rod(0, 0, 0, inner.major_diameter / 2, 10) + inner
        self.assertEqual(self.rules(nut, "mill"), [])

    def test_more_turn_and_tube(self):
        self.assertIn("thin-wall", self.rules(rod(0, 0, 0, 10, 20) - rod(0, 0, -1, 9.85, 22), "turn"))
        self.assertIn("cavity", self.rules(rod(0, 0, 0, 10, 30) - rod(0, 0, 5, 8, 16), "turn"))
        self.assertIn("deep-hole", self.rules(rod(0, 0, 0, 10, 70) - rod(0, 0, 10, 1, 61), "turn"))
        self.assertEqual(self.rules(cope(round_tube(30, 2, 200), "end", 40), "tube"), [])

    def test_what_a_face_covers(self):
        """Counting edges answers as the kernel does, also right beside an edge, mirrored, and with a slit."""
        shape = b.fillet(plate(4).edges().filter_by(b.Axis.Z), 9)
        for x in range(-40, 50, 20):
            shape -= b.Pos(x, 0) * prism(b.SlotOverall(30, 7, rotation=x), 9, -2) + rod(x, 30, -2, 4, 9)
        shape -= box(-60, -31, -2, 40, 5, 9)
        rng = np.random.default_rng(4)
        for solid in (shape, b.mirror(shape, b.Plane.YZ), b.Rot(20, 30, 40) * shape):
            big = [f for f in Part(solid.solid().wrapped).faces if f.plane and f.outline]
            self.assertEqual(len(big), 2)
            for f in big:
                (x0, y0, x1, y1), arcs = f.outline
                points = [*rng.uniform([f.uv[0] - 1, f.uv[2] - 1], [f.uv[1] + 1, f.uv[3] + 1], (1500, 2)),
                          *(np.column_stack([x0 + x1, y0 + y1]) / 2 + rng.normal(0, 1e-3, (len(x0), 2)))]
                for x, y, r, start, way, sweep, *_ in arcs.T:
                    turn = start + way * sweep * rng.uniform(0, 1, 9)
                    points += [*np.column_stack([x + r * np.cos(turn), y + r * np.sin(turn)]) + rng.normal(0, 1e-3, (9, 2))]
                for u, v in points:
                    self.assertEqual(f.covers(u, v), f.domain.Perform(gp_Pnt2d(u, v)) != TopAbs_State.TopAbs_OUT, (u, v))

    def test_speed(self):
        pockets = plate(3, 300, 200)
        cutter = b.extrude(b.fillet(b.Rectangle(20, 20).vertices(), 3), 5, both=True)
        pockets -= [b.Pos(20 + 28 * i, 20 + 30 * j, 0) * cutter for i in range(10) for j in range(6)]
        housing = box(0, 0, 0, 200, 160, 20)
        inner = b.extrude(b.fillet(b.Rectangle(20, 20).vertices(), 3), 11)
        housing -= [b.Pos(20 + 27 * i, 20 + 30 * j, 10) * inner for i in range(7) for j in range(5)]
        for part, process, most in ((pockets, "router", 8), (housing, "mill", 25)):
            start = time.perf_counter()
            found = check(part.wrapped, process)
            took = time.perf_counter() - start
            print(f"{process}: {len(part.faces())} faces in {took:.2f} s")
            self.assertEqual(found, [])
            self.assertLess(took, most)  # only a guard against a big slowdown: the machine is shared


if __name__ == "__main__":
    unittest.main()
