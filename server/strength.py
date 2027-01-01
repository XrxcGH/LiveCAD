# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["ngsolve==6.2.2608", "numpy"]
# ///
"""Static stress, buckling, and lowest natural frequency of one solid, one job per line: see library/strength.py for
the study. Millimeters, N, MPa.

ngsolve and netgen are LGPL-2.1 and bring their own OpenCascade, so they run in a process of their own.
"""
import json
import os
import sys
import time
from math import pi, sqrt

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
FACTOR = 1000             # a part that buckles only above this many times its loads does not buckle
STEPS = 64                # Lanczos vectors at most; two arrays of them take 400 MB at LIMIT
TOLERANCE = 1e-4          # of an eigenvalue
NARROW = 1e-9             # faces this easy to turn about one axis, against all three, hold no moment about it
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


def picture(points, triangles, moved, smooth):
    """The surface as it was solved: how many vertices and triangles, each vertex as x, y, z, von Mises, dx, dy, dz, then
    the vertices of each triangle."""
    used, triangles = np.unique(triangles, return_inverse=True)
    stress = von_mises(smooth.vec.FV().NumPy().reshape(-1, 6)[used])
    all_, space = moved.vec.FV().NumPy(), moved.space  # a component's first values are those at the vertices
    shift = np.column_stack([all_[space.Range(k).start + used] for k in range(3)])
    return (np.array([len(used), triangles.size // 3], "<u4").tobytes()
            + np.column_stack([points[used], stress, shift]).astype("<f4").tobytes() + triangles.astype("<u4").tobytes())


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


def carried_to_rim(stress, where, rim, at, reach):
    """The stress at sample `at` carried on to the fixed rim beside it, along the slope; itself when none is near."""
    if not len(rim):
        return float(stress[at])
    to = rim[np.linalg.norm(rim - where[at], axis=1).argmin()] - where[at]
    if np.linalg.norm(to) > 1.5 * reach:
        return float(stress[at])
    behind = np.linalg.norm(where - (where[at] - to), axis=1).argmin()
    return float(stress[at] + max(stress[at] - stress[behind], 0))


def von_mises(s):
    xx, yy, zz, xy, yz, xz = s.T
    return np.sqrt(((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) / 2 + 3 * (xy * xy + yz * yz + xz * xz))


def largest(apply, inverted, n, floor=0.0):
    """The largest eigenvalue of K^-1 B, for a symmetric B and a positive definite K, and whether it settled.
    apply(x) is B x and inverted(r) is K^-1 r, both new arrays of n numbers. Below floor its value does not matter.

    Lanczos in the energy of K, each vector made orthogonal to all before it. Only the value is wanted, so a double
    one, as of a square column, needs no block of vectors.
    """
    steps = min(STEPS, n)
    q, p = np.empty((steps, n)), np.empty((steps, n))     # p is K q
    h = np.zeros((steps, steps))                          # q B q
    r = np.random.default_rng(0).standard_normal(n)       # the same answer each run
    w = inverted(r)
    size = sqrt(w @ r)
    for j in range(steps):
        q[j], p[j] = w / size, r / size
        r = apply(q[j])
        h[j, :j + 1] = h[:j + 1, j] = q[:j + 1] @ r
        w = inverted(r)                                   # so K w = r
        for _ in range(2):                                # once leaves too much of the earlier vectors
            along = p[:j + 1] @ w
            w -= along @ q[:j + 1]
            r -= along @ p[:j + 1]
        size = sqrt(max(w @ r, 0))
        values, vectors = np.linalg.eigh(h[:j + 1, :j + 1])
        value, off = float(values[-1]), float(size * abs(vectors[-1, -1]))
        if j + 1 == n or size <= 1e-10 * np.abs(values).max():     # nothing is left to look at
            return value, True
        # not before 12 steps: a smaller eigenvalue can look settled while the largest has not shown yet
        if j >= 11 and (off <= TOLERANCE * max(value, floor) or value + off < floor):
            return value, True
    return value + off, False                             # not settled: err to the side that fails sooner


def largest_of(stiffness, other, inverse, free, floor=0.0):
    """largest() of other x = t stiffness x over the free unknowns, with the factorization at hand. other is a matrix
    and what lever() adds to it: pairs of rows and a small matrix, for rows^T small rows."""
    matrix, added = other
    x, y = stiffness.CreateColVector(), stiffness.CreateColVector()

    def times(matrix, part):
        full = x.FV().NumPy()
        full[:] = 0
        full[free] = part
        y.data = matrix * x
        return y.FV().NumPy()[free]                       # a copy

    def both(v):
        return sum((rows.T @ (small @ (rows @ v)) for rows, small in added), times(matrix, v))

    return largest(both, lambda r: times(inverse, r), int(free.sum()), floor)


def lever(mesh, space, region, point, force):
    """A force at a point away from the faces of region, which hold it as the end of a rigid arm without weight.

    They take the traction force / area, and spin x r for its moment about their center. The answer is mean, turn,
    unit, and swing. For a displacement u, mean @ u and turn @ u are the mean shift and turn of the faces, and unit @ u
    is how far the point moves, so force @ unit is the load vector. swing goes with turn into push: what the force does
    as the arm turns.
    """
    def over(f):
        return ngs.Integrate(f, mesh, ngs.BND, definedon=region, order=6)

    def loaded(traction):
        form = ngs.LinearForm(space)
        form += ngs.InnerProduct(traction, space.TestFunction()) * ngs.ds(definedon=region)
        form.Assemble()
        return np.array(form.vec.FV().NumPy())            # a copy

    area = over(ngs.CF(1))
    center = [over(f) / area for f in (ngs.x, ngs.y, ngs.z)]
    r = ngs.CF((ngs.x, ngs.y, ngs.z)) - ngs.CF(tuple(center))
    spread = np.array([[over(r[i] * r[j]) for j in range(3)] for i in range(3)])     # of r r^T
    inertia = np.trace(spread) * np.eye(3) - spread
    if not np.linalg.eigvalsh(inertia)[0] > NARROW * np.trace(inertia):
        raise ValueError("The faces that hold a force or a mass at a point are too narrow for its moment; "
                         "name a wider face, or more faces.")
    ease, arm = np.linalg.inv(inertia), np.asarray(point, float) - center
    turn = np.array([loaded(ngs.Cross(ngs.CF(tuple(row.tolist())), r)) for row in ease])
    mean = np.array([loaded(ngs.CF(tuple(row.tolist()))) for row in np.eye(3) / area])
    unit = mean + np.cross(arm, np.eye(3)) @ turn
    # After a small turn t the arm asks for the moment (t x arm) x force. The stress already counts what the tractions
    # do as they ride along, the integral of (t x r) x traction. swing t is the first less the second.
    spin = ease @ np.cross(arm, force)
    swing = np.outer(arm, force) - arm @ force * np.eye(3) + spread @ np.cross(np.eye(3), spin)
    return mean, turn, unit, (swing + swing.T) / 2        # symmetric but for rounding


def pulled(item, point, vector=np.asarray, cross=np.cross):
    """What an acceleration does to a mass at a point, in mm/s2. In a body that turns (turning in rad/s, speeding in
    rad/s2) it is as given only at the point about: a mass further out is thrown outward, and lags as the turning
    speeds up. With ngsolve's vector and cross it is a field over the part.

    shortcut: a part that bends is not thrown out more for it, which counts close to the speed at which it whirls.
    """
    pull = vector(np.asarray(item["acceleration"], float) * G)
    if "about" not in item:
        return pull
    out, turning, speeding = (point - vector(item["about"]), *(vector(item[key]) for key in ("turning", "speeding")))
    return pull - cross(speeding, out) - cross(turning, cross(turning, out))


def solve(mesh, space, study, count, fixed):
    """Displacement and load vector, the force of the fixtures on the part, and what buckling and frequency need."""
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
    mass = ngs.BilinearForm(space, symmetric=True)
    mass += study["density"] * 1e-9 * ngs.InnerProduct(u, v) * ngs.dx     # tonnes
    carried = []                                          # tonnes per mm2, and where
    free = np.array(space.FreeDofs(), bool)

    def fall(at):
        """mm/s2, on a mass at a point."""
        return sum((pulled(item, np.asarray(at, float)) for item in study["loads"] if "acceleration" in item), np.zeros(3))

    # what acts at a point away from its faces: the load of it all, and what it adds to the matrices push and mass
    away, to_push, to_mass = np.zeros(space.ndof), [], []
    for item in study["loads"]:
        tonnes = float(item.get("mass", item.get("inert", 0))) * 1e-3    # inert: its weight is the force beside it
        if tonnes:
            region = mesh.Boundaries(names(item["faces"], count))
            thin = tonnes / ngs.Integrate(ngs.CF(1), mesh, ngs.BND, definedon=region)
            mass += thin * ngs.InnerProduct(u.Trace(), v.Trace()) * ngs.ds(definedon=region)
            if "at" not in item:                          # one at a point is pulled on there, below
                carried.append((thin, ngs.ds(definedon=region)))
        if "at" in item:
            acting = tonnes * fall(item["at"]) if "mass" in item else np.asarray(item["force"], float)
            mean, turn, unit, swing = lever(mesh, space, mesh.Boundaries(names(item["faces"], count)), item["at"],
                                            acting)
            away += acting @ unit
            to_push.append((turn[:, free], swing))
            if tonnes:
                # The mass stays spread as above, or it would turn too easily, but all of it stands off by the arm:
                # the mean of |u + turn x arm|^2 over the faces is that of |u|^2, plus |unit u|^2 - |mean u|^2.
                to_mass += [(unit[:, free], tonnes * np.eye(3)), (mean[:, free], -tonnes * np.eye(3))]
    for item in study["loads"]:
        if "mass" in item or "at" in item:
            continue
        if "acceleration" in item:
            pull = pulled(item, position, lambda v: ngs.CF(tuple(map(float, v))), ngs.Cross)    # on every mass
            for heavy, there in [(study["density"] * 1e-9, ngs.dx), *carried]:
                load += heavy * ngs.InnerProduct(pull, v) * there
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
            raise ValueError("A load is a force, a pressure, a torque, an acceleration, or a mass that is carried.")
        load += ngs.InnerProduct(traction, v) * on
    stiffness.Assemble()
    load.Assemble()
    load.vec.FV().NumPy()[:] += away
    moved = ngs.GridFunction(space)
    inverse = stiffness.mat.Inverse(space.FreeDofs(), inverse="sparsecholesky")
    moved.vec.data = inverse * load.vec
    rest = load.vec.CreateVector()
    rest.data = stiffness.mat * moved.vec - load.vec
    # the vertex functions add up to one, so their residuals add up to the total force
    values = rest.FV().NumPy()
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
    # assembled for every mesh: refining changes the mesh in place, and the last one solved is only known after that
    push = ngs.BilinearForm(space, symmetric=True)        # pushing counts up, pulling stiffens
    push += -1 * ngs.InnerProduct(ngs.Grad(u) * stress, ngs.Grad(v)) * ngs.dx
    # A pressure turns with the surface. Without this it buckles slender parts that no real pressure buckles.
    for item in study["loads"]:
        if "pressure" in item:
            # how the force on the surface changes as the surface moves, made symmetric
            def turned(w):
                grad = ngs.Grad(w).Trace()                    # along the surface
                return ngs.Trace(grad) * normal - grad.trans * normal

            push += (-0.5 * float(item["pressure"]) * out
                     * (ngs.InnerProduct(turned(u), v.Trace()) + ngs.InnerProduct(turned(v), u.Trace()))
                     * ngs.ds(definedon=mesh.Boundaries(names(item["faces"], count))))
    push.Assemble()
    mass.Assemble()
    return moved, six, reactions, (stiffness.mat, (push.mat, to_push), (mass.mat, to_mass), inverse, free)


def meshed(shape, size, curvature):
    mesh = ngs.Mesh(OCCGeometry(shape).GenerateMesh(maxh=size, curvaturesafety=curvature))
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
    if not study["loads"]:
        raise ValueError("No loads: give the study at least one load.")
    if any(f"f{n}" in fixed for item in study["loads"] for n in item.get("faces", [])):
        raise ValueError("A load is on a fixed face, where the fixture takes it; load only faces that are not fixed.")
    volume = shape.solids[0].mass
    area = sum(f.mass for f in shape.faces)
    low, high = shape.bounding_box
    diagonal = float(np.linalg.norm([high[k] - low[k] for k in range(3)]))
    wall = 2 * volume / area                    # exact for a wide plate, the mean wall otherwise
    size = min(max(wall / 2, (volume / (0.118 * START)) ** (1 / 3)), diagonal / 10)
    reach = min(wall / 2, diagonal / 20)
    send({"progress": 0.05})
    # A first mesh that follows many small curves takes minutes; the refinement below finds those that matter.
    curvature = 1 if count < 60 else 0.5
    mesh = meshed(shape, size, curvature)
    rule = ngs.IntegrationRule(points=NODES, weights=[1] * len(NODES))
    last, result, settled, notes = None, None, False, []
    for turn in range(8):
        space = ngs.VectorH1(mesh, order=2, dirichlet="|".join(sorted(fixed)))
        for _ in range(6):    # only the first mesh can be too large; curves set its size more than maxh does
            if result or space.ndof <= LIMIT:
                break
            size *= (space.ndof / LIMIT * 1.3) ** (1 / 3)
            curvature /= 2
            mesh = meshed(shape, size, curvature)
            space = ngs.VectorH1(mesh, order=2, dirichlet="|".join(sorted(fixed)))
        if space.ndof > LIMIT:
            if result:
                break
            raise ValueError(f"The part is too detailed to study: its coarsest mesh has {space.ndof:,} unknowns, "
                             f"above {LIMIT:,}. Study a simpler form of it, with fewer small curves.")
        matrices = None    # frees the last factorization before the next one takes its memory
        moved, six, reactions, matrices = solve(mesh, space, study, count, fixed)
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
        hot = carried_to_rim(stress, where, rim, judged, reach)
        result = dict(hot=hot, picture=picture(points, triangles, moved, smooth), stress=float(stress[judged]),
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
                     f"the judged stress leaves that peak out.")
    if not result["stress"] > 0:
        raise ValueError("The loads leave the part without stress; check the loads and the faces they are on.")
    # a clamped rim's own stress is left out above, so the slope beside it is carried to the rim
    if result["hot"] > (1 + 1e-6) * result["stress"]:
        result["stress"], result["peak"] = result["hot"], max(result["peak"], result["hot"])
        notes.append(f"The stress rises toward a fixed face; it is judged as carried to the rim along its slope "
                     f"from {reach:.2g} mm and more away.")
    send({"progress": 0.95})
    stiffness, push, mass, inverse, free = matrices
    t, sure = largest_of(stiffness, push, inverse, free, 1 / FACTOR)
    buckling = 1 / t if t * FACTOR >= 1 else None
    if buckling is not None:
        if not sure:
            notes.append("The buckling factor had not settled; treat it as approximate.")
        notes.append("Buckling is linear, of a perfect shape: a thin curved shell can buckle at a small part of the "
                     "factor, and a part near its yield strength fails before either limit.")
    t, sure = largest_of(stiffness, mass, inverse, free)
    # loads that press the part lower it by at most this, to nothing where it buckles
    frequency = 1 / (2 * pi * sqrt(t)) * sqrt(max(1 - 1 / buckling, 0) if buckling else 1)
    if not sure:
        notes.append("The natural frequency had not settled; treat it as approximate.")

    with open(job["field"], "wb") as f:
        f.write(result["picture"])

    safety = min(study["yield"] / result["stress"], 1e6)
    limit, above = study.get("deflection"), study.get("above")
    masses = [item for item in study["loads"] if "mass" in item or "inert" in item]
    if any("at" in item for item in masses):
        notes.append("A mass at a point turns about its own center as if it were spread like the faces that hold it. "
                     "For a body larger than they are, given as one mass, the frequency comes out too high, sometimes "
                     "far too high: give it as four quarters, as carried() says"
                     f"{', in a study without from_run' if any('inert' in item for item in masses) else ''}.")
    if above is not None and any("inert" in item for item in masses):
        notes.append("The frequency leaves out a loose part that lies on what a joint moves, or is gripped by it: give "
                     "all masses with carried() in a second study, without from_run.")
    if above is not None and not masses:
        notes.append("The frequency is of the part alone. What it carries lowers it: give that mass with "
                     "carried(faces, kg).")
    return {"safety": safety, "stress": result["stress"], "peak": result["peak"], "where": result["where"],
            "deflection": result["deflection"],
            "buckling": buckling, "frequency": frequency,
            "ok": bool(safety >= study["safety"] and (limit is None or result["deflection"] <= limit)
                       and (buckling is None or buckling >= study["safety"])
                       and (above is None or frequency >= above)),
            "elements": result["elements"], "seconds": round(time.monotonic() - began, 2),
            "reactions": result["reactions"], "notes": notes}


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
