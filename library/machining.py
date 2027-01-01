"""Cutters and turned parts that can be machined. Millimeters.

A cutter starts at Z=0 and goes down into the part: move it to the face, then subtract it.
"""
import math
import warnings

from bd_warehouse.fastener import Screw, SocketHeadCapScrew, decode_imperial_size
from build123d import (BuildSketch, Compound, Edge, Face, Kind, Mode, Plane, SlotOverall, Solid, Vertex, Wire,
                       offset)

# ISO 286-2 in micrometers, per size range "up to and including": IT7, IT8,
# the upper deviation of hole P7 and the lower deviation of hole F8.
ISO_286 = ((3, 10, 14, -6, 6), (6, 12, 18, -8, 10), (10, 15, 22, -9, 13), (18, 18, 27, -11, 16),
           (30, 21, 33, -14, 20), (50, 25, 39, -17, 25), (80, 30, 46, -21, 30), (120, 35, 54, -24, 36))
ENGAGEMENT = {"steel": 1.0, "aluminum": 1.5, "plastic": 2.0}  # thread depth per diameter, shop rule
DRILL_POINT = 118  # degrees, the standard point of a general purpose twist drill
TAP_LEAD = 4  # pitches drilled past the thread: a form C tap lead (DIN 2197, 2 to 3) and room for chips
UNDERCUT = (2.0, 0.3)  # width and depth, after DIN 509 form E 0.6 x 0.3, cut as a plain groove


def positive(**values):
    for name, value in values.items():
        if not value > 0:
            raise ValueError(f"The {name.replace('_', ' ')} is {value}: make it more than 0.")


def full_size(size):
    """'M3' to the coarse thread 'M3-0.5'; a size with a pitch stays as it is."""
    if not size.startswith("M"):
        raise ValueError(f"{size} is not a metric thread size: use one such as M3 or M8-1.")
    if "-" in size:
        return size
    for full in SocketHeadCapScrew.sizes("iso4762"):
        if full.split("-")[0] == size:
            return full
    raise ValueError(f"There is no thread size {size}: use one such as M3 or M8-1.")


def thread_size(size):
    """(size as bd_warehouse writes it, major diameter, pitch) of "M5", "M8-1", "#10-32", or "1/4-20"."""
    if size.startswith("M"):
        size = full_size(size)
        diameter, pitch = map(float, size[1:].split("-")[:2])
        return size, diameter, pitch
    if size in Screw.tap_hole_data:
        return size, *decode_imperial_size(size)
    raise ValueError(f"{size} is not a thread size: use one such as M3, M8-1, #10-32, or 1/4-20.")


def corners(face):
    """Each vertex of a face with the two directions along its edges, pointing away from it."""
    for wire in face.wires():
        ends = [(e.position_at(t), e.tangent_at(t) * (1 - 2 * t)) for e in wire.edges() for t in (0, 1)]
        for vertex in wire.vertices():
            at = vertex.center()
            away = [tangent for point, tangent in ends if (point - at).length < 1e-6]
            if len(away) == 2:
                yield at, *away


def reachable(face, radius):
    """The part of a face that a round tool of this radius can clear."""
    r = radius - 1e-4  # so that a slot exactly as wide as the tool passes
    try:
        inner = offset(face, -r, kind=Kind.ARC, mode=Mode.PRIVATE).faces()
        opened = offset(inner[0], r, kind=Kind.ARC, mode=Mode.PRIVATE).faces()[0]
        fits = len(inner) == 1 and len(opened.wires()) == len(face.wires())
    except Exception:  # the kernel raises several kinds when nothing is left
        fits = False
    for at, a, b in corners(face) if fits else ():
        # how far a rounded corner of this angle stays from the sharp one, at least that of 90 degrees
        allowed = max(0.42, 1 / math.sin(math.radians(a.get_angle(b)) / 2) - 1)
        fits = fits and opened.distance_to(Vertex(at)) <= radius * allowed + 0.01
    if not fits:
        raise ValueError(f"A {2 * radius:g} mm tool does not fit into all of this outline: "
                         "use a smaller tool or widen the narrow places.")
    return opened


def pocket(outline, depth, tool, floor_radius=0):
    """Cutter for a pocket milled with an end mill of diameter `tool`; `outline` lies on Z=0."""
    positive(depth=depth, tool_diameter=tool)
    if not 0 <= floor_radius <= tool / 2 or floor_radius >= depth:
        raise ValueError(f"The floor radius is {floor_radius}: keep it from 0 to {tool / 2:g}, "
                         "half the tool, and less than the depth.")
    if depth > 5 * tool:
        warnings.warn(f"A {depth:g} mm deep pocket is more than 5 x the {tool:g} mm tool: "
                      "it will chatter or break, so use a larger tool or less depth.")
    faces = outline.faces()
    if not faces:
        raise ValueError("The outline has no face: give a closed sketch or a face.")
    solids = []
    for face in faces:
        solid = Solid.extrude(reachable(face, tool / 2), (0, 0, -depth))
        if floor_radius:
            floor = [e for e in solid.edges() if abs(e.center().Z + depth) < 1e-6]
            try:
                solid = solid.fillet(floor_radius, floor)
            except Exception:
                raise ValueError("The floor radius cannot be made on this outline: "
                                 "use one smaller than half the tool.") from None
        solids.append(solid)
    return solids[0] if len(solids) == 1 else Compound(solids)


def relieved(outline, tool):
    """The outline with dog-bone corners, so that a sharp-cornered part seats in `pocket(...)` of it."""
    positive(tool_diameter=tool)
    r = tool / 2 + 0.005  # a hair past the corner, or the circle only touches it
    faces = []
    for face in outline.faces():
        bones = []
        for at, a, b in corners(face):
            inward = a + b
            if inward.length > 1e-6 and face.is_inside(at + inward.normalized() * 0.01):
                center = at + inward.normalized() * (tool / 2)
                bones.append(Face(Wire([Edge.make_circle(r, Plane(center))])))
        faces.extend(face.fuse(*bones).clean().faces() if bones else [face])
    return Compound(faces)


def fit_size(diameter, fit):
    """(smallest, largest) hole diameter in mm: "press" is P7, "slide" is H7, "loose" is F8."""
    if not 3 <= diameter <= 120:
        raise ValueError(f"The diameter is {diameter} mm: fits are listed for 3 to 120 mm only.")
    _, it7, it8, p7, f8 = next(row for row in ISO_286 if diameter <= row[0])
    limits = {"press": (p7 - it7, p7), "slide": (0, it7), "loose": (f8, f8 + it8)}
    if fit not in limits:
        raise ValueError(f'There is no fit "{fit}": use "press", "slide", or "loose".')
    return tuple(diameter + um / 1000 for um in limits[fit])


def bore(diameter, depth, fit):
    """Cutter for a bearing or pin seat, at the middle of the tolerance."""
    positive(depth=depth)
    return Solid.make_cylinder(sum(fit_size(diameter, fit)) / 4, depth, Plane((0, 0, -depth)))


def tapped(size, depth, blind=True):
    """Tap drill cutter, for "M5" or "1/4-20". `depth` is the thread depth if blind, else the thickness to drill through."""
    positive(depth=depth)
    size, diameter, pitch = thread_size(size)
    if size not in Screw.tap_hole_data:
        raise ValueError(f"There is no tap drill for {size}: use a size such as M3 or M8-1.")
    table = Screw.tap_hole_data[size]["Soft"]
    # the table is wrong for a few sizes, such as M22-2.5: diameter less pitch is the shop rule
    # inch drills come in steps, so a published one is up to 0.22 mm off that rule
    r = (table if abs(table - (diameter - pitch)) <= (0.2 if size.startswith("M") else 0.25) else diameter - pitch) / 2
    drill = depth + TAP_LEAD * pitch if blind else depth
    cutter = Solid.make_cylinder(r, drill, Plane((0, 0, -drill)))
    if blind:
        point = r / math.tan(math.radians(DRILL_POINT / 2))
        cutter = cutter.fuse(Solid.make_cone(r, 0, point, Plane((0, 0, -drill), z_dir=(0, 0, -1)))).clean()
    return cutter


def engagement(size, material):
    """Least thread depth in mm for "steel", "aluminum", or "plastic"."""
    if material not in ENGAGEMENT:
        raise ValueError(f'There is no material "{material}": use "steel", "aluminum", or "plastic".')
    return thread_size(size)[1] * ENGAGEMENT[material]


def screw_length(size, grip, hold, kind=None):
    """The shortest standard screw length that has `hold` mm of thread past `grip` mm, such as the plates it clamps.

    Both are measured from under the head, and from the top of a countersunk head. `kind` is a screw type of
    bd_warehouse: socket head cap screws, "iso4762" or "asme_b18.3", when it is not given. The inch table of
    bd_warehouse starts at 3/4 in: shorter inch screws are sold, so check a short inch joint yourself.
    """
    positive(hold=hold)
    size = thread_size(size)[0]
    kind = kind or ("iso4762" if size.startswith("M") else "asme_b18.3")
    screw = next((cls for cls in Screw.__subclasses__() if kind in cls.types()), None)
    if screw is None or size not in screw.sizes(kind) or kind not in Screw.nominal_length_range:
        raise ValueError(f"bd_warehouse has no {size} screw of the type {kind} with standard lengths.")
    longest = 0
    for length in sorted(set(Screw.nominal_length_range[kind])):
        if length < grip + hold - 1e-6:
            continue
        try:
            made = screw(size, length, kind)
        except ValueError:  # shorter than its own head
            continue
        # a metric size is listed from its shortest to its longest; for inch, "short" is where the shank starts
        if size.startswith("M") and made.nominal_lengths and length not in made.nominal_lengths:
            continue
        start = made.length_offset() + made.grip_length + made.thread_offset  # where the thread starts
        # no screw has thread in the two pitches under its head, and a thinner grip than that is no plain shank
        if start > max(grip, 2 * made.thread_pitch) + 1e-3:
            longest = max(longest, min(start + made.thread_length, grip + hold) - max(start, grip))
            continue
        have = start + made.thread_length - max(start, grip)  # all of it past the grip: the screw goes that deep
        if have >= hold - 1e-6:
            if length - grip > hold + 1e-6:
                print(f"screw_length: {size} x {length:g} goes {length - grip:.4g} mm past the grip: give the hole that depth.")
            return length
        longest = max(longest, have)
    raise ValueError(f"No standard {size} screw of the type {kind} has {hold:g} mm of thread past {grip:g} mm"
                     + (f": {longest:.3g} mm at most, since longer ones have a plain shank there" if longest > 0 else "")
                     + ". Use a smaller grip or hold, or another type.")


def shaft(steps, chamfer=0.5, undercuts=False):
    """Turned shaft from Z=0 up: `steps` is [(diameter, length), ...]."""
    if not steps:
        raise ValueError("The shaft has no steps: give [(diameter, length), ...].")
    for diameter, length in steps:
        positive(diameter=diameter, length=length)
    ends = (steps[0], steps[-1])
    if chamfer < 0 or any(chamfer >= d / 2 or chamfer * (2 if len(steps) == 1 else 1) >= n for d, n in ends):
        raise ValueError(f"The {chamfer:g} mm chamfer does not fit the ends: use a smaller one.")
    z, pieces = 0, []
    for diameter, length in steps:
        pieces.append(Solid.make_cylinder(diameter / 2, length, Plane((0, 0, z))))
        z += length
    part = pieces[0].fuse(*pieces[1:]).clean() if len(pieces) > 1 else pieces[0]
    if chamfer:
        rims = [e for e in part.edges() if min(abs(e.center().Z), abs(e.center().Z - z)) < 1e-6]
        part = part.chamfer(chamfer, None, rims)
    if undercuts:
        width, depth = UNDERCUT
        at = 0
        for i, ((d1, n1), (d2, n2)) in enumerate(zip(steps, steps[1:])):
            at += n1
            if d1 == d2:
                continue
            diameter, length, start = (d1, n1, at - width) if d1 < d2 else (d2, n2, at)
            end = chamfer if i == (0 if d1 < d2 else len(steps) - 2) else 0
            if length < width + end:
                raise ValueError(f"The {length:g} mm step is too short for a {width:g} mm undercut: "
                                 "lengthen it or set undercuts=False.")
            part -= groove(diameter, width, depth, start)
    return part


def groove(diameter, width, depth, z):
    """Ring cutter from `z` to `z + width` on a shaft. For DIN 471 rings, bd_warehouse has RetainingRingGroove."""
    positive(diameter=diameter, width=width, depth=depth)
    if depth >= diameter / 2:
        raise ValueError(f"The groove depth {depth:g} cuts the shaft off: keep it under {diameter / 2:g}.")
    at = Plane((0, 0, z))
    return Solid.make_cylinder(diameter / 2 + 1, width, at) - Solid.make_cylinder(diameter / 2 - depth, width, at)


def keyway(width, depth, length, diameter, z):
    """Keyseat cutter with round ends on the +X side of a shaft, `length` overall from `z` up.

    For DIN 6885 sizes, bd_warehouse has Keyway(ShaftKey(diameter, length)).
    """
    positive(width=width, depth=depth, length=length, diameter=diameter)
    if not width < min(length, diameter) or depth >= diameter / 2:
        raise ValueError("The keyway does not fit: make the width less than the length and the diameter, "
                         "and the depth less than the radius.")
    plane = Plane((diameter / 2 - depth, 0, z + length / 2), x_dir=(0, 0, 1), z_dir=(1, 0, 0))
    with BuildSketch(mode=Mode.PRIVATE) as slot:  # private, so that it also works inside a BuildPart
        SlotOverall(length, width)
    return Solid.extrude(slot.sketch.face().moved(plane.location), (depth + 1, 0, 0))
