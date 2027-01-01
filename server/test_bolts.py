"""What the screw check finds, on joints with a known answer, and the time for 1,000 screws. Run: python server/test_bolts.py"""
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import bd_materials
import build123d as b
import numpy as np
from bd_warehouse.fastener import CounterSunkScrew, HeatSetNut, HexNut, HexNutWithFlange, SetScrew, SocketHeadCapScrew

import cad_fit
import worker
from cad_bolts import RULE, bolts, rule, screwlike
from cad_check import check
from cad_fit import fit
from cad_query import Build
from cad_script import LIBRARY, parts_of

sys.path.append(LIBRARY)
from keep import kept  # noqa: E402
from machining import tapped  # noqa: E402

worker.send = lambda message: None  # its progress lines
LOW = (b.Align.CENTER, b.Align.CENTER, b.Align.MIN)
ALU, PLA = "alu_g6061_t6", "pla_generic"
FOUR = [(x, y) for x in (-20, 20) for y in (-20, 20)]


def rod(d, z0, z1, x=0, y=0):
    return b.Pos(x, y, z0) * b.Cylinder(d / 2, z1 - z0, align=LOW)


def of(shape, material=ALU, label=None, process=None):
    if material:
        shape.material = bd_materials.resolve(material)
    if label:
        shape.label = label
    if process:
        shape.process = process
    return shape


def plate(z0, z1, holes=(), size=60, material=ALU):
    """A plate from z0 to z1, with (diameter, x, y) holes through."""
    part = rod(size * 1.5, z0, z1)
    for d, x, y in holes:
        part -= rod(d, z0, z1, x, y)
    return of(part, material)


def cap(z, length, x=0, y=0, size="M5-0.8", **more):
    return b.Pos(x, y, z) * SocketHeadCapScrew(size, length, **more)


def joint(clamp=8.5, hole=5.5, off=0, thread=4.2, material=ALU, length=16):
    """A screw through a plate from 0 to `clamp` into a tapped plate 12 thick under it."""
    return {"top": plate(0, clamp, [(hole, off, 0)]), "base": plate(-12, 0, [(thread, 0, 0)], material=material),
            "screw": cap(clamp, length)}


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        os.makedirs(os.path.join(self.folder.name, "mesh"))
        self.number = 0

    def make(self, shapes):
        self.number += 1
        out = os.path.join(self.folder.name, f"b{self.number}")
        os.makedirs(out)
        worker.save(*parts_of([(shape, name, None) for name, shape in shapes.items()]), self.folder.name, out, self.number)
        return Build(self.folder.name, self.number)

    def screws(self, shapes):
        found = bolts(self.make(shapes), {}, 60)
        self.assertEqual(found["left"], 0)
        return found

    def only(self, rule_, shapes, count=1):
        found = self.screws(shapes)
        self.assertEqual([(f["rule"], f["count"]) for f in found["findings"]], [(rule_, count)], found)
        return found["findings"][0]["text"]

    def clean(self, shapes, checked=1):
        found = self.screws(shapes)
        self.assertEqual((found["findings"], found["skipped"], found["checked"]), ([], [], checked), found)

    def skipped(self, why, shapes):
        found = self.screws(shapes)
        self.assertEqual([f["rule"] for f in found["findings"]], [], found)
        self.assertEqual([s["why"] for s in found["skipped"]], [why], found)
        self.assertEqual(found["checked"], 0)


class Found(Case):
    def pattern(self, off):
        """A cover with four 5.5 mm holes, `off` beside the tapped ones."""
        shapes = {"cover": plate(0, 6, [(5.5, x + off, y) for x, y in FOUR]),
                  "base": plate(-12, 0, [(4.2, x, y) for x, y in FOUR])}
        return shapes | {f"screw{i}": cap(6, 16, x, y) for i, (x, y) in enumerate(FOUR)}

    def test_hole_pattern_off(self):
        self.assertIn("1 mm off that of a 5.5 mm hole with 0.5 mm of play", self.only("pass", self.pattern(1), 4))
        self.assertIn("0.3 mm off", self.only("pass", self.pattern(0.3), 4))
        self.clean(self.pattern(0.2), 4)

    def test_off_its_thread(self):
        shapes = joint() | {"base": plate(-12, 0, [(4.2, 0.3, 0)])}
        self.assertIn("0.3 mm off the axis of its tapped hole", self.only("off", shapes))

    def test_a_screw_that_cannot_be_judged_keeps_its_overlap(self):
        build = self.make(joint())
        with mock.patch.object(cad_fit, "solid", lambda build, ref: types.SimpleNamespace(manifold=None)):
            self.assertFalse(cad_fit.in_the_shank(build, "screw", "top", np.eye(4)))

    def test_too_little_thread(self):
        text = self.only("short", joint(clamp=9))
        self.assertNotIn("machining", text)
        self.assertIn("7 mm of thread in aluminum, 7.5 mm asked", text)
        self.assertIn("at least 0.5 mm longer", text)
        self.clean(joint(clamp=8.5))
        self.clean(joint(clamp=11, material="alloysteel_g4140_quenched_tempered"))  # 5 mm is enough in steel
        self.assertIn("in plastic, 10 mm asked", self.only("short", joint(clamp=8.5, material=PLA)))

    def test_blind_hole_counts_no_drill_point(self):
        base = of(plate(-12, 0) - tapped("M5", 3.3))  # 6.5 mm of cylinder, and the point to 7.8
        text = self.only("short", {"top": plate(0, 8.3, [(5.5, 0, 0)]), "base": base, "screw": cap(8.3, 16)})
        self.assertIn("6.5 mm of thread in aluminum", text)
        self.assertIn("The thread there is 6.5 mm long", text)

    def test_half_a_thread_holds(self):
        for size, d, pitch in (("M5-0.8", 5, 0.8), ("1/4-20", 6.35, 1.27)):
            at = lambda percent: d - percent / 100 * 1.082532 * pitch
            shapes = lambda hole: {"top": plate(0, 6, [(d + 0.5, 0, 0)]), "base": plate(-14, 0, [(hole, 0, 0)]),
                                   "screw": cap(6, 19.05, size=size, fastener_type="asme_b18.3") if size[0] == "1" else cap(6, 18, size=size)}
            text = self.only("held", shapes(at(49)))
            # the mesh keeps a radius to 0.01 mm, so the percent that is told can be one off
            self.assertRegex(text, rf"4[89]% of a full thread, under 50%\. Drill it {round(d - pitch, 2):g} mm")
            self.clean(shapes(at(51)))

    def test_a_tight_hole_above_a_thread_is_no_finding(self):
        self.clean(joint(hole=4.9, clamp=6))
        self.only("short", joint(hole=4.9, clamp=9))  # too little thread is the finding, not the tight hole

    def test_the_depth_that_the_script_says(self):
        def shapes(depth):
            base = of(plate(-12, 0) - tapped("M5", 4.5))  # 7.7 mm of cylinder
            if depth:
                base.drawing = {"threads": [{"diameter": 4.2, "text": "M5", "depth": depth}]}
            return {"top": plate(0, 8, [(5.5, 0, 0)]), "base": base, "screw": cap(8, 16)}

        self.assertIn("4.5 mm of thread in aluminum, 7.5 mm asked", self.only("short", shapes(4.5)))
        unsaid = self.screws(shapes(None))
        self.assertEqual((unsaid["findings"], unsaid["whole"]), ([], 1))
        self.assertNotIn("whole", self.screws(shapes(20)))  # the hole is the smaller one, and it is said

    def test_a_model_without_screws_has_no_field_for_them(self):
        job = {"data": self.folder.name, "build": self.make({"base": plate(-12, 0)}).number, "limits": {}, "seconds": 60}
        self.assertNotIn("screws", check(job))

    def test_nothing_holds(self):
        self.only("held", {"top": plate(0, 6, [(5.5, 0, 0)]), "base": plate(-12, 0, [(5.5, 0, 0)]), "screw": cap(6, 16)})

    def test_twelve_equal_joints(self):
        at = [(x * 12, y * 12) for x in range(4) for y in range(3)]
        shapes = {"top": plate(0, 9, [(5.5, *p) for p in at], 90), "base": plate(-12, 0, [(4.2, *p) for p in at], 90)}
        shapes |= {f"screw{i}": cap(9, 16, *p) for i, p in enumerate(at)}
        self.only("short", shapes, 12)

    def test_a_nut_too_low_on_the_screw(self):
        high = HexNut("M5-0.8").nut_thickness
        self.assertIn(f"{high - 1:g} mm of thread in the nut, {high:g} mm asked",
                      self.only("short", self.through(10 + high - 1)))

    def test_a_plain_shank_says_shorter(self):
        """M5x60 has thread from 38 mm down only."""
        tapped_ = {"top": plate(0, 30, [(5.5, 0, 0)]), "base": plate(-12, 0, [(4.2, 0, 0)]), "screw": cap(30, 60)}
        text = self.only("short", tapped_)
        self.assertIn("4 mm of thread in aluminum, 7.5 mm asked. The plain shank reaches 8 mm", text)
        self.assertIn("shorter screw", text)
        # enough thread further in does not help: M5x40 has its shank down to 18 mm, 8 mm into the tapped part
        deep = {"top": plate(0, 10, [(5.5, 0, 0)]), "base": plate(-30, 0, [(4.2, 0, 0)]), "screw": cap(10, 40)}
        self.assertTrue(self.only("short", deep).startswith("The plain shank reaches 8 mm into the tapped hole"))

    def test_a_nut_of_another_pitch(self):
        nut = of(b.Pos(0, 0, -HexNutWithFlange("M8-1").nut_thickness) * HexNutWithFlange("M8-1"), None)
        text = self.only("held", {"top": plate(0, 10, [(9, 0, 0)]), "screw": cap(10, 20, size="M8-1.25"), "nut": nut})
        self.assertIn("pitch of 1 mm and the screw one of 1.25 mm", text)

    def test_a_nut_of_the_other_hand(self):
        shapes = self.through(16)
        shapes["nut"] = of(b.Pos(0, 0, -HexNut("M5-0.8").nut_thickness) * HexNut("M5-0.8", hand="left"), None)
        self.assertIn("the nut has a left-hand thread and the screw a right-hand one", self.only("held", shapes))

    def test_a_material_set_in_the_window(self):
        self.make(joint(clamp=9))
        job = {"data": self.folder.name, "build": self.number, "limits": {}, "seconds": 60}
        self.assertEqual([f["rule"] for f in check(job)["screws"]["findings"]], ["short"])
        steel = job | {"materials": {"base": "alloysteel_g4140_quenched_tempered"}}
        self.assertEqual(check(steel)["screws"]["findings"], [])

    def test_what_counts_holds_furthest_from_the_head(self):
        """A cover with a tap drill hole over a base that the screw is 2 mm into."""
        shapes = {"cover": plate(0, 8, [(4.2, 0, 0)]), "base": plate(-12, 0, [(4.2, 0, 0)]), "screw": cap(8, 10)}
        self.assertIn("2 mm of thread in aluminum, 7.5 mm asked", self.only("short", shapes))
        shapes["base"] = plate(-12, 0, [(5.5, 0, 0)])
        self.assertIn("goes on into a clearance hole", self.only("held", shapes))
        high = HexNut("M5-0.8").nut_thickness
        nut = of(b.Pos(0, 0, -high) * HexNut("M5-0.8"), None)
        self.clean({"base": plate(0, 10, [(4.2, 0, 0)]), "screw": cap(10, 16), "nut": nut})

    def through(self, length):
        nut = of(b.Pos(0, 0, -HexNut("M5-0.8").nut_thickness) * HexNut("M5-0.8"), None)
        return {"top": plate(5, 10, [(5.5, 0, 0)]), "base": plate(0, 5, [(5.5, 0, 0)]), "screw": cap(10, length), "nut": nut}


class NotFound(Case):
    def test_through_screw_with_a_nut(self):
        self.clean(Found.through(self, 16))

    def test_insert_in_plastic(self):
        size = next(s for s in HeatSetNut.sizes("McMaster-Carr") if s.startswith("M3-"))
        insert = HeatSetNut(size)
        high = insert.nut_data["m"]
        self.clean({"cover": plate(0, 3, [(3.4, 0, 0)], material=PLA), "boss": plate(-12, 0, [(5, 0, 0)], material=PLA),
                    "screw": cap(3, 12, size="M3-0.5"), "insert": b.Pos(0, 0, -high) * insert})

    def test_countersunk(self):
        top = plate(0, 5, [(5.5, 0, 0)]) - b.Pos(0, 0, 5 - 2.75) * b.Cone(2.75, 5.5, 2.75, align=LOW)
        self.clean({"top": of(top), "base": plate(-12, 0, [(4.2, 0, 0)]),
                    "screw": b.Pos(0, 0, 5) * CounterSunkScrew("M5-0.8", 16)})

    def test_turned_and_moved_assembly(self):
        group = b.Compound(label="group", children=list(joint().values()))
        self.clean({"asm": b.Pos(30, -7, 4) * b.Rot(20, 35, 50) * group})

    def test_kept_and_copied(self):
        make = kept(lambda length: SocketHeadCapScrew("M5-0.8", length))
        make(16)
        self.clean(joint() | {"screw": b.Pos(0, 0, 8.5) * make(16)})

    def test_inch(self):
        shapes = {"top": plate(0, 9.05, [(6.8, 0, 0)]), "base": of(plate(-12, 0) - tapped("1/4-20", 12, blind=False)),
                  "screw": cap(9.05, 19.05, size="1/4-20", fastener_type="asme_b18.3")}
        self.clean(shapes)  # 10 mm of 9.525


    def test_an_inch_screw_through_a_thin_sheet(self):
        """Its thread starts two pitches under the head, deeper than the sheet is thick."""
        screw = cap(1.2, 19.05, size="1/4-20", fastener_type="asme_b18.3")
        self.clean({"sheet": plate(0, 1.2, [(6.8, 0, 0)]), "base": of(plate(-24, 0) - tapped("1/4-20", 18, blind=False)), "screw": screw})

    def test_a_screw_within_a_bought_unit(self):
        motor = of(b.Compound(label="motor", children=[of(plate(0, 6, [(5.5, 0, 0)]), label="case"),
                                                       of(cap(6, 16), None, "screw")]), None, process="bought")
        self.clean({"motor": motor}, 0)

    def test_a_bore_is_not_its_hole(self):
        """A 60 mm bore around the screw's axis is no clearance hole to put on one axis with."""
        shapes = joint() | {"tube": of(plate(0, 8.5, size=80) - rod(60, 0, 8.5, 28, 0))}
        del shapes["top"]
        self.clean(shapes)


class NotChecked(Case):
    def test_slot(self):
        slot = b.extrude(b.SlotOverall(20, 5.5), 6)
        self.skipped("a slot, a teardrop, or a hole that is open to one side",
                     joint(clamp=6) | {"top": of(plate(0, 6) - slot), "screw": cap(6, 16)})

    def test_a_hole_of_flat_faces(self):
        """As a mesh from an STL file has it: nothing says that there is no thread."""
        hole = b.Pos(0, 0, -12) * b.extrude(b.RegularPolygon(2.1, 24), 12)
        self.skipped("a hole without a round face, as in a mesh from an STL file",
                     {"top": plate(0, 8.5, [(5.5, 0, 0)]), "base": of(plate(-12, 0) - hole), "screw": cap(8.5, 16)})

    def test_screw_of_a_step_file(self):
        file = os.path.join(self.folder.name, "screw.step")
        b.export_step(SocketHeadCapScrew("M5-0.8", 16), file)
        screw = of(b.Pos(0, 0, 8.5) * b.import_step(file), None, "M5x16 Screw")
        self.skipped("not a screw of bd_warehouse", joint() | {"screw": screw})

    def test_names_of_screws(self):
        for name in ("bolt_1", "screw3", "M5_SHCS_16", "Setscrew", "Socket Head Screw_M5 x 16mm"):
            self.assertTrue(screwlike(name), name)
        for name in ("Screw plate", "Lead screw", "ballscrew", "cover"):
            self.assertFalse(screwlike(name), name)

    def test_a_nut_of_another_make(self):
        """Whatever its hole, its process, and its name's spelling."""
        for label, hole, process in (("Hex Nut", 4.2, "bought"), ("M5 locknut", 5, "bought"),
                                     ("HexNut(M5-0.8, iso4032)", 5, "bought"), ("nut_1032", 4, "bought"), ("Nut 10-32", 4.04, None)):
            with self.subTest(label):
                nut = of(rod(9, -4, 0) - rod(hole, -4, 0), "alloysteel_g4140_quenched_tempered", label, process)
                self.skipped("a nut or an insert that is not of bd_warehouse",
                             {"top": plate(0, 10, [(5.5, 0, 0)]), "screw": cap(10, 16), "nut": nut})

    def test_a_nut_that_was_turned_as_it_was_built(self):
        for nut in (HexNut("M5-0.8", rotation=(180, 0, 0)), HexNut("M5-0.8").mirror(b.Plane.XY)):
            self.skipped("a nut or an insert whose shape is not as bd_warehouse builds it",
                         {"top": plate(0, 10, [(5.5, 0, 0)]), "screw": cap(10, 16), "nut": of(nut, None)})

    def test_a_hole_as_wide_as_the_screw(self):
        """As examples/gearbox.py draws its tapped holes: M4 through 4.5 mm into 4 mm."""
        self.skipped("a hole as wide as the screw: plain, or tapped and drawn at the thread's diameter",
                     {"top": plate(0, 5, [(4.5, 0, 0)]), "hub": plate(-12, 0, [(4, 0, 0)]),
                      "screw": cap(5, 12, size="M4-0.7")})

    def test_modeled_thread(self):
        self.skipped("a modeled thread", joint() | {"screw": cap(8.5, 16, simple=False)})

    def test_material_the_rule_does_not_know(self):
        self.skipped("the thread rule does not know the material brass_c360_half_hard",
                     joint(material="brass_c360_half_hard"))
        self.skipped("a thread in a part without a material", joint(material=None))

    def test_too_narrow_to_tap(self):
        self.skipped("a hole too narrow to tap, as for a screw that cuts its own thread", joint(thread=3.5, material=PLA))

    def test_set_screw_that_is_short(self):
        self.skipped("the length of thread of a set screw, which pushes and does not pull",
                     {"hub": of(plate(-2.5, 0) - rod(2.5, -2.5, 0)), "screw": of(SetScrew("M3-0.5", 3), None)})


class Kept(Case):
    def test_the_fit_check_keeps_quiet_about_a_hole_that_is_not_passed(self):
        build = self.make(joint(off=1))
        # on its own the fit check sees the screw in the wall of the hole, and calls it a thread
        self.assertEqual([o["b"] for o in fit(build, {}, 60)["overlaps"]], ["top"])
        job = {"data": self.folder.name, "build": self.number, "limits": {}, "seconds": 60}
        found = check(job)
        self.assertEqual(found["left"], 0)
        self.assertEqual(found["overlaps"], [])
        self.assertEqual([f["rule"] for f in found["screws"]["findings"]], ["pass"])

    def test_a_head_in_a_wall_still_shows(self):
        shapes = joint(off=0.4) | {"top": of(plate(0, 8.5, [(5.5, 0.4, 0)]))}
        shapes["screw"] = cap(6.5, 16)  # its head 2 mm into the plate
        self.make(shapes)
        found = check({"data": self.folder.name, "build": self.number, "limits": {}, "seconds": 60})
        self.assertEqual([f["rule"] for f in found["screws"]["findings"]], ["pass"])
        self.assertEqual([o["b"] for o in found["overlaps"]], ["top"])

    def test_goes_on_from_what_was_kept(self):
        build = self.make(joint(clamp=9))
        cache, lefts = {}, []
        while not lefts or lefts[-1]:
            lefts.append(bolts(build, cache, 0)["left"])
        self.assertEqual(lefts, [1, 0])

    def test_a_person_s_machining_does_not_replace_the_rule(self):
        sys.modules["machining"], before = types.SimpleNamespace(ENGAGEMENT={"aluminum": 0.1}), sys.modules["machining"]
        self.addCleanup(sys.modules.__setitem__, "machining", before)
        RULE.clear()
        self.assertEqual(rule().ENGAGEMENT["aluminum"], 1.5)


class Behind(Case):
    """What lies behind the part that holds."""

    def flange(self, *more):
        shapes = {"lid": plate(0, 6, [(5.5, 0, 0), (5.5, 20, 20)]), "flange": plate(-8, 0, [(4.2, 0, 0), (5.5, 20, 20)]),
                  "housing": plate(-20, -8, [(6, 0, 0), (4.2, 20, 20)]), "screw": cap(6, 18)}
        return shapes | {f"other{i}": shape for i, shape in enumerate(more)}

    def test_a_relief_hole_in_a_part_that_other_screws_hold(self):
        self.assertEqual(self.screws(self.flange(cap(6, 25, 20, 20)))["findings"], [])
        self.assertIn("Is it a relief hole?", self.only("held", self.flange()))

    def test_a_screw_that_joins_the_base_to_something_else_does_not_make_a_relief_hole(self):
        """A cover tapped by mistake over a clear base: a screw from the base into a frame says nothing of the cover."""
        shapes = {"cover": plate(0, 10, [(4.2, 0, 0), (5.5, 20, 20)]), "base": plate(-12, 0, [(5.5, 0, 0), (5.5, 20, 20)]),
                  "frame": plate(-24, -12, [(4.2, 20, 20)]), "screw": cap(10, 20), "other": cap(0, 20, 20, 20)}
        self.assertIn("Is it a relief hole?", self.only("held", shapes))
        # and one through the cover that is half a millimeter into the base does not hold it
        shapes |= {"base": plate(-12, 0, [(5.5, 0, 0), (4.2, 20, 20)]), "other": cap(10, 10.5, 20, 20)}
        del shapes["frame"]
        found = self.screws(shapes)
        self.assertIn("Is it a relief hole?", str(found["findings"]), found)

    def test_a_relief_hole_in_a_part_joined_through_a_third(self):
        """The lid holds the flange and the housing, each with a screw of its own."""
        shapes = {"lid": plate(0, 6, [(5.5, 0, 0), (5.5, 20, 20), (5.5, -20, -20)]),
                  "flange": plate(-8, 0, [(4.2, 0, 0)]) - rod(12, -8, 0, 20, 20) - rod(12, -8, 0, -20, -20),
                  "housing": plate(-20, -8, [(6, 0, 0), (4.2, 20, 20)]), "screw": cap(6, 18), "other": cap(6, 25, 20, 20)}
        shapes["flange"] = of(shapes["flange"])
        self.clean(shapes, 2)

    def test_a_level_hole_beside_the_nut_or_thread_in_the_same_part_is_checked(self):
        nut = HexNut("M5-0.8")
        high = nut.nut_thickness
        trap = plate(0, 10, [(5, 0, 0)]) - b.Pos(0, 0, 0) * b.extrude(b.RegularPolygon(4.7, 6), high)
        self.clean({"top": plate(10, 15, [(5.5, 0, 0)]), "trap": of(trap), "screw": cap(15, 20), "nut": of(nut, None)})
        stepped = plate(-12, 0) - rod(4.2, -8.5, 0) - rod(5, -12, -8.5)
        self.clean({"cover": plate(0, 5, [(5.5, 0, 0)]), "base": of(stepped), "screw": cap(5, 16)})

    def test_a_set_screw_in_the_spot_of_a_shaft(self):
        hub = rod(16, 0, 9) - rod(8, 0, 9) - b.Pos(8, 0, 4.5) * b.Rot(0, 90, 0) * b.Cylinder(1.65, 8)
        shaft = rod(8, 0, 9) - b.Pos(4, 0, 4.5) * b.Rot(0, 90, 0) * b.Cylinder(2.25, 3)
        found = self.screws({"hub": of(hub, "alloysteel_g4140_quenched_tempered"), "shaft": of(shaft),
                             "set": b.Pos(6.5, 0, 4.5) * b.Rot(0, 90, 0) * SetScrew("M4-0.7", 4)})
        self.assertEqual(found["findings"], [], found)

    def test_a_shaft_under_a_set_screw_is_not_a_hole(self):
        hub = rod(16, 0, 9) - rod(8, 0, 9) - b.Pos(8, 0, 4.5) * b.Rot(0, 90, 0) * b.Cylinder(1.65, 8)
        found = self.screws({"hub": of(hub, "alloysteel_g4140_quenched_tempered"), "shaft": of(rod(8, -5, 3)),
                             "set": b.Pos(7.5, 0, 4.5) * b.Rot(0, 90, 0) * SetScrew("M4-0.7", 4)})
        self.assertNotIn("STL", str(found["skipped"]), found)

    def base(self, cut):
        return {"cover": plate(0, 10, [(4.2, 0, 0)]), "base": of(plate(-12, 0) - cut), "screw": cap(10, 20)}

    def test_a_base_that_may_or_may_not_hold_is_not_checked(self):
        self.skipped("a hole as wide as the screw: plain, or tapped and drawn at the thread's diameter",
                     self.base(rod(5, -12, 0)))
        self.skipped("a hole without a round face, as in a mesh from an STL file",
                     self.base(b.Pos(0, 0, -12) * b.extrude(b.RegularPolygon(2.1, 24), 12)))

    def test_a_base_too_wide_to_hold_is_said(self):
        self.assertIn("34% of a full thread", self.only("held", self.base(rod(4.7, -12, 0))))


class Gearboxes(Case):
    """Small copies of the joints of two gearboxes that were built with the plugin."""

    def test_two_plates_and_spacers(self):
        at = [(-24, 34), (-24, -34), (96, 34), (96, -34)]
        motor = plate(-10, 0, size=160)
        front = plate(29, 39, [(5.5, x, y) for x, y in at], 160)
        for x, y in at:
            motor -= b.Pos(x, y, 0) * tapped("M5", 10, blind=False)
            front -= rod(10, 33, 39, x, y)
        for x, y in [(i * 23.57, j * 23.57) for i in (-1, 1) for j in (-1, 1)]:
            motor -= b.Pos(x, y, 0) * tapped("M4", 10, blind=False)
        flange = plate(-15, -10, [(4.5, i * 23.57, j * 23.57) for i in (-1, 1) for j in (-1, 1)], 60)
        shapes = {"motor_plate": of(motor), "front": of(front), "flange": flange}
        screw = of(SocketHeadCapScrew("M5-0.8", 40), None, "M5x40 Socket Head Screw", "bought")
        small = of(SocketHeadCapScrew("M4-0.7", 12), None, "M4x12 Socket Head Screw", "bought")
        for n, (x, y) in enumerate(at):
            shapes[f"spacer{n}"] = of(rod(12, 0, 29, x, y) - rod(5.5, 0, 29, x, y))
            shapes[f"screw{n}"] = b.Pos(x, y, 33) * screw
        for n, (x, y) in enumerate([(i * 23.57, j * 23.57) for i in (-1, 1) for j in (-1, 1)]):
            shapes[f"small{n}"] = b.Pos(x, y, -15) * b.Rot(180) * small
        found = self.screws(shapes)
        self.assertEqual([(f["rule"], f["count"]) for f in found["findings"]], [("short", 4)], found)
        self.assertIn("7 mm of thread in aluminum, 7.5 mm asked", found["findings"][0]["text"])
        self.assertEqual((found["checked"], found["skipped"]), (8, []))

    def test_standoffs_and_a_set_screw(self):
        """Screws from both sides into tapped standoffs, and a set screw in a hub that holds a thread of 2.5 mm."""
        rear = plate(0, 10, [(5.5, 0, 0)]) - rod(10, 0, 5.5)
        front = plate(36, 46, [(5.5, 0, 0)]) - rod(10, 40.5, 46)
        post = rod(10, 10, 36) - rod(4.2, 10, 22) - rod(4.2, 24, 36)
        hub = rod(15, 20, 26, 60) - rod(8, 20, 26, 60) - b.Pos(65.5, 0, 23) * b.Rot(0, 90, 0) * b.Cylinder(1.25, 4)
        found = self.screws({
            "rear": of(rear), "front": of(front), "post": of(post, "alloysteel_g4140_quenched_tempered"),
            "under": b.Pos(0, 0, 5.5) * b.Rot(180) * SocketHeadCapScrew("M5-0.8", 16), "over": cap(40.5, 16),
            "hub": of(hub, "alloysteel_g4140_quenched_tempered"),
            "set": b.Pos(66.5, 0, 23) * b.Rot(0, 90, 0) * SetScrew("M3-0.5", 3)})
        self.assertEqual(found["findings"], [], found)
        self.assertEqual((found["checked"], sum(s["count"] for s in found["skipped"])), (2, 1), found)


class Speed(Case):
    def test_1000_holes_in_one_part(self):
        at = [(x * 12, y * 12) for x in range(40) for y in range(25)]
        holes = lambda d, z0, z1: b.Compound([rod(d, z0, z1, *p) for p in at])
        flat = lambda z0, z1: b.Pos(234, 144, z0) * b.Box(500, 320, z1 - z0, align=LOW)
        shapes = {"base": of(flat(-12, 0) - holes(4.2, -12, 0)), "cover": of(flat(0, 9) - holes(5.5, 0, 9))}
        screw = SocketHeadCapScrew("M5-0.8", 16)
        shapes |= {f"s{i}": b.Pos(x, y, 9) * screw for i, (x, y) in enumerate(at)}
        build = self.make(shapes)
        start = time.perf_counter()
        found = bolts(build, {}, 60)
        took = time.perf_counter() - start
        print(f"\n1,000 screws in one pair of plates: {took:.2f} s")
        self.assertEqual([(f["rule"], f["count"]) for f in found["findings"]], [("short", 1000)])
        self.assertLess(took, 10)  # about 55 s when the faces were compared one by one

    def test_1000_screws_in_2500_parts(self):
        """250 modules of 10 parts: a tapped base, a cover, 4 screws, and 4 blocks beside them."""
        base = plate(-12, 0, [(4.2, x, y) for x, y in FOUR])
        cover = plate(0, 9, [(5.5, x, y) for x, y in FOUR])
        screw, block = SocketHeadCapScrew("M5-0.8", 16), of(b.Box(6, 6, 9, align=LOW))
        shapes = {}
        for m in range(250):
            place = b.Pos((m % 25) * 100, (m // 25) * 100, 0)
            shapes[f"m{m}b"], shapes[f"m{m}c"] = place * base, place * cover
            for i, (x, y) in enumerate(FOUR):
                shapes[f"m{m}s{i}"] = place * b.Pos(x, y, 9) * screw
                shapes[f"m{m}k{i}"] = place * b.Pos(x / 4, y / 4, 0) * block
        self.assertEqual(len(shapes), 2500)
        build, cache = self.make(shapes), {}
        took = []
        for _ in range(2):
            start = time.perf_counter()
            found = bolts(build, cache, 60)
            took.append(time.perf_counter() - start)
        print(f"\n1,000 screws, {len(cache)} distinct pairs: first {took[0]:.2f} s, nothing changed {took[1]:.2f} s")
        self.assertEqual([(f["rule"], f["count"]) for f in found["findings"]], [("short", 1000)])
        self.assertLess(max(took), 1)


if __name__ == "__main__":
    unittest.main()
