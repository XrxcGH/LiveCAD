"""Bent sheet metal parts for build123d scripts, with their flat pattern. Millimeters and degrees."""
from math import radians, tan

from build123d import Axis, Compound, Face, GeomType, Location, Plane, Pos, Rot, Sketch, Solid, Vector, Wire

TOL = 1e-6
SIDES = {"left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1)}


def one_face(shape, problem):
    faces = shape.faces()
    if len(faces) != 1:
        raise ValueError(problem)
    return faces[0]


def rect(x0, x1, y0, y1):
    return Face.make_rect(x1 - x0, y1 - y0, Plane(((x0 + x1) / 2, (y0 + y1) / 2, 0)))


def disc(radius, x, y):
    return Face(Wire.make_circle(radius, Plane((x, y, 0))))


def touches(face, point):
    return face.distance_to(Vector(point.X, point.Y, 0)) < 1e-7


class Sheet:
    """One part cut from one sheet. Start with panel(), bend flanges off it, then take folded() or flat()."""

    def __init__(self, thickness, radius, k=0.44, relief=None):
        if thickness <= 0:
            raise ValueError("Give the sheet a thickness above 0.")
        if radius < 0:
            raise ValueError("Give an inside bend radius of 0 or more.")
        if relief is not None and relief <= 0:
            raise ValueError("Give a relief width above 0, or leave it out.")
        self.t, self.r, self.k = thickness, radius, k
        self.relief = max(thickness, 1.5) if relief is None else relief
        self.panels, self.bends = [], []

    def panel(self, outline):
        """The base panel: a Face or Sketch on XY. The metal grows to +Z."""
        if self.panels:
            raise ValueError("A Sheet has one base panel: add flanges to it, or start another Sheet.")
        return Panel(self, outline, Location(), Location())

    def allowance(self, angle=90):
        return radians(angle) * (self.r + self.k * self.t)

    def setback(self, angle=90):
        """Distance from the tangent line to the outside mold line. Above 90 degrees, to the outside of the bend."""
        return (self.r + self.t) * tan(radians(min(angle, 90)) / 2)

    def flat(self):
        """The flat pattern: one Face on XY."""
        if not self.panels:
            raise ValueError("Add a base panel with sheet.panel(outline) first.")
        faces = [p.cut_face().moved(p.in_flat) for p in self.panels]
        faces += [rect(b["x0"], b["x1"], 0, self.allowance(b["angle"])).moved(b["flat"]) for b in self.bends]
        if len(faces) == 1:
            return faces[0]
        union = faces[0].fuse(*faces[1:]).clean()
        if sum(f.area for f in faces) - sum(f.area for f in union.faces()) > 1e-4:
            raise ValueError("The flat pattern overlaps itself: shorten a flange or leave more room with start and end.")
        return one_face(union, "The flat pattern is in pieces: make every flange reach its bend line.")

    def bend_lines(self):
        """(edge on the flat pattern, angle, "up" or "down") for the middle of each bend zone."""
        lines = []
        for b in self.bends:
            y = self.allowance(b["angle"]) / 2
            edge = Wire.make_polygon([(b["x0"], y, 0), (b["x1"], y, 0)], close=False).edges()[0]
            lines.append((edge.moved(b["flat"]), b["angle"], "up" if b["up"] else "down"))
        return lines

    def folded(self):
        """The bent part: one Solid with .process = "bend", .flat and .bends. Later booleans drop all three."""
        flat = self.flat()
        up_z = Vector(0, 0, self.t)
        solids = [Solid.extrude(p.cut_face(), up_z).moved(p.in_space) for p in self.panels]
        for b in self.bends:
            x0, x1, t = b["x0"], b["x1"], self.t
            end = Face(Wire.make_polygon([(x0, 0, 0), (x1, 0, 0), (x1, 0, t), (x0, 0, t)], close=True))
            axis = Axis((0, 0, b["center"]), (1 if b["up"] else -1, 0, 0))
            solids.append(Solid.revolve(end, b["angle"], axis).moved(b["space"]))
        part = solids[0]
        if len(solids) > 1:
            union = part.fuse(*solids[1:])
            if sum(s.volume for s in solids) - sum(s.volume for s in union.solids()) > 1e-3:
                raise ValueError("The folded part runs into itself: shorten a flange or change an angle.")
            if len(union.solids()) != 1:
                raise ValueError("The folded part is in pieces: check the flange outlines and reliefs.")
            part = union.solids()[0]
        part.process, part.k, part.flat, part.bends = "bend", self.k, flat, self.bend_lines()
        return part

    def tabs(self, edge_length, count, tab, clearance=0.1):
        """Tabs to add to an outline, standing on y = 0: move them to its outer edge.
        tab is (width, thickness of the panel with the slots). The clearance is all in the slots."""
        width, depth = tab
        return self._row(edge_length, count, width, 0, depth)

    def slots(self, edge_length, count, tab, clearance=0.1):
        """Slots to subtract from the mating panel, centered on y = 0.
        tab is (width, thickness of the panel with the tabs)."""
        width, thick = tab
        half = thick / 2 + clearance
        return self._row(edge_length, count, width + 2 * clearance, -half, half)

    def _row(self, length, count, width, y0, y1):
        if count < 1 or width <= 0 or y1 <= y0 or count * width > length:
            raise ValueError("Use at least 1 tab, with a size above 0, and no more than fit on the edge.")
        centers = [-length / 2 + (i + 0.5) * length / count for i in range(count)]
        return Sketch(Compound([rect(x - width / 2, x + width / 2, y0, y1) for x in centers]).wrapped)


class Panel:
    """A flat area of the part, in its own x and y. In a flange, y = 0 is the bend and "top" is away from it."""

    def __init__(self, sheet, outline, in_space, in_flat):
        self.sheet, self.in_space, self.in_flat = sheet, in_space, in_flat
        self.face = one_face(outline, "Give each panel one connected outline.")
        box = self.face.bounding_box()
        if max(abs(box.min.Z), abs(box.max.Z)) > TOL:
            raise ValueError("Draw the outline on the XY plane.")
        self.cuts, self.ends = [], []  # reliefs, and (point, direction) of each end of each bend
        sheet.panels.append(self)

    def cut_face(self):
        if not self.cuts:
            return self.face
        return one_face(self.face.cut(*self.cuts), "A relief cuts a panel apart: use a smaller relief or widen it.")

    def flange(self, edge, length=None, angle=90, up=True, start=0, end=0, outline=None):
        """Bend a flange off an edge ("left", "right", "top", "bottom" or an Edge of the outline).

        The edge is the tangent line where the bend starts, so a 90 degree flange adds radius + thickness
        beyond it. length is the flat length after the bend. start and end are left free at the ends of
        the edge; start is the end with the smaller x (then y). An outline replaces length: x runs along
        the edge from the middle of that span, to the right as seen looking out over the edge, and y away
        from the bend. The bend is as wide as the outline's edge on y = 0.
        """
        sheet = self.sheet
        if not 0 < angle <= 180:
            raise ValueError("Use a bend angle above 0 and at most 180 degrees.")
        if (length is None) == (outline is None):
            raise ValueError("Give a flange either a length or an outline.")
        if length is not None and length <= 0:
            raise ValueError("Give the flange a length above 0.")
        middle, out, size = self._edge(edge)
        along = out.cross(Vector(0, 0, 1))
        if start < 0 or end < 0 or start + end >= size - TOL:
            raise ValueError(f"Keep start and end at 0 or more, together shorter than the edge ({size:g} mm).")
        if along.X < -TOL or (abs(along.X) <= TOL and along.Y < 0):
            start, end = end, start
        width = size - start - end
        frame = Plane(middle + along * ((start - end) / 2), x_dir=along, z_dir=(0, 0, 1)).location

        if outline is None:
            outline = rect(-width / 2, width / 2, 0, length)
        face = one_face(outline, "Give each panel one connected outline.")
        base = [e.bounding_box() for e in face.edges() if e.geom_type == GeomType.LINE]
        base = [b for b in base if max(abs(b.min.Y), abs(b.max.Y)) <= TOL]
        if not base or face.bounding_box().min.Y < -TOL:
            raise ValueError("Draw the flange outline at y = 0 and above, with a straight edge on y = 0.")
        x0, x1 = min(b.min.X for b in base), max(b.max.X for b in base)
        if x0 < -width / 2 - TOL or x1 > width / 2 + TOL:
            raise ValueError(f"Keep the outline's edge on y = 0 within {width:g} mm, the room on this edge.")

        center = sheet.t + sheet.r if up else -sheet.r
        swing = Pos(0, 0, center) * Rot(X=angle if up else -angle) * Pos(0, 0, -center)
        child = Panel(sheet, face, self.in_space * frame * swing,
                      self.in_flat * frame * Pos(0, sheet.allowance(angle)))
        sheet.bends.append({"x0": x0, "x1": x1, "angle": angle, "up": up, "center": center,
                            "space": self.in_space * frame, "flat": self.in_flat * frame})
        self._relieve(frame, x0, x1, along, child)
        return child

    def _edge(self, edge):
        """Middle, outward direction and length of the named or given edge."""
        if isinstance(edge, str):
            if edge not in SIDES:
                raise ValueError(f'There is no edge "{edge}": use "left", "right", "top", "bottom" or an Edge.')
            side = Vector(*SIDES[edge], 0)
            found = [(m, n, s) for m, n, s in map(self._measure, self.face.edges().filter_by(GeomType.LINE))
                     if n.dot(side) > 0.7]
            if not found:
                raise ValueError(f"The outline has no straight {edge} edge: pick another edge.")
            return max(found, key=lambda f: (round(f[0].dot(side), 6), f[2]))
        if edge.geom_type != GeomType.LINE:
            raise ValueError("Bend only along a straight edge.")
        wires = [self.face.outer_wire(), *self.face.inner_wires()]
        if not all(any(w.distance_to(edge @ at) < TOL for w in wires) for at in (0, 0.5, 1)):
            raise ValueError("That edge is not part of this panel's outline: take it from the outline you gave.")
        return self._measure(edge)

    def _measure(self, edge):
        middle = edge @ 0.5
        out = (edge % 0.5).cross(Vector(0, 0, 1)).normalized()
        if touches(self.face, middle + out * 1e-4):
            out = -out
        return middle, out, edge.length

    def _relieve(self, frame, x0, x1, along, child):
        sheet, w = self.sheet, self.sheet.relief
        depth = max(sheet.r + sheet.t, w / 2)
        bend = sheet.bends[-1]
        for x, away in ((x0, -1), (x1, 1)):
            point = (frame * Pos(x, 0)).position
            if touches(self.face, (frame * Pos(x + away * 1e-4, -1e-4)).position):
                middle = x + away * w / 2
                if depth > w / 2 + TOL:
                    self.cuts.append(rect(middle - w / 2, middle + w / 2, w / 2 - depth, 0).moved(frame))
                self.cuts.append(disc(w / 2, middle, w / 2 - depth).moved(frame))
            found = [o for p, d, *o in self.ends if (point - p).length < TOL and along.cross(d).length > TOL]
            end = (bend, "x0" if away < 0 else "x1", child, x)
            if found:
                self.cuts.append(disc(w, point.X, point.Y))
                # open the relief to the outside: both bends stop short of the corner, and both flanges are notched
                for other, side, panel, at in [end, *found]:
                    if other["x1"] - other["x0"] > 2 * w:
                        other[side] = at + (w if side == "x0" else -w)
                        panel.cuts.append(disc(w, at, 0))
            self.ends.append((point, along, *end))
