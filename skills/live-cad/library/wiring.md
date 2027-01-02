# wiring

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
