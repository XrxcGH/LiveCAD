"""How each part was made, as a few earlier states for the window to play. Nothing of it reaches Claude."""
import contextlib
import functools
import json
import math
import sys
import time
from bisect import bisect_left, bisect_right
from pathlib import Path

import numpy as np
from build123d.topology.shape_core import Shape
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_CurveType as Curve, GeomAbs_SurfaceType as Surface
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum as Kind
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Iterator
from OCP.gp import gp_Pnt, gp_Vec

from cad_mesh import (HEADERS, ShapeMap, bounds, keys, mesh_of, properties, read_header, split, submap, weighted_center,
                      write, xyz)
from cad_states import read_steps

MOST = 5       # earlier states of a part
SEEN = ShapeMap()  # every shape that an operation made, without its place
MADE = {}          # its number there -> (where it was then, the history of the operation that made it,
                   #                      where each shape that it started from was then). For a shape that
                   #                      library/keep.py kept: (where it was, None, the shapes it was made from)


def single(shape):
    """The shape inside a compound that holds nothing else."""
    while shape.ShapeType() == Kind.TopAbs_COMPOUND and shape.NbChildren() == 1:
        shape = TopoDS_Iterator(shape).Value()
    return shape


def bare(shape):
    return shape.Located(TopLoc_Location())


def solid(shape):
    return TopExp_Explorer(shape, Kind.TopAbs_SOLID).More()


def record(made, history):
    if history is None or made._wrapped is None:
        return
    after = single(made.wrapped)
    if not solid(after):
        return
    for given in map(single, (*history.before, *history.brought)):
        # a boolean hands an untouched operand back as it was: it keeps what made it
        if any(after.IsPartner(found) for found in (given, *keys(submap(given, Kind.TopAbs_SOLID)))):
            return
    # a script may move one of them later, which moves the shape that the history holds
    before = [(bare(given), given.Location()) for given in map(single, history.before)]
    MADE[SEEN.Add(bare(after))] = after.Location(), history, before


def entry_of(shape):
    old = single(shape.wrapped)
    return old.Location(), MADE.get(SEEN.FindIndex(bare(old)))


def carry(shape, old):
    """A cleaned shape was made from what the shape before cleaning was made from."""
    location, entry = old
    if entry:
        after = single(shape.wrapped)
        # where the entry was made, should the shape have been moved since
        moved = entry[0].Multiplied(location.Inverted()).Multiplied(after.Location())
        MADE[SEEN.Add(bare(after))] = moved, *entry[1:]


def forget():
    SEEN.Clear()
    MADE.clear()


def noted(shape):
    """The shapes a shape was made from, for library/keep.py to keep with it: it will not be made again."""
    with contextlib.suppress(Exception):
        states = states_of(shape)
        if len(states) > MOST:  # the oldest and evenly spaced ones, as steps_of takes them
            states = [states[i * len(states) // MOST] for i in range(MOST)]
        return states
    return []


def remember(shape, states):
    """What `noted` answered, back for the shape that was kept."""
    with contextlib.suppress(Exception):
        after = single(shape)
        number = SEEN.Add(bare(after))
        if states and number not in MADE:
            MADE[number] = after.Location(), None, states


@contextlib.contextmanager
def watched(keep=False):
    """Watch two methods of build123d. A script gets what it got before: an error of ours only ends the steps.
    With `keep`, what was noted stays until `forget`."""
    made_by, clean = getattr(Shape, "_made_by", None), getattr(Shape, "clean", None)
    if made_by:
        @functools.wraps(made_by)
        def made(self, history):
            result = made_by(self, history)
            with contextlib.suppress(Exception):
                record(self, history)
            return result
        Shape._made_by = made
    if clean:
        @functools.wraps(clean)
        def cleaned(self):
            old = None
            with contextlib.suppress(Exception):
                old = entry_of(self)
            result = clean(self)
            with contextlib.suppress(Exception):
                carry(result, old)
            return result
        Shape.clean = cleaned
    if keep:
        sys.__dict__["_live_cad_history"] = noted, remember  # see library/keep.py
    try:
        yield
    finally:
        sys.__dict__.pop("_live_cad_history", None)
        if made_by:
            Shape._made_by = made_by
        if clean:
            Shape.clean = clean
        if not keep:
            forget()


def states_of(shape):
    """The shapes it was made from, where they stood, oldest first."""
    found, passed = [], set()
    while True:
        shape = single(shape)
        number = SEEN.FindIndex(bare(shape))
        if number not in MADE or number in passed:
            return found[::-1]
        passed.add(number)
        at, history, before = MADE[number]
        there = shape.Location().Multiplied(at.Inverted())  # how far it has moved since
        if history is None:  # kept
            return [state.Located(there.Multiplied(state.Location())) for state in before] + found[::-1]
        # read only now: build123d corrects what an operation started from after it has recorded it
        inputs = [s for s in map(single, history.before) if solid(s)]
        if len(inputs) != 1 or inputs[0].IsPartner(shape):
            return found[::-1]
        # the same shape: where it was then. One that build123d put there since: where it is
        stood = next((then for old, then in before if old.IsPartner(inputs[0])), inputs[0].Location())
        shape = inputs[0].Located(there.Multiplied(stood))
        found.append(shape)


def flat_face(face):
    """(outward normal, a point) of a flat face, or None."""
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != Surface.GeomAbs_Plane:
        return None
    place = surface.Plane().Position()
    normal = np.cross(xyz(place.XDirection()), xyz(place.YDirection()))
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        normal = -normal
    return normal, np.array(xyz(place.Location()))


def runs_along(face, direction):
    """Whether the face is at right angles to `direction` wherever it is looked at: a side of a prism."""
    surface, point, normal = BRepGProp_Face(face), gp_Pnt(), gp_Vec()
    u0, u1, v0, v1 = surface.Bounds()
    for u in np.linspace(u0, u1, 7):
        for v in np.linspace(v0, v1, 3):
            surface.Normal(u, v, point, normal)
            if abs(np.dot(xyz(normal), direction)) > 1e-6 * normal.Magnitude():
                return False
    return True


def prism(shape, deadline=math.inf, stop=lambda: False, straight=True):
    """(face, normal, point, depth) of the largest flat end of a straight prism, or None. Without `straight`, of any
    solid with two equal ends and that volume between them, as a helical sweep is."""
    if submap(shape, Kind.TopAbs_SOLID).Extent() != 1:
        return None
    volume, faces = properties(shape, BRepGProp.VolumeProperties_s)[0], []
    every = [TopoDS.Face(found) for found in keys(submap(shape, Kind.TopAbs_FACE))]
    for face in every:
        if flat := flat_face(face):
            faces.append((properties(face, BRepGProp.SurfaceProperties_s)[0], face, *flat))
    # the largest first, and of two ends the one that looks down: the sketch is usually there
    faces.sort(key=lambda f: (-round(f[0], 3), *np.round(f[2][::-1], 6)))
    order = [-round(f[0], 3) for f in faces]
    for area, face, normal, point in faces:
        if stop() or time.monotonic() > deadline:
            raise TimeoutError
        slack = 1e-6 * area + 1e-3  # only faces of about this area, which lie together
        for other, end, opposite, far in faces[bisect_left(order, -area - slack):bisect_right(order, slack - area)]:
            if abs(other - area) > 1e-6 * area:  # plain numbers first: there can be millions of pairs
                continue
            depth = float((point - far) @ normal)
            # the volume inside spline edges, as a gear has them, is found to about 1e-5
            if (depth > 1e-6 and opposite @ normal < -1 + 1e-9 and abs(area * depth - volume) <= 1e-4 * volume
                    and (not straight or all(runs_along(side, normal) for side in every
                                             if not side.IsSame(face) and not side.IsSame(end)))):
                return face, normal, point, depth
    return None


def round_hole(wire):
    circles = []
    edges = TopExp_Explorer(wire, Kind.TopAbs_EDGE)
    while edges.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge(edges.Current()))
        if curve.GetType() != Curve.GeomAbs_Circle:
            return False
        circles.append([*xyz(curve.Circle().Location()), curve.Circle().Radius()])
        edges.Next()
    return bool(circles) and np.ptp(circles, axis=0).max() < 1e-6


def extruded(face, wires, vector):
    """The prism of this face with only these of its wires."""
    part = TopoDS.Face(face.Oriented(TopAbs_Orientation.TopAbs_FORWARD).EmptyCopied())
    for wire in wires:
        BRep_Builder().Add(part, wire)
    part.Orientation(face.Orientation())
    return BRepPrimAPI_MakePrism(part, gp_Vec(*vector)).Shape()


def matrix_of(array):
    return None if np.allclose(array, np.eye(4), rtol=0, atol=1e-12) else array.T.ravel().tolist()


def steps_of(shape, process, deadline=math.inf, stop=lambda: False):
    """At most MOST earlier states of a shape without place, oldest first: (shape without place, matrix or None)."""
    states, first = states_of(shape), []
    oldest = states[0] if states else shape
    plain, at = split(oldest)
    found = prism(plain, deadline, stop)
    # A helical gear is its end swept along a helix: its outline is that end, and no straight gear grows from it.
    twisted = not found and process == "gear" and prism(plain, deadline, stop, straight=False)
    if found := found or twisted:
        face, normal, point, depth = found
        at = np.eye(4) if at is None else np.array(at).reshape(4, 4).T
        forward = TopoDS.Face(face.Oriented(TopAbs_Orientation.TopAbs_FORWARD))
        outer, inner = BRepTools.OuterWire_s(forward), []
        wires = TopoDS_Iterator(forward)
        while wires.More():
            if not wires.Value().IsSame(outer):
                inner.append(wires.Value())
            wires.Next()
        blank = plain
        if twisted:  # only to be pressed flat: the page does not grow it into another shape
            blank = extruded(face, [outer, *inner], -depth * normal)
        elif inner and process not in ("tube", "gear"):  # a tube keeps its bore, a ring gear was never a disk
            vector = -depth * normal
            blank = extruded(face, [outer], vector)
            first.append((blank, matrix_of(at)))
            holes = [w for w in inner if round_hole(w)]
            if 0 < len(holes) < len(inner):
                first.append((extruded(face, [outer, *holes], vector), matrix_of(at)))
        press = np.eye(4)
        press[:3, :3] -= np.outer(normal, normal)
        press[:3, 3] = normal * (normal @ point)
        first.insert(0, (blank, matrix_of(at @ press)))
    room = MOST - len(first)
    if len(states) > room:  # the oldest and evenly spaced ones
        states = [states[i * len(states) // room] for i in range(room)]
    return first + [split(state) for state in states]


def new_steps(data, shape, name, process, deadline, stop):
    """The steps of a mesh, meshed. Raises TimeoutError when there is no time left, or at `stop()`."""
    steps = []
    for state, matrix in steps_of(shape, process, deadline, stop):
        if stop() or time.monotonic() > deadline:
            raise TimeoutError  # the meshes made so far are there for the next job
        mesh = mesh_of(state, data)
        if mesh and (mesh, matrix) != (name, None):
            steps.append({"mesh": mesh, "matrix": matrix})
    return steps


def fits(shape, header):
    """Whether a mesh was made from this shape without place, or from one like it: a part that was kept is written
    otherwise than a new one, so its hash differs."""
    faces = list(keys(submap(shape, Kind.TopAbs_FACE)))
    if len(faces) != len(header["faces"]):
        return False
    solids = [properties(s, BRepGProp.VolumeProperties_s) for s in keys(submap(shape, Kind.TopAbs_SOLID))]
    volume = sum(v for v, _ in solids)
    area = sum(properties(f, BRepGProp.SurfaceProperties_s)[0] for f in faces)
    if not (math.isclose(volume, header["volume"], rel_tol=1e-6) and math.isclose(area, header["area"], rel_tol=1e-6)
            and np.allclose(bounds(shape), header["bbox"], rtol=0, atol=1e-4)):
        return False
    # A hole that only moved keeps all of that, but not where the material and the faces are.
    center = weighted_center([{"volume": v, "center": c} for v, c in solids], "volume")
    return (np.allclose(center, header["center"], rtol=0, atol=1e-4) and
            np.allclose(ordered([properties(f, BRepGProp.SurfaceProperties_s)[1] for f in faces]),
                        ordered([f["center"] for f in header["faces"]]), rtol=0, atol=1e-4))


def ordered(points):
    """The same points in the same order, however the faces were numbered."""
    # shortcut: two points closer than 0.01 can sort either way, which only means no steps
    points = np.array(points)
    return points[np.lexsort(np.round(points + 1.2345e-3, 2).T)]


def make(data, parts, meshes, seconds, told=None, stop=lambda: False):
    """Write NAME.steps for the meshes of {ref: mesh} that have steps, made from the parts of `parts_of` of the same
    refs, for at most `seconds` or until `stop()`: the largest first, or with `told` in the order of the parts, calling
    it with each mesh when it is done with. With `told`, the parts must be those that the meshes are of. Returns how many were written and how many there was no time for."""
    folder, deadline = Path(data, "mesh"), time.monotonic() + seconds
    wanted = {}
    for ref, *_, placed, extra in parts:
        if extra.get("process") in ("bought", "wire") or "wire" in extra:
            continue
        name = meshes.get(ref)
        if name and name not in wanted:  # not a copy
            with contextlib.suppress(Exception):  # its mesh is gone
                plain = split(placed)[0]
                if told:  # of the same build: comparing them all would keep a stop waiting
                    wanted[name] = 0, plain, extra.get("process")
                elif (header := read_header(folder / name))["volume"] and fits(plain, header):
                    wanted[name] = header["volume"], plain, extra.get("process")
    made, left, held = 0, 0, set(HEADERS)
    try:
        for name, (_, plain, process) in wanted.items() if told else sorted(wanted.items(), key=lambda w: -w[1][0]):
            if stop():
                break
            tube = process == "tube"
            try:
                if read_steps(folder, name, tube) is None:
                    if time.monotonic() > deadline:
                        raise TimeoutError
                    if steps := new_steps(data, plain, name, process, deadline, stop):
                        write(folder / f"{name}.steps", json.dumps({"tube": tube, "steps": steps}).encode())
                        made += 1
            except TimeoutError:
                left += 1
                continue  # not done with: a later build asks again
            except Exception:  # ends the steps of this part only
                pass
            if told:
                told(name)
    finally:  # nothing reads the headers of step meshes again, and the memory of the worker is measured next
        for name in set(HEADERS) - held:
            del HEADERS[name]
    return {"made": made, "left": left}
