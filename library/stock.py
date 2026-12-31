"""Plates and tubes that a shop can cut. Millimeters and degrees.

Outlines are one Face or Sketch in the XY plane. Tubes run along +Z from z = 0, centered on the Z axis, with
width along X and height along Y: "right" is +X, "left" -X, "top" +Y, "bottom" -Y. Cut a tube (holes, miter,
cope) before you move it.
"""
from math import atan2, ceil, cos, dist, radians, sin, sqrt, tan

from build123d import *
from scipy.spatial import Delaunay

SIDES = {"right": (1, 0), "left": (-1, 0), "top": (0, 1), "bottom": (0, -1)}


def need(ok, message):
    if not ok:
        raise ValueError(message)


def one_face(outline):
    faces = outline.faces()
    need(len(faces) == 1, f"The outline has {len(faces)} faces; pass one connected face.")
    return faces[0]


def offset_wire(wire, amount, kind, message):
    try:
        made = wire.offset_2d(amount, kind=kind)
        made = made if isinstance(made, Wire) else Wire([made])
        # OCC can return an inside-out loop instead of failing when the offset eats the whole shape
        grew = Face(made).area - Face(wire).area
        need(grew * amount > 0 and wire.distance_to(made) > abs(amount) - 1e-4, message)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError(message) from error
    return made


def rounded(outline, tool):
    """The outline with every inside corner rounded to a radius of tool / 2 or more, tool in mm.

    A cutout must be wider than the tool (a round hole may be its size). A blind notch in a cutout that is
    narrower than the tool is filled in.
    """
    need(tool > 0, "The tool diameter must be more than 0.")
    face, r = one_face(outline), tool / 2
    notch = f"The {tool:g} mm tool does not fit into the outline; use a smaller tool or widen its notches."
    outer = offset_wire(face.outer_wire(), r, Kind.INTERSECTION, notch)
    result = Face(offset_wire(outer, -r, Kind.ARC, notch))
    holes = []
    for wire in face.inner_wires():
        edges = wire.edges()
        circle = all(e.geom_type == GeomType.CIRCLE and e.radius > r - 1e-6
                     and dist(e.arc_center, edges[0].arc_center) < 1e-6 for e in edges)
        if circle:
            holes.append(Face(wire))
            continue
        at = wire.center()
        narrow = (f"The {tool:g} mm tool does not fit through the cutout at ({at.X:.1f}, {at.Y:.1f}); "
                  "use a smaller tool or widen it.")
        core = offset_wire(wire, -r, Kind.INTERSECTION, narrow)
        holes.append(Face(offset_wire(core, r, Kind.ARC, narrow)))
    return one_face(result - holes) if holes else result


def pockets(outline, points, rib, corner, pads, least):
    """The outline less one rounded pocket in each triangle of the points. pads: (x, y, radius) kept solid."""
    face = one_face(outline)
    edge = rib + corner
    tight = "The rib and corner leave no room for pockets; make them smaller."
    inner = Face(offset_wire(face.outer_wire(), -edge, Kind.ARC, tight))
    # what a pocket core must avoid, as (x, y, reach, shape); each is applied only to the triangles it reaches
    avoid = [(x, y, r + corner, Face(Wire.make_circle(r + corner, Plane((x, y, 0))))) for x, y, r in pads]
    for wire in face.inner_wires():
        box, first = wire.bounding_box(), wire.edges()[0]
        x, y = box.center().X, box.center().Y
        size = first.radius if len(wire.edges()) == 1 and first.geom_type == GeomType.CIRCLE else box.diagonal / 2
        if not any(dist((x, y), (px, py)) + size + rib <= r for px, py, r in pads):
            grown = Face(offset_wire(wire, edge, Kind.ARC, tight))
            avoid.append((x, y, size + edge, grown))
    made = []
    for simplex in Delaunay(points).simplices:
        a, b, c = corners = [points[i] for i in simplex]
        sides = dist(b, c), dist(c, a), dist(a, b)
        twice_area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
        scale = 1 - (rib / 2 + corner) * sum(sides) / twice_area if twice_area > 1e-9 else 0
        if scale <= 0:
            continue
        # a triangle offset inward is the same triangle shrunk about its incenter
        cx, cy = (sum(s * p[i] for s, p in zip(sides, corners)) / sum(sides) for i in (0, 1))
        small = [(cx + (x - cx) * scale, cy + (y - cy) * scale) for x, y in corners]
        core = Face(Wire.make_polygon([(x, y, 0) for x, y in small]))
        # the boolean with the border is slow, so only triangles that cross or leave it get one
        outside = inner.distance_to(Vertex(*small[0], 0)) > 1e-6
        if outside or core.outer_wire().distance_to(inner.outer_wire()) < 1e-6:
            core = core & inner
        reach = max(dist((cx, cy), p) for p in small)
        near = [shape for x, y, r, shape in avoid if dist((x, y), (cx, cy)) < reach + r]
        if core is not None and near:
            core -= near
        for part in core.faces() if core is not None else []:
            # a pocket around an island would cut it loose, so that triangle stays solid
            if part.area < 1e-3 or part.inner_wires():
                continue
            # growing a convex-cornered core cannot fail the way shrinking can, so skip the checks
            pocket = Face(part.outer_wire().offset_2d(corner))
            if pocket.area >= least:
                made.append(pocket.outer_wire())
    # pockets never touch each other or the border, so they are plain holes: no boolean needed
    return Face(face.outer_wire(), face.inner_wires() + made)


def check_pockets(rib, corner):
    need(rib > 0 and corner > 0, "The rib width and corner radius must be more than 0.")


def truss(outline, nodes, rib, corner, pads=None, least=50):
    """The outline with triangular pockets between the nodes. Lengths in mm, `least` in mm2.

    nodes: (x, y) or (x, y, pad_radius), usually hole centers; `pads` is the radius for those without one
    (default: rib). Ribs of width `rib` follow a Delaunay triangulation of the nodes and points on the outline.
    """
    check_pockets(rib, corner)
    face = one_face(outline)
    zones = [(n[0], n[1], n[2] if len(n) > 2 else rib if pads is None else pads) for n in nodes]
    spacing = sqrt(2 * face.area / max(len(zones), 4))
    points = [(x, y) for x, y, _ in zones]
    for side in face.outer_wire().edges():
        count = max(1, ceil(side.length / spacing))
        points += [(p.X, p.Y) for p in (side @ (i / count) for i in range(count + 1))]
    unique = list({(round(x, 4), round(y, 4)): (x, y) for x, y in points}.values())
    return pockets(face, unique, rib, corner, zones, least)


def isogrid(outline, side, rib, corner, keep=(), least=50):
    """The outline with a grid of equilateral pockets of `side` mm. keep: (x, y, radius) zones left solid."""
    check_pockets(rib, corner)
    need(side > 0, "The grid side must be more than 0.")
    face = one_face(outline)
    box, h = face.bounding_box(), side * sqrt(3) / 2
    points = [(box.min.X + (i - 1 + (j % 2) / 2) * side, box.min.Y + (j - 1) * h)
              for j in range(ceil(box.size.Y / h) + 3) for i in range(ceil(box.size.X / side) + 3)]
    return pockets(face, points, rib, corner, list(keep), least)


def plate(outline, thickness):
    """The outline extruded to +Z by `thickness` mm."""
    need(thickness > 0, "The plate thickness must be more than 0.")
    return extrude(outline, thickness, dir=(0, 0, 1))


def gusset(points, hole, thickness=None, margin=8):
    """A joint plate around holes at `points`, `margin` mm of material outside each hole.

    hole: one diameter, or one for each point, in mm. Without a thickness the result is the flat outline.
    """
    sizes = [hole] * len(points) if isinstance(hole, (int, float)) else list(hole)
    need(points and len(sizes) == len(points), "Give one hole diameter, or one for each point.")
    need(min(sizes) > 0 and margin > 0, "Hole diameters and the margin must be more than 0.")
    rings = [Pos(p[0], p[1]) * Circle(d / 2 + margin) for p, d in zip(points, sizes)]
    face = make_face(make_hull([e for ring in rings for e in ring.edges()]).edges())
    face -= [Pos(p[0], p[1]) * Circle(d / 2) for p, d in zip(points, sizes)]
    return face if thickness is None else plate(face, thickness)


def section(width, height, wall, length):
    need(min(width, height, wall, length) > 0, "Width, height, wall and length must be more than 0.")
    need(2 * wall < min(width, height), "The wall must be less than half of the width and of the height.")


def box_tube(width, height, wall, length, corner=None):
    """A rectangular tube. corner: outside corner radius in mm, default 1.5 x wall (steel); 0 is sharp.

    The inside radius is corner - wall, or sharp if that is not positive.
    """
    section(width, height, wall, length)
    corner = 1.5 * wall if corner is None else corner
    need(0 <= corner < min(width, height) / 2, "The corner radius must be from 0 to less than half of the side.")

    def loop(w, h, r):
        return RectangleRounded(w, h, r) if r > 1e-9 else Rectangle(w, h)

    return extrude(loop(width, height, corner) - loop(width - 2 * wall, height - 2 * wall, corner - wall), length)


def round_tube(diameter, wall, length):
    """A round tube of outside `diameter` mm."""
    section(diameter, diameter, wall, length)
    return extrude(Circle(diameter / 2) - Circle(diameter / 2 - wall), length)


def angle(width, height, wall, length):
    """A sharp cornered angle with its legs on the left and bottom."""
    section(width, height, wall / 2, length)
    notch = Pos(wall / 2, wall / 2) * Rectangle(width - wall, height - wall)
    return extrude(Rectangle(width, height) - notch, length)


def channel(width, height, wall, length):
    """A sharp cornered channel, web on the bottom, open to the top."""
    section(width, height, wall, length)
    notch = Pos(0, wall / 2) * Rectangle(width - 2 * wall, height - wall)
    return extrude(Rectangle(width, height) - notch, length)


def holes_along(tube, side, diameter, pitch, start, rows=1, row_pitch=None, through=True):
    """The cutters for holes along one side of a tube; subtract the result from the tube.

    The first hole is `start` mm from the low end, then every `pitch` mm. Rows are centered on the side.
    through=True cuts both walls, False only the named one (the cutter stops at the tube axis).
    """
    need(side in SIDES, f"The side must be one of {', '.join(SIDES)}.")
    need(diameter > 0 and pitch > 0, "The hole diameter and pitch must be more than 0.")
    need(rows == 1 or (rows > 1 and row_pitch), "Give row_pitch for more than one row.")
    box = tube.bounding_box()
    nx, ny = SIDES[side]
    deep, across = (box.size.X, box.size.Y) if nx else (box.size.Y, box.size.X)
    spread = (rows - 1) * (row_pitch or 0)
    need(spread + diameter < across, f"The rows do not fit on the {across:g} mm side; use fewer or closer rows.")
    last = box.size.Z - diameter / 2
    need(diameter / 2 <= start <= last, "The start must leave the first hole inside the length of the tube.")
    depth = deep + 2 if through else deep / 2 + 1
    middle = deep / 2 + 1 - depth / 2
    center = box.center()
    cutters = []
    for i in range(int((last - start) / pitch + 1e-9) + 1):
        for row in range(rows):
            off = row * (row_pitch or 0) - spread / 2
            z = box.min.Z + start + i * pitch
            at = (center.X + nx * middle - ny * off, center.Y + ny * middle + nx * off, z)
            drill = Plane(at, x_dir=(0, 0, 1), z_dir=(nx, ny, 0))
            cutters.append(drill.location * Cylinder(diameter / 2, depth))
    return Compound(cutters)


def end_of(tube, end):
    need(end in ("start", "end"), 'The end must be "start" (low z) or "end" (high z).')
    box = tube.bounding_box()
    return (box.max.Z, 1) if end == "end" else (box.min.Z, -1)


def miter(tube, end, angle, long="top"):
    """The tube with its "start" (low z) or "end" cut `angle` degrees from square. The `long` side, "top", "bottom",
    "left", or "right", keeps the full length."""
    need(0 < angle < 90, "The miter angle must be between 0 and 90 degrees from a square cut.")
    need(long in SIDES, f"The long side must be one of {', '.join(SIDES)}.")
    z, way = end_of(tube, end)
    nx, ny = SIDES[long]
    box = tube.bounding_box()
    half = (box.size.X if nx else box.size.Y) / 2
    need(2 * half * tan(radians(angle)) < box.size.Z, "The miter is longer than the tube; use a smaller angle.")
    slope = tan(radians(angle))
    plane = Plane((nx * half, ny * half, z), z_dir=(-nx * slope, -ny * slope, way))
    return split(tube, plane, keep=Keep.BOTTOM)


def cope(tube, end, other_diameter, angle=90):
    """A round tube with its "start" (low z) or "end" fitted to a tube of `other_diameter` mm that meets it at `angle` degrees.

    The other tube's axis lies in the XZ plane and crosses this axis at the present end, so the length stays
    the length to its centerline.
    """
    need(other_diameter > 0, "The other tube diameter must be more than 0.")
    need(0 < angle < 180, "The angle between the tubes must be between 0 and 180 degrees.")
    z, way = end_of(tube, end)
    a = radians(angle)
    along = (sin(a), 0, way * cos(a))
    # the half space past the other axis goes too, or a slanted cope leaves a loose piece there
    kept = split(tube, Plane((0, 0, z), z_dir=(-cos(a), 0, way * sin(a))), keep=Keep.BOTTOM)
    size = tube.bounding_box()
    reach = 2 * (size.size.Z + (size.size.X + other_diameter) / sin(a))
    result = kept - Plane((0, 0, z), x_dir=(0, 1, 0), z_dir=along).location * Cylinder(other_diameter / 2, reach)
    need(len(result.solids()) == 1, "The cope splits the tube; check the other diameter, angle and tube length.")
    return result
