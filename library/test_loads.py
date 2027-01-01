"""The loads of a study from a run that was simulated before, against hand calculations. No simulation runs here."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from build123d import *

import strength
from strength import force, from_run, study


def joint(kind, point, direction, on=None):
    return {"kind": kind, "point": point, "direction": direction, "on": on}


def then(value, force, moment, drive=0, weight=(1, 0, 0, 0)):
    return {"value": value, "force": force, "moment": moment, "drive": drive, "weight": weight}


def instant(raw, joints, pull=(0, 0, -1), size=1):
    return {"t": 1, "raw": raw, "size": size, "center": [80, 0, 100], "pull": pull, "turning": [0, 2, 0], "speeding": [0, -30, 0], "joints": joints}


# A base carries an arm on its shoulder and a drum. The arm carries a forearm on its elbow and a carriage that reaches.
JOINTS = {"Shoulder": joint("hinge", [0, 0, 100], [0, 1, 0]), "Drum": joint("hinge", [0, 50, 0], [0, 1, 0]),
          "Elbow": joint("hinge", [200, 0, 100], [0, 0, 1], "Shoulder"), "Reach": joint("slide", [150, 0, 100], [1, 0, 0], "Shoulder")}
SWING = {"Shoulder": then(20, [0, 0, 50], [0, -6, 0]), "Drum": then(0, [0, 0, 7], [0, 0, 0]),
         "Elbow": then(90, [10, 0, 30], [0, 4, 2], weight=[3, 260, 0, 130]), "Reach": then(50, [1, 2, 3], [0, 0.3, 0], weight=[1, 150, 20, 100])}
STOP = {"Shoulder": then(0, [0, 0, 60], [0, -5, 0]), "Drum": then(0, [0, 0, 8], [0, 9, 0]),
        "Elbow": then(0, [0, 0, 40], [0, 0, 0], weight=[4, 200, 0, 130]), "Reach": then(0, [0, 0, 4], [0, 0, 0])}
LOADS = {"Shoulder": {"moment": instant(1.2, SWING, (0.5, 0, -1.5), 6), "force": instant(3, STOP, (0, 0, -2), 60)},
         "Drum": {"moment": instant(1, STOP, size=9), "force": instant(1, STOP, size=8)}}
RUN = {"id": "one", "build": 3, "seconds": 3, "standing": False, "gravity": [0, 0, -1], "weights": {}, "joints": JOINTS, "loads": LOADS}
PIN, RAIL, EAR = "pin faces", "rail faces", "ear faces"


class Loads(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name, "machine.loads.json")
        main = types.ModuleType("__main__")
        main.__file__ = str(Path(folder.name, "machine.py"))
        self.addCleanup(sys.modules.__setitem__, "__main__", sys.modules["__main__"])
        sys.modules["__main__"] = main
        self.keep(Lift=RUN)

    def keep(self, **runs):
        self.file.write_text(json.dumps(runs), "utf-8")

    def sum_of(self, loads, faces, point):
        """(force, moment about the point) of the loads on these faces."""
        mine = [load for load in loads if load.get("faces") == faces]
        return (sum(np.array(load["force"]) for load in mine),
                sum(np.cross(np.subtract(load["at"], point), load["force"]) for load in mine))

    def pull(self, loads):
        [found] = [load["acceleration"] for load in loads if "acceleration" in load]
        return found

    def test_the_part_gets_the_opposite_in_its_own_axes(self):
        loads = from_run("Lift", "Shoulder", {"Elbow": PIN, "Reach": RAIL})
        # A quarter turn about Z takes x to y and y to -x: (10, 0, 30) acts on the forearm as (0, 10, 30) in the axes of
        # the arm, and the arm gets the opposite. So with the moment, in N mm: (0, 4, 2) N m is (-4, 0, 2) there.
        pushed, turned = self.sum_of(loads, PIN, (200, 0, 100))
        np.testing.assert_allclose(pushed, (0, -10, -30), atol=1e-9)
        np.testing.assert_allclose(turned, (4000, 0, -2000), atol=1e-6)
        # a slide turns nothing, and its point has gone along by 50 mm
        pushed, turned = self.sum_of(loads, RAIL, (200, 0, 100))
        np.testing.assert_allclose(pushed, (-1, -2, -3), atol=1e-9)
        np.testing.assert_allclose(turned, (0, -300, 0), atol=1e-6)
        self.assertEqual(self.pull(loads), (0.5, 0, -1.5))
        self.assertEqual(len(loads), 7)
        # The force is at the center of what the joint moves. That of the forearm was 60 mm out along x and 30 mm up, and is
        # out along y now. That of the carriage has gone along.
        for faces, at, kg in ((PIN, (200, 60, 130), 3), (RAIL, (200, 20, 100), 1)):
            first, *couple = (load for load in loads if load.get("faces") == faces)
            np.testing.assert_allclose(first["at"], at, atol=1e-9)
            self.assertEqual([load.get("inert") for load in (first, *couple)], [kg, None, None])
        # the moment is a couple: two opposite forces 100 mm apart
        _, one, other = (load for load in loads if load.get("faces") == PIN)
        self.assertAlmostEqual(np.linalg.norm(np.subtract(one["at"], other["at"])), 100)
        np.testing.assert_allclose(np.add(one["force"], other["force"]), 0, atol=1e-12)

    def test_a_turn_that_is_not_about_z(self):
        # a third of a turn about (1, 1, 1) takes x to y, y to z, and z to x
        joints = {**JOINTS, "Elbow": joint("hinge", [0, 0, 0], [3**-0.5] * 3, "Shoulder")}
        swing = {**SWING, "Elbow": then(120, [1, 2, 3], [0, 0, 1])}
        loads = {"Shoulder": {"moment": instant(1, swing)}}
        self.keep(Lift={**RUN, "joints": joints, "loads": loads})
        pushed, turned = self.sum_of(from_run("Lift", "Shoulder", {"Elbow": PIN}), PIN, (0, 0, 0))
        np.testing.assert_allclose(pushed, (-3, -1, -2), atol=1e-9)
        np.testing.assert_allclose(turned, (-1000, 0, 0), atol=1e-6)

    def test_a_weight_is_one_force_at_its_center(self):
        # 40 N that turn on a post, 100 mm beside the axis at z = 950, wherever on that line its point is given
        for z in (0, 500, 1000):
            joints = {"Turn": joint("hinge", [0, 0, z], [0, 0, 1])}
            rest = instant(1, {"Turn": then(0, [0, 0, 40], [0, -4, 0], weight=[4, 100, 0, 950])})
            self.keep(Lift={**RUN, "joints": joints, "loads": {"Turn": {"moment": rest, "force": rest}}})
            [pull, load] = from_run("Lift", None, {"Turn": PIN})
            del load["from"]
            self.assertEqual(load, {"faces": PIN, "force": (0, 0, -40), "at": (100, 0, 950), "inert": 4})

    def test_the_couple_pushes_along_the_force_of_the_joint(self):
        # A push of 40 N 100 mm beyond the elbow, on a forearm whose center is at the elbow. How the arm buckles goes with
        # the sum of each point times its force, which is then that of the push where it is.
        swing = {**SWING, "Elbow": then(0, [0, 0, 40], [0, -4, 0], weight=[1, 200, 0, 100])}
        self.keep(Lift={**RUN, "loads": {"Shoulder": {"moment": instant(1, swing)}}})
        loads = [load for load in from_run("Lift", "Shoulder", {"Elbow": PIN}) if "force" in load]
        self.assertEqual(len(loads), 3)
        np.testing.assert_allclose(sum(np.outer(load["at"], load["force"]) for load in loads),
                                   np.outer((300, 0, 100), (0, 0, -40)), atol=1e-6)
        # a moment about the force, or without one, has no such direction
        for pushed in ([0, 0, 40], [0, 0, 0]):
            swing["Elbow"] = then(0, pushed, [0, 0, 3], weight=[1, 200, 0, 100])
            self.keep(Lift={**RUN, "loads": {"Shoulder": {"moment": instant(1, swing)}}})
            turned = self.sum_of(from_run("Lift", "Shoulder", {"Elbow": PIN}), PIN, (200, 0, 100))[1]
            np.testing.assert_allclose(turned, (0, 0, -3000), atol=1e-6)

    def test_what_teeth_or_a_belt_give_is_not_passed_on(self):
        # 2 N m about the elbow's Z and 1 N along the rail come from them, and not through the arm
        swing = {**SWING, "Elbow": then(90, [10, 0, 30], [0, 4, 2], 2), "Reach": then(50, [1, 2, 3], [0, 0.3, 0], 1)}
        self.keep(Lift={**RUN, "loads": {"Shoulder": {"moment": instant(1, swing)}}})
        loads = from_run("Lift", "Shoulder", {"Elbow": PIN, "Reach": RAIL})
        np.testing.assert_allclose(self.sum_of(loads, PIN, (200, 0, 100)), [(0, -10, -30), (4000, 0, 0)], atol=1e-6)
        np.testing.assert_allclose(self.sum_of(loads, RAIL, (200, 0, 100)), [(0, -2, -3), (0, -300, 0)], atol=1e-6)

    def test_share_is_of_what_is_carried_and_not_of_the_own_mass(self):
        loads = from_run("Lift", "Shoulder", {"Elbow": PIN}, share=0.5)
        pushed, turned = self.sum_of(loads, PIN, (200, 0, 100))
        np.testing.assert_allclose(pushed, (0, -5, -15), atol=1e-9)
        np.testing.assert_allclose(turned, (2000, 0, -1000), atol=1e-6)
        self.assertEqual(loads[1]["inert"], 1.5)
        self.assertEqual(self.pull(loads), (0.5, 0, -1.5))

    def test_the_instant_of_the_largest_force(self):
        loads = from_run("Lift", "Shoulder", {"Elbow": PIN}, peak="force")
        pushed, turned = self.sum_of(loads, PIN, (200, 0, 100))
        np.testing.assert_allclose(pushed, (0, 0, -40), atol=1e-9)
        self.assertEqual(len(loads), 2)  # no couple without a moment
        self.assertEqual(self.pull(loads), (0, 0, -2))
        source = loads[0]["from"]
        self.assertEqual((source["raw"], source["held"]), (3, 60))

    def test_a_part_on_the_fixed_frame(self):
        loads = from_run("Lift", None, {"Shoulder": EAR, "Drum": PIN})
        # 9 N m through the drum is more than 6 N m through the shoulder, so it is the instant of the drum
        np.testing.assert_allclose(self.sum_of(loads, EAR, (0, 0, 100)), [(0, 0, -60), (0, 5000, 0)], atol=1e-6)
        np.testing.assert_allclose(self.sum_of(loads, PIN, (0, 50, 0)), [(0, 0, -8), (0, -9000, 0)], atol=1e-6)
        self.assertEqual(self.pull(loads), (0, 0, -1))  # it stands still
        self.assertNotIn("about", loads[0])
        np.testing.assert_allclose(self.sum_of(from_run("Lift", None, {"Shoulder": EAR}), EAR, (0, 0, 100))[1], (0, 6000, 0), atol=1e-6)
        self.assertEqual([list(load) for load in from_run("Lift", None, {})], [["acceleration", "from"]])

    def test_the_instant_for_a_part_on_the_frame_is_without_the_teeth(self):
        # A plate holds a motor on the drum, and the shoulder. Most goes through the drum when it stops, but 29.5 N m of the
        # teeth hide what the motor turns on the plate with when it starts: 13.4 + 29.5 = 42.9 N m.
        start = {**SWING, "Drum": then(0, [0, 0, 7], [0, 13.4, 0], -29.5), "Shoulder": then(0, [0, 0, 50], [0, -20, 0])}
        stop = {**SWING, "Drum": then(0, [0, 0, 7], [0, 15, 0]), "Shoulder": then(0, [0, 0, 50], [0, -30, 0])}
        drum = {"moment": instant(1, stop, size=15), "force": instant(1, stop, size=7), "frame": {"moment": instant(1.3, start, size=42.9)}}
        self.keep(Lift={**RUN, "loads": {"Drum": drum, "Shoulder": {"moment": instant(1, stop, size=30), "force": instant(1, stop, size=50)}}})
        loads = from_run("Lift", None, {"Shoulder": EAR, "Drum": PIN})  # the 42.9 N m are more than the 30 of the shoulder
        np.testing.assert_allclose(self.sum_of(loads, PIN, (0, 50, 0))[1], (0, -42900, 0), atol=1e-6)
        np.testing.assert_allclose(self.sum_of(loads, EAR, (0, 0, 100))[1], (0, 20000, 0), atol=1e-6)
        self.assertEqual(loads[0]["from"]["raw"], 1.3)
        # what the drum moves is held with the teeth at work on it
        self.assertEqual(from_run("Lift", "Drum", {})[0]["from"]["raw"], 1)

    def test_without_a_moment_the_largest_force_counts(self):
        # two lifts with the weight right on the line: one that stands with something small turning on it, and one that starts
        joints = {name: joint("slide", [x, 0, 0], [0, 0, 1]) for name, x in (("Stands", 0), ("Starts", 300))}
        both = {"Stands": then(0, [0, 0, 98], [0, 0, 0]), "Starts": then(5, [0, 0, 531], [0, 0, 0])}
        rest = {"Stands": then(0, [0, 0, 98], [0, 0, 0.05]), "Starts": then(0, [0, 0, 98], [0, 0, 0])}
        self.keep(Lift={**RUN, "joints": joints, "loads": {name: {"moment": instant(1, one, size=turn), "force": instant(1, one, size=push)}
                                                          for name, one, turn, push in (("Stands", rest, 0.05, 98), ("Starts", both, 0, 531))}})
        loads = from_run("Lift", None, {"Stands": PIN, "Starts": RAIL})
        np.testing.assert_allclose(self.sum_of(loads, RAIL, (300, 0, 0))[0], (0, 0, -531), atol=1e-6)

    def test_a_part_that_carries_no_joint(self):
        [load] = from_run("Lift", "Shoulder", {})
        self.assertEqual(load["acceleration"], (0.5, 0, -1.5))
        self.assertEqual([load[key] for key in ("about", "turning", "speeding")], [[80, 0, 100], [0, 2, 0], [0, -30, 0]])
        self.assertEqual(load["from"], {"run": "Lift", "id": "one", "holder": "Shoulder", "carried": [], "raw": 1.2, "held": 50})

    def test_errors_in_plain_words(self):
        self.keep(Lift=RUN, Drop={**RUN, "standing": True})
        for arguments, said in (
                (("Lower", "Shoulder", {}), r"no run 'Lower' in machine.loads.json, which has 'Lift', 'Drop'.*simulate\(name='Lower'\)"),
                (("Lift", "Wrist", {}), "no joint 'Wrist'. Its joints: Shoulder, Drum, Elbow, Reach. If the machine has changed "
                                        r"since, take from_run out of the machine's script, save it, call simulate\(name='Lift'\)"),
                (("Lift", "Shoulder", {"Wrist": PIN}), "no joint 'Wrist'"),
                (("Lift", "Shoulder", {"Drum": PIN}), "Drum is not on Shoulder, but on the fixed frame. On Shoulder: Elbow, Reach. If the machine"),
                (("Lift", None, {"Elbow": PIN}), "Elbow is not on the fixed frame, but on Shoulder. On the fixed frame: Shoulder, Drum."),
                (("Lift", "Shoulder", {}, "torque"), '"moment" or "force"'),
                (("Lift", "Shoulder", {}, "moment", 2), "at most 1, not 2"),
                (("Drop", None, {"Drum": PIN}), r"'Drop' used stand\(\)")):
            self.assertRaisesRegex(ValueError, said, from_run, *arguments)
        from_run("Drop", "Shoulder", {"Elbow": PIN})  # what a joint moves is not on the frame
        before = {"Shoulder": {"moment": {k: v for k, v in LOADS["Shoulder"]["moment"].items() if k != "size"}}}  # a run without what is compared
        nowhere = {name: {k: v for k, v in one.items() if k != "weight"} for name, one in SWING.items()}  # and without the centers
        for bad in ({}, [], {k: v for k, v in RUN.items() if k != "loads"}, {**RUN, "loads": before},
                    {**RUN, "loads": {"Shoulder": {"moment": instant(1, nowhere)}}}):
            self.keep(Lift=bad)
            self.assertRaisesRegex(ValueError, "'Lift' in machine.loads.json is damaged", from_run, "Lift", "Shoulder", {})
        self.file.write_text(json.dumps({"Lift": RUN}), "utf-8-sig")  # as some editors save it
        from_run("Lift", "Shoulder", {})
        self.file.write_text("{", "utf-8")
        self.assertRaisesRegex(ValueError, "damaged", from_run, "Lift", "Shoulder", {})
        self.file.unlink()
        self.assertRaisesRegex(ValueError, "which has none", from_run, "Lift", "Shoulder", {})
        del sys.modules["__main__"].__file__
        self.assertRaisesRegex(ValueError, "in the model's script", from_run, "Lift", "Shoulder", {})

    def test_a_file_that_is_being_written_is_read_again(self):
        text, busy = self.file.read_text("utf-8"), PermissionError(13, "in use")
        with mock.patch.object(strength.time, "sleep"), mock.patch.object(Path, "read_text", side_effect=[busy, busy, text, busy, busy, busy]):
            self.assertEqual(len(from_run("Lift", "Shoulder", {})), 1)
            self.assertRaises(PermissionError, from_run, "Lift", "Shoulder", {})

    def test_a_part_in_a_group_that_stands_elsewhere(self):
        alu = dict(E=68000, nu=0.33, yield_=270, density=2.7)
        half = Pos(0, 0, 100) * Rot(0, 0, 90) * Compound(label="Half", children=[Pos(0, -100, 0) * Box(20, 200, 20)])
        [arm] = half.children  # from x = 0 to 200 at z = 100 in the model, where its Y points
        ends = arm.faces().sort_by(Axis.Y)
        study(arm, ends[-1], [*from_run("Lift", "Shoulder", {"Elbow": ends[0]}), force(ends[0], (0, -5, 0))], material=alu)
        pull, pushed, *_, by_hand = arm.study["loads"]
        # the model's X is the other way along the arm's Y, and its Y is the arm's X
        np.testing.assert_allclose(pushed["at"], (60, -100, 30), atol=1e-9)
        np.testing.assert_allclose(pushed["force"], (-10, 0, -30), atol=1e-9)
        for key, value in {"acceleration": (0, -0.5, -1.5), "about": (0, 20, 0), "turning": (2, 0, 0), "speeding": (-30, 0, 0)}.items():
            np.testing.assert_allclose(pull[key], value, atol=1e-9, err_msg=key)
        np.testing.assert_allclose(by_hand["force"], (0, -5, 0), atol=1e-9)  # in the group, as the faces are
        place = arm.global_location.wrapped.Transformation()  # which is the part's matrix in the build
        np.testing.assert_allclose(np.reshape(pull["from"]["place"], (4, 4)).T[:3],
                                   [[place.Value(row, column) for column in range(1, 5)] for row in range(1, 4)], atol=1e-9)

    def test_a_study_takes_them_with_others(self):
        arm = Pos(100, 0, 100) * Box(200, 20, 20)
        ends = arm.faces().sort_by(Axis.X)
        loads = [*from_run("Lift", "Shoulder", {"Elbow": ends[-1]}), force(ends[-1], (0, 0, -1))]
        study(arm, ends[0], loads, material=dict(E=68000, nu=0.33, yield_=270, density=2.7))
        kept = arm.study["loads"]
        self.assertEqual(["from" in load for load in kept], [True] * 4 + [False])
        np.testing.assert_allclose(kept[1]["at"], (100, 60, 30), atol=1e-9)  # in the part's own axes
        place = kept[0]["from"]["place"]
        np.testing.assert_allclose(place, [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 100, 0, 100, 1], atol=1e-9)
        text = json.dumps(arm.study)
        study(arm, ends[0], [*from_run("Lift", "Shoulder", {"Elbow": ends[-1]}), loads[-1]], material=dict(E=68000, nu=0.33, yield_=270, density=2.7))
        self.assertEqual(json.dumps(arm.study), text)
        # a pull by hand would leave out what the joints carry
        self.assertRaisesRegex(ValueError, "does not pull on what the joints of from_run", study, arm, ends[0],
                               [*loads, strength.acceleration((0, 0, -20))], material=dict(E=68000, nu=0.33, yield_=270, density=2.7))
        # the same numbers from another run are solved once, and the solver never hears of the run
        asked = []
        solver = types.SimpleNamespace(ask=lambda job: asked.append(job) or {"safety": 3})
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, LIVE_CAD_KEEP=folder), \
                mock.patch.object(strength, "solver", return_value=solver):
            strength.solve(arm)
            for load in arm.study["loads"][:-1]:
                load["from"]["id"] = "two"
            strength.solve(arm)
        self.assertEqual(len(asked), 1)
        self.assertEqual([load for load in asked[0]["study"]["loads"] if "from" in load], [])


if __name__ == "__main__":
    unittest.main()
