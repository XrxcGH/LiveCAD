"""What a script requires, measured on models with a known answer. Run: python server/test_require.py"""
import json
import math
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import build123d as b

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import cad_require
import worker
from cad_query import Build
from cad_require import judged
from cad_script import parts_of
from motion import hinge
from require import require
from test_fit import box, modules, rod

worker.send = lambda message: None  # its progress lines


def part(shape, label):
    shape.label = label
    return shape


def group(label, *children):
    return b.Compound(label=label, children=list(children))


class Case(unittest.TestCase):
    def setUp(self):
        cad_require.GAPS.clear()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder, self.number = folder.name, 0
        os.makedirs(os.path.join(self.folder, "mesh"))

    def out(self):
        self.number += 1
        os.makedirs(out := os.path.join(self.folder, f"b{self.number}"))
        return out

    def save(self, *children):
        """The summary of a build of these parts."""
        return worker.save(*parts_of([(group("M", *children), "M", None)]), self.folder, self.out(), self.number)

    def found(self, *children):
        """{name: (ok, text, refs)} of a build of these parts."""
        found = self.save(*children)["requirements"]
        self.assertEqual(len({one["name"] for one in found}), len(found), found)
        return {one["name"]: (one["ok"], one["text"], one["refs"]) for one in found}

    def one(self, *children):
        [found] = self.found(*children).values()
        return found

    def model(self):
        with open(os.path.join(self.folder, f"b{self.number}", "model.json"), "rb") as f:
            return f.read()

    def script(self, **files):
        """The answer of the worker to a build of main.py, among these files."""
        for name, text in files.items():
            with open(os.path.join(self.folder, f"{name}.py"), "w", encoding="utf-8") as f:
                f.write(text)
        out = self.out()
        with mock.patch.dict(sys.modules):
            del sys.modules["require"], sys.modules["motion"]  # a worker has not loaded them
            clean = worker.Clean()
            try:
                reply = worker.build({"path": os.path.join(self.folder, "main.py"), "out": out, "data": self.folder,
                                      "log": os.path.join(out, "log.txt"), "id": self.number, "materials": False})
            finally:
                clean.restore()
        self.assertNotIn("error", reply)
        return reply["summary"]


class Gaps(Case):
    def blocks(self, far, need=5, turn=b.Pos(0, 0, 0)):
        one = require(part(turn * box(0, 0, 0, 10, 10, 10), "A"), "Clear", gap=need, to="B")
        return self.one(one, part(turn * box(10 + far, 0, 0, 10, 10, 10), "B"))

    def test_flat_blocks_at_the_limit(self):
        for turn in (b.Pos(0, 0, 0), b.Pos(300, -40, 9) * b.Rot(17, 23, 31)):
            self.assertEqual(self.blocks(5, turn=turn), (True, "5 mm between A and B, at least 5", ["M/A", "M/B"]))
            self.assertEqual(self.blocks(4.99, turn=turn), (False, "4.99 mm between A and B, at least 5", ["M/A", "M/B"]))
        self.assertEqual(self.blocks(0)[:2], (False, "0 mm between A and B, at least 5"))
        self.assertEqual(self.blocks(80), (True, "nothing nearer than 5 mm", ["M/A"]))
        self.assertEqual(self.blocks(0, need=0.01)[:2], (False, "0 mm between A and B, at least 0.01"))  # the smallest there is

    def test_one_inside_the_other(self):
        for inner in (box(20, 20, 20, 2, 2, 2), b.Pos(25, 25, 25) * b.Sphere(3)):
            outer = part(box(0, 0, 0, 50, 50, 50), "Outer")
            for a, other in ((outer, part(inner, "Inner")), (part(inner, "Inner"), outer)):
                ok, text, _ = self.one(require(a, "Clear", gap=5, to=other.label), other)
                self.assertIs(ok, False)
                self.assertRegex(text, "^0( ± [0-9.]+)? mm between")
                a._required = []

    def test_a_pin_in_a_bore_is_never_wrong(self):
        """By fractions of what the mesh is off. None is left out only where the meshes cut into each other."""
        answers = {True: 0, False: 0, None: 0}
        for holes in (0, 72):
            ring = rod(40, 0, 10) - rod(5, 0, 10)
            for i in range(holes):
                ring -= b.Rot(0, 0, i * 5) * rod(1, 0, 10, 30)
            for clear in (0.004, 0.02, 0.1, 0.3, 1):
                pin = b.Rot(0, 0, 4) * rod(5 - clear, -5, 15)  # the corners of its mesh between those of the ring's
                for off in (-0.3, -0.05, -0.01, 0, 0.01, 0.05, 0.3):
                    if clear + off < 0.01:
                        continue
                    ok, text, _ = self.one(require(part(pin, "Pin"), "Clear", gap=clear + off, to="Ring"), part(ring, "Ring"))
                    with self.subTest(holes=holes, clear=clear, off=off, text=text):
                        self.assertIn(ok, (off <= 0, None) if holes else (off <= 0,))
                        self.assertTrue(ok is not None or "±" in text)
                    answers[ok] += 1
                    pin._required = []
        self.assertGreater(min(answers.values()), 1, answers)

    def test_without_a_name_what_touches_is_left_out(self):
        arm = lambda: require(group("Arm", part(box(0, 0, 0, 10, 10, 10), "Bar"), part(box(0, 0, 15, 10, 10, 10), "Cap")), "Room", gap=2)
        mount, far = part(box(-10, 0, 0, 10, 10, 10), "Mount"), part(box(0, 20, 0, 10, 10, 10), "Far")
        self.assertEqual(self.one(arm(), mount, far), (True, "nothing nearer than 2 mm, without the 1 that touches it as built", ["M/Arm"]))
        near = part(box(11, 0, 0, 10, 10, 10), "Near")
        ok, text, refs = self.one(arm(), mount, far, near)
        self.assertEqual((ok, refs), (False, ["M/Arm/Bar", "M/Near"]))
        self.assertIn("1 mm between Bar and Near, at least 2", text)

    def test_what_touches_only_in_the_pose_is_no_mount(self):
        bar = lambda: hinge(part(box(0, -5, -5, 100, 10, 10), "Bar"), b.Axis.Z, "Turn")
        pin, post = part(rod(3, 5, 20), "Pin"), part(b.Pos(0, 80) * rod(5, -20, 20), "Post")
        for pose, ok in ({}, True), ({"Turn": 90}, False), ({"Turn": -90}, True):
            one = self.one(require(bar(), "Room", gap=2, pose=pose), pin, post)
            self.assertIs(one[0], ok, one)
            self.assertIn("without the 1 that touches it", one[1])

    def test_what_touches_and_cuts_deeper_in_the_pose_is_not_kept(self):
        """The bar rests on the foot of the frame, and turns into its post."""
        bar = lambda angle: require(hinge(part(box(0, -5, -5, 100, 10, 10), "Bar"), b.Axis.Z, "Turn"), "Room", gap=2, pose={"Turn": angle})
        frame = lambda top: part(box(20, -5, -20, 10, 10, 20 + top) + box(-10, 5, -20, 40, 75, 5) + box(-10, 70, -20, 20, 20, 40), "Frame")
        cut = "Bar and Frame touch as built, and in this pose they cut "
        for top, angle, ok, text in ((-5, 90, False, f"{cut}into each other"), (-4, 90, None, f"{cut}deeper into each other"),
                                     (-5, -90, True, "nothing nearer than 2 mm, without the 1 that touches it as built"),
                                     (-4, 0, True, "nothing nearer than 2 mm, without the 1 that touches it as built")):
            self.assertEqual(self.one(bar(angle), frame(top)), (ok, text, ["M/Bar"] if ok else ["M/Bar", "M/Frame"]))
        pressed = require(hinge(part(rod(10, 0, 30), "Shaft"), b.Axis.Z, "Turn"), "Room", gap=2, pose={"Turn": 37})
        self.assertIs(self.one(pressed, part(box(-20, -20, 5, 40, 40, 20) - rod(9.7, 0, 30), "Hub"))[0], True)  # as deep as it was

    def test_a_surface_and_a_line_are_measured_exactly(self):
        sheet = lambda z: part(b.Pos(5, 5, z) * b.Rectangle(4, 4).face(), "Sheet")
        block = lambda **more: require(part(box(0, 0, 0, 10, 10, 10), "A"), "Room", gap=5, **more)
        self.assertEqual(self.one(block(to="Sheet"), sheet(12)), (False, "2 mm between A and Sheet, at least 5", ["M/A", "M/Sheet"]))
        self.assertEqual(self.one(block(to="Sheet"), sheet(5))[:2], (False, "0 mm between A and Sheet, at least 5"))  # inside
        self.assertEqual(self.one(block(), sheet(14), part(box(11, 0, 0, 5, 5, 5), "C")), (False, "1 mm between A and C, at least 5", ["M/A", "M/C"]))
        lined = lambda *ends: part(b.Compound([box(0, 0, 0, 10, 10, 10).solid(), b.Edge.make_line(*ends)]), "Lined")
        for ends, far in (((10, 5, 5), (30, 5, 5)), 1), (((40, 5, 5), (45, 5, 5)), 0):  # the second wholly inside
            one = require(lined(*ends), "Line", gap=5, to="B")
            self.assertEqual(self.one(one, part(box(31, 0, 0, 20, 10, 10), "B"))[:2], (False, f"{far} mm between Lined and B, at least 5"))

    def test_a_pair_that_fails_hides_no_broken_one(self):
        measured = cad_require.measured

        def some(build, x, y, *more):
            if "M/Odd" in (x, y):
                raise RuntimeError("the kernel gave up")
            return measured(build, x, y, *more)

        a, odd, c = (lambda: require(part(box(0, 0, 0, 10, 10, 10), "A"), "Room", gap=5)), part(box(0, 0, 10.5, 10, 10, 10), "Odd"), part(box(11, 0, 0, 5, 5, 5), "C")
        with mock.patch.object(cad_require, "measured", some):
            self.assertEqual(self.one(a(), odd, c)[:2], (False, "1 mm between A and C, at least 5"))
            self.assertEqual(self.one(a(), odd)[:2], (None, "the kernel gave up"))

    def test_what_may_touch_is_not_known(self):
        ring = rod(40, 0, 10) - rod(5, 0, 10)
        for i in range(72):
            ring -= b.Rot(0, 0, i * 5) * rod(1, 0, 10, 30)
        for radius, want in (5, True), (4.996, None):
            ok, text, _ = self.one(require(part(b.Rot(0, 0, 4) * rod(radius, -5, 15), "Pin"), "Room", gap=2), part(ring, "Ring"))
            self.assertIs(ok, want, text)
            self.assertRegex(text, "without the 1 that touches it" if want else "^0 ± 0.1[0-9]* mm between Pin and Ring, at least 2, unless they are meant to touch$")

    def test_who_is_meant(self):
        """A label of an assembly, each of several copies, and nobody."""
        block = lambda: require(part(box(0, 0, 0, 10, 10, 10), "A"), "Clear", gap=5, to="Leg")
        legs = [group("Leg", part(box(x, 0, 0, 5, 5, 5), "Foot")) for x in (30, 12)]
        self.assertEqual(self.one(block(), *legs), (False, "2 mm between A and Foot, at least 5", ["M/A", "M/Leg~2/Foot"]))
        self.assertEqual(self.one(block(), part(box(12, 0, 0, 5, 5, 5), "Legs")), (None, "There is no part called Leg outside of it.", ["M/A"]))
        deep = part(box(12, 0, 0, 5, 5, 5), "Foot")
        for i in range(6):  # its ref loses its first levels
            deep = group(f"{i}" * 70, deep)
        self.assertIs(self.one(block(), group("Leg", deep))[0], False)
        for label, to in ("Screw #2", "Screw #2"), ("Left / right", "Left / right"), ("Tube 1/2 in", "Tube 1_2 in"), ("F" * 90, "F" * 90):
            one = require(part(box(0, 0, 0, 10, 10, 10), "A"), "Clear", gap=5, to=to)
            self.assertIs(self.one(one, part(box(12, 0, 0, 5, 5, 5), label))[0], False, label)
        one = require(part(box(0, 0, 0, 10, 10, 10), "A"), "Clear", gap=5, to="Leg/Foot")
        self.assertIs(self.one(one, *legs)[0], False)
        self.assertEqual(self.one(require(part(box(0, 0, 0, 1, 1, 1), "A"), "Room", gap=5))[:2], (None, "There is nothing outside of it."))
        found = self.one(require(part(box(0, 0, 0, 1, 1, 1), "A"), "Room", gap=0.04), part(box(5, 0, 0, 1, 1, 1), "B"))
        self.assertIs(found[0], None, found)


class Sizes(Case):
    def arm(self, shape, limit, angle=30):
        arm = hinge(part(b.Pos(0, 0, 50) * shape, "Arm"), b.Axis((0, 0, 50), (0, -1, 0)), "Shoulder", limits=(0, 90))
        return self.found(require(arm, "Height", size=(None, None, limit), pose={"Shoulder": angle}))["Height"]

    def test_an_arm_of_known_height(self):
        bar = box(0, -5, -5, 100, 10, 10)
        high = 100 * math.sin(math.radians(30)) + 10 * math.cos(math.radians(30))
        self.assertEqual(self.arm(bar, high), (True, "Z 58.66 mm, at most 58.66", ["M/Arm"]))
        self.assertEqual(self.arm(bar, 58.65)[:2], (False, "Z 58.66 mm, at most 58.65"))
        self.assertIs(self.arm(bar, 100, 90)[0], True)
        self.assertIs(self.arm(bar, 99.99, 90)[0], False)
        found = self.one(require(part(bar, "Bar"), "Box", size=(100, 9, None)))
        self.assertEqual(found[:2], (False, "X 100 mm, at most 100, Y 10 mm, at most 9"))

    def test_a_round_arm_is_never_wrong(self):
        rounded = b.Rot(0, 90) * rod(20, 0, 300)
        known = 0
        for angle in (30, 41, 77):
            high = 300 * math.sin(math.radians(angle)) + 40 * math.cos(math.radians(angle))
            for off in (-1, -0.2, -0.01, 0, 0.01, 0.2, 1):
                ok, text, _ = self.arm(rounded, high + off, angle)
                with self.subTest(angle=angle, off=off, text=text):
                    self.assertIn(ok, (off >= 0, None))
                    self.assertIn("±", text)
                known += ok is not None
        self.assertGreaterEqual(known, 6)

    def test_the_box_of_a_free_surface_holds_it(self):
        outline = b.make_face(b.Spline((0, 0), (30, 12), (55, -5), (40, 40), (10, 35), (0, 0)))
        for shape in b.extrude(outline, 8), b.loft([b.Rectangle(40, 20).face(), (b.Pos(0, 0, 30) * b.Circle(15)).face()]):
            low, high = self.save(part(shape, "A"))["bbox"]
            for face in shape.faces():
                if face.geom_type != b.GeomType.PLANE:
                    for n in range(3600):
                        point = face.position_at(n % 60 / 59, n // 60 / 59)
                        self.assertTrue(all(p - 0.001 <= v <= q + 0.001 for p, v, q in zip(low, point, high)), (low, point, high))

    def test_each_copy_moves_its_own_joint(self):
        def arm():
            arm = hinge(part(box(0, -5, -5, 100, 10, 10), "Arm"), b.Axis((0, 0, 0), (0, -1, 0)), "Shoulder")
            require(arm, "Height", size=(None, None, 50), pose={"Shoulder": 90})
            return require(arm, "Clear of the shelf", gap=5, to="Shelf", pose={"Shoulder": 90})

        arms = [arm().moved(b.Location((0, y, 0))) for y in (0, 200, 400)]
        found = self.save(*arms, part(box(-20, 180, 98, 40, 40, 10), "Shelf"))["requirements"]
        self.assertEqual([(one["name"], one["ref"], one["ok"], one["pose"]) for one in found], [
            ("Height", "M/Arm", False, {"Shoulder": 90}), ("Height", "M/Arm~2", False, {"Shoulder~2": 90}), ("Height", "M/Arm~3", False, {"Shoulder~3": 90}),
            ("Clear of the shelf", "M/Arm", True, {"Shoulder": 90}), ("Clear of the shelf", "M/Arm~2", False, {"Shoulder~2": 90}),
            ("Clear of the shelf", "M/Arm~3", True, {"Shoulder~3": 90})])

    def test_a_numbered_joint_is_one_of_the_whole_model(self):
        def hand():
            fingers = [hinge(part(box(0, y, -5, 100, 10, 10), "Finger"), b.Axis((0, y, 0), (0, -1, 0)), "Bend") for y in (0, 20)]
            return require(group("Hand", *fingers), "Height", size=(None, None, 50), pose={"Bend": 0, "Bend~2": 90})

        self.assertEqual(self.one(hand()), (False, "Z 105 mm, at most 50", ["M/Hand"]))
        found = self.save(hand(), hand().moved(b.Location((0, 200, 0))))["requirements"]
        self.assertEqual([one["ok"] for one in found], [None, None])
        self.assertIn("Bend~2 in its pose is one joint of the whole model, and 2 parts have this requirement.", found[1]["text"])

    def test_a_numbered_joint_leaves_the_others_to_the_closest(self):
        def arm(y):
            finger = hinge(part(box(100, y, -5, 20, 10, 10), "Finger"), b.Axis((100, y, 0), (0, -1, 0)), "Finger")
            return hinge(group("Arm", part(box(0, y - 20, -5, 100, 10, 10), "Bar"), finger), b.Axis((0, y, 0), (0, -1, 0)), "Shoulder")

        right = require(arm(200), "Height", size=(None, None, 50), pose={"Shoulder": 90, "Finger~2": 30})
        [found] = self.save(arm(0), right)["requirements"]
        self.assertEqual((found["ok"], found["pose"]), (False, {"Shoulder~2": 90, "Finger~2": 30}), found["text"])

    def test_an_arm_that_lost_its_joint_is_not_known(self):
        bar = lambda y: part(box(0, y - 5, -5, 100, 10, 10), "Arm")
        whole = hinge(bar(0), b.Axis((0, 0, 0), (0, -1, 0)), "Shoulder")
        lost = require(bar(200), "Height", size=(None, None, 50), pose={"Shoulder": 90})
        require(lost, "Clear", gap=5, to="Shelf", pose={"Shoulder": 90})
        found = self.found(whole, lost, part(box(-20, 180, 98, 40, 40, 10), "Shelf"))
        for name in ("Height", "Clear"):
            self.assertIsNone(found[name][0], found[name][1])
            self.assertIn("Shoulder in its pose moves no part", found[name][1])

    def test_the_pose_does_not_stay(self):
        def arm():
            return hinge(part(box(0, -5, -5, 100, 10, 10), "Arm"), b.Axis((0, 0, 0), (0, -1, 0)), "Shoulder")

        plain = self.save(arm())
        before = self.model()
        posed = require(require(arm(), "Up", size=(None, None, 200), pose={"Shoulder": 90}), "Down", size=(None, None, 200))
        posed = require(posed, "Away", gap=1, pose={"Shoulder": 90})
        self.number -= 1
        os.rename(os.path.join(self.folder, "b1"), os.path.join(self.folder, "old"))
        summary = self.save(posed)
        self.assertEqual(self.model(), before)
        found = {one["name"]: one for one in summary.pop("requirements")}
        self.assertEqual(summary, plain)
        self.assertEqual([found[name]["text"] for name in ("Up", "Down")], ["Z 100 mm, at most 200", "Z 10 mm, at most 200"])
        self.assertEqual([found[name]["pose"] for name in ("Up", "Down")], [{"Shoulder": 90}, {}])


class NotKnown(Case):
    def test_a_wrong_name_leaves_the_model_and_the_others(self):
        arm = hinge(part(box(0, 0, 0, 10, 10, 10), "Arm"), b.Axis.Z, "Turn", limits=(0, 90))
        for name, more in (("Gone", {"size": (20, None, None), "pose": {"Elbow": 5}}), ("Past", {"size": (20, None, None), "pose": {"Turn": 91}}),
                           ("No part", {"gap": 5, "to": "Frame"}), ("Here", {"size": (10, 10, 10)})):
            require(arm, name, **more)
        summary = self.save(arm, part(box(50, 0, 0, 1, 1, 1), "Post"))
        self.assertEqual(summary["parts"], 2)
        found = {one["name"]: (one["ok"], one["text"], one["pose"]) for one in summary["requirements"]}
        self.assertEqual(found, {
            "Gone": (None, "There is no joint Elbow. The joints: Turn.", {}), "Past": (None, "Turn goes from 0 to 90, not to 91.", {}),
            "No part": (None, "There is no part called Frame outside of it.", {}),
            "Here": (True, "X 10 mm, at most 10, Y 10 mm, at most 10, Z 10 mm, at most 10", {})})

    def test_a_name_used_twice(self):
        a, c = part(box(0, 0, 0, 10, 10, 10), "A"), part(box(50, 0, 0, 10, 10, 10), "C")
        require(a, "Height", size=(None, None, 20)), require(c, " height ", size=(None, None, 30)), require(a, "Other", value=1, least=0)
        require(c, "Mass", mass=5), require(a, "mass", value=1, least=0)
        found = self.save(a, c)["requirements"]
        self.assertEqual(sorted((one["name"], one["ok"], one["text"]) for one in found), [
            ("Height", None, "M/A: Another requirement has this name too."), ("Other", True, "1, at least 0"),
            ("height", None, "M/C: Another requirement has this name too."), ("mass", None, "M/A: Another requirement has this name too.")])

    def test_values(self):
        least = lambda v, **more: self.one(require(part(b.Box(1, 1, 1), "A"), "Reduction", value=v, **more))[:2]
        self.assertEqual(least(54 / 18 * 3, least=9), (True, "9, at least 9"))
        self.assertEqual(least(0.1 + 0.2, most=0.3), (True, "0.3, at most 0.3"))
        self.assertEqual(least(8.99999999, least=9), (False, "8.99999999, at least 9"))
        self.assertEqual(least(5, least=1, most=4), (False, "5, at least 1, at most 4"))
        self.assertEqual(least(-3, least=-4, most=0), (True, "-3, at least -4, at most 0"))
        for v in (math.nan, math.inf, -math.inf):
            self.assertEqual(least(v, least=-1, most=1), (None, f"The value is not a finite number: {v}."))

    def test_a_call_that_says_nothing_is_refused(self):
        a = b.Box(1, 1, 1)
        for more in ({}, {"size": (1, 1, 1), "gap": 1}, {"gap": 1, "least": 2}, {"value": 3}, {"mass": 1, "pose": {"A": 1}}, {"size": 5},
                     {"size": (1, 1)}, {"size": (None, None, None)}, {"size": (math.nan, 1, 1)}, {"gap": 0}, {"gap": 0.009}, {"gap": -5}, {"gap": math.inf}, {"gap": 1, "to": a},
                     {"gap": 1, "pose": 90}, {"gap": 1, "pose": ["A", 90]},
                     {"mass": -1}, {"mass": True}, {"value": "9", "least": 1}, {"value": 9, "least": math.nan}, {"gap": 1, "pose": {"A": math.nan}}):
            self.assertRaisesRegex(ValueError, "^Name: ", require, a, "Name", **more)
        self.assertRaisesRegex(ValueError, "needs a name", require, a, "  ", gap=1)
        with b.BuildPart() as builder:
            b.Box(1, 1, 1)
        self.assertRaisesRegex(ValueError, "not a BuildPart", require, builder, "Name", gap=1)
        self.assertEqual((getattr(a, "_required", None), getattr(a, "max_mass", None)), (None, None))

    def test_anything_that_fails_is_not_known(self):
        a, c = require(part(box(0, 0, 0, 1, 1, 1), "A"), "Clear", gap=5, to="C"), part(box(3, 0, 0, 1, 1, 1), "C")
        with mock.patch.object(cad_require, "measured", side_effect=RuntimeError("the kernel gave up")):
            self.assertEqual(self.one(a, c)[:2], (None, "the kernel gave up"))


class Carried(Case):
    def test_a_named_mass_is_a_mass_limit(self):
        arm = require(part(box(0, 0, 0, 10, 10, 10), "Arm"), "Arm mass", mass=2.5)
        self.assertEqual(arm.max_mass, 2.5)
        self.assertNotIn("requirements", self.save(arm))
        self.assertEqual(json.loads(self.model())["limits"], [{"ref": "M/Arm", "max": 2500, "name": "Arm mass"}])
        arm.max_mass = 3  # a limit that the name was not given for
        self.assertEqual(self.one(arm)[:2], (None, "A later mass limit on the same part took its place."))
        self.assertEqual(json.loads(self.model())["limits"], [{"ref": "M/Arm", "max": 3000}])

    def test_copies_keep_theirs_and_a_boolean_loses_it(self):
        leg = require(part(box(0, 0, 0, 10, 10, 10), "Leg"), "Clear", gap=5, to="Post")
        post = part(box(42, 0, 0, 10, 10, 10), "Post")
        found = self.save(leg, leg.moved(b.Location((30, 0, 0))), post)["requirements"]
        self.assertEqual([(one["ref"], one["ok"], one["text"]) for one in found], [
            ("M/Leg", True, "M/Leg: nothing nearer than 5 mm"), ("M/Leg~2", False, "M/Leg~2: 2 mm between Leg~2 and Post, at least 5")])
        self.assertNotIn("requirements", self.save(part(leg - rod(1, -5, 20, 5, 5), "Leg"), post))

    def test_what_a_later_cut_loses_is_not_known_from_the_first_build_on(self):
        arm = """from build123d import *
from keep import kept
from require import require

@kept
def bar():
    return require(Box(100, 10, 10), "Length", size=(100, None, None))

@kept
def cut():
    return require(Box(10, 10, 10), "Width", size=(100, None, None)) - Box(1, 1, 20)
"""
        main = """from build123d import *
from arm import bar, cut
from require import require
block = require(require(require(Box(9, 9, 9), "Clear", gap=5), "Mass", mass=1), "Still there", value=1, least=0) - Box(1, 1, 20)
post = require(require(Pos(50) * Box(1, 1, 1), "Post mass", mass=1), "still  THERE", value=1, least=0)
result = Compound(label="M", children=[block, post, Pos(0, 50) * (bar() - Box(1, 1, 20)), Pos(0, 80) * cut()])
"""
        for _ in range(2):  # the second time `bar` is not called again
            found = self.script(arm=arm, main=main)["requirements"]
            self.assertEqual({one["name"]: (one["ok"], one["ref"], one["refs"]) for one in found}, {
                "still THERE": (True, "M/part~2", ["M/part~2"]), **{name: (None, "", []) for name in ("Length", "Width", "Clear", "Mass")}})
            self.assertIn("call require last", found[-1]["text"])
        self.assertNotIn("requirements", self.script(arm=arm, main="from build123d import *\nfrom arm import bar\nresult = Box(1, 1, 1)\n"))

    def test_kept_parts_and_an_assembly_in_another_file(self):
        arm = """from build123d import *
from keep import kept
from require import require

@kept
def bar():
    return require(Box(100, 10, 10), "Length", size=(100, None, None))

def arm():
    part = bar()
    part.label = "Bar"
    return require(Compound(label="Arm", children=[part]), "Arm height", size=(None, None, 9))
"""
        main = "from build123d import *\nfrom arm import arm\nresult = Compound(label='M', children=[arm(), arm().moved(Location((0, 50, 0)))])\n"
        for _ in range(2):  # the second time from what was kept
            found = self.script(arm=arm, main=main)["requirements"]
            self.assertEqual(sorted((one["name"], one["ref"], one["ok"]) for one in found), [
                ("Arm height", "M/Arm", False), ("Arm height", "M/Arm~2", False),
                ("Length", "M/Arm/Bar", True), ("Length", "M/Arm~2/Bar", True)])

    def test_a_script_has_its_own_module_of_that_name(self):
        main = "from build123d import *\nfrom require import require\nresult = Box(require(), 1, 1)\n"
        summary = self.script(require="def require():\n    return 7\n", main=main)
        self.assertEqual((round(summary["volume"], 6), "requirements" in summary), (7, False))


class Cost(Case):
    def test_without_any_nothing_is_done(self):
        with mock.patch.object(worker, "judged", side_effect=AssertionError("measured")):
            summary = self.save(part(box(0, 0, 0, 1, 1, 1), "A"), part(box(3, 0, 0, 1, 1, 1), "B"))
        self.assertEqual(list(summary), ["parts", "volume", "area", "bbox", "warnings"])
        model = json.loads(self.model())
        self.assertEqual((list(model), list(model["parts"][0])), (["id", "parts", "joints", "limits"],
                         ["ref", "label", "mesh", "matrix", "bbox", "center", "color", "material", "density"]))

    def test_2500_parts_in_the_time_there_is(self):
        shapes = modules()
        out = self.out()
        worker.save([(ref, ref, None, (None, None), shape.wrapped, {}) for ref, shape in shapes.items()], [], [], [], self.folder, out, self.number)
        build, refs = Build(self.folder, self.number), list(shapes)
        required = [{"name": name, "gap": 2, "ref": name, "refs": [ref for ref in refs if ref.endswith(f"/{name}")]} for name in ("p0", "p1", "p2", "p24")]
        required += [{"name": "Size", "size": [None, None, 60], "ref": "All", "refs": refs}]
        self.assertEqual([one["text"] for one in judged(build, required, seconds=-1)], ["No time left in this build."] * 5)
        start = time.monotonic()
        found = judged(build, required)
        took = time.monotonic() - start
        print(f"\n2,500 parts: {took:.1f} s, {[one['text'] for one in found]}")
        self.assertLess(took, 8)  # 3 s, and what the boxes and the last pair take
        whole = judged(build, required, seconds=600)
        self.assertNotIn("No time", str(whole))
        for one, right in zip(found, whole):  # what there was no time for is not known, and never wrong
            self.assertIn(one["ok"], (right["ok"], None))
        with mock.patch.object(cad_require, "measured", side_effect=AssertionError("measured again")):
            self.assertEqual(judged(build, required, seconds=600), whole)


if __name__ == "__main__":
    unittest.main()
