"""Which parts of a build cut into each other, and which touch nothing.

Candidate pairs come from the parts' boxes, then each distinct pair (two meshes in one relative place) is
intersected as triangle meshes with manifold3d, and a common volume is confirmed with the exact shapes.

Smallest overlap found for sure: 0.005 mm thick between flat faces. Where curved faces meet, the common volume
must be on average thicker than the two meshing tolerances added (each 0.1% of its part's size, from 0.01 to
0.5 mm), so count on twice that sum: 0.04 mm for small parts, 2 mm for parts 500 mm across.
Curved parts that miss each other by less than that sum can count as touching. A thinner common volume still
counts where two parallel cylinders reach into each other, as a shaft in a hole that is too small for it.

"fit" is an overlap that is meant: a press fit of at most 0.1% of the diameter plus 0.03 mm, up to a thread
depth where the drawing of one of the two names a thread of that diameter (a screw or nut of bd_warehouse always does)
or a bought one has a modeled thread there, and wires that only press into each other (or run in one harness).
"""
import hashlib
import math
import os
import time

import manifold3d
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopoDS import TopoDS
from OCP.collections import List_TopoDS_Shape

from cad_mesh import bounds, keys, placement, properties, submap, xyz

TOUCH = 0.05  # parts this close are connected
FLAT = 0.002  # a common volume between flat faces thinner than this is rounding
FUZZY = 1e-4
# Diameter to thread pitch: ISO 261 coarse, and ASME B1.1 UNC where its pitch is the larger one.
PITCH = sorted({0: 0, 1.6: .35, 2: .4, 2.5: .45, 2.845: .635, 3: .5, 3.505: .794, 4: .7, 4.166: .794, 4.826: 1.058,
                5: .8, 6: 1, 6.35: 1.27, 7.938: 1.411, 8: 1.25, 9.525: 1.588, 10: 1.5, 12: 1.75, 12.7: 1.954,
                16: 2, 20: 2.5, 24: 3, 30: 3.5, 36: 4, 42: 4.5, 48: 5, 56: 5.5, 64: 6}.items())
THREAD = 0.6134  # ISO 68-1 external thread depth, in pitches
HINT = ('If this is a screw in its thread, name the thread on the part with the hole, with the diameter of that hole, such as '
        'part.drawing = {"threads": [{"diameter": 4.2, "text": "M5"}]}.')
MESHES = {}  # mesh hash -> Solid


class Solid:
    """One stored mesh, ready for booleans."""

    def __init__(self, build, ref):
        header = build.header(ref)
        with open(os.path.join(build.data, "mesh", build.part(ref)["mesh"]), "rb") as f:
            f.seek(int.from_bytes(f.read(4), "little"), 1)
            floats = np.frombuffer(f.read(4 * (header["positions"] + header["normals"] + header["lines"])), "<f4")
            index = np.frombuffer(f.read(4 * header["indices"]), "<u4")
        points = self.points = floats[:header["positions"]].reshape(-1, 3)
        normals = floats[header["positions"]:][:header["normals"]].reshape(-1, 3)
        faces, self.index = header["faces"], index
        curved = np.concatenate([np.full(f["count"] // 3, f["type"] != "plane") for f in faces] or [[]]).astype(bool)
        # the deflection that cad_mesh.mesh_of meshed it with
        self.dev = min(max(0.001 * math.dist(*header["bbox"]), 0.01), 0.5) if curved.any() else 0.0
        self.cylinders = [c for f in faces if f["type"] == "cylinder" and f["count"]
                          if (c := cylinder(f, points, normals, index))]
        self.faces = len(faces)
        self.freeform = [index[f["start"]:f["start"] + f["count"]] for f in faces if f["type"] == "other" and f["count"]]
        self.manifold, self.normals = None, normals
        if len(index):
            _, first, weld = np.unique(np.rint(points * 1e4).astype(np.int64), axis=0,
                                       return_index=True, return_inverse=True)
            triangles = weld.reshape(-1)[index].reshape(-1, 3)
            whole = ((triangles != np.roll(triangles, 1, axis=1)).all(axis=1))
            mesh = manifold3d.Mesh(
                vert_properties=np.ascontiguousarray(points[first], np.float32),
                tri_verts=np.ascontiguousarray(triangles[whole], np.uint32),
                # odd for curved: a boolean's triangles keep the number of the one they came from
                face_id=np.ascontiguousarray(2 * np.arange(whole.sum()) + curved[whole], np.uint32))
            try:
                made = manifold3d.Manifold(mesh)
            except manifold3d.ManifoldError:  # it is not closed: an open surface, or a solid with one or with a gap
                return
            if not made.is_empty():
                self.manifold = made


def cylinder(face, points, normals, index):
    """(point on the axis, direction, radius, is it a hole) of a cylinder face."""
    used = index[face["start"]:face["start"] + face["count"]]
    axis, radius = np.array(face["axis"]), face["radius"]
    p, n = points[used].astype(float), normals[used].astype(float)
    other = np.argmin(n @ n[0])  # the normal that differs most
    for sign in (1, -1):
        a, b = p[0] - sign * radius * n[0], p[other] - sign * radius * n[other]
        if np.linalg.norm(np.cross(a - b, axis)) < 0.01 * radius:
            return a, axis, radius, sign < 0
    return None


def solid(build, ref):
    name = build.part(ref)["mesh"]
    if name not in MESHES:
        if len(MESHES) >= 4000:
            MESHES.clear()
        MESHES[name] = Solid(build, ref)
    return MESHES[name]


def thick_pieces(common, a, b):
    """[(volume, center, thickness)] of the pieces of a mesh intersection that faceting does not explain."""
    found = []
    for piece in common.decompose():
        volume, area = piece.volume(), piece.surface_area()
        if volume <= 0 or area <= 0:
            continue
        thickness = 2 * volume / area
        if thickness <= FLAT:
            continue
        if thickness <= a.dev + b.dev:
            mesh = piece.to_mesh()
            corners = np.asarray(mesh.vert_properties)[:, :3][np.asarray(mesh.tri_verts)]
            sizes = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
            curved = np.asarray(mesh.face_id) % 2 == 1
            if sizes[curved].sum() > 0.25 * sizes.sum():
                continue
        box = piece.bounding_box()
        found.append((volume, [(box[k] + box[k + 3]) / 2 for k in range(3)], thickness))
    return found


def exact_common(x, y):
    """The solids that two placed shapes share, as (shape, volume, center), or None when the boolean fails."""
    try:
        operation, first, second = BRepAlgoAPI_Common(), List_TopoDS_Shape(), List_TopoDS_Shape()
        first.Append(x)
        second.Append(y)
        operation.SetArguments(first)
        operation.SetTools(second)
        operation.SetFuzzyValue(FUZZY)
        operation.Build()
        if not operation.IsDone():
            return None
        found = []
        for shape in keys(submap(operation.Shape(), Kind.TopAbs_SOLID)):
            volume, center = properties(shape, BRepGProp.VolumeProperties_s)
            area, _ = properties(shape, BRepGProp.SurfaceProperties_s)
            if area > 0 and 2 * volume / area > FLAT / 2:
                found.append((shape, volume, center))
        return found
    except Exception:  # OpenCascade raises its own types
        return None


def smallest_side(shape, matrix):
    """The shortest side of a shared solid's box, squared to the part at `matrix` as that part was modeled."""
    low, high = bounds(shape.Moved(placement(matrix).Inverted()))
    return min(q - p for p, q in zip(low, high))


def crossed(a, b, rel, common):
    """Do parallel cylinders of the two reach into each other? Then a thin common volume is not faceting."""
    turn, shift = rel[:3, :3], rel[:3, 3]
    corners, off = np.asarray(common.to_mesh().vert_properties)[:, :3], a.dev + b.dev + 0.02
    on = lambda p, axis, r: np.abs(np.linalg.norm(np.cross(corners - p, axis), axis=1) - r) <= off
    for p, axis, r, hole in a.cylinders:
        for q, other, s, other_hole in b.cylinders:
            if (hole and other_hole) or np.linalg.norm(np.cross(turn @ other, axis)) >= 1e-3:
                continue
            apart = np.linalg.norm(np.cross(turn @ q + shift - p, axis))
            into = apart + s - r if hole else apart + r - s if other_hole else r + s - apart
            # what they share reaches both: a bearing in its bore shares nothing with the outside of the boss
            if into > 0.005 and apart < r + s and (on(p, axis, r) & on(turn @ q + shift, axis, s)).any():
                return True
    return False


def helical(part, p, axis, inner, outer, low, high):
    """Has the part a modeled thread in that ring, between two heights? Its flanks climb everywhere by the same height for a turn."""
    for used in map(np.unique, part.freeform):
        off, normals = part.points[used] - p, part.normals[used]
        around, along, lean = np.cross(axis, off), off @ axis, normals @ axis
        radius = np.linalg.norm(around, axis=1)
        flank = ((abs(lean) > 0.3) & (radius >= inner - 0.01) & (radius <= outer + 0.01)
                 & (along >= low - 0.01) & (along <= high + 0.01))
        climb = -np.einsum("ij,ij->i", around, normals)[flank] / lean[flank]  # mm per radian; 0 on a turned face
        if len(climb) > 8 and abs(np.median(climb)) > max(0.02, 5 * np.std(climb)):
            return True
    return False


def sleeve(pieces, a, b, rel, back):
    """(radial overlap, threads) when everything shared lies in thin rings around holes, else None.

    threads has [from diameter, to diameter, has a a modeled thread there, has b] for each ring that only a thread explains.
    """
    turn, shift = rel[:3, :3], rel[:3, 3]
    rings = []
    for p, axis, r, hole in a.cylinders:
        for q, other, s, other_hole in b.cylinders:
            if hole == other_hole:
                continue
            outer, inner = (s, r) if hole else (r, s)
            deep = outer - inner
            if not 0 < deep <= THREAD * float(np.interp(2 * outer, *zip(*PITCH))):
                continue
            between = turn @ q + shift - p
            if np.linalg.norm(np.cross(turn @ other, axis)) < 1e-3 and np.linalg.norm(np.cross(between, axis)) < 0.01:
                rings.append((p, axis, inner, outer, 2 * deep <= 0.002 * outer + 0.03))
    # a modeled thread has no outer cylinder: the ring a thread deep around a hole stands for it
    holes = [(p, axis, r) for p, axis, r, hole in a.cylinders if hole]
    holes += [(turn @ q + shift, turn @ other, s) for q, other, s, hole in b.cylinders if hole]
    rings += [(p, axis, r, r + THREAD * float(np.interp(2.4 * r, *zip(*PITCH))), False) for p, axis, r in holes]
    rings.sort(key=lambda ring: ring[3] - ring[2])  # the tightest counts: a stepped hole has several around one piece
    worst, filled = 0.0, {}  # ring -> the largest radius, the lowest, and the highest point of what lies in it
    for shape, volume, _ in pieces:
        corners = np.array([xyz(BRep_Tool.Pnt_s(TopoDS.Vertex(v)))
                            for v in keys(submap(shape, Kind.TopAbs_VERTEX))])
        corners = corners @ back[:3, :3].T + back[:3, 3]  # into a's frame
        for n, (p, axis, inner, outer, press) in enumerate(rings):
            along = (corners - p) @ axis
            radial = np.linalg.norm(np.cross(corners - p, axis), axis=1)
            if (radial.min() >= inner - 0.01 and radial.max() <= outer + 0.01
                    and volume <= 1.05 * math.pi * (outer**2 - inner**2) * np.ptp(along)):
                worst = max(worst, min(outer, radial.max()) - inner)
                if not press:
                    top, low, high = filled.get(n, (0, math.inf, -math.inf))
                    filled[n] = max(top, radial.max()), min(low, along.min()), max(high, along.max())
                break
        else:
            return None
    threads = []
    for n, (top, *heights) in filled.items():
        p, axis, inner, outer, _ = rings[n]
        threads.append([2 * inner, 2 * min(outer, top), helical(a, p, axis, inner, outer, *heights),
                        helical(b, (p - shift) @ turn, axis @ turn, inner, outer, *heights)])
    return worst, threads


def threaded(both, threads):
    """Is there a thread in all of these rings of `sleeve`: one that a drawing names, or a modeled one of a bought part?"""
    named = []
    for entry in (e for part in both for e in (part.get("drawing") or {}).get("threads") or []):
        try:
            named.append(float(entry["diameter"]))
        except (KeyError, TypeError, ValueError):  # the script can write anything there, and a drawing says what it cannot use
            pass
    # the diameter of the hole, or of what is in it: as close as a drawing wants it
    # the bore of a nut of bd_warehouse takes its own thread size and nothing thicker
    nuts = [f["d"] for part in both if (f := part.get("fastener") or {}).get("kind") == "nut"]
    if any(hole <= d + 0.05 < filling for d in nuts for hole, filling, *_ in threads):
        return False
    return all(any(abs(d - size) < 0.05 for d in named for size in (hole, filling))
               or any(own and part.get("process") == "bought" for own, part in zip(modeled, both))
               for hole, filling, *modeled in threads)


def near(build, x, y, a, b, moved, sliver):
    """Do two parts that do not overlap come within TOUCH of each other?"""
    if a.manifold is not None and b.manifold is not None:
        gap = 0 if sliver else a.manifold.min_gap(moved, TOUCH + a.dev + b.dev + 0.001)
        if gap <= TOUCH or gap > TOUCH + a.dev + b.dev:
            return gap <= TOUCH
        # Faceting may explain the gap. The exact distance takes seconds between parts with many faces
        # (20 s between a gear and its hub), so those count as touching rather than as loose by mistake.
        if a.faces * b.faces > 200:
            return True
    found = BRepExtrema_DistShapeShape(build.placed(x), build.placed(y))
    return found.IsDone() and found.Value() <= TOUCH + 1e-6


def look(build, x, y, rel, matrix):
    """{"touch": bool, "hit": [volume, depth, center in x's frame, threads] or None} for one pair; x sits at `matrix`.

    threads are those of `sleeve`, and None for what cannot be meant.
    """
    a, b = solid(build, x), solid(build, y)
    header = build.header(x)
    if build.part(x)["mesh"] == build.part(y)["mesh"] and np.allclose(rel, np.eye(4), atol=1e-4):
        side = min(q - p for p, q in zip(*header["bbox"]))
        return {"touch": True, "hit": [header["volume"], side, header["center"], None]
                if header["volume"] > 0 else None}
    thick, moved, sliver = None, None, False
    if a.manifold is not None and b.manifold is not None:
        moved = b.manifold.transform(rel[:3])
        common = a.manifold ^ moved
        sliver = not common.is_empty() and common.volume() > 0
        thick = thick_pieces(common, a, b) if sliver else []
        if not thick and not (sliver and crossed(a, b, rel, common)):
            return {"touch": near(build, x, y, a, b, moved, sliver), "hit": None}
    # a surface shares no volume, and this can take long
    pieces = exact_common(build.placed(x), build.placed(y)) if header["volume"] and build.header(y)["volume"] else []
    back = np.linalg.inv(matrix)
    if pieces:
        volume = sum(v for _, v, _ in pieces)
        center = sum(np.array(c) * v for _, v, c in pieces) / volume
        center = (back[:3, :3] @ center + back[:3, 3]).tolist()
        deep = sleeve(pieces, a, b, rel, back)
        if deep is not None:
            return {"touch": True, "hit": [volume, deep[0], center, deep[1]]}
        depth = smallest_side(max(pieces, key=lambda p: p[1])[0], build.part(x)["matrix"])
        return {"touch": True, "hit": [volume, depth, center, None]}
    if pieces is None and thick:  # the exact boolean failed: the mesh is all there is, and it must not be lost
        volume = sum(v for v, _, _ in thick)
        center = (sum(np.array(c) * v for v, c, _ in thick) / volume).tolist()
        return {"touch": True, "hit": [volume, max(t for _, _, t in thick), center, None]}
    return {"touch": near(build, x, y, a, b, moved, sliver), "hit": None, "unknown": pieces is None and thick is None}


def candidates(low, high):
    """Index arrays of the box pairs that meet: a sweep along X."""
    order = np.argsort(low[:, 0], kind="stable")
    low, high = low[order], high[order]
    counts = np.searchsorted(low[:, 0], high[:, 0], side="right") - np.arange(len(low)) - 1
    first = np.repeat(np.arange(len(low)), counts)
    second = first + 1 + np.arange(counts.sum()) - np.repeat(counts.cumsum() - counts, counts)
    meets = ((low[first, 1:] <= high[second, 1:]) & (low[second, 1:] <= high[first, 1:])).all(axis=1)
    return order[first[meets]], order[second[meets]]


def meet(low, high, matrices, first, second):
    """Which pairs of parts can touch, by their boxes as modeled: those that no plane square to a side, or to two edges, parts.

    A turned part fills little of its box along the world's axes, so this leaves far fewer pairs to look at.
    """
    size = np.linalg.norm(high - low, axis=1)
    margin = (TOUCH + 0.01 + 0.001 * (np.maximum(size, 10)[first] + np.maximum(size, 10)[second]))[:, None]  # both as coarsely meshed as can be
    turn, half = matrices[:, :3, :3], (high - low) / 2
    middle = np.einsum("nij,nj->ni", turn, (low + high) / 2) + matrices[:, :3, 3]
    between, a, b = middle[second] - middle[first], half[first] + margin, half[second]
    rel = np.einsum("nki,nkj->nij", turn[first], turn[second])
    wide, d = np.abs(rel) + 1e-9, np.einsum("nki,nk->ni", turn[first], between)
    found = (np.abs(d) <= a + np.einsum("nij,nj->ni", wide, b)).all(1)
    found &= (np.abs(np.einsum("nki,nk->ni", turn[second], between)) <= np.einsum("nij,ni->nj", wide, a) + b).all(1)
    for i, j in np.ndindex(3, 3):
        p, q, r, s = (i + 1) % 3, (i + 2) % 3, (j + 1) % 3, (j + 2) % 3
        reach = a[:, p] * wide[:, q, j] + a[:, q] * wide[:, p, j] + b[:, r] * wide[:, i, s] + b[:, s] * wide[:, i, r]
        found &= np.abs(d[:, q] * rel[:, p, j] - d[:, p] * rel[:, q, j]) <= reach
    return found


def pair_keys(names, matrices, first, second):
    """A key per pair that says which two meshes and where one is from the other; and the pairs, so ordered."""
    inverses = np.linalg.inv(matrices)

    def relative(i, j):
        rel = inverses[i] @ matrices[j]
        scaled = rel[:, :3] * np.array([1e6, 1e6, 1e6, 1e4])
        return rel, np.rint(scaled).astype(np.int64)

    swap = names[first] > names[second]
    first, second = np.where(swap, second, first), np.where(swap, first, second)
    rel, stamp = relative(first, second)
    other, other_stamp = relative(second, first)
    made = []
    for n, (i, j) in enumerate(zip(first.tolist(), second.tolist())):
        x, y, r, s = i, j, rel[n], stamp[n].tobytes()
        if names[i] == names[j] and (t := other_stamp[n].tobytes()) < s:
            x, y, r, s = j, i, other[n], t
        key = f"fit1:{names[x]}:{names[y]}:{hashlib.blake2b(s, digest_size=12).hexdigest()}"
        made.append((key, x, y, r))
    return made


def groups(count, links):
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in links:
        parent[root(i)] = root(j)
    found = {}
    for i in range(count):
        found.setdefault(root(i), []).append(i)
    return list(found.values())


def in_the_shank(build, screw, other, rel):
    """Does all that a screw and a part share lie within the screw's thread diameter? rel places the part on the screw."""
    a, b = solid(build, screw), solid(build, other)
    if a.manifold is None or b.manifold is None:
        return False  # it cannot be told, so the overlap stays
    points = np.asarray((a.manifold ^ b.manifold.transform(rel[:3])).to_mesh().vert_properties)[:, :3]
    return not len(points) or np.hypot(points[:, 0], points[:, 1]).max() <= build.part(screw)["fastener"]["d"] / 2 + 0.05


def fit(build, kept, seconds, told=()):
    """{"overlaps": [...], "loose": [[ref, ...], ...], "unclosed": {ref}, "left": n}, going on from what `kept` already holds.

    `loose` stays empty until `left` is 0. Each of its entries is a part, or a group of touching parts.
    `unclosed`: parts whose mesh is not closed, where the exact boolean failed too: nobody knows what they cut into.
    A pair in `told`, as (screw, part), is no overlap here when all of it is in the screw's shank: the screw check
    (cad_bolts) tells what is wrong there, such as a hole that the screw does not pass. A head in a wall still shows.
    """
    end = time.monotonic() + seconds
    refs = list(build.parts)
    if len(refs) < 2:
        return {"overlaps": [], "loose": [], "unclosed": set(), "left": 0}
    parts = [build.parts[r] for r in refs]
    matrices = np.array([np.reshape(p["matrix"] or np.eye(4).ravel(), (4, 4)).T for p in parts], float)
    boxes = np.array([p["bbox"] for p in parts], float)
    # a turned part's box comes from its mesh and can be 0.1% too small
    pad = TOUCH / 2 + 0.001 * np.ptp(boxes, axis=1).max(axis=1)[:, None]
    first, second = candidates(boxes[:, 0] - pad, boxes[:, 1] + pad)
    # what is bought in one piece holds together, however it is drawn
    units = {}
    unit = np.array([units.setdefault(p.get("unit") or -i, i) for i, p in enumerate(parts, 1)])
    # except what moves on a joint of its own in an assembly of open_builds
    joint = np.array([p.get("kit") and p.get("joint") or "" for p in parts])
    apart = (unit[first] != unit[second]) | (joint[first] != joint[second])
    drawn = np.array([units.setdefault(p.get("drawn") or -i, i) for i, p in enumerate(parts, 1)])  # never held against itself
    apart &= drawn[first] != drawn[second]
    first, second = first[apart], second[apart]
    own = np.array([build.header(r)["bbox"] for r in refs], float)
    near_ = meet(own[:, 0], own[:, 1], matrices, first, second)
    first, second = first[near_], second[near_]
    pairs = pair_keys(np.array([p["mesh"] for p in parts]), matrices, first, second)

    results, waiting = {}, {}
    for key, x, y, rel in pairs:
        if key not in results and key not in waiting:
            found = kept.get(key)
            if found is None:
                waiting[key] = x, y, rel
            else:
                results[key] = found
    done = 0
    for key, (x, y, rel) in waiting.items():
        if done and time.monotonic() >= end:
            break
        results[key] = kept[key] = look(build, refs[x], refs[y], rel, matrices[x])
        done += 1
    left = len(waiting) - done

    overlaps, unclosed, links = {}, set(), [(i, n - 1) for i, n in enumerate(unit.tolist())]
    quiet = {}  # of equal joints, by key
    for key, x, y, rel in pairs:
        found = results.get(key)
        if not found:
            continue
        if found["touch"]:
            links.append((x, y))
        if found.get("unknown"):
            unclosed |= {ref for ref in (refs[x], refs[y]) if solid(build, ref).manifold is None}
        if found["hit"]:
            if (refs[x], refs[y]) in told or (refs[y], refs[x]) in told:
                if key not in quiet:
                    screw, other, place = ((x, y, rel) if (refs[x], refs[y]) in told else (y, x, np.linalg.inv(rel)))
                    quiet[key] = in_the_shank(build, refs[screw], refs[other], place)
                if quiet[key]:
                    continue
            entry = overlaps.get(key)
            if entry is None:
                volume, depth, center, threads = found["hit"]
                kind = "fit" if threads is not None and threaded((parts[x], parts[y]), threads) else "overlap"
                if parts[x].get("wire") and parts[y].get("wire"):
                    # wires in a bundle are drawn round and press into each other; through each other is a clash
                    harness = {ref.rpartition("/")[0] for ref in (refs[x], refs[y])}
                    thin = min((2 * c[2] for ref in (refs[x], refs[y]) for c in solid(build, ref).cylinders),
                               default=math.inf)
                    if (len(harness) == 1 and "" not in harness) or depth < 0.3 * thin:
                        kind = "fit"
                entry = overlaps[key] = {
                    "a": refs[x], "b": refs[y], "pairs": [], "count": 0, "volume": volume, "depth": depth,
                    "center": (matrices[x][:3, :3] @ center + matrices[x][:3, 3]).tolist(), "kind": kind,
                    **({"hint": HINT} if threads and kind == "overlap" else {})}
            entry["count"] += 1
            if len(entry["pairs"]) < 50:
                entry["pairs"].append([refs[x], refs[y]])
    loose = []
    if not left:
        found = sorted(groups(len(refs), links), key=len, reverse=True)
        loose = [[refs[i] for i in group] for group in found[1:]]
    return {"overlaps": sorted(overlaps.values(), key=lambda o: (o["kind"] == "fit", -o["volume"])),
            "loose": loose, "unclosed": unclosed, "left": left}
