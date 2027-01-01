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

## bought

Light stand-ins for bought parts: ball bearings, retaining rings, and dowel pins. Millimeters and degrees.

Bearing sizes follow ISO 15 (radial) and ISO 104 (thrust), with common miniature, inch, and flanged ones; rings
follow DIN 471 (shafts) and DIN 472 (bores). The numbers were checked against makers' tables. Every part is one
solid on the Z axis with `label`, `material`, and `process = "bought"`. What is inside a bearing, and the width and
lugs of a ring, are drawn simply. `nema_mount(17)` gives the sizes a motor is mounted by. Parallel keys are in bd_warehouse: `ShaftKey(shaft_diameter, length)`.

- `bearing(name, closed=True)`: A ball bearing centered on the origin. `closed` has shields; open shows the balls, as one faceted ring. Corner radii are drawn as chamfers of that size. "6004", "608", "R8", "F688" (flanged: the flange is flush with the -Z face), "51104" (thrust: two washers, `closed` changes nothing).
- `bearing_size(name, closed=True)`: (bore, outer diameter, width) of a bearing in mm; a few are narrower when open (`closed=False`).
- `bearings(bore=None, outer=None)`: Names of the bearings there are, of that bore and outer diameter if given.
- `shaft_ring(d)`: DIN 471 ring as it sits in its groove on a shaft of `d` mm, centered on its thickness.
- `bore_ring(D)`: DIN 472 ring as it sits in its groove in a bore of `D` mm, centered on its thickness.
- `shaft_groove(d)`: Cutter for the groove of `shaft_ring(d)`, centered on z = 0: move both to the same place.
- `bore_groove(D)`: Cutter for the groove of `bore_ring(D)`, centered on z = 0: move both to the same place.
- `dowel_pin(d, length)`: ISO 8734 hardened dowel pin (m6, drawn at `d`) with small chamfers, from z = -length/2 to length/2.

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
- `tapped(size, depth, blind=True)`: Tap drill cutter, for "M5" or "1/4-20". `depth` is the thread depth if blind, else the thickness to drill through.
- `engagement(size, material)`: Least thread depth in mm for "steel", "aluminum", or "plastic".
- `screw_length(size, grip, hold, kind=None)`: The shortest standard screw length that has `hold` mm of thread past `grip` mm, such as the plates it clamps. Both are measured from under the head, and from the top of a countersunk head. `kind` is a screw type of bd_warehouse: socket head cap screws, "iso4762" or "asme_b18.3", when it is not given. The inch table of bd_warehouse starts at 3/4 in: shorter inch screws are sold, so check a short inch joint yourself.
- `shaft(steps, chamfer=0.5, undercuts=False)`: Turned shaft from Z=0 up: `steps` is [(diameter, length), ...].
- `groove(diameter, width, depth, z)`: Ring cutter from `z` to `z + width` on a shaft. For DIN 471 rings, bd_warehouse has RetainingRingGroove.
- `keyway(width, depth, length, diameter, z)`: Keyseat cutter with round ends on the +X side of a shaft, `length` overall from `z` up. For DIN 6885 sizes, bd_warehouse has Keyway(ShaftKey(diameter, length)).

## gears

Involute gears for hobbing, shaping, or broaching. Millimeters and degrees.

A gear lies from Z=0 to its width, its axis on Z, with a tooth centered on +X. A positive helix angle is a right
hand; with a helix, the module and the pressure angle are those of the cutter. `backlash` thins each tooth by that
much on the pitch circle. Each gear is one solid with the process "gear": give it a label and a material.

- `spur(module, teeth, width, bore=0, pressure_angle=20, shift=0, helix=0, backlash=0, hub=None, keyway=None)`: External gear. `shift` is the profile shift x module; under 17 teeth at 0 shift are undercut, as hobbed. `hub` is (diameter, length) on the +Z face. `keyway` is (width, depth into the hub from the bore), on +X, to be broached: DIN 6885 has the sizes.
- `ring(module, teeth, width, outer=None, pressure_angle=20, shift=0, helix=0, backlash=0)`: Ring gear, teeth inside, to be shaped or broached; a space is centered on +X. `outer` is the outside diameter.
- `rack(module, teeth, width, height=None, pressure_angle=20, helix=0, backlash=0)`: Straight rack along +X from 0, pitch line on Y=0, teeth toward +Y, `height` from the back to the tips. A gear meshes with its axis at (n x pitch, pitch radius + shift x module), turned -90 degrees; the pitch is pi x module / cos(helix). With a helix the ends run along the teeth.
- `pair(a, b)`: (center distance, angle) for gear `a` as built and `b`, a gear or a ring: move `b` to X = distance, or to X = -distance for a ring, and turn it by the angle about its own axis. No backlash but that of the teeth.
- `contact(a, b)`: (contact ratio, warnings) of pinion `a` with a gear, a ring, or a rack `b`, at the distance of `pair`. A warning says that the ratio is under 1.2, that it is lower than given because a gear is undercut, or that the pair interferes.

## printing

Features that print well on an FDM printer. Millimeters, printed upward along +Z.

- `clearance(fit)`: Gap per side between printed parts, "tight", "slide", or "loose". It depends on the printer and material: print a test pair.
- `teardrop(diameter, length, axis='X', flat=False)`: Cutter for a horizontal hole without support, centered on the origin. `flat` bridges the top.
- `insert_boss(size, height, wall=None)`: (add, cut) for a heat-set insert boss from Z=0 up to `height`; the insert goes in from the top.
- `gusset(size, thickness)`: Triangular brace under an overhang: wall at X=0, overhang at Z=0, 45 degree underside.
- `bridged_counterbore(size, depth, layer=0.2, length=100)`: Counterbore cutter that faces the bed (Z=0, going up) and prints without support. Above the counterbore, one layer leaves two bridges beside the hole and the next closes them to a square, so every bridge spans between printed material. `length` is from the bed face.

## strength

Stress, buckling, and natural frequency of one part for build123d scripts. Millimeters, N, MPa, degrees.

    study(part, fixed=part.faces().sort_by(Axis.X)[0], loads=[force(end, (0, 0, -100))])
    print(solve(part).safety)

One part at a time: nothing is assembled, so give what the neighbors do to it as loads, by hand or with from_run(),
which takes them from a simulation. Fixed faces are clamped, which is stiffer than any real bolt or weld. Every study
also gives the factor on the loads at which the part buckles, which must reach safety, and its lowest natural frequency
as it is held, with what carried() and from_run() put on it. Buckling is the linear kind, of a perfect shape: a real
part buckles sooner.

E, nu, yield, and density come from material=dict(E=, nu=, yield_=, density=) (MPa, MPa, g/cm3), else from
the name in material= or part.material. PLA, PETG, ABS, and ASA take the printed strength across layers, the
weaker direction. Every other bd_materials name takes the catalog's lowest yield of the bulk material, which
is more than a print of it holds.

- `force(faces, vector, at=None)`: A total force (x, y, z) in N, spread evenly over the faces. at is the point (x, y, z) where it acts when that is away from the faces, such as the end of a bracket that is not modeled. The faces then take its moment too, all of them together as the end of a rigid arm that turns with them, while the force keeps its direction. Stress close to them is approximate, and deflection is that of the part, not of the point.
- `pressure(faces, p)`: A pressure in MPa, pushing into the faces.
- `torque(faces, nmm, axis)`: A torque in N mm about axis, an Axis or (point, direction), right-hand rule. The force on the faces runs around the axis and grows with the distance from it, so faces away from the axis are pushed like a crank. On the bare end of a thin tube that bends the walls: join the plate or hub that brings the torque to the part, and put the torque on that.
- `acceleration(vector)`: A pull on the whole mass in g, like gravity: (0, 0, -1) is the part's own weight and that of what carried() puts on it. It does not pull on what the joints of from_run() carry, so the two do not go together.
- `carried(faces, kg, at=None)`: A mass that the part carries on these faces, such as a motor, spread evenly over them. It lowers the natural frequency, often many times, and acceleration() pulls on it too, so do not give its weight as a force as well. Its center counts as on the faces. When it stands away from them, give it as at, a point (x, y, z): the mass then sits on a rigid arm like that of force(). About its own center it turns as if it were spread like the faces. For a body larger than they are the frequency then comes out too high, sometimes far too high: give such a one as four quarters, each 0.29 of its size to either side of its center in both of its two largest directions.
- `from_run(name, holder, carried, peak='moment', share=1)`: The loads of a part of a machine that moves, from the run that simulate(name=...) kept: a list for study(), such as study(arm, fixed=shoulder_faces, loads=from_run("Lift", "Shoulder", {"Elbow": pin_faces})). holder is the joint that the fixed faces belong to, or None for a part that stands on the fixed frame. carried is {joint: faces}: each joint on this part, with the faces of this part that take it; {} when there is none. share is the part of what comes through them that this part takes, such as 0.5 for one of two equal plates. All of it is from one instant, as the mean over 10 ms: when the largest moment goes through holder, or through any of carried for None. With peak="force" the largest force counts. The force of a joint acts at the center of mass of all that it moves, where that stands at the instant. What hangs on a hinge without a motor counts at the height of its axis. A push or a contact on what it moves really acts elsewhere: when it makes up much of the force, check buckling with force() where it acts. The mass that the joint moves counts for the frequency, but not a loose part that lies on it or is gripped by it. For that, give all masses with carried() in a second study, without from_run(). The weight of the part, what speeds it up, and what throws it outward as it turns are in it. So add no acceleration(), and call this once for each study. Add what else acts on the part: with carried() a motor or a load() of the simulation on it, with force() a push, a contact, or what gear teeth or a belt do to it. For a joint with follows, or one that is followed, neither their torque nor their sideways push is in it. On a part that itself spins faster than about 1500 rpm, a push from one side goes round and its mean gets lost: give that part its loads by hand. Call study() in the script that was simulated, once the part is in its place there, and outside of @kept, which does not see a new run.
- `study(part, fixed, loads, safety=2, deflection=None, material=None, above=None)`: Put the study on the part and return it. fixed and the faces of loads are faces of this part. Vectors and points are given as the part stands now, in its group when it is in one. They are kept in the part's own frame, so the study still holds after the part is moved or turned. A boolean makes a new part without a study. safety is also the least buckling factor. above is in Hz: the study fails when the lowest natural frequency is under it. Give the mass of what the part carries with carried(), or the frequency comes out too high. from_run() brings that of what its joints move.
- `solve(part)`: The answer for the study on the part: safety, stress, peak, where, deflection, buckling, frequency, ok, notes and more. buckling is the factor on the loads, None when they do not make the part buckle below 1000 times; frequency is in Hz, lowered for loads that press the part. where is in the part's own frame. Answers are kept in the folder LIVE_CAD_KEEP when that is set.

## lighten

Take material away where it carries little, and size what stays by the stress. Millimeters, newtons, MPa.

Plate and tube loads lie in the plane of the walls; forces across a plate are not covered. A plate in net
compression is also checked for buckling as one wide column with a free end; twisting sideways and shear
buckling of the whole plate are not. The safety of pocketed plates and cut tubes is lowered for the corner and
node stresses that the plate grid and the tube truss do not see; confirm a part that matters with strength.solve.

- `plate(outline, thickness, material, fixed, loads, keep=(), safety=2, tool=4, rib=None, pattern='truss', deflection=None)`: The outline with pockets, the lightest that passes. See the module text for what is covered. fixed: holes that hold it, each (x, y, radius). loads: [((x, y, radius), (fx, fy) in N), ...]. keep: circles (x, y, radius) that stay solid. Returns .face, .before and .after (g), .safety, .deflection (mm), .rounds.
- `tube(width, height, wall, length, material, bending=(0, 0), shear=(0, 0), axial=0, torsion=0, keep=(), safety=2, tool=4)`: A box tube with truss cutouts. bending (Mx, My) and torsion in N mm, shear (Fx, Fy) and axial in N. The loads count over the whole length. The deflection is that of a cantilever under the end moments, and the axial force counts as compression on that cantilever (Euler with a free end). The safety of a cut tube is its truss stress raised for the bending at the nodes. keep: [(from, to), ...] along the length stay closed. Returns .part, .before and .after (g), .safety, .deflection (mm), .rounds.
- `search(make, ranges, study, start=None, most=16)`: The lightest values of `make` that pass strength.solve, with at most `most` solves. make(**values) gives the part, and study(part) puts a strength.study on it and returns it. ranges: {name: (low, high, step)}. Returns .part, .values, .rounds (volume in mm3, safety, buckling, frequency, note).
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

## require

What the design has to keep, measured on every build. Millimeters, degrees, and kg.

    require(crane, "Height, boom up", size=(None, None, 2000), pose={"Luff": 90})
    require(boom, "Clear of the frame", gap=5, to="FRM-100 Frame", pose={"Luff": 90})
    require(boom, "Room around the boom", gap=2)
    require(crane, "Crane mass", mass=50)
    require(gearbox, "Reduction", value=54 / 18 * 3, least=9)

Every build says whether each is kept, broken, or not known. Not known means too close to its limit to measure, or that a
joint or a part has another name. The name is the text under Requirement in `requirements.md`: the report then takes the
result from the build. Use each name once: for several poses, give each its own name and its own row in the table. Give it
last, like a material: a boolean, a fillet, or a mirror makes a new part without it.

- `require(thing, name, size=None, gap=None, to=None, mass=None, value=None, least=None, most=None, pose=None)`: One of these. `size`: at most this long along X, Y, and Z, None where it does not matter. `gap`: at least this far from the part or assembly with the label `to`. Without `to`, each part of `thing` from each part outside that it does not itself touch as built. `mass`: at most this many kg, as `max_mass`. `value`: a number that the script computes, at least `least` and at most `most`. `pose` says where the joints are for a size or a gap, as in `view`.

## keep

Keep a part until its own source changes, so that editing one plate does not rebuild a whole machine.

    from keep import kept

    @kept
    def side_plate(width, rib):
        ...
        return part

    screw = kept(lambda size, length: SocketHeadCapScrew(size, length))

A call returns a copy of the kept result while its code, globals, imports and arguments are unchanged: what it
reads from a file, the clock or a random number is not noticed, and its side effects do not happen again.
Make only the shape in it. Set label, material, process, drawing, order, mass limit and study on what
it returns: changing one then builds no shape. Results stay in memory and on disk.

- `kept(function)`: Call `function` again only when something it depends on has changed. See the module's docstring.

## bd_warehouse

Standard parts, millimeters. They count as bought. Cut their holes with `bore` and `tapped` of `machining`.

- `bd_warehouse.fastener`, all with `(size, length, fastener_type)`:
  - `SocketHeadCapScrew`: "asme_b18.3" #0-80 to 1-14; "iso4762" M1.6-0.35 to M64-6
  - `ButtonHeadScrew`: "iso7380_1" M3-0.5 to M16-2
  - `CounterSunkScrew`: "iso10642" M3-0.5 to M24-3; "iso14581" M2-0.4 to M10-1.5; "iso14582" M3-0.5 to M10-1.5; "iso2009" M1-0.25 to M20-2.5; "iso7046" M1.6-0.35 to M10-1.5
  - `HexHeadScrew`: "din931" M1.6-0.35 to M36-4; "iso4014" M1.6-0.35 to M64-6; "iso4017" M1.6-0.35 to M64-6
  - `PanHeadScrew`: "asme_b_18.6.3" #3-48 to 3/8-16; "iso14583" M2-0.4 to M10-1.5; "iso1580" M1.6-0.35 to M10-1.5
  - `SetScrew`: "iso4026" M1.4-0.3 to M24-3
  - `ShoulderScrew`: "iso7379" M5-0.8 to M20-2.5
- `bd_warehouse.fastener`, all with `(size, fastener_type)`:
  - `HexNut`: "iso4032" M1.6-0.35 to M64-6; "iso4033" M5-0.8 to M36-4; "iso4035" M1.6-0.35 to M52-5
  - `HexNutWithFlange`: "din1665" M5-0.8 to M20-1.5
  - `SquareNut`: "din557" M5-0.8 to M16-2
  - `HeatSetNut`: "AE-SamZhihui" M1.4-0.3-H1.5-D2.3 to M6-1-H11-D8; "CNCKitchen" M2-0.4-3 to M4-0.7-4; "Hilitchi" M2-0.4-6 to M6-1-12; "McMaster-Carr" M2-0.4-Short to M5-0.8-Standard; "ruthex" M2-0.4-4 to M6-1-6.8
  - `PlainWasher`: "iso7089" M1.6 to M36; "iso7091" M1.6 to M64; "iso7093" M2.5 to M36; "iso7094" M5 to M36
  - `ChamferedWasher`: "iso7090" M5 to M160
- `bd_warehouse.bearing`, all with `(size)`:
  - `SingleRowDeepGrooveBallBearing`: M3-10-4 M4-9-2.5 M4-11-4 M4-12-4 M4-13-5 M4-16-5 M5-11-3 M5-13-4 M5-16-5 M5-19-6 M6-13-3.5 M6-15-5 M6-19-6 M7-14-3.5 M7-17-5 M7-19-6 M7-22-7 M8-16-4 M8-19-6 M8-22-7 M8-24-8 M9-17-4 M9-20-6 M9-24-7 M9-26-8 M10-19-5 M10-22-6 M10-26-8 M10-28-8 M10-30-9 M10-35-11
  - `SingleRowAngularContactBallBearing`: M10-30-9 M12-32-10 M12-37-12 M15-35-11 M15-42-13 M17-40-12 M17-47-14 M20-52-15 M25-62-17
- `bd_warehouse.shaft_key`: `ShaftKey(shaft_diameter, length)`, `Keyway(key, keyway_type="shaft" or "hub", fit="Loose", "Sliding", or "Tight")`.
- `bd_warehouse.retaining_ring`: `ExternalSnapRing("10")` for a 10 mm shaft and `InternalSnapRing("26")` for a 26 mm bore, `RetainingRingGroove(ring)`. A ring is drawn as it is before it is fitted.
- `bd_warehouse.sprocket`: `Sprocket(num_teeth, chain_pitch=12.7, roller_diameter=7.9375, thickness=2.1336, bore_diameter=0)`.
- `bd_warehouse.open_builds`: rails, plates, motors, and whole actuators such as `CBeamAssembly`, which are bought in one piece. A part of your own among the children of one needs a `process`, or it counts as bought with it and is not checked.
