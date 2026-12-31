"""A two-stage 10:1 spur gearbox with its motor. Millimeters.

It is laid out flat, shafts along Z and the motor below, and stood up at the end.
Threaded holes have the thread's major diameter, so a screw touches its thread instead of cutting into it.
"""
import bd_materials
from bd_materials.finishes import anodize, black_oxide
from bd_warehouse.bearing import SingleRowDeepGrooveBallBearing
from bd_warehouse.fastener import HexNut, PlainWasher, SocketHeadCapScrew
from bd_warehouse.gear import InvoluteToothProfile
from bd_warehouse.retaining_ring import ExternalSnapRing, RetainingRingGroove
from bd_warehouse.shaft_key import ShaftKey
from build123d import *
from build123d import SkipClean
from motion import hinge

MODULE_1, PINION_1, GEAR_1, WIDTH_1 = 1, 18, 60, 8     # teeth, and the face width of the large gear
MODULE_2, PINION_2, GEAR_2, WIDTH_2 = 1.5, 18, 54, 12
ANGLE_1, ANGLE_2, BACKLASH = 30, -25, 0.05     # degrees to the next shaft, and extra center distance
OVERHANG, GAP, WEB = 2, 4, 5         # pinion past its gear at each end, gears to plates, web of the last gear

PLATE, SHOULDER = 6, 1               # thickness, and the lip behind a bearing
RIM, RIB, PAD, EDGE = 5, 5, 7.5, 0.6     # walls, radius around a bolt hole, broken edges
CORNER, SMALLEST = 3, 12             # pocket corners, and the core area below which a pocket is left out
STANDOFF, SPIGOT, SPIGOT_DEPTH = 12, 8, 2
SCREW_LENGTH, MOUNT_SCREW_LENGTH = 55, 10
M4, M4_CLEARANCE, M4_HEAD, M5_CLEARANCE = 4, 4.5, 8, 5.5

MOTOR_DIAMETER, MOTOR_LENGTH, MOTOR_BOSS, MOTOR_BOLTS = 58, 66, 20, 40
MOTOR_SHAFT, MOTOR_FLAT = 8, 3.5     # diameter, and the flat's distance from the axis
MIDDLE_SHAFT, MIDDLE_HEX, MIDDLE_BEARING = 8, 10, SingleRowDeepGrooveBallBearing("M8-22-7")
OUTPUT_SHAFT, OUTPUT_HEX, OUTPUT_BEARING = 10, 12, SingleRowDeepGrooveBallBearing("M10-26-8")
OUTPUT_LENGTH, KEY_LENGTH, KEY_DEPTH = 30, 20, 1.8
HUB, HUB_FLANGE, HUB_BOLTS = 24, 42, 33

# Heights, from the outer face of the back plate up to that of the front plate.
GEAR_1_Z = PLATE + GAP
PINION_1_Z, PINION_1_END = GEAR_1_Z - OVERHANG, GEAR_1_Z + WIDTH_1 + OVERHANG
PINION_2_Z = GEAR_1_Z + WIDTH_1
GEAR_2_Z = PINION_2_Z + OVERHANG
FLANGE_Z = GEAR_2_Z + (WIDTH_2 - WEB) / 2
PINION_2_END = GEAR_2_Z + WIDTH_2 + OVERHANG
FRONT = PINION_2_END + GAP + PLATE

MOTOR = Vector(0, 0)
MIDDLE = MOTOR + Vector(MODULE_1 * (PINION_1 + GEAR_1) / 2 + BACKLASH, 0).rotate(Axis.Z, ANGLE_1)
OUTPUT = MIDDLE + Vector(MODULE_2 * (PINION_2 + GEAR_2) / 2 + BACKLASH, 0).rotate(Axis.Z, ANGLE_2)
STANDOFFS = [Vector(*p) for p in ((-26, 26), (-20, -42), (36, -42), (114, -42), (118, 32), (76, 48))]
FRAME_HOLES = [Vector(8, -42), Vector(75, -42)]
RIBS = [(MOTOR, MIDDLE), (MIDDLE, OUTPUT), *((MOTOR, p) for p in (*STANDOFFS[1:3], FRAME_HOLES[0])),
        *((MIDDLE, STANDOFFS[i]) for i in (0, 2, 5)), *((OUTPUT, p) for p in (*STANDOFFS[2:], FRAME_HOLES[1]))]

BLACK_ALUMINUM = bd_materials.factory("alu_g6061_t6")(finish=anodize("#25272b"))
HARD_ALUMINUM = bd_materials.factory("alu_g7075_t6")(finish=anodize("#7c8288"))
BLACK_STEEL = bd_materials.factory("alloy_steel")(finish=black_oxide())


def named(shape, label, material, process=None):
    shape.label, shape.material, shape.process = label, bd_materials.resolve(material), process
    return shape


def rod(diameter, start, end):
    base = (Align.CENTER, Align.CENTER, Align.MIN)
    return Pos(Z=min(start, end)) * Cylinder(diameter / 2, abs(end - start), align=base)


def turned(diameter, start, end):
    return chamfer(rod(diameter, start, end).edges().filter_by(GeomType.CIRCLE), EDGE)


def prism(sketch, start, end):
    return Pos(Z=start) * extrude(sketch, end - start)


def hexagon(flats):
    return RegularPolygon(flats / 2, 6, major_radius=False)


def windows(region, keep):
    """Openings with corners a 4 mm end mill can cut. Both areas leave out CORNER, which comes back here."""
    return [offset(face, CORNER) for face in (region - keep).faces() if face.area > SMALLEST]


def plate(label, outline, outside, inward, motor_pad, motor_holes):
    """A side plate. `outside` is the height of its outer face, `inward` is 1 or -1, toward the gears."""
    def at(depth):
        return outside + inward * depth

    seats = [(MIDDLE, MIDDLE_BEARING), (OUTPUT, OUTPUT_BEARING)]
    pads = [(MOTOR, motor_pad / 2), *((p, PAD) for p in STANDOFFS + FRAME_HOLES),
            *((p, bearing.outer_diameter / 2 + RIM) for p, bearing in seats)]
    keep = [Pos(p) * Circle(radius + CORNER) for p, radius in pads]
    keep += [trace(Line(start, end), RIB + 2 * CORNER) for start, end in RIBS]
    cuts = [prism(pocket, at(0), at(PLATE)) for pocket in windows(offset(outline, -RIM - CORNER), keep)]
    cuts += [Pos(p) * rod(M5_CLEARANCE, at(0), at(PLATE)) for p in STANDOFFS + FRAME_HOLES]
    cuts += [Pos(p) * rod(SPIGOT, at(PLATE - SPIGOT_DEPTH), at(PLATE)) for p in STANDOFFS]

    body = prism(outline, at(0), at(PLATE))
    body = chamfer(body.edges().group_by(Axis.Z)[0] + body.edges().group_by(Axis.Z)[-1], EDGE)
    for p, bearing in seats:
        back = bearing.thickness + SHOULDER
        body += Pos(p) * rod(bearing.outer_diameter + 2 * RIM, at(PLATE), at(back))
        cuts += [Pos(p) * rod(bearing.outer_diameter, at(0), at(bearing.thickness)),
                 Pos(p) * rod(bearing.bearing_dict["Da"], at(0), at(back))]
    return named(body - cuts - motor_holes, label, "alu_g6061_t6", "mill")


def standoff():
    """A turned spacer. Its ends sit in the plates and line them up."""
    body = turned(STANDOFF, PLATE, FRONT - PLATE) + rod(SPIGOT, PLATE - SPIGOT_DEPTH, FRONT - PLATE + SPIGOT_DEPTH)
    waist = rod(STANDOFF, PLATE + 8, FRONT - PLATE - 8) - rod(STANDOFF - 2, 0, FRONT)
    return named(body - waist - rod(M5_CLEARANCE, 0, FRONT), "GBX-103 Standoff", BLACK_ALUMINUM, "turn")


def frame():
    circles = [(MOTOR, 33), (MIDDLE, 34), (OUTPUT, 45), *((p, PAD + 0.5) for p in STANDOFFS)]
    outline = make_hull([(Pos(p) * Circle(radius)).edge() for p, radius in circles])
    motor_mount = [rod(MOTOR_BOSS, 0, PLATE)]
    motor_mount += [p * (rod(M4_CLEARANCE, 0, PLATE) + rod(M4_HEAD, PLATE / 2, PLATE)) for p in MOTOR_BOLT_CIRCLE]
    post = standoff()
    return [plate("GBX-101 Front Plate", outline, FRONT, -1, MODULE_1 * PINION_1 + 16, [rod(24, 0, FRONT)]),
            plate("GBX-102 Back Plate", outline, 0, 1, MOTOR_BOLTS + 12, motor_mount),
            *(Pos(p) * post for p in STANDOFFS)]


def driven(angle, direction, driver, teeth):
    """The angle of a gear in mesh with a driver turned by `angle`; `direction` points from the driver to it."""
    return direction + 180 + 180 / teeth - (angle - direction) * driver / teeth


def gear(label, module, teeth, width, holes, material, spokes=0, window=0, web=None):
    """An involute gear. Spokes leave openings from the diameter `window` outward; a `web` is thinner than the rim."""
    tooth = InvoluteToothProfile(module, teeth, 20, root_fillet=module / 4)
    outline = Wire([edge for turn in PolarLocations(0, teeth) * tooth for edge in turn.edges()])
    rim = module * (teeth - 2.5) - 8
    if spokes:
        arm = Rectangle(rim, RIB + 2 * CORNER, align=(Align.MIN, Align.CENTER))
        ring = Circle(rim / 2 - 1.5 - CORNER) - Circle(window / 2 + CORNER)
        holes = holes + windows(ring, PolarLocations(0, spokes) * arm)
    body = Solid.extrude(Face(outline, [hole.face().outer_wire() for hole in holes]), (0, 0, width))
    if web:
        with SkipClean():  # cleaning hundreds of tooth faces takes seconds and changes nothing
            body -= [rod(rim, 0, (width - web) / 2), rod(rim, (width + web) / 2, width)]
    return named(body, label, material, "gear")


def ball_bearing(catalog, label):
    """A catalog bearing as one part, with the grooves its balls run in."""
    outer, inner, *balls = catalog.children
    groove = Torus(catalog.race_center_radius, 1.02 * catalog.roller_diameter / 2)
    pieces = [solid for shape in (outer - groove, inner - groove, *balls) for solid in shape.solids()]
    return named(Pos(Z=catalog.thickness / 2) * Compound(pieces), label, "alloysteel.g52100_hardened_low_tempered",
                 "bought")


def retaining_rings(size, *grooves):
    """Rings opened to their grooves, as fitted, and the cutters for them. A groove is (height, 1 up or -1 down)."""
    ring = ExternalSnapRing(str(size))
    cutter = RetainingRingGroove(ring)
    thickness = ring.ring_dict["s"]
    ring = named(ring - rod(cutter.groove_diameter, -1, 9), f"{size} mm Retaining Ring", "spring_steel", "bought")
    return ([Pos(Z=z if up > 0 else z - thickness) * ring for z, up in grooves],
            [Pos(Z=z if up > 0 else z - cutter.groove_width) * cutter for z, up in grooves])


def spacer(label, diameter, bore, length):
    return named(turned(diameter, 0, length) - prism(bore, 0, length), label, "brass_c360_half_hard", "millturn")


def shaft(label, diameter, flats, bearing, end, cuts):
    """A hexagon shaft with round ends. Its shoulders and two retaining rings hold both bearings."""
    body = turned(diameter, -3, end) + prism(hexagon(flats), bearing.thickness, FRONT - bearing.thickness)
    return named(body - cuts, label, "alloy_steel", "millturn")


ON_MOTOR = Pos(MOTOR)
TURN = driven(0, ANGLE_1, PINION_1, GEAR_1)
ON_MIDDLE = Pos(MIDDLE) * Rot(Z=TURN)
ON_OUTPUT = Pos(OUTPUT) * Rot(Z=driven(TURN, ANGLE_2, PINION_2, GEAR_2))
MOTOR_BOLT_CIRCLE, HUB_BOLT_CIRCLE = PolarLocations(MOTOR_BOLTS / 2, 4, 45), PolarLocations(HUB_BOLTS / 2, 6)
MOTOR_BORE = Circle(MOTOR_SHAFT / 2) - Pos(Y=MOTOR_FLAT) * Rectangle(MOTOR_SHAFT, 2, align=(Align.CENTER, Align.MIN))
MOUNT_SCREW = SocketHeadCapScrew("M4-0.7", MOUNT_SCREW_LENGTH)
named(MOUNT_SCREW, f"M4x{MOUNT_SCREW_LENGTH} Socket Head Screw", BLACK_STEEL, "bought")


def motor():
    can = turned(MOTOR_DIAMETER, -MOTOR_LENGTH, 0) + turned(24, -MOTOR_LENGTH - 3, 0) + turned(MOTOR_BOSS, -5, 2.5)
    can -= [*(place * Pos(Z=-MOTOR_LENGTH / 2) * Box(3, 4.5, 40) for place in PolarLocations(MOTOR_DIAMETER / 2, 24)),
            *(place * rod(6, -MOTOR_LENGTH, -MOTOR_LENGTH + 4) for place in PolarLocations(20, 10)),
            *(place * rod(M4, -MOUNT_SCREW_LENGTH, 0) for place in MOTOR_BOLT_CIRCLE), rod(MOTOR_SHAFT, -60, 5)]
    return [ON_MOTOR * named(can, "GBX-201 Motor Housing", BLACK_ALUMINUM, "bought")]


def input_shaft():
    rings, grooves = retaining_rings(MOTOR_SHAFT, (PINION_1_Z, -1), (PINION_1_END, 1))
    end = PINION_1_END + 2.5
    rotor = turned(MOTOR_SHAFT, -60, end) - prism(Circle(MOTOR_SHAFT) - MOTOR_BORE, 5, end) - grooves
    pinion = gear(f"GBX-302 Stage 1 Pinion {PINION_1}T", MODULE_1, PINION_1, WIDTH_1 + 2 * OVERHANG,
                  [MOTOR_BORE], BLACK_STEEL)
    rotor = named(rotor, "GBX-301 Motor Shaft", "alloy_steel", "bought")
    return [ON_MOTOR * part for part in (rotor, Pos(Z=PINION_1_Z) * pinion, *rings)]


def middle_shaft():
    rings, grooves = retaining_rings(MIDDLE_SHAFT, (0, -1), (FRONT, 1))
    bearing, far = ball_bearing(MIDDLE_BEARING, "608 Ball Bearing"), FRONT - MIDDLE_BEARING.thickness
    bore = hexagon(MIDDLE_HEX)
    pinion = gear(f"GBX-403 Stage 2 Pinion {PINION_2}T", MODULE_2, PINION_2, WIDTH_2 + 2 * OVERHANG,
                  [bore], BLACK_STEEL)
    large = gear(f"GBX-402 Stage 1 Gear {GEAR_1}T", MODULE_1, GEAR_1, WIDTH_1, [bore], HARD_ALUMINUM,
                 spokes=5, window=22)
    side = spacer("GBX-404 Middle Spacer", 15, bore, far - PINION_2_END)
    on_shaft = [
        Pos(Z=GEAR_1_Z) * large, Pos(Z=PINION_2_Z) * pinion,
        shaft("GBX-401 Middle Shaft", MIDDLE_SHAFT, MIDDLE_HEX, MIDDLE_BEARING, FRONT + 3, grooves),
        Pos(Z=MIDDLE_BEARING.thickness) * side, Pos(Z=PINION_2_END) * side, bearing, Pos(Z=far) * bearing, *rings]
    return [ON_MIDDLE * part for part in on_shaft]


def output_gear():
    holes = [Circle(HUB / 2), *(place * Circle(M4_CLEARANCE / 2) for place in HUB_BOLT_CIRCLE)]
    large = gear(f"GBX-504 Stage 2 Gear {GEAR_2}T", MODULE_2, GEAR_2, WIDTH_2, holes, HARD_ALUMINUM,
                 spokes=6, window=47, web=WEB)
    hub = turned(HUB_FLANGE, PINION_2_Z, FLANGE_Z) + turned(HUB, PINION_2_Z, GEAR_2_Z + WIDTH_2)
    hub -= [prism(hexagon(OUTPUT_HEX), 0, FRONT), *(place * rod(M4, 0, FRONT) for place in HUB_BOLT_CIRCLE)]
    return [Pos(Z=GEAR_2_Z) * large, named(hub, "GBX-505 Output Hub", "alloy_steel", "millturn"),
            *(place * Pos(Z=FLANGE_Z + WEB) * MOUNT_SCREW for place in HUB_BOLT_CIRCLE)]


def output_shaft():
    rings, grooves = retaining_rings(OUTPUT_SHAFT, (0, -1), (FRONT, 1))
    bearing, far = ball_bearing(OUTPUT_BEARING, "6000 Ball Bearing"), FRONT - OUTPUT_BEARING.thickness
    bore, end = hexagon(OUTPUT_HEX), FRONT + OUTPUT_LENGTH
    near, hub_end = OUTPUT_BEARING.thickness, GEAR_2_Z + WIDTH_2
    key = Rot(-90, 0, 90) * ShaftKey(OUTPUT_SHAFT, KEY_LENGTH)
    key = Pos(0, OUTPUT_SHAFT / 2 - KEY_DEPTH, end - 2 - KEY_LENGTH / 2) * key
    on_shaft = [
        shaft("GBX-501 Output Shaft", OUTPUT_SHAFT, OUTPUT_HEX, OUTPUT_BEARING, end,
              [*grooves, key, rod(M4, end - 10, end)]),
        Pos(Z=near) * spacer("GBX-502 Output Rear Spacer", 18, bore, PINION_2_Z - near),
        Pos(Z=hub_end) * spacer("GBX-503 Output Front Spacer", 18, bore, far - hub_end),
        named(key, f"3x3x{KEY_LENGTH} Parallel Key", "alloy_steel", "bought"), bearing, Pos(Z=far) * bearing, *rings]
    return [ON_OUTPUT * part for part in (*on_shaft, *output_gear())]


def hardware():
    screw = SocketHeadCapScrew("M5-0.8", SCREW_LENGTH)
    named(screw, f"M5x{SCREW_LENGTH} Socket Head Screw", BLACK_STEEL, "bought")
    washer, nut = PlainWasher("M5", "iso7089"), HexNut("M5-0.8")
    washer.label, nut.label = "M5 Washer", "M5 Hex Nut"
    under = washer.washer_thickness
    stack = [Pos(Z=FRONT + under) * screw, Pos(Z=FRONT) * washer, Pos(Z=-under) * washer,
             Pos(Z=-under - nut.nut_thickness) * nut]
    return [*(place * Pos(Z=PLATE / 2) * MOUNT_SCREW for place in MOTOR_BOLT_CIRCLE),
            *(Pos(p) * part for part in stack for p in STANDOFFS)]


def turning(label, parts, center, joint, follows=None):
    return hinge(Compound(label=label, children=parts), Axis(center, (0, 0, 1)), joint, follows=follows)


result = Compound(label="GBX-000 Gearbox", children=[
    Compound(label="GBX-100 Frame", children=frame()), Compound(label="GBX-200 Motor", children=motor()),
    turning("GBX-300 Input Shaft", input_shaft(), MOTOR, "Motor"),
    turning("GBX-400 Middle Shaft", middle_shaft(), MIDDLE, "Middle Shaft", ("Motor", -PINION_1 / GEAR_1)),
    turning("GBX-500 Output Shaft", output_shaft(), OUTPUT, "Output", ("Middle Shaft", -PINION_2 / GEAR_2)),
    Compound(label="GBX-600 Hardware", children=hardware())])
result.location = Pos(Z=50) * Rot(X=90)
