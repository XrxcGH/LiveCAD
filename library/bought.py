"""Light stand-ins for bought parts: ball bearings, retaining rings, and dowel pins. Millimeters and degrees.

Bearing sizes follow ISO 15 (radial) and ISO 104 (thrust), with common miniature, inch, and flanged ones; rings
follow DIN 471 (shafts) and DIN 472 (bores). The numbers were checked against makers' tables. Every part is one
solid on the Z axis with `label`, `material`, and `process = "bought"`. What is inside a bearing, and the width and
lugs of a ring, are drawn simply. `nema_mount(17)` gives the sizes a motor is mounted by. Parallel keys are in bd_warehouse: `ShaftKey(shaft_diameter, length)`.
"""
from difflib import get_close_matches
from math import asin, cos, isclose, radians, sin, tan

import bd_materials
from build123d import Axis, Face, Plane, Solid, Vector, Wire

from machining import groove

STEEL = "alloysteel.g52100_hardened_low_tempered"
CORNER = 0.3  # drawn where no corner radius is confirmed

# name d D B r
METRIC = """
6800 10 19 5 .3|6801 12 21 5 .3|6802 15 24 5 .3|6803 17 26 5 .3|6804 20 32 7 .3|6805 25 37 7 .3|6806 30 42 7 .3
6807 35 47 7 .3|6808 40 52 7 .3|6809 45 58 7 .3|6810 50 65 7 .3
6900 10 22 6 .3|6901 12 24 6 .3|6902 15 28 7 .3|6903 17 30 7 .3|6904 20 37 9 .3|6905 25 42 9 .3|6906 30 47 9 .3
6907 35 55 10 .6|6908 40 62 12 .6|6909 45 68 12 .6|6910 50 72 12 .6
6000 10 26 8 .3|6001 12 28 8 .3|6002 15 32 9 .3|6003 17 35 10 .3|6004 20 42 12 .6|6005 25 47 12 .6|6006 30 55 13 1
6007 35 62 14 1|6008 40 68 15 1|6009 45 75 16 1|6010 50 80 16 1
6200 10 30 9 .6|6201 12 32 10 .6|6202 15 35 11 .6|6203 17 40 12 .6|6204 20 47 14 1|6205 25 52 15 1|6206 30 62 16 1
6207 35 72 17 1.1|6208 40 80 18 1.1|6209 45 85 19 1.1|6210 50 90 20 1.1
6300 10 35 11 .6|6301 12 37 12 1|6302 15 42 13 1|6303 17 47 14 1|6304 20 52 15 1.1|6305 25 62 17 1.1
6306 30 72 19 1.1|6307 35 80 21 1.5|6308 40 90 23 1.5|6309 45 100 25 1.5|6310 50 110 27 2
"""
# name d D B_open B_shielded r
SMALL = """
623 3 10 4 4 .15|624 4 13 5 5 .2|625 5 16 5 5 .3|626 6 19 6 6 .3|627 7 22 7 7 .3|608 8 22 7 7 .3|629 9 26 8 8 .6
688 8 16 4 5 .2
R2 3.175 9.525 3.967 3.967 .3|R3 4.762 12.7 3.967 4.978 .3|R4 6.35 15.875 4.978 4.978 .3
R6 9.525 22.225 5.558 7.142 .41|R8 12.7 28.575 6.35 7.938 .3|R10 15.875 34.925 7.144 8.731 .3
R12 19.05 41.275 7.938 11.112 .3|R16 25.4 50.8 9.525 12.7 .3
"""
# name flange_D flange_width_open flange_width_shielded; the rest is that of the name without F
FLANGED = """
F623 11.5 1 1|F624 15 1 1|F625 18 1 1|F626 22 1.5 1.5|F608 25 1.5 1.5|F688 18 1 1.1
F6800 21 1 1|F6801 23 1.1 1.1|F6802 26 1.1 1.1|F6803 28 1.1 1.1|F6804 35 1.5 1.5
"""
# name d D H r
THRUST = """
51100 10 24 9 .3|51101 12 26 9 .3|51102 15 28 9 .3|51103 17 30 9 .3|51104 20 35 10 .3|51105 25 42 11 .6
51106 30 47 11 .6|51107 35 52 12 .6|51108 40 60 13 .6
"""
# DIN 471 and DIN 472: diameter, groove diameter, groove width, ring thickness, clearance diameter while fitting
SHAFT_RINGS = """
8 7.6 .9 .8 14.7|9 8.6 1.1 1 16|10 9.6 1.1 1 17|11 10.5 1.1 1 18|12 11.5 1.1 1 19|13 12.4 1.1 1 20.2
14 13.4 1.1 1 21.4|15 14.3 1.1 1 22.6|16 15.2 1.1 1 23.8|17 16.2 1.1 1 25|18 17 1.3 1.2 26.2|19 18 1.3 1.2 27.2
20 19 1.3 1.2 28.4|22 21 1.3 1.2 30.8|24 22.9 1.3 1.2 33.2|25 23.9 1.3 1.2 34.2|26 24.9 1.3 1.2 35.5
28 26.6 1.6 1.5 37.9|30 28.6 1.6 1.5 40.5|32 30.3 1.6 1.5 43|34 32.3 1.6 1.5 45.4|35 33 1.6 1.5 46.8
36 34 1.85 1.75 47.8|38 36 1.85 1.75 50.2|40 37.5 1.85 1.75 52.6|42 39.5 1.85 1.75 55.7|45 42.5 1.85 1.75 59.1
50 47 2.15 2 64.5
"""
BORE_RINGS = """
16 16.8 1.1 1 8|17 17.8 1.1 1 8.8|18 19 1.1 1 9.4|19 20 1.1 1 10.4|20 21 1.1 1 11.2|21 22 1.1 1 12.2
22 23 1.1 1 13.2|24 25.2 1.3 1.2 14.8|25 26.2 1.3 1.2 15.5|26 27.2 1.3 1.2 16.1|28 29.4 1.3 1.2 17.9
30 31.4 1.3 1.2 19.9|32 33.7 1.3 1.2 20.6|34 35.7 1.6 1.5 22.6|35 37 1.6 1.5 23.6|36 38 1.6 1.5 24.6
37 39 1.6 1.5 25.4|38 40 1.6 1.5 26.4|40 42.5 1.85 1.75 27.8|42 44.5 1.85 1.75 29.6|45 47.5 1.85 1.75 32
47 49.5 1.85 1.75 33.5|48 50.5 1.85 1.75 34.5|50 53 2.15 2 36.3|52 55 2.15 2 37.9|55 58 2.15 2 40.7
58 61 2.15 2 43.5|60 63 2.15 2 44.7|62 65 2.15 2 46.7|65 68 2.65 2.5 49|68 71 2.65 2.5 51.6|70 73 2.65 2.5 53.6
72 75 2.65 2.5 55.6|75 78 2.65 2.5 58.6|78 81 2.65 2.5 60.1|80 83.5 2.65 2.5 62.1|85 88.5 3.15 3 66.9
90 93.5 3.15 3 71.9
"""


def rows(table):
    return [row.split() for row in table.replace("\n", "|").split("|") if row]


RADIAL = {n: (float(d), float(D), float(B), float(B), float(r)) for n, d, D, B, r in rows(METRIC)}
RADIAL.update({n: tuple(map(float, v)) for n, *v in rows(SMALL)})
FLANGES = {n: tuple(map(float, v)) for n, *v in rows(FLANGED)}
RADIAL.update({n: RADIAL[n[1:]] for n in FLANGES})
AXIAL = {n: tuple(map(float, v)) for n, *v in rows(THRUST)}
SHAFTS = {float(d): tuple(map(float, v)) for d, *v in rows(SHAFT_RINGS)}
BORES = {float(d): tuple(map(float, v)) for d, *v in rows(BORE_RINGS)}


def find(name):
    name = str(name).strip().upper()
    if name not in RADIAL and name not in AXIAL:
        near = get_close_matches(name, [*RADIAL, *AXIAL], 5, 0)
        raise ValueError(f"There is no bearing {name}: the nearest are {', '.join(near)}.")
    return name


def bearing_size(name, closed=True):
    """(bore, outer diameter, width) of a bearing in mm; a few are narrower when open (`closed=False`)."""
    name = find(name)
    if name in AXIAL:
        return AXIAL[name][:3]
    d, D, open_width, shielded, _ = RADIAL[name]
    return d, D, shielded if closed else open_width


def bearings(bore=None, outer=None):
    """Names of the bearings there are, of that bore and outer diameter if given."""
    return [n for n in [*RADIAL, *AXIAL]
            if all(want is None or isclose(want, have, abs_tol=0.01) for want, have in zip((bore, outer), bearing_size(n)))]


def part(solid, label, material):
    solid.label, solid.material, solid.process = label, bd_materials.resolve(material), "bought"
    return solid


def section(points, round_at=(), radius=0):
    """Face in the XZ plane from (r, z) points, chamfered at those of them listed in `round_at`."""
    face = Face(Wire.make_polygon([(r, 0, z) for r, z in points], close=True))
    corners = [v for v in face.vertices() if any((Vector(v) - Vector(r, 0, z)).length < 1e-6 for r, z in round_at)]
    return face.chamfer_2d(radius, radius, corners) if corners else face


def turned(face):
    return Solid.revolve(face, 360, Axis.Z)


def balls(at, radius, axial=False):
    """The ring of balls, with a hexagon as its section so it meshes lightly; its tips reach into the races."""
    long, short = radius, 0.866 * radius
    tips = [(long, 0), (long / 2, short), (-long / 2, short), (-long, 0), (-long / 2, -short), (long / 2, -short)]
    return turned(section([(at + (v if axial else u), u if axial else v) for u, v in tips]))


def bearing(name, closed=True):
    """A ball bearing centered on the origin. `closed` has shields; open shows the balls, as one faceted ring.

    Corner radii are drawn as chamfers of that size.

    "6004", "608", "R8", "F688" (flanged: the flange is flush with the -Z face), "51104" (thrust: two washers,
    `closed` changes nothing).
    """
    name = find(name)
    d, D, B = bearing_size(name, closed)
    inner, outer, h = d / 2, D / 2, B / 2
    if name in AXIAL:
        r, t = AXIAL[name][3], 0.3 * B
        washers = []
        for face, back in ((-h, -h + t), (h, h - t)):
            points = [(inner, face), (outer, face), (outer, back), (inner, back)]
            washers.append(turned(section(points, points[:2], r)))
        solid = washers[0].fuse(washers[1], balls((inner + outer) / 2, 0.25 * B, axial=True))
        return part(solid.solids()[0], f"{name} Thrust Bearing", STEEL)
    r, wall = RADIAL[name][4], 0.28 * (outer - inner)
    a, b = inner + wall, outer - wall  # the gap between the rings
    flange, width = outer, 0
    if name in FLANGES:
        flange, width = FLANGES[name][0] / 2, FLANGES[name][2 if closed else 1]
    rim = [(outer, -h)] if not width else [(flange, -h), (flange, -h + width), (outer, -h + width)]
    bore_corners = [(inner, -h), (inner, h)]
    if closed:
        face_in, plate = h - 0.06 * B, 0.08 * B  # the shields sit a little below the faces
        points = [(inner, -h), (a, -h), (a, -face_in), (b, -face_in), (b, -h), *rim, (outer, h), (b, h),
                  (b, face_in), (a, face_in), (a, h), (inner, h)]
        corners = bore_corners + [(outer, h)] + ([] if width else [(outer, -h)])
        face = section(points, corners, r)
        hollow = face_in - plate
        cavity = section([(a, -hollow), (b, -hollow), (b, hollow), (a, hollow)])
        solid = turned((face - cavity).faces()[0])
    else:
        ring = [(inner, -h), (a, -h), (a, h), (inner, h)]
        shell = [(b, -h), *rim, (outer, h), (b, h)]
        solid = turned(section(ring, bore_corners, r)).fuse(
            turned(section(shell, [(outer, h)] + ([] if width else [(outer, -h)]), r)),
            balls((a + b) / 2, 0.58 * (b - a))).solids()[0]  # a little into both rings, as in their grooves
    return part(solid, f"{name} Ball Bearing", STEEL)


def ring_row(table, diameter, what):
    if diameter not in table:
        near = sorted(sorted(table, key=lambda d: abs(d - diameter))[:3])
        raise ValueError(f"There is no {what} ring for {diameter:g} mm: the nearest are for "
                         f"{', '.join(f'{d:g}' for d in near)} mm.")
    return table[diameter]


def ring(diameter, row, out):
    """The ring in its groove, `out` 1 on a shaft and -1 in a bore, with the gap on +X."""
    seat, _, thickness, clearance = row
    lug = 0.95 * abs(clearance - diameter) / 2  # radial size at the lugs; inside the fitting clearance
    seat, gap = seat / 2, 15
    band = sorted((seat, seat + out * 0.6 * lug))

    def disc(radius, at=(0, 0)):
        return Solid.make_cylinder(radius, thickness, Plane((*at, -thickness / 2)))

    radius, center = 0.48 * lug, seat + out * 0.52 * lug
    angle = radians(gap) + asin(radius / center)
    spots = [(center * cos(angle), side * center * sin(angle)) for side in (1, -1)]
    reach = 2 * (seat + lug)
    side = reach * tan(radians(gap))
    wedge = Solid.extrude(Face(Wire.make_polygon([(0, 0, -thickness / 2), (reach, -side, -thickness / 2),
                                                  (reach, side, -thickness / 2)], close=True)), (0, 0, thickness))
    body = disc(band[1]) - disc(band[0]) - wedge
    body = body.fuse(*[disc(radius, spot) for spot in spots]) - [disc(0.4 * radius, spot) for spot in spots]
    return body.clean().solids()[0]


def shaft_ring(d):
    """DIN 471 ring as it sits in its groove on a shaft of `d` mm, centered on its thickness."""
    return part(ring(d, ring_row(SHAFTS, d, "shaft"), 1), f"{d:g} mm Shaft Retaining Ring", "spring_steel")


def bore_ring(D):
    """DIN 472 ring as it sits in its groove in a bore of `D` mm, centered on its thickness."""
    return part(ring(D, ring_row(BORES, D, "bore"), -1), f"{D:g} mm Bore Retaining Ring", "spring_steel")


def shaft_groove(d):
    """Cutter for the groove of `shaft_ring(d)`, centered on z = 0: move both to the same place."""
    seat, width, *_ = ring_row(SHAFTS, d, "shaft")
    return groove(d, width, (d - seat) / 2, -width / 2)


def bore_groove(D):
    """Cutter for the groove of `bore_ring(D)`, centered on z = 0: move both to the same place."""
    seat, width, *_ = ring_row(BORES, D, "bore")
    low = Plane((0, 0, -width / 2))
    return Solid.make_cylinder(seat / 2, width, low) - Solid.make_cylinder(D / 2 - 1, width, low)


# Mounting face of NEMA frame size: square, hole spacing (square pattern), pilot diameter and height, and the shafts it comes
# with, from Anaheim Automation's drawings L010174 (17), L010164 (23), and L010165 (34). The square differs a little by maker.
NEMA = {
    17: {"square": 42.2, "spacing": 31.0, "pilot": 22.0, "pilot_height": 2.0, "thread": "M3", "depth": 3.8, "shafts": (5.0,)},
    23: {"square": 56.1, "spacing": 47.14, "pilot": 38.1, "pilot_height": 1.5, "hole": 5.1, "shafts": (6.35,)},
    34: {"square": 85.9, "spacing": 69.6, "pilot": 73.03, "pilot_height": 1.5, "hole": 5.5, "shafts": (12.7, 15.875)},
}


def nema_mount(frame):
    """What a NEMA 17, 23, or 34 motor is mounted by, in mm: "square", "spacing", "pilot", "pilot_height", "shafts", and
    "thread" with "depth" (tapped in the motor) or "hole" (through its flange). Check the data sheet of the motor bought."""
    if frame not in NEMA:
        raise ValueError(f"There are no sizes for NEMA {frame}: use 17, 23, or 34.")
    return dict(NEMA[frame])


def dowel_pin(d, length):
    """ISO 8734 hardened dowel pin (m6, drawn at `d`) with small chamfers, from z = -length/2 to length/2."""
    if not (d > 0 and length > 0):
        raise ValueError(f"A dowel pin needs a diameter and a length above 0: got {d:g} x {length:g}.")
    pin = Solid.make_cylinder(d / 2, length, Plane((0, 0, -length / 2)))
    pin = pin.chamfer(min(0.1 * d, length / 4), None, pin.edges())
    return part(pin, f"{d:g}x{length:g} Dowel Pin", STEEL)
