"""Joints and what collides on the way, on machines with a known answer. Run: python server/test_motion.py"""
import math
import os
import sys
import tempfile
import time
import unittest

import build123d as b
import numpy as np

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import worker
from cad_check import check
from cad_motion import Joints, harmless, pairs_of, period, sweep
from cad_query import Build, run
from cad_script import parts_of
from motion import hinge, slide

worker.send = lambda message: None  # its progress lines
LOW = (b.Align.MIN, b.Align.CENTER, b.Align.CENTER)


def part(shape, label):
    shape.label = label
    return shape


def joints_in(root):
    parts, joints, *_ = parts_of([(root, "Model", None)])
    return Joints(joints, {ref: extra for ref, *_, extra in parts})


class Motion(unittest.TestCase):
    def machine(self, root):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.makedirs(os.path.join(folder.name, "mesh"))
        os.makedirs(out := os.path.join(folder.name, "b1"))
        worker.save(*parts_of([(root, "Model", None)]), folder.name, out, 1)
        return Build(folder.name, 1)

    def swept(self, root):
        found = sweep(self.machine(root), {}, 120)
        self.assertEqual(found["left"], 0)
        return found["motion"]

    def test_an_arm_of_two_links(self):
        fore = hinge(b.Compound(label="Fore", children=[part(b.Pos(100) * b.Box(100, 10, 10, align=LOW), "Bar")]),
                     b.Axis((100, 0, 0), (0, 0, 1)), "Elbow")
        upper = hinge(b.Compound(label="Upper", children=[part(b.Box(100, 10, 10, align=LOW), "Bar"), fore]), b.Axis.Z, "Shoulder", limits=(-90, 90))
        root = b.Pos(0, 0, 50) * b.Compound(label="Arm", children=[upper])
        joints = joints_in(root)
        self.assertEqual(joints.body["Arm/Upper/Fore/Bar"], "Elbow")
        tip = joints.matrix("Elbow", {"Shoulder": 90, "Elbow": -90}) @ [200, 0, 50, 1]
        np.testing.assert_allclose(tip[:3], [100, 100, 50], atol=1e-9)
        self.assertAlmostEqual(joints.all["Elbow"]["point"][2], 50)  # the axis went along with the whole arm

    def test_gears_and_racks_follow(self):
        parts = [part(b.Pos(30 * i) * b.Cylinder(5, 5), n) for i, n in enumerate("ABC")]
        hinge(parts[0], b.Axis.Z, "Motor")
        hinge(parts[1], b.Axis((30, 0, 0), (0, 0, 1)), "Gear", follows=("Motor", -0.5))
        slide(parts[2], b.Axis.X, "Rack", follows=("Gear", 0.2))
        joints = joints_in(b.Compound(label="M", children=parts))
        self.assertAlmostEqual(joints.matrix("Rack", {"Motor": 100})[0, 3], -10)

    def test_equal_legs_keep_to_themselves(self):
        def leg(x):
            shin = hinge(part(b.Pos(x, 0, -20) * b.Box(5, 5, 20), "Shin"), b.Axis((x, 0, -10), (0, 1, 0)), "Knee", follows=("Hip", 2))
            return hinge(b.Compound(label="Leg", children=[part(b.Pos(x) * b.Box(5, 5, 20), "Thigh"), shin]), b.Axis((x, 0, 0), (0, 1, 0)), "Hip")
        listed = joints_in(b.Compound(label="M", children=[leg(0), leg(50)])).all
        self.assertEqual((listed["Knee"]["follows"][0], listed["Knee~2"]["follows"][0], listed["Knee~2"]["on"]), ("Hip", "Hip~2", "Hip~2"))

    def test_a_run_in_another_pose(self):
        arm = hinge(part(b.Box(100, 10, 10, align=LOW), "Bar"), b.Axis.Z, "Turn", limits=(0, 90))
        build = self.machine(b.Compound(label="M", children=[arm, part(b.Pos(0, 150) * b.Box(10, 10, 10), "Stop")]))
        code = """
print(round(measure("M/Bar", "M/Stop")["distance"], 6))
pose({"Turn": 90})
print(round(measure("M/Bar", "M/Stop")["distance"], 6), [round(v, 6) for v in info["M/Bar"]["bbox"][1]])
print(round(parts["M/Bar"].bounding_box().max.Y, 6))
pose({"Turn": 91})"""
        log = os.path.join(build.data, "log.txt")
        ran = run({"data": build.data, "build": 1, "code": code, "log": log, "folder": os.getcwd(), "script": False})
        self.assertIn("Turn goes from 0 to 90, not to 91", ran["ran"])
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read().split("\n")[:3], ["140.0", "45.0 [5.0, 100.0, 5.0]", "100.0"])

    def test_what_cannot_be(self):
        box = lambda n: part(b.Box(1, 1, 1), n)
        for limits in ((10, 20), (5, -5), (0, 0)):
            with self.assertRaises(ValueError):
                hinge(box("A"), b.Axis.Z, "A", limits=limits)
        for follows, on in ((("Nothing", 1), None), (None, "Nothing"), (("B", 1), None)):
            pair = [hinge(box("A"), b.Axis.Z, "A", follows=follows, on=on), hinge(box("B"), b.Axis.Z, "B", follows=("A", 1))]
            with self.assertRaises(ValueError):
                joints_in(b.Compound(label="M", children=pair))

    def test_a_bar_meets_a_post(self):
        """A bar 10 wide turns about Z; a post of radius 5 stands at 90 degrees, 80 out."""
        bar = hinge(part(b.Box(100, 10, 10, align=LOW), "Bar"), b.Axis.Z, "Turn", limits=(0, 180))
        post = part(b.Pos(0, 80) * b.Cylinder(5, 40), "Post")
        drum = hinge(part(b.Pos(0, 0, 20) * b.Cylinder(5, 5), "Drum"), b.Axis.Z, "Drum", follows=("Turn", 2))
        lift = slide(part(b.Pos(0, -50) * b.Box(5, 5, 5), "Lift"), b.Axis.Z, "Lift", limits=(0, 20))
        hit, = self.swept(b.Compound(label="M", children=[bar, post, drum, lift]))
        half = math.degrees(math.asin(10 / 80))  # the bar's side touches the post when its axis is 5 + 5 away
        self.assertAlmostEqual(hit["from"], 90 - half, delta=1.6)
        self.assertAlmostEqual(hit["to"], 90 + half, delta=1.6)
        self.assertGreater(hit["from"], 90 - half - 0.01)  # never before they touch
        self.assertEqual((hit["joint"], {hit["a"], hit["b"]}), ("Turn", {"M/Bar", "M/Post"}))

    def test_a_carriage_stops_short_of_its_end(self):
        block = lambda x, n: part(b.Pos(x) * b.Box(20, 20, 20), n)
        for travel, hits in ((79, 0), (90, 1)):
            root = b.Compound(label="M", children=[slide(block(0, "Carriage"), b.Axis.X, "Lift", limits=(0, travel)), block(100, "Stop")])
            self.assertEqual(len(self.swept(root)), hits, travel)

    def test_bearings_and_carried_parts_do_not_collide(self):
        ring = b.Cylinder(20, 10) - b.Cylinder(10, 10)
        shaft = b.Compound(label="Shaft", children=[part(b.Cylinder(10, 60), "Rod"), part(b.Pos(0, 0, 25) * (b.Cylinder(30, 5) - b.Cylinder(10, 5)), "Wheel")])
        root = b.Compound(label="M", children=[hinge(shaft, b.Axis.Z, "Spin"), part(ring, "Ring")])
        self.assertEqual(self.swept(root), [])

    def test_joints_inside_an_assembly_of_open_builds(self):
        """It comes in one piece, but what moves in it can still collide."""
        from bd_warehouse.open_builds import LockCollar
        collar = LockCollar("8mm")  # a ring with a radius of 7 from Z = 0 up
        stop = slide(part(b.Pos(5.5, 0, -5) * b.Box(2, 2, 4), "Stop"), b.Axis.Z, "Lift", limits=(0, 6))
        collar.children = [*collar.children, stop]
        hit, = self.swept(b.Compound(label="M", children=[collar]))
        self.assertEqual({hit["a"], hit["b"]}, {"M/LockCollar8mm/Stop", "M/LockCollar8mm/Collar"})
        self.assertAlmostEqual(hit["from"], 3, delta=1)

    def test_the_shaft_of_a_stepper_motor_turns_in_its_body(self):
        from bd_warehouse.open_builds import StepperMotor
        motor = StepperMotor("Nema17")
        hinge(motor.children[1], b.Axis.Z, "Spin")
        root = b.Compound(label="M", children=[motor])
        self.assertEqual(self.swept(root), [])
        found = check({"data": self.machine(root).data, "build": 1, "seconds": 120, "limits": {}})
        self.assertEqual([o for o in found["overlaps"] if o["kind"] == "overlap"], [])

    def test_what_overlaps_as_built_is_not_told_twice(self):
        root = b.Compound(label="M", children=[hinge(part(b.Box(100, 10, 10, align=LOW), "Bar"), b.Axis.Z, "Turn", limits=(-20, 20)),
                                              part(b.Pos(80) * b.Cylinder(3, 40), "Pin")])
        self.assertEqual(self.swept(root), [])

    def test_a_part_that_is_no_closed_solid_is_named(self):
        """A bar that swings through a post, alone and with a sheet in the same part."""
        bar, sheet = b.Box(100, 10, 10, align=LOW), b.Pos(50, 0, 30) * b.Face.make_rect(20, 5)
        for shape, hits, unclosed in ((bar, 1, []), (b.Compound([bar, sheet]), 0, ["M/Bar"])):
            build = self.machine(b.Compound(label="M", children=[
                hinge(part(shape, "Bar"), b.Axis.Z, "Turn", limits=(0, 90)), part(b.Pos(50, 50) * b.Cylinder(3, 40), "Post"),
                part(b.Edge.make_line((0, 60, 0), (0, 80, 0)), "Line")]))
            for _ in range(2):  # the second time from the kept answers
                found = check({"data": build.data, "build": 1, "seconds": 120, "limits": {}})
                self.assertEqual((found["left"], len(found["motion"]), found["unclosed"]), (0, hits, unclosed), found)

    def test_what_a_turn_cannot_change(self):
        """`harmless` may say yes only where no angle makes the two collide."""
        rod, bore = b.Cylinder(10, 60), b.Box(40, 40, 10) - b.Cylinder(10.2, 10)
        flat = b.Pos(18) * b.Box(20, 40, 80)  # what it cuts off leaves a flat 8 from the axis
        key = b.Pos(10) * b.Box(4, 3, 10)
        for what, turning, still, yes in (
                ("a shaft with a flat in a round bore", rod - flat, bore, True),
                ("the same in a bore with a flat", rod - flat, bore + b.Pos(14.5) * b.Box(12.6, 20, 10), False),
                ("a key that overlaps a round bore as built, and at every other angle too", rod + key, bore, True),
                ("a ring with a cross hole in a bore", rod - b.Rot(90) * b.Cylinder(2, 60), bore, True),
                ("a wheel over a plate with a post", b.Pos(0, 0, 8) * b.Box(40, 40, 4), bore + b.Pos(18, 18, 5) * b.Cylinder(2, 1) + b.Pos(35) * b.Cylinder(2, 20), True),
                ("the same with a higher post", b.Pos(0, 0, 8) * b.Box(40, 40, 4), bore + b.Pos(18, 18, 5) * b.Cylinder(2, 10), False),
                ("a post outside the corners' circle", b.Box(20, 20, 10), b.Pos(18) * b.Cylinder(3, 10) + b.Pos(0, 0, 9) * b.Box(4, 4, 6), True),
                ("and inside it", b.Box(20, 20, 10), b.Pos(16) * b.Cylinder(3, 10), False),
                ("half a ring that turns about the middle of its surface", b.Pos(0, -31.99) * b.revolve(b.Plane.XZ * b.Pos(50) * b.Circle(5), b.Axis.Z, 180), b.Pos(0, -18) * b.Cylinder(3, 10), False)):
            build = self.machine(b.Compound(label="M", children=[hinge(part(turning, "Turning"), b.Axis.Z, "Turn"), part(still, "Still")]))
            self.assertEqual([harmless(build, p) for p in pairs_of(build, build.joints)] or [True], [yes], what)
        for z, radius, yes in ((0, 12, False), (0, 17.8, False), (11, 25, True), (0, 11.8, True)):
            pieces = [hinge(part(b.Box(2 * radius / 2 ** 0.5, 2 * radius / 2 ** 0.5, 10), "One"), b.Axis.Z, "One"),
                      hinge(part(b.Pos(30, 0, z) * b.Cylinder(18, 10), "Two"), b.Axis((30, 0, 0), (0, 0, -1)), "Two", follows=("One", 2))]
            build = self.machine(b.Compound(label="M", children=pieces))
            self.assertEqual([harmless(build, p) for p in pairs_of(build, build.joints)] or [True], [yes], (z, radius))

    def test_wheels_in_mesh_are_looked_at_for_one_tooth(self):
        """12 teeth drive 24. The answer of one tooth may stand for all only where all are alike."""
        def wheel(teeth, root, top, width, first=0, odd=None):
            tooth = lambda i: b.Rot(0, 0, first + i * 360 / teeth) * b.Pos((root - 1 + top) / 2) * b.Box(top - root + 1, odd if odd and i == 6 else width, 6)
            return b.Cylinder(root, 6) + [tooth(i) for i in range(teeth)] - b.Pos(root / 2) * b.Cylinder(3, 6)  # and a hole that does not repeat
        pin = b.Rot(0, 0, 250.5) * b.Pos(25.7) * b.Rot(0, 90, 0) * b.Cylinder(1, 11.4)
        foot = b.Rot(0, 0, 180) * b.Pos(0, 0, -3) * b.extrude(b.Polygon((25, -3.5), (33, -2.5), (33, 2.5), (25, 3.5), align=None), 6)
        for what, small, large, once, whole in (
                ("room enough", wheel(12, 26, 33, 5), wheel(24, 56, 63, 5, 7.5), 30, None),
                ("teeth too long to pass", wheel(12, 26, 36, 5), wheel(24, 56, 66, 9, 7.5), 30, True),
                ("a thin pin between two teeth, met once in a turn", wheel(12, 26, 33, 5) + pin, wheel(24, 56, 63, 5, 7.5), 360, False),
                ("one tooth with a wider foot, in reach only between its corners", wheel(12, 26, 33, 5) + foot, wheel(24, 56, 63, 5, 7.5), 360, None),
                ("one wide tooth, at the far side as built", wheel(12, 26, 33, 5), wheel(24, 56, 63, 5, 7.5, odd=14), None, False)):
            build = self.machine(b.Compound(label="M", children=[
                hinge(part(small, "Small"), b.Axis.Z, "Motor"),
                hinge(part(b.Pos(94) * large, "Large"), b.Axis((94, 0, 0), (0, 0, 1)), "Shaft", follows=("Motor", -0.5))]))
            pair, = pairs_of(build, build.joints)
            way, hits = period(build, pair), sweep(build, {}, 120)["motion"]
            self.assertEqual((way and round(way, 6), len(hits)), (once, whole is not None), what)
            if hits:
                self.assertEqual(hits[0]["to"] - hits[0]["from"] > 300, whole, (what, hits))

    def test_a_large_machine(self):
        """An arm with 200 screws in a cage of 1,000 posts."""
        screws = [part(b.Pos(5 + i, (-1) ** i * 3, 6) * b.Cylinder(1, 4), f"Screw {i}") for i in range(200)]
        arm = hinge(b.Compound(label="Arm", children=[part(b.Box(210, 10, 8, align=LOW), "Bar"), *screws]), b.Axis.Z, "Turn")
        posts = [part(b.Rot(0, 0, i * 0.36) * b.Pos(214 + 20 * (i % 3), 0) * b.Cylinder(0.5, 60), f"Post {i}") for i in range(1000)]
        build = self.machine(b.Compound(label="M", children=[arm, *posts]))
        start, kept = time.monotonic(), {}
        self.assertEqual(sweep(build, kept, 300), {"motion": [], "unclosed": set(), "left": 0})
        first = time.monotonic() - start
        self.assertEqual(sweep(build, kept, 0)["left"], 0)  # all of it is kept
        print(f"\nsweep of 1,200 parts: {first:.1f} s, again {time.monotonic() - start - first:.2f} s", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
