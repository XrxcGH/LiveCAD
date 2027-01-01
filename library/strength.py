"""Stress, buckling, and natural frequency of one part for build123d scripts. Millimeters, N, MPa, degrees.

    study(part, fixed=part.faces().sort_by(Axis.X)[0], loads=[force(end, (0, 0, -100))])
    print(solve(part).safety)

One part at a time: nothing is assembled, so give what the neighbors do to it as loads, by hand or with from_run(),
which takes them from a simulation. Fixed faces are clamped, which is stiffer than any real bolt or weld. Every study
also gives the factor on the loads at which the part buckles, which must reach safety, and its lowest natural frequency
as it is held, with what carried() and from_run() put on it. Buckling is the linear kind, of a perfect shape: a real
part buckles sooner.

E, nu, yield, and density come from material=dict(E=, nu=, yield_=, density=) (MPa, MPa, g/cm3), else from
the name in material= or part.material. PLA, PETG, ABS, and ASA take the printed strength across layers, the
weaker direction. Every other bd_materials name takes the catalog's lowest yield of the bulk material, which
is more than a print of it holds.
"""
import atexit
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import bd_materials
import numpy as np
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.TopTools import TopTools_FormatVersion

SERVER = Path(__file__).resolve().parents[1] / "server" / "strength.py"

# Printed plastic pulled across its layers (Z): E and strength (MPa) from the Polymaker PolyLite data sheets,
# ISO 527, density (g/cm3) from the same sheets. nu is bd_materials' lower value for the bulk plastic.
# PLA, PETG, ABS: wiki.polymaker.com, PolyLite PLA, PETG, ABS. ASA: PolyLite ASA TDS V5.1, density bd_materials.
PRINTED = {
    "pla": {"E": 3065, "nu": 0.35, "yield": 40.5, "density": 1.17},
    "petg": {"E": 1899, "nu": 0.38, "yield": 42.8, "density": 1.25},
    "abs": {"E": 2081, "nu": 0.35, "yield": 29.7, "density": 1.12},
    "asa": {"E": 1965, "nu": 0.35, "yield": 32.0, "density": 1.07},
}


def force(faces, vector, at=None):
    """A total force (x, y, z) in N, spread evenly over the faces.

    at is the point (x, y, z) where it acts when that is away from the faces, such as the end of a bracket that is
    not modeled. The faces then take its moment too, all of them together as the end of a rigid arm that turns with
    them, while the force keeps its direction. Stress close to them is approximate, and deflection is that of the
    part, not of the point.
    """
    return {"faces": faces, "force": tuple(vector), **({} if at is None else {"at": tuple(at)})}


def pressure(faces, p):
    """A pressure in MPa, pushing into the faces."""
    return {"faces": faces, "pressure": p}


def torque(faces, nmm, axis):
    """A torque in N mm about axis, an Axis or (point, direction), right-hand rule.

    The force on the faces runs around the axis and grows with the distance from it, so faces away from the
    axis are pushed like a crank. On the bare end of a thin tube that bends the walls: join the plate or hub
    that brings the torque to the part, and put the torque on that.
    """
    point, direction = (axis.position, axis.direction) if hasattr(axis, "direction") else axis
    return {"faces": faces, "torque": nmm, "axis": (tuple(point), tuple(direction))}


def acceleration(vector):
    """A pull on the whole mass in g, like gravity: (0, 0, -1) is the part's own weight and that of what carried() puts on it.

    It does not pull on what the joints of from_run() carry, so the two do not go together.
    """
    return {"acceleration": tuple(vector)}


def carried(faces, kg, at=None):
    """A mass that the part carries on these faces, such as a motor, spread evenly over them.

    It lowers the natural frequency, often many times, and acceleration() pulls on it too, so do not give its
    weight as a force as well. Its center counts as on the faces. When it stands away from them, give it as at, a
    point (x, y, z): the mass then sits on a rigid arm like that of force(). About its own center it turns as if it
    were spread like the faces. For a body larger than they are the frequency then comes out too high, sometimes far
    too high: give such a one as four quarters, each 0.29 of its size to either side of its center in both of its two
    largest directions.
    """
    if not kg > 0:
        raise ValueError(f"A carried mass is above 0 kg, not {kg}.")
    return {"faces": faces, "mass": float(kg), **({} if at is None else {"at": tuple(at)})}


def from_run(name, holder, carried, peak="moment", share=1):
    """The loads of a part of a machine that moves, from the run that simulate(name=...) kept: a list for study(), such
    as study(arm, fixed=shoulder_faces, loads=from_run("Lift", "Shoulder", {"Elbow": pin_faces})).

    holder is the joint that the fixed faces belong to, or None for a part that stands on the fixed frame. carried is
    {joint: faces}: each joint on this part, with the faces of this part that take it; {} when there is none. share is
    the part of what comes through them that this part takes, such as 0.5 for one of two equal plates.

    All of it is from one instant, as the mean over 10 ms: when the largest moment goes through holder, or through any
    of carried for None. With peak="force" the largest force counts.

    The force of a joint acts at the center of mass of all that it moves, where that stands at the instant. What hangs on a
    hinge without a motor counts at the height of its axis. A push or a contact on what it moves really acts elsewhere: when
    it makes up much of the force, check buckling with force() where it acts.

    The mass that the joint moves counts for the frequency, but not a loose part that lies on it or is gripped by it. For
    that, give all masses with carried() in a second study, without from_run().

    The weight of the part, what speeds it up, and what throws it outward as it turns are in it. So add no acceleration(),
    and call this once for each study. Add what else acts on the part: with carried() a motor or a load() of the
    simulation on it, with force() a push, a contact, or what gear teeth or a belt do to it. For a joint with follows, or
    one that is followed, neither their torque nor their sideways push is in it. On a part that itself spins faster than
    about 1500 rpm, a push from one side goes round and its mean gets lost: give that part its loads by hand.

    Call study() in the script that was simulated, once the part is in its place there, and outside of @kept, which does
    not see a new run.
    """
    file = getattr(sys.modules["__main__"], "__file__", None)
    if not file:
        raise ValueError("from_run reads the runs kept beside a model: call it in the model's script.")
    file = Path(file).with_suffix(".loads.json")
    # a script that does not build cannot be simulated
    again = f"take from_run out of the machine's script, save it, call simulate(name={str(name)!r}), and put from_run back."
    for left in (2, 1, 0):
        try:
            runs = json.loads(file.read_text("utf-8-sig"))
            break
        except FileNotFoundError:
            runs = {}
            break
        except PermissionError:    # on Windows, in the moment that a new run is written
            if not left:
                raise
            time.sleep(0.05)
        except ValueError as e:
            raise ValueError(f"{file.name} is damaged ({e}): delete it. Then {again}") from None
    if name not in runs:
        raise ValueError(f"There is no run {name!r} in {file.name}, which has {', '.join(map(repr, runs)) or 'none'}. "
                         f"To make it, {again}")
    run, frame = runs[name], "the fixed frame"
    if (not isinstance(run, dict) or not {"id", "standing", "gravity", "joints", "loads"} <= run.keys()
            or any("size" not in one.get("moment", ()) or any("weight" not in there for there in one["moment"]["joints"].values())
                   for one in run["loads"].values())):
        raise ValueError(f"The run {name!r} in {file.name} is damaged: {again}")
    joints, changed = run["joints"], f"If the machine has changed since, {again}"
    for joint in [*([] if holder is None else [holder]), *carried]:
        if joint not in joints:
            raise ValueError(f"The run {name!r} has no joint {joint!r}. Its joints: {', '.join(joints) or 'none'}. {changed}")
    for joint in carried:
        if joints[joint]["on"] != holder:
            own = [j for j in joints if joints[j]["on"] == holder]
            raise ValueError(f"{joint} is not on {holder or frame}, but on {joints[joint]['on'] or frame}. "
                             f"On {holder or frame}: {', '.join(own) or 'no joint'}. {changed}")
    if peak not in ("moment", "force"):
        raise ValueError(f'peak is "moment" or "force", not {peak!r}.')
    if not 0 < share <= 1:
        raise ValueError(f"share is above 0 and at most 1, not {share}.")
    if holder is None and run["standing"]:
        raise ValueError(f"The run {name!r} used stand(), so its frame moved too, and what it felt is not kept: "
                         "from_run cannot give the loads of a part on the frame.")

    def most(what):
        """The instant at which the most goes through a joint into the frame."""
        found = [{**one, **one.get("frame", {})}[what] for one in map(run["loads"].get, carried)]
        return max(found, key=lambda one: one["size"])

    if holder is not None:
        instant = run["loads"][holder][peak]
    elif carried:
        # an arm under 1 mm is no moment, as for server/physics.py
        instant = most("force" if most("moment")["size"] < 1e-3 * most("force")["size"] else peak)
    else:
        instant = {"raw": 1, "joints": {}}
    then = instant["joints"]
    source = {"run": name, "id": run["id"], "holder": holder, "carried": list(carried), "raw": instant["raw"],
              "held": None if holder is None else float(np.linalg.norm(then[holder]["force"]))}
    found = [acceleration(run["gravity"] if holder is None else instant["pull"])]
    if holder is not None:    # that pull is at the center of what the joint moves: it differs elsewhere on it
        found[0].update(about=instant["center"], turning=instant["turning"], speeding=instant["speeding"])
    for joint, faces in carried.items():
        point, axis = (np.array(joints[joint][key], float) for key in ("point", "direction"))
        value, slides = then[joint]["value"], joints[joint]["kind"] == "slide"
        if slides:
            point = point + value * axis    # the joint's point goes along
        angle = 0 if slides else np.radians(value)

        def in_this(v):
            """From the axes of the carried part to those of this one."""
            return np.cos(angle) * v + np.sin(angle) * np.cross(axis, v) + (1 - np.cos(angle)) * (axis @ v) * axis

        def onto_this(key):
            """The run has what acts on the carried part, in its axes. This part gets the opposite, in its own."""
            v = np.array(then[joint][key], float)
            if key == ("force" if slides else "moment"):    # the teeth or the belt take their share, not this part
                v -= then[joint]["drive"] * axis
            return in_this(-share * v)

        # how the part buckles depends on how high the weight is, and the joint's point may be anywhere on its line
        kg, *center = then[joint]["weight"]
        out = in_this(center - np.array(joints[joint]["point"], float))
        point = point + out
        pushed = onto_this("force")
        moment = 1000 * onto_this("moment") - np.cross(out, pushed)    # N mm, about the center
        found.append({**force(faces, pushed.tolist(), at=point.tolist()), "inert": share * kg})
        size = np.linalg.norm(moment)
        if size > 1e-9:    # two forces that turn: torque() would also push faces that are not around its axis
            # along the joint's force, as from a weight further out: how the part buckles depends on it
            arm = np.cross(pushed, moment)
            if not np.linalg.norm(arm) > 1e-6 * np.linalg.norm(pushed) * size:
                arm = np.cross(moment, np.eye(3)[np.abs(moment).argmin()])
            arm *= 100 / np.linalg.norm(arm)
            pull = np.cross(moment, arm) / 100**2
            found += [force(faces, (way * pull).tolist(), at=(point + way * arm / 2).tolist()) for way in (1, -1)]
    return [{**load, "from": source} for load in found]


def properties(material):
    """E, nu, yield, and density of a dict, a name, or a bd_materials material."""
    if isinstance(material, dict):
        given = {"yield" if k == "yield_" else k: v for k, v in material.items()}
        missing = [k for k in ("E", "nu", "yield", "density") if k not in given]
        if missing:
            raise ValueError(f"The material lacks {', '.join(missing)}; give E, nu, yield_, and density.")
        return {k: float(given[k]) for k in ("E", "nu", "yield", "density")}
    if not material:
        raise ValueError("Set part.material to a material name, or pass material=dict(E=, nu=, yield_=, density=).")
    if not isinstance(material, str):    # part.material = "ASA" reads back as a material, not a name
        try:
            material = bd_materials.canonical_name(material)
        except (TypeError, ValueError):
            pass    # the script's own material, not in the catalog
    if isinstance(material, str):
        key = material.lower().removesuffix("_generic")
        if key in PRINTED:
            return dict(PRINTED[key])
        try:
            material = bd_materials.resolve(material)
        except Exception as e:
            raise ValueError(f"There is no material {material!r}; use a bd_materials name or material=dict(...).") from e
    material = getattr(material, "material", material)

    def value(name, pick):
        x = getattr(material, name, None)
        got = pick(x.min, x.max) if hasattr(x, "min") else x
        if got is None or got != got:    # the catalog holds NaN where it has no value
            raise ValueError(f"bd_materials has no {name} for this material; pass material=dict(...) instead.")
        return got

    def middle(a, b):
        return (a + b) / 2

    return {"E": 1000 * value("modulus_of_elasticity", middle), "nu": value("poisson_ratio", middle),
            "yield": value("yield_strength", min), "density": value("density", middle) / 1000}


def study(part, fixed, loads, safety=2, deflection=None, material=None, above=None):
    """Put the study on the part and return it. fixed and the faces of loads are faces of this part.

    Vectors and points are given as the part stands now, in its group when it is in one. They are kept in the part's own
    frame, so the study still holds after the part is moved or turned. A boolean makes a new part without a study.

    safety is also the least buckling factor. above is in Hz: the study fails when the lowest natural frequency
    is under it. Give the mass of what the part carries with carried(), or the frequency comes out too high. from_run()
    brings that of what its joints move.
    """
    if part.children:
        raise ValueError("This is an assembly; study one solid at a time.")
    faces = IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()
    TopExp.MapShapes_s(part.wrapped, TopAbs_FACE, faces)

    def numbers(chosen):
        chosen = [chosen] if hasattr(chosen, "wrapped") else list(chosen)
        found = [faces.FindIndex(face.wrapped) for face in chosen]
        if 0 in found:
            raise ValueError("A face is not on this part; take the faces from the part as it stands now.")
        return found

    def turned(vector, kind):
        from OCP.gp import gp_Pnt, gp_Vec
        made = (gp_Pnt if kind == "point" else gp_Vec)(*map(float, vector)).Transformed(back)
        return [made.X(), made.Y(), made.Z()]

    loads = list(loads)
    if (any("inert" in load and "from" in load for load in loads)
            and any("acceleration" in load and "from" not in load for load in loads)):
        raise ValueError("acceleration() does not pull on what the joints of from_run() carry, so the study would come out "
                         "too good. Leave it out, or give all loads by hand, with carried() for the masses.")
    kept = []
    for load in loads:
        load = dict(load)
        # the joints of a run stand in the whole model, and the faces of a part in its group
        place = (part.global_location.wrapped if "from" in load else part.wrapped.Location()).Transformation()
        back = place.Inverted()
        if "faces" in load:
            load["faces"] = numbers(load["faces"])
        for key, kind in {"force": "vector", "acceleration": "vector", "turning": "vector", "speeding": "vector",
                          "at": "point", "about": "point"}.items():
            if key in load:
                load[key] = turned(load[key], kind)
        if "axis" in load:
            load["axis"] = [turned(load["axis"][0], "point"), turned(load["axis"][1], "vector")]
        if "from" in load:    # the checks look whether the part stood here in the machine
            load["from"] = {**load["from"], "place": [place.Value(row, column) if row < 4 else float(column == 4)
                                                      for column in range(1, 5) for row in range(1, 5)]}
        kept.append(load)
    part.study = {"fixed": numbers(fixed), "loads": kept,
                  **properties(material if material is not None else getattr(part, "material", None)),
                  "safety": safety, "deflection": deflection, "above": above}
    return part


class Solver:
    """server/strength.py, kept running."""

    def __init__(self):
        self.errors = tempfile.TemporaryFile()
        try:
            self.process = subprocess.Popen(
                ["uv", "run", "--quiet", "--script", str(SERVER)], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self.errors, text=True, encoding="utf-8")
        except FileNotFoundError:
            raise ValueError("The stress study needs uv; install it and put it on PATH.") from None
        self.read("ready")

    def read(self, key):
        while line := self.process.stdout.readline():
            message = json.loads(line)
            if "error" in message:
                raise ValueError(message["error"])
            if key in message or "safety" in message:
                return message
        self.errors.seek(0)
        said = self.errors.read().decode(errors="replace").strip().splitlines()
        raise ValueError(f"The stress study stopped ({said[-1] if said else 'no message'}); run it again.")

    def ask(self, job):
        self.process.stdin.write(json.dumps(job) + "\n")
        self.process.stdin.flush()
        return self.read("safety")

    def close(self):
        self.process.kill()
        self.process.wait()


def solver():
    # on sys, because the worker forgets this module after every job
    running = getattr(sys, "_live_cad_strength", None)
    if running is None or running.process.poll() is not None:
        running = sys._live_cad_strength = Solver()
        atexit.register(running.close)
    return running


def solve(part):
    """The answer for the study on the part: safety, stress, peak, where, deflection, buckling, frequency, ok,
    notes and more.

    buckling is the factor on the loads, None when they do not make the part buckle below 1000 times; frequency
    is in Hz, lowered for loads that press the part. where is in the part's own frame. Answers are kept in the folder LIVE_CAD_KEEP when that is set.
    """
    if not getattr(part, "study", None):
        raise ValueError("Call study(part, fixed, loads) on this part first.")
    # the same loads from another run have the same answer
    study = {**part.study, "loads": [{k: v for k, v in load.items() if k != "from"} for load in part.study["loads"]]}
    with tempfile.TemporaryDirectory() as folder:
        brep, field = (os.path.join(folder, n) for n in ("part.brep", "field"))
        BRepTools.Write_s(part.wrapped.Located(TopLoc_Location()), brep, False, False,
                          TopTools_FormatVersion.TopTools_FormatVersion_CURRENT)
        keep = os.environ.get("LIVE_CAD_KEEP")
        if keep:
            digest = hashlib.sha256(Path(brep).read_bytes() + SERVER.read_bytes()
                                    + json.dumps(study, sort_keys=True).encode()).hexdigest()
            kept = Path(keep) / f"strength-{digest[:32]}.json"
            if kept.is_file():
                return SimpleNamespace(**json.loads(kept.read_text("utf-8")))
        answer = solver().ask({"brep": brep, "study": study, "field": field})
    if keep:
        os.makedirs(keep, exist_ok=True)
        kept.write_text(json.dumps(answer), "utf-8")
    return SimpleNamespace(**answer)
