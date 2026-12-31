"""Features that print well on an FDM printer. Millimeters, printed upward along +Z."""
import math

from bd_warehouse.fastener import HeatSetNut, SocketHeadCapScrew, read_drill_sizes
from build123d import Edge, Face, Mode, Plane, Solid, Vector, Wire

from machining import full_size, positive

CLEARANCE = {"tight": 0.1, "slide": 0.25, "loose": 0.4}  # mm per side, common FDM starting values
LEAD_IN = 0.5  # mm, 45 degree chamfer that centers the insert, shop rule
INSERT_WALL = 0.5  # of the insert diameter, so the boss is twice the insert, common insert maker advice


def clearance(fit):
    """Gap per side between printed parts, "tight", "slide", or "loose". It depends on the printer and material: print a test pair."""
    if fit not in CLEARANCE:
        raise ValueError(f'There is no fit "{fit}": use "tight", "slide", or "loose".')
    return CLEARANCE[fit]


def teardrop(diameter, length, axis="X", flat=False):
    """Cutter for a horizontal hole without support, centered on the origin. `flat` bridges the top."""
    positive(diameter=diameter, length=length)
    if axis not in ("X", "Y"):
        raise ValueError(f'The axis is "{axis}": use "X" or "Y".')
    z = Vector(1, 0, 0) if axis == "X" else Vector(0, 1, 0)
    plane = Plane(z * (-length / 2), x_dir=Vector(0, 0, 1).cross(z), z_dir=z)
    r = diameter / 2
    s = r * math.sqrt(0.5)
    roof = [(r * (math.sqrt(2) - 1), r), (-r * (math.sqrt(2) - 1), r)] if flat else [(0, 2 * s)]
    points = [plane.from_local_coords(Vector(u, v, 0)) for u, v in [(s, s), *roof, (-s, s), (0, -r)]]
    edges = [Edge.make_line(a, b) for a, b in zip(points[:-1], points[1:-1])]
    edges.append(Edge.make_three_point_arc(points[-2], points[-1], points[0]))
    return Solid.extrude(Face(Wire(edges)), z * length)


def insert_boss(size, height, wall=None):
    """(add, cut) for a heat-set insert boss from Z=0 up to `height`; the insert goes in from the top."""
    positive(height=height)
    name = full_size(size) if size.count("-") < 2 else size
    name += "-Standard" if name.count("-") < 2 else ""
    if name not in HeatSetNut.fastener_data:
        raise ValueError(f"There is no heat-set insert {size}: use one of M2, M3, M4, M5.")
    nut = HeatSetNut(name, mode=Mode.PRIVATE).nut_data
    r = read_drill_sizes()[nut["drill"].strip()] / 2
    depth = nut["material_thickness"]  # the insert and room below it for displaced plastic
    wall = nut["s"] * INSERT_WALL if wall is None else wall
    positive(wall=wall)
    if height < depth:
        raise ValueError(f"A {size} insert needs a {depth:g} mm deep hole: make the boss at least that tall.")
    outer = max(nut["s"] / 2, r + LEAD_IN) + wall
    cut = Solid.make_cylinder(r, depth, Plane((0, 0, height - depth))).fuse(
        Solid.make_cone(r, r + LEAD_IN, LEAD_IN, Plane((0, 0, height - LEAD_IN)))).clean()
    return Solid.make_cylinder(outer, height), cut


def gusset(size, thickness):
    """Triangular brace under an overhang: wall at X=0, overhang at Z=0, 45 degree underside."""
    positive(size=size, thickness=thickness)
    y = -thickness / 2
    face = Face(Wire.make_polygon([(0, y, 0), (size, y, 0), (0, y, -size)], close=True))
    return Solid.extrude(face, (0, thickness, 0))


def bridged_counterbore(size, depth, layer=0.2, length=100):
    """Counterbore cutter that faces the bed (Z=0, going up) and prints without support.

    Above the counterbore, one layer leaves two bridges beside the hole and the next closes them
    to a square, so every bridge spans between printed material. `length` is from the bed face.
    """
    positive(depth=depth, layer_height=layer)
    if length <= depth + 2 * layer:
        raise ValueError("The hole is no longer than the counterbore: give a larger length.")
    screw = SocketHeadCapScrew(full_size(size), 10, mode=Mode.PRIVATE)
    hole = screw.clearance_hole_diameters["Normal"]
    bore = screw.countersink_profile("Normal").bounding_box().max.X

    def block(x, z):
        return Solid.make_box(x, hole, layer, Plane((-x / 2, -hole / 2, z)))

    top = depth + 2 * layer
    return Solid.make_cylinder(bore, depth).fuse(
        block(2 * bore, depth) & Solid.make_cylinder(bore, layer, Plane((0, 0, depth))),
        block(hole, depth + layer),
        Solid.make_cylinder(hole / 2, length - top, Plane((0, 0, top)))).clean()
