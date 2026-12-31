"""Wires, cables, and harnesses as parts with their lengths. Millimeters, amps, volts, ohms, grams.

A route is a list of points. A point is (x, y, z), or ((x, y, z), direction), or ((x, y, z), direction, lead).
At the first and last point the direction is the way the wire leaves that point, so both pins of a connector
take the direction out of the connector. At a point between, it is the direction of travel. `lead` is the
straight length there in mm. A bend is the radius of the centerline.
"""
from math import acos, atan2, ceil, cos, degrees, hypot, log, pi, sin, sqrt, tan

import bd_materials
from bd_materials.materials.plastics import custom_plastic
from build123d import (Box, Align, Color, Compound, Edge, Face, Plane, Pos, Solid, Vector, Wire)

# IEC 60028: annealed copper of 100% IACS at 20 C, ohm * mm2 / m. Stranding lay adds about 2% more.
COPPER = 0.017241
COPPER_DENSITY = 8.9e-3  # g/mm3, bd_materials Copper C110
PVC_DENSITY = 1.3e-3  # g/mm3, flexible PVC is 1.1 to 1.35 (Wikipedia, "Polyvinyl chloride")

# AWG: (insulated diameter in inches, chassis wiring amps)
# Diameters, stranded and nominal: 30 to 10 UL1007 (remingtonindustries.com/resources/hook-up-wire-data),
# 8 to 4 UL1015 style, 19 strands (southwire.com product LW75).
# Amps: powerstream.com/Wire_Size.htm, "maximum amps for chassis wiring", open air, not bundled.
GAUGES = {30: (.044, .86), 28: (.046, 1.4), 26: (.050, 2.2), 24: (.056, 3.5), 22: (.062, 7), 20: (.070, 11),
          18: (.080, 16), 16: (.094, 22), 14: (.105, 32), 12: (.127, 41), 10: (.145, 55), 8: (.238, 73),
          6: (.306, 101), 4: (.355, 135)}

# Multiples of the outside diameter, Lapp OLFLEX CLASSIC 110 data sheet: fixed installation, occasional flexing.
BEND_FIXED, BEND_MOVING = 4, 15

# the smallest circle around 1 to 10 equal circles, in their diameters (Wikipedia, "Circle packing in a circle")
AROUND = (1, 2, 2.155, 2.414, 2.701, 3, 3, 3.304, 3.613, 3.813)

ALLOWANCE = 25  # mm added at each end of a cut length for stripping and terminating; a shop habit, set your own


def need(ok, message):
    if not ok:
        raise ValueError(message)


def awg_area(awg):
    """Conductor area in mm2 (ASTM B258 diameter formula)."""
    return pi / 4 * (0.127 * 92 ** ((36 - awg) / 39)) ** 2


def gauge_data(gauge):
    """AWG number, or metric as "0.75 mm2". Diameters and amps between table sizes are interpolated.

    amps is for one wire in open air; take much less in a bundle.
    """
    metric = isinstance(gauge, str) and gauge.replace(" ", "").endswith("mm2")
    try:
        area = float(gauge.replace(" ", "")[:-3]) if metric else awg_area(float(gauge))
    except (TypeError, ValueError):
        raise ValueError(f'Unknown gauge {gauge!r}; pass an AWG number or a size such as "0.75 mm2".') from None
    table = [(awg_area(n), od * 25.4, amps) for n, (od, amps) in GAUGES.items()]
    need(table[0][0] * 0.999 <= area <= table[-1][0] * 1.001, f"The gauge {gauge} is outside 30 to 4 AWG "
         f"({table[0][0]:.2f} to {table[-1][0]:.1f} mm2); pick a size in that range.")
    i = next((i for i in range(1, len(table)) if area <= table[i][0]), len(table) - 1)
    low, high = table[i - 1], table[i]
    k = log(area / low[0]) / log(high[0] / low[0])
    return {"gauge": f"{area:g} mm2" if metric else f"{gauge} AWG", "area": area,
            "conductor": sqrt(4 * area / pi), "diameter": low[1] + k * (high[1] - low[1]),
            "resistance": COPPER / area, "amps": low[2] + k * (high[2] - low[2])}


def bend_radius(diameter, moving=False):
    """The smallest centerline radius for a wire or cable of this outside diameter."""
    return diameter * (BEND_MOVING if moving else BEND_FIXED)


def _linear_mass(area, diameter):
    """g per mm of a copper core in PVC."""
    return area * COPPER_DENSITY + max(pi / 4 * diameter ** 2 - area, 0) * PVC_DENSITY


# ---- paths: a list of straight and arc pieces, so lengths, cuts, and offsets are exact ----

def _turn(v, axis, angle):
    return v * cos(angle) + axis.cross(v) * sin(angle) + axis * (axis.dot(v) * (1 - cos(angle)))


class _Piece:
    """A line from a to b, or with angle > 0 an arc about `axis` through `center`."""

    def __init__(self, a, b, tangent, axis=None, center=None, angle=0.0):
        self.a, self.b, self.u, self.n, self.c, self.angle = a, b, tangent, axis, center, angle
        self.length = (a - center).length * angle if angle else (b - a).length

    def point(self, k):
        if not self.angle:
            return self.a + (self.b - self.a) * k
        return self.c + _turn(self.a - self.c, self.n, self.angle * k)

    def tangent(self, k):
        return _turn(self.u, self.n, self.angle * k) if self.angle else self.u

    def cut(self, k0, k1):
        return _Piece(self.point(k0), self.point(k1), self.tangent(k0), self.n, self.c, self.angle * (k1 - k0))

    def reversed(self):
        return _Piece(self.b, self.a, -self.tangent(1), -self.n if self.angle else None, self.c, self.angle)

    def carry(self, offset):
        """An offset vector at a, as it arrives at b without twisting."""
        return _turn(offset, self.n, self.angle) if self.angle else offset

    def moved(self, offset):
        a, b = self.a + offset, self.b + self.carry(offset)
        if not self.angle:
            return _Piece(a, b, self.u)
        center = self.c + self.n * self.n.dot(offset)
        return _Piece(a, b, self.n.cross(a - center).normalized(), self.n, center, self.angle)

    def edge(self):
        return Edge.make_three_point_arc(self.a, self.point(0.5), self.b) if self.angle else Edge.make_line(self.a, self.b)


def _offset(pieces, offset):
    made = []
    for piece in pieces:
        made.append(piece.moved(offset))
        offset = piece.carry(offset)
    return made


def _length(pieces):
    return sum(p.length for p in pieces)


def _at(pieces, s):
    """(index, fraction) of the place s mm along the pieces."""
    for i, piece in enumerate(pieces):
        if s <= piece.length or i == len(pieces) - 1:
            return i, min(max(s / piece.length, 0), 1)
        s -= piece.length


def _slice(pieces, s0, s1):
    made, start = [], 0
    for piece in pieces:
        k0, k1 = max((s0 - start) / piece.length, 0), min((s1 - start) / piece.length, 1)
        if (k1 - k0) * piece.length > 1e-6:
            made.append(piece.cut(k0, k1))
        start += piece.length
    return made


def _angle(u, v):
    return atan2(u.cross(v).length, u.dot(v))


def _is_point(item):
    return isinstance(item, Vector) or (len(item) == 3 and all(isinstance(x, (int, float)) for x in item))


def _pieces(points, bend):
    need(bend > 0, "The bend radius must be more than 0.")
    need(len(points) >= 2, "A route needs two or more points.")
    given = []
    for item in points:
        if _is_point(item):
            given.append((Vector(*item), None, None))
        else:
            direction = Vector(*item[1])
            need(direction.length > 1e-9, "A point direction must not be zero.")
            given.append((Vector(*item[0]), direction.normalized(), item[2] if len(item) > 2 else None))
    last = len(given) - 1
    leads = [lead or bend for _, _, lead in given]

    def expand():
        out = []
        for i, (p, d, _) in enumerate(given):
            if d is None:
                out.append((p, i))
            elif i == 0:
                out += [(p, i), (p + d * leads[i], i)]
            elif i == last:
                out += [(p + d * leads[i], i), (p, i)]
            else:
                out += [(p - d * leads[i], i), (p + d * leads[i], i)]
        kept = out[:1]
        for p, i in out[1:]:
            if (p - kept[-1][0]).length > 1e-6:
                kept.append((p, i))
        return kept

    # a lead must hold the tangent length of the corner at its end, which depends on the lead
    for _ in range(6):
        path = expand()
        for i, (p, d, lead) in enumerate(given):
            if d is None or lead:
                continue
            ends = [(p + d * leads[i], d)] if i in (0, last) else [(p + d * leads[i], d), (p - d * leads[i], -d)]
            for end, way in ends:
                j = next((j for j, (q, _) in enumerate(path) if (q - end).length < 1e-6), None)
                if j is None:
                    continue
                k = j + 1 if (i == 0 or (i != last and way == d)) else j - 1
                if 0 <= k < len(path):
                    theta = _angle(way, (path[k][0] - end).normalized())
                    if theta < 3.1:
                        leads[i] = max(leads[i], bend * (tan(theta / 2) + 0.25))
    path = expand()
    need(len(path) >= 2, "The route points are all the same; move them apart.")

    def name(j):
        p, i = path[j]
        at = given[i][0]
        return f"point {i} ({at.X:.1f}, {at.Y:.1f}, {at.Z:.1f})"

    units = [(path[j + 1][0] - path[j][0]).normalized() for j in range(len(path) - 1)]
    corners = [0.0] * len(path)
    thetas = [0.0] * len(path)
    for j in range(1, len(path) - 1):
        thetas[j] = _angle(units[j - 1], units[j])
        need(thetas[j] < pi - 0.01, f"The route doubles back at {name(j)}; add a point beside it to turn around.")
        corners[j] = bend * tan(thetas[j] / 2) if thetas[j] > 1e-6 else 0.0
    for j in range(len(path) - 1):
        if corners[j] + corners[j + 1] > (path[j + 1][0] - path[j][0]).length + 1e-6:
            worst = j if corners[j] >= corners[j + 1] else j + 1
            raise ValueError(f"The corner at {name(worst)} has no room for a {bend:g} mm bend: it needs "
                             f"{corners[worst]:.1f} mm of straight on each side; move the points apart or use a "
                             "smaller bend.")

    made, here = [], path[0][0]
    for j in range(1, len(path)):
        p, t = path[j][0], corners[j]
        u = units[j - 1]
        a = p - u * t
        if (a - here).length > 1e-6:
            made.append(_Piece(here, a, u))
        here = a
        if t:
            v = units[j]
            n = u.cross(v).normalized()
            here = p + v * t
            made.append(_Piece(a, here, u, n, a + n.cross(u) * bend, thetas[j]))
    return made


def _wire_of(pieces):
    return Wire([p.edge() for p in pieces])


def route(points, bend):
    """A Wire of straight runs and tangent arcs of radius `bend` through the points."""
    return _wire_of(_pieces(points, bend))


def _sweep(path, diameter):
    face = Face(Wire.make_circle(diameter / 2, Plane(origin=path @ 0, z_dir=path % 0)))
    try:
        solid = Solid.sweep(face, path)
        ok = solid.is_valid and len(solid.solids()) == 1 and solid.volume > 0
    except Exception as error:
        raise ValueError("The cable could not be swept along the route; use a larger bend.") from error
    need(ok, "The swept cable is not a valid solid; use a larger bend or keep the route from crossing itself.")
    return solid


def _dress(shape, label, color):
    shape.label = label or "cable"
    if color is not None:
        shape.color = color if isinstance(color, Color) else Color(color)
    return shape


def cable(points, diameter, bend=None, label=None, color=None):
    """A round solid of `diameter` along the points, or along a Wire from route() or chain().

    The bend is 4 x the diameter unless given.
    """
    need(diameter > 0, "The cable diameter must be more than 0.")
    if isinstance(points, Wire):
        return _dress(_sweep(points, diameter), label, color)
    bend = bend_radius(diameter) if bend is None else bend
    need(bend > diameter / 2, f"The bend must be more than half the diameter, {diameter / 2:g} mm.")
    return _dress(_sweep(route(points, bend), diameter), label, color)


def _material(name, mass_per_mm, diameter):
    """One solid stands for copper and PVC, so it takes the density that gives the right mass."""
    return custom_plastic(name, mass_per_mm / (pi / 4 * diameter ** 2) * 1e6)


def _wire_part(pieces, data, diameter, name, start, end, color, allowance):
    part = _sweep(_wire_of(pieces), diameter)
    part.material = _material("insulated_copper_wire", _linear_mass(data["area"], diameter), diameter)
    _dress(part, name, color)
    length = _length(pieces) + 2 * allowance
    part.process = "wire"
    part.wire = {"name": name, "gauge": data["gauge"], "color": str(color), "start": start, "end": end,
                 "length": round(length, 1), "resistance": round(data["resistance"] * length / 1000, 6)}
    return part


def wire(gauge, points, name, start="", end="", color="red", bend=None, moving=False, allowance=ALLOWANCE,
         diameter=None):
    """One insulated wire. `start` and `end` say what it joins; `diameter` overrides the typical one.

    `part.wire["length"]` is the cut length: the route plus `allowance` mm at each end.
    """
    data = gauge_data(gauge)
    od = diameter or data["diameter"]
    bend = bend_radius(od, moving) if bend is None else bend
    need(bend > od / 2, f"The bend must be more than half the diameter, {od / 2:g} mm.")
    return _wire_part(_pieces(points, bend), data, od, name, start, end, color, allowance)


def ribbon(points, wires, pitch=1.27, gauge=28, label="ribbon", bend=None, across=None, color="gray",
           allowance=ALLOWANCE):
    """Flat cable: one wire per conductor, side by side along the route. `wires` is a count or a list of names.

    `across` is the width direction at the start. The default pitch and gauge are the usual 1.27 mm, 28 AWG.
    """
    names = [f"{label} {i + 1}" for i in range(wires)] if isinstance(wires, int) else list(wires)
    need(names and pitch > 0, "A ribbon needs one wire or more and a pitch above 0.")
    pieces = _pieces(points, bend_radius(pitch * len(names) / 2) if bend is None else bend)
    u = pieces[0].u
    side = Vector(*across) if across is not None else u.cross(Vector(0, 0, 1) if abs(u.Z) < 0.99 else Vector(1, 0, 0))
    side = side - u * side.dot(u)
    need(side.length > 1e-6, "The across direction must not run along the route.")
    side, data = side.normalized(), gauge_data(gauge)
    # 0.98: neighbors that touch exactly would share faces
    made = [_wire_part(_offset(pieces, side * ((i - (len(names) - 1) / 2) * pitch)), data, pitch * 0.98, name, "",
                       "", "red" if i == 0 else color, allowance) for i, name in enumerate(names)]
    return Compound(label=label, children=made)


def chain(start, end, length, bend, up=None):
    """A service loop: a Wire of exactly `length` mm (within 0.5%) from `start` to `end`, for cable().

    `start` and `end` are (point, direction out of that end). Call it again with the ends of another joint
    angle and the same length. `up` is the side the loop bulges to.
    """
    (a, da), (b, db) = [(Vector(*p), Vector(*d).normalized()) for p, d in (start, end)]
    lead = 2 * bend
    sa, sb = a + da * lead, b + db * lead
    chord = sb - sa
    along = chord.normalized() if chord.length > 1e-6 else da.orthogonal()
    side = Vector(*up) if up is not None else da + db
    side = side - along * side.dot(along)
    if side.length < 1e-6:
        side = along.cross(Vector(0, 0, 1) if abs(along.Z) < 0.99 else Vector(1, 0, 0))
    side = side.normalized()
    # the two loop points stay 4 radii apart or more, so the far end of the loop has room to turn around
    wide = along * (max(chord.length, 4 * bend) / 2)
    mid = (sa + sb) * 0.5

    def loop(height):
        top = mid + side * height
        try:
            return _pieces([(a, da, lead), top - wide, top + wide, (b, db, lead)], bend)
        except ValueError:
            return None

    low, high = 0.0, float(length)
    flat = loop(low)
    best = flat if flat and abs(_length(flat) - length) <= 0.005 * length else None
    for _ in range(60):
        if best:
            break
        middle = (low + high) / 2
        made = loop(middle)
        if made and abs(_length(made) - length) <= 0.001 * length:
            best = made
        elif made is None or _length(made) < length:
            low = middle
        else:
            high = middle
    need(best, f"A {length:g} mm loop does not fit between these ends with a {bend:g} mm bend; use a longer "
         "cable or a smaller bend.")
    return _wire_of(best)


def _pack(diameters):
    """Places (x, y) for circles in one bundle: each as near the middle as it fits, largest first."""
    placed = [None] * len(diameters)
    done = []
    for i in sorted(range(len(diameters)), key=lambda i: -diameters[i]):
        r = diameters[i] / 2 + 0.005  # a hair apart, so that neighbors share no faces
        if not done:
            spot = (0.0, 0.0)
        else:
            tries = [(x + (s + r) * cos(k * pi / 18), y + (s + r) * sin(k * pi / 18))
                     for x, y, s in done for k in range(36)]
            free = [(x, y) for x, y in tries if all((x - a) ** 2 + (y - b) ** 2 >= (r + s - 1e-9) ** 2
                                                    for a, b, s in done)]
            spot = min(free, key=lambda p: p[0] ** 2 + p[1] ** 2)
        done.append((*spot, r))
        placed[i] = spot
    # a small group built outward from its first circle is off center
    mx, my = (sum(p[k] for p in placed) / len(placed) for k in (0, 1))
    centered = [(x - mx, y - my) for x, y in placed]
    return min(placed, centered, key=lambda spots: max(hypot(*p) + d / 2 for p, d in zip(spots, diameters)))


class Harness:
    """Wires that run together: a trunk route, branches that leave it, and the wires between their ends.

    The places a wire can join are "start" and "end" of the trunk and the branch names. `bend` is used for
    every corner; without it each run takes 4 x (15 x when `moving`) its bundle diameter.
    """

    def __init__(self, trunk, label="harness", bend=None, sleeve=0.0, fill=0.7, allowance=ALLOWANCE, moving=False):
        need(0 < fill <= 1 and sleeve >= 0, "The fill must be in (0, 1] and the sleeve 0 or more.")
        self.trunk, self.label, self.bend, self.moving = list(trunk), label, bend, moving
        self.sleeve, self.fill, self.allowance = sleeve, fill, allowance
        self.branches, self.list = {}, []

    def branch(self, name, points):
        """A run that leaves the trunk at points[0], a point on or beside the trunk, to the last point."""
        need(name not in ("start", "end") and name not in self.branches, f"Use another branch name than {name!r}.")
        need(len(points) >= 2 and _is_point(points[0]), "A branch needs a plain tap point and one point or more.")
        self.branches[name] = list(points)
        return self

    def add(self, name, gauge, start, end, color="red", pins=None, diameter=None):
        """A wire from one place to another. `pins` is (from label, to label) for the wire list."""
        for place in (start, end):
            need(place in ("start", "end") or place in self.branches,
                 f'Unknown place {place!r}; use "start", "end", or a branch name added before the wire.')
        need(start != end, f"The wire {name} starts and ends at {start!r}; pick two places.")
        data = gauge_data(gauge)
        self.list.append({"name": name, "data": data, "diameter": diameter or data["diameter"], "start": start,
                          "end": end, "color": color, "pins": pins or (start, end)})
        return self

    def diameter(self, wires):
        """The bundle diameter over these wire dicts, sleeve included."""
        sizes = sorted(w["diameter"] for w in wires)
        # never less than the two thickest side by side, or the circle around the k thickest
        core = sizes[0] if len(sizes) == 1 else max(
            sqrt(sum(d * d for d in sizes) / self.fill), sum(sizes[-2:]),
            *(ratio * sizes[-k] for k, ratio in enumerate(AROUND[:len(sizes)], 1)))
        return core + 2 * self.sleeve

    def _layout(self):
        """The trunk pieces, the branch taps, and the path of every wire."""
        need(self.list, "Add one wire or more to the harness first.")
        multiple = BEND_MOVING if self.moving else BEND_FIXED
        places = _pack([w["diameter"] for w in self.list])
        reach = [sqrt(x * x + y * y) + w["diameter"] / 2 for (x, y), w in zip(places, self.list)]

        def radius(wires):
            if self.bend is not None:
                need(self.bend > max(reach[i] for i in wires), "The bend is smaller than the bundle; use a larger one.")
                return self.bend
            return max(multiple * self.diameter([self.list[i] for i in wires]), 1.05 * max(reach[i] for i in wires))

        trunk = _pieces(self.trunk, radius(range(len(self.list))))
        total = _length(trunk)
        users = {name: [i for i, w in enumerate(self.list) if name in (w["start"], w["end"])]
                 for name in self.branches}
        taps, bends = {"start": 0.0, "end": total}, {}
        for name, points in self.branches.items():
            bends[name] = radius(users[name]) if users[name] else self.bend or 1
            taps[name] = self._tap(trunk, Vector(*points[0]), bends[name], name)

        u = trunk[0].u
        e1 = u.cross(Vector(0, 0, 1) if abs(u.Z) < 0.99 else Vector(1, 0, 0)).normalized()
        e2 = u.cross(e1)

        def carried(offset, s):
            i, k = _at(trunk, s)
            for piece in trunk[:i]:
                offset = piece.carry(offset)
            return trunk[i].cut(0, k).carry(offset) if k > 1e-9 else offset

        made = {}

        def run(name, sense):
            if (name, sense) not in made:
                i, k = _at(trunk, taps[name])
                tap, way = trunk[i].point(k), trunk[i].tangent(k) * sense
                made[name, sense] = _pieces([(tap, way), *self.branches[name][1:]], bends[name])
            return made[name, sense]

        paths, senses = [], {name: 0 for name in self.branches}
        for w, (x, y) in zip(self.list, places):
            a, b = taps[w["start"]], taps[w["end"]]
            way = 1 if b >= a else -1
            offset = e1 * x + e2 * y
            center, moved = [], []
            if w["start"] in self.branches:
                senses[w["start"]] -= way
                pieces = run(w["start"], -way)
                center += [p.reversed() for p in reversed(pieces)]
                moved += [p.reversed() for p in reversed(_offset(pieces, carried(offset, a)))]
            low, high = sorted((a, b))
            pieces = _slice(trunk, low, high)
            side = _offset(pieces, carried(offset, low)) if pieces else []
            if way < 0:
                pieces = [p.reversed() for p in reversed(pieces)]
                side = [p.reversed() for p in reversed(side)]
            center, moved = center + pieces, moved + side
            if w["end"] in self.branches:
                senses[w["end"]] += way
                pieces = run(w["end"], way)
                center += pieces
                moved += _offset(pieces, carried(offset, b))
            paths.append((center, moved))

        segments = []  # (name, pieces, wire numbers)
        cuts = [0.0]
        for s in sorted(taps.values()):
            if s - cuts[-1] > 0.01:
                cuts.append(s)
        for n, (a, b) in enumerate(zip(cuts, cuts[1:])):
            inside = [i for i, w in enumerate(self.list)
                      if min(taps[w["start"]], taps[w["end"]]) <= a + 0.01
                      and max(taps[w["start"]], taps[w["end"]]) >= b - 0.01]
            if inside:
                segments.append((f"trunk {n + 1}", _slice(trunk, a, b), inside))
        for name, wires in users.items():
            if wires:
                # one solid per branch, leaving the trunk the way most of its wires do
                segments.append((name, run(name, 1 if senses[name] >= 0 else -1), wires))
        return paths, segments

    @staticmethod
    def _tap(trunk, point, bend, name):
        """How far along the trunk a branch point lies, in mm."""
        best, start = (float("inf"), 0), 0
        for piece in trunk:
            if piece.angle:
                v, w = piece.a - piece.c, point - piece.c
                k = atan2(piece.n.dot(v.cross(w)), v.dot(w)) / piece.angle
            else:
                k = (point - piece.a).dot(piece.u) / piece.length
            k = min(max(k, 0), 1)
            best = min(best, ((piece.point(k) - point).length, start + k * piece.length))
            start += piece.length
        need(best[0] <= bend / 2 + 0.1, f"The branch {name!r} starts {best[0]:.1f} mm away from the trunk; "
             "start it on the trunk.")
        return best[1]

    def segments(self):
        """One dict per run between taps: name, diameter, length, wire names."""
        return [{"name": name, "diameter": self.diameter([self.list[i] for i in wires]), "length": _length(pieces),
                 "wires": [self.list[i]["name"] for i in wires]} for name, pieces, wires in self._layout()[1]]

    def wires(self, current=0):
        """The wire list. `current` in amps (one number, or a dict by wire name) gives each voltage drop."""
        rows = []
        for w, (center, _) in zip(self.list, self._layout()[0]):
            length = _length(center) + 2 * self.allowance
            amps = current.get(w["name"], 0) if isinstance(current, dict) else current
            rows.append({"name": w["name"], "gauge": w["data"]["gauge"], "color": str(w["color"]),
                         "from": w["pins"][0], "to": w["pins"][1], "length": round(length, 1),
                         "drop": round(amps * w["data"]["resistance"] * length / 1000, 4)})
        return rows

    def mass(self):
        """Grams of all wires at their cut lengths. The sleeve is not counted."""
        return sum(_linear_mass(w["data"]["area"], w["diameter"]) * (_length(c) + 2 * self.allowance)
                   for w, (c, _) in zip(self.list, self._layout()[0]))

    def clips(self, every):
        """(position, direction, bundle diameter) of clips or ties no more than `every` mm apart on each run."""
        need(every > 0, "The clip spacing must be more than 0.")
        made = []
        for _, pieces, wires in self._layout()[1]:
            total = _length(pieces)
            count = max(1, ceil(total / every))
            diameter = self.diameter([self.list[i] for i in wires])
            for n in range(count):
                i, k = _at(pieces, (n + 0.5) * total / count)
                made.append((pieces[i].point(k), pieces[i].tangent(k), diameter))
        return made

    def build(self, detail=False):
        """A Compound with one bundle solid per run, or with `detail` one solid per wire."""
        paths, segments = self._layout()
        made = []
        if detail:
            for w, (center, moved) in zip(self.list, paths):
                part = _wire_part(moved, w["data"], w["diameter"], w["name"], w["pins"][0], w["pins"][1],
                                  w["color"], self.allowance)
                # the list length is the bundle's, not this wire's place in it
                length = _length(center) + 2 * self.allowance
                part.wire.update(length=round(length, 1),
                                 resistance=round(w["data"]["resistance"] * length / 1000, 6))
                made.append(part)
        else:
            for name, pieces, wires in segments:
                inside = [self.list[i] for i in wires]
                diameter = self.diameter(inside)
                part = _sweep(_wire_of(pieces), diameter)
                mass = sum(_linear_mass(w["data"]["area"], w["diameter"]) for w in inside)
                part.material = _material("wire_bundle", mass, diameter)
                _dress(part, f"{self.label} {name}", "#222222")
                made.append(part)
        return Compound(label=self.label, children=made)


def block(size, pins, pitch, label="connector", color="gray"):
    """A plain stand-in connector: a box of `size` (x, y, z) on z = 0 with a row of pins along X on its top."""
    x, y, z = size
    need(pins >= 1 and pitch > 0 and (pins - 1) * pitch < x, "The pins do not fit: use a wider block or a "
         "smaller pitch.")
    part = Box(x, y, z, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part.material = bd_materials.resolve("nylon")
    _dress(part, label, color)
    part.pin_places = [((i - (pins - 1) / 2) * pitch, 0.0, z) for i in range(pins)]
    return part


def pins(part):
    """(point, direction out) of each pin of a block where it is now, ready to use in a route."""
    made = []
    for x, y, z in part.pin_places:
        at = (part.location * Pos(x, y, z)).position
        out = (part.location * Pos(x, y, z + 1)).position - at
        made.append((at, out))
    return made
