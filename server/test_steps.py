"""The steps of each part: how much they hold, where they stand, and that a build never notices.
Run: python server/test_steps.py"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import build123d as b
import numpy as np
from build123d.topology.shape_core import Shape

import cad_states
import cad_steps
import worker
from cad_mesh import HEADERS, read_header, split
from cad_script import LIBRARY
from cad_states import read_steps
from history import History, mesh_names

sys.path.append(LIBRARY)
import gears  # noqa: E402
import machining  # noqa: E402
import stock  # noqa: E402

worker.send = lambda message: None  # its progress lines
PLACE = b.Pos(30, -7, 4) * b.Rot(20, 35, 50)

# the larger part comes second, so that the order of the work shows
TWO = """
from build123d import *
a = Box(20, 20, 5) - Cylinder(3, 5)
b_ = Pos(0, 80, 0) * (Box(60, 40, 5) - Cylinder(3, 5))
"""

KEPT = """
from build123d import *
from keep import kept

@kept
def pocketed():
    return Box(40, 30, 10) - Pos(0, 0, 5) * Cylinder(4, 6)

@kept
def drilled():
    return extrude(Rectangle(60, 40) - [Pos(x, y) * Circle(2) for x in (-20, 20) for y in (-12, 12)], 3)

a = pocketed()
b_ = Pos(0, 60, 0) * drilled()
"""


def matrix(values):
    return np.eye(4) if values is None else np.array(values).reshape(4, 4).T


def sketch():
    return (b.Rectangle(60, 40) - b.Pos(10, 0) * b.Circle(3)) - b.Pos(-10, 0) * b.Rectangle(8, 8)


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.data = self.folder.name
        self.meshes = Path(self.data, "mesh")
        self.meshes.mkdir()
        self.number = 0

    def out(self):
        self.number += 1
        out = os.path.join(self.data, f"b{self.number}")
        os.makedirs(out)
        return out

    def model(self, out):
        with open(os.path.join(out, "model.json"), "rb") as f:
            return json.load(f)

    def header(self, name):
        return read_header(self.meshes / name)

    def save(self, make, **extra):
        """(the part's entry, its steps) after a build of this one shape and the job that finds them."""
        out = self.out()
        with cad_steps.watched():
            parts = [("a", "a", None, (None, None), make().wrapped, extra)]
            worker.save(parts, [], [], [], self.data, out, self.number)
            part = self.model(out)["parts"][0]
            held = set(HEADERS)
            reply = cad_steps.make(self.data, parts, {"a": part["mesh"]}, 120)
        self.assertFalse(cad_steps.MADE)
        self.assertEqual(set(HEADERS), held)
        self.assertEqual(reply["left"], 0)
        return part, read_steps(self.meshes, part["mesh"], extra.get("process") == "tube") or []

    def volumes(self, steps, *wanted):
        self.assertEqual(len(steps), len(wanted), steps)
        for step, volume in zip(steps, wanted):
            self.assertAlmostEqual(self.header(step["mesh"])["volume"], volume, delta=volume * 1e-6)

    def standing(self, part, step, shape):
        """The step, put where model.json says, has the center of `shape`."""
        center = matrix(part["matrix"]) @ matrix(step["matrix"]) @ [*self.header(step["mesh"])["center"], 1]
        want = shape.center(b.CenterOf.MASS)
        np.testing.assert_allclose(center[:3], [want.X, want.Y, want.Z], atol=1e-6)


class Plates(Case):
    def plate(self, make):
        part, steps = self.save(make)
        outer, holed = b.extrude(b.Rectangle(60, 40), 5), b.extrude(b.Rectangle(60, 40) - b.Pos(10, 0) * b.Circle(3), 5)
        blank = b.extrude(sketch(), 5)
        self.volumes(steps, outer.volume, outer.volume, holed.volume, blank.volume)
        for step, want in zip(steps[1:], (outer, holed, blank)):
            self.standing(part, step, PLACE * want)
        # the first is the blank pressed flat onto the face of the sketch
        self.assertEqual(steps[0]["mesh"], steps[1]["mesh"])
        flat = np.linalg.inv(matrix(PLACE_MATRIX)) @ matrix(part["matrix"]) @ matrix(steps[0]["matrix"])
        corners = [flat @ [*corner, 1] for corner in self.header(steps[0]["mesh"])["bbox"]]
        np.testing.assert_allclose([c[:3] for c in corners], [[-30, -20, 0], [30, 20, 0]], atol=1e-5)

    def test_algebra(self):
        def made():
            part = b.extrude(sketch(), 5)
            part -= b.Pos(20, 10, 5) * b.Cylinder(2, 4)
            return PLACE * part

        self.plate(made)

    def test_builder(self):
        def made():
            with b.BuildPart() as built:
                with b.BuildSketch():
                    b.Rectangle(60, 40)
                    with b.Locations((10, 0)):
                        b.Circle(3, mode=b.Mode.SUBTRACT)
                    with b.Locations((-10, 0)):
                        b.Rectangle(8, 8, mode=b.Mode.SUBTRACT)
                b.extrude(amount=5)
                with b.Locations((20, 10, 5)):
                    b.Cylinder(2, 4, mode=b.Mode.SUBTRACT)
            return PLACE * built.part

        self.plate(made)

    def test_truss(self):
        corners = [(-50, -20), (50, -20), (50, 20), (-50, 20)]

        def made():
            face = stock.truss(b.Rectangle(120, 60), corners, 6, 3)
            face -= [b.Pos(*at) * b.Circle(2.5) for at in corners]
            return PLACE * b.extrude(face, 6)

        part, steps = self.save(made)
        outer = b.extrude(b.Rectangle(120, 60), 6)
        holed = outer - [b.Pos(*at) * b.Cylinder(2.5, 30) for at in corners]
        self.volumes(steps, outer.volume, outer.volume, holed.volume)
        self.standing(part, steps[1], PLACE * outer)
        self.standing(part, steps[2], PLACE * holed)

    def test_shaft(self):
        part, steps = self.save(lambda: PLACE * machining.shaft([(20, 30), (14, 20)]))
        first, both = math.pi * 100 * 30, math.pi * (100 * 30 + 49 * 20)
        self.volumes(steps, first, first, both)
        self.standing(part, steps[2], PLACE * b.Pos(0, 0, (100 * 30 * 15 + 49 * 20 * 40) / (100 * 30 + 49 * 20)) * b.Box(1, 1, 1))

    def test_gears(self):
        """Each starts from the outline of its toothed end. Nothing is cut that the library did not cut."""
        for name, make in (("spur", lambda: gears.spur(2, 20, 10)), ("ring", lambda: gears.ring(2, 40, 8)),
                           ("bored", lambda: gears.spur(2, 20, 10, bore=10, keyway=(3, 1.4))),
                           ("helical", lambda: gears.spur(2, 30, 12, helix=20))):
            with self.subTest(name):
                part, steps = self.save(make, process="gear")
                self.assertTrue(steps, "no outline")
                self.assertEqual(np.linalg.matrix_rank(matrix(steps[0]["matrix"])[:3, :3]), 2, "no outline")
                blank, done = self.header(steps[0]["mesh"]), self.header(part["mesh"])
                if name in ("spur", "ring"):  # one extrusion: the outline, then the gear
                    self.assertEqual(len(steps), 1)
                    self.assertAlmostEqual(blank["volume"], done["volume"], delta=done["volume"] * 1e-4)
                if name == "helical":  # the outline is that of its straight end, and not its flanks pressed together
                    self.assertNotEqual(steps[0]["mesh"], part["mesh"])

    def test_many_cuts(self):
        def made():
            part = b.Box(620, 40, 5)
            for i in range(300):
                part -= b.Pos(-299 + 2 * i, 0, 0) * b.Cylinder(0.5, 5)
            return part

        _, steps = self.save(made)
        self.assertEqual(len(steps), cad_steps.MOST)
        volumes = [self.header(s["mesh"])["volume"] for s in steps]
        self.assertAlmostEqual(volumes[1], 620 * 40 * 5, delta=0.1)
        self.assertEqual(volumes[1:], sorted(volumes[1:], reverse=True))

    def test_many_drawn_holes(self):
        holes = [b.Pos(-145 + 10 * (i % 30), -45 + 10 * (i // 30)) * b.Circle(2) for i in range(300)]
        _, steps = self.save(lambda: b.extrude(b.Rectangle(300, 100) - holes, 3))
        self.volumes(steps, 90000, 90000)

    def test_a_tube_and_a_solid_of_one_mesh(self):
        def made():
            return b.extrude(b.Circle(10) - b.Circle(8), 100)

        part, steps = self.save(made)
        self.volumes(steps, *[math.pi * 100 * 100] * 2)
        self.assertIsNone(read_steps(self.meshes, part["mesh"], True))  # not for the tube of the same shape
        _, steps = self.save(made, process="tube")
        self.volumes(steps, math.pi * 36 * 100)

    def test_no_steps(self):
        for shape, extra in ((b.Box(10, 10, 10), {"process": "bought"}), (b.Sphere(5), {}), (b.Rectangle(5, 5), {})):
            self.assertEqual(self.save(lambda: shape, **extra)[1], [])

    def test_an_operand_handed_back_keeps_its_own_steps(self):
        def checked():
            part = b.Box(40, 30, 10) - b.Pos(0, 0, 5) * b.Cylinder(4, 6)
            (b.Box(200, 200, 200) & part).volume
            return part

        def summed():
            a = b.Box(10, 10, 10).solid() - b.Cylinder(2, 10).solid()
            c = b.Pos(100, 0, 0) * b.Box(30, 10, 10).solid() - b.Pos(100, 0, 0) * b.Cylinder(2, 10).solid()
            a.fuse(c).volume
            return c

        _, steps = self.save(checked)
        self.assertEqual(max(self.header(s["mesh"])["volume"] for s in steps), 12000)
        _, steps = self.save(summed)
        self.assertEqual({round(self.header(s["mesh"])["volume"]) for s in steps}, {3000})

    def test_an_operand_moved_after_its_use(self):
        there = b.Location((100, 0, 0))
        for move in (lambda s: setattr(s, "position", (100, 0, 0)), lambda s: s.locate(there), lambda s: s.move(there)):
            def made():
                base = b.Box(40, 30, 10) - b.Pos(0, 0, 5) * b.Cylinder(4, 6)
                result = base - b.Pos(10, 0, 0) * b.Cylinder(3, 20)
                move(base)
                return PLACE * result

            part, steps = self.save(made)
            box = b.Box(40, 30, 10)
            base = box - b.Pos(0, 0, 5) * b.Cylinder(4, 6)
            self.volumes(steps, box.volume, box.volume, base.volume)
            self.standing(part, steps[1], PLACE * box)
            self.standing(part, steps[2], PLACE * base)

    def test_a_sum_is_not_made_from_its_first_piece(self):
        def made():
            posts = b.Part() + [b.Pos(x, y, 10) * b.Cylinder(3, 20) for x in (-40, 40) for y in (-20, 20)]
            return posts + b.Box(100, 60, 4)

        _, steps = self.save(made)
        self.assertNotIn(round(math.pi * 9 * 20), [round(self.header(s["mesh"])["volume"]) for s in steps])

    def test_only_a_straight_prism_is_one(self):
        slanted = b.extrude(b.Rectangle(40, 20) - b.Circle(4), amount=30, dir=(1, 0, 1))
        twisted = b.Solid.extrude_linear_with_rotation(
            b.Face.make_rect(20, 20), (0, 0, 0), (0, 0, 40), 90)
        disc = b.Cylinder(10, 5) - b.Cylinder(2, 5)
        stacked = disc + b.Pos(10, 0, 5) * disc
        for shape in (slanted, twisted, stacked):
            self.assertIsNone(cad_steps.prism(split(shape.solid().wrapped)[0]))
        self.assertIsNotNone(cad_steps.prism(split(disc.solid().wrapped)[0]))

    def test_many_faces_are_compared_quickly_and_not_past_the_deadline(self):
        turns = np.cumsum(1 + np.arange(1500) / 1500)  # no two sides alike
        corners = [(500 * math.cos(t), 500 * math.sin(t)) for t in turns / turns[-1] * math.tau]
        shape = b.extrude(b.make_face(b.Polyline(*corners, close=True)), 5) - b.Pos(0, 0, 5) * b.Box(9, 9, 4)
        start = time.monotonic()
        self.assertIsNone(cad_steps.prism(shape.solid().wrapped))
        self.assertLess(time.monotonic() - start, 5)
        with self.assertRaises(TimeoutError):
            cad_steps.prism(shape.solid().wrapped, time.monotonic() - 1)


PLACE_MATRIX = split((PLACE * b.Box(1, 1, 1)).wrapped)[1]


class Builds(Case):
    def script(self, text):
        path = os.path.join(self.data, "model.py")
        Path(path).write_text(text, "utf-8")
        return path

    def build(self, text):
        """(model.json as bytes, the build's folder) of a build as the worker does it."""
        out = self.out()
        clean = worker.Clean()
        try:
            reply = worker.build({"path": self.script(text), "data": self.data, "out": out,
                                  "log": os.path.join(out, "log.txt"), "id": 1, "materials": False})
        finally:
            clean.restore()
        self.assertNotIn("error", reply)
        return Path(out, "model.json").read_bytes(), out

    def job(self, model, seconds=120):
        return {"job": "steps", "path": os.path.join(self.data, "model.py"), "data": self.data,
                "parts": {p["ref"]: p["mesh"] for p in json.loads(model)["parts"]}, "seconds": seconds}

    def steps(self, model, seconds=120):
        clean = worker.Clean()
        try:
            return worker.stepped(self.job(model, seconds))
        finally:
            clean.restore()

    def found(self, model):
        return [read_steps(self.meshes, p["mesh"], False) for p in json.loads(model)["parts"]]

    def test_a_build_keeps_nothing_and_a_job_changes_no_build(self):
        made_by, clean = Shape._made_by, Shape.clean
        before, _ = self.build(TWO)
        self.assertEqual(list(self.meshes.glob("*.steps")), [])
        builds = sorted(Path(self.data).glob("b*/*"))
        self.assertEqual(self.steps(before), {"made": 2, "left": 0})
        self.assertEqual(sorted(Path(self.data).glob("b*/*")), builds)
        self.assertEqual((Shape._made_by, Shape.clean, len(cad_steps.MADE)), (made_by, clean, 0))
        self.assertNotIn("_live_cad_again", sys.__dict__)
        self.assertEqual(self.build(TWO)[0], before)
        self.assertNotIn(b"steps", before)
        self.assertEqual(self.steps(before), {"made": 0, "left": 0})  # everything is there

    def test_a_hole_that_only_moved_gets_no_steps_of_the_old_mesh(self):
        plate = "from build123d import *\nshow(Box(60, 40, 6) - Pos({}, 0, 0) * Cylinder(4, 6), names=['plate'])\n"
        before, _ = self.build(plate.format(10))
        self.script(plate.format(-10))  # the same size, volume, area and faces
        self.assertEqual(self.steps(before), {"made": 0, "left": 0})
        self.assertEqual(list(self.meshes.glob("*.steps")), [])

    def test_the_limit_ends_the_job_and_keeps_what_is_done(self):
        model, _ = self.build(TWO)
        self.assertEqual(self.steps(model, 0), {"made": 0, "left": 2})
        clock, real = [0.0], cad_steps.mesh_of

        def slow(state, data):
            clock[0] += 1
            return real(state, data)

        with mock.patch.object(cad_steps, "time", types.SimpleNamespace(monotonic=lambda: clock[0])), \
                mock.patch.object(cad_steps, "mesh_of", slow):
            self.assertEqual(self.steps(model, 2.5), {"made": 1, "left": 1})
        self.assertEqual([found is not None for found in self.found(model)], [False, True])  # the larger one

    def test_tidying_and_damaged_files(self):
        model, out = self.build(TWO)
        self.steps(model)
        history = History()
        history.data, history.cond, history.headers, history.spared = Path(self.data), threading.Condition(), {}, set()
        history.history = {1: {"meshes": mesh_names(Path(out, "model.json"))}}
        history.collect(age=0)
        steps = self.found(model)
        self.assertTrue(all(steps))
        part = json.loads(model)["parts"][0]["mesh"]
        file = self.meshes / f"{part}.steps"
        good = file.read_text("utf-8")
        blank = self.meshes / steps[0][0]["mesh"]
        for damage, path in (("[{", file), ("[]", file), ("null", file), (good.replace("1.0", "NaN", 1), file),
                             (json.dumps({"tube": False, "steps": [{"mesh": "0" * 32, "matrix": [math.nan] * 16}]}), file),
                             (json.dumps({"tube": False, "steps": [{"mesh": steps[0][0]["mesh"], "matrix": [10 ** 400] * 16}]}), file),
                             ("\0" * 100, blank)):
            path.write_text(damage, "utf-8")
            cad_states.READ.clear()  # as a process finds it that has not read them yet
            self.assertIsNone(read_steps(self.meshes, part, False), damage[:40])
            history.collect(age=600)
            self.assertEqual(self.steps(model)["left"], 0)
            self.assertEqual(self.found(model), steps, damage[:40])
        history.history = {}
        history.collect(age=0)
        self.assertEqual(list(self.meshes.iterdir()), [])

    def start(self):
        found = subprocess.Popen([sys.executable, str(Path(__file__).with_name("worker.py"))], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True, encoding="utf-8",
                                 env={**os.environ, "LIVE_CAD_KEEP": os.path.join(self.data, "kept")})
        self.addCleanup(found.stdout.close)
        self.addCleanup(found.wait)
        self.addCleanup(found.stdin.close)
        self.assertIn("ready", json.loads(found.stdout.readline()))
        return found

    def ask(self, worker_, job):
        worker_.stdin.write(json.dumps(job) + "\n")
        worker_.stdin.flush()
        while "progress" in (reply := json.loads(worker_.stdout.readline())):
            pass
        self.assertNotIn("error", reply)
        return reply

    def test_a_kept_part_is_made_again_and_what_is_kept_is_left_alone(self):
        path = self.script(KEPT)

        def build(worker_):
            out = self.out()
            self.ask(worker_, {"job": "build", "path": path, "data": self.data, "out": out, "id": 1,
                               "materials": False, "log": os.path.join(out, "log.txt")})
            return Path(out, "model.json").read_bytes()

        first, second = self.start(), self.start()
        new = build(first)
        model = build(second)  # a new worker: the parts of this build come from the disk
        self.assertNotEqual(self.job(new)["parts"], self.job(model)["parts"])  # and there their hash is another
        kept = Path(self.data, "kept")
        before = [(f.name, f.stat().st_mtime_ns) for f in kept.iterdir()]
        self.assertTrue(before)
        self.assertEqual(self.ask(second, self.job(model))["made"], 2)  # made again, so how is known
        self.assertTrue(all(self.found(model)), self.found(model))
        self.assertEqual([(f.name, f.stat().st_mtime_ns) for f in kept.iterdir()], before)
        shutil.rmtree(kept)
        self.assertEqual(self.ask(first, self.job(model))["made"], 0)
        self.assertFalse(kept.exists())

    def test_a_script_that_exits_in_the_job_leaves_the_worker(self):
        self.script("import sys\nsys.exit(1)\n")
        found = self.start()
        for _ in range(2):  # the same worker answers again
            found.stdin.write(json.dumps(self.job(b'{"parts": []}')) + "\n")
            found.stdin.flush()
            reply = found.stdout.readline()
            self.assertTrue(reply, "the worker ended")
            self.assertEqual(json.loads(reply)["error"], "SystemExit: 1")

    def test_tidying_and_reading_open_no_step_mesh_again(self):
        model, out = self.build(TWO)
        self.steps(model)
        history = History()
        history.data, history.cond, history.headers, history.spared = Path(self.data), threading.Condition(), {}, set()
        history.history = {1: {"meshes": mesh_names(Path(out, "model.json"))}}
        part = json.loads(model)["parts"][0]["mesh"]
        steps = read_steps(self.meshes, part, False)
        self.assertTrue(steps)
        there = sorted(self.meshes.iterdir())
        spoiled = self.meshes / steps[0]["mesh"]
        good = spoiled.read_bytes()
        spoiled.write_bytes(b"\0" * 100)  # anything that opens it now finds it damaged
        cad_states.READ.clear()
        history.collect(age=0)  # by name only, so the other meshes that the steps name stay
        self.assertEqual(sorted(self.meshes.iterdir()), there)
        spoiled.write_bytes(good)
        self.assertEqual(read_steps(self.meshes, part, False), steps)
        spoiled.write_bytes(b"\0" * 100)
        self.assertEqual(read_steps(self.meshes, part, False), steps)  # read before: only looked for
        spoiled.unlink()
        self.assertIsNone(read_steps(self.meshes, part, False))

    def test_a_worker_tells_how_the_parts_of_its_build_were_made_and_forgets(self):
        path, found = self.script(TWO), self.start()

        def build():
            out = self.out()
            reply = self.ask(found, {"job": "build", "path": path, "data": self.data, "out": out, "id": 1,
                                     "materials": False, "log": os.path.join(out, "log.txt")})
            self.assertTrue(reply["held"], reply)
            return Path(out, "model.json").read_bytes()

        def traced(model):
            """(the meshes told, in their order, the reply)"""
            job = {**self.job(model, 5), "job": "traced"}
            found.stdin.write(json.dumps(job) + "\n")
            found.stdin.flush()
            told = []
            while "progress" in (reply := json.loads(found.stdout.readline())):
                told.append(reply["progress"]["mesh"])
            return told, reply

        model = build()
        meshes = list(self.job(model)["parts"].values())
        told, reply = traced(model)
        self.assertEqual(told, meshes)  # the order of the script, not the largest first
        self.assertEqual((reply["made"], reply["left"], reply["held"]), (2, 0, False))
        self.assertTrue(all(self.found(model)))
        for file in self.meshes.glob("*.steps"):
            file.unlink()
        self.assertEqual(traced(model)[0], [])  # forgotten
        # a job before the search, as while that waits for memory, leaves them to it
        model = build()
        self.ask(found, {"job": "materials"})
        self.assertEqual(traced(model)[0], meshes)

    def test_a_worker_keeps_what_the_time_left_out_and_goes_on_with_it(self):
        path, found, out = self.script(TWO), self.start(), self.out()
        self.ask(found, {"job": "build", "path": path, "data": self.data, "out": out, "id": 1,
                         "materials": False, "log": os.path.join(out, "log.txt")})
        model = Path(out, "model.json").read_bytes()
        reply = self.ask(found, {**self.job(model, 0), "job": "traced"})
        self.assertEqual((reply["made"], reply["left"], reply["held"]), (0, 2, True))
        self.ask(found, {"job": "materials"})  # a question in between
        job = {**self.job(model, 60), "job": "traced"}
        found.stdin.write(json.dumps(job) + "\n")
        found.stdin.flush()
        while "progress" in (reply := json.loads(found.stdout.readline())):
            pass
        self.assertEqual((reply["made"], reply["left"], reply["held"]), (2, 0, False))

    def test_a_stop_ends_the_telling(self):
        model, _ = self.build(TWO)
        clean, told = worker.Clean(), []  # the script runs in its folder
        try:
            with cad_steps.watched():
                parts = worker.parts_of(worker.collect(worker.run_script(self.script(TWO))))[0]
                reply = cad_steps.make(self.data, parts, self.job(model)["parts"], 60, told.append, lambda: len(told) == 1)
        finally:
            clean.restore()
        self.assertEqual((len(told), reply), (1, {"made": 1, "left": 0}))

    def test_a_stop_ends_the_telling_within_a_part(self):
        clean, told, meshed = worker.Clean(), [], []  # the script runs in its folder
        model, _ = self.build(TWO)
        real = cad_steps.mesh_of

        def one(state, data):
            meshed.append(state)
            return real(state, data)

        try:
            with cad_steps.watched():
                parts = worker.parts_of(worker.collect(worker.run_script(self.script(TWO))))[0]
                # nothing is compared first: that would take every part before a stop is looked at
                with mock.patch.object(cad_steps, "mesh_of", one), mock.patch.object(cad_steps, "fits") as compared:
                    reply = cad_steps.make(self.data, parts, self.job(model)["parts"], 60, told.append, lambda: bool(meshed))
        finally:
            clean.restore()
        self.assertEqual((len(meshed), told, reply, compared.call_count), (1, [], {"made": 0, "left": 1}, 0))
        self.assertEqual(list(self.meshes.glob("*.steps")), [])

    def test_parts_that_were_read_from_the_disk_have_steps(self):
        path = self.script(KEPT)
        for found in (self.start(), self.start()):  # the second reads both parts from the disk
            out = self.out()
            self.ask(found, {"job": "build", "path": path, "data": self.data, "out": out, "id": 1,
                             "materials": False, "log": os.path.join(out, "log.txt")})
        model = Path(out, "model.json").read_bytes()
        self.ask(found, {**self.job(model, 5), "job": "traced"})
        self.assertEqual([part is not None for part in self.found(model)], [True, True])  # the pocket, the plate

    def test_a_kept_part_that_is_not_made_again_still_shows_how_it_was_made(self):
        """The next save ends the search: the next build must be able to go on with it."""
        model = Path(self.data, "model.py")
        model.write_text(KEPT, "utf-8")
        with mock.patch.dict(os.environ, {"LIVE_CAD_KEEP": os.path.join(self.data, "kept")}):
            for source in ("made", "the memory of the same worker", "the disk, in another worker"):
                if source.startswith("the disk"):
                    for each in sys.__dict__.get("_live_cad_kept", ()):
                        each.clear()
                for found in self.meshes.glob("*.steps"):
                    found.unlink()
                out, clean = self.out(), worker.Clean()
                worker.build({"path": str(model), "data": self.data, "out": out, "log": os.path.join(out, "log.txt"),
                              "id": self.number, "materials": False})
                parts = {part["ref"]: part["mesh"] for part in self.model(out)["parts"]}
                worker.traced({"data": self.data, "parts": parts, "seconds": 60})
                clean.restore()
                for ref, mesh in parts.items():
                    self.assertTrue(read_steps(self.meshes, mesh, False), f"{ref}, {source}")

    def test_a_part_that_there_was_no_time_for_is_not_told(self):
        clean, told = worker.Clean(), []  # the script runs in its folder
        model, _ = self.build(TWO)
        try:
            with cad_steps.watched():
                parts = worker.parts_of(worker.collect(worker.run_script(self.script(TWO))))[0]
                reply = cad_steps.make(self.data, parts, self.job(model)["parts"], 0, told.append)
        finally:
            clean.restore()
        self.assertEqual((told, reply), ([], {"made": 0, "left": 2}))  # so that a later build asks again

    def test_a_step_that_raises(self):
        model, _ = self.build(TWO)
        with mock.patch.object(cad_steps, "mesh_of", side_effect=RuntimeError("no")):
            self.assertEqual(self.steps(model), {"made": 0, "left": 0})

    def test_without_the_hook(self):
        saved = Shape._made_by
        model, _ = self.build(TWO)
        del Shape._made_by
        try:
            with cad_steps.watched():
                self.assertFalse(hasattr(Shape, "_made_by"))
        finally:
            Shape._made_by = saved

    def test_the_script_gets_what_it_got_before(self):
        def made():
            shaft = machining.shaft([(20, 30), (14, 20)], undercuts=True)
            with b.BuildPart() as built:
                b.Box(20, 20, 10)
                b.Box(5, 5, 20, mode=b.Mode.SUBTRACT)
                b.fillet(built.edges().filter_by(b.Axis.Z), 1)
            shapes = [shaft, built.part, (b.Box(5, 5, 5) + b.Pos(5, 0, 0) * b.Box(5, 5, 5)).clean()]
            return [(type(s).__name__, s.volume, s.area, len(s.faces()), len(s.edges())) for s in shapes]

        with cad_steps.watched():
            watched = made()
        self.assertEqual(watched, made())


if __name__ == "__main__":
    unittest.main()
