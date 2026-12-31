"""Can a shape be made the way it is meant to be made? Rules on the exact faces, in mm and degrees."""
import itertools
import math
from functools import cached_property

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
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
              "max_thickness": 6, "second_operation": False},  # 1/4 in, a common service maximum
    "waterjet": {**FLAT, "min_hole": 1.5,  # mm; the jet is about 1 mm and has to pierce
                 "max_thickness": 50, "second_operation": False},  # about 2 in in aluminum
    "router": {**FLAT, "tool": 4,  # mm; a 4 mm single flute end mill, common for aluminum
               "max_thickness": 12.7, "second_operation": True},  # 1/2 in plate
    "bend": {"sheet": [1220, 610], "min_radius": 1.0,  # x thickness; safe for 5052 aluminum and mild steel
             "radii": 1,  # one punch for the whole part
             "min_flange": 4.0,  # x thickness; what a press brake die can hold
             "hole_to_bend": 2.0,  # x thickness, plus the radius; closer holes stretch
             "relief_width": 1.0},  # mm; narrowest notch a cutter leaves cleanly
    "tube": {"min_wall": 1.0,  # mm; 0.040 in, the thinnest common robot tube
             "tool": 4, "max_length": 1200},  # mm; a small router bed
    "mill": {"max_setups": 4,  # beyond this the shop price climbs fast
             "tool": 3,  # mm end mill
             "max_depth": 5,  # x tool diameter; longer tools chatter
             "min_wall": 0.8,  # mm in metal, the usual service minimum
             "max_drill": 10},  # x diameter; past this needs a deep hole drill
    "turn": {"max_slender": 8},  # length to diameter without a steady rest
    "print": {"overhang": 45, "bridge": 8,  # degrees from vertical and mm; common FDM guidance
              "min_wall": 0.8, "min_hole": 2,  # two 0.4 mm lines; smaller holes close up
              "bed": [256, 256, 256]},  # a common desktop printer
    "bought": {},
}
LIMITS["mill5"] = {k: v for k, v in LIMITS["mill"].items() if k != "max_setups"}

ORDER = ("reach", "not-flat", "section", "needs-milling", "sharp-fold", "thickness", "ends", "second-operation",
         "relief", "bend-radius", "one-radius", "flange", "hole-near-bend", "cut-angle", "overhang", "bed-size",
         "sheet-size", "length", "thin-wall", "wall", "web", "hole-size", "hole-near-end", "inside-corner",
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
        u0, u1, v0, v1 = self.uv
        nu, nv = (3, 3) if self.plane else (5, 2)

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
        self.shape, self.blocker = shape, None
        found = submap(shape, Kind.TopAbs_FACE)
        self.faces = [Face(i, TopoDS.Face(f)) for i, f in enumerate(keys(found), 1)]
        self.solid = BRepClass3d_SolidClassifier(shape)

    @cached_property
    def edges(self):
        return self.edges_among(self.faces)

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
        near = self.near(p, d, 1e9)[0]
        last = self.blocker
        if last is not None and last.crossings(p, d, 1e9):
            return True
        for i in near:
            if self.faces[i].crossings(p, d, 1e9):
                self.blocker = self.faces[i]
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
        found = {f: hit for f in self.faces if f.plane or f.cylinder if (hit := self.across(f, -1, limit - 1e-4))}
        if not found:
            return []
        faces = [f.n for f in found] + [hit[1].n for hit in found.values()]
        links = [(f.n, hit[1].n) for f, hit in found.items()]
        least = min(hit[0] for hit in found.values())
        return [finding("thin-wall", f"A wall is {fmt(least)} mm thick. Make it at least {fmt(limit)} mm.",
                        faces, places(faces, links))]

    def inside(self, p):
        self.solid.Perform(gp_Pnt(*p), 1e-7)
        return self.solid.State() == TopAbs_State.TopAbs_IN

    def holes(self):
        """Full round holes: (faces, diameter, depth)."""
        groups = []
        for f in self.faces:
            if not f.concave:
                continue
            for g in groups:
                h = g[0]
                if (abs(h.radius - f.radius) < 1e-4 and abs(np.dot(h.axis, f.axis)) > 0.99999
                        and np.linalg.norm(cross(f.origin - h.origin, h.axis)) < 1e-4):
                    g.append(f)
                    break
            else:
                groups.append([f])
        for g in groups:
            along = np.concatenate([f.points @ g[0].axis for f in g])
            depth = along.max() - along.min()
            turned = sum(f.turn * (f.uv[3] - f.uv[2]) for f in g) / max(depth, 1e-9)
            if turned > 2 * math.pi - 0.05:
                yield g, 2 * g[0].radius, depth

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
        found = {f: hit for f in walls if (hit := part.across(f, 1, least - 1e-4, 2 if f.cylinder else 4))}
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
        return corners(part, sharp, walls, lim["tool"])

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
        if not narrow:
            return []
        return [finding("web", f"Only {fmt(min(v for v, _ in narrow))} mm of material is left between two cuts or "
                        f"a cut and the edge. Leave at least {fmt(least)} mm.",
                        [n for _, faces in narrow for n in faces], len(narrow))]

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

    def flanges():
        least, short = lim["min_flange"] * t, []
        for inner, _, tangent in bends:
            for edge, face, i in tangent:
                length = ((face.points - edge.mid) @ edge.inward[i]).max()
                length += (inner.radius + t) * min(1, math.tan(inner.turn / 2))
                if length < least - 0.01:
                    short.append((length, face.n))
        if not short:
            return []
        return [finding("flange", f"A flange is {fmt(min(v for v, _ in short))} mm long, measured from the outside of "
                        f"the bend. The brake needs {fmt(least)} mm or more.", [n for _, n in short], len(short))]

    def near_holes():
        near = {}
        for inner, _, tangent in bends:
            least = lim["hole_to_bend"] * t + inner.radius
            for edge, face, _ in tangent:
                rim = BRepTools.OuterWire_s(face.shape)
                for wire in keys(submap(face.shape, Kind.TopAbs_WIRE)):
                    if wire.IsSame(rim):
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

                    depth = free(at(0.05, 0.05), -u, 0.05)
                    width = min(free(at(0.001, d), a, 0.001) for d in (0.05, min(depth, deep) - 0.05)) if depth else 0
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

    return [thickness, folds, radius, one_radius, flanges, near_holes, reliefs, size]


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
    rest = [f for f in part.faces if f not in ends and f not in profile]
    cuts = [f for f in rest if f.width < 2 * t]

    def section():
        bad = [f.n for f in rest if f not in cuts]
        if not bad:
            return []
        return [finding("section", "The section is not the same along the tube. A surface is tilted or shaped. Cut "
                        "tube keeps its section, apart from holes and cutouts.", bad, len(bad))]

    def end_faces():
        found = {round(float(np.sign(np.dot(normals[f], axis)))) for f in ends}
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
            for end in ends:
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

    def clear(p, n, d):
        return np.dot(n, d) >= -1e-3 and not part.blocked(p + n * 1e-3, d)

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
            for p, n in f.samples:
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

    def radii():
        sharp = [e for e in part.edges if e.concave and (e.a.plane or e.a.cylinder) and (e.b.plane or e.b.cylinder)
                 and (e.a.plane or e.b.plane) and not {e.a.n, e.b.n} & seen.get("lost", set())  # "reach" says it
                 and not (floor(e, 0) or floor(e, 1))]
        return corners(part, sharp, [f for f in part.faces if f.cylinder and f not in part.drilled], lim["tool"])

    def pockets():
        deep = []
        for f in part.faces:
            if not f.concave or f in part.drilled:
                continue
            depth = np.ptp(f.points @ f.axis)
            reachable = 2 * f.radius * lim["max_depth"]
            if depth <= reachable + 0.01:
                continue
            # a fillet along a floor or an open step can be cut from the side of its flat neighbor
            open_side = any(e.smooth and other.plane and all(clear(p, n, n) for p, n in other.samples)
                            for e in part.edges if f in (e.a, e.b) for other in (e.a, e.b) if other is not f)
            if not open_side:
                deep.append((depth, f.radius, f.n))
        if not deep:
            return []
        depth, radius, _ = max(deep, key=lambda x: x[0] / x[1])
        return [finding("deep-pocket", f"A pocket is {fmt(depth)} mm deep with a corner radius of {fmt(radius)} mm. The "
                        f"tool that fits reaches {fmt(2 * radius * lim['max_depth'])} mm. Enlarge the radius or make "
                        "the pocket shallower.", [n for *_, n in deep], len(deep))]

    def drills():
        deep = [(depth / d, depth, d, [f.n for f in g]) for g, d, depth in part.holes()
                if depth > lim["max_drill"] * d + 0.01]
        if not deep:
            return []
        ratio, depth, d, _ = max(deep)
        return [finding("deep-hole", f"A hole is {fmt(depth)} mm deep at {fmt(d)} mm diameter, {fmt(ratio)} times the "
                        f"diameter. Keep it within {fmt(lim['max_drill'])} times.",
                        [n for *_, faces in deep for n in faces], len(deep))]

    return [reach, setups, radii, pockets, lambda: part.thin(lim["min_wall"]), drills]


# Turned parts

def turn(part, lim):
    def on(f, axis, origin):
        if f.plane:
            return abs(np.dot(f.samples[0][1], axis)) > 0.9999
        if f.origin is None or np.linalg.norm(cross(f.origin - origin, axis)) > 1e-4:
            return False
        return f.axis is None or abs(np.dot(f.axis, axis)) > 0.9999

    lines = [(f.axis, f.origin) for f in part.faces if f.axis is not None]
    best = max(lines, key=lambda line: sum(f.area_perimeter[0] for f in part.faces if on(f, *line)), default=None)

    def milling():
        bad = [f.n for f in part.faces if not best or not on(f, *best)]
        if not bad:
            return []
        return [finding("needs-milling", "A surface does not turn around the common axis, so the part needs milling "
                        "too. Remove it or choose a machined process.", bad,
                        places(bad, part.links))]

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

    return [milling, slender]


# 3D printed parts

def printed(part, lim):
    def overhang():
        frame = part.frame
        limit = -math.sin(math.radians(lim["overhang"])) - 1e-3
        points = np.concatenate([f.points for f in part.faces])
        total = sum(f.area_perimeter[0] for f in part.faces)
        ways = []
        for up in [s * d for d in frame[::-1] for s in (1, -1)]:
            bed = (points @ up).min()
            area, hanging = 0, []
            for f in part.faces:
                down = sum(np.dot(n, up) < limit and np.dot(p, up) > bed + 0.05 for p, n in f.samples)
                if down:
                    area += f.area_perimeter[0] * down / len(f.samples)
                    hanging.append(f)
            ways.append((round(area, 3), len(ways), up, hanging))
        area, _, up, hanging = min(ways, key=lambda w: w[:2])
        if area <= 0.01 * total:
            return []
        spans = []
        for f in hanging:
            if f.plane:
                n = f.samples[0][1]
                u = next(unit(d - n * np.dot(d, n)) for d in frame if abs(np.dot(d, n)) < 0.9)
                extent = min(np.ptp(f.points @ u), np.ptp(f.points @ cross(n, u)))
                spans.append(min(extent, 2 * f.width))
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
        return [finding("bed-size", f"The part is {' x '.join(map(fmt, size[::-1]))} mm and the printer holds "
                        f"{' x '.join(map(fmt, lim['bed']))} mm. Split it or use a larger printer.",
                        [f.n for f in part.faces])]

    return [overhang, lambda: part.thin(lim["min_wall"]), holes, size]


def check(shape, process, limits=None):
    """Findings for one TopoDS_Shape made by one process, worst first."""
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
        else:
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
