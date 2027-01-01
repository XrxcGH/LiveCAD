"""What cuts into what, on parts with a known answer, and the time for 2,500 parts. Run: python server/test_fit.py"""
import math
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import build123d as b
import manifold3d
import numpy as np
from bd_warehouse.fastener import SocketHeadCapScrew
from bd_warehouse.gear import InvoluteToothProfile

import worker
from cad_check import check
from cad_fit import TOUCH, exact_common, fit, meet
from cad_query import Build

worker.send = lambda message: None  # its progress lines
LOW = (b.Align.CENTER, b.Align.CENTER, b.Align.MIN)


def box(x, y, z, dx, dy, dz):
    return b.Pos(x, y, z) * b.Box(dx, dy, dz, align=b.Align.MIN)


def rod(r, z0, z1, x=0, y=0):
    return b.Pos(x, y, z0) * b.Cylinder(r, z1 - z0, align=LOW)


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        os.makedirs(os.path.join(self.folder.name, "mesh"))
        self.number = 0

    def make(self, extra={}, **shapes):
        self.number += 1
        out = os.path.join(self.folder.name, f"b{self.number}")
        os.makedirs(out)
        worker.save([(ref, ref, None, (None, None), shape.wrapped, extra.get(ref, {})) for ref, shape in shapes.items()], [], [],
                    self.folder.name, out, self.number)
        return Build(self.folder.name, self.number)

    def fit(self, **shapes):
        found = fit(self.make(**shapes), {}, 60)
        self.assertEqual(found["left"], 0)
        return found

    def check(self, build):
        return check({"data": self.folder.name, "build": build.number, "seconds": 60, "limits": {}})

    def cuts(self, volume=None, kind="overlap", **shapes):
        found = self.fit(**shapes)
        self.assertEqual([o["kind"] for o in found["overlaps"]], [kind], found)
        if volume is not None:
            self.assertAlmostEqual(found["overlaps"][0]["volume"], volume, delta=volume * 0.01)
        return found["overlaps"][0]

    def clean(self, **shapes):
        self.assertEqual(self.fit(**shapes), {"overlaps": [], "loose": [], "unclosed": set(), "left": 0})


class Found(Case):
    def test_rod_through_plate(self):
        cut = self.cuts(math.pi * 25 * 5, plate=box(-50, -50, 0, 100, 100, 5), rod=rod(5, -20, 30))
        self.assertAlmostEqual(cut["depth"], 5, delta=0.1)
        for got, want in zip(cut["center"], (0, 0, 2.5)):
            self.assertAlmostEqual(got, want, delta=0.01)

    def test_wholly_inside(self):
        self.cuts(8, outer=box(0, 0, 0, 50, 50, 50), inner=box(10, 10, 10, 2, 2, 2))

    def test_identical_in_one_place(self):
        self.cuts(1000, a=box(0, 0, 0, 10, 10, 10), b_=box(0, 0, 0, 10, 10, 10))
        self.cuts(math.pi * 25 * 20, a=rod(5, 0, 20), b_=rod(5, 0, 20))

    def test_shared_faces_and_a_thin_overlap(self):
        cut = self.cuts(20, a=box(0, 0, 0, 10, 10, 10), b_=box(9.8, 0, 0, 10, 10, 10))
        self.assertAlmostEqual(cut["depth"], 0.2, delta=0.001)
        self.cuts(math.pi * 200**2 * 0.2, a=rod(200, 0, 10), b_=rod(200, 9.8, 25))
        self.cuts(0.5, a=box(0, 0, 0, 10, 10, 10), b_=box(9.995, 0, 0, 10, 10, 10))

    def test_turned_pair_and_where(self):
        turn = b.Pos(30, -7, 4) * b.Rot(20, 35, 50)
        cut = self.cuts(20, a=turn * box(0, 0, 0, 10, 10, 10), b_=turn * box(9.8, 0, 0, 10, 10, 10))
        self.assertAlmostEqual(cut["depth"], 0.2, delta=0.001)
        want = (turn * b.Pos(9.9, 5, 5)).position
        for got, value in zip(cut["center"], (want.X, want.Y, want.Z)):
            self.assertAlmostEqual(got, value, delta=0.01)

    def test_same_pair_twice_is_one_entry(self):
        a, c = box(0, 0, 0, 10, 10, 10), box(9, 0, 0, 10, 10, 10)
        cut = self.cuts(100, a=a, c=c, d=b.Pos(0, 50, 0) * a, e=b.Pos(0, 50, 0) * c)
        self.assertEqual((cut["count"], len(cut["pairs"])), (2, 2))

    def test_screw_in_tap_drill_is_a_fit(self):
        plate = box(-10, -10, -12, 20, 20, 12) - rod(2.1, -12, 0)
        screw = rod(2.5, -10, 0) + rod(4.25, 0, 5)
        found = fit(self.make({"screw": {"process": "bought"}}, plate=plate, screw=screw), {}, 60)["overlaps"]
        self.assertEqual([o["kind"] for o in found], ["fit"])
        self.assertAlmostEqual(found[0]["depth"], 0.4, delta=0.01)
        self.cuts(plate=plate, screw=screw)    # a plain shaft that much too thick is no thread

    def test_modeled_thread_in_a_tap_drill_hole(self):
        plate = box(-10, -10, -12, 20, 20, 12) - rod(2.5, -12, 0)
        screw = SocketHeadCapScrew("M6-1", 10, simple=False)
        found = fit(self.make({"screw": {"process": "bought"}}, plate=plate, screw=screw), {}, 60)["overlaps"]
        self.assertEqual([o["kind"] for o in found], ["fit"])

    def test_long_shaft_in_a_hole_too_small(self):
        block = box(-20, -20, 0, 40, 40, 200) - rod(10, 0, 200)
        self.cuts(block=block, shaft=rod(10.3, 0, 200))

    def test_an_open_surface_stops_no_check(self):
        skin = b.Pos(0, 0, 5) * b.Face.make_rect(40, 40)
        build = self.make(plate=box(-20, -20, 0, 40, 40, 5), rod=rod(5, -20, 30), skin=skin, far=box(90, 0, 0, 5, 5, 5),
                          line=b.Edge.make_line((0, 0, 30), (0, 0, 40)))
        found = self.check(build)
        self.assertEqual((found["left"], found["unclosed"]), (0, ["skin"]), found)
        self.assertEqual([{o["a"], o["b"]} for o in found["overlaps"]], [{"plate", "rod"}])
        self.assertEqual(found["loose"], [["far"]])

    def test_an_overlap_that_nothing_can_tell_is_named(self):
        """The exact boolean fails on a part whose mesh is not closed either."""
        block, post = box(0, 0, 0, 20, 20, 20), box(10, 5, 5, 20, 5, 5)
        open_ = b.Compound([block, b.Pos(10, 10, 30) * b.Face.make_rect(5, 5)])
        for shape, fails, hits, unclosed in ((block, True, 1, []), (open_, False, 1, []), (open_, True, 0, ["block"])):
            with self.subTest(fails=fails, hits=hits), mock.patch("cad_fit.exact_common", **{"return_value": None} if fails else {"wraps": exact_common}):
                build = self.make(block=shape, post=post)
                Path(self.folder.name, "checks.json").unlink(missing_ok=True)
                for found in self.check(build), self.check(build):  # the second from the kept answers
                    self.assertEqual((len(found["overlaps"]), found["unclosed"]), (hits, unclosed), found)

    def test_screw_that_bottoms_out_is_not_a_fit(self):
        plate = box(-10, -10, -12, 20, 20, 12) - rod(2.1, -7, 0)
        self.cuts(plate=plate, screw=rod(2.5, -10, 0) + rod(4.25, 0, 5))

    def test_press_fit_and_too_tight(self):
        ring = rod(10, 0, 8) - rod(5, 0, 8)
        self.cuts(kind="fit", ring=ring, pin=rod(5.015, 0, 20))
        self.cuts(ring=ring, pin=rod(5.1, 0, 20))
        self.cuts(ring=ring, pin=rod(7, 0, 20))


class NotReported(Case):
    def test_touching_faces(self):
        self.clean(a=box(0, 0, 0, 10, 10, 10), b_=box(10, 0, 0, 10, 10, 10), c=box(3, 3, 10, 4, 4, 4))
        turn = b.Rot(17, 23, 31)
        self.clean(a=turn * box(0, 0, 0, 10, 10, 10), b_=turn * box(10, 0, 0, 10, 10, 10))

    def test_shaft_in_a_hole_of_its_size(self):
        for r, size in ((4, 40), (100, 500)):
            plate, shaft = box(-size / 2, -size / 2, 0, size, size, 6) - rod(r, 0, 6), rod(r, -30, 40)
            self.clean(plate=plate, shaft=shaft)
            self.clean(plate=plate, shaft=b.Rot(Z=7) * shaft)
            self.clean(plate=b.Rot(30, 40, 0) * plate, shaft=b.Rot(30, 40, 0) * b.Rot(Z=11) * shaft)

    def test_screw_head_on_plate(self):
        plate = box(-10, -10, -6, 20, 20, 6) - rod(2.75, -6, 0)
        self.clean(plate=plate, screw=SocketHeadCapScrew("M5-0.8", 10, simple=True))

    def test_gears_that_only_touch(self):
        def gear(teeth):
            tooth = InvoluteToothProfile(2, teeth, 20)
            wire = b.Wire([e for turn in b.PolarLocations(0, teeth) * tooth for e in turn.edges()])
            return b.Solid.extrude(b.Face(wire), (0, 0, 8))

        # half a tooth apart, so that one gear's tooth sits in the other's space
        self.clean(a=gear(20), b_=b.Pos(50, 0, 0) * b.Rot(Z=180 + 180 / 30) * gear(30))

    def test_ball_in_its_race(self):
        groove = b.Torus(10, 2)
        inner = rod(10, -3, 3) - rod(5, -3, 3) - groove
        outer = rod(15, -3, 3) - rod(10, -3, 3) - groove
        balls = {f"ball{a}": b.Rot(Z=a) * b.Pos(10, 0, 0) * b.Sphere(2) for a in (0, 90, 200)}
        found = self.fit(inner=inner, outer=outer, **balls)
        self.assertEqual((found["overlaps"], found["loose"]), ([], []), found)


class Boxes(unittest.TestCase):
    def test_only_boxes_that_are_apart_are_ruled_out(self):
        """2,000 pairs of boxes, turned at random, against their true distance."""
        rng, count = np.random.default_rng(3), 2000
        size, matrices = rng.uniform(1, 40, (2 * count, 3)), np.tile(np.eye(4), (2 * count, 1, 1))
        turns = np.linalg.qr(rng.normal(size=(2 * count, 3, 3)))[0]
        matrices[:, :3, :3] = turns * np.linalg.det(turns)[:, None, None]
        matrices[:, :3, 3] = rng.uniform(-22, 22, (2 * count, 3))
        low = rng.uniform(-30, 30, (2 * count, 3))  # a part is seldom modeled around its origin
        matrices[:, :3, 3] -= np.einsum("nij,nj->ni", matrices[:, :3, :3], low + size / 2)
        first, second = np.arange(count), np.arange(count, 2 * count)
        boxes = [manifold3d.Manifold.cube(s).translate(at).transform(m[:3]) for s, at, m in zip(size, low, matrices)]
        gap = np.array([boxes[i].min_gap(boxes[j], 60) for i, j in zip(first, second)])
        found = meet(low, low + size, matrices, first, second)
        self.assertTrue(found[gap <= TOUCH].all())
        self.assertFalse(found[gap > 0.5].any())
        self.assertGreater(min((gap <= TOUCH).sum(), (gap > 0.5).sum()), 300)


class Loose(Case):
    def test_loose_parts_and_groups(self):
        base = box(0, 0, 0, 50, 50, 5)
        found = self.fit(base=base, post=box(10, 10, 5, 5, 5, 20), cap=box(10, 10, 25, 5, 5, 2),
                         close=box(50.04, 0, 0, 5, 5, 5), apart=box(0, 50.2, 0, 5, 5, 5),
                         x=box(100, 0, 0, 5, 5, 5), y=box(105, 0, 0, 5, 5, 5))
        self.assertEqual(sorted(map(sorted, found["loose"])), [["apart"], ["x", "y"]])
        self.assertEqual(self.fit(alone=base)["loose"], [])


class Kept(Case):
    def test_what_is_bought_in_one_piece_and_bundled_wires(self):
        inside = {"race": rod(10, 0, 5), "ball": rod(3, 0, 5, x=10), "far": rod(3, 0, 5, x=40)}
        unit = {name: {"unit": "bearing"} for name in inside}
        self.assertEqual(fit(self.make(unit, **inside), {}, 60), {"overlaps": [], "loose": [], "unclosed": set(), "left": 0})
        wires = {name: {"wire": {"name": name}} for name in ("red", "black")}
        found = fit(self.make(wires, red=rod(1, 0, 50), black=rod(1, 0, 50, x=1.5)), {}, 60)
        self.assertEqual([o["kind"] for o in found["overlaps"]], ["fit"])
        across = b.Pos(0, 0, 25) * b.Rot(90) * b.Pos(0, 0, -25) * rod(1, 0, 50)
        found = fit(self.make(wires, red=rod(1, 0, 50), black=across), {}, 60)
        self.assertEqual([o["kind"] for o in found["overlaps"]], ["overlap"])

    def test_goes_on_from_what_was_kept(self):
        build = self.make(**{f"c{i}": box(i * 9 - i * i * 0.01, 0, 0, 10, 10, 10) for i in range(6)})
        kept, lefts = {}, []
        while True:
            found = fit(build, kept, 0)
            lefts.append(found["left"])
            if not found["left"]:
                break
            self.assertEqual(found["loose"], [])
        self.assertEqual(lefts, [4, 3, 2, 1, 0])
        self.assertEqual(found, fit(build, kept, 0))
        self.assertEqual(len(found["overlaps"]), 5)


class Speed(Case):
    def test_2500_parts(self):
        """100 modules of 25 parts in 20 sizes: two plates, four posts with screws, and blocks in between."""
        screw = SocketHeadCapScrew("M5-0.8", 10, simple=True)
        shapes = {}
        kinds = {}
        for kind in range(20):
            high, wide = 20 + kind, 60 + kind * 0.5
            plate = box(0, 0, 0, wide, wide, 4)
            corners = [(x, y) for x in (8, wide - 8) for y in (8, wide - 8)]
            for x, y in corners:
                plate -= rod(2.75, 0, 4, x, y)
            post = rod(5, 4, 4 + high) - rod(2.1, 4, 4 + high)
            block = box(0, 0, 4, 8, 8, 8 + kind * 0.1)
            one = [plate, b.Pos(0, 0, high + 4) * plate]
            for x, y in corners:
                one += [b.Pos(x, y, 0) * post, b.Pos(x, y, high + 8) * screw, b.Pos(x, y, 0) * b.Rot(180) * screw]
            one += [b.Pos(18 + 9 * (i % 3), 18 + 9 * (i // 3), 0) * block for i in range(9)]
            one += [b.Pos(20, 46, 4) * rod(3, 0, high), b.Pos(40, 46, 4) * rod(3 + kind * 0.01, 0, high)]
            kinds[kind] = one
        for module in range(100):
            kind = module % 20
            place = b.Pos((module % 10) * (60 + 9.5), (module // 10) * 80, 0)
            for i, shape in enumerate(kinds[kind]):
                shapes[f"m{module}/p{i}"] = place * shape
        self.assertEqual(len(shapes), 2500)
        build, kept = self.make(**shapes), {}

        def timed(build):
            start = time.perf_counter()
            found = fit(build, kept, 120)
            return found, time.perf_counter() - start

        found, first = timed(build)
        again, nothing = timed(build)
        self.assertEqual(found, again)
        shapes["m55/p3"] = b.Pos(0.3, 0, 0) * shapes["m55/p3"]
        moved, one = timed(self.make(**shapes))
        print(f"\n2,500 parts, {len(kept)} distinct pairs: first {first:.1f} s, nothing changed {nothing:.2f} s, "
              f"one moved {one:.2f} s; {len(found['overlaps'])} overlaps, {len(found['loose'])} loose")
        self.assertEqual(found["left"], 0)
        self.assertLess(first, 20)
        self.assertLess(nothing, 1)
        self.assertLess(one, 2)


if __name__ == "__main__":
    unittest.main()
