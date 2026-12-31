"""Can a shape be made the way it is meant to be made? Rules on the exact faces, in mm and degrees."""
import itertools
import math
from functools import cached_property

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepClass3d import BRepClass3d, BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape, BRepExtrema_SupportType
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.BRepTopAdaptor import BRepTopAdaptor_FClass2d
from OCP.GeomAbs import GeomAbs_SurfaceType as Surface
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.IntCurvesFace import IntCurvesFace_Intersector
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum as Kind, TopAbs_State
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax3, gp_Dir, gp_Lin, gp_Pnt, gp_Pnt2d, gp_Trsf

from cad_mesh import bounds, keys, properties, submap, xyz
from cad_processes import PROCESSES

FLAT = {"sheet": [1220, 610],  # a 4 x 2 ft stock sheet
        "min_web": 1.0,  # x thickness; the usual cutting service guideline
        "web_floor": 1.5}  # mm; thinner webs warp or break
LIMITS = {
    "laser": {**FLAT, "min_hole": 1.0,  # x thickness; the usual guideline for metal
              "max_thickness": 6.35, "second_operation": False},  # 1/4 in, a common service maximum
    "waterjet": {**FLAT, "min_hole": 1.5,  # mm; the jet is about 1 mm and has to pierce
                 "max_thickness": 50.8, "second_operation": False},  # 2 in in aluminum
    "router": {**FLAT, "tool": 4,  # mm; a 4 mm single flute end mill, common for aluminum
               "max_thickness": 12.7, "second_operation": True},  # 1/2 in plate
    "bend": {"sheet": [1220, 610], "min_radius": 1.0,  # x thickness; for 5052 and mild steel, see also BRITTLE
             "radii": 1,  # one punch for the whole part
             "max_thickness": 6.35,  # 1/4 in, a common service maximum
             "min_flange": 4.0,  # x thickness, plus the radius; what a press brake die can hold
             "channel": 2.0,  # base to flange of a U; a narrower base runs into the punch
             "min_hole": 1.0,  # x thickness
             "min_web": 1.0, "web_floor": 1.5,  # as for flat parts
             "hole_to_bend": 2.0,  # x thickness, plus the radius; closer holes stretch
             "relief_width": 1.0},  # mm; narrowest notch a cutter leaves cleanly
    "tube": {"min_wall": 1.0,  # mm; 0.040 in, the thinnest common tube
             "tool": 4, "max_length": 1200},  # mm; a small router bed
    "mill": {"max_setups": 4,  # beyond this the shop price climbs fast
             "tool": 3,  # mm end mill
             "max_depth": 5,  # x tool diameter; longer tools chatter
             "min_wall": 0.8,  # mm in metal, the usual service minimum
             "max_drill": 10,  # x diameter; past this needs a deep hole drill
             "max_broach": 3,  # x across flats; a longer square or hexagon hole needs wire cutting
             "max_broach_width": 25.4},  # mm across flats; a wider one takes a press that few shops have
    "turn": {"max_slender": 8,  # length to diameter without a steady rest
             "min_wall": 0.8, "max_drill": 10},  # as for milling
    "print": {"overhang": 45, "bridge": 8,  # degrees from vertical and mm; common FDM guidance
              "min_wall": 0.8, "min_hole": 2,  # two 0.4 mm lines; smaller holes close up
              "bed": [256, 256, 256]},  # a common desktop printer
    "bought": {},
}
# Least bend radius of alloys that crack sooner, x thickness: (thickness up to, radius).
# MetalForming, June 2014, table 3. It ends at 1/8 in: thicker sheet needs at least as much, and more by most tables.
BRITTLE = {"6061_t6": ((0.9, 1.0), (1.7, 1.5), (math.inf, 2.5))}
LIMITS["mill5"] = {k: v for k, v in LIMITS["mill"].items() if k != "max_setups"}
LIMITS["millturn"] = {**LIMITS["mill5"], **LIMITS["turn"]}

ORDER = ("reach", "cavity", "not-flat", "section", "needs-milling", "sharp-fold", "thickness", "ends", "second-operation",
         "relief", "bend-radius", "one-radius", "flange", "hole-near-bend", "cut-angle", "overhang", "bed-size",
         "sheet-size", "length", "thin-wall", "narrow-slot", "wall", "web", "hole-size", "hole-near-end", "inside-corner",
         "deep-pocket", "deep-hole", "setups", "slender")


def fmt(x):
    return f"{round(float(x), 2):g}"


def cross(a, b):
    """np.cross for two vectors, many times faster."""
    (x, y, z), (u, v, w) = a.tolist(), b.tolist()
    return np.array([y * w - z * v, z * u - x * w, x * v - y * u])


def unit(v):
    return v / (np.linalg.norm(v) or 1)


def perpendicular(v):
    return unit(cross(v, np.array([1, 0, 0] if abs(v[0]) < 0.9 else [0, 1, 0])))


def gap(a, b):
    found = BRepExtrema_DistShapeShape(a, b)
    if not found.IsDone():
        raise ValueError("a distance could not be computed")
    return found


def apart(a, b):
    """Distance between two boxes of `bounds`, never more than between their shapes."""
    return math.dist((0, 0, 0), [max(0, a[0][k] - b[1][k], b[0][k] - a[1][k]) for k in range(3)])


def around(points, axis, origin):
    """Distance of each point from a line, and whether the points go all around it."""
    q = points - origin
    q = q - np.outer(q @ axis, axis)
    u = perpendicular(axis)
    turns = np.arctan2(q @ cross(axis, u), q @ u)
    turns = np.sort(turns)
    return np.linalg.norm(q, axis=1), np.diff(turns, append=turns[0] + 2 * math.pi).max() < math.pi / 3


def coaxial(a, b):
    return abs(np.dot(a.axis, b.axis)) > 0.99999 and np.linalg.norm(cross(b.origin - a.origin, a.axis)) < 1e-4


def places(faces, links=()):
    """How many separate places a set of faces is: joined by the given pairs."""
    root = {f: f for f in faces}

    def find(f):
        while root[f] != f:
            f = root[f]
        return f

    for a, b in links:
        if a in root and b in root:
            root[find(a)] = find(b)
    return len({find(f) for f in root})


def finding(rule, text, faces, count=1):
    if count > 1:
        text = f"{text} Found in {count} places."
    return {"rule": rule, "text": text, "faces": sorted(set(faces))}


class Face:
    def __init__(self, number, shape):
        self.n, self.shape = number, shape
        self.surface = BRepAdaptor_Surface(shape)
        self.kind = self.surface.GetType()
        self.sign = -1 if shape.Orientation() == TopAbs_Orientation.TopAbs_REVERSED else 1
        self.plane = self.kind == Surface.GeomAbs_Plane
        self.cylinder = self.kind == Surface.GeomAbs_Cylinder
        self.axis = self.origin = self.radius = None
        getter = {Surface.GeomAbs_Cylinder: "Cylinder", Surface.GeomAbs_Cone: "Cone",
                  Surface.GeomAbs_Torus: "Torus"}.get(self.kind)
        if getter:
            solid = getattr(self.surface, getter)()
            self.axis, self.origin = np.array(xyz(solid.Axis().Direction())), np.array(xyz(solid.Axis().Location()))
            if self.cylinder:
                self.radius = solid.Radius()
        elif self.kind == Surface.GeomAbs_SurfaceOfRevolution:
            axis = self.surface.AxeOfRevolution()
            self.axis, self.origin = np.array(xyz(axis.Direction())), np.array(xyz(axis.Location()))
        elif self.kind == Surface.GeomAbs_Sphere:
            self.origin = np.array(xyz(self.surface.Sphere().Location()))
        self.uv = BRepTools.UVBounds_s(shape)

    @cached_property
    def domain(self):
        return BRepTopAdaptor_FClass2d(self.shape, 1e-7)

    @cached_property
    def placed(self):
        """Origin and three directions of a plane or a cylinder."""
        at = (self.surface.Plane() if self.plane else self.surface.Cylinder()).Position()
        return (np.array(xyz(at.Location())), *(np.array(xyz(d))
                                                for d in (at.XDirection(), at.YDirection(), at.Direction())))

    @cached_property
    def hits(self):
        return IntCurvesFace_Intersector(self.shape, 1e-7)

    def crossings(self, p, d, most):
        """(distance, u, v) where a ray meets the face. Planes and cylinders by formula: many times faster."""
        if not (self.plane or self.cylinder):
            self.hits.Perform(gp_Lin(gp_Pnt(*p), gp_Dir(*d)), 0, most)
            return [(self.hits.WParameter(k), self.hits.UParameter(k), self.hits.VParameter(k))
                    for k in range(1, self.hits.NbPnt() + 1)]
        origin, x, y, z = self.placed
        q = p - origin
        if self.plane:
            steep = float(d @ z)
            roots = [-float(q @ z) / steep] if abs(steep) > 1e-9 else []
        else:
            q2, d2 = q - z * (q @ z), d - z * (d @ z)
            a, b, c = float(d2 @ d2), float(q2 @ d2), float(q2 @ q2) - self.radius ** 2
            root = b * b - a * c
            roots = [(-b - math.sqrt(root)) / a, (-b + math.sqrt(root)) / a] if a > 1e-12 and root > 0 else []
        found = []
        for w in roots:
            if 0 <= w <= most:
                at = q + d * w
                if self.plane:
                    u, v = float(at @ x), float(at @ y)
                else:
                    u = self.uv[0] + (math.atan2(at @ y, at @ x) - self.uv[0] + 1e-9) % (2 * math.pi) - 1e-9
                    v = float(at @ z)
                if self.domain.Perform(gp_Pnt2d(u, v)) != TopAbs_State.TopAbs_OUT:
                    found.append((w, u, v))
        return found

    def normal(self, u, v):
        props = BRepLProp_SLProps(self.surface, u, v, 1, 1e-6)
        return self.sign * np.array(xyz(props.Normal())) if props.IsNormalDefined() else None

    @cached_property
    def samples(self):
        """(point, outward normal) at a few places inside the face."""
        return self.grid(*(3, 3) if self.plane else (5, 2))

    def grid(self, nu, nv):
        u0, u1, v0, v1 = self.uv

        def at(places):
            found = []
            for u, v in places:
                if self.domain.Perform(gp_Pnt2d(u, v)) == TopAbs_State.TopAbs_IN and (n := self.normal(u, v)) is not None:
                    found.append((np.array(xyz(self.surface.Value(u, v))), n))
            return found

        return at((u0 + (u1 - u0) * (i + 0.5) / nu, v0 + (v1 - v0) * (j + 0.5) / nv)
                  for i in range(nu) for j in range(nv)) or at(self.beside_edges())[:9]

    def beside_edges(self):
        """Places just off each edge, for a face too thin for the grid to hit."""
        u0, u1, v0, v1 = self.uv
        for edge in keys(submap(self.shape, Kind.TopAbs_EDGE)):
            curve = BRepAdaptor_Curve2d(TopoDS.Edge(edge), self.shape)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            p, q = curve.Value((t0 + t1) / 2), curve.Value(t0 + (t1 - t0) * 0.51)
            du, dv = q.X() - p.X(), q.Y() - p.Y()
            step = min(u1 - u0, v1 - v0) * 1e-3 / (math.hypot(du, dv) or 1)
            for side in (step, -step):
                yield p.X() - dv * side, p.Y() + du * side

    @cached_property
    def area_perimeter(self):
        return (properties(self.shape, BRepGProp.SurfaceProperties_s)[0],
                properties(self.shape, BRepGProp.LinearProperties_s)[0])

    @property
    def width(self):
        """About the narrow dimension of a face."""
        area, perimeter = self.area_perimeter
        return 2 * area / perimeter if perimeter else 0

    @cached_property
    def box(self):
        return bounds(self.shape)

    @cached_property
    def points(self):
        """Points along the face's edges."""
        found = []
        for edge in keys(submap(self.shape, Kind.TopAbs_EDGE)):
            curve = BRepAdaptor_Curve2d(TopoDS.Edge(edge), self.shape)
            for t in np.linspace(curve.FirstParameter(), curve.LastParameter(), 9):
                p = curve.Value(t)
                found.append(xyz(self.surface.Value(p.X(), p.Y())))
        return np.array(found)

    @cached_property
    def concave(self):
        """A cylinder with the material outside it."""
        if not self.cylinder or not self.samples:
            return False
        p, n = self.samples[0]
        return float(np.dot(self.origin - p, n)) > 0

    @property
    def turn(self):
        return self.uv[1] - self.uv[0]


class Edge:
    """An edge between two faces, looked at in its middle."""

    def __init__(self, shape, sides):
        self.shape, ((self.a, first), (self.b, second)) = shape, sides
        self.n, self.inward = [], []
        for face, oriented in ((self.a, first), (self.b, second)):
            curve = BRepAdaptor_Curve2d(oriented, face.shape)
            t0, t1 = curve.FirstParameter(), curve.LastParameter()
            uv, ahead = curve.Value((t0 + t1) / 2), curve.Value((t0 + t1) / 2 + (t1 - t0) * 1e-4)
            here = np.array(xyz(face.surface.Value(uv.X(), uv.Y())))
            tangent = unit(np.array(xyz(face.surface.Value(ahead.X(), ahead.Y()))) - here)
            if oriented.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                tangent = -tangent
            normal = face.normal(uv.X(), uv.Y())
            if normal is None:
                raise ValueError("an edge without a normal")
            self.mid, self.tangent = here, tangent
            self.n.append(normal)
            self.inward.append(cross(normal, tangent))  # the face lies to this side
        self.smooth = float(np.dot(*self.n)) > math.cos(math.radians(1))
        self.concave = not self.smooth and float(np.dot(self.n[1], self.inward[0])) > 0


class Part:
    def __init__(self, shape):
        self.shape, self.blockers = shape, {}
        found = submap(shape, Kind.TopAbs_FACE)
        self.faces = [Face(i, TopoDS.Face(f)) for i, f in enumerate(keys(found), 1)]
        self.solid = BRepClass3d_SolidClassifier(shape)

    @cached_property
    def edges(self):
        return self.edges_among(self.faces)

    @cached_property
    def touching(self):
        """The pairs that share an edge: no wall lies between them."""
        return {frozenset((e.a.n, e.b.n)) for e in self.edges}

    @property
    def links(self):
        """The pairs of face numbers that share an edge."""
        return [(e.a.n, e.b.n) for e in self.edges]

    def edges_among(self, faces):
        """Edges that two of these faces share."""
        sides = {}
        index = submap(self.shape, Kind.TopAbs_EDGE)
        for face in faces:
            for e in keys(submap(face.shape, Kind.TopAbs_EDGE)):
                sides.setdefault(index.FindIndex(e), []).append((face, TopoDS.Edge(e)))
        found = []
        for two in sides.values():
            if len(two) == 2:  # one is a seam or a free edge
                try:
                    found.append(Edge(two[0][1], two))
                except ValueError:
                    pass  # degenerated
        return found

    @cached_property
    def boxes(self):
        found = []
        for f in self.faces:
            box = Bnd_Box()
            BRepBndLib.Add_s(f.shape, box, False)
            box.Enlarge(1e-6)
            found.append((xyz(box.CornerMin()), xyz(box.CornerMax())))
        return np.array(found)

    @cached_property
    def span(self):
        """Longer than any ray inside the shape's box."""
        return 2 * float(np.linalg.norm(self.boxes[:, 1].max(0) - self.boxes[:, 0].min(0))) + 1

    def near(self, p, d, most):
        """The faces whose boxes a ray passes, and how far along it enters each."""
        low, high = self.boxes[:, 0], self.boxes[:, 1]
        q = p + d * min(most, self.span)
        near = np.nonzero(((low <= np.maximum(p, q)) & (high >= np.minimum(p, q))).all(1))[0]
        ends = (self.boxes[near] - p) / np.where(np.abs(d) < 1e-12, 1e-12, d)[None, None]
        enter, leave = ends.min(1).max(1), ends.max(1).min(1)
        hit = (enter <= leave) & (leave >= 0) & (enter <= most)
        return near[hit], enter[hit]

    def ray(self, p, d, most=1e9):
        """(distance, face, its normal there) of the first hit from p toward d, or None."""
        start = 1e-5
        p = p + d * start
        near, enter = self.near(p, d, most)
        best = None
        for at in np.argsort(enter):
            if best and enter[at] > best[0]:
                break
            face = self.faces[near[at]]
            for w, u, v in face.crossings(p, d, most):
                if not best or w < best[0]:
                    best = w, face, u, v
        if not best:
            return None
        w, face, u, v = best
        return w + start, face, face.normal(u, v)

    def blocked(self, p, d):
        """Does a ray from p toward d hit anything? Much cheaper than finding the first hit."""
        p = p + d * 1e-5
        last = self.blockers.get(way := d.tobytes())  # what stops one ray often stops the next one that way
        if last is not None and last.crossings(p, d, 1e9):
            return True
        for i in self.near(p, d, 1e9)[0]:
            if self.faces[i] is not last and self.faces[i].crossings(p, d, 1e9):
                self.blockers[way] = self.faces[i]
                return True
        return False

    def across(self, face, side, below=math.inf, step=None):
        """The least distance from a face to one that runs opposite: side -1 through material, 1 through air."""
        best = None
        for p, n in face.samples[::step]:
            hit = self.ray(p, n * side, min(below, 1e9))
            if hit and hit[2] is not None and float(np.dot(hit[2], n)) < -0.9 and hit[0] < below:
                best, below = (hit[0], hit[1]), hit[0]
        return best

    def thin(self, limit):
        plain = [f for f in self.faces if f.plane or f.cylinder]
        found = {f: hit for f in plain if (hit := self.across(f, -1, limit - 1e-4))}
        # beside a round hole the sample points can miss the thinnest place: take the exact distance there
        for f, g in self.near_pairs([f for f in plain if f.concave], plain, limit):
            if frozenset((f.n, g.n)) not in self.touching and (d := self.between(f, g, limit - 1e-4)) and (f not in found or d < found[f][0]):
                found[f] = d, g
        if not found:
            return []
        faces = [f.n for f in found] + [hit[1].n for hit in found.values()]
        links = [(f.n, hit[1].n) for f, hit in found.items()]
        least = min(hit[0] for hit in found.values())
        return [finding("thin-wall", f"A wall is {fmt(least)} mm thick. Make it at least {fmt(limit)} mm.",
                        faces, places(faces, links))]

    def near_pairs(self, first, second, limit):
        """Pairs of different faces from the two lists whose boxes are closer than limit."""
        if not first or not second:
            return []
        a, b = (self.boxes[[f.n - 1 for f in faces]] for faces in (first, second))
        apart_ = np.maximum(0, np.maximum(a[:, None, 0] - b[None, :, 1], b[None, :, 0] - a[:, None, 1]))
        return [(first[i], second[j]) for i, j in zip(*np.nonzero(np.linalg.norm(apart_, axis=2) < limit))
                if first[i] is not second[j]]

    def between(self, f, g, limit):
        """Material between two faces where the shortest way across is square to both and under limit, else None."""
        if apart(f.box, g.box) >= limit:
            return None
        if f.cylinder:
            along = [face.points @ f.axis for face in (f, g)]
            if min(a.max() for a in along) - max(a.min() for a in along) < 1e-3:
                return None  # one ends where the other begins, such as a pocket beside the foot of a boss
        found = gap(f.shape, g.shape)
        d = found.Value()
        if not 1e-4 < d < limit:
            return None
        p, q = np.array(xyz(found.PointOnShape1(1))), np.array(xyz(found.PointOnShape2(1)))
        for face, at in ((f, p), (g, q)):
            if face.plane:
                normal = face.samples[0][1]
            else:
                out = at - face.origin
                normal = unit(out - face.axis * np.dot(out, face.axis))
            if abs(np.dot(normal, (q - p) / d)) < 0.99:
                return None
        # the closest points often lie on a rim: step a little into the face before asking
        return d if self.inside((p + q) / 2 + (f.samples[len(f.samples) // 2][0] - p) * 1e-4) else None

    def clear(self, p, n, d):
        """Can a tool come to the point p, with normal n, from the direction d?"""
        return np.dot(n, d) >= -1e-3 and not self.blocked(p + n * 1e-3, d)

    @cached_property
    def threads(self):
        """The faces of modeled threads: freeform faces that wind around a cylinder, close to it.

        shortcut: the helix itself is not tested, so another freeform skin close to a cylinder also passes.
        """
        free = [f for f in self.faces if f.kind == Surface.GeomAbs_BSplineSurface]
        found = set()
        for c in self.faces if free else []:
            if not c.cylinder or c in found:
                continue

            def close(f):
                rho, full = around(f.points, c.axis, c.origin)
                return np.all(np.abs(rho - c.radius) < 0.3 * c.radius), full

            group = {f: full for f in free for near, full in (close(f),) if near}
            if any(group.values()):
                found.update(group)
                found.update(f for f in self.faces
                             if (f.cylinder and abs(f.radius - c.radius) < 1e-3 and coaxial(c, f))
                             or (f.plane and np.ptp(f.points, axis=0).max() < 0.3 * c.radius and close(f)[0]))
        return found

    @cached_property
    def grooves(self):
        """Floors and sides of shallow ring grooves inside a bore that a tool can enter."""
        found = set()
        for f in self.faces:
            if not f.concave:
                continue

            def beside(face):
                return [e.b if e.a is face else e.a for e in self.edges if face in (e.a, e.b)]

            sides = {s for s in beside(f) if s.plane and s.samples and abs(np.dot(s.samples[0][1], f.axis)) > 0.999}
            width = np.ptp(f.points @ f.axis)
            bores = [[c for c in beside(s) if c is not f and c.concave and coaxial(f, c)
                      and 0 < f.radius - c.radius <= min(width, c.radius / 2) + 1e-6] for s in sides]  # the tool has to pass the bore
            if len(sides) == 2 and all(bores) and all(
                    any(self.clear(p, n, d * f.axis) for p, n in group[0].samples for d in (1, -1)) for group in bores):
                found |= {f, *sides}
        return found

    def broached(self, limit, widest):
        """The faces of square and hexagon holes that go through, up to `widest` across flats and `limit` times that long."""
        beside = {}
        for e in self.edges:
            if e.concave and e.a.plane and e.b.plane and e.a.samples and e.b.samples:
                beside.setdefault(e.a, set()).add(e.b)
                beside.setdefault(e.b, set()).add(e.a)
        found, seen = set(), set()
        for first in beside:
            ring, new = {first}, [first]
            while new:
                new = [g for f in new for g in beside[f] if g not in ring and not ring.add(g)]
            if first in seen or len(ring) not in (4, 6) or any(len(beside[f]) != 2 for f in ring):
                continue
            seen |= ring
            axis = unit(cross(first.samples[0][1], next(iter(beside[first])).samples[0][1]))
            center = np.mean([f.points.mean(axis=0) for f in ring], axis=0)
            away = [np.dot(center - f.samples[0][0], f.samples[0][1]) for f in ring]
            if (0 < min(away) <= widest / 2 + 1e-6 and np.ptp(away) < 1e-3 and all(abs(np.dot(f.samples[0][1], axis)) < 1e-6 for f in ring)
                    and max(np.ptp(f.points @ axis) for f in ring) <= 2 * away[0] * limit + 0.01
                    and all(self.clear(p, n, s * axis) for f in ring for p, n in f.samples[:1] for s in (1, -1))):
                found |= ring
        return found

    def inside(self, p):
        self.solid.Perform(gp_Pnt(*p), 1e-7)
        return self.solid.State() == TopAbs_State.TopAbs_IN

    def holes(self):
        """Full round holes: (faces, diameter, depth)."""
        groups = []
        feet = []  # where each group's axis passes closest to the origin
        for f in self.faces:
            if not f.concave:
                continue
            foot = (f.origin - f.axis * np.dot(f.origin, f.axis)).tolist()
            for g, other in zip(groups, feet):
                h = g[0]
                if abs(h.radius - f.radius) < 1e-4 and math.dist(foot, other) < 1e-4 \
                        and abs(np.dot(h.axis, f.axis)) > 0.99999:
                    g.append(f)
                    break
            else:
                groups.append([f])
                feet.append(foot)
        for group in groups:
            # one drill goes through several walls: each stretch of faces that touch is a hole of its own
            runs = []  # [start, end, faces]
            for low, high, f in sorted(((*np.sort(f.points @ group[0].axis)[[0, -1]], f) for f in group),
                                       key=lambda x: x[0]):
                if runs and low <= runs[-1][1] + 1e-3:
                    runs[-1][1] = max(runs[-1][1], high)
                    runs[-1][2].append(f)
                else:
                    runs.append([low, high, [f]])
            for low, high, g in runs:
                turned = sum(f.turn * (f.uv[3] - f.uv[2]) for f in g) / max(high - low, 1e-9)
                if turned > 2 * math.pi - 0.05:
                    yield g, 2 * g[0].radius, high - low

    @cached_property
    def drilled(self):
        """The faces of the full round holes."""
        return {f for hole, _, _ in self.holes() for f in hole}

    @cached_property
    def frame(self):
        """The part's own three directions, from its planes and axes, so that turning it changes nothing."""
        found = []  # [direction, weight]
        for f in self.faces:
            d = f.samples[0][1] if f.plane and f.samples else f.axis
            if d is None:
                continue
            for entry in found:
                if abs(np.dot(entry[0], d)) > 0.9999:
                    entry[1] += f.area_perimeter[0]
                    break
            else:
                found.append([d, f.area_perimeter[0]])
        found.sort(key=lambda e: -e[1])
        first = found[0][0] if found else np.array([0.0, 0.0, 1.0])
        second = next((unit(d - first * np.dot(d, first)) for d, _ in found if abs(np.dot(d, first)) < 0.01),
                      perpendicular(first))
        return [first, second, cross(first, second)]

    def sizes(self, frame):
        """Extents of the whole shape along three square directions."""
        turn = gp_Trsf()
        turn.SetTransformation(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(*frame[2]), gp_Dir(*frame[0])))
        low, high = bounds(self.shape.Moved(TopLoc_Location(turn)))
        return [h - l for l, h in zip(low, high)]


def fits(points, normal, sheet):
    """(length, width) of the smallest way to lay flat points on the sheet, and whether it fits."""
    u = perpendicular(normal)
    flat = np.stack([points @ u, points @ cross(normal, u)])
    angles = np.radians(np.arange(0, 180, 0.5))
    turns = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    across = np.stack([-np.sin(angles), np.cos(angles)], axis=1)
    a, b = np.ptp(turns @ flat, axis=1), np.ptp(across @ flat, axis=1)
    long, short = max(sheet), min(sheet)
    over = np.maximum(a - long, b - short)
    best = int(np.argmin(a * b))  # the size to report: the tightest rectangle
    return sorted((a[best], b[best]), reverse=True), over.min() <= 0.01


def too_big(size, sheet, faces, what="The part"):
    return finding("sheet-size", f"{what} is about {fmt(size[0])} x {fmt(size[1])} mm and does not fit the "
                   f"{fmt(sheet[0])} x {fmt(sheet[1])} mm sheet. Split it or use a larger sheet.", faces)


def corners(part, edges, radius_faces, tool):
    """Sharp inside corners and inside radii that a round tool cannot cut."""
    sharp = [(e.a.n, e.b.n) for e in edges]
    small = [f for f in radius_faces if f.concave and f.radius < tool / 2 - 1e-4]
    if not sharp and not small:
        return []
    faces = [n for pair in sharp for n in pair] + [f.n for f in small]
    what = []
    if sharp:
        what.append("Inside corner is sharp.")
    if small:
        what.append(f"Inside radius is {fmt(min(f.radius for f in small))} mm.")
    return [finding("inside-corner", f"{' '.join(what)} A {fmt(tool)} mm tool leaves a radius of {fmt(tool / 2)} mm "
                    "or more. Round these corners to that radius or larger.", faces, len(sharp) + len(small))]


# Flat parts: laser, waterjet, router

def flat(part, process, lim):
    planes = [(f, f.samples[0][1], f.samples[0][0]) for f in part.faces if f.plane and f.samples]
    best, tried = None, []
    for f, n, _ in planes:
        if any(abs(np.dot(n, d)) > 0.9999 for d in tried):
            continue
        tried.append(n)
        along = [(float(np.dot(p, n)), g, float(np.dot(m, n))) for g, m, p in planes if abs(np.dot(m, n)) > 0.9999]
        high, low = max(a[0] for a in along), min(a[0] for a in along)
        top = [g for at, g, s in along if s > 0 and at > high - 1e-4]
        bottom = [g for at, g, s in along if s < 0 and at < low + 1e-4]
        if top and bottom:
            areas = [sum(g.area_perimeter[0] for g in side) for side in (top, bottom)]
            if not best or min(areas) > best[0]:
                best = min(areas), n, high - low, top, bottom, areas
    if not best:
        return [lambda: [finding("not-flat", "Not a flat profile. There are no two parallel flat sides to cut it "
                                 "from. Model it as a plate of one thickness.", [f.n for f in part.faces])]]
    _, normal, t, top, bottom, areas = best
    profile = top if areas[0] >= areas[1] else bottom
    sides = {f.n for f in top + bottom}
    walls, second, odd = [], [], []
    for f in part.faces:
        if f.n in sides:
            continue
        lean = [abs(float(np.dot(n, normal))) for _, n in f.samples]
        if all(v < 1e-3 for v in lean):
            walls.append(f)
        elif (f.plane and all(v > 0.999 for v in lean)) or (f.axis is not None and not f.cylinder
                                                             and abs(np.dot(f.axis, normal)) > 0.999):
            second.append(f)
        else:
            odd.append(f)

    def shapes():
        found = []
        if odd:
            faces = [f.n for f in odd]
            found.append(finding("not-flat", "Not a flat profile. A surface does not stand square to the plate. Make "
                                 "every cut face square to it, or choose a machined process.", faces,
                                 places(faces, part.links)))
        if second and not lim["second_operation"]:
            faces = [f.n for f in second]
            found.append(finding("second-operation", "A counterbore, countersink or partial depth pocket needs a second "
                                 "operation. Make it a through hole or plan to machine it.", faces,
                                 places(faces, part.links)))
        if t > lim["max_thickness"] + 1e-4:
            found.append(finding("thickness", f"The plate is {fmt(t)} mm thick and the limit is "
                                 f"{fmt(lim['max_thickness'])} mm. Use thinner stock or another process.",
                                 sorted(sides)))
        return found

    def holes():
        least = {"laser": lambda: lim["min_hole"] * t, "waterjet": lambda: lim["min_hole"],
                 "router": lambda: lim["tool"]}[process]()
        # a round hole that is too small to cut can be drilled where there is a second operation
        cut = [f for f in walls if not (lim["second_operation"] and f in part.drilled)]
        found = {f: hit for f in cut if (hit := part.across(f, 1, least - 1e-4, 2 if f.cylinder else 4))}
        if not found:
            return []
        faces = [f.n for f in found] + [hit[1].n for hit in found.values()]
        width = min(hit[0] for hit in found.values())
        links = [(f.n, hit[1].n) for f, hit in found.items()]
        links += [(e.a.n, e.b.n) for e in part.edges_among(walls)]
        return [finding("hole-size", f"A hole or slot is {fmt(width)} mm wide. The smallest this process cuts here is "
                        f"{fmt(least)} mm. Make it wider.", faces, places(faces, links))]

    def radii():
        if process != "router":
            return []
        sharp = [e for e in part.edges_among(walls) if e.concave and abs(np.dot(e.tangent, normal)) > 0.999]
        return corners(part, sharp, [f for f in walls if f not in part.drilled], lim["tool"])

    def webs():
        least = max(lim["min_web"] * t, lim["web_floor"])
        wires = []
        for face in profile:
            for w in keys(submap(face.shape, Kind.TopAbs_WIRE)):
                wires.append((face, w, bounds(w)))
        narrow = []
        for (f, a, p), (g, b, q) in itertools.combinations(wires, 2):
            if apart(p, q) < least:
                found = gap(a, b)
                if 1e-6 < found.Value() < least - 1e-4:
                    faces = []
                    for face, support, kind in ((f, found.SupportOnShape1(1), found.SupportTypeShape1(1)),
                                                (g, found.SupportOnShape2(1), found.SupportTypeShape2(1))):
                        vertex = kind == BRepExtrema_SupportType.BRepExtrema_IsVertex
                        for e in part.edges:
                            ends = submap(e.shape, Kind.TopAbs_VERTEX if vertex else Kind.TopAbs_EDGE)
                            if face in (e.a, e.b) and ends.Contains(support):
                                faces.append((e.b if e.a is face else e.a).n)
                    narrow.append((found.Value(), faces))
        # fingers and necks lie between two walls of one outline
        seen = [set(faces) for _, faces in narrow]
        cut = [f for f in walls if f.plane or f.cylinder]
        own = {(f, g): d for f, g in part.near_pairs(cut, cut, least) if f.n < g.n
               and frozenset((f.n, g.n)) not in part.touching and not any({f.n, g.n} <= s for s in seen) and (d := part.between(f, g, least - 1e-4))}
        if not narrow and not own:
            return []
        extra = [n for f, g in own for n in (f.n, g.n)]
        least_found = min([v for v, _ in narrow] + list(own.values()))
        return [finding("web", f"Only {fmt(least_found)} mm of material is left between two cuts or "
                        f"a cut and the edge. Leave at least {fmt(least)} mm.",
                        [n for _, faces in narrow for n in faces] + extra,
                        len(narrow) + places(extra, [(f.n, g.n) for f, g in own]))]

    def size():
        size, ok = fits(np.concatenate([f.points for f in profile]), normal, lim["sheet"])
        return [] if ok else [too_big(size, lim["sheet"], sorted(sides))]

    return [shapes, holes, radii, webs, size]


# Bent sheet metal

def bend(part, lim):
    plain = [f for f in part.faces if f.plane or f.cylinder]
    through = {f: hit for f in plain if (hit := part.across(f, -1))}
    weight = {}
    for f, (d, _) in through.items():
        if f.plane:
            weight[round(d, 2)] = weight.get(round(d, 2), 0) + f.area_perimeter[0]
    if not weight:
        raise ValueError("no two opposite sides to take a thickness from")
    common = max(weight, key=weight.get)
    t = min((d for f, (d, _) in through.items() if round(d, 2) == common), key=lambda d: abs(d - common))
    if not isinstance(lim["min_radius"], (int, float)):
        lim = {**lim, "min_radius": next(radius for most, radius in lim["min_radius"] if t <= most)}
    broad = [f for f in plain if f.width > 1.05 * t]
    skin = {f.n for f in broad if f in through and abs(through[f][0] - t) < 0.02}
    bends = []  # (inner cylinder, outer cylinder, [(edge, flat face, side of the edge)])
    for inner, outer in itertools.permutations([f for f in part.faces if f.cylinder], 2):
        if (inner.concave and not outer.concave and abs(outer.radius - inner.radius - t) < 0.05
                and inner.turn < 2 * math.pi - 0.05 and abs(np.dot(inner.axis, outer.axis)) > 0.9999
                and np.linalg.norm(cross(outer.origin - inner.origin, inner.axis)) < 0.01):
            tangent = [(e, other, i) for e in part.edges if e.smooth and inner in (e.a, e.b)
                       for i, other in enumerate((e.a, e.b)) if other is not inner and other.plane and other in through and abs(through[other][0] - t) < 0.02]
            if tangent:
                bends.append((inner, outer, tangent))

    def thickness():
        if t > lim["max_thickness"] + 1e-4:
            return [finding("thickness", f"The sheet is {fmt(t)} mm thick and the limit is "
                            f"{fmt(lim['max_thickness'])} mm. Use thinner stock or another process.", sorted(skin))]
        # a cut edge is narrower than what lies behind it, a side of the sheet is not
        bad = sorted((f for f in broad if f in through and f.n not in skin and through[f][0] < f.width),
                     key=lambda f: -f.area_perimeter[0])
        if not bad:
            return []
        return [finding("thickness", f"The thickness is not the same everywhere: {fmt(t)} mm in most places and "
                        f"{fmt(through[bad[0]][0])} mm in another. Bent sheet has one thickness.",
                        [f.n for f in bad])]

    def folds():
        sharp = [e for e in part.edges if not e.smooth and e.a.plane and e.b.plane
                 and e.a.n in skin and e.b.n in skin]
        if not sharp:
            return []
        count = sum(not e.concave for e in sharp) or len(sharp)
        return [finding("sharp-fold", f"A fold has no bend radius. A brake cannot make a sharp corner. Add an inside "
                        f"radius of {fmt(lim['min_radius'] * t)} mm or more.",
                        [f.n for e in sharp for f in (e.a, e.b)], count)]

    def radius():
        least = lim["min_radius"] * t
        bad = [(i, o) for i, o, _ in bends if i.radius < least - 0.01]
        if not bad:
            return []
        return [finding("bend-radius", f"A bend has an inside radius of {fmt(min(i.radius for i, _ in bad))} mm and "
                        f"the sheet may crack. Use {fmt(least)} mm or more.",
                        [f.n for pair in bad for f in pair], len(bad))]

    def one_radius():
        radii = sorted({round(i.radius, 2) for i, _, _ in bends})
        if len(radii) <= lim["radii"]:
            return []
        return [finding("one-radius", f"The bends use {len(radii)} inside radii ({', '.join(map(fmt, radii))} mm) and "
                        f"the limit is {fmt(lim['radii'])}. Use one radius so that one tool makes them all.",
                        [f.n for i, o, _ in bends for f in (i, o)])]

    def leg(inner, edge, face, i):
        """Length of the flat beside a bend, from the outside of the bend."""
        flat_part = ((face.points - edge.mid) @ edge.inward[i]).max()
        return flat_part + (inner.radius + t) * min(1, math.tan(inner.turn / 2))

    def flanges():
        short = []
        for inner, _, tangent in bends:
            least = inner.radius + lim["min_flange"] * t
            for edge, face, i in tangent:
                if (length := leg(inner, edge, face, i)) < least - 0.01:
                    short.append((length, least, face.n))
        if not short:
            return []
        length, least, _ = min(short)
        return [finding("flange", f"A flange is {fmt(length)} mm long, measured from the outside of "
                        f"the bend. The brake needs {fmt(least)} mm or more.", [n for *_, n in short], len(short))]

    def channel():
        legs = {}  # base face -> [(inner cylinder, the base's edge, length of the leg beyond that bend)]
        for inner, _, tangent in bends:
            if inner.turn < math.radians(60):
                continue
            for edge, base, i in tangent:
                for other, face, j in tangent:
                    if face is not base:
                        legs.setdefault(base, []).append((inner, edge, i, leg(inner, other, face, j)))
        bad = []
        for base, found in legs.items():
            for (a, one, i, first), (b, two, _, second) in itertools.combinations(found, 2):
                apart_ = float(np.dot(two.mid - one.mid, one.inward[i]))
                if apart_ <= 0 or abs(np.dot(one.tangent, two.tangent)) < 0.999:
                    continue
                width = apart_ + a.radius + b.radius + 2 * t
                if width < lim["channel"] * min(first, second) - 0.01:
                    bad.append((width, min(first, second), [base.n, a.n, b.n]))
        if not bad:
            return []
        width, height, _ = min(bad, key=lambda x: x[0] / x[1])
        return [finding("channel", f"A U shape is {fmt(width)} mm wide between flanges {fmt(height)} mm long, and the "
                        f"punch will hit a flange. Make the base at least {fmt(lim['channel'])} times the flange.",
                        [n for *_, faces in bad for n in faces], len(bad))]

    def loops():
        """The walls of each closed cutout."""
        found = set()
        for face in (f for f in part.faces if f.plane and f.n in skin):
            rim = BRepTools.OuterWire_s(face.shape)
            for wire in keys(submap(face.shape, Kind.TopAbs_WIRE)):
                if not wire.IsSame(rim):
                    inside = submap(wire, Kind.TopAbs_EDGE)
                    found.add(frozenset(e.b if e.a is face else e.a for e in part.edges
                                        if face in (e.a, e.b) and inside.Contains(e.shape)))
        return found

    def small_holes():
        least, found = lim["min_hole"] * t, []
        for loop in loops():
            hits = [(hit[0], f.n) for f in loop if (f.plane or f.cylinder)
                    and (hit := part.across(f, 1, least - 1e-4)) and hit[1] in loop]
            if hits:
                found.append((min(hits)[0], [f.n for f in loop]))
        if not found:
            return []
        return [finding("hole-size", f"A hole or slot is {fmt(min(found)[0])} mm wide. The smallest to cut in this "
                        f"sheet is {fmt(least)} mm. Make it wider.", [n for _, faces in found for n in faces],
                        len(found))]

    def webs():
        least = max(lim["min_web"] * t, lim["web_floor"])
        walls = [f for f in plain if f not in broad]
        narrow = {}
        for loop in loops():
            for f, g in itertools.product(loop, walls):
                if (f.plane or f.cylinder) and g not in loop and (d := part.between(f, g, least - 1e-4)):
                    narrow[frozenset((f.n, g.n))] = d
        if not narrow:
            return []
        faces = [n for pair in narrow for n in pair]
        return [finding("web", f"Only {fmt(min(narrow.values()))} mm of material is left between two cuts or a cut "
                        f"and the edge. Leave at least {fmt(least)} mm.", faces, places(faces, list(map(tuple, narrow))))]

    def near_holes():
        near = {}
        for inner, _, tangent in bends:
            least = lim["hole_to_bend"] * t + inner.radius
            for edge, face, i in tangent:
                rim = BRepTools.OuterWire_s(face.shape)
                for wire in keys(submap(face.shape, Kind.TopAbs_WIRE)):
                    if wire.IsSame(rim):
                        # a notch open to the edge: a side of the outline that runs beside the bend
                        inward = edge.inward[i]
                        far = ((face.points - edge.mid) @ inward).max()
                        ends = BRepAdaptor_Curve(edge.shape)
                        span = sorted(float(np.dot(xyz(ends.Value(x)), edge.tangent))
                                      for x in (ends.FirstParameter(), ends.LastParameter()))
                        for side in (e for e in part.edges if face in (e.a, e.b) and not e.smooth
                                     and submap(wire, Kind.TopAbs_EDGE).Contains(e.shape)):
                            line = BRepAdaptor_Curve(side.shape)
                            a, z = (np.array(xyz(line.Value(x)))
                                    for x in (line.FirstParameter(), line.LastParameter()))
                            if abs(np.dot(unit(z - a), edge.tangent)) < 0.999:
                                continue
                            d = float(np.dot(side.mid - edge.mid, inward))
                            low, high = sorted((float(a @ edge.tangent), float(z @ edge.tangent)))
                            under = side.mid - inward * 0.05 - (side.n[0 if side.a is face else 1]) * t / 2
                            if (1e-6 < d < min(least, far) - 0.01 and min(high, span[1]) - max(low, span[0]) > 0.1
                                    and part.inside(under)):
                                walls = ((side.b if side.a is face else side.a).n,)
                                near[walls] = min(d, near.get(walls, (d,))[0]), least
                        continue
                    d = gap(wire, edge.shape).Value()
                    if d < least - 0.01:
                        walls = {(e.b if e.a is face else e.a).n for e in part.edges if face in (e.a, e.b)
                                 and submap(wire, Kind.TopAbs_EDGE).Contains(e.shape)}
                        near[tuple(sorted(walls))] = min(d, near.get(tuple(sorted(walls)), (d,))[0]), least
        if not near:
            return []
        d, least = min(near.values())
        return [finding("hole-near-bend", f"A hole is {fmt(d)} mm from the start of a bend and will stretch. Keep "
                        f"{fmt(least)} mm or more.", [n for walls in near for n in walls], len(near))]

    def reliefs():
        bad = []
        for inner, outer, tangent in bends:
            deep, wide = inner.radius + t, lim["relief_width"]
            for edge, face, i in tangent:
                u, down = -edge.inward[i], -edge.n[i] * t / 2  # toward the bend, and to mid thickness
                ends = [np.array(xyz(p)) for p in (BRepAdaptor_Curve(edge.shape).Value(x) for x in
                        (BRepAdaptor_Curve(edge.shape).FirstParameter(),
                         BRepAdaptor_Curve(edge.shape).LastParameter()))]
                for end, other in (ends, ends[::-1]):
                    a = unit(end - other)

                    def at(s, d):
                        return end + a * s - u * d + down

                    if not any(part.inside(at(s, d)) for s in (0.05, wide + 0.05) for d in (0.05, deep + 0.05)):
                        continue  # nothing of this side goes on past the end of the bend

                    def free(start, way, offset):
                        if part.inside(start):
                            return 0
                        hit = part.ray(start, way)
                        return hit[0] + offset if hit else math.inf

                    width = free(at(0.001, 0.05), a, 0.001)
                    # the middle of the notch is where a round end is deepest
                    middle = wide if width == math.inf else width / 2
                    depth = free(at(middle, 0.05), -u, 0.05) if width else 0
                    if width == math.inf:  # open beside the bend end, as a corner relief is
                        if depth >= wide - 0.01:
                            continue
                    elif depth:
                        width = min(width, free(at(0.001, min(depth, deep) / 2), a, 0.001))
                    if depth < deep - 0.01 or width < wide - 0.01:
                        bad.append((depth, width, deep, [inner.n, outer.n, face.n]))
        if not bad:
            return []
        depth, width, deep, _ = min(bad, key=lambda x: (x[0], x[1]))
        has = "has no relief" if min(depth, width) == 0 else \
            f"has a relief only {fmt(depth)} mm deep and {fmt(width)} mm wide"
        return [finding("relief", f"The end of a bend beside more metal {has}, so it will tear. Cut a notch at least "
                        f"{fmt(deep)} mm deep and {fmt(lim['relief_width'])} mm wide.",
                        [n for *_, faces in bad for n in faces], len(bad))]

    def size():
        if bends:
            try:
                from build123d import Compound

                from cad_flat import _unfold
                face = _unfold(Compound.cast(part.shape), 0.44)[0]
                points = np.array([xyz(e.position_at(u).to_pnt()) for e in face.outer_wire().edges()
                                   for u in np.linspace(0, 1, 9)])
                size, ok = fits(points, np.array([0.0, 0.0, 1.0]), lim["sheet"])
                return [] if ok else [too_big(size, lim["sheet"], sorted(skin), "The flat pattern")]
            except ValueError:
                pass  # it cannot be unfolded: estimate
        if not bends:
            face = max(broad, key=lambda f: f.area_perimeter[0])
            size, ok = fits(face.points, face.samples[0][1], lim["sheet"])
        else:
            # an estimate: the length along the first bend, and the width that gives the area of one side
            axis = bends[0][0].axis
            along = np.concatenate([f.points for f in part.faces]) @ axis
            area = sum(f.area_perimeter[0] for f in part.faces if f.n in skin) / 2
            size = (np.ptp(along), area / np.ptp(along))
            ok = max(size) <= max(lim["sheet"]) + 0.01 and min(size) <= min(lim["sheet"]) + 0.01
        return [] if ok else [too_big(size, lim["sheet"], sorted(skin), "The flat pattern")]

    return [thickness, folds, radius, one_radius, flanges, channel, near_holes, reliefs, small_holes, webs, size]


# Cut tube

def tube(part, lim):
    normals = {f: f.samples[0][1] for f in part.faces if f.plane and f.samples}
    candidates = [f.axis for f in part.faces if f.cylinder]
    candidates += [unit(cross(a, b)) for a, b in itertools.combinations(normals.values(), 2)
                   if np.linalg.norm(cross(a, b)) > 0.5]

    def along(f, d):
        if f.plane:
            return f in normals and abs(np.dot(normals[f], d)) < 1e-3
        return f.axis is not None and abs(np.dot(f.axis, d)) > 0.9999

    tried = []
    for d in candidates:
        if not any(abs(np.dot(d, e)) > 0.9999 for e, _ in tried):
            tried.append((d, sum(f.area_perimeter[0] for f in part.faces if along(f, d))))
    if not tried:
        raise ValueError("no direction that the tube could run along")
    axis = max(tried, key=lambda x: x[1])[0]
    points = np.concatenate([f.points for f in part.faces])
    length = np.ptp(points @ axis)

    walls = [f for f in part.faces if f.plane and along(f, axis)]
    rays = {f: hit[0] for f in walls if (hit := part.across(f, -1))}
    weight = {}
    for f, d in rays.items():
        if np.ptp(f.points @ axis) > length / 2:
            weight[round(d, 2)] = weight.get(round(d, 2), 0) + f.area_perimeter[0]
    rounds = [f for f in part.faces if f.cylinder and along(f, axis) and np.ptp(f.points @ axis) > length / 2]
    if weight:
        t = max(weight, key=weight.get)
    else:
        t = min((hit[0] for f in rounds if (hit := part.across(f, -1))), default=0)
    if not t:
        raise ValueError("no wall thickness found")
    # an end has all of the part behind it and is square or mitered, up to 60 degrees
    ends = [f for f, n in normals.items()
            if abs(np.dot(n, axis)) > 0.5 and ((points - f.samples[0][0]) @ n).max() < 1e-4]
    profile = [f for f in part.faces if along(f, axis) and (f.width > 1.05 * t or np.ptp(f.points @ axis) > length / 2)]
    # a coped end: one round cut across the tube's axis, all around it
    copes, groups = {}, []
    for f in part.faces:
        if rounds and f.cylinder and not along(f, axis):
            normal = cross(axis, f.axis)
            if abs(np.dot(f.origin - rounds[0].origin, unit(normal))) < 0.01:
                group = next((g for g in groups if coaxial(g[0], f) and abs(g[0].radius - f.radius) < 1e-4), None)
                if group:
                    group.append(f)
                else:
                    groups.append([f])
    middle = ((points @ axis).max() + (points @ axis).min()) / 2
    for group in groups:
        cut = np.concatenate([f.points for f in group])
        if np.ptp(cut @ axis) < length / 2 and around(cut, axis, rounds[0].origin)[1]:
            copes.update({f: round(float(np.sign((cut @ axis).mean() - middle))) for f in group})
    rest = [f for f in part.faces if f not in ends and f not in profile and f not in copes]
    cuts = [f for f in rest if f.width < 2 * t]

    def section():
        bad = [f.n for f in rest if f not in cuts]
        if not bad:
            return []
        return [finding("section", "The section is not the same along the tube. A surface is tilted or shaped. Cut "
                        "tube keeps its section, apart from holes and cutouts.", bad, len(bad))]

    def end_faces():
        found = {round(float(np.sign(np.dot(normals[f], axis)))) for f in ends} | set(copes.values())
        if found >= {1, -1}:
            return []
        return [finding("ends", "A tube end is not flat. Cut both ends flat, square or mitered.",
                        [f.n for f in rest])]

    def angles():
        bad = []
        for e in part.edges:
            for i, (cut, wall) in enumerate(((e.a, e.b), (e.b, e.a))):
                if cut not in cuts or wall not in profile:
                    continue
                if wall.plane:
                    # square to the wall all along the edge
                    normal = normals[wall]
                    if any(abs(np.dot(n, normal)) > 0.02 for _, n in cut.samples):
                        bad.append(cut.n)
                elif wall.cylinder and cut.cylinder:
                    normal = cross(cut.axis, wall.axis)
                    if np.linalg.norm(normal) < 1e-3 or abs(np.dot(cut.origin - wall.origin, unit(normal))) > 0.01:
                        bad.append(cut.n)
        if not bad:
            return []
        return [finding("cut-angle", "A hole or cutout does not go straight through the wall. Drill square to a flat "
                        "wall, or through the axis of a round tube.", bad, places(bad, part.links))]

    def wall():
        thin = {f: d for f, d in rays.items() if f in profile and d < lim["min_wall"] - 1e-4}
        if not thin and t >= lim["min_wall"] - 1e-4:
            return []
        least = min([*thin.values(), t])
        return [finding("wall", f"The tube wall is {fmt(least)} mm. Use a wall of {fmt(lim['min_wall'])} mm or more.",
                        [f.n for f in thin or profile])]

    def near_ends():
        least, near = max(t, 2), {}
        for f in cuts:
            for end in [*ends, *copes]:
                if apart(f.box, end.box) < least:
                    d = gap(f.shape, end.shape).Value()
                    if 1e-5 < d < least - 1e-4:
                        near[f.n] = min(d, near.get(f.n, d))
        if not near:
            return []
        return [finding("hole-near-end", f"A hole or cutout is {fmt(min(near.values()))} mm from the end of the tube. "
                        f"Keep {fmt(least)} mm or more.", list(near), places(near, part.links))]

    def radii():
        sharp = [e for e in part.edges if e.concave and e.a in cuts and e.b in cuts]
        return corners(part, sharp, [f for f in cuts if f.cylinder and f not in part.drilled], lim["tool"])

    def long():
        if length <= lim["max_length"] + 0.01:
            return []
        return [finding("length", f"The tube is {fmt(length)} mm long and the limit is {fmt(lim['max_length'])} mm. "
                        "Shorten or split it.", [f.n for f in profile])]

    return [section, end_faces, angles, wall, near_ends, radii, long]


# Machined parts

def mill(part, five, lim):
    frame = part.frame
    main = [s * d for d in frame for s in (1, -1)]
    seen = {}

    clear = part.clear
    exempt = part.threads | part.grooves
    broached = part.broached(lim["max_broach"], lim["max_broach_width"])

    def reach():
        directions = main
        if five:
            k = np.arange(64) + 0.5
            z, a = 1 - 2 * k / 64, k * math.pi * (3 - math.sqrt(5))
            spread = np.stack([np.sqrt(1 - z * z) * np.cos(a), np.sqrt(1 - z * z) * np.sin(a), z], axis=1)
            directions = main + list(spread @ np.array(frame))
            directions += [f.samples[0][1] for f in part.faces if f.plane and f.samples]
            directions += [s * f.axis for f in part.faces if f.cylinder for s in (1, -1)]
        lost, needs = [], set()
        for f in part.faces:
            for p, n in [] if f in exempt else f.samples:
                if five:
                    order = sorted(range(len(directions)), key=lambda i: -float(np.dot(n, directions[i])))
                    found = any(clear(p, n, directions[i]) for i in order)
                else:
                    found = frozenset(i for i, d in enumerate(directions) if clear(p, n, d))
                    needs.add(found)
                if not found:
                    lost.append(f.n)
                    break
        seen["needs"], seen["lost"] = needs - {frozenset()}, set(lost)
        if not lost:
            return []
        return [finding("reach", "No tool direction reaches a surface, such as an undercut. Open it up, split the part "
                        "or " + ("change the shape." if five else "use 5 axes."), lost,
                        places(lost, part.links))]

    def setups():
        needs = seen.get("needs")
        if five or not needs:
            return []
        count = next(k for k in range(1, 7) for chosen in itertools.combinations(range(6), k)
                     if all(n & set(chosen) for n in needs))
        if count <= lim["max_setups"]:
            return []
        return [finding("setups", f"Machining needs {count} setups and the limit is {fmt(lim['max_setups'])}. Move "
                        "features onto fewer sides.", [])]

    def floor(e, i):
        """Can a flat tool along the normal of one side leave this corner sharp?"""
        face, d = (e.a, e.b)[i], e.n[i]
        return (face.plane and np.dot(e.n[1 - i], d) > -1e-3
                and all(clear(e.mid + e.inward[s] * 0.02, e.n[s], d) for s in (0, 1)))

    def from_side(f):
        """A fillet along a floor or an open step can be cut from the side of its flat neighbor."""
        return any(e.smooth and other.plane and all(clear(p, n, n) for p, n in other.samples)
                   for e in part.edges if f in (e.a, e.b) for other in (e.a, e.b) if other is not f)

    def radii():
        sharp = [e for e in part.edges if e.concave and (e.a.plane or e.a.cylinder) and (e.b.plane or e.b.cylinder)
                 and (e.a.plane or e.b.plane) and not {e.a.n, e.b.n} & seen.get("lost", set())  # "reach" says it
                 and e.a not in exempt and e.b not in exempt and not {e.a, e.b} <= broached
                 and not (floor(e, 0) or floor(e, 1))]
        round_ = [f for f in part.faces if f.concave and f not in part.drilled and f not in exempt
                  and f.radius < lim["tool"] / 2 - 1e-4 and not from_side(f)]
        return corners(part, sharp, round_, lim["tool"])

    def slots():
        narrow, deep = {}, {}
        for f in part.faces:
            if f in exempt or not (f.plane or (f.cylinder and not f.concave)) or not f.samples:
                continue
            if f.plane:  # how deep a tool has to go: the shorter way along the face
                n = f.samples[0][1]
                ways = [d for d in frame if abs(np.dot(n, d)) < 0.01] or [perpendicular(n)]
            else:
                ways = [f.axis]
            depth = min(np.ptp(f.points @ d) for d in ways)
            hit = part.across(f, 1, max(lim["tool"], depth / lim["max_depth"]) - 1e-4)
            if not hit or hit[1] in exempt or hit[1] in part.drilled:
                continue
            if hit[0] < lim["tool"] - 1e-4:
                narrow[f.n] = hit[0], hit[1].n
            elif depth > lim["max_depth"] * hit[0] + 0.01:
                deep[f.n] = hit[0], hit[1].n, depth
        found = []
        for group, rule in ((narrow, "narrow-slot"), (deep, "deep-pocket")):
            if not group:
                continue
            faces = [n for f, (_, g, *_) in group.items() for n in (f, g)]
            width, _, *depth = min(group.values())
            text = (f"A gap or slot is {fmt(width)} mm wide and the tool is {fmt(lim['tool'])} mm. Make it wider."
                    if rule == "narrow-slot" else
                    f"A slot is {fmt(depth[0])} mm deep and {fmt(width)} mm wide. The tool that fits reaches "
                    f"{fmt(width * lim['max_depth'])} mm. Widen it or make it shallower.")
            found.append(finding(rule, text, faces, places(faces, [(f, g) for f, (_, g, *_) in group.items()])))
        return found

    def pockets():
        deep = []
        for f in part.faces:
            if not f.concave or f in part.drilled:
                continue
            depth = np.ptp(f.points @ f.axis)
            reachable = 2 * f.radius * lim["max_depth"]
            if depth <= reachable + 0.01:
                continue
            if not from_side(f):
                deep.append((depth, f.radius, f.n))
        if not deep:
            return []
        depth, radius, _ = max(deep, key=lambda x: x[0] / x[1])
        return [finding("deep-pocket", f"A pocket is {fmt(depth)} mm deep with a corner radius of {fmt(radius)} mm. The "
                        f"tool that fits reaches {fmt(2 * radius * lim['max_depth'])} mm. Enlarge the radius or make "
                        "the pocket shallower.", [n for *_, n in deep], len(deep))]

    return [reach, setups, radii, pockets, slots, lambda: part.thin(lim["min_wall"]), lambda: drills(part, lim)]


def drills(part, lim):
    deep = [(depth / d, depth, d, [f.n for f in g]) for g, d, depth in part.holes()
            if depth > lim["max_drill"] * d + 0.01]
    if not deep:
        return []
    ratio, depth, d, _ = max(deep)
    return [finding("deep-hole", f"A hole is {fmt(depth)} mm deep at {fmt(d)} mm diameter, {fmt(ratio)} times the "
                    f"diameter. Keep it within {fmt(lim['max_drill'])} times.",
                    [n for *_, faces in deep for n in faces], len(deep))]


# Turned parts

def turn(part, lim, milled=False):
    """`milled`: on a lathe that also mills, or in two operations. Then the other faces have to suit an end mill."""
    def on(f, axis, origin):
        if f.plane:
            return abs(np.dot(f.samples[0][1], axis)) > 0.9999
        if f.origin is None or np.linalg.norm(cross(f.origin - origin, axis)) > 1e-4:
            return False
        return f.axis is None or abs(np.dot(f.axis, axis)) > 0.9999

    lines = [(f.axis, f.origin) for f in part.faces if f.axis is not None]
    best = max(lines, key=lambda line: sum(f.area_perimeter[0] for f in part.faces if on(f, *line)), default=None)

    rest = [f.n for f in part.faces if f not in part.threads and (not best or not on(f, *best))]
    if best:  # the wall of a notch is square to the axis like a turned shoulder, and it borders on what is milled
        milled_too = {f.n for e in part.edges if e.concave or e.smooth for f, g in ((e.a, e.b), (e.b, e.a))
                      if f.plane and f.n not in rest and g.n in rest}
        rest += sorted(milled_too)

    def milling():
        if not rest:
            return []
        return [finding("needs-milling", "A surface does not turn around the common axis, so the part needs milling "
                        "too. Remove it or choose the process millturn.", rest,
                        places(rest, part.links))]

    def of_rest(rule):
        def found():
            return [{**f, "faces": own} for f in rule() if (own := [n for n in f["faces"] if n in rest])]
        found.__name__ = rule.__name__
        return found

    def slender():
        if not best:
            return []
        axis = best[0]
        u = perpendicular(axis)
        size = part.sizes([u, cross(axis, u), axis])
        length, diameter = size[2], max(size[:2])
        if length <= lim["max_slender"] * diameter + 0.01:
            return []
        return [finding("slender", f"The part is {fmt(length / diameter)} times as long as its diameter, above "
                        f"{fmt(lim['max_slender'])}. It needs a steady rest. Shorten it or thicken it.",
                        [f.n for f in part.faces])]

    def cavity():
        bad = []
        for solid in keys(submap(part.shape, Kind.TopAbs_SOLID)):
            solid = TopoDS.Solid(solid)
            outer = BRepClass3d.OuterShell_s(solid)
            for shell in keys(submap(solid, Kind.TopAbs_SHELL)):
                if not shell.IsSame(outer):
                    inner = submap(shell, Kind.TopAbs_FACE)
                    bad += [f.n for f in part.faces if inner.Contains(f.shape)]
        if not bad:
            return []
        return [finding("cavity", "A closed cavity has no opening for a tool. Open it up or make the part in pieces.",
                        bad, places(bad, part.links))]

    others = [of_rest(rule) for rule in mill(part, True, lim)[:-2]] if milled else [milling]  # the last two come below
    return [*others, cavity, slender, lambda: part.thin(lim["min_wall"]), lambda: drills(part, lim)]


# 3D printed parts

def best_up(part, lim):
    """(up, area that hangs, its faces) for the best way to stand the part on the bed: it fits there, the least of it
    hangs, and then the most of it lies on the bed."""
    limit = -math.sin(math.radians(lim["overhang"])) - 1e-3
    points = np.concatenate([f.points for f in part.faces])
    slight = 0.01 * sum(f.area_perimeter[0] for f in part.faces)  # not worth another way up
    ways = []
    for up in [s * d for d in part.frame[::-1] for s in (1, -1)]:
        bed = (points @ up).min()
        area, lying, hanging = 0, 0, []
        for f in part.faces:
            # the roof of a round hole is narrow: a few samples would miss it
            samples = f.grid(24, 3) if f.concave else f.samples
            down = [np.dot(p, up) > bed + 0.05 for p, n in samples if np.dot(n, up) < limit]
            if any(down):
                area += f.area_perimeter[0] * sum(down) / len(samples)
                hanging.append(f)
            elif down and f.plane:
                lying += f.area_perimeter[0]
        fit = np.ptp(points @ up) <= lim["bed"][2] + 0.01 and fits(points, up, lim["bed"][:2])[1]
        ways.append((not fit, round(area, 3) if area > slight else 0, -round(lying, 3), len(ways), up, area, hanging))
    return min(ways, key=lambda w: w[:4])[4:]


def upright(shape, limits=None):
    """The direction of the part that points up when it is printed."""
    return best_up(Part(shape), {**LIMITS["print"], **(limits or {})})[0]


def printed(part, lim):
    def overhang():
        frame = part.frame
        up, area, hanging = best_up(part, lim)
        if area <= 0.01 * sum(f.area_perimeter[0] for f in part.faces):
            return []
        spans = []
        for f in hanging:
            if f.plane:
                n = f.samples[0][1]
                u = next(unit(d - n * np.dot(d, n)) for d in frame if abs(np.dot(d, n)) < 0.9)
                extent = min(np.ptp(f.points @ u), np.ptp(f.points @ cross(n, u)))
                spans.append(min(extent, 2 * f.width))
            elif f.concave:  # the roof of a round hole lying flat
                spans.append(min(np.ptp(f.points @ f.axis), 2 * f.radius * math.cos(math.radians(lim["overhang"]))))
        if not spans or max(spans) <= lim["bridge"] + 0.01:
            return []
        way = ", ".join(fmt(v) for v in np.round(up, 2) + 0.0)
        return [finding("overhang", f"{fmt(area)} mm2 hangs more than {fmt(lim['overhang'])} degrees from vertical even "
                        f"with the best side up (up is {way}), with a flat span of {fmt(max(spans))} mm over the "
                        f"{fmt(lim['bridge'])} mm a printer bridges. Add a chamfer, split the part or print supports.",
                        [f.n for f in hanging], places([f.n for f in hanging], part.links))]

    def holes():
        small = [(d, [f.n for f in g]) for g, d, _ in part.holes() if d < lim["min_hole"] - 1e-4]
        if not small:
            return []
        return [finding("hole-size", f"A hole is {fmt(min(small)[0])} mm across and will close up. Make it at least "
                        f"{fmt(lim['min_hole'])} mm.", [n for _, faces in small for n in faces], len(small))]

    def size():
        size = sorted(part.sizes(part.frame))
        bed = sorted(lim["bed"])
        if all(s <= b + 0.01 for s, b in zip(size, bed)):
            return []
        points = np.concatenate([f.points for f in part.faces])
        if any(np.ptp(points @ up) <= lim["bed"][2] + 0.01 and fits(points, up, lim["bed"][:2])[1]
               for up in part.frame):
            return []  # it fits when turned on the bed
        return [finding("bed-size", f"The part is {' x '.join(map(fmt, size[::-1]))} mm and the printer holds "
                        f"{' x '.join(map(fmt, lim['bed']))} mm. Split it or use a larger printer.",
                        [f.n for f in part.faces])]

    return [overhang, lambda: part.thin(lim["min_wall"]), holes, size]


def check(shape, process, limits=None, material=None):
    """Findings for one TopoDS_Shape made by one process, worst first. `material` is its name in the catalog."""
    if process not in LIMITS:
        raise ValueError(f"Unknown process {process!r}. Known processes: {', '.join(PROCESSES)}.")
    unknown = sorted(set(limits or {}) - set(LIMITS[process]))
    if unknown:
        raise ValueError(f"Unknown limit {', '.join(map(repr, unknown))} for {process}. "
                         f"Known limits: {', '.join(LIMITS[process]) or 'none'}.")
    if process == "bought":
        return []
    lim = {**LIMITS[process], **(limits or {})}

    def failed(rule, error):
        return {"rule": rule, "text": f"Could not check {rule}: {type(error).__name__}: {error}", "faces": []}

    try:
        part = Part(shape)
        if process in ("laser", "waterjet", "router"):
            rules = flat(part, process, lim)
        elif process in ("mill", "mill5"):
            rules = mill(part, process == "mill5", lim)
        elif process == "millturn":
            rules = turn(part, lim, milled=True)
        else:
            if process == "bend" and "min_radius" not in (limits or {}):
                lim["min_radius"] = next((rows for alloy, rows in BRITTLE.items() if alloy in (material or "")), lim["min_radius"])
            rules = {"bend": bend, "tube": tube, "turn": turn, "print": printed}[process](part, lim)
    except Exception as error:
        return [failed("geometry", error)]
    found = []
    for rule in rules:
        try:
            found += rule()
        except Exception as error:
            found.append(failed(rule.__name__.strip("<>").replace("_", "-"), error))
    return sorted(found, key=lambda f: ORDER.index(f["rule"]) if f["rule"] in ORDER else len(ORDER))
