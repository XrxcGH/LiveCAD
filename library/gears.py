"""Involute gears for hobbing, shaping, or broaching. Millimeters and degrees.

A gear lies from Z=0 to its width, its axis on Z, with a tooth centered on +X. A positive helix angle is a right
hand; with a helix, the module and the pressure angle are those of the cutter. `backlash` thins each tooth by that
much on the pitch circle. Each gear is one solid with the process "gear": give it a label and a material.
"""
import math

import numpy as np
from build123d import Edge, Face, Location, Shell, Solid, Vector, Wire
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
from OCP.TopAbs import TopAbs_State
from OCP.TopoDS import TopoDS, TopoDS_Solid
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

ADDENDUM, DEDENDUM, TIP_RADIUS = 1.0, 1.25, 0.38  # x module: the basic rack of ISO 53


def involute(angle):
    return math.tan(angle) - angle


def at(radius, angle):
    return Vector(radius * math.cos(angle), radius * math.sin(angle), 0)


def transverse(module, pressure_angle, helix):
    """(module, pressure angle in radians) across the axis."""
    if not module > 0:
        raise ValueError(f"The module is {module}: make it more than 0.")
    if not 10 <= pressure_angle <= 30:
        raise ValueError(f"The pressure angle is {pressure_angle}: use 14.5 to 25 degrees, 20 as a rule.")
    if not abs(helix) <= 45:
        raise ValueError(f"The helix angle is {helix}: keep it within 45 degrees.")
    c = math.cos(math.radians(helix))
    return module / c, math.atan(math.tan(math.radians(pressure_angle)) / c)


def whole(teeth, least):
    if teeth != int(teeth) or teeth < least:
        raise ValueError(f"The number of teeth is {teeth}: use a whole number of at least {least}.")
    return int(teeth)


def checked(width, **data):
    if not width > 0:
        raise ValueError(f"The width is {width}: make it more than 0.")
    return dict(data, width=width)


def finish(solid, data):
    for name, value in data.items():
        setattr(solid, name, value)
    solid.process = "gear"
    return solid


def turned(angle):
    return Location((0, 0, 0), (0, 0, angle))


def outline(z, pieces):
    """The wire of `z` teeth from the edges of one tooth, the first at angle 0."""
    return Wire([piece.moved(turned(360 * k / z)) for k in range(z) for piece in pieces])


def flat(wire, z=0, hole=None):
    """A face in the plane at `z`. Telling the plane is many times faster than leaving it to be found."""
    made = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), wire.wrapped, True)
    if hole:
        made.Add(TopoDS.Wire(hole.wrapped.Reversed()))
    return Face(made.Face())


def extruded(z, pieces, width, r, helix):
    """The solid inside `z` teeth, straight or twisted as a helix of `helix` degrees at the radius `r`."""
    if not helix:
        return Solid.extrude(flat(outline(z, pieces)), (0, 0, width))
    # one tooth is swept and then copied: sweeping the whole outline takes several times as long
    twist = width * math.tan(math.radians(helix)) / r
    lead = 2 * math.pi * width / abs(twist)
    sweep = BRepOffsetAPI_MakePipeShell(Wire([Edge.make_line((0, 0, 0), (0, 0, width))]).wrapped)
    sweep.SetMode(Wire([Edge.make_helix(lead, width, 1, lefthand=twist < 0)]).wrapped, False)
    sweep.Add(Wire(pieces).wrapped)
    sweep.Build()
    tooth, base = Shell(sweep.Shape()), outline(z, pieces)
    sewing = BRepBuilderAPI_Sewing(1e-4, True, False, False)  # no analysis, no cutting: edges meet whole
    for k in range(z):
        sewing.Add(tooth.moved(turned(360 * k / z)).wrapped)
    sewing.Add(flat(base).wrapped)
    end = base.moved(Location((0, 0, width), (0, 0, math.degrees(twist))))
    sewing.Add(flat(end, width).wrapped)
    sewing.Perform()
    made, builder = TopoDS_Solid(), BRep_Builder()
    builder.MakeSolid(made)
    builder.Add(made, sewing.SewedShape())
    outside = BRepClass3d_SolidClassifier(made)
    outside.PerformInfinitePoint(1e-6)
    return Solid(TopoDS.Solid(made.Reversed()) if outside.State() == TopAbs_State.TopAbs_IN else made)


def hobbed(module, z, pressure_angle, helix, shift, backlash):
    """(edges of one tooth, tip radius, root radius) as a rack cutter with round tips leaves them."""
    mt, alpha = transverse(module, pressure_angle, helix)
    r, pitch = mt * z / 2, math.pi / z
    rb = r * math.cos(alpha)
    ra, rf = r + module * (ADDENDUM + shift), r - module * (DEDENDUM - shift)
    thick = mt * math.pi / 2 + (2 * shift * module * math.tan(math.radians(pressure_angle)) - backlash) \
        / math.cos(math.radians(helix))
    half = thick / (2 * r) + involute(alpha)  # of a tooth at the base circle

    def flank(radius):
        """Half the angle of a space, as the straight side of the cutter leaves it."""
        return pitch - half + involute(math.acos(min(1, rb / radius)))

    if not thick > 0 or flank(ra) >= pitch or rf <= 0:
        raise ValueError(f"A module {module:g} gear with {z} teeth and a shift of {shift:g} has pointed or no teeth: "
                         "use less shift or backlash, or more teeth.")
    # the cutter: its round tip, whose center is `deep` under the pitch line and `u` beside the middle of the space
    depth, tan, cos = r - rf, math.tan(alpha), math.cos(alpha)
    space = (math.pi * mt - thick) / 2
    round_ = max(0, min(TIP_RADIUS * module, (space - depth * tan) / (1 / cos - tan)))
    deep = depth - round_
    u = max(0, space - deep * tan - round_ / cos)
    roll = u / r + np.linspace(-1, 1, 4001) * min(1.5, 3 * math.sqrt(2 * max(ra - r + depth, module) / r))
    x, y = r - deep, u - r * roll
    far, angle = np.hypot(x, y), roll + np.arctan2(y, x)

    def fillet(radius):
        """Half the angle of a space, as the round tip of the cutter leaves it."""
        if not round_:
            return float(np.interp(radius, far[2000:], angle[2000:])) if radius > far[2000] else u / r
        cosine = (radius ** 2 + far ** 2 - round_ ** 2) / (2 * radius * far)
        near = np.abs(cosine) <= 1 + 1e-9
        if not near.any():
            return u / r
        return float((angle[near] + np.arccos(np.clip(cosine[near], -1, 1))).max())

    # where the involute takes over from the fillet: at the end of the cutter's side, or further out if undercut
    end = deep + round_ * math.sin(alpha)  # how far under the pitch line the straight side ends
    if end <= r * math.sin(alpha) ** 2:
        join = math.hypot(r - end, end / tan)
    else:
        low, high = max(rb, rf), ra
        for _ in range(40):
            middle = (low + high) / 2
            low, high = (middle, high) if fillet(middle) > flank(middle) else (low, middle)
        join = high
    join = min(max(join, rf + 1e-3 * module), ra - 1e-3 * module)
    low = [(rf + (join - rf) * t * t, fillet(rf + (join - rf) * t * t)) for t in np.linspace(0, 1, 12)[1:-1]]
    first, last = math.sqrt(max(join * join - rb * rb, 0)), math.sqrt(ra * ra - rb * rb)
    up = [math.hypot(rb, t) for t in np.linspace(first, last, 10)]
    low = [(rf, min(u / r, pitch))] + low + [(join, flank(join))]
    up = [(join, flank(join))] + [(radius, flank(radius)) for radius in up[1:]]
    # a tooth on angle 0: the space beside it ends at +-pitch
    tip, root = pitch - up[-1][1], pitch - low[0][1]

    def side(points, way):
        return Edge.make_spline([at(radius, way * (pitch - gap)) for radius, gap in points])

    pieces = [side(low, -1), side(up, -1), Edge.make_three_point_arc(at(ra, -tip), at(ra, 0), at(ra, tip)),
              side(up[::-1], 1), side(low[::-1], 1)]
    if 2 * pitch - 2 * root > 1e-6:
        pieces.append(Edge.make_three_point_arc(at(rf, root), at(rf, pitch), at(rf, 2 * pitch - root)))
    return pieces, ra, rf


def _up(z):
    return Location((0, 0, z))


def spur(module, teeth, width, bore=0, pressure_angle=20, shift=0, helix=0, backlash=0, hub=None, keyway=None):
    """External gear. `shift` is the profile shift x module; under 17 teeth at 0 shift are undercut, as hobbed.

    `hub` is (diameter, length) on the +Z face. `keyway` is (width, depth into the hub from the bore), on +X,
    to be broached: DIN 6885 has the sizes.
    """
    z = whole(teeth, 6)
    mt, alpha = transverse(module, pressure_angle, helix)
    data = checked(width, teeth=z, module=module, pressure_angle=pressure_angle, shift=shift, helix=helix,
                   backlash=backlash, internal=False, rack=False)
    pieces, ra, rf = hobbed(module, z, pressure_angle, helix, shift, backlash)
    r = mt * z / 2
    reach = min(rf, hub[0] / 2) if hub else rf
    data |= {"pitch_diameter": 2 * r, "tip_diameter": 2 * ra, "root_diameter": 2 * rf,
             "base_diameter": 2 * r * math.cos(alpha)}
    gear = extruded(z, pieces, width, r, helix)
    long = width
    if hub:
        diameter, length = hub
        if not (diameter > bore and length > 0):
            raise ValueError(f"The hub is {hub}: give (diameter larger than the bore, length).")
        gear = gear.fuse(Solid.make_cylinder(diameter / 2, length).moved(_up(width)))
        long += length
    if bore:
        if not 0 < bore / 2 < reach:
            raise ValueError(f"The bore is {bore}: keep it under {2 * reach:.3g}, inside the roots and the hub.")
        gear -= Solid.make_cylinder(bore / 2, long + 2).moved(_up(-1))
    if keyway:
        wide, deep = keyway
        if not (bore and 0 < wide < bore and deep > 0 and math.hypot(bore / 2 + deep, wide / 2) < reach):
            raise ValueError(f"The keyway {keyway} needs a bore wider than it and has to stay inside the roots "
                             "and the hub.")
        slot = Solid.make_box(bore / 2 + deep, wide, long + 2)
        gear -= slot.translate((0, -wide / 2, -1))
    return finish(gear.solids()[0], data)


def ring(module, teeth, width, outer=None, pressure_angle=20, shift=0, helix=0, backlash=0):
    """Ring gear, teeth inside, to be shaped or broached; a space is centered on +X. `outer` is the outside diameter."""
    z = whole(teeth, 20)
    mt, alpha = transverse(module, pressure_angle, helix)
    r, pitch = mt * z / 2, math.pi / z
    rb = r * math.cos(alpha)
    tip, root = r - module * (ADDENDUM - shift), r + module * (DEDENDUM + shift)
    space = mt * math.pi / 2 + (2 * shift * module * math.tan(math.radians(pressure_angle)) + backlash) \
        / math.cos(math.radians(helix))
    half = space / (2 * r) + involute(alpha)

    def angle(radius):
        """Half the angle of a space."""
        return half - involute(math.acos(min(1, rb / radius)))

    if not (0 < angle(root) and angle(max(tip, rb)) < pitch):
        raise ValueError(f"A ring of {z} teeth with a shift of {shift:g} has pointed or no teeth: use less shift.")
    outer = outer or 2 * root + 6 * module
    if outer <= 2 * root:
        raise ValueError(f"The outer diameter is {outer}: make it more than {2 * root:.4g}, the root diameter.")
    start = max(tip, rb)
    first, last = math.sqrt(start * start - rb * rb), math.sqrt(root * root - rb * rb)
    radii = [math.hypot(rb, t) for t in np.linspace(first, last, 10)]
    low, high = angle(start), angle(root)

    def side(way):
        points = [at(radius, way * angle(radius)) for radius in radii]
        spline = Edge.make_spline(points if way < 0 else points[::-1])
        if tip >= rb:
            return [spline]
        radial = [at(tip, way * low), at(rb, way * low)]  # under the base circle the flank runs toward the axis
        line = Edge.make_line(*(radial if way < 0 else radial[::-1]))
        return [line, spline] if way < 0 else [spline, line]

    pieces = [*side(-1), Edge.make_three_point_arc(at(root, -high), at(root, 0), at(root, high)), *side(1),
              Edge.make_three_point_arc(at(tip, low), at(tip, pitch), at(tip, 2 * pitch - low))]
    data = checked(width, teeth=z, module=module, pressure_angle=pressure_angle, shift=shift, helix=helix,
                   backlash=backlash, internal=True, rack=False)
    data |= {"pitch_diameter": 2 * r, "tip_diameter": 2 * tip, "root_diameter": 2 * root, "base_diameter": 2 * rb}
    if helix:
        body = (Solid.make_cylinder(outer / 2, width) - extruded(z, pieces, width, r, helix)).solids()[0]
    else:
        rim = Wire([Edge.make_circle(outer / 2)])
        body = Solid.extrude(flat(rim, hole=outline(z, pieces)), (0, 0, width))
    return finish(body, data)


def rack(module, teeth, width, height=None, pressure_angle=20, helix=0, backlash=0):
    """Straight rack along +X from 0, pitch line on Y=0, teeth toward +Y, `height` from the back to the tips.

    A gear meshes with its axis at (n x pitch, pitch radius + shift x module), turned -90 degrees; the pitch
    is pi x module / cos(helix). With a helix the ends run along the teeth.
    """
    n = whole(teeth, 1)
    mt, alpha = transverse(module, pressure_angle, helix)
    p, tan = math.pi * mt, math.tan(alpha)
    tip, root = ADDENDUM * module, -DEDENDUM * module
    height = height or tip - root + 2.5 * module
    thick = p / 2 - backlash / math.cos(math.radians(helix))
    top, foot = thick / 2 - tip * tan, thick / 2 - root * tan
    if not (top > 0 and foot < p / 2 and height > tip - root):
        raise ValueError(f"The rack has pointed teeth or no back: use less backlash or a height over {tip - root:g}.")
    back = tip - height
    points = [(0, back), (0, root)]
    for i in range(n):
        middle = (i + 0.5) * p
        points += [(middle - foot, root), (middle - top, tip), (middle + top, tip), (middle + foot, root)]
    points += [(n * p, root), (n * p, back)]
    face = Face(Wire.make_polygon([(x, y, 0) for x, y in points], close=True))
    data = checked(width, teeth=n, module=module, pressure_angle=pressure_angle, shift=0, helix=helix,
                   backlash=backlash, internal=False, rack=True)
    data["pitch"] = p
    # right hand as on a gear seen from outside, teeth up: they lean toward -X with the height
    return finish(Solid.extrude(face, (-width * math.tan(math.radians(helix)), 0, width)), data)


def meshing(a, b):
    """(transverse module, pressure angle, working pressure angle, center distance) of gear `a` with `b`."""
    if a.internal or a.rack:
        raise ValueError("Give the pinion first, then the other gear, the ring, or the rack.")
    if (a.module, a.pressure_angle) != (b.module, b.pressure_angle):
        raise ValueError("The two have different modules or pressure angles and cannot mesh.")
    hand = a.helix if b.internal else -a.helix
    if abs(b.helix - hand) > 1e-9:
        raise ValueError(f"The helix of the second must be {hand:g} degrees to mesh with {a.helix:g}.")
    mt, alpha = transverse(a.module, a.pressure_angle, a.helix)
    if b.rack:
        return mt, alpha, alpha, mt * a.teeth / 2 + a.shift * a.module
    way = -1 if b.internal else 1
    count = b.teeth + way * a.teeth
    if count <= 0:
        raise ValueError("The ring needs more teeth than the pinion.")
    target = involute(alpha) + 2 * (b.shift + way * a.shift) * math.tan(math.radians(a.pressure_angle)) / count
    if target <= 0:
        raise ValueError("These profile shifts leave no working pressure angle: change them.")
    working = alpha
    for _ in range(40):  # Newton: the derivative of the involute function is tan^2
        working -= (involute(working) - target) / math.tan(working) ** 2
    return mt, alpha, working, mt * count / 2 * math.cos(alpha) / math.cos(working)


def pair(a, b):
    """(center distance, angle) for gear `a` as built and `b`, a gear or a ring: move `b` to X = distance,
    or to X = -distance for a ring, and turn it by the angle about its own axis. No backlash but that of the teeth.
    """
    if b.rack:
        raise ValueError("For a rack, see the docstring of rack().")
    distance = meshing(a, b)[3]
    return distance, 0.0 if b.internal else (180 - 180 / b.teeth) % (360 / b.teeth)


def contact(a, b):
    """(contact ratio, warnings) of pinion `a` with a gear, a ring, or a rack `b`, at the distance of `pair`.

    A warning says that the ratio is under 1.2, that it is lower than given because a gear is undercut, or that the
    pair interferes.
    """
    mt, alpha, working, distance = meshing(a, b)

    def along(gear):
        """From where the line of action touches the base circle to the tip."""
        return math.sqrt(max((gear.tip_diameter ** 2 - gear.base_diameter ** 2) / 4, 0))

    line, first = distance * math.sin(working), along(a)
    warnings = []
    if b.rack:
        line = a.pitch_diameter / 2 * math.sin(alpha)
        second = a.module * (ADDENDUM - a.shift) / math.sin(alpha)
        length = first - line + min(second, line)
        if second > line + 1e-6:
            warnings.append("Interferes: the rack's tips reach under the pinion's base circle. Use more teeth or shift.")
    elif b.internal:
        second = along(b)
        length = first - second + line
        if second < line - 1e-6 or b.tip_diameter < b.base_diameter or b.teeth - a.teeth < 8:
            warnings.append("Interferes: the ring's tips reach into the pinion's root, or the two counts are too "
                            "close. Use more teeth on the ring than on the pinion, or shift.")
    else:
        second = along(b)
        length = min(first, line) + min(second, line) - line
        if max(first, second) > line + 1e-6:
            warnings.append("Interferes: the tips of one reach under the base circle of the other. "
                            "Use more teeth or profile shift.")
        if distance - a.tip_diameter / 2 < b.root_diameter / 2 or distance - b.tip_diameter / 2 < a.root_diameter / 2:
            warnings.append("Interferes: a tip reaches into the other's root. Use less shift.")
    for gear in (a, b):
        # a hob takes the flank away below where the line of action touches the base circle
        need = ADDENDUM - gear.teeth * mt / a.module / 2 * math.sin(alpha) ** 2
        if not (gear.internal or gear.rack) and need - gear.shift > 0.01:
            warnings.append(f"The gear with {gear.teeth} teeth is undercut, so the contact ratio is lower than "
                            f"given. Use a shift of {math.ceil(need * 100) / 100:g} or more, or more teeth.")
    ratio = length / (math.pi * mt * math.cos(alpha))
    if ratio < 1.2:
        warnings.append(f"The contact ratio is {ratio:.2f}, under 1.2: use more teeth or less shift.")
    return ratio, warnings
