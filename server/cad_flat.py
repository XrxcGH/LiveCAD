"""Plates, bent parts and tubes to the files a shop cuts from: flat profiles, unfolding, DXF, cut list."""
import math
from contextlib import contextmanager

import build123d as b
import ezdxf
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cad_mesh import submap

TOL = 1e-5
Z = b.Vector(0, 0, 1)


def _solid(shape):
    solids = shape.solids()
    if len(solids) != 1:
        raise ValueError(f"needs one solid, and this has {len(solids)}")
    return solids[0]


def _frame(origin, x, z):
    """The transform that takes this frame to the origin and XY."""
    return b.Plane(origin=origin, x_dir=x, z_dir=z).location.wrapped.Transformation().Inverted()


def _move(shape, trsf):
    return shape.moved(b.Location(trsf))


def _surface(face):
    return BRepAdaptor_Surface(face.wrapped)


def _circle(wire):
    """(center, radius) of a wire that is one whole circle, else None."""
    edges = wire.edges()
    if any(e.geom_type != b.GeomType.CIRCLE for e in edges):
        return None
    center, radius = edges[0].arc_center, edges[0].radius
    same = all((e.arc_center - center).length < TOL and abs(e.radius - radius) < TOL for e in edges)
    whole = abs(sum(e.length for e in edges) - 2 * math.pi * radius) < 1e-4
    return (center, radius) if same and whole else None


def _layout(face, edges=()):
    """Turn a face on XY so its longest side runs along X, with its lower left corner at the origin."""
    outline = face.outer_wire()
    lengths = {}
    for edge in outline.edges():
        if edge.geom_type == b.GeomType.LINE:
            way = edge.position_at(1) - edge.position_at(0)
            angle = round(math.degrees(math.atan2(way.Y, way.X)) % 90, 6) % 90
            lengths[angle] = lengths.get(angle, 0) + edge.length

    def size(angle):
        return outline.rotate(b.Axis.Z, -angle).bounding_box().size

    angle = min(lengths or [0], key=lambda a: (round(size(a).X * size(a).Y, 3), -lengths.get(a, 0), a))
    if size(angle).Y > size(angle).X + TOL:
        angle += 90
    face = face.rotate(b.Axis.Z, -angle)
    corner = face.bounding_box().min
    shift = b.Location((-corner.X, -corner.Y, -corner.Z))
    return face.moved(shift), [e.rotate(b.Axis.Z, -angle).moved(shift) for e in edges]


def _sweep(face):
    u0, u1, _, _ = BRepTools.UVBounds_s(face.wrapped)
    return u1 - u0


def _concave(face):
    """Does the outward normal of a cylinder point at its axis?"""
    surface = _surface(face)
    axis = (surface.Cone() if face.geom_type == b.GeomType.CONE else surface.Cylinder()).Axis()
    point = face.position_at(0.5, 0.5)
    out = point - b.Vector(axis.Location())
    way = b.Vector(axis.Direction())
    return face.normal_at(point).dot(out - way * out.dot(way)) < 0


def _across(solid, up):
    """The solid as a plate seen along `up`: (profile face on XY, second operations) before layout."""
    local = _move(solid, _frame((0, 0, 0), b.Plane(origin=(0, 0, 0), z_dir=up).x_dir, up))
    box = local.bounding_box()
    low, t = box.min.Z, box.size.Z
    tops, rounds, walls = [], {}, []
    pocket = ValueError("not one flat profile: it has a pocket or a step of partial depth that is not a round hole")
    for index, face in enumerate(local.faces(), 1):  # first: the upright faces beside a chamfer only look like a pocket
        slanted = face.geom_type == b.GeomType.PLANE and 1e-6 < abs(face.normal_at().Z) < 1 - 1e-7
        if slanted or face.geom_type == b.GeomType.CONE and not _concave(face):
            high = face.bounding_box().size.Z
            raise ValueError(f"not one flat profile: face #face{index} is slanted, a {high:.3g} mm high chamfer or taper. "
                             "Take it off the cut part and ask for it in a drawing note.")
    for face in local.faces():
        bb = face.bounding_box()
        z0, z1 = bb.min.Z - low, bb.max.Z - low
        full = z0 < TOL and z1 > t - TOL
        if face.geom_type == b.GeomType.PLANE:
            nz = face.normal_at().Z
            if abs(nz) > 1 - 1e-7:
                if nz > 0 and z0 > t - TOL:
                    tops.append(face)
                elif not (nz < 0 and z1 < TOL) and not _circle(face.outer_wire()):
                    raise pocket
            elif abs(nz) > 1e-6 or not full:
                raise pocket
        elif face.geom_type in (b.GeomType.CYLINDER, b.GeomType.CONE):
            cone = face.geom_type == b.GeomType.CONE
            surface = _surface(face)
            axis = (surface.Cone() if cone else surface.Cylinder()).Axis()
            if abs(axis.Direction().Z()) < 1 - 1e-7:
                raise ValueError("not one flat profile: a curved face or a hole runs across the thickness")
            radius = max(e.radius for e in face.edges() if e.geom_type == b.GeomType.CIRCLE) if cone \
                else surface.Cylinder().Radius()
            if cone or _concave(face):
                key = (round(axis.Location().X(), 4), round(axis.Location().Y(), 4),
                       cone, round(radius, 4), round(z0, 4), round(z1, 4))
                rounds[key] = rounds.get(key, 0) + _sweep(face)
            elif not full:
                raise pocket
        else:
            walls.append((face, full))
    for face, full in walls:  # extruded splines and the like: upright everywhere
        if not full or any(abs(face.normal_at(face.position_at(u, v)).Z) > 1e-6
                           for u in (0.1, 0.5, 0.9) for v in (0.1, 0.5, 0.9)):
            raise ValueError("not one flat profile: a curved face is not square to the plate")
    if not tops:
        raise ValueError("not one flat profile: there is no flat face on this side")

    holes = {}
    for (x, y, cone, r, z0, z1), sweep in rounds.items():
        if sweep > 2 * math.pi - 1e-4:
            holes.setdefault((x, y), []).append((r, z0, z1, cone))
        elif cone or z0 > TOL or z1 < t - TOL:
            raise pocket
    through, ops = [], []
    for (x, y), found in sorted(holes.items()):
        reach = 0
        for _, z0, z1, _ in sorted(found, key=lambda s: s[1]):
            if z0 < reach + 1e-3:
                reach = max(reach, z1)
        cylinders = [s for s in found if not s[3]]
        if not cylinders:
            raise ValueError("not one flat profile: a countersink has no hole")
        bore = min(s[0] for s in cylinders)
        open_ = reach > t - 1e-3
        if open_:
            through.append((x, y, bore))
        # a bore may step down more than once: each narrower step belongs to the face that the wider one before it is on
        sides = {}
        for side in ("top", "bottom"):
            edge, last = t if side == "top" else 0, math.inf
            for step in sorted(found, key=lambda s: -s[2] if side == "top" else s[1]):
                meets = abs((step[2] if side == "top" else step[1]) - edge) < 1e-3
                if meets and bore < step[0] < last and not step[3]:  # no cone
                    sides.setdefault(step, side)
                    edge, last = step[1] if side == "top" else step[2], step[0]
        for step in found:
            r, z0, z1, cone = step
            top, bottom = z1 > t - 1e-3, z0 < 1e-3
            if not open_ and r == bore and not cone:
                top = any(s[2] > t - 1e-3 for s in found)
                kind, depth = "blind hole", t - z0 if top else z1
            elif r > bore and (top or bottom or step in sides):
                top = top or sides.get(step) == "top"
                kind, depth = "countersink" if cone else "counterbore", t - z0 if top else z1
            elif r == bore or (cone and not open_):
                continue  # the bore itself, or a drill point
            else:
                raise pocket
            ops.append((kind, (x, y), 2 * r, depth, "top" if top else "bottom"))

    face = max(tops, key=lambda f: f.area)
    inner = []
    for wire in face.inner_wires():
        found = _circle(wire)
        if not found or (round(found[0].X, 4), round(found[0].Y, 4)) not in holes:
            inner.append(wire)
    level = face.bounding_box().min.Z
    inner += [b.Wire(b.Edge.make_circle(r, b.Plane(origin=(x, y, level)))) for x, y, r in through]
    return b.Face(face.outer_wire(), inner).moved(b.Location((0, 0, -level))), ops


def _plate(shape):
    """(flat face, second operations on it, thickness)."""
    solid = _solid(shape)
    flats = solid.faces().filter_by(b.GeomType.PLANE)
    if not flats:
        raise ValueError("not one flat profile: it has no flat face")
    # only the biggest faces: a bracket is also a prism along its side, and that is not a plate
    largest = max(f.area for f in flats)
    error = None
    for found in (f for f in flats if f.area > largest * (1 - 1e-6)):
        up = found.normal_at()
        try:
            face, ops = _across(solid, up)
            break
        except ValueError as e:
            error = error or e
    else:
        raise error
    if sum(o[4] == "bottom" for o in ops) > sum(o[4] == "top" for o in ops):
        up = -up
        face, ops = _across(solid, up)
    # one short line from each center, carried through the same turn and shift as the face
    points = [b.Edge.make_line((x, y, 0), (x + 1, y, 0)) for _, (x, y), *_ in ops]
    flat, points = _layout(face, points)
    ops = [(o[0], (p.position_at(0).X, p.position_at(0).Y), *o[2:]) for o, p in zip(ops, points)]
    thick = _move(solid, _frame((0, 0, 0), b.Plane(origin=(0, 0, 0), z_dir=up).x_dir, up)).bounding_box().size.Z
    return flat, sorted(ops, key=lambda o: (o[4], o[0], round(o[1][0], 3), round(o[1][1], 3))), thick


def flat_of(shape):
    """The profile of a flat plate, laid on XY with its longest side along X, lower left corner at the origin."""
    return _plate(shape)[0]


def second_operations(shape):
    """[(kind, (x, y) on the flat, diameter, depth, "top" | "bottom")] for counterbores, countersinks, blind holes."""
    return _plate(shape)[1]


def _round_cuts(faces, place, t):
    """Holes with a countersink, counterbore or blind bottom in the unfolded sides.

    {(face, center): (bore radius, or 0 when not through; center; marks; volume they take beyond the bore)}
    """
    found = {}
    for f in faces:
        if f.geom_type == b.GeomType.CYLINDER and _concave(f):
            axis, radius = _surface(f).Cylinder().Axis(), _surface(f).Cylinder().Radius()
        elif f.geom_type == b.GeomType.CONE:
            axis = _surface(f).Cone().Axis()
            radius = max(e.radius for e in f.edges() if e.geom_type == b.GeomType.CIRCLE)
        else:
            continue
        way, at = b.Vector(axis.Direction()), b.Vector(axis.Location())
        for i in place:
            n, p = faces[i].normal_at(), faces[i].position_at(0.5, 0.5)
            if abs(way.dot(n)) < 1 - 1e-7:
                continue
            c = at + way * ((p - at).dot(n) / way.dot(n))
            deep = [(p - v.center()).dot(n) for v in f.vertices()]
            if min(deep) > -TOL and max(deep) < t + TOL and b.Face(faces[i].outer_wire()).is_inside(c):
                key = i, tuple(round(v, 3) for v in c)
                found.setdefault(key, (c, []))[1].append(
                    (radius, min(deep), max(deep), f.geom_type == b.GeomType.CONE))
                break
    cuts = {}
    for key, (c, stack) in found.items():
        reach = 0
        for _, z0, z1, _ in sorted(stack, key=lambda s: s[1]):
            if z0 < reach + 1e-3:
                reach = max(reach, z1)
        bore = min((r for r, *_, cone in stack if not cone), default=0) if reach > t - 1e-3 else 0
        marks = [("countersink" if cone else "counterbore" if bore else "blind hole", 2 * r, z1 - z0,
                  "top" if z0 < 1e-3 else "bottom") for r, z0, z1, cone in stack
                 if (r > bore + 1e-4 if bore else not cone)]
        if marks:
            extra = sum(math.pi * (z1 - z0) * ((r * r + r * bore + bore * bore) / 3 - bore * bore if cone
                                               else r * r - bore * bore)
                        for r, z0, z1, cone in stack if (r > bore + 1e-4 if bore else not cone))
            cuts[key] = bore, c, marks, extra
    return cuts


def _walk(solid, start, k):
    """Unfold the sheet surface that `start` is part of: (face, bend edges, [(angle, way)], thickness)."""
    faces = list(solid.faces())
    numbers = submap(solid.wrapped, Kind.TopAbs_EDGE)
    sides = [[numbers.FindIndex(e.wrapped) for e in f.edges()] for f in faces]
    edges = {numbers.FindIndex(e.wrapped): e for e in solid.edges()
             if not BRep_Tool.Degenerated_s(e.wrapped)}
    around = {}
    for i, found in enumerate(sides):
        for n in found:
            around.setdefault(n, set()).add(i)

    n0, p0 = faces[start].normal_at(), faces[start].position_at(0.5, 0.5)
    # the thickness: the nearest face that looks the other way from behind the start face
    # the floor of a blind hole or a counterbore is not the other side: its round rim meets the wall of a hole
    def floor(i):
        rim = [edges.get(numbers.FindIndex(e.wrapped)) for e in faces[i].outer_wire().edges()]
        return all(e is not None and e.geom_type == b.GeomType.CIRCLE for e in rim) and all(
            faces[j].geom_type == b.GeomType.CYLINDER and _concave(faces[j])
            for e in rim for j in around[numbers.FindIndex(e.wrapped)] - {i})

    behind = [d for i, f in enumerate(faces) if f.geom_type == b.GeomType.PLANE and f.normal_at().dot(n0) < -1 + 1e-7
              and (d := (p0 - f.position_at(0.5, 0.5)).dot(n0)) > TOL and not floor(i)]
    if not behind:
        raise ValueError("neither flat nor bent sheet: its largest face has no other side")
    t = min(behind)
    cylinders = [(i, _surface(f).Cylinder()) for i, f in enumerate(faces) if f.geom_type == b.GeomType.CYLINDER]
    along = next((e.position_at(1) - e.position_at(0) for e in faces[start].edges()
                  if e.geom_type == b.GeomType.LINE), b.Plane(origin=(0, 0, 0), z_dir=n0).x_dir)
    place = {start: _frame(p0, along, n0)}
    developed, bends, todo = {}, [], [start]
    while todo:
        i = todo.pop(0)
        normal = faces[i].normal_at()
        for n in sides[i]:
            edge = edges.get(n)
            if edge is None or edge.geom_type != b.GeomType.LINE:
                continue
            for c in around[n] - {i}:
                face = faces[c]
                if c in developed or face.geom_type != b.GeomType.CYLINDER:
                    continue
                cylinder = _surface(face).Cylinder()
                radius, center = cylinder.Radius(), b.Vector(cylinder.Axis().Location())
                axis = b.Vector(cylinder.Axis().Direction())
                first = edge.position_at(0)
                if abs(axis.dot(normal)) > 1e-7 or abs(abs((first - center).dot(normal)) - radius) > TOL \
                        or abs((edge.position_at(1) - first).normalized().dot(axis)) < 1 - 1e-7:
                    continue
                way = "up" if _concave(face) else "down"
                inside = radius if way == "up" else radius - t
                other = radius + t if way == "up" else radius - t
                if not any(abs(s.Radius() - other) < 1e-4 and abs(b.Vector(s.Axis().Direction()).dot(axis)) > 1 - 1e-7
                           and (b.Vector(s.Axis().Location()) - center).cross(axis).length < 1e-4
                           for _, s in cylinders):
                    raise ValueError("not constant thickness: a bend has no matching face on the other side")
                # the far tangent line, and the face beyond it
                far = [(edges[m], j) for m in sides[c] if m != n and m in edges
                       and edges[m].geom_type == b.GeomType.LINE
                       and abs((edges[m].position_at(1) - edges[m].position_at(0)).normalized().dot(axis)) > 1 - 1e-7
                       for j in around[m] - {c}
                       if faces[j].geom_type == b.GeomType.PLANE
                       and abs(abs((edges[m].position_at(0) - center).dot(faces[j].normal_at())) - radius) < TOL]
                if not far:
                    raise ValueError("a bend does not end in a flat face")

                def radial(p, center=center, axis=axis):
                    d = p - center
                    return d - axis * d.dot(axis)

                out = normal.cross(axis).normalized()
                if (face.center() - first).dot(out) < 0:
                    out = -out
                v1 = radial(first)
                if axis.cross(v1).dot(out) < 0:
                    axis = -axis
                v2 = far[0][0].position_at(0) - center
                v2 = v2 - axis * v2.dot(axis)
                angle = math.atan2(axis.dot(v1.cross(v2)), v1.dot(v2)) % (2 * math.pi)
                allowance = angle * (inside + k * t)

                def develop(p, center=center, axis=axis, v1=v1, out=out, angle=angle, allowance=allowance, at=place[i]):
                    d = p - center
                    s = d.dot(axis)
                    r = d - axis * s
                    turn = math.atan2(axis.dot(v1.cross(r)), v1.dot(r))
                    if turn < -1e-4:
                        turn += 2 * math.pi
                    q = center + v1 + axis * s + out * (allowance * turn / angle)
                    return b.Vector(gp_Pnt(*q).Transformed(at))

                developed[c] = develop, axis, center
                shift, turn = gp_Trsf(), gp_Trsf()
                shift.SetTranslation(gp_Vec(*(out * allowance)))
                turn.SetRotation(gp_Ax1(gp_Pnt(*center), gp_Dir(*axis)), -angle)
                there = place[i].Multiplied(shift).Multiplied(turn)
                for _, j in far:
                    if j not in place:
                        place[j] = there
                        todo.append(j)
                    else:
                        for p in (gp_Pnt(0, 0, 0), gp_Pnt(1000, 0, 0), gp_Pnt(0, 1000, 0)):
                            if p.Transformed(place[j]).Distance(p.Transformed(there)) > 1e-3:
                                raise ValueError("the bends make a closed loop, which cannot be laid flat")
                spots = [(b.Vector(v) - center).dot(axis) for v in face.vertices()]
                middle = center + _turned(v1, axis, angle / 2)
                bends.append((b.Edge.make_line(develop(middle + axis * min(spots)), develop(middle + axis * max(spots))),
                              math.degrees(angle), way, inside))

    sheet = set(place) | set(developed)
    volume = sum(faces[i].area * t for i in place)
    for c in developed:
        face = faces[c]
        radius = _surface(face).Cylinder().Radius()
        volume += face.area * t * (radius + (t if _concave(face) else -t) / 2) / radius
    cuts = _round_cuts(faces, place, t)
    for (i, spot), (bore, _, _, extra) in cuts.items():
        mouth = max((e.radius for e in faces[i].edges() if e.geom_type == b.GeomType.CIRCLE
                     and tuple(round(v, 3) for v in e.arc_center) == spot), default=0)
        volume += math.pi * (mouth ** 2 - bore ** 2) * t - extra
    # shortcut: a volume test stands in for checking thickness face by face
    if developed and abs(volume - solid.volume) > 0.005 * solid.volume:
        raise ValueError("not a bent sheet of constant thickness: parts of it are not on the unfolded sheet")

    marks = [(kind, b.Edge.make_line(at := b.Vector(gp_Pnt(*c).Transformed(place[i])), at + b.Vector(1, 0, 0)),
              *rest) for (i, _), (_, c, found, _) in cuts.items() for kind, *rest in found]
    outline = []
    for n, edge in edges.items():
        on = around.get(n, set()) & sheet
        if len(on) != 1:
            continue
        i = on.pop()
        if i in place:
            if edge.geom_type == b.GeomType.CIRCLE:
                middle = edge.arc_center
                cut = cuts.get((i, tuple(round(v, 3) for v in middle)))
                if cut and not cut[0]:
                    continue  # a blind hole is not cut out
                if cut and edge.radius > cut[0] + 1e-4:  # the mouth of a countersink: cut the bore only
                    shrink = gp_Trsf()
                    shrink.SetScale(gp_Pnt(*middle), cut[0] / edge.radius)
                    edge = _move(edge, shrink)
            outline.append(_move(edge, place[i]))
            continue
        develop, axis, center = developed[i]
        straight = edge.geom_type == b.GeomType.LINE and abs(
            (edge.position_at(1) - edge.position_at(0)).normalized().dot(axis)) > 1 - 1e-7
        if edge.geom_type == b.GeomType.CIRCLE:
            circle = BRepAdaptor_Curve(edge.wrapped).Circle()
            straight = abs(b.Vector(circle.Axis().Direction()).dot(axis)) > 1 - 1e-7 \
                and (edge.arc_center - center).cross(axis).length < 1e-4
        points = [develop(edge.position_at(u / (1 if straight else 32))) for u in range(2 if straight else 33)]
        outline.append(b.Edge.make_line(*points) if straight else b.Edge.make_spline(points))
    return outline, bends, t, marks


def _turned(vector, axis, angle):
    return vector * math.cos(angle) + axis.cross(vector) * math.sin(angle)


def _unfold(shape, k):
    solid = _solid(shape)
    faces = list(solid.faces())
    flats = [i for i, f in enumerate(faces) if f.geom_type == b.GeomType.PLANE]
    if not flats:
        raise ValueError("neither flat nor bent sheet: it has no flat face")
    start = max(flats, key=lambda i: round(faces[i].area, 3))
    outline, bends, t, marks = _walk(solid, start, k)
    if not bends:
        face, _, t = _plate(solid)
        return face, [], t
    if sum(way == "down" for *_, way, _ in bends) * 2 > len(bends):  # a shop would rather bend up
        normal, point = faces[start].normal_at(), faces[start].position_at(0.5, 0.5)
        behind = [i for i in flats if faces[i].normal_at().dot(normal) < -1 + 1e-7
                  and abs((faces[i].position_at(0.5, 0.5) - point).dot(normal) + t) < 1e-4]
        outline, bends, t, marks = _walk(solid, max(behind, key=lambda i: faces[i].area), k)
    wires = sorted(b.Wire.combine(outline, tol=1e-4), key=lambda w: -w.bounding_box().diagonal)
    if not all(w.is_closed for w in wires):
        raise ValueError("the flat pattern does not close up: this is not a plain bent sheet")
    face, lines = _layout(b.Face(wires[0], wires[1:]), [line for line, *_ in bends] + [m[1] for m in marks])
    # carried on the face, for write_dxf
    face.marks = [(kind, (p.position_at(0).X, p.position_at(0).Y), *rest)
                  for (kind, _, *rest), p in zip(marks, lines[len(bends):])]
    found = sorted(((line, angle, way, radius) for line, (_, angle, way, radius) in zip(lines, bends)),
                   key=lambda f: (round(f[0].center().X, 3), round(f[0].center().Y, 3)))
    face.bend_radii = [f[3] for f in found]  # the inside radius of each bend, in their order
    return face, [f[:3] for f in found], t


def unfold(shape, k=0.44):
    """(flat face, [(bend center line, angle in degrees, "up" | "down" from the top of the flat)]).

    Edges that lie on a bend zone and are neither along nor around its axis (relief notches cut askew,
    holes that cross a bend) are developed approximately, as splines through 33 points.
    """
    face, bends, _ = _unfold(shape, k)
    return face, bends


def _point(v):
    return round(v.X, 6) + 0.0, round(v.Y, 6) + 0.0


def _bulge(edge, start, end):
    """DXF bulge of an arc from start to end: tan of a quarter of its sweep, positive counterclockwise."""
    if edge.geom_type != b.GeomType.CIRCLE:
        return 0.0
    mid = edge.position_at(0.5)
    chord, off = end - start, mid - (start + end) * 0.5
    bulge = 2 * off.length / chord.length
    return bulge if off.X * chord.Y - off.Y * chord.X > 0 else -bulge


def _spline(msp, edge, attributes):
    curve = BRepAdaptor_Curve(TopoDS.Edge(BRepBuilderAPI_NurbsConvert(edge.wrapped).Shape()))
    spline = curve.BSpline().Copy()
    spline.Segment(curve.FirstParameter(), curve.LastParameter())
    if spline.IsPeriodic():
        spline.SetNotPeriodic()
    entity = msp.add_spline(degree=spline.Degree(), dxfattribs=attributes)
    poles = range(1, spline.NbPoles() + 1)
    entity.control_points = [(spline.Pole(i).X(), spline.Pole(i).Y(), 0) for i in poles]
    entity.knots = [spline.Knot(i) for i in range(1, spline.NbKnots() + 1) for _ in range(spline.Multiplicity(i))]
    if spline.IsRational():
        entity.weights = [spline.Weight(i) for i in poles]


def _cut(msp, wire):
    attributes = {"layer": "CUT"}
    circle = _circle(wire)
    if circle:
        msp.add_circle(_point(circle[0]), circle[1], dxfattribs=attributes)
        return
    left = list(wire.edges())
    first = left.pop(0)
    chain = [(first, first.position_at(0), first.position_at(1))]
    while left:
        end = chain[-1][2]
        i, flip = min(((i, flip) for i in range(len(left)) for flip in (0, 1)),
                      key=lambda c: (left[c[0]].position_at(c[1]) - end).length)
        edge = left.pop(i)
        chain.append((edge, edge.position_at(flip), edge.position_at(1 - flip)))
    if all(e.geom_type in (b.GeomType.LINE, b.GeomType.CIRCLE) for e, *_ in chain):
        msp.add_lwpolyline([(*_point(a), _bulge(e, a, c)) for e, a, c in chain],
                           format="xyb", close=True, dxfattribs=attributes)
        return
    for edge, start, end in chain:
        if edge.geom_type == b.GeomType.LINE:
            msp.add_line(_point(start), _point(end), dxfattribs=attributes)
        elif edge.geom_type == b.GeomType.CIRCLE:
            if _bulge(edge, start, end) < 0:
                start, end = end, start
            center = edge.arc_center
            angles = [math.degrees(math.atan2(p.Y - center.Y, p.X - center.X)) for p in (start, end)]
            msp.add_arc(_point(center), edge.radius, *angles, dxfattribs=attributes)
        else:
            _spline(msp, edge, attributes)


@contextmanager
def _drawing(path):
    """DXF R2010 in millimeters: R12 has no splines and no units. Layers CUT, BEND (dashed) and MARK."""
    fixed = ezdxf.options.write_fixed_meta_data_for_testing
    ezdxf.options.write_fixed_meta_data_for_testing = True  # no dates or random ids: same part, same file
    try:
        doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        doc.header["$MEASUREMENT"] = 1
        doc.linetypes.add("DASHED", pattern=[9.0, 6.0, -3.0])
        for name, color, line in (("CUT", 7, "Continuous"), ("BEND", 5, "DASHED"), ("MARK", 1, "Continuous")):
            doc.layers.add(name, color=color, linetype=line)
        yield doc
        doc.saveas(path)
    finally:
        ezdxf.options.write_fixed_meta_data_for_testing = fixed


def _note(msp, words, at, layer, height=3):
    return msp.add_text(words, height=height, dxfattribs={"layer": layer, "insert": at})


def _draw(msp, face, bends, marks):
    for wire in [face.outer_wire(), *face.inner_wires()]:
        _cut(msp, wire)
    for line, angle, way in bends:
        msp.add_line(_point(line.position_at(0)), _point(line.position_at(1)), dxfattribs={"layer": "BEND"})
        _note(msp, f"{way.upper()} {angle:g}", _point(line.position_at(0.5)), "BEND")
    for kind, (x, y), diameter, depth, side in marks:
        msp.add_circle((x, y), diameter / 2, dxfattribs={"layer": "MARK"})
        words = f"{kind} D{round(diameter, 3):g} depth {round(depth, 3):g} {side}"
        _note(msp, words, (x + diameter / 2 + 1, y), "MARK")


def write_dxf(path, face, bends=(), marks=(), text=None):
    """One flat pattern, as `_drawing` describes it."""
    with _drawing(path) as doc:
        msp = doc.modelspace()
        _draw(msp, face, bends, [*marks, *getattr(face, "marks", ())])
        if text:
            _note(msp, text, (0, -6), "MARK")


def write_sheet(path, sheet, pieces):
    """One sheet of (width, height) with [(face, bends, marks, text, angle, x, y)] on it, and layer SHEET."""
    with _drawing(path) as doc:
        doc.layers.add("SHEET", color=3, linetype="Continuous")
        msp = doc.modelspace()
        width, height = sheet
        msp.add_lwpolyline([(0, 0), (width, 0), (width, height), (0, height)], close=True,
                           dxfattribs={"layer": "SHEET"})
        for face, bends, marks, text, angle, x, y in pieces:
            at = b.Location((x, y, 0), (0, 0, angle))
            c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            turned = [(kind, (x + c * u - s * v, y + s * u + c * v), *rest)
                      for kind, (u, v), *rest in [*marks, *getattr(face, "marks", ())]]
            placed = face.moved(at)
            _draw(msp, placed, [(line.moved(at), *rest) for line, *rest in bends], turned)
            if text:
                box = placed.bounding_box()
                size = min(3, box.size.Y / 3, box.size.X / len(text))
                note = _note(msp, text, (0, 0), "MARK", size)
                note.set_placement(_point(box.center()), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)


def _tube(solid):
    """{section, wall, length, ends} of a square, rectangular or round tube, else None."""
    ways = []  # [direction, total length of straight edges or cylinder length]
    for edge in solid.edges():
        if edge.geom_type == b.GeomType.LINE:
            way = (edge.position_at(1) - edge.position_at(0)).normalized()
            for found in ways:
                if abs(way.dot(found[0])) > 1 - 1e-6:
                    found[1] += edge.length
                    break
            else:
                ways.append([way, edge.length])
    for face in solid.faces().filter_by(b.GeomType.CYLINDER):
        cylinder = _surface(face).Cylinder()
        ways.append([b.Vector(cylinder.Axis().Direction()), face.area / cylinder.Radius()])
    if not ways:
        return None
    axis = max(ways, key=lambda w: w[1])[0]
    flats = solid.faces().filter_by(b.GeomType.PLANE)
    sides = [f for f in flats if abs(f.normal_at().dot(axis)) < 1e-6]
    up = max(sides, key=lambda f: f.area).normal_at() if sides else b.Plane(origin=(0, 0, 0), z_dir=axis).x_dir
    local = _move(solid, _frame((0, 0, 0), axis, up))
    size, middle = local.bounding_box().size, local.bounding_box().center()
    if size.X <= max(size.Y, size.Z) + TOL:
        return None

    walls = []
    for way, at, half in ((1, middle.Y, size.Y / 2), (2, middle.Z, size.Z / 2)):
        offsets = {1: {}, -1: {}}  # distance from the middle -> area, so that a slot's sides are not the wall
        for face in local.faces().filter_by(b.GeomType.PLANE):
            n = tuple(face.normal_at())
            if abs(n[way]) > 1 - 1e-6:
                offset = tuple(face.center())[way] - at
                if abs(offset) > TOL:
                    side, key = offsets[1 if offset > 0 else -1], round(abs(offset), 3)
                    side[key] = side.get(key, 0) + face.area
        for found in offsets.values():
            inner = [o for o in found if o < half - 1e-3]
            if inner:
                walls.append(half - max(inner, key=found.get))
    if not (len(walls) == 4 and max(walls) - min(walls) < 1e-2):
        radii = {round(_surface(f).Cylinder().Radius(), 3) for f in local.faces().filter_by(b.GeomType.CYLINDER)
                 if abs(_surface(f).Cylinder().Axis().Direction().X()) > 1 - 1e-6}
        round_ = abs(size.Y - size.Z) < 1e-3 and not walls and round(size.Y / 2, 3) in radii
        inner = [r for r in radii if r < size.Y / 2 - 1e-3]
        if not (round_ and inner) or any(_outward(f) and _surface(f).Cylinder().Radius() < size.Y / 2 - 1e-3
                                         for f in local.faces().filter_by(b.GeomType.CYLINDER)):  # a turned part with steps
            return None
        walls, section = [size.Y / 2 - max(inner)], [round(size.Y, 1)]
    else:
        section = sorted([round(size.Y, 1), round(size.Z, 1)], reverse=True)
    ends, normals = [], []
    for sign in (-1, 1):
        cuts = [f for f in local.faces().filter_by(b.GeomType.PLANE) if f.normal_at().X * sign > 0.05]
        if not cuts:
            ends.append("coped")
            continue
        normals.append(max(cuts, key=lambda f: f.area).normal_at())
        ends.append(round(math.degrees(math.acos(min(1.0, abs(normals[-1].X)))), 1) + 0.0)
    ends.sort(key=lambda e: (isinstance(e, str), str(e) if isinstance(e, str) else e))
    # two miters cut parallel to each other, or as mirror images: different parts
    if len(normals) == 2 and max(abs(n.X) for n in normals) < 1 - 1e-6 and (normals[0] + normals[1]).length > 1e-3:
        ends.append("mirrored")
    return {"section": section + [round(walls[0], 2)], "wall": round(walls[0], 2),
            "length": round(size.X, 1), "ends": ends}


def _outward(face):
    """Does a cylinder face away from its axis, as that of a shaft and not of a hole?"""
    axis, point = _surface(face).Cylinder().Axis(), face.position_at(0.5, 0.5)
    away = point - b.Vector(axis.Location())
    way = b.Vector(axis.Direction())
    return (away - way * away.dot(way)).dot(face.normal_at(0.5, 0.5)) > 0


def _around(shape):
    """The sizes of the box around a part as it is modeled, or turned where that box is clearly smaller."""
    def sizes(placed):
        return tuple(placed.bounding_box().size)

    plane = shape.oriented_bounding_box().plane  # its own sizes are rough: made from the mesh, with some air
    own, turned = sizes(shape), sizes(_move(shape, _frame(plane.origin, plane.x_dir, plane.z_dir)))
    return sorted((round(v, 1) for v in (turned if math.prod(turned) < 0.9 * math.prod(own) else own)), reverse=True)


def _size(process, shape, k=0.44):
    """What a cut list says about one part."""
    if not any(word in process.lower() for word in ("print", "cots", "buy", "bought", "purchase")):
        if len(shape.solids()) == 1:
            solid = shape.solids()[0]
            tube = _tube(solid)
            if tube:
                return tube
            try:
                face, bends, t = _unfold(solid, k)
                size = face.bounding_box().size
                if not bends and t > size.Y:  # a bar or a spacer, not a plate
                    raise ValueError("not a plate")
                row = {"section": [round(t, 2)], "thickness": round(t, 2),
                       "flat": [round(size.X, 1), round(size.Y, 1)]}
                return {**row, "bends": len(bends)} if bends else row
            except ValueError:
                pass
    return {"section": [], "size": _around(shape)}


def cut_list(parts):
    """Rows for [(label, process, material name, shape[, K factor])]: equal label and size count together."""
    rows = {}
    for label, process, material, shape, *k in parts:
        row = {"label": label, "process": process, "material": material, **_size(process, shape, *k)}
        key = (process, material, row["section"], label, repr(row))
        rows.setdefault(repr(key), (key, {**row, "count": 0}))[1]["count"] += 1
    return [row for _, row in sorted(rows.values(), key=lambda r: r[0])]
