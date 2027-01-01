"""What a script requires of its model, measured at the end of its build. See Requirements in docs/protocol.md.

Nothing is called kept that may not be: what is nearer to its limit than the meshes can tell is measured on the exact
shapes, or is not known.
"""
import math
import time

import manifold3d
import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound

from cad_fit import TOUCH, candidates, solid, thick_pieces
from cad_mesh import bounds, keys, submap

FEW = 200  # pairs of faces whose exact distance takes no seconds, as in cad_fit.near
SLACK = 0.001  # mm: what is right at its limit is kept
RANK = {False: 0, None: 1, True: 2}  # the worst first
GAPS = {}  # (two meshes, where one is from the other, how far was looked) -> (distance, error), or without the last -> volume
WHOLE = {}  # mesh -> is it closed, and all that there is of its part?


def judge(value, error=0.0, least=-math.inf, most=math.inf):
    """True or False, or None when the error reaches over a limit."""
    if least - SLACK <= value - error and value + error <= most + SLACK:
        return True
    return False if value + error < least - SLACK or value - error > most + SLACK else None


def told(value, error=0.0):
    plain = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
    return f"{plain(value)} ± {plain(error)}" if error > SLACK else plain(value)


def last(ref):
    return ref.split("/")[-1]


def off(header):
    """How far a mesh can be from its shape: what cad_mesh meshed it with, and the rounding of its points."""
    faces, edges = ({one["type"] for one in header[key]} for key in ("faces", "edges"))
    bent = 0 if faces <= {"plane"} and edges <= {"line"} else 1.5 if "other" in faces else 1  # more on free surfaces: there it is a goal
    return 1e-4 + 1e-7 * float(np.abs(header["bbox"]).max()) + bent * min(max(0.001 * math.dist(*header["bbox"]), 0.01), 0.5)


def box(build, ref):
    """(low, high, how far the part can reach out of it): a part that is not square to the axes has the box of its mesh."""
    part, header = build.part(ref), build.header(ref)
    if all(min(abs(v), abs(abs(v) - 1)) < 1e-9 for i, v in enumerate((part["matrix"] or ())[:12]) if i % 4 < 3):
        return *part["bbox"], 0.0
    if not all(f["count"] for f in header["faces"]):  # a face without a mesh has no points
        return *bounds(build.placed(ref)), 0.0
    return *part["bbox"], off(header)


def boxes(build, refs):
    low, high, error = zip(*(box(build, ref) for ref in refs))
    return np.array(low, float), np.array(high, float), np.array(error, float)[:, None]


def size(build, one):
    low, high, error = boxes(build, one["refs"])
    least = high.max(0) - low.min(0)
    most = (high + error).max(0) - (low - error).min(0)
    found = [(axis, (p + q) / 2, (q - p) / 2, limit) for axis, p, q, limit in zip("XYZ", least, most, one["size"]) if limit]
    worst = min(RANK[judge(value, error, most=limit)] for _, value, error, limit in found)
    return worst, ", ".join(f"{axis} {told(value, error)} mm, at most {told(limit)}" for axis, value, error, limit in found), None


def pairs(build, ours, others, need):
    """(how far apart their boxes are at least, x, y) of each of `ours` and `others` that may be within `need`, the nearest first."""
    refs = [*ours, *others]
    low, high, error = boxes(build, refs)
    low, high = low - error, high + error
    first, second = candidates(low - need / 2 - SLACK, high + need / 2 + SLACK)
    first, second = np.minimum(first, second), np.maximum(first, second)
    mine = (first < len(ours)) & (second >= len(ours))
    first, second = first[mine], second[mine]
    far = np.linalg.norm(np.maximum(np.maximum(low[second] - high[first], low[first] - high[second]), 0), axis=1)
    for i in np.argsort(far, kind="stable"):
        yield far[i], refs[first[i]], refs[second[i]]


def skins(build, x, y, reach):
    """The distance between the faces of two parts that may be within `reach` of the other part, exactly, or infinity.
    Few faces take milliseconds where all of them take seconds."""
    sides, found = [build.placed(ref) for ref in (x, y)], []
    for side, other in (sides, sides[::-1]):
        room, near, count = Bnd_Box(), TopoDS_Compound(), 0
        BRepBndLib.Add_s(other, room, False)
        room.Enlarge(reach)
        BRep_Builder().MakeCompound(near)
        for face in keys(submap(side, Kind.TopAbs_FACE)):
            around = Bnd_Box()
            BRepBndLib.Add_s(face, around, False)
            if not around.IsOut(room):
                BRep_Builder().Add(near, face)
                count += 1
        found.append((near, count))
    (near, count), (other, more) = found
    if not 0 < count * more <= FEW:
        return math.inf
    exact = BRepExtrema_DistShapeShape(near, other)
    return exact.Value() if exact.IsDone() else math.inf


def closed(build, ref):
    """The mesh of a part as a solid, or None for an open surface, and for a part with a line or a point that no mesh shows."""
    name = build.part(ref)["mesh"]
    if WHOLE.get(name, True):
        try:
            made = solid(build, ref).manifold
        except manifold3d.ManifoldError:
            made = None
        if name not in WHOLE:
            loose = lambda kind, within: TopExp_Explorer(build.raw(ref), kind, within).More()
            WHOLE[name] = made is not None and not loose(Kind.TopAbs_EDGE, Kind.TopAbs_FACE) and not loose(Kind.TopAbs_VERTEX, Kind.TopAbs_EDGE)
        if WHOLE[name]:
            return made
    return None


def measured(build, x, y, place, need):
    """(distance, error) of two parts, by their meshes, or exactly where those leave it open. Infinite when well over `need`."""
    a, b, gap = closed(build, x), closed(build, y), None
    error = off(build.header(x)) + off(build.header(y))
    if a is not None and b is not None:
        most = need + error + 0.01
        gap = a.min_gap(b.transform(place[:3]), most)
        if gap >= most:
            return math.inf, 0.0
        if judge(gap, error, need) is not None:
            return gap, error
    if len(build.header(x)["faces"]) * len(build.header(y)["faces"]) <= FEW:
        exact = build.measure(x, y)["distance"]
        if a is None or b is None:  # a loose line may lie wholly inside the other, which OpenCascade sees only from a bare solid
            for one, other in (x, y), (y, x):
                for piece in keys(submap(build.placed(one), Kind.TopAbs_SOLID)):
                    exact = min(exact, BRepExtrema_DistShapeShape(piece, build.placed(other)).Value())
        if gap is None or abs(exact - gap) <= error + SLACK:
            return exact, 0.0
    elif gap is not None:
        exact = skins(build, x, y, gap + error + SLACK)
        # meshes that meet without their faces: one may be inside the other
        if abs(exact - gap) <= error + SLACK and (gap > 0 or exact <= SLACK):
            return exact, 0.0
    return (0.0, math.inf) if gap is None else (gap, error)


def between(build, x, y):
    """Where y is from x."""
    p, q = (np.reshape(build.part(ref)["matrix"] or np.eye(4).ravel(), (4, 4)).T for ref in (x, y))
    return np.linalg.inv(p) @ q


def once(build, x, y, place, need, end, measure):
    """What `measure` gives for two parts in this place, kept for the builds to come. TimeoutError when there is no time for it."""
    stamp = np.rint(place[:3] * [1e9, 1e9, 1e9, 1e5]).astype(np.int64).tobytes()
    key = build.part(x)["mesh"], build.part(y)["mesh"], stamp, need
    if key not in GAPS:
        if time.monotonic() > end:
            raise TimeoutError("No time left in this build.")
        if len(GAPS) > 50_000:
            GAPS.clear()
        GAPS[key] = measure()
    return GAPS[key]


def apart(build, x, y, need, end):
    place = between(build, x, y)
    return once(build, x, y, place, need, end, lambda: measured(build, x, y, place, need))


def shared(build, x, y, place, end):
    """The volume that two parts share when y is in this place from x, as the checks find it; infinite when their meshes cannot tell."""
    def volume():
        a, b = closed(build, x), closed(build, y)
        if a is None or b is None:
            return math.inf
        return sum(piece[0] for piece in thick_pieces(a ^ b.transform(place[:3]), solid(build, x), solid(build, y)))
    return once(build, x, y, place, None, end, volume)


def pressed(build, x, y, home, end):
    """(kept, text) of two parts that touch as built, y then at `home` from x: in the pose they may not cut deeper into each other."""
    place = between(build, x, y)
    if np.allclose(place, home, rtol=0, atol=1e-5) or not (now := shared(build, x, y, place, end)):
        return True, ""
    before, both = shared(build, x, y, home, end), f"{last(x)} and {last(y)}"
    if now == math.inf:
        return None, f"{both} touch as built, and whether they cut into each other in this pose cannot be measured"
    if now <= 1.01 * before:  # a press fit that turns
        return True, ""
    return None if before else False, f"{both} touch as built, and in this pose they cut {'deeper ' if before else ''}into each other"


def gap(build, one, end):
    need, ours, to = one["gap"], one["refs"], one.get("to")
    own = set(ours)
    others = [ref for ref in (build.parts if to is None else one["others"]) if ref in build.parts and ref not in own]
    if not others:
        raise ValueError("There is nothing outside of it." if to is None else f"There is no part called {to} outside of it.")
    touching = {}  # the pairs that touch as built, which hold it: (False for sure or None perhaps, where the second is from the first)
    if to is None:
        if need <= TOUCH:
            raise ValueError(f"Parts within {TOUCH} mm count as touching: say with `to` which part is meant.")
        build.pose({})
        for _, x, y in pairs(build, ours, others, TOUCH):
            try:
                far = judge(*apart(build, x, y, TOUCH, end), TOUCH)
            except TimeoutError:
                raise
            except Exception:  # the kernel's own types: then they may touch
                far = None
            if far is not True:
                touching[x, y] = far, between(build, x, y)
    build.pose(one.get("at", {}))
    worst, failed = (RANK[True], math.inf, 0.0, "", "", ""), None
    for far, x, y in pairs(build, ours, others, need):
        if worst[0] == RANK[False] and far > worst[1]:
            break
        held, home = touching.get((x, y), (True, None))
        distance, error, text = 0.0, 0.0, ""
        try:
            if held is False:
                kept, text = pressed(build, x, y, home, end)
                if kept:
                    continue
            else:
                distance, error = apart(build, x, y, need, end)
                kept = judge(distance, error, need)
                if held is None and kept is False:
                    kept = None
        except TimeoutError as e:
            failed = e
            break
        except Exception as e:  # another pair may still be broken
            failed = failed or e
            continue
        worst = min(worst, (RANK[kept], distance, error, x, y, text))
    if failed and worst[0] != RANK[False]:
        raise failed
    rank, distance, error, x, y, text = worst
    if text:
        return rank, text, [x, y]
    if distance == math.inf:
        text = f"nothing nearer than {told(need)} mm"
    elif error == math.inf:
        text = f"the distance between {last(x)} and {last(y)} cannot be measured"
    else:
        text = f"{told(distance, error)} mm between {last(x)} and {last(y)}, at least {told(need)}"
        text += ", unless they are meant to touch" if rank == RANK[None] and (x, y) in touching else ""
    if left := len({y for (_, y), (far, _) in touching.items() if far is False}):
        text += f", without the {left} that touch{'es' if left == 1 else ''} it as built"
    return rank, text, [x, y] if x and distance < math.inf else None


def value(one):
    v, least, most = one["value"], one.get("least"), one.get("most")
    if not math.isfinite(v):
        raise ValueError(f"The value is not a finite number: {v}.")
    near = lambda limit: math.isclose(v, limit, rel_tol=1e-9, abs_tol=1e-12)  # 0.1 + 0.2 is at most 0.3
    kept = (least is None or v >= least or near(least)) and (most is None or v <= most or near(most))
    return RANK[kept], ", ".join([f"{v:.10g}", *(f"at {word} {limit:.10g}" for word, limit in (("least", least), ("most", most))
                                               if limit is not None)]), None


def lost(asked, found):
    """Those of the names given to `require` that none of `found` has: no shape that is shown brought them here."""
    there = {one["name"].casefold() for one in found if "name" in one}
    return [{"name": name, "ref": "", "ok": None, "refs": [], "pose": {},
             "text": "No part that is shown has it. A later boolean, fillet, or mirror drops it: call require last."}
            for name in asked if name.casefold() not in there]


def still(build, one, pose):
    """A name in the pose that moves no part of what is measured, or None: a cut can drop a joint, and its name then
    means the joint of another. A gap without `to` is to everything, so there it cannot be told."""
    build.joints.check(pose)
    if "gap" in one and "to" not in one:
        return None
    moving = set()
    for ref in (*one["refs"], *(ref for ref in one.get("others", ()) if ref in build.parts)):
        for name in build.joints.chain(build.parts[ref].get("joint")):
            while name:
                moving.add(name)
                follows = build.joints.all[name]["follows"]
                name = follows and follows[0]
    return next((name for name in pose if name not in moving), None)


def judged(build, required, limits=(), seconds=3):
    """[{"name", "ref", "ok", "text", "refs", "pose"}]. `ok` is None when it is not known whether it is kept, and `text` says why."""
    end, found, named = time.monotonic() + seconds, [], {}
    asked = lambda one: {key: one[key] for key in one if key not in ("name", "ref", "refs", "others", "at", "numbered")}
    for one in [*required, *(limit for limit in limits if "name" in limit)]:
        named.setdefault(one["name"].casefold(), []).append(one)
    for one in sorted(required, key=lambda one: "gap" in one):  # the quick ones first
        same, pose = named[one["name"].casefold()], one.get("at", {})
        one = {**one, "refs": [ref for ref in one["refs"] if ref in build.parts]}
        try:
            if any(asked(other) != asked(one) for other in same):
                raise ValueError("Another requirement has this name too.")
            if len(same) > 1 and one.get("numbered"):
                raise ValueError(f"{one['numbered']} in its pose is one joint of the whole model, and {len(same)} parts have this "
                                 "requirement. Give each joint inside one of them a name of its own.")
            if "mass" in one:
                raise ValueError("A later mass limit on the same part took its place.")
            if "value" in one:
                rank, text, refs = value(one)
            elif not one["refs"]:
                raise ValueError("There is no shape in it.")
            elif time.monotonic() > end:
                raise TimeoutError("No time left in this build.")
            elif idle := still(build, one, pose):
                raise ValueError(f"{idle} in its pose moves no part of {'it or of what it is measured to' if 'gap' in one else 'it'}. "
                                 "The joint may be gone, as after a cut that came after hinge().")
            elif "gap" in one:
                rank, text, refs = gap(build, one, end)
            else:
                build.pose(pose)
                rank, text, refs = size(build, one)
        except Exception as e:  # a requirement never fails a build
            rank, text, refs, pose = RANK[None], (str(e) or type(e).__name__)[:300], None, {}
        if len(same) > 1:
            text = f"{one['ref']}: {text}"
        # an assembly by its own ref: a list of all its parts would be in every state and every kept build
        found.append({"name": one["name"], "ref": one["ref"], "ok": {r: k for k, r in RANK.items()}[rank], "text": text,
                      "refs": refs or (one["refs"] if len(one["refs"]) == 1 else [one["ref"]]), "pose": pose})
    return found
