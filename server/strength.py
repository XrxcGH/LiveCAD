# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["ngsolve==6.2.2608", "numpy"]
# ///
"""Static stress of one solid, one job per line: see library/strength.py for the study. Millimeters, N, MPa.

ngsolve and netgen are LGPL-2.1 and bring their own OpenCascade, so they run in a process of their own.
"""
import json
import os
import sys
import time

# Private copies of stdin and stdout, so that what C++ prints cannot break the protocol.
PROTO = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
JOBS = os.fdopen(os.dup(0), "r", encoding="utf-8")
os.dup2(2, 1)
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)

# Four threads are as fast as all of them, and each thread takes memory: 5.6 GB with sixteen, 1.1 GB with four.
for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "NGS_NUM_THREADS"):
    os.environ.setdefault(name, "4")

import netgen.meshing
import ngsolve as ngs
import numpy as np
from netgen.occ import OCCGeometry

LIMIT = 400_000           # unknowns
START = 8000              # elements the first mesh may have, about 35,000 unknowns
G = 9806.65               # mm/s2, standard gravity
CHANGE = 0.05             # of the judged stress between two meshes
# corners and edge midpoints of the reference tetrahedron
NODES = [(1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0), (.5, .5, 0), (.5, 0, .5), (.5, 0, 0), (0, .5, .5),
         (0, .5, 0), (0, 0, .5)]


def send(message):
    PROTO.write(json.dumps(message, allow_nan=False) + "\n")
    PROTO.flush()


def read_shape(path):
    """The geometry with face n of OpenCascade's TopExp order named fn, whatever order netgen meshes them in."""
    shape = OCCGeometry(path).shape
    solids = len(shape.solids)
    if solids != 1:
        raise ValueError(f"The part has {solids} solids; study one solid at a time.")
    faces = []
    for face in shape.faces:          # explorer order, a shared face comes twice
        if face not in faces:
            faces.append(face)
    for n, face in enumerate(faces, 1):
        face.name = f"f{n}"
    return shape, len(faces)


def names(numbers, count):
    for n in numbers:
        if type(n) is not int or not 1 <= n <= count:
            raise ValueError(f"The part has no face {n}; it has faces 1 to {count}.")
    if not numbers:
        raise ValueError("A load names no face; give it at least one.")
    return "|".join(f"f{n}" for n in sorted(set(numbers)))


def surface(mesh):
    """Vertex positions, surface triangles, their face names, and outward unit normals."""
    points = np.array([v.point for v in mesh.vertices])
    triangles, faces = [], []
    for element in mesh.Elements(ngs.BND):
        triangles.append([v.nr for v in element.vertices])
        faces.append(element.mat)
    triangles, faces = np.array(triangles), np.array(faces)
    a, b, c = (points[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    normals *= np.sign(np.einsum("ij,ij->", a, normals)) or 1     # the enclosed volume is positive
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    return points, triangles, faces, normals


def edges_of(points, triangles, faces, normals, fixed):
    """Points on the rims of the fixed faces, and on sharp inside corners."""
    sides = {}
    for t, triangle in enumerate(triangles.tolist()):
        for k in range(3):
            a, b, opposite = triangle[k], triangle[(k + 1) % 3], triangle[(k + 2) % 3]
            sides.setdefault((min(a, b), max(a, b)), []).append((t, opposite))
    rim, corner = [], []
    for (a, b), pair in sides.items():
        if len(pair) != 2 or faces[pair[0][0]] == faces[pair[1][0]]:
            continue
        (s, _), (t, opposite) = pair
        ends = [points[a], (points[a] + points[b]) / 2, points[b]]
        if (faces[s] in fixed) != (faces[t] in fixed):
            rim += ends
        away = points[opposite] - points[a]
        edge = points[b] - points[a]
        away -= edge * (away @ edge) / (edge @ edge)
        if away @ normals[s] > 0.3 * np.linalg.norm(away):
            corner += ends
    return np.array(rim).reshape(-1, 3), np.array(corner).reshape(-1, 3)


def near(points, others, reach):
    """Which points are within reach of one of the others."""
    found = np.zeros(len(points), bool)
    if not len(others):
        return found
    for start in range(0, len(points), 2000):
        part = points[start:start + 2000]
        close = others[np.all((others >= part.min(0) - reach) & (others <= part.max(0) + reach), axis=1)]
        for i in range(0, len(close), 500):
            gaps = part[:, None, :] - close[None, i:i + 500, :]
            found[start:start + 2000] |= (np.einsum("ijk,ijk->ij", gaps, gaps) <= reach * reach).any(1)
    return found


def highest_outside(values, points, rim, reach):
    """The index of the largest value that is not within reach of a rim."""
    order = np.argsort(values)[::-1]
    for start in range(0, len(order), 2000):
        part = order[start:start + 2000]
        outside = np.flatnonzero(~near(points[part], rim, reach))
        if len(outside):
            return part[outside[0]]
    return order[0]


def von_mises(s):
    xx, yy, zz, xy, yz, xz = s.T
    return np.sqrt(((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) / 2 + 3 * (xy * xy + yz * yz + xz * xz))


def solve(mesh, space, study, count, fixed):
    """Displacement and load vector, and the force of the fixtures on the part."""
    E, nu = study["E"], study["nu"]
    lam, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 + 2 * nu)
    u, v = space.TnT()
    eu, ev = ngs.Sym(ngs.Grad(u)), ngs.Sym(ngs.Grad(v))
    stiffness = ngs.BilinearForm(space, symmetric=True)
    stiffness += (lam * ngs.Trace(eu) * ngs.Trace(ev) + 2 * mu * ngs.InnerProduct(eu, ev)) * ngs.dx
    load = ngs.LinearForm(space)
    position = ngs.CF((ngs.x, ngs.y, ngs.z))
    normal = ngs.specialcf.normal(3)
    # the sign that makes the normal point out of the solid
    out = 1 if ngs.Integrate(position * normal, mesh, ngs.BND) > 0 else -1
    for item in study["loads"]:
        if "acceleration" in item:
            pull = np.asarray(item["acceleration"], float) * study["density"] * 1e-9 * G
            load += ngs.InnerProduct(ngs.CF(tuple(pull.tolist())), v) * ngs.dx
            continue
        region = mesh.Boundaries(names(item["faces"], count))
        on = ngs.ds(definedon=region)
        if "force" in item:
            area = ngs.Integrate(ngs.CF(1), mesh, ngs.BND, definedon=region)
            traction = ngs.CF(tuple(float(x) / area for x in item["force"]))
        elif "pressure" in item:
            traction = -float(item["pressure"]) * out * normal
        elif "torque" in item:
            point, axis = (np.asarray(x, float) for x in item["axis"])
            if not np.linalg.norm(axis) > 0:
                raise ValueError("Give the torque axis a direction that is not zero.")
            axis = axis / np.linalg.norm(axis)
            r = position - ngs.CF(tuple(point.tolist()))
            a = ngs.CF(tuple(axis.tolist()))
            arm = r - ngs.InnerProduct(r, a) * a
            second = ngs.Integrate(ngs.InnerProduct(arm, arm), mesh, ngs.BND, definedon=region, order=6)
            traction = float(item["torque"]) / second * ngs.Cross(a, arm)
        else:
            raise ValueError("A load is a force, a pressure, a torque, or an acceleration.")
        load += ngs.InnerProduct(traction, v) * on
    stiffness.Assemble()
    load.Assemble()
    moved = ngs.GridFunction(space)
    moved.vec.data = stiffness.mat.Inverse(space.FreeDofs(), inverse="sparsecholesky") * load.vec
    rest = load.vec.CreateVector()
    rest.data = stiffness.mat * moved.vec - load.vec
    # the vertex functions add up to one, so their residuals add up to the total force
    values, free = rest.FV().NumPy(), np.array(space.FreeDofs(), bool)
    reactions, total = [], []
    for k in range(3):
        block = space.Range(k)
        at = slice(block.start, block.start + mesh.nv)
        reactions.append(float(values[at][~free[at]].sum()))
        total.append(float(load.vec.FV().NumPy()[at].sum()))
    miss = np.linalg.norm(np.add(reactions, total))
    size = np.abs(load.vec.FV().NumPy()).sum()
    if not np.isfinite(moved.vec.FV().NumPy()).all() or miss > 1e-5 * size + 1e-9:
        raise ValueError("The fixtures do not balance the loads; fix a face that holds the whole part.")
    eps = ngs.Sym(ngs.Grad(moved))
    stress = lam * ngs.Trace(eps) * ngs.Id(3) + 2 * mu * eps
    six = ngs.CF((stress[0, 0], stress[1, 1], stress[2, 2], stress[0, 1], stress[1, 2], stress[0, 2]))
    return moved, six, reactions


def meshed(shape, size):
    # finer than netgen's default on curves, where stress gathers: one refinement fewer around a hole
    mesh = ngs.Mesh(OCCGeometry(shape).GenerateMesh(maxh=size, curvaturesafety=3))
    mesh.Curve(2)
    return mesh


def analyze(job):
    began = time.monotonic()
    study = job["study"]
    if not study.get("fixed"):
        raise ValueError("Nothing holds the part: name at least one face in fixed.")
    if not (study["E"] > 0 and -1 < study["nu"] < 0.5 and study["yield"] > 0 and study["density"] > 0):
        raise ValueError("Give E, yield, and density above 0, and nu between -1 and 0.5.")
    shape, count = read_shape(job["brep"])
    fixed = set(names(study["fixed"], count).split("|"))
    volume = shape.solids[0].mass
    area = sum(f.mass for f in shape.faces)
    low, high = shape.bounding_box
    diagonal = float(np.linalg.norm([high[k] - low[k] for k in range(3)]))
    wall = 2 * volume / area                    # exact for a wide plate, the mean wall otherwise
    size = min(max(wall / 2, (volume / (0.118 * START)) ** (1 / 3)), diagonal / 10)
    reach = min(wall / 2, diagonal / 20)
    send({"progress": 0.05})
    mesh = meshed(shape, size)
    rule = ngs.IntegrationRule(points=NODES, weights=[1] * len(NODES))
    last, result, settled, notes = None, None, False, []
    for turn in range(8):
        space = ngs.VectorH1(mesh, order=2, dirichlet="|".join(sorted(fixed)))
        if space.ndof > LIMIT:
            if result:
                break
            size *= (space.ndof / LIMIT * 1.3) ** (1 / 3)
            mesh = meshed(shape, size)
            space = ngs.VectorH1(mesh, order=2, dirichlet="|".join(sorted(fixed)))
        moved, six, reactions = solve(mesh, space, study, count, fixed)
        smooth = ngs.GridFunction(ngs.H1(mesh, order=1, dim=6))
        smooth.Set(six)
        at = mesh.MapToAllElements(rule, ngs.VOL)
        where = np.asarray(ngs.CF((ngs.x, ngs.y, ngs.z))(at))
        stress = von_mises(np.asarray(smooth(at)))
        shift = np.asarray(moved(at))
        points, triangles, faces, normals = surface(mesh)
        rim, corner = edges_of(points, triangles, faces, normals, fixed)
        judged = highest_outside(stress, where, rim, reach)
        peak = int(np.argmax(stress))
        deflection = float(np.linalg.norm(shift, axis=1).max())
        sharp = bool(near(where[[judged]], corner, reach / 2)[0])
        result = dict(mesh=mesh, moved=moved, smooth=smooth, stress=float(stress[judged]),
                      peak=float(stress[peak]), where=where[judged].tolist(), deflection=deflection,
                      reactions=reactions, elements=mesh.ne, sharp=sharp,
                      corner=bool(near(where[[peak]], corner, reach / 2)[0]),
                      at_rim=bool(near(where[[peak]], rim, reach)[0]))
        send({"progress": min(0.9, 0.3 + 0.2 * turn)})
        if last is not None:
            steady = abs(result["stress"] - last[0]) <= CHANGE * result["stress"]
            # a sharp corner has no finite stress: settle for a deflection that no longer moves
            if steady or (sharp and abs(deflection - last[1]) <= 0.02 * deflection):
                settled = True
                break
        last = result["stress"], deflection
        # refine where the recovered stress differs most from the computed one, outside the fixed rims
        gap = smooth - six
        error = np.array(ngs.Integrate(ngs.InnerProduct(gap, gap), mesh, ngs.VOL, element_wise=True))
        centers = where.reshape(mesh.ne, len(NODES), 3)[:, :4].mean(1)
        error[near(centers, rim, reach)] = 0
        order = np.argsort(error)[::-1]
        mark = np.zeros(mesh.ne, bool)
        mark[order[:np.searchsorted(np.cumsum(error[order]), 0.25 * error.sum()) + 1]] = True
        mark[judged // len(NODES)] = True
        if space.ndof * (1 + 3 * mark.mean()) > LIMIT:
            break
        for element in mesh.Elements(ngs.VOL):
            mesh.SetRefinementFlag(element, bool(mark[element.nr]))
        mesh.Refine()
        mesh.Curve(2)

    if not settled:
        notes.append("The stress had not settled within 5 percent at the largest mesh; treat it as approximate.")
    if result["corner"] or result["sharp"]:
        notes.append("The peak sits at a sharp inside corner, where the stress grows with a finer mesh; "
                     "round the corner to get a true value.")
    if result["at_rim"] and result["peak"] > (1 + CHANGE) * result["stress"]:
        notes.append(f"The peak is at the rim of a fixed face, where it grows without end; "
                     f"the judged stress is taken {reach:.2g} mm or more away.")
    notes.append("Buckling is not checked.")

    asked = np.fromfile(job["points"], "<f4").reshape(-1, 3).astype(float)
    field = sample(result, asked)
    field.astype("<f4").tofile(job["field"])

    safety = min(study["yield"] / result["stress"], 1e6) if result["stress"] > 0 else 1e6
    limit = study.get("deflection")
    return {"safety": safety, "stress": result["stress"], "peak": result["peak"], "where": result["where"],
            "deflection": result["deflection"],
            "ok": bool(safety >= study["safety"] and (limit is None or result["deflection"] <= limit)),
            "elements": result["elements"], "seconds": round(time.monotonic() - began, 2),
            "reactions": result["reactions"], "notes": notes}


def sample(result, asked):
    """von Mises and displacement at each asked point. A point just off the mesh moves inward until it is in."""
    mesh = result["mesh"]
    field = np.zeros((len(asked), 4))
    if not len(asked):
        return field
    found = mesh(asked[:, 0], asked[:, 1], asked[:, 2])
    inside = found["nr"] >= 0
    if inside.any():
        field[inside, 0] = von_mises(np.asarray(result["smooth"](found[inside])))
        field[inside, 1:] = np.asarray(result["moved"](found[inside]))
    lost = np.flatnonzero(~inside)
    if len(lost):
        # shortcut: nearest element by brute force, slow when more than 100,000 points are off the curved mesh
        points = np.array([v.point for v in mesh.vertices])
        centers = points[[[v.nr for v in e.vertices] for e in mesh.Elements(ngs.VOL)]].mean(1)
        toward = np.concatenate([centers[((asked[part, None, :] - centers[None]) ** 2).sum(2).argmin(1)]
                                 for part in np.array_split(lost, len(lost) // 256 + 1)])
        for share in (0.01, 0.05, 0.25, 1):          # 1 is the element's center, always inside or next to it
            moved_in = asked[lost] + share * (toward - asked[lost])
            found = mesh(moved_in[:, 0], moved_in[:, 1], moved_in[:, 2])
            inside = found["nr"] >= 0
            if inside.any():
                field[lost[inside], 0] = von_mises(np.asarray(result["smooth"](found[inside])))
                field[lost[inside], 1:] = np.asarray(result["moved"](found[inside]))
            lost, toward = lost[~inside], toward[~inside]
            if not len(lost):
                break
    return field


def main():
    netgen.meshing.SetMessageImportance(0)
    ngs.ngsglobals.msg_level = 0
    send({"ready": os.getpid()})
    for line in JOBS:
        try:
            with ngs.TaskManager():
                reply = analyze(json.loads(line))
        except ValueError as e:
            reply = {"error": str(e)}
        except Exception as e:
            reply = {"error": f"The study failed ({type(e).__name__}: {e}); check the part and the loads."}
        send(reply)


if __name__ == "__main__":
    main()
