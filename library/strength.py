"""Stress, buckling, and natural frequency of one part for build123d scripts. Millimeters, N, MPa, degrees.

    study(part, fixed=part.faces().sort_by(Axis.X)[0], loads=[force(end, (0, 0, -100))])
    print(solve(part).safety)

One part at a time: nothing is assembled, so give what the neighbors do to it as loads by hand. Fixed faces
are clamped, which is stiffer than any real bolt or weld. Every study also gives the factor on the loads at which
the part buckles, which must reach safety, and its lowest natural frequency as it is held, with what carried()
puts on it. Buckling is the linear kind, of a perfect shape: a real part buckles sooner.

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
from pathlib import Path
from types import SimpleNamespace

import bd_materials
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
    """A pull on the whole mass in g, like gravity: (0, 0, -1) is the part's own weight and that of what it carries."""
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

    Vectors and points are given as the part stands now. They are kept in the part's own frame, so the study still holds
    after the part is moved or turned. A boolean makes a new part without a study.

    safety is also the least buckling factor. above is in Hz: the study fails when the lowest natural frequency
    is under it. Give the mass of what the part carries with carried(), or the frequency comes out too high.
    """
    if part.children:
        raise ValueError("This is an assembly; study one solid at a time.")
    faces = IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()
    TopExp.MapShapes_s(part.wrapped, TopAbs_FACE, faces)
    back = part.wrapped.Location().Transformation().Inverted()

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

    kept = []
    for load in loads:
        load = dict(load)
        if "faces" in load:
            load["faces"] = numbers(load["faces"])
        for key in ("force", "acceleration"):
            if key in load:
                load[key] = turned(load[key], "vector")
        if "at" in load:
            load["at"] = turned(load["at"], "point")
        if "axis" in load:
            load["axis"] = [turned(load["axis"][0], "point"), turned(load["axis"][1], "vector")]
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
    with tempfile.TemporaryDirectory() as folder:
        brep, field = (os.path.join(folder, n) for n in ("part.brep", "field"))
        BRepTools.Write_s(part.wrapped.Located(TopLoc_Location()), brep, False, False,
                          TopTools_FormatVersion.TopTools_FormatVersion_CURRENT)
        keep = os.environ.get("LIVE_CAD_KEEP")
        if keep:
            digest = hashlib.sha256(Path(brep).read_bytes() + SERVER.read_bytes()
                                    + json.dumps(part.study, sort_keys=True).encode()).hexdigest()
            kept = Path(keep) / f"strength-{digest[:32]}.json"
            if kept.is_file():
                return SimpleNamespace(**json.loads(kept.read_text("utf-8")))
        answer = solver().ask({"brep": brep, "study": part.study, "field": field})
    if keep:
        os.makedirs(keep, exist_ok=True)
        kept.write_text(json.dumps(answer), "utf-8")
    return SimpleNamespace(**answer)
