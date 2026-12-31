# Library

What a script can import by name. Written by `library/test_reference.py` from the modules themselves.

## sheet_metal

Bent sheet metal parts for build123d scripts, with their flat pattern. Millimeters and degrees.

- `Sheet(thickness, radius, k=0.44, relief=None)`: One part cut from one sheet. Start with panel(), bend flanges off it, then take folded() or flat().
  - `.panel(outline)`: The base panel: a Face or Sketch on XY. The metal grows to +Z.
  - `.setback(angle=90)`: Distance from the tangent line to the outside mold line. Above 90 degrees, to the outside of the bend.
  - `.flat()`: The flat pattern: one Face on XY.
  - `.bend_lines()`: (edge on the flat pattern, angle, "up" or "down") for the middle of each bend zone.
  - `.folded()`: The bent part: one Solid with .process = "bend", .flat and .bends. Later booleans drop all three.
  - `.tabs(edge_length, count, tab, clearance=0.1)`: Tabs to add to an outline, standing on y = 0: move them to its outer edge. tab is (width, thickness of the panel with the slots). The clearance is all in the slots.
  - `.slots(edge_length, count, tab, clearance=0.1)`: Slots to subtract from the mating panel, centered on y = 0. tab is (width, thickness of the panel with the tabs).
- `Panel(sheet, outline, in_space, in_flat)`: A flat area of the part, in its own x and y. In a flange, y = 0 is the bend and "top" is away from it.
  - `.flange(edge, length=None, angle=90, up=True, start=0, end=0, outline=None)`: Bend a flange off an edge ("left", "right", "top", "bottom" or an Edge of the outline). The edge is the tangent line where the bend starts, so a 90 degree flange adds radius + thickness beyond it. length is the flat length after the bend. start and end are left free at the ends of the edge; start is the end with the smaller x (then y). An outline replaces length: x runs along the edge from the middle of that span, to the right as seen looking out over the edge, and y away from the bend. The bend is as wide as the outline's edge on y = 0.

## stock

Plates and tubes that a shop can cut. Millimeters and degrees.

Outlines are one Face or Sketch in the XY plane. Tubes run along +Z from z = 0, centered on the Z axis, with
width along X and height along Y: "right" is +X, "left" -X, "top" +Y, "bottom" -Y. Cut a tube (holes, miter,
cope) before you move it.

- `rounded(outline, tool)`: The outline with every inside corner rounded to a radius of tool / 2 or more, tool in mm. A cutout must be wider than the tool (a round hole may be its size). A blind notch in a cutout that is narrower than the tool is filled in.
- `truss(outline, nodes, rib, corner, pads=None, least=50)`: The outline with triangular pockets between the nodes. Lengths in mm, `least` in mm2. nodes: (x, y) or (x, y, pad_radius), usually hole centers; `pads` is the radius for those without one (default: rib). Ribs of width `rib` follow a Delaunay triangulation of the nodes and points on the outline.
- `isogrid(outline, side, rib, corner, keep=(), least=50)`: The outline with a grid of equilateral pockets of `side` mm. keep: (x, y, radius) zones left solid.
- `plate(outline, thickness)`: The outline extruded to +Z by `thickness` mm.
- `gusset(points, hole, thickness=None, margin=8)`: A joint plate around holes at `points`, `margin` mm of material outside each hole. hole: one diameter, or one for each point, in mm. Without a thickness the result is the flat outline.
- `box_tube(width, height, wall, length, corner=None)`: A rectangular tube. corner: outside corner radius in mm, default 1.5 x wall (steel); 0 is sharp. The inside radius is corner - wall, or sharp if that is not positive.
- `round_tube(diameter, wall, length)`: A round tube of outside `diameter` mm.
- `angle(width, height, wall, length)`: A sharp cornered angle with its legs on the left and bottom.
- `channel(width, height, wall, length)`: A sharp cornered channel, web on the bottom, open to the top.
- `holes_along(tube, side, diameter, pitch, start, rows=1, row_pitch=None, through=True)`: The cutters for holes along one side of a tube; subtract the result from the tube. The first hole is `start` mm from the low end, then every `pitch` mm. Rows are centered on the side. through=True cuts both walls, False only the named one (the cutter stops at the tube axis).
- `miter(tube, end, angle, long='top')`: The tube with its "start" (low z) or "end" cut `angle` degrees from square. The `long` side, "top", "bottom", "left", or "right", keeps the full length.
- `cope(tube, end, other_diameter, angle=90)`: A round tube with its "start" (low z) or "end" fitted to a tube of `other_diameter` mm that meets it at `angle` degrees. The other tube's axis lies in the XZ plane and crosses this axis at the present end, so the length stays the length to its centerline.

## machining

Cutters and turned parts that can be machined. Millimeters.

A cutter starts at Z=0 and goes down into the part: move it to the face, then subtract it.

- `pocket(outline, depth, tool, floor_radius=0)`: Cutter for a pocket milled with an end mill of diameter `tool`; `outline` lies on Z=0.
- `relieved(outline, tool)`: The outline with dog-bone corners, so that a sharp-cornered part seats in `pocket(...)` of it.
- `fit_size(diameter, fit)`: (smallest, largest) hole diameter in mm: "press" is P7, "slide" is H7, "loose" is F8.
- `bore(diameter, depth, fit)`: Cutter for a bearing or pin seat, at the middle of the tolerance.
- `tapped(size, depth, blind=True)`: Tap drill cutter. `depth` is the thread depth if blind, else the thickness to drill through.
- `engagement(size, material)`: Least thread depth in mm for "steel", "aluminum", or "plastic".
- `shaft(steps, chamfer=0.5, undercuts=False)`: Turned shaft from Z=0 up: `steps` is [(diameter, length), ...].
- `groove(diameter, width, depth, z)`: Ring cutter from `z` to `z + width` on a shaft. For DIN 471 rings, bd_warehouse has RetainingRingGroove.
- `keyway(width, depth, length, diameter, z)`: Keyseat cutter with round ends on the +X side of a shaft, `length` overall from `z` up. For DIN 6885 sizes, bd_warehouse has Keyway(ShaftKey(diameter, length)).

## printing

Features that print well on an FDM printer. Millimeters, printed upward along +Z.

- `clearance(fit)`: Gap per side between printed parts, "tight", "slide", or "loose". It depends on the printer and material: print a test pair.
- `teardrop(diameter, length, axis='X', flat=False)`: Cutter for a horizontal hole without support, centered on the origin. `flat` bridges the top.
- `insert_boss(size, height, wall=None)`: (add, cut) for a heat-set insert boss from Z=0 up to `height`; the insert goes in from the top.
- `gusset(size, thickness)`: Triangular brace under an overhang: wall at X=0, overhang at Z=0, 45 degree underside.
- `bridged_counterbore(size, depth, layer=0.2, length=100)`: Counterbore cutter that faces the bed (Z=0, going up) and prints without support. Above the counterbore, one layer leaves two bridges beside the hole and the next closes them to a square, so every bridge spans between printed material. `length` is from the bed face.

## strength

Static stress of one part for build123d scripts. Millimeters, N, MPa, degrees.

    study(part, fixed=part.faces().sort_by(Axis.X)[0], loads=[force(end, (0, 0, -100))])
    print(solve(part).safety)

One part at a time: nothing is assembled, so give what the neighbors do to it as loads by hand. Fixed faces
are clamped, which is stiffer than any real bolt or weld. Buckling is not checked.

E, nu, yield, and density come from material=dict(E=, nu=, yield_=, density=) (MPa, MPa, g/cm3), else from
the name in material= or part.material. PLA, PETG, ABS, and ASA take the printed strength across layers, the
weaker direction. Every other bd_materials name takes the catalog's lowest yield of the bulk material, which
is more than a print of it holds.

- `force(faces, vector)`: A total force (x, y, z) in N, spread evenly over the faces.
- `pressure(faces, p)`: A pressure in MPa, pushing into the faces.
- `torque(faces, nmm, axis)`: A torque in N mm about axis, an Axis or (point, direction), right-hand rule. The force on the faces runs around the axis and grows with the distance from it, so faces away from the axis are pushed like a crank. On the bare end of a thin tube that bends the walls: join the plate or hub that brings the torque to the part, and put the torque on that.
- `acceleration(vector)`: A pull on the whole mass in g, like gravity: (0, 0, -1) is the part's own weight.
- `study(part, fixed, loads, safety=2, deflection=None, material=None)`: Put the study on the part and return it. fixed and the faces of loads are faces of this part. Vectors are given as the part stands now. They are kept in the part's own frame, so the study still holds after the part is moved or turned. A boolean makes a new part without a study.
- `solve(part)`: The answer for the study on the part: safety, stress, peak, where, deflection, ok, notes and more. where is in the part's own frame. Answers are kept in the folder LIVE_CAD_KEEP when that is set.

## lighten

Take material away where it carries little, and size what stays by the stress. Millimeters, newtons, MPa.

Plate and tube loads lie in the plane of the walls; forces across a plate are not covered. A plate in net
compression is also checked for buckling as one wide column with a free end; twisting sideways and shear
buckling of the whole plate are not. The safety of pocketed plates and cut tubes is lowered for the corner and
node stresses that the plate grid and the tube truss do not see; confirm a part that matters with strength.solve.

- `plate(outline, thickness, material, fixed, loads, keep=(), safety=2, tool=4, rib=None, pattern='truss', deflection=None)`: The outline with pockets, the lightest that passes. See the module text for what is covered. fixed: holes that hold it, each (x, y, radius). loads: [((x, y, radius), (fx, fy) in N), ...]. keep: circles (x, y, radius) that stay solid. Returns .face, .before and .after (g), .safety, .deflection (mm), .rounds.
- `tube(width, height, wall, length, material, bending=(0, 0), shear=(0, 0), axial=0, torsion=0, keep=(), safety=2, tool=4)`: A box tube with truss cutouts. bending (Mx, My) and torsion in N mm, shear (Fx, Fy) and axial in N. The loads count over the whole length. The deflection is that of a cantilever under the end moments, and the axial force counts as compression on that cantilever (Euler with a free end). The safety of a cut tube is its truss stress raised for the bending at the nodes. keep: [(from, to), ...] along the length stay closed. Returns .part, .before and .after (g), .safety, .deflection (mm), .rounds.
- `search(make, ranges, study, start=None, most=16)`: The lightest values of `make` that pass strength.solve, with at most `most` solves. make(**values) gives the part, and study(part) puts a strength.study on it and returns it. ranges: {name: (low, high, step)}. Returns .part, .values, .rounds (volume in mm3, safety, note).
- `pockets(part, face, floor, rib, tool, cell, keep=())`: The part with a grid of square pockets cut into a flat face, leaving `floor` below and `rib` between. keep: (x, y, radius) left solid, in the face's plane; on a face that looks up or down x and y are the world x and y. Pockets go at most 5 x tool deep and skip anything that would break into another feature.
- `hollow(part, wall, rib, cell, openings=())`: A printed part as a shell with a square grid of ribs inside, running along Z. openings: faces left open.
- `solve(face, thickness, material, fixed, loads, h=None)`: .safety, .deflection (mm), .stress (MPa) of a flat plate as it is; h is the cell size in mm.

## wiring

Wires, cables, and harnesses as parts with their lengths. Millimeters, amps, volts, ohms, grams.

A route is a list of points. A point is (x, y, z), or ((x, y, z), direction), or ((x, y, z), direction, lead).
At the first and last point the direction is the way the wire leaves that point, so both pins of a connector
take the direction out of the connector. At a point between, it is the direction of travel. `lead` is the
straight length there in mm. A bend is the radius of the centerline.

- `wire(gauge, points, name, start='', end='', color='red', bend=None, moving=False, allowance=ALLOWANCE, diameter=None)`: One insulated wire. `start` and `end` say what it joins; `diameter` overrides the typical one. `part.wire["length"]` is the cut length: the route plus `allowance` mm at each end.
- `cable(points, diameter, bend=None, label=None, color=None)`: A round solid of `diameter` along the points, or along a Wire from route() or chain(). The bend is 4 x the diameter unless given.
- `ribbon(points, wires, pitch=1.27, gauge=28, label='ribbon', bend=None, across=None, color='gray', allowance=ALLOWANCE)`: Flat cable: one wire per conductor, side by side along the route. `wires` is a count or a list of names. `across` is the width direction at the start. The default pitch and gauge are the usual 1.27 mm, 28 AWG.
- `Harness(trunk, label='harness', bend=None, sleeve=0.0, fill=0.7, allowance=ALLOWANCE, moving=False)`: Wires that run together: a trunk route, branches that leave it, and the wires between their ends. The places a wire can join are "start" and "end" of the trunk and the branch names. `bend` is used for every corner; without it each run takes 4 x (15 x when `moving`) its bundle diameter.
  - `.branch(name, points)`: A run that leaves the trunk at points[0], a point on or beside the trunk, to the last point.
  - `.add(name, gauge, start, end, color='red', pins=None, diameter=None)`: A wire from one place to another. `pins` is (from label, to label) for the wire list.
  - `.diameter(wires)`: The bundle diameter over these wire dicts, sleeve included.
  - `.segments()`: One dict per run between taps: name, diameter, length, wire names.
  - `.wires(current=0)`: The wire list. `current` in amps (one number, or a dict by wire name) gives each voltage drop.
  - `.mass()`: Grams of all wires at their cut lengths. The sleeve is not counted.
  - `.clips(every)`: (position, direction, bundle diameter) of clips or ties no more than `every` mm apart on each run.
  - `.build(detail=False)`: A Compound with one bundle solid per run, or with `detail` one solid per wire.
- `chain(start, end, length, bend, up=None)`: A service loop: a Wire of exactly `length` mm (within 0.5%) from `start` to `end`, for cable(). `start` and `end` are (point, direction out of that end). Call it again with the ends of another joint angle and the same length. `up` is the side the loop bulges to.
- `route(points, bend)`: A Wire of straight runs and tangent arcs of radius `bend` through the points.
- `block(size, pins, pitch, label='connector', color='gray')`: A plain stand-in connector: a box of `size` (x, y, z) on z = 0 with a row of pins along X on its top.
- `pins(part)`: (point, direction out) of each pin of a block where it is now, ready to use in a route.
- `bend_radius(diameter, moving=False)`: The smallest centerline radius for a wire or cable of this outside diameter.
- `gauge_data(gauge)`: AWG number, or metric as "0.75 mm2". Diameters and amps between table sizes are interpolated. amps is for one wire in open air; take much less in a bundle.

## motion

Joints, so that a machine can move. Millimeters and degrees.

    hinge(arm, Axis((0, 0, 400), (0, 1, 0)), "Shoulder", limits=(-30, 110))
    slide(carriage, Axis.Z, "Lift", limits=(0, 600))
    hinge(gear, Axis((36, 0, 0), (0, 0, 1)), "Second Gear", follows=("Motor", -18 / 54))

A joint belongs to the part or labeled Compound that moves, and everything in it moves along. How the model is
built is 0 on every joint. A joint inside something that moves is carried by it; `on` names another joint that
carries it. `follows` is (joint, ratio), for gears, belts, racks, and screws: this joint's value is the ratio times
the value of that one. When a name comes up more than once, such as in four equal legs, the closest one in the tree is
meant. Give a joint last, like a material: a boolean makes a new part without it.

- `hinge(thing, axis, name, limits=None, on=None, follows=None)`: `thing` turns about the axis, which is given as the thing stands now. Positive is by the right-hand rule.
- `slide(thing, axis, name, limits=None, on=None, follows=None)`: `thing` moves along the axis. To follow a hinge, the ratio is in mm per degree.

## keep

Keep a part until its own source changes, so that editing one plate does not rebuild a whole machine.

    from keep import kept

    @kept
    def side_plate(width, rib):
        ...
        return part

    screw = kept(lambda size, length: SocketHeadCapScrew(size, length))

A call returns a copy of the kept result while its code, the globals it uses, the modules it imports and its
arguments are unchanged. A kept function must depend on nothing else: what it reads from a file, the clock or a
random number is not noticed. What it does besides returning (printing, appending to a list) does not happen
again. Results stay in memory and, when LIVE_CAD_KEEP names a folder, on disk.

- `kept(function)`: Call `function` again only when something it depends on has changed. See the module's docstring.
