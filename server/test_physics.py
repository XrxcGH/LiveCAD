"""The physics against hand calculations. Needs build123d here and uv for server/physics.py."""
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import build123d as b
import numpy as np

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library"))
import worker
from cad_bodies import bodies
from cad_query import Build
from cad_script import parts_of
from motion import hinge, slide

worker.send = lambda message: None  # its progress lines
SERVER = Path(__file__).with_name("physics.py")
G = 9.80665
PLA = 1240e-9  # kg/mm3


def part(shape, label, material="pla"):
    shape.label = label
    if material:
        shape.material = material
    return shape


def box(label, size, at=(0, 0, 0), **kind):
    return part(b.Pos(*at) * b.Box(*size, **kind), label)


FROM_X = dict(align=(b.Align.MIN, b.Align.CENTER, b.Align.CENTER))


class Solver:
    """server/physics.py, kept running."""

    def __init__(self):
        self.process = subprocess.Popen(["uv", "run", "--quiet", "--script", str(SERVER)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding="utf-8")
        assert "ready" in json.loads(self.process.stdout.readline())

    def ask(self, job):
        self.process.stdin.write(json.dumps(job) + "\n")
        self.process.stdin.flush()
        while line := self.process.stdout.readline():
            message = json.loads(line)
            if "progress" not in message:
                return message
        raise AssertionError("the physics stopped")


def setUpModule():
    global SOLVER
    SOLVER = Solver()


def tearDownModule():
    SOLVER.process.stdin.close()
    SOLVER.process.wait(30)
    SOLVER.process.stdout.close()


class Physics(unittest.TestCase):
    def model(self, *children):
        """The bodies file of a machine made of these."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.makedirs(os.path.join(folder.name, "mesh"))
        os.makedirs(out := os.path.join(folder.name, "b1"))
        worker.save(*parts_of([(b.Compound(label="M", children=list(children)), "Model", None)]), folder.name, out, 1)
        path = os.path.join(folder.name, "bodies")
        bodies(Build(folder.name, 1), path)
        return path

    def ask(self, path, code, seconds=1):
        out = os.path.join(os.path.dirname(path), "out.json")
        return SOLVER.ask({"bodies": path, "code": code, "folder": None, "out": out, "seconds": seconds})

    def run_code(self, path, code, seconds=1):
        answer = self.ask(path, code, seconds)
        self.assertNotIn("error", answer)
        with open(os.path.join(os.path.dirname(path), "out.json"), encoding="utf-8") as f:
            return json.load(f), answer["summary"], answer["output"]

    def close(self, value, expected, share=0.01):
        self.assertAlmostEqual(value, expected, delta=share * abs(expected))

    def test_free_fall(self):
        path = self.model(box("Box", (50, 50, 50), (0, 0, 1000)))
        out, found, _ = self.run_code(path, 'free("M/Box")', 0.5)
        self.close(out["free"]["M/Box"][-1][14], -G * 1000 * 0.5**2 / 2)
        self.assertTrue(found["loose"]["M/Box"]["moving"])

    def test_pendulum_period(self):
        rod = hinge(box("Rod", (20, 20, 400), (0, 0, -200)), b.Axis((0, 0, 0), (0, 1, 0)), "Swing")
        tilt = math.radians(3)
        tilted = f"gravity({9806.65 * math.sin(tilt)}, 0, {-9806.65 * math.cos(tilt)})"
        out, _, _ = self.run_code(self.model(rod), tilted, 4)
        q = np.array(out["joints"]["Swing"])
        q -= (q.max() + q.min()) / 2
        up = np.flatnonzero((q[:-1] < 0) & (q[1:] >= 0))
        times = (up + q[up] / (q[up] - q[up + 1])) / 60
        inertia = (0.4**2 + 0.02**2) / 12 + 0.2**2  # per kg, about the hinge
        self.close(np.diff(times).mean(), 2 * math.pi * math.sqrt(inertia / (G * 0.2)))

    def arm(self, **kind):
        return hinge(box("Arm", (200, 20, 20), **FROM_X), b.Axis((0, 0, 0), (0, 1, 0)), "Shoulder", **kind)

    ARM = 200 * 20 * 20 * PLA  # kg

    def test_an_arm_held_level_and_loaded(self):
        path = self.model(self.arm(), box("Post", (20, 20, 20), (-40, 0, 0)))
        motor = 'motor("Shoulder", torque=0.5, speed=6000, ratio=50)\n'
        out, found, _ = self.run_code(path, motor)
        joint = found["joints"]["Shoulder"]
        self.close(abs(out["torque"]["Shoulder"][-1]), self.ARM * G * 0.1)
        self.assertAlmostEqual(joint["end"], 0, delta=0.1)
        self.close(joint["force"][0][2], self.ARM * G)
        self.close(joint["moment"][0][1], -self.ARM * G * 0.1)
        loaded = motor + 'load("M/Arm", 2, at=(200, 0, 0))\npush("M/Arm", (0, 0, -10), at=(200, 0, 0), start=0.5)'
        out, _, _ = self.run_code(path, loaded, 2)
        self.close(abs(out["torque"]["Shoulder"][25]), G * (self.ARM * 0.1 + 2 * 0.2))
        self.close(abs(out["torque"]["Shoulder"][-1]), G * (self.ARM * 0.1 + 2 * 0.2) + 10 * 0.2)

    def test_a_goal_is_reached_and_reported(self):
        code = 'motor("Shoulder", torque=0.5, speed=6000, ratio=50)\ngoal("Shoulder", -90, at=0.2)'
        _, found, _ = self.run_code(self.model(self.arm()), code, 2)
        goal = found["joints"]["Shoulder"]["goals"][0]
        self.assertAlmostEqual(found["joints"]["Shoulder"]["end"], -90, delta=0.2)
        self.assertLess(goal["settled"], 1)
        self.assertLess(goal["overshoot"], 2)
        self.assertGreater(found["energy_J"], self.ARM * G * 0.1)  # the center went up by 100 mm
        path = self.model(self.arm(), box("Stop", (20, 20, 20), (100, 0, 100)))
        for touching, reaches in (("", -90), ("touching(True)", -38)):
            _, found, _ = self.run_code(path, f"{code}\n{touching}", 2)
            self.assertAlmostEqual(found["joints"]["Shoulder"]["end"], reaches, delta=6, msg=touching)

    def wheel(self, **kind):
        disc = part(b.Cylinder(150, 40), "Disc")
        return self.model(hinge(disc, b.Axis.Z, "Wheel", **kind))

    def test_a_motor_spins_up_to_free_speed_and_stalls(self):
        motor = 'motor("Wheel", torque=0.5, speed=3000, ratio=10, efficiency=1, inertia=1e-4)\n'
        code = motor + 'def control(t, joints): return {"Wheel": 1}'
        mass = math.pi * 150**2 * 40 * PLA
        inertia = mass * 0.15**2 / 2 + 1e-4 * 10**2
        stall, free = 5.0, 300 * math.pi / 30
        out, found, _ = self.run_code(self.wheel(), code, 3)
        q = out["joints"]["Wheel"]
        tau = inertia * free / stall
        turned = lambda t: math.degrees(free * (t - tau * (1 - math.exp(-t / tau))))  # the closed form
        self.close(q[18] - q[12], turned(0.3) - turned(0.2))  # frames 12 and 18 are at 0.2 and 0.3 s
        self.close((q[-1] - q[-31]) * 2, 1800)
        self.assertLessEqual(found["joints"]["Wheel"]["stall"], 1)
        out, _, _ = self.run_code(self.wheel(), code + '\nfriction("Wheel", 0.5)', 3)
        self.close((out["joints"]["Wheel"][-1] - out["joints"]["Wheel"][-31]) * 2, 1800 * (1 - 0.5 / stall))
        out, found, _ = self.run_code(self.wheel(limits=(-10, 10)), code)
        self.close(out["torque"]["Wheel"][-1], stall)
        self.assertAlmostEqual(out["joints"]["Wheel"][-1], 10, delta=0.2)  # the limit stops it

    def test_a_slide_lifts_with_a_drum(self):
        car = slide(box("Weight", (100, 100, 100)), b.Axis.Z, "Lift")
        code = """
motor("Lift", torque=0.2, speed=3000, ratio=20, efficiency=1, radius=20)
def control(t, joints): return {"Lift": 1}"""
        out, found, _ = self.run_code(self.model(car), code)
        weight, stall, free = 1.24 * G, 0.2 * 20 / 0.02, 3000 * math.pi / 30 / 20 * 20
        height = out["joints"]["Lift"]
        self.close((height[-1] - height[-31]) * 2, free * (1 - weight / stall))
        self.close(out["torque"]["Lift"][-1], weight)
        # two motors of half the torque on a screw with the same travel per turn are the same drive
        same = code.replace("torque=0.2", "torque=0.1, count=2").replace("radius=20", f"lead={40 * math.pi}")
        again, _, _ = self.run_code(self.model(car), same)
        self.close(again["joints"]["Lift"][-1], height[-1], 0.001)

    def test_gears_follow_and_multiply_torque(self):
        first = hinge(part(b.Pos(0, 100, 0) * b.Cylinder(10, 10), "Pinion"), b.Axis((0, 100, 0), (0, 1, 0)), "Motor")
        second = hinge(part(b.Pos(0, 100, 0) * b.Cylinder(40, 10), "Wheel"), b.Axis((0, 100, 0), (0, 1, 0)), "Second",
                       follows=("Motor", -0.25))
        third = hinge(box("Arm", (200, 20, 20), **FROM_X), b.Axis((0, 0, 0), (0, 1, 0)), "Third",
                      follows=("Second", -1))
        path = self.model(first, second, third)
        code = 'motor("Motor", torque=0.5, speed=6000, ratio=10)\n'
        out, _, _ = self.run_code(path, code)
        self.close(abs(out["torque"]["Motor"][-1]), self.ARM * G * 0.1 / 4)
        out, _, _ = self.run_code(path, code + 'goal("Motor", 720, at=0.1)', 2)
        q = {name: np.array(values) for name, values in out["joints"].items()}
        self.assertAlmostEqual(q["Motor"][-1], 720, delta=2)
        self.assertLess(np.abs(q["Second"] + 0.25 * q["Motor"]).max(), 0.1)
        self.assertLess(np.abs(q["Third"] - 0.25 * q["Motor"]).max(), 0.1)

    def test_the_friction_angle(self):
        path = self.model(box("Block", (100, 100, 20), (0, 0, 10)))
        moved = {}
        over = 1.05 * math.atan(0.5)
        for name, angle in (("under", 0.95 * math.atan(0.5)), ("over", over), ("steep", math.radians(35))):
            code = (f'free("M/Block")\nfloor(grip=0.5)\n'
                    f'gravity({9806.65 * math.sin(angle)}, 0, {-9806.65 * math.cos(angle)})')
            out, _, _ = self.run_code(path, code)
            moved[name] = out["free"]["M/Block"][-1][12]
        self.assertLess(moved["under"], 2)
        self.close(moved["over"], 9806.65 * (math.sin(over) - 0.5 * math.cos(over)) / 2, 0.05)
        self.close(moved["steep"], 9806.65 * (math.sin(math.radians(35)) - 0.5 * math.cos(math.radians(35))) / 2, 0.05)

    def test_a_box_dropped_into_a_tray_stays_in_it(self):
        tray = part(b.Box(120, 120, 40) - b.Pos(0, 0, 10) * b.Box(100, 100, 40), "Tray")
        loose = part(b.Pos(25, -15, 100) * b.Rot(20, 30, 10) * b.Box(30, 30, 30), "Box")
        path = self.model(tray, loose)
        _, found, _ = self.run_code(path, 'free("M/Box")', 2)
        x, y, z = found["loose"]["M/Box"]["at"]
        self.assertLess(max(abs(x), abs(y)), 36, found)
        self.assertAlmostEqual(z, 5, delta=1)  # on the tray's floor at -10
        self.assertFalse(found["loose"]["M/Box"]["moving"])
        kept = os.listdir(os.path.join(os.path.dirname(path), "mesh"))
        self.assertEqual(sum(n.endswith(".coacd2.npz") for n in kept), 1, kept)

    def test_a_gripper_lifts_a_box(self):
        def pad(name, x, way):
            return slide(box(name, (10, 40, 40), (x, 0, 20)), b.Axis((x, 0, 20), (way, 0, 0)), name, limits=(0, 20))

        hand = b.Compound(label="Hand", children=[box("Bar", (100, 40, 10), (0, 0, 60)),
                                                  pad("Left", -30, 1), pad("Right", 30, -1)])
        slide(hand, b.Axis((0, 0, 0), (0, 0, 1)), "Lift", limits=(0, 200))
        path = self.model(hand, box("Box", (30, 30, 30), (0, 0, 15)))
        code = """
free("M/Box")
floor()
motor("Lift", torque=1, speed=3000, ratio=20, radius=15)
for side in ("Left", "Right"):
    motor(side, torque=0.05, speed=6000, ratio=20, radius=8)
    goal(side, 14, at=0.1)    # 4 mm past touching
goal("Lift", 100, at=1)"""
        _, found, _ = self.run_code(path, code, 2.5)
        self.assertAlmostEqual(found["loose"]["M/Box"]["at"][2], 115, delta=5, msg=found)

    def test_a_tall_block_tips_only_above_its_limit(self):
        path = self.model(box("Tower", (50, 50, 200), (0, 0, 100)))
        limit = 50 * 50 * 200 * PLA * G * 25 / 200
        for share, tips in ((0.9, False), (1.2, True)):
            code = f'stand()\nfloor()\npush("M/Tower", ({share * limit}, 0, 0), at=(-25, 0, 200))'
            out, _, _ = self.run_code(path, code, 2)
            upright = out["base"][-1][10]  # the z part of where its own z axis points
            self.assertEqual(upright < 0.9, tips, (share, upright))

    def test_control_sees_the_joints(self):
        code = """
motor("Shoulder", torque=0.5, speed=6000, ratio=50)
every(0.25)
def control(t, joints):
    print(round(t, 2), round(joints["Shoulder"].value), [round(float(v)) for v in joints.at("M/Arm")])
    return {"Shoulder": 0}"""
        _, _, printed = self.run_code(self.model(self.arm()), code, 0.5)
        self.assertEqual(printed.splitlines()[0], "0.0 0 [100, 0, 0]")
        self.assertEqual(len(printed.splitlines()), 2)

    def test_the_code_imports_from_its_folder(self):
        path = self.model(self.arm())
        folder = os.path.dirname(path)
        Path(folder, "helper.py").write_text("DUTY = 0.25\n", encoding="utf-8")
        job = {"bodies": path, "code": "from helper import DUTY\nprint(DUTY)", "folder": folder,
               "out": os.path.join(folder, "out.json"), "seconds": 0.1}
        self.assertEqual(SOLVER.ask(job)["output"], "0.25\n")

    def test_errors_in_plain_words(self):
        gear = hinge(box("Gear", (10, 10, 10), (50, 0, 0)), b.Axis((50, 0, 0), (0, 0, 1)), "Gear",
                     follows=("Shoulder", 2))
        path = self.model(self.arm(limits=(-10, 10)), gear)
        motor = 'motor("Shoulder", torque=1, speed=1000)\n'
        for code, said in (
                ('motor("Elbow", torque=1, speed=1)', "Line 1: There is no joint Elbow. The joints: Shoulder, Gear."),
                ('\nmotor("Gear", torque=1, speed=1)', "Line 2: Gear follows Shoulder: drive that one."),
                ('goal("Shoulder", 5)', "Line 1: Shoulder has no motor"),
                (motor + 'goal("Shoulder", 20)', "Line 2: Shoulder goes from -10 to 10, not to 20."),
                ('free("M/Lid")', "Line 1: There is no part M/Lid. Parts and assemblies: M, M/Arm, M/Gear."),
                ('free("M/Arm")', "Line 1: M/Arm moves with the joint Shoulder"),
                ('x = 1\ny = z', "Line 2: NameError"),
                ('def (', "Line 1: SyntaxError"),
                ('def control(t, joints):\n    return {"Shoulder": 1}', "control drives Shoulder, which has no motor."),
                (motor + 'def control(t, joints):\n    1 / 0', "Line 3: ZeroDivisionError")):
            answer = self.ask(path, code)
            self.assertIn(said, answer.get("error", answer), code)

    def test_a_blow_up_is_caught(self):
        path = self.model(box("Box", (10, 10, 10)))
        answer = self.ask(path, 'free("M/Box")\npush("M/Box", (1e9, 0, 0), start=0.2)')
        self.assertRegex(answer["error"], r"blew up at 0\.2\d* s at the loose M/Box")

    def test_a_part_without_mass(self):
        parts = [part(b.Pos(20 * n) * b.Box(10, 10, 10), f"P{n}", None) for n in range(7)]
        with self.assertRaisesRegex(ValueError, r"no mass: M/P0, .*M/P4 and 2 more"):
            self.model(*parts)

    def test_sixty_parts_and_six_joints_in_time(self):
        link = None
        for n in reversed(range(6)):
            parts = [box(f"P{k}", (8, 20, 20), (100 * n + 5 + 10 * k, 0, 500)) for k in range(10)]
            link = b.Compound(label=f"L{n}", children=parts + ([link] if link else []))
            hinge(link, b.Axis((100 * n, 0, 500), (0, 1, 0)), f"J{n}")
        path = self.model(link)
        drive = 'motor("J{0}", torque=2, speed=6000, ratio=100)\ngoal("J{0}", 10)\n'
        code = "floor()\n" + "".join(drive.format(n) for n in range(6))
        began = time.monotonic()
        self.run_code(path, code, 1)
        taken = time.monotonic() - began
        print(f"\n60 parts and 6 joints: {taken:.2f} s for 1 s", file=sys.stderr)
        self.assertLess(taken, 3)  # under 1 s on an idle machine

    # Where a real machine is stiff, at small and large sizes: cubes of 5 g, 50 g, and 50 kg
    SIZES = (16, 34, 343)

    def test_friction_holds_and_stops(self):
        for size in self.SIZES:
            weight = size**3 * PLA * G
            path = self.model(slide(box("W", (size,) * 3), b.Axis.Z, "Lift"))
            out, _, _ = self.run_code(path, f'friction("Lift", {1.6 * weight})', 2)
            self.assertLess(abs(out["joints"]["Lift"][-1]), 0.05, size)
        path = self.model(slide(box("W", (100, 100, 100)), b.Axis.X, "X"))
        out, _, _ = self.run_code(path, 'friction("X", 5)\npush("M/W", (10, 0, 0), end=0.5)', 2)
        mass = 100**3 * PLA
        speed = (10 - 5) / mass * 0.5
        self.close(out["joints"]["X"][-1], 1000 * (speed * 0.25 + speed**2 / 2 / (5 / mass)))

    def test_limits_and_gears_do_not_give(self):
        for size in (25, 116, 544):  # arms of 5 g, 0.5 kg, and 50 kg
            arm = hinge(box("Arm", (size, size / 2, size / 2), **FROM_X), b.Axis((0, 0, 0), (0, 1, 0)), "S",
                        limits=(-10, 10))
            mass = size**3 / 4 * PLA
            stall = 20 * mass * G * size / 2000
            out, _, _ = self.run_code(self.model(arm), f'motor("S", torque={stall}, speed=600, efficiency=1)\n'
                                      'def control(t, joints): return {"S": 1}')
            self.assertAlmostEqual(out["joints"]["S"][-1], 10, delta=0.1, msg=size)

    def test_a_block_does_not_sink(self):
        for size in self.SIZES:
            path = self.model(box("Block", (size,) * 3, (0, 0, size / 2)))
            out, _, _ = self.run_code(path, 'free("M/Block")\nfloor()')
            self.assertAlmostEqual(out["free"]["M/Block"][-1][14], 0, delta=0.05, msg=size)  # how far it has moved
        # 50 kg on a plate of 5 g: the lighter the part in between, the more a soft contact lets it in
        path = self.model(box("Plate", (60, 60, 2), (0, 0, 1)), box("Block", (343,) * 3, (0, 0, 173.5)))
        out, _, _ = self.run_code(path, 'free("M/Plate")\nfree("M/Block")\nfloor()')
        self.assertGreater(out["free"]["M/Block"][-1][14], -0.6)

    def test_a_follower_holds_what_its_driver_holds(self):
        pinion = hinge(part(b.Pos(0, 100, 0) * b.Cylinder(5, 10), "Pinion"), b.Axis((0, 100, 0), (0, 1, 0)), "Motor")
        arm = hinge(box("Arm", (500, 20, 20), **FROM_X), b.Axis((0, 0, 0), (0, 1, 0)), "Out", follows=("Motor", 0.01))
        out, found, _ = self.run_code(self.model(pinion, arm), 'motor("Motor", torque=2, speed=6000)\n'
                                      'load("M/Arm", 5, at=(500, 0, 0))', 2)
        moment = (500 * 20 * 20 * PLA * 0.25 + 5 * 0.5) * G
        self.assertLess(np.abs(np.array(out["joints"]["Out"]) - 0.01 * np.array(out["joints"]["Motor"])).max(), 0.01)
        self.assertAlmostEqual(out["joints"]["Out"][-1], 0, delta=0.01)
        self.close(out["torque"]["Motor"][-1], -0.01 * moment)
        self.close(found["joints"]["Out"]["drive"][0], moment)
        self.assertEqual(sum("pitch radius" in note for note in found["notes"]), 1)

    def test_touching_when_both_sides_move(self):
        stop = box("Stop", (20, 20, 20), (100, 0, 100))
        foot = box("Foot", (300, 300, 50), (-100, 0, -100))
        code = 'motor("Shoulder", torque=0.5, speed=6000, ratio=50)\ngoal("Shoulder", -90, at=0.2)\ntouching(True)\n'
        standing = self.model(self.arm(), stop, foot)
        car = b.Compound(label="Car", children=[box("Plate", (40, 40, 10), (0, 0, -40)), stop, self.arm()])
        slide(car, b.Axis.X, "X", limits=(0, 100))
        for path, more in ((standing, "stand()\nfloor(z=-125)"), (self.model(car), "")):
            _, found, _ = self.run_code(path, code + more, 1.5)
            self.assertAlmostEqual(found["joints"]["Shoulder"]["end"], -38, delta=6, msg=more)

    def test_holes_are_open(self):
        plate = part(b.Box(100, 100, 20) - b.Cylinder(20, 40), "Plate")
        ball = part(b.Pos(0, 0, 60) * b.Sphere(10), "Ball")
        _, found, _ = self.run_code(self.model(plate, ball), 'free("M/Ball")', 0.5)
        self.close(found["loose"]["M/Ball"]["at"][2], 60 - G * 125)
        pin = part(b.Cylinder(18, 30), "Pin")
        path = self.model(plate, pin, box("Table", (200, 200, 10), (0, 0, -20)))
        _, found, _ = self.run_code(path, 'free("M/Pin")')
        self.assertAlmostEqual(found["loose"]["M/Pin"]["at"][2], 0, delta=0.5, msg=found)
        self.assertFalse(found["loose"]["M/Pin"]["moving"])

    def test_thin_sheet_stops_what_falls(self):
        for sheet, high in ((1.5, 100), (1.5, 1000), (3, 2000)):
            path = self.model(box("Sheet", (100, 100, sheet)), box("Nut", (10, 10, 5), (0, 0, high)))
            _, found, _ = self.run_code(path, 'free("M/Nut")')
            self.assertGreater(found["loose"]["M/Nut"]["at"][2], 0, (sheet, high, found))
            self.assertNotIn("notes", found)
        _, found, _ = self.run_code(path, 'free("M/Nut")\npush("M/Nut", (0, 0, -1))', 0.1)
        self.assertIn("may have passed through it", found["notes"][0])

    def test_a_floor_or_an_overlap_that_would_throw(self):
        path = self.model(box("Box", (100, 100, 100)), box("Peg", (20, 20, 20), (55, 0, 0)))
        for code, said in (('free("M/Box")\nfloor()', "reaches down to z = -50 mm: write floor(z=-50)"),
                           ('stand()\nfloor()', "write floor(z=-50)"),
                           ('free("M/Peg")', "M/Box and M/Peg overlap by 5 mm as built")):
            self.assertIn(said, self.ask(path, code).get("error", ""), code)
        self.run_code(path, 'floor()', 0.1)  # fixed to the ground, nothing is thrown

    def test_a_floor_alone_needs_no_cutting(self):
        path = self.model(part(b.Cylinder(40, 10) - b.Cylinder(20, 10), "Ring"))
        self.run_code(path, "stand()\nfloor(z=-5)", 0.1)
        self.assertEqual([n for n in os.listdir(os.path.join(os.path.dirname(path), "mesh")) if "coacd" in n], [])

    def test_a_fast_spindle_far_from_the_center(self):
        def spindle(name, x):
            disc = part(b.Pos(x, 0, 0) * b.Cylinder(20, 20), name)
            return hinge(disc, b.Axis((x, 0, 0), (0, 0, 1)), name)

        # two spindles 600 mm apart: each is 300 mm from the center of mass of the two
        path = self.model(box("Base", (700, 60, 20), (0, 0, -40)), spindle("A", -300), spindle("B", 300))
        code = ('motor("A", torque=1, speed=24000, efficiency=1)\nmotor("B", torque=1, speed=24000, efficiency=1)\n'
                'def control(t, joints): return {"A": 1, "B": 1}')
        _, found, _ = self.run_code(path, code)
        self.close(found["joints"]["A"]["speed"], 24000 * 6)

    def test_the_moment_of_a_slide_goes_along(self):
        carriage = slide(box("Weight", (100, 100, 100), (200, 0, 0)), b.Axis((0, 0, 0), (1, 0, 0)), "X")
        out, found, _ = self.run_code(self.model(carriage), 'motor("X", torque=1, speed=600, radius=20)\n'
                                      'goal("X", 300)', 2)
        self.close(out["joints"]["X"][-1], 300)
        # the weight is 200 mm from the joint's point when built, and stays so from the point that moves with it
        self.close(np.linalg.norm(found["joints"]["X"]["moment"][0]), 100**3 * PLA * G * 0.2)

    def test_what_is_printed_survives_an_error_and_an_exit(self):
        path = self.model(self.arm())
        for code, said in (('print("five")\nmotor("X", torque=1, speed=1)', "Line 2: There is no joint X"),
                           ('print("five")\nimport sys\nsys.exit(1)', "Line 3: SystemExit: 1"),
                           ('print("five")\nraise KeyboardInterrupt', "Line 2: KeyboardInterrupt")):
            answer = self.ask(path, code)
            self.assertIn(said, answer["error"])
            self.assertEqual(answer["output"], "five\n")

    def test_notes_grip_and_energy(self):
        path = self.model(self.arm())
        code = 'motor("Shoulder", torque=0.5, speed=6000, ratio=50, efficiency={})\ngoal("Shoulder", -90)\n'
        _, full, _ = self.run_code(path, code.format(1))
        _, half, _ = self.run_code(path, code.format(0.5) + 'goal("Shoulder", 0, at=2)')
        self.close(half["energy_J"], 2 * full["energy_J"], 0.05)
        self.assertEqual(half["notes"], ["The goal of Shoulder at 2 s starts after the run ends at 1 s, "
                                         "so it does nothing."])
        # a grip set on a part wins over the floor's: at 0.1 the block slides where the floor's 0.9 would hold it
        path = self.model(box("Block", (100, 100, 20), (0, 0, 10)))
        code = 'free("M/Block")\nfloor(grip=0.9)\ngrip("M/Block", 0.1)\ngravity(4000, 0, -9806.65)'
        out, _, _ = self.run_code(path, code)
        self.close(out["free"]["M/Block"][-1][12], (4000 - 0.1 * 9806.65) / 2, 0.05)


if __name__ == "__main__":
    unittest.main()
