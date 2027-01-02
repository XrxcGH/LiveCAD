"""Dimensioned engineering drawings from exact shapes: views, dimensions and sheets as plain data, in sheet mm.

A sheet is {"width", "height", "title", "items", "dims"}. An item is a line, polyline, circle, arc, polygon (filled)
or text, with a layer. `dims` repeats what the sheet dimensions, as data. server/drawing.py prints sheets as PDF.
Every value is measured from the shape but the nominal diameter of a fit. What only the designer knows comes in
part["drawing"].
"""
import math
import re
import sys
from functools import cached_property
from types import SimpleNamespace

import build123d as b
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Section
from OCP.BRepLib import BRepLib
from OCP.BRepTools import BRepTools
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape, HLRBRep_PolyAlgo, HLRBRep_PolyHLRToShape
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf

from cad_gaps import CALLOUT, CERTAIN, CLASS, entry_for, number, read, seated, thread_text
from cad_flat import _tube, _unfold
from cad_making import Part
from cad_mesh import bounds, keys, placement, submap, triangles
from cad_processes import PROCESSES

H, SMALL, GAP = 3.5, 2.5, 0.9  # ISO 3098 text heights and the least space between texts
ROW = H + 2 * GAP
# One template for every sheet, on the smallest paper of a list and enlarged as a whole on the others: the frame, and at
# its right a column with the isometric view, the table, the notes, and the title block.
MARGIN = 10  # from the paper edge to the frame
COLUMN = 130
TITLE_ROW = 12  # a small name over a value, or over a long one on two lines
TITLE_W, TITLE_H = COLUMN, 5 * TITLE_ROW
ISO_BOX = (118, 50)  # the room of the isometric view, at the top of the column
TABLE_DROP = ISO_BOX[1] + 13  # from the top of the frame to the table under it
TABLE_ROW = 7.5  # one line, or two where a text is long
BAND = 90  # the height of the front and side views of an assembly, at the bottom
# where the middle of the part stands in each view, as parts of the view area: views beside each other, or the side view
# or section under the main one ("stacked"); first angle puts them on the other sides
POINTS = {"third": {"main": (0.4, 0.5), "right": (0.92, 0.5), "top": (0.4, 0.84)},
          "first": {"main": (0.5, 0.5), "right": (0.08, 0.5), "top": (0.5, 0.16)},
          "stacked third": {"main": (0.44, 0.74), "right": (0.44, 0.32), "top": (0.44, 0.9)},
          "stacked first": {"main": (0.44, 0.74), "right": (0.44, 0.3), "top": (0.44, 0.52)}}
SCALES = [50, 20, 10, 5, 2, 1, 1 / 2, 1 / 5, 1 / 10, 1 / 20, 1 / 50, 1 / 100, 1 / 200]  # ISO 5455
PAPER = {"mm": [("A3", 420, 297), ("A2", 594, 420), ("A1", 841, 594)],
         "inch": [("B", 431.8, 279.4), ("C", 558.8, 431.8), ("D", 863.6, 558.8)]}
NOT_STATED = "Not stated"
AXES = np.eye(3)
# view name -> (toward the viewer, to the right), in the drawing's own axes: X right, Y up, Z toward the viewer
VIEWS = {"main": ((0, 0, 1), (1, 0, 0)), "right": ((1, 0, 0), (0, 0, -1)), "top": ((0, 1, 0), (1, 0, 0)),
         "iso": ((1, 1, 1), (1, 0, -1))}
# view -> the drawing axis and sign that run to the right and up on the screen
SCREEN = {"main": ((0, 1), (1, 1)), "right": ((2, -1), (1, 1)), "top": ((0, 1), (2, -1))}
FACE_ON = {2: "main", 0: "right", 1: "top"}


def clean(text, limit=80):
    """Text from a person or a file as one safe line."""
    text = re.sub(r"\s+", " ", str("" if text is None else text))
    text = re.sub("[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\ud800-\udfff\ufeff\ufffe\uffff{}]", "", text).strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def fmt(value):
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


# Text metrics. drawing.py squeezes any string that its font would set wider than this, so boxes hold on paper.

def _advance(char):
    if char in ".,:;'|!ijlI ":
        return 0.45
    if char in "()[]-frt/\"":
        return 0.58
    if char in "MWm@%":
        return 1.32
    if char.isdigit():
        return 0.82
    if char in "EFLST":
        return 0.78
    if char in "BJKPRXYZ":
        return 0.9
    if ord(char) >= 0x2E80:
        return 1.45
    return 1.02 if char.isupper() else 0.84


SYMBOLS = {"{d}": 1.0, "{cb}": 1.35, "{cs}": 1.35, "{dp}": 1.1}


def _tokens(text):
    return [t for t in re.split(r"(\{(?:d|cb|cs|dp)\})", text) if t]


def width_of(text, h=H):
    return h * sum(SYMBOLS[t] if t in SYMBOLS else sum(map(_advance, t)) for t in _tokens(text))


def fit(text, width, h=H):
    """(text, height) that goes into a width: smaller first, then cut."""
    if width_of(text, h) > width:
        h = SMALL
    if width_of(text, h) > width:
        while text and width_of(text + "...", h) > width:
            text = text[:-1]
        text = text.rstrip() + "..."
    return text, h


def wrap(text, width, h=SMALL):
    lines, line, words = [], "", []
    for word in text.split():
        while len(word) > 1 and width_of(word, h) > width:  # a word wider than the room is broken, not cut
            n = next((n for n in range(len(word) - 1, 1, -1) if width_of(word[:n], h) <= width), 1)
            words.append(word[:n])
            word = word[n:]
        words.append(word)
    for word in words:
        trial = f"{line} {word}".strip()
        if line and width_of(trial, h) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return [fit(t, width, h)[0] for t in lines + [line] if t]


def text_box(item):
    """[x0, y0, x1, y1] of a text item."""
    h, w = item["height"], item.get("width_mm", width_of(item["text"], item["height"]))
    left = -w * {"left": 0, "center": 0.5, "right": 1}[item["align"]]
    x, y = item["at"]
    if item.get("angle", 0) == 90:
        return [x - h, y + left, x + 0.25 * h, y + left + w]
    return [x + left, y - 0.25 * h, x + left + w, y + h]


class Canvas:
    """Items in one coordinate system. A view draws into one and is moved onto the sheet."""

    def __init__(self):
        self.items, self.dims = [], []

    def add(self, type_, layer, width=None, **data):
        item = {"type": type_, "layer": layer, **data}
        if width:
            item["width"] = width
        self.items.append(item)
        return item

    def line(self, a, c, layer="dimension", width=None):
        self.add("line", layer, width, a=_xy(a), b=_xy(c))

    def path(self, points, layer="dimension", width=None):
        self.add("polyline", layer, width, points=[_xy(p) for p in points], closed=False)

    def rect(self, x0, y0, x1, y1, layer="frame", width=0.25):
        self.add("polyline", layer, width, points=[_xy(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))],
                 closed=True)

    def circle(self, center, radius, layer="dimension", width=None):
        self.add("circle", layer, width, center=_xy(center), radius=round(radius, 3))

    def fill(self, points, layer="dimension"):
        self.add("polygon", layer, points=[_xy(p) for p in points])

    def arrow(self, tip, tail, layer="dimension"):
        tip, way = np.array(tip, float), np.array(tail, float) - np.array(tip, float)
        way /= np.linalg.norm(way) or 1
        side = np.array([-way[1], way[0]]) * 0.55
        self.fill([tip, tip + way * 3 + side, tip + way * 3 - side], layer)

    def text(self, at, text, h=H, align="left", angle=0, layer="text"):
        """Text with {d} {cb} {cs} {dp}, whose symbols are drawn: fonts lack them."""
        total = width_of(text, h)
        along = -total * {"left": 0, "center": 0.5, "right": 1}[align]
        turn = (lambda x, y: (at[0] - y, at[1] + x)) if angle == 90 else (lambda x, y: (at[0] + x, at[1] + y))
        parts = _tokens(text)
        for i, token in enumerate(parts):
            w = width_of(token, h)
            if token in SYMBOLS:
                self._symbol(token, lambda x, y, at_=along: turn(at_ + x * h, y * h), h)
            elif token.strip():
                lead = width_of(token[:len(token) - len(token.lstrip())], h)
                self.add("text", layer, at=_xy(turn(along + lead, 0)), text=token.strip(), height=h,
                         align="left", angle=angle, width_mm=round(width_of(token.strip(), h), 3),
                         **({"fill": True} if parts[i + 1:i + 2] and parts[i + 1] in SYMBOLS else {}))
            along += w
        return total

    def _symbol(self, token, p, h):
        def stroke(*points):
            self.add("polyline", "text", 0.25, points=[_xy(p(x, y)) for x, y in points], closed=False)

        if token == "{d}":
            self.circle(p(0.45, 0.45), 0.34 * h, "text", 0.25)
            stroke((0.08, -0.02), (0.82, 0.92))
        elif token == "{cb}":
            stroke((0.15, 0.8), (0.15, 0.1), (1.15, 0.1), (1.15, 0.8))
        elif token == "{cs}":
            stroke((0.1, 0.85), (0.65, 0.1), (1.2, 0.85))
        else:  # depth
            stroke((0.15, 0.95), (0.95, 0.95))
            stroke((0.55, 0.95), (0.55, 0.05))
            stroke((0.3, 0.4), (0.55, 0.05), (0.8, 0.4))

    def extents(self):
        low, high = [1e9, 1e9], [-1e9, -1e9]
        for item in self.items:
            for x, y in _points(item):
                low = [min(low[0], x), min(low[1], y)]
                high = [max(high[0], x), max(high[1], y)]
        return [*low, *high] if self.items else [0, 0, 0, 0]

    def put(self, other, dx, dy, f=1):
        """The items of another canvas, enlarged by f and then moved."""
        for item in other.items:
            moved = dict(item)
            for key in ("a", "b", "center", "at"):
                if key in moved:
                    moved[key] = _xy((moved[key][0] * f + dx, moved[key][1] * f + dy))
            if "points" in moved:
                moved["points"] = [_xy((x * f + dx, y * f + dy)) for x, y in moved["points"]]
            for key in ("radius", "height", "width", "width_mm") if f != 1 else ():
                if key in moved:
                    moved[key] = round(moved[key] * f, 3)
            self.items.append(moved)
        self.dims += other.dims


def _xy(p):
    return [round(float(p[0]), 3) + 0.0, round(float(p[1]), 3) + 0.0]


def _points(item):
    if item["type"] == "text":
        x0, y0, x1, y1 = text_box(item)
        return [(x0, y0), (x1, y1)]
    if item["type"] == "arc":  # only the part of the circle that is drawn: a large radius is mostly not
        (x, y), r, start = item["center"], item["radius"], item["start"]
        sweep = (item["end"] - start) % 360 or 360
        turns = [start, start + sweep] + [q for q in (0, 90, 180, 270) if (q - start) % 360 < sweep]
        return [(x + r * math.cos(math.radians(t)), y + r * math.sin(math.radians(t))) for t in turns]
    if item["type"] == "circle":
        (x, y), r = item["center"], item["radius"]
        return [(x - r, y - r), (x + r, y + r)]
    return [item["a"], item["b"]] if item["type"] == "line" else item["points"]


def segments(item):
    """A drawn item as straight pieces, to test for collisions."""
    if item["type"] == "line":
        return [(item["a"], item["b"])]
    if item["type"] in ("circle", "arc"):
        start, end = (item["start"], item["end"]) if item["type"] == "arc" else (0, 360)
        sweep = (end - start) % 360 or 360
        angles = np.radians(start + sweep * np.linspace(0, 1, max(4, int(sweep / 10)) + 1))
        points = np.array(item["center"]) + item["radius"] * np.stack([np.cos(angles), np.sin(angles)], 1)
    elif item["type"] == "text":
        return []
    else:
        points = item["points"] + (item["points"][:1] if item.get("closed") or item["type"] == "polygon" else [])
    return list(zip(points[:-1], points[1:]))


def crosses(segment, box):
    """Does a straight piece enter a box?"""
    (x0, y0), (x1, y1) = segment
    low, high = 0.0, 1.0
    for start, step, a, c in ((x0, x1 - x0, box[0], box[2]), (y0, y1 - y0, box[1], box[3])):
        if abs(step) < 1e-12:
            if not a < start < c:
                return False
            continue
        t0, t1 = sorted(((a - start) / step, (c - start) / step))
        low, high = max(low, t0), min(high, t1)
    return high - low > 1e-9


def clip(a, c, boxes):
    """The parts of a straight piece that lie outside every box."""
    a, c = np.array(a, float), np.array(c, float)
    spans = [(0.0, 1.0)]
    for box in boxes:
        low, high = 0.0, 1.0
        for start, step, lo, hi in zip(a, c - a, box[:2], box[2:]):
            if abs(step) < 1e-12:
                if not lo < start < hi:
                    low, high = 1.0, 0.0
                continue
            t0, t1 = sorted(((lo - start) / step, (hi - start) / step))
            low, high = max(low, t0), min(high, t1)
        if high > low:
            spans = [piece for s0, s1 in spans for piece in ((s0, min(s1, low)), (max(s0, high), s1))
                     if piece[1] - piece[0] > 1e-6]
    return [(a + (c - a) * s0, a + (c - a) * s1) for s0, s1 in spans]


def break_at_texts(canvas, gap=0.5):
    """No dimension, center or cutting line runs through a text: each stops short of it."""
    found = [text_box(i) for i in canvas.items if i["type"] == "text"]
    if not found:
        return
    boxes = np.array(found) + [-gap, -gap, gap, gap]
    out = []
    for item in canvas.items:
        if item["layer"] not in ("dimension", "center", "hidden", "section") or item["type"] not in ("line", "polyline"):
            out.append(item)
            continue
        points = np.array(_points(item))
        near = boxes[((boxes[:, :2] < points.max(0)) | (boxes[:, :2] == points.max(0))).all(1)
                     & ((boxes[:, 2:] > points.min(0)) | (boxes[:, 2:] == points.min(0))).all(1)]
        if not len(near):
            out.append(item)
            continue
        pieces = segments(item)
        cuts = [clip(a, c, near) for a, c in pieces]
        if all(len(k) == 1 and math.dist(k[0][0], a) + math.dist(k[0][1], c) < 1e-6 for k, (a, c) in zip(cuts, pieces)):
            out.append(item)
            continue
        rest = {k: v for k, v in item.items() if k not in ("a", "b", "points", "closed", "type")}
        out += [{**rest, "type": "line", "a": _xy(a), "b": _xy(c)} for k in cuts for a, c in k if math.dist(a, c) > 0.2]
    canvas.items = out


def overlap(a, c, gap=0.0):
    return a[0] < c[2] + gap and c[0] < a[2] + gap and a[1] < c[3] + gap and c[1] < a[3] + gap


def pack(wanted, widths, gap=2.0):
    """Centers for blocks of these widths, in the same order, apart and as near to `wanted` as can be."""
    offsets = [0.0]
    for a, c in zip(widths, widths[1:]):
        offsets.append(offsets[-1] + (a + c) / 2 + gap)
    return [p + o for p, o in zip(spread([w - o for w, o in zip(wanted, offsets)], 0), offsets)]


def spread(wanted, space):
    """Positions in the same order as `wanted` (rising), at least `space` apart and as near as can be."""
    groups = []  # [sum of where the first would stand, count]
    for value in wanted:
        groups.append([value, 1])
        while len(groups) > 1:
            (s0, n0), (s1, n1) = groups[-2], groups[-1]
            if s0 / n0 + n0 * space <= s1 / n1 + 1e-9:
                break
            groups[-2:] = [[s0 + s1 - n1 * n0 * space, n0 + n1]]
    return [total / count + i * space for total, count in groups for i in range(count)]


# Projection

def _project(shape, view):
    """{"visible", "hidden", "smooth"}: primitives in the view's plane, in model mm."""
    # the exact algorithm can take half a minute a view on spline edges (where cylinders meet at a slant), the
    # polygon one on a fine mesh under a second
    curved = sum(BRepAdaptor_Curve(TopoDS.Edge(e)).GetType().name == "GeomAbs_BSplineCurve"
                 for e in keys(submap(shape, Kind.TopAbs_EDGE)) if not BRep_Tool.Degenerated_s(TopoDS.Edge(e)))
    if curved > 2:
        BRepMesh_IncrementalMesh(shape, 0.005, False, 0.2, True)
        algo = HLRBRep_PolyAlgo()
        algo.Load(shape)
        algo.Projector(_projector(*view))
        algo.Update()
        out = HLRBRep_PolyHLRToShape()
        out.Update(algo)
        found = _chained
    else:
        algo = HLRBRep_Algo()
        algo.Add(shape)
        algo.Projector(_projector(*view))
        algo.Update()
        algo.Hide()
        out = HLRBRep_HLRToShape(algo)
        found = _primitives
    return {"visible": found(out.VCompound(), out.OutLineVCompound()),
            "hidden": found(out.HCompound(), out.OutLineHCompound()),
            "smooth": found(out.Rg1LineVCompound())}


def _chained(*compounds):
    """The polygon algorithm's many short lines, joined end to end: dashes run on and a sheet stays small."""
    segments_ = [(p[1], p[2]) for p in _primitives(*compounds) if p[0] == "line"]
    key = lambda p: (round(p[0], 4), round(p[1], 4))
    at = {}
    for i, ends in enumerate(segments_):
        for p in ends:
            at.setdefault(key(p), []).append(i)
    used, out = set(), []
    for i, (a, c) in enumerate(segments_):
        if i in used:
            continue
        used.add(i)
        chain = [a, c]
        for _ in range(2):  # on from one end, then from the other
            while True:
                end = key(chain[-1])
                j = next((j for j in at[end] if j not in used), None)
                if j is None:
                    break
                used.add(j)
                p, q = segments_[j]
                q = q if key(p) == end else p
                (ux, uy), (vx, vy) = np.subtract(chain[-1], chain[-2]), np.subtract(q, chain[-1])
                if abs(ux * vy - uy * vx) < 1e-7 and ux * vx + uy * vy > 0:
                    chain[-1] = q
                else:
                    chain.append(q)
            chain.reverse()
        out.append(("line", *chain) if len(chain) == 2 else ("poly", chain))
    return out


def _projector(toward, right):
    return HLRAlgo_Projector(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(*toward), gp_Dir(*right)))


def _primitives(*compounds):
    found = []
    for compound in compounds:
        if compound.IsNull():
            continue
        BRepLib.BuildCurves3d_s(compound)
        for edge in keys(submap(compound, Kind.TopAbs_EDGE)):
            try:
                curve = BRepAdaptor_Curve(TopoDS.Edge(edge))
                kind, t0, t1 = curve.GetType().name, curve.FirstParameter(), curve.LastParameter()
            except Exception:  # an edge that the hidden line removal left without a curve
                continue

            def at(t):
                p = curve.Value(t)
                return (p.X(), p.Y())

            if kind == "GeomAbs_Line":
                if math.dist(at(t0), at(t1)) > 1e-6:
                    found.append(("line", at(t0), at(t1)))
                continue
            if kind == "GeomAbs_Circle":
                circle = curve.Circle()
                c, r = circle.Location(), circle.Radius()
                if abs(circle.Axis().Direction().Z()) > 1 - 1e-6:
                    if abs(t1 - t0) > 2 * math.pi - 1e-4:
                        found.append(("circle", (c.X(), c.Y()), r))
                        continue
                    start, mid, end = (math.degrees(math.atan2(p[1] - c.Y(), p[0] - c.X()))
                                       for p in (at(t0), at((t0 + t1) / 2), at(t1)))
                    if (mid - start) % 360 > (end - start) % 360:
                        start, end = end, start
                    found.append(("arc", (c.X(), c.Y()), r, start, end))
                    continue
            points = [at(t0 + (t1 - t0) * i / 40) for i in range(41)]
            if math.dist(min(points), max(points)) > 1e-6:
                found.append(("poly", points))
    return found


def _extent(primitives):
    points = []
    for p in primitives:
        if p[0] == "line":
            points += p[1:]
        elif p[0] == "poly":
            points += p[1]
        elif p[0] == "circle":
            points += [(p[1][0] - p[2], p[1][1] - p[2]), (p[1][0] + p[2], p[1][1] + p[2])]
        else:
            angles = np.radians(p[3] + ((p[4] - p[3]) % 360) * np.linspace(0, 1, 25))
            points += list(zip(p[1][0] + p[2] * np.cos(angles), p[1][1] + p[2] * np.sin(angles)))
    points = np.array(points) if points else np.zeros((1, 2))
    return [*points.min(0), *points.max(0)]


def _key(p):
    return (p[0], *(tuple(np.round(np.ravel(v), 2)) for v in p[1:]))


def _draw(canvas, lines, scale, hidden=True, smooth=False):
    """Projected lines at a scale, the model's projected origin on the canvas origin."""
    def one(p, layer, width=None):
        def at(q):
            return (q[0] * scale, q[1] * scale)

        if p[0] == "line":
            canvas.line(at(p[1]), at(p[2]), layer, width)
        elif p[0] == "poly":
            canvas.path([at(q) for q in p[1]], layer, width)
        elif p[0] == "circle":
            canvas.circle(at(p[1]), p[2] * scale, layer, width)
        else:
            canvas.add("arc", layer, width, center=_xy(at(p[1])), radius=round(p[2] * scale, 3),
                       start=round(p[3], 3), end=round(p[4], 3))

    seen = {_key(p) for p in lines["visible"]}
    if hidden:
        for p in lines["hidden"]:
            if _key(p) not in seen:
                one(p, "hidden")
    if smooth:
        for p in lines["smooth"]:
            one(p, "visible", 0.25)
    for p in lines["visible"]:
        one(p, "visible")


# Orientation and features

def _turn(shape, x, y, z):
    """The shape with the directions x, y, z turned onto X, Y, Z."""
    trsf = gp_Trsf()
    trsf.SetValues(*x, 0, *y, 0, *z, 0)
    return shape.moved(b.Location(trsf))


def _k(vector):
    """The axis a direction runs along, or None."""
    k = int(np.argmax(np.abs(vector)))
    return k if abs(vector[k]) > 1 - 1e-6 else None


def _normal(face):
    return face.samples[0][1] if face.samples else None


class Model:
    """A shape in drawing axes, with its holes and faces found."""

    def __init__(self, shape):
        self.shape = shape
        self.part = Part(shape.wrapped)
        low, high = bounds(shape.wrapped)
        self.low, self.high = np.array(low), np.array(high)
        self.size = self.high - self.low
        self.holes, self.in_holes = self._holes()

    def _holes(self):
        """Full round holes, stepped ones as one: entry, bore, depth, counterbore, countersink."""
        lines = {}
        for f in self.part.faces:
            if f.axis is None or _k(f.axis) is None or f.kind.name not in ("GeomAbs_Cylinder", "GeomAbs_Cone"):
                continue
            k = _k(f.axis)
            if not f.samples:
                continue
            point, normal = f.samples[0]
            out = point - f.origin
            out[k] = 0
            if float(normal @ out) >= 0:
                continue
            across = tuple(np.round(np.delete(f.origin, k), 5) + 0.0)
            box = f.box
            t0, t1 = box[0][k], box[1][k]
            away = f.points - f.origin
            away[:, k] = 0
            radius = np.linalg.norm(away, axis=1)
            along = f.points[:, k]
            r0 = float(radius[along < t0 + 1e-3].mean()) if (along < t0 + 1e-3).any() else 0.0
            r1 = float(radius[along > t1 - 1e-3].mean()) if (along > t1 - 1e-3).any() else 0.0
            cone = not f.cylinder
            if f.cylinder:
                r0 = r1 = f.radius
            entry = lines.setdefault((k, across), {}).setdefault(
                (cone, round(r0, 3), round(r1, 3), round(t0, 3), round(t1, 3)), [0.0, []])
            entry[0] += f.turn
            entry[1].append(f)
        holes, used = [], set()
        for (k, across), found in sorted(lines.items()):
            segs = sorted(((t0, t1, r0, r1, cone, faces) for (cone, r0, r1, t0, t1), (turned, faces) in found.items()
                           if turned > 2 * math.pi - 0.05), key=lambda s: s[:2])
            stacks = []
            for seg in segs:
                if stacks and seg[0] <= max(s[1] for s in stacks[-1]) + 0.01:
                    stacks[-1].append(seg)
                else:
                    stacks.append([seg])
            for stack in stacks:
                hole = self._stack(k, across, stack)
                if hole:
                    holes.append(hole)
                    used |= {f.n for s in stack for f in s[5]}
        return holes, used

    def _stack(self, k, across, stack):
        bores = [s for s in stack if not s[4]]
        if not bores:
            return None
        bore = min(s[2] for s in bores)
        ends = min(s[0] for s in stack), max(s[1] for s in stack)
        point = np.insert(np.array(across, float), k, 0.0)
        open_ = []
        for end, t in enumerate(ends):
            p = point.copy()
            p[k] = t + (0.02 if end else -0.02)
            tip = any(s[4] and min(s[2], s[3]) < 0.05 and abs(s[end] - t) < 0.01 for s in stack)
            open_.append(not tip and not self.part.inside(p))
        if not any(open_):
            return None
        through = all(open_)
        widest = max(max(s[2], s[3]) for s in stack)
        faces = {f.n: f for s in stack for f in s[5]}
        levels = [self._face_level(k, point, end, t, faces, widest) if open_[end] else t for end, t in enumerate(ends)]
        # from each open end inward, what is wider than the bore: ("cb", d, depth) or ("cs", d, angle)
        features, listed = [[], []], set()
        for end in (0, 1):
            if not open_[end]:
                continue
            sign, previous = 1 if end else -1, math.inf
            for seg in sorted(stack, key=lambda s: -sign * s[end]):
                t0, t1, r0, r1, cone, _ = seg
                if cone:
                    if min(r0, r1) < 0.05 or max(r0, r1) <= bore + 0.01:
                        break
                    half = math.atan2(abs(r1 - r0), t1 - t0)
                    top = r1 if end else r0
                    if not features[end]:  # measured where it leaves the flat face
                        top -= max(0, sign * (seg[end] - levels[end])) * math.tan(half)
                    features[end].append(("cs", 2 * top, 2 * math.degrees(half)))
                    previous = 2 * min(r0, r1)
                elif r0 <= bore + 0.01 or 2 * r0 > previous + 0.02:
                    break
                else:
                    features[end].append(("cb", 2 * r0, sign * (levels[end] - seg[1 - end])))
                    previous = 2 * r0
                listed.add(seg[:5])
        if through:
            side = 1 if features[1] or not features[0] else -1
        else:
            side = 1 if open_[1] else -1
        first = int(side > 0)
        near, far = features[first], features[1 - first]
        # grooves and whatever else lies inside, from the face the hole starts in
        for seg in stack:
            t0, t1, r0, r1, cone, _ = seg
            if seg[:5] in listed or max(r0, r1) <= bore + 0.01 or cone and min(r0, r1) < 0.05:
                continue
            at = levels[first] - t1 if side > 0 else t0 - levels[first]
            if cone:
                near.append(("cs", 2 * max(r0, r1), 2 * math.degrees(math.atan2(abs(r1 - r0), t1 - t0)), at))
            else:
                near.append(("gr", 2 * r0, t1 - t0, at))
        entry = point.copy()
        entry[k] = ends[first]
        depth = None
        if not through:  # to the deepest end, measured from the face the hole starts in
            depth = levels[1] - min(s[0] for s in bores) if side > 0 else max(s[1] for s in bores) - levels[0]
        outer = max([2 * bore] + [f[1] for f in near + far])
        return {"k": k, "side": side, "at": entry, "d": 2 * bore, "through": through, "depth": depth,
                "near": near, "far": far, "outer": outer, "walls": 1, "ends": ends}

    def _face_level(self, k, point, end, t, faces, reach):
        """The level of the flat face a hole's mouth touches: its rim also climbs a fillet or a slope beside it."""
        sign = 1 if end else -1
        low, high = np.delete(point, k) - reach - 0.1, np.delete(point, k) + reach + 0.1
        flats = [f for f in self.part.faces if f.plane and f.n not in faces and f.samples
                 and _k(_normal(f)) == k and _normal(f)[k] * sign > 0 and sign * (f.samples[0][0][k] - t) < 0.01
                 and (np.delete(f.box[0], k) <= high).all() and (np.delete(f.box[1], k) >= low).all()]
        found = []
        for e in self.part.edges_among([*faces.values(), *flats]) if flats else []:
            for mine, other in ((e.a, e.b), (e.b, e.a)):
                # beyond the hole: not the floor of a counterbore
                if mine.n in faces and other.n not in faces \
                        and np.linalg.norm(np.delete(other.points - point, k, axis=1), axis=1).max() > reach + 0.01:
                    found.append(float(other.samples[0][0][k]))
        if not found or any(abs(v - t) < 0.01 for v in found):
            return t
        return sign * max(sign * v for v in found)


# Choosing the drawing axes

def _directions(part):
    """Three square directions of the part: its own axes when its faces are square to them."""
    ways = [_normal(f) if f.plane else f.axis for f in part.faces]
    ways = [w for w in ways if w is not None]
    if not ways or sum(_k(w) is not None for w in ways) > 0.6 * len(ways):
        return list(AXES)
    return part.frame


def _square(n, right=None):
    """(x, y, z) of the drawing for a main view that looks along -n."""
    n = np.array(n, float)
    if right is None:
        k = int(np.argmax(np.abs(n)))
        right = {(0, 1): (0, 1, 0), (0, -1): (0, -1, 0), (1, 1): (-1, 0, 0), (1, -1): (1, 0, 0),
                 (2, 1): (1, 0, 0), (2, -1): (1, 0, 0)}[k, 1 if n[k] > 0 else -1]
    right = np.array(right, float)
    right = right - n * float(right @ n)
    right /= np.linalg.norm(right)
    return right, np.cross(n, right), n


def _revolved(shape, part):
    """The axis of a turned part, or None."""
    areas = {}
    for f in part.faces:
        if f.axis is None or _k(f.axis) is None or f.concave:
            continue
        k = _k(f.axis)
        key = k, tuple(np.round(np.delete(f.origin, k), 3) + 0.0)
        areas[key] = areas.get(key, 0) + f.area_perimeter[0]
    if not areas:
        return None
    (k, across), area = max(areas.items(), key=lambda a: a[1])
    low, high = bounds(shape.wrapped)
    size, middle = np.delete(np.subtract(high, low), k), np.delete(np.add(high, low) / 2, k)
    total = sum(f.area_perimeter[0] for f in part.faces if not (f.plane and _normal(f) is not None
                                                                and abs(_normal(f)[k]) > 0.99))
    if max(size) - min(size) > 0.12 * max(size) or np.abs(middle - across).max() > 0.08 * max(size) \
            or area < 0.6 * total:
        return None
    return k


def _hollow(solid, tube):
    """Is its volume about that of a tube of this section and length? A motor or a cup with a wall is not."""
    section, wall = tube["section"], tube["wall"]
    if len(section) == 2:
        area = math.pi * (section[0] - wall) * wall
    else:
        area = section[0] * section[1] - (section[0] - 2 * wall) * (section[1] - 2 * wall)
    return solid.volume < 1.005 * area * tube["length"]


def _orient(shape, process):
    """(x, y, z, kind): the directions of the part that become right, up and toward the viewer."""
    part = Part(shape.wrapped)
    ways = _directions(part)
    if not np.allclose(ways, AXES):
        # work in the part's own directions first
        x, y, z = ways
        found = _orient(_turn(shape, x, y, z), process)
        back = np.array(ways)
        return (*(np.array(v) @ back for v in found[:3]), found[3])
    low, high = bounds(shape.wrapped)
    size = np.subtract(high, low)
    if all(f.kind.name == "GeomAbs_Torus" for f in part.faces):  # an O ring: face on, or no size shows
        return (*_square(AXES[int(np.argmin(size))]), "block")
    if process == "tube" or not process:
        tube = _tube(shape.solids()[0]) if len(shape.solids()) == 1 else None
        if tube and (process == "tube" or _hollow(shape.solids()[0], tube)):
            k = int(np.argmax(size))
            across = [i for i in range(3) if i != k]
            holes = Model(shape).holes
            # a slanted end cut only shows its angle when it is seen edge on
            cuts = [_normal(f) for f in part.faces if f.plane and f.samples and 0.05 < abs(_normal(f)[k]) < 0.999]
            n = max(across, key=lambda i: (sum(h["k"] == i for h in holes), sum(abs(m[i]) < 1e-6 for m in cuts),
                                           size[across[1 - across.index(i)]], i))
            return (*_square(AXES[n], AXES[k]), "tube")
    if process in ("turn", "millturn") or not process:
        k = _revolved(shape, part)
        if k is not None:
            # a keyway or flat faces the viewer
            flats = [_normal(f) for f in part.faces if f.plane and f.samples and abs(_normal(f)[k]) < 1e-6]
            ends = [f.axis for f in part.faces if f.cylinder and f.concave and f.turn < 2 * math.pi - 0.1
                    and abs(f.axis[k]) < 1e-6]
            flats = [n for n in flats if any(abs(float(n @ a)) > 0.99 for a in ends)] or flats
            if flats:
                n = max(AXES.tolist() + (-AXES).tolist(),
                        key=lambda a: sum(float(np.dot(a, m)) > 0.99 for m in flats))
            else:
                n = {0: (0, 0, 1), 1: (0, 0, 1), 2: (0, -1, 0)}[k]
            return (*_square(n, AXES[k]), "turned")
    if process == "bend":
        radii = [f.axis for f in part.faces if f.cylinder and f.turn < 2 * math.pi - 0.1
                 and _k(f.axis) is not None and (size[_k(f.axis)] > 0)]
        if radii:
            k = max(range(3), key=lambda i: sum(_k(a) == i for a in radii))
            right = AXES[max((i for i in range(3) if i != k), key=lambda i: size[i])]
            return (*_square(AXES[k] * (-1 if k == 1 else 1), right), "bent")
    model = Model(shape)
    area = np.zeros((3, 2))
    for f in part.faces:
        normal = _normal(f) if f.plane else None
        if normal is not None and _k(normal) is not None:
            area[_k(normal), int(normal[_k(normal)] > 0)] += f.area_perimeter[0]
    count = [sum(h["k"] == k for h in model.holes) for k in range(3)]
    big = area.max() or 1
    k = max(range(3), key=lambda i: (round(area[i].max() / big + min(count[i], 6) / 4, 3), i))
    # the side that shows more: steps and floors inside the outline, and holes that start there
    seen = [0, 0]
    for f in part.faces:
        normal = _normal(f) if f.plane else None
        if normal is not None and _k(normal) == k:
            side = int(normal[k] > 0)
            level = f.samples[0][0][k]
            if (high[k] - 0.01 > level) if side else (level > low[k] + 0.01):
                seen[side] += 1
    for hole in model.holes:
        if hole["k"] == k and (not hole["through"] or hole["near"]):
            seen[int(hole["side"] > 0)] += 1
    n = AXES[k] * (1 if seen[1] >= seen[0] else -1)
    x, y, z = _square(n)
    if abs(y) @ size > 1.2 * (abs(x) @ size):
        x, y = y, -x
    return x, y, z, "block"


# What to dimension

def _screen(view, p):
    (i, si), (j, sj) = SCREEN[view]
    return np.array([si * p[i], sj * p[j]])


class Plan:
    """Everything to say about one view, in model mm on the view's plane."""

    def __init__(self):
        self.x, self.y = {}, {}  # value on the screen axis -> where its extension line starts on the other axis
        self.callouts = []  # (point on the screen, [lines of text], dim record)
        self.marks = []  # (center, radius) of holes seen face on
        self.circles, self.axes = [], []  # bolt circles and center lines
        self.tags = []  # (center, radius, tag)
        self.overall = set()

    def level(self, axis, value, start):
        found = self.x if axis == 0 else self.y
        value = round(float(value), 3)
        found[value] = min(float(start), found.get(value, 1e9))


def _extra(part_drawing, hole_d, kind=None, long=None):
    """(the number with its fit, the thread texts of the designer) for a diameter. With a `kind`, "through", "blind", or
    "shaft", it is noted for cad_gaps with the entries that stand on it; `long` is how long the bore is, or None."""
    size, threads, stands = fmt(hole_d), [], {}
    for name, limit in (("threads", 40), ("fits", 16)):
        entries = part_drawing.get(name) or []
        shaft = None if name == "threads" or kind is None else kind == "shaft"
        if (i := entry_for(entries, hole_d, shaft)) is None:
            continue
        stands[name] = i
        part_drawing.get("_hit", set()).add((name, i))
        text = clean(thread_text(entries[i]) if name == "threads" else entries[i].get("text"), limit)
        if name == "threads":
            threads = [text]
        else:  # a class counts from the designer's diameter, not from the measured one
            size = f"{number(entries[i], hole_d) or size} {text}"
    if kind and "_met" in part_drawing:
        long = None if long is None else round(float(long), 3)
        part_drawing["_met"][kind, round(float(hole_d), 4), long, stands.get("threads"), stands.get("fits")] = None
    return size, threads


def _through(text, long):
    """A thread at least as deep as its hole is long goes through."""
    known, found = read(text), CALLOUT.match(text)
    if not known or not known[3] or known[3] < long - 0.05:
        return text
    end = CLASS.match(text, found.end()).end()
    depth = CERTAIN.match(text[end:])
    return f"{text[:end]} THRU{text[end + depth.end():]}" if depth else text


def _hole_lines(hole, count, drawing, tube=False):
    bored = None  # how long the bore is without its counterbores, when it is one hole through one wall
    if not hole.get("only") and hole["walls"] == 1:
        sides = (hole["near"], hole["far"]) if hole["through"] else (hole["near"],)
        steps = sum(max((f[2] for f in side if f[0] == "cb"), default=0) for side in sides)
        bored = (hole["ends"][1] - hole["ends"][0] if hole["through"] else hole["depth"]) - steps
    size, threads = _extra(drawing, hole["d"], "through" if hole["through"] else "blind", bored)
    if hole["through"] and bored:
        threads = [_through(t, bored) for t in threads]
    first = f"{{d}}{size}"
    if hole["through"]:
        if hole.get("only"):
            first += f" THRU {hole['only']}"
        elif hole["walls"] > 1:
            first += " THRU BOTH WALLS" if tube and hole["walls"] == 2 else f" THRU {hole['walls']} WALLS"
        else:
            first += " THRU"
    else:
        first += f" {{dp}}{fmt(hole['depth'])}" + (" FAR SIDE" if hole["side"] < 0 else "")
    lines = [(f"{count}× " if count > 1 else "") + first]
    for features, behind in ((hole["near"], hole["side"] < 0), (hole["far"], hole["side"] > 0)):
        far = " FAR SIDE" if behind and hole["through"] else ""
        for feature in features:
            kind, d = feature[0], fmt(feature[1])
            if kind == "cb":
                size, tapped = _extra(drawing, feature[1], "blind", feature[2])
                lines.append(f"{{cb}} {{d}}{size} {{dp}}{fmt(feature[2])}{far}")
                lines += tapped
            elif kind == "gr":
                lines.append(f"GROOVE {{d}}{_extra(drawing, feature[1])[0]} × {fmt(feature[2])} WIDE AT {{dp}}{fmt(feature[3])}{far}")
            else:
                at = f" AT {{dp}}{fmt(feature[3])}" if len(feature) > 3 else ""
                lines.append(f"{{cs}} {{d}}{d} × {fmt(feature[2])}°{at}{far}")
    return lines + threads


def _signature(hole):
    feature = lambda found: tuple((f[0], *(round(v, 2) for v in f[1:])) for f in found)
    return (hole["k"], hole["side"] if not hole["through"] or hole["near"] or hole["far"] else 0, round(hole["d"], 2),
            hole["through"], hole["depth"] and round(hole["depth"], 2), feature(hole["near"]), feature(hole["far"]),
            hole["walls"], hole.get("only") or "")


def _through_walls(holes):
    """Through holes on one line with the same size become one, as in both walls of a tube."""
    out, seen = [], {}
    for hole in holes:
        hole = dict(hole)  # the model's own records stay as found: every rung counts again
        key = (hole["k"], tuple(np.round(np.delete(hole["at"], hole["k"]), 3)), round(hole["d"], 3))
        if hole["through"] and not hole["near"] and not hole["far"] and key in seen:
            seen[key]["walls"] += 1
            continue
        seen[key] = hole
        out.append(hole)
    return out


def _nearest(p, a, c):
    """The point of a straight piece nearest to p."""
    way = c - a
    return a + way * np.clip(float((p - a) @ way) / (float(way @ way) or 1), 0, 1)


def _circle_of(points):
    """(center, radius, first angle) when the points are evenly spaced on a circle, else None."""
    if len(points) < 3:
        return None
    points = np.array(points)
    center = points.mean(0)
    away = points - center
    radius = np.linalg.norm(away, axis=1)
    if radius.min() < 1 or np.ptp(radius) > 0.01:
        return None
    angles = np.sort(np.degrees(np.arctan2(away[:, 1], away[:, 0])) % 360)
    steps = np.diff(np.append(angles, angles[0] + 360))
    if np.abs(steps - 360 / len(points)).max() > 0.05:
        return None
    first = float(min(angles % (360 / len(points))))
    if len(points) == 4 and abs(first - 45) < 0.05:  # a square of holes reads better by its sides
        return None
    return center, float(radius.mean()), first


def _hexes(part):
    """Hexagonal bores and bars along an axis: (axis, center, across flats, is a bore, one face's direction, faces)."""
    groups = {}
    for f in part.faces:
        n = _normal(f) if f.plane else None
        if n is not None:
            for k in range(3):
                if abs(n[k]) < 1e-6:
                    groups.setdefault((k, round(float(f.box[0][k]), 2), round(float(f.box[1][k]), 2)), []).append(f)
    out = []
    for (k, _, _), faces in groups.items():
        sides = {}
        for f in faces:
            n, p = np.delete(_normal(f), k), np.delete(f.samples[0][0], k)
            sides[(*np.round(n, 3) + 0.0, round(float(n @ p), 2) + 0.0)] = n, float(n @ p)
        if len(sides) != 6:
            continue
        # n . center - offset is the same for all six: + half the flats in a bore, - outside a bar
        matrix = np.array([[*n, -1] for n, _ in sides.values()])
        offsets = np.array([o for _, o in sides.values()])
        found = np.linalg.lstsq(matrix, offsets, rcond=None)[0]
        turns = np.sort([math.atan2(n[1], n[0]) for n, _ in sides.values()])
        if np.abs(matrix @ found - offsets).max() > 0.02 or np.abs(np.diff(turns) - math.pi / 3).max() > 0.01:
            continue
        center, half = np.insert(found[:2], k, faces[0].box[1][k]), float(found[2])
        out.append((k, center, 2 * abs(half), half > 0, np.insert(next(iter(sides.values()))[0], k, 0), faces))
    return out


class Dimensions:
    """The plans of the views of one model."""

    def __init__(self, model, kind, drawing, rung=1, datum=None):
        """rung 1 dimensions everything, 2 puts the holes in a table, 3 leaves the profile to the CAD model,
        4 says overall sizes and hole sizes only."""
        self.model, self.kind, self.drawing, self.rung = model, kind, drawing, rung
        self.plans = {name: Plan() for name in ("main", "right", "top")}
        self.datum = model.low.copy() if datum is None else datum
        if kind == "turned" and datum is None:
            self.datum[1] = (model.low[1] + model.high[1]) / 2
        # an outline that is one full circle: its diameter says the size, and positions are from its center
        disc = next((f for f in model.part.faces if kind == "block" and rung < 4 and f.cylinder and not f.concave
                     and f.turn > 2 * math.pi - 0.05 and _k(f.axis) == 2
                     and np.abs(model.size[:2] - 2 * f.radius).max() < 1e-3), None)
        self.round = disc is not None
        if self.round and datum is None:
            self.datum[:2] = disc.origin[:2]
        self.notes, self.rows = [], []  # rows of the hole table: (tag, x, y)
        self.groups = []  # (letter, lines) of the hole table
        self.section = None  # position along X of the cutting plane
        self.holes = _through_walls(model.holes)
        tube = _tube(model.shape.solids()[0]) if kind == "tube" else None
        if tube and len(tube["section"]) == 2:  # the bore of a round tube is its wall, not a hole
            bore = tube["section"][0] - 2 * tube["wall"]
            self.holes = [h for h in self.holes if h["k"] != 0 or abs(h["d"] - bore) > 0.05]
        for hole in self.holes:
            hole["only"] = self._one_wall(hole)
        self.slot_faces, self.keyway = set(), None
        self.used = set()  # faces that a dimension or a note speaks for
        self.records = []
        self._flats()
        self._slots()
        if kind == "turned":
            self._clocked_keyways()
        self._keyways()
        self._holes()
        if rung < 3:
            self._walls()
        self._curves()
        if kind == "block":
            self._bosses()
        self._floors()
        self.chamfered = self._edge_chamfers()
        self.used |= self.chamfered
        if rung < 3:
            self._slopes()
        else:
            self.notes.append("PROFILE NOT DIMENSIONED: SEE CAD MODEL")
        free = [f for f in model.part.faces if f.n not in model.in_holes | self.chamfered and f.kind.name not in
                ("GeomAbs_Plane", "GeomAbs_Cylinder", "GeomAbs_Torus")] if kind == "block" else []
        if free:
            self.notes.append("CONICAL AND FREE-FORM SURFACES ARE NOT DIMENSIONED: SEE CAD MODEL")
        angled = [f for f in model.part.faces if f.axis is not None and _k(f.axis) is None and f.cylinder
                  and f.concave and f.turn > math.pi + 0.1]
        if angled:
            self.notes.append("HOLES AT AN ANGLE ARE NOT DIMENSIONED: SEE CAD MODEL")
        self.used |= {f.n for f in free + angled}
        if kind == "turned":
            self._turned()
        if kind == "tube":
            self._tube_section()
        self._overall()
        if rung < 3:
            self._section()
        self._say_left()
        if rung == 4:
            for plan in self.plans.values():
                plan.x, plan.y, plan.callouts = {}, {}, []
            self.records = []

    def value(self, view, axis, coordinate):
        """A screen coordinate from the datum, negative on the other side of it."""
        i, sign = SCREEN[view][axis]
        return round(float(coordinate - sign * self.datum[i]), 3) + 0.0

    def _one_wall(self, hole):
        """Which wall a through hole is in when another lies behind or before it, else None."""
        if not hole["through"] or hole["walls"] > 1:
            return None
        k, line = hole["k"], np.delete(hole["at"], hole["k"])
        found = []
        for end, sign in enumerate((-1, 1)):
            p = np.array(hole["at"], float)
            p[k] = hole["ends"][end] + sign * 0.02
            other = any(o["k"] == k and np.allclose(np.delete(o["at"], k), line, atol=1e-3)
                        and sign * (o["ends"][end] - hole["ends"][end]) > 0.01 for o in self.holes)
            found.append(other or self.model.part.ray(p, sign * AXES[k]) is not None)
        below, above = found  # every view looks from the high end
        if below and above:
            return "ONE WALL ONLY"
        return "NEAR WALL ONLY" if below else "FAR WALL ONLY" if above else None

    def _say_left(self):
        """A sheet never leaves a face out without saying so."""
        low, high = self.model.low, self.model.high
        spoken = self.model.in_holes | self.slot_faces | self.used
        left = 0
        for f in self.model.part.faces:
            if f.n in spoken or self.kind == "bent":  # a bent part is made from its flat pattern
                continue
            n = _normal(f) if f.plane else None
            k = None if n is None else _k(n)
            if k is not None:
                at = f.samples[0][0][k]
                if at < low[k] + 0.01 or at > high[k] - 0.01 or self._hole_floor(f) or any(
                        SCREEN[view][axis][0] == k and any(abs(v - SCREEN[view][axis][1] * at) < 0.01
                                                           for v in (plan.x, plan.y)[axis])
                        for view, plan in self.plans.items() for axis in (0, 1)):
                    continue
            left += 1
        if left and not any(note.startswith("PROFILE NOT") for note in self.notes):
            self.notes.append(f"{left} FACE{'S' if left > 1 else ''} NOT DIMENSIONED: SEE CAD MODEL")

    def _level_near(self, view, axis, value, start):
        """An arc's center or end a hair from a position already given is not given again."""
        found = self.plans[view].x if axis == 0 else self.plans[view].y
        if not any(abs(v - value) < 0.25 for v in found):
            self.plans[view].level(axis, value, start)

    def _flats(self):
        """Hexagons are called out by their size across the flats, not corner by corner."""
        for k, center, across, bore, way, faces in _hexes(self.model.part):
            self.slot_faces |= {f.n for f in faces}
            view = FACE_ON[k]
            plan, at = self.plans[view], _screen(view, center)
            if self.kind != "turned" and self.rung < 3:
                plan.level(0, at[0], at[1])
                plan.level(1, at[1], at[0])
            plan.marks.append((at, across / 2))
            word = "HEX BORE" if bore else "HEX"
            plan.callouts.append((at + _screen(view, way) * across / 2 * (-1 if bore else 1),
                                  [f"{word} {fmt(across)} ACROSS FLATS"],
                                  {"kind": "flats", "value": round(across, 3), "count": 1}))

    def _slots(self):
        faces = self.model.part.faces
        halves = [f for f in faces if f.cylinder and f.concave and _k(f.axis) is not None
                  and abs(f.turn - math.pi) < 0.01 and f.n not in self.model.in_holes]
        flats = [f for f in faces if f.plane and f.samples]
        tube = _tube(self.model.shape.solids()[0]) if self.kind == "tube" else None
        middle = (self.model.low + self.model.high) / 2
        groups, walled, slots = {}, {}, []
        for i, a in enumerate(halves):
            k = _k(a.axis)
            for c in halves[i + 1:]:
                if _k(c.axis) != k or abs(a.radius - c.radius) > 1e-3 or c.n in self.slot_faces \
                        or a.n in self.slot_faces or abs(a.box[1][k] - c.box[1][k]) > 1e-3:
                    continue
                way = c.origin - a.origin
                way[k] = 0
                length = np.linalg.norm(way)
                if length < 1e-3:
                    continue
                way /= length
                side = np.cross(AXES[k], way)
                walls = [f for f in flats if abs(abs(float(_normal(f) @ side)) - 1) < 1e-6
                         and abs(abs(float((f.samples[0][0] - a.origin) @ side)) - a.radius) < 1e-3
                         and -1e-3 < float((f.samples[0][0] - a.origin) @ way) < length + 1e-3
                         and f.box[0][k] < a.box[1][k] - 1e-3 and f.box[1][k] > a.box[0][k] + 1e-3]
                if len(walls) != 2:
                    continue
                self.slot_faces |= {a.n, c.n} | {f.n for f in walls}
                lo, hi = a.box[0][k], a.box[1][k]
                mid = (a.origin + c.origin) / 2
                open_ = []
                for end, sign in ((lo, -1), (hi, 1)):
                    p = mid.copy()
                    p[k] = end + sign * 0.02
                    # beside the middle: the floor of a stepped slot is only there
                    open_.append(not any(self.model.part.inside(p + side * s * a.radius * 0.98) for s in (1, -1)))
                view = FACE_ON[k]
                ends = sorted((_screen(view, a.origin), _screen(view, c.origin)), key=tuple)
                lean = math.degrees(math.atan2(*(ends[1] - ends[0])[::-1])) % 180
                lean = round(lean, 2) if min(lean % 90, 90 - lean % 90) > 0.2 else 0
                slot = {"k": k, "width": round(2 * a.radius, 3), "length": round(length + 2 * a.radius, 3),
                        "lo": lo, "hi": hi, "open": open_, "mid": mid, "lean": lean, "pair": (a, c), "cb": None,
                        "depth": None if all(open_) else round(hi - lo, 3), "far": not open_[1], "word": ""}
                if tube and abs(hi - lo - tube["wall"]) < 0.01:
                    where = tuple(np.round(np.ravel(ends), 2))
                    walled.setdefault((k, slot["width"], slot["length"], lean, where), []).append(slot)
                    continue
                if slot["depth"] is not None:  # its floor has the slot's depth, not one of its own
                    floors = [f for f in flats if _k(_normal(f)) == k
                              and min(abs(f.samples[0][0][k] - lo), abs(f.samples[0][0][k] - hi)) < 1e-3]
                    self.slot_faces |= {g.n for e in self.model.part.edges_among([a, *floors]) if e.concave or e.smooth
                                        for g in (e.a, e.b) if g is not a}
                slots.append(slot)
        for slot in slots[:]:  # the wide part of a stepped slot is its counterbore
            k = slot["k"]
            for wide in slots:
                if wide["k"] != k or wide["width"] <= slot["width"] or wide["depth"] is None or wide not in slots \
                        or not np.allclose(np.delete(wide["mid"], k), np.delete(slot["mid"], k), atol=1e-3):
                    continue
                if wide["open"][1] and abs(wide["lo"] - slot["hi"]) < 0.01:
                    far = False
                elif wide["open"][0] and abs(wide["hi"] - slot["lo"]) < 0.01:
                    far = True
                else:
                    continue
                slot["cb"], slot["far"] = (wide["width"], wide["length"], wide["depth"], far), far
                if slot["depth"] is not None:
                    slot["depth"] = round(slot["depth"] + wide["depth"], 3)
                slots = [s for s in slots if s is not wide]
                break
        for slot in slots:
            if slot["depth"] is None and slot["cb"] is None:
                record = {"through": True, "walls": 1, "k": slot["k"], "at": slot["mid"], "ends": (slot["lo"], slot["hi"])}
                wall = self._one_wall(record)
                slot["word"] = f" {wall}" if wall else ""
        for (*_, where), found in walled.items():
            slot = found[0]
            near = slot["hi"] > middle[slot["k"]]
            word = " BOTH WALLS" if len(found) > 1 else " NEAR WALL ONLY" if near else " FAR WALL ONLY"
            slots.append({**slot, "depth": None, "word": word})
        for slot in slots:
            key = (slot["k"], slot["width"], slot["length"], slot["depth"], slot["lean"], slot["word"],
                   slot["cb"], slot["depth"] is not None and slot["far"])
            groups.setdefault(key, []).append(slot["pair"])
        for (k, width, length, depth, lean, wall, cb, far), found in sorted(groups.items(), key=lambda g: str(g[0])):
            view = FACE_ON[k]
            plan = self.plans[view]
            ends = [sorted((_screen(view, a.origin), _screen(view, c.origin)), key=tuple) for a, c in found]
            ends.sort(key=lambda e: tuple(e[0]))
            for first, second in ends:
                for p in (first, second):
                    plan.marks.append((p, width / 2))
                plan.axes.append((first, second))
                for axis in (0,) if self.kind == "turned" else (0, 1):  # the length places the other end
                    plan.level(axis, first[axis], first[1 - axis])
            word = "KEYWAY" if self.kind == "turned" else "SLOT"
            text = (f"{len(found)}× " if len(found) > 1 else "") + f"{word} {fmt(width)} × {fmt(length)}" \
                + (f" THRU{wall}" if depth is None else "")
            point = ends[0][1] + np.array([0, width / 2])
            side = " FAR SIDE" if far else ""
            lines = [text] if depth is None else [text, f"{{dp}}{fmt(depth)}{side}"]
            if self.kind == "turned":
                lines = [text + side]
            if lean:
                lines.append(f"AT {fmt(lean)}°")
            if self.kind == "turned":
                floors = sorted({round(min(abs(a.box[0][k] - middle[k]), abs(a.box[1][k] - middle[k])), 3)
                                 for a, c in found})
                if self.keyway is None and k == 2:
                    a, c = found[0]
                    self.keyway = (a.origin[0] + c.origin[0]) / 2, a.box[0][2]
                    self.keyway_up = 1 if a.origin[2] > middle[2] else -1  # which side of the shaft it is on
                    floors = floors if len(floors) > 1 else []  # the section gives it
                radius = self._radius_at((found[0][0].origin[0] + found[0][1].origin[0]) / 2)
                lines += [f"{{dp}}{fmt(radius - v)}" if radius else f"FLOOR {fmt(v)} FROM AXIS" for v in floors]
            if cb:
                lines.append(f"{{cb}} SLOT {fmt(cb[0])} × {fmt(cb[1])} {{dp}}{fmt(cb[2])}" + (" FAR SIDE" if cb[3] else ""))
            plan.callouts.append((point, lines, {"kind": "slot", "value": width, "length": length,
                                                 "count": len(found), "depth": depth, "far": bool(far)}))

    def _radius_at(self, x):
        """The radius of a shaft at a place along it."""
        return max((f.radius for f in self.model.part.faces if f.cylinder and not f.concave and _k(f.axis) == 0
                    and f.box[0][0] - 1e-3 <= x <= f.box[1][0] + 1e-3), default=None)

    def _clocked_keyways(self):
        """Keyways turned about the axis of their shaft so that no view is square to them: width, length, depth and
        how far they are turned."""
        faces, middle = self.model.part.faces, (self.model.low + self.model.high) / 2

        def out(p):  # square to the shaft's axis
            return np.array([0, p[1] - middle[1], p[2] - middle[2]])

        halves = [f for f in faces if f.cylinder and f.concave and _k(f.axis) is None and abs(f.axis[0]) < 1e-6
                  and abs(f.turn - math.pi) < 0.01]
        found = []
        for i, a in enumerate(halves):
            n = a.axis * (1 if float(out(a.points.mean(0)) @ a.axis) > 0 else -1)
            side = np.cross(AXES[0], n)
            for c in halves[i + 1:]:
                run = c.origin[0] - a.origin[0]
                if abs(a.radius - c.radius) > 1e-3 or abs(float(a.axis @ c.axis)) < 1 - 1e-6 or abs(run) < 1e-3 \
                        or abs(float((c.origin - a.origin) @ side)) > 1e-3 or {a.n, c.n} & self.slot_faces:
                    continue
                floor = min(float(((f.points - middle) @ n).min()) for f in (a, c))
                x0, x1 = sorted((a.origin[0], c.origin[0]))
                radius = self._radius_at((x0 + x1) / 2)
                walls = [f for f in faces if f.plane and f.samples and abs(float(_normal(f) @ side)) > 1 - 1e-6
                         and abs(abs(float((f.samples[0][0] - a.origin) @ side)) - a.radius) < 1e-3
                         and x0 - 1e-3 < f.samples[0][0][0] < x1 + 1e-3]
                if len(walls) != 2 or not radius:
                    continue
                floors = [f for f in faces if f.plane and f.samples and float(_normal(f) @ n) > 1 - 1e-6
                          and abs(float((f.samples[0][0] - middle) @ n) - floor) < 1e-3
                          and x0 - a.radius < f.samples[0][0][0] < x1 + a.radius]  # its round ends too
                self.slot_faces |= {f.n for f in (a, c, *walls, *floors)}
                found.append((x0, x1, round(2 * a.radius, 3), round(radius - floor, 3), radius, n))
        if not found:
            return
        found.sort(key=lambda f: f[0])
        # as seen in the section, from the right end: right is -Z and up is +Y
        angle = lambda n: math.degrees(math.atan2(n[1], -n[2]))
        first = angle(AXES[2] * self.keyway_up) if self.keyway else angle(found[0][5])
        plan = self.plans["main"]
        for x0, x1, width, depth, radius, n in found:
            turn = round((angle(n) - first + 180) % 360 - 180, 2)
            y = middle[1] + radius * n[1]
            for x in (x0, x1):
                plan.marks.append((np.array([x, y]), width / 2))
            plan.axes.append((np.array([x0, y]), np.array([x1, y])))
            plan.level(0, x0, y)
            lines = [f"KEYWAY {fmt(width)} × {fmt(x1 - x0 + width)}", f"{{dp}}{fmt(depth)}"]
            if abs(turn) > 0.005:
                lines.append(f"TURNED {fmt(abs(turn))}° {'CCW' if turn > 0 else 'CW'}")
                note = ("TURNED: FROM THE KEYWAY IN SECTION A-A, AS SEEN THERE" if self.keyway
                        else "TURNED: FROM THE FIRST KEYWAY, SEEN FROM THE RIGHT END")
                if note not in self.notes:
                    self.notes.append(note)
            plan.callouts.append((np.array([x1, y + width / 2]), lines,
                                  {"kind": "slot", "value": width, "length": round(x1 - x0 + width, 3), "count": 1,
                                   "depth": depth, "far": False, "turned": turn}))

    def _keyways(self):
        """Keyways in bores: width, floor to the far side of the bore, and length, else a note that they are left."""
        part = self.model.part
        bores = {}
        for f in part.faces:
            if f.cylinder and f.concave and f.turn > math.pi + 0.1 and _k(f.axis) is not None:
                k = _k(f.axis)
                bores.setdefault((k, tuple(np.round(np.delete(f.origin, k), 3)), round(f.radius, 3)), []).append(f)
        for (k, _, r), found in bores.items():
            axis = found[0].origin
            lo, hi = min(f.points[:, k].min() for f in found), max(f.points[:, k].max() for f in found)
            side = [f for f in self._flat_faces() if abs(_normal(f)[k]) < 1e-6]

            def out(f):  # from the axis to the plane of a face that looks at it
                away = axis - f.samples[0][0]
                away[k] = 0
                return float(_normal(f) @ away)

            floors = {}
            for floor in side:
                if r + 0.02 < out(floor) < 1.6 * r:
                    floors.setdefault(tuple(np.round([*_normal(floor), out(floor)], 3)), []).append(floor)
            for faces in floors.values():
                n, depth = _normal(faces[0]), out(faces[0])
                across = np.cross(AXES[k], n)
                start, end = min(f.points[:, k].min() for f in faces), max(f.points[:, k].max() for f in faces)
                if min(end, hi) - max(start, lo) < 0.05:
                    continue  # a pocket that the bore opens into

                def cuts(w):  # from the bore out to the floor
                    away, mouth = (axis - w.points) @ n, math.sqrt(r * r - out(w) ** 2)
                    return away.min() < mouth + 0.05 < away.max() < depth + 0.01

                walls = [w for w in side if abs(abs(float(_normal(w) @ across)) - 1) < 1e-6
                         and 0.05 < out(w) < 0.6 * r and cuts(w)]  # DIN 6885 has up to 0.4: wider is a pocket
                pair = next(((a, c) for a in walls for c in walls
                             if float(_normal(a) @ _normal(c)) < -0.999 and abs(out(a) - out(c)) < 0.01), None)
                if not pair:
                    continue
                width = out(pair[0]) + out(pair[1])
                used = {f.n for f in (*faces, *pair)}
                for f in self._flat_faces():  # the closed end of a blind one: its length says where it is
                    if abs(_normal(f)[k]) > 0.999 and min(abs(f.points[0][k] - start), abs(f.points[0][k] - end)) < 1e-3 \
                            and float(((axis - f.points) @ n).max()) < depth + 0.01 \
                            and np.abs((f.points - axis) @ across).max() < width / 2 + 0.01:
                        used.add(f.n)
                self.slot_faces |= used
                # a face across the bore at its end is the floor of a blind one, or a step
                closed = any(abs(_normal(f)[k]) > 0.999 and min(abs(f.points[0][k] - lo), abs(f.points[0][k] - hi)) < 1e-3
                             and any(np.linalg.norm(np.delete(p - axis, k)) < r - 0.02 for p, _ in f.samples)
                             for f in self._flat_faces())
                through = start <= lo + 0.01 and end >= hi - 0.01 and not closed
                said = f"KEYWAY {fmt(width)} WIDE, {fmt(depth + r)} OVER BORE"
                lines = [said + " THRU"] if through else \
                    [said, f"{fmt(end - start)} LONG" + (" FAR SIDE" if end < hi - 0.01 else "")]
                if self.rung == 4:
                    self.notes.append(", ".join(lines))
                    continue
                view = FACE_ON[k]
                self.plans[view].callouts.append(
                    (_screen(view, faces[0].samples[len(faces[0].samples) // 2][0]), lines,
                     {"kind": "keyway", "value": round(width, 3), "over": round(depth + r, 3), "count": 1}))
            # a bore that is cut open along its length by something that was not read
            open_ = {f.n for f in found if f.turn < 2 * math.pi - 0.05}
            for e in part.edges:
                for a, o in ((e.a, e.b), (e.b, e.a)):
                    if a.n not in open_ or o.n in self.slot_faces or abs(e.tangent[k]) < 0.99 \
                            or o.cylinder and np.allclose(np.delete(o.origin, k), np.delete(axis, k), atol=1e-3):
                        continue
                    if o.plane and o.samples:  # a flat across the bore, as of a D bore, is no notch
                        away = o.points.mean(0) - axis
                        away[k] = 0
                        if np.linalg.norm(np.cross(away, _normal(o))) < 0.1 * r:
                            continue
                    note = "KEYWAY OR NOTCH IN A BORE IS NOT DIMENSIONED: SEE CAD MODEL"
                    if note not in self.notes:
                        self.notes.append(note)

    def _holes(self):
        groups = {}
        for hole in self.holes:
            groups.setdefault(_signature(hole), []).append(hole)
        both = set()  # the same blind hole from both ends, said once
        spots = lambda found: sorted(tuple(np.round(np.delete(h["at"], h["k"]), 3)) for h in found)
        for key in list(groups):
            twin = (key[0], -1, *key[2:])
            if key[1] == 1 and not key[3] and twin in groups and spots(groups[key]) == spots(groups[twin]):
                del groups[twin]
                both.add(key)
        letter = 0

        def say(key, found):
            lines = _hole_lines(found[0], len(found), self.drawing, self.kind == "tube")
            if key in both:
                lines[0] += " BOTH ENDS" if self.kind == "turned" else " BOTH SIDES"
            return lines
        listed = len(self.holes) <= 80 and len(groups) <= 26 and self.rung < 4
        if self.rung > 1 and not listed and groups:
            self.notes.append("HOLE POSITIONS: SEE CAD MODEL")
        for key, found in sorted(groups.items(), key=lambda g: (g[0][0] != 2, -g[0][2], str(g[0]))):
            k = found[0]["k"]
            view = FACE_ON[k]
            plan = self.plans[view]
            centers = sorted((_screen(view, h["at"]) for h in found), key=lambda p: (p[0], -p[1]))
            radius = found[0]["outer"] / 2
            plan.marks += [(c, radius) for c in centers]
            record = {"kind": "hole", "value": round(found[0]["d"], 3), "count": len(found) * (1 + (key in both)),
                      "view": view}
            if self.rung == 4 or (self.rung > 1 and not listed and view == "main"):
                self.groups.append((chr(ord("A") + letter % 26), say(key, found), record))
                letter += 1
                continue
            if self.rung > 1 and view == "main":
                name = chr(ord("A") + letter % 26)
                letter += 1
                for n, c in enumerate(centers, 1):
                    plan.tags.append((c, radius, f"{name}{n}"))
                    self.rows.append((f"{name}{n}", self.value(view, 0, c[0]), self.value(view, 1, c[1])))
                self.groups.append((name, say(key, found), record))
                continue
            circle = _circle_of(centers)
            lines = say(key, found)
            if circle:
                center, r, first = circle
                lines.append(f"EQ SP ON {{d}}{fmt(2 * r)} B.C." + (f", FIRST AT {fmt(first)}°" if first > 0.05 else ""))
                record["bolt_circle"] = round(2 * r, 3)
                plan.circles.append((center, r))
                located = [center]
            else:
                located = centers
            for c in located:
                if self.kind == "turned" and view != "right":
                    plan.level(0, c[0], c[1])
                    if abs(c[1] - _screen(view, (self.model.low + self.model.high) / 2)[1]) > 0.01:
                        plan.level(1, c[1], c[0])
                elif not (self.kind == "turned" and np.linalg.norm(c - _screen(view, (self.model.low
                                                                                    + self.model.high) / 2)) < 0.01):
                    plan.level(0, c[0], c[1])
                    plan.level(1, c[1], c[0])
            plan.callouts.append((self._anchor_on(plan, centers, radius, view), lines, record))

    def _anchor_on(self, plan, centers, radius, view):
        """The point on one of the holes whose way to the texts at the right passes the fewest other features."""
        edge = _screen(view, self.model.high)[0] if view != "right" else -self.model.low[2]

        def passed(point):
            end = np.array([edge, point[1]])
            return sum(np.linalg.norm(c - _nearest(c, point, end)) < r for c, r in plan.marks
                       if np.linalg.norm(c - point) > r + 1e-3)

        found = [c + radius * np.array([math.cos(math.radians(a)), math.sin(math.radians(a))])
                 for c in centers for a in (35, -35, 60)]
        return min(found, key=lambda p: (passed(p), -round(p[0], 3), -p[1]))

    def _flat_faces(self):
        return [f for f in self.model.part.faces if f.plane and f.samples and f.n not in self.slot_faces]

    def _walls(self):
        """Positions of the faces that stand square to the main view."""
        if self.kind == "tube":
            return
        low, high = self.model.low, self.model.high
        flats = self._flat_faces()
        t = self.thickness() if self.kind == "bent" else 0
        for f in flats:
            k = _k(_normal(f))
            if k not in (0, 1) or (self.kind == "turned" and k != 0) or self._hole_floor(f):
                continue
            at = f.samples[0][0][k]
            if t:  # one face of each sheet wall: the one farther from the middle
                middle = (low[k] + high[k]) / 2
                pairs = [g.samples[0][0][k] for g in flats if _k(_normal(g)) == k
                         and abs(abs(g.samples[0][0][k] - at) - t) < 1e-3]
                if any(abs(p - middle) > abs(at - middle) + 1e-6 for p in pairs):
                    continue
            self.plans["main"].level(k, at, f.box[0][1 - k])
            self.used.add(f.n)

    def thickness(self):
        found = [f.radius for f in self.model.part.faces if f.cylinder and f.turn < 2 * math.pi - 0.1]
        flats = [(_normal(f), f.samples[0][0], f.area_perimeter[0]) for f in self._flat_faces()]
        n, p, _ = max(flats, key=lambda f: f[2], default=(None, None, 0))
        behind = [d for m, q, _ in flats if n is not None and float(n @ m) < -0.999
                  and (d := float((p - q) @ n)) > 1e-3]
        return round(min(behind), 3) if behind and found else 0

    def _curves(self):
        """Radii of corners and fillets: a note when one size does them all, else a callout each."""
        part = self.model.part
        inside, outside, fillets, side_on = {}, {}, set(), {}
        tangent, touching, unplaced = {}, {}, set()
        for e in part.edges:
            for a, c in ((e.a, e.b), (e.b, e.a)):
                touching.setdefault(a.n, []).append((e, c))
            if e.smooth:
                for a in (e.a, e.b):
                    if a.cylinder:
                        tangent[a.n] = tangent.get(a.n, 0) + 1

        def seen_end_on(f, k):
            """Tangent on both sides it is a fillet; otherwise a round cut or nose with its radius and center."""
            if tangent.get(f.n, 0) >= 2:
                fillets.add(round(f.radius, 2))
                (self.used.add if self._arc(f, k, touching) else unplaced.add)(f.n)
            else:
                side_on.setdefault((FACE_ON[k], round(f.radius, 2)), []).append(f)

        for f in part.faces:
            if f.n in self.model.in_holes or f.n in self.slot_faces:
                continue
            if f.kind.name == "GeomAbs_Torus":
                fillets.add(round(f.surface.Torus().MinorRadius(), 2))
                if self._ring(f, touching):
                    self.used.add(f.n)
            if not f.cylinder or f.turn > 2 * math.pi - 0.05:
                continue
            k = _k(f.axis)
            if k is None:
                continue
            if self.rung >= 3 and self.kind == "block":
                if f.concave and k == 2 and f.radius < 0.15 * min(self.model.size[:2]):  # not the outline's sweeps
                    inside.setdefault(round(f.radius, 2), []).append(f)
                continue
            if self.kind in ("turned", "tube", "bent"):
                if self.kind == "turned" and k != 0:
                    seen_end_on(f, k)
                continue
            if k != 2:
                seen_end_on(f, k)
                continue
            (inside if f.concave else outside).setdefault(round(f.radius, 2), []).append(f)
            if not self._arc(f, 2, touching):
                unplaced.add(f.n)
        for (view, r), faces in sorted(side_on.items()):
            self.used |= {f.n for f in faces}
            f = faces[0]
            if ((f.origin >= self.model.low - 1e-3) & (f.origin <= self.model.high + 1e-3)).all():
                c = _screen(view, f.origin)
                for axis in (0, 1):
                    self._level_near(view, axis, c[axis], c[1 - axis])
            self.plans[view].callouts.append(
                (_screen(view, f.samples[len(f.samples) // 2][0]),
                 [(f"{len(faces)}× " if len(faces) > 1 else "") + f"R{fmt(r)}"],
                 {"kind": "radius", "value": r, "count": len(faces)}))
        if len(inside) == 1 or (self.rung >= 3 and inside):
            self.notes.append("INSIDE CORNERS " + ", ".join(f"R{fmt(r)}" for r in sorted(inside)[:5]))
            self.records = [{"kind": "radius", "value": r, "count": len(inside[r])} for r in sorted(inside)[:5]]
            self.used |= {f.n for r in sorted(inside)[:5] for f in inside[r]}
            inside = {}
        for groups in (outside, inside):
            for r, faces in sorted(groups.items()):
                self.used |= {f.n for f in faces}
                f = max(faces, key=lambda f: (round(_screen("main", f.origin)[0], 3), _screen("main", f.origin)[1]))
                point = _screen("main", f.samples[len(f.samples) // 2][0])
                self.plans["main"].callouts.append(
                    (point, [(f"{len(faces)}× " if len(faces) > 1 else "") + f"R{fmt(r)}"],
                     {"kind": "radius", "value": r, "count": len(faces)}))
        for r in sorted(fillets):
            self.notes.append(f"FILLETS R{fmt(r)}")
            self.records.append({"kind": "radius", "value": r, "count": 1})
        self.used -= unplaced

    def _arc(self, f, k, touching):
        """Is a part-round face placed? A corner between two walls needs only its radius; any other arc gets
        where it ends and its center."""
        near = touching.get(f.n, [])
        walls = [_normal(o) for e, o in near if e.smooth and o.plane and o.samples]
        if f.turn < math.pi - 0.05 and any(abs(float(m @ n)) < 0.999 for m in walls for n in walls):
            return True
        places = [e.mid for e, _ in near if abs(e.tangent[k]) > 0.99]
        # a center far off the part is no place to measure to: it would shrink the whole sheet
        if np.delete((f.origin >= self.model.low - 1e-3) & (f.origin <= self.model.high + 1e-3), k).all():
            places.append(f.origin)
        view = FACE_ON[k]
        for p in places:
            c = _screen(view, p)
            for axis in (0, 1):
                self._level_near(view, axis, c[axis], c[1 - axis])
        return bool(places)

    def _ring(self, f, touching):
        """The same for a torus: between a flat and another face it follows them; else its center is placed,
        when its ring lies on a diameter of the part."""
        beside = [o for e, o in touching.get(f.n, []) if e.smooth]
        if len(beside) >= 2 and any(o.plane for o in beside):
            return True
        k, major = _k(f.axis), f.surface.Torus().MajorRadius()
        if k is None or not any(g.cylinder and abs(g.radius - major) < 1e-3 for g in self.model.part.faces):
            return False
        view = "right" if k == 2 else "main"
        axis = next(i for i in (0, 1) if SCREEN[view][i][0] == k)
        c = _screen(view, f.origin)
        self._level_near(view, axis, c[axis], c[1 - axis] - major)
        return True

    def _bosses(self):
        """Round bosses and pins: their diameter and where they stand."""
        groups = {}
        for f in self.model.part.faces:
            if f.cylinder and not f.concave and f.turn > 2 * math.pi - 0.05 and f.n not in self.model.in_holes \
                    and _k(f.axis) is not None:
                groups.setdefault((_k(f.axis), round(2 * f.radius, 3)), []).append(f)
        for (k, d), faces in sorted(groups.items()):
            view = FACE_ON[k]
            plan = self.plans[view]
            self.used |= {f.n for f in faces}
            centers = sorted((_screen(view, f.origin) for f in faces), key=tuple)
            for c in centers:
                plan.marks.append((c, d / 2))
                if self.rung < 3:
                    plan.level(0, c[0], c[1])
                    plan.level(1, c[1], c[0])
            size, threads = _extra(self.drawing, d, "shaft")
            # a gear's hub in more than one face is still one hub
            count = len({tuple(np.round(c, 3)) for c in centers}) if self.kind == "gear" else len(faces)
            text = (f"{count}× " if count > 1 else "") + f"{{d}}{size}"
            point = centers[-1] + np.array([0, d / 2])
            if self.kind == "gear" and k == 2 and all(f.box[1][2] <= self.gear["band"][0] + 1e-3 for f in faces):
                # a hub behind the teeth is not drawn in the front view: point at it in the section
                plan = self.plans["right"]
                point = np.array([-(faces[0].box[0][2] + faces[0].box[1][2]) / 2, d / 2])
            if self.kind == "gear" and any(abs(round(d, 2) - round(self.gear[w], 2)) < 0.006 for w in ("outside", "root")):
                text += " HUB"  # or the same number twice would not say which is which
            plan.callouts.append((point, [text, *threads], {"kind": "diameter", "value": d, "count": len(faces)}))

    def _floors(self):
        """Depths of pockets, called out where they are seen; every other level goes to the right view."""
        if self.kind != "block":
            return
        low, high = self.model.low, self.model.high
        found, touching = {}, {}
        for e in self.model.part.edges:
            for a, c in ((e.a, e.b), (e.b, e.a)):
                touching.setdefault(a.n, []).append((e, c))
        for f in self._flat_faces():
            normal = _normal(f)
            if _k(normal) != 2 or f.n in self.model.in_holes:
                continue
            z = f.samples[0][0][2]
            front = normal[2] > 0
            if (z > high[2] - 0.01) if front else (z < low[2] + 0.01):
                continue
            if self._hole_floor(f):
                continue
            self.used.add(f.n)
            top = self._pocket_top(f, touching, 1 if front else -1)
            if top is None:
                self.plans["right"].level(0, -z, f.box[0][1])
                continue
            found.setdefault((round(float(abs(top - z)), 3), front), []).append(f)
        if self.rung >= 3:
            deep = sorted({depth for depth, _ in found})
            if not deep and _pocketed(self.model):
                self.notes.append("POCKETS THRU")
            if deep:
                self.notes.append("POCKET DEPTHS " + ", ".join(fmt(v) for v in deep[:6]))
                self.records += [{"kind": "depth", "value": v, "count": 1} for v in deep[:6]]
            return
        for (depth, front), faces in sorted(found.items()):
            f = max(faces, key=lambda f: f.area_perimeter[0])
            point = _screen("main", f.samples[len(f.samples) // 2][0])
            text = (f"{len(faces)}× " if len(faces) > 1 else "") + f"{{dp}}{fmt(depth)}" + ("" if front else " FAR SIDE")
            self.plans["main"].callouts.append((point, [text], {"kind": "depth", "value": depth, "count": len(faces)}))

    def _pocket_top(self, floor, touching, up):
        """The level a pocket starts at, or None for a floor that is open at a side or out of reach."""
        outer = submap(BRepTools.OuterWire_s(floor.shape), Kind.TopAbs_EDGE)
        rim = [(e, o) for e, o in touching.get(floor.n, []) if outer.Contains(e.shape)]
        walled = lambda e, o: e.concave or e.smooth and not o.plane and (o.concave or not o.cylinder)
        if not rim or not all(walled(e, o) for e, o in rim):
            return None
        if all(self.model.part.blocked(p + n * 1e-3, n) for p, n in floor.samples):
            return None
        z = floor.samples[0][0][2]
        seen, queue, tops = {floor.n}, [o for _, o in rim], []
        while queue:  # up the walls to the faces that look the same way
            g = queue.pop()
            if g.n in seen or g.n in self.model.in_holes:
                continue
            seen.add(g.n)
            n = _normal(g) if g.plane else None
            if n is not None and _k(n) == 2 and n[2] * up > 0:
                if (g.samples[0][0][2] - z) * up > 0.01:
                    tops.append(g.samples[0][0][2])
                continue
            queue += [o for _, o in touching.get(g.n, [])]
        return up * max(up * v for v in tops) if tops else None

    def _hole_floor(self, face):
        """Is a flat face the bottom of a hole or a counterbore?"""
        k = _k(_normal(face))
        for hole in self.holes:
            if hole["k"] == k:
                away = np.delete(face.points - hole["at"], k, axis=1)
                along = face.points[0][k]
                if np.linalg.norm(away, axis=1).max() < hole["outer"] / 2 + 0.01 \
                        and hole["ends"][0] - 0.01 <= along <= hole["ends"][1] + 0.01:
                    return True
        return False

    @cached_property
    def beside(self):
        """For each face the faces along its edges, and whether that edge is an inside one."""
        found = {}
        for e in self.model.part.edges:
            for a, c in ((e.a, e.b), (e.b, e.a)):
                found.setdefault(a.n, []).append((c, e.concave))
        return found

    def _edge_chamfers(self):
        """45 degree chamfers around the faces seen in the main view, said in one note."""
        if self.kind != "block":
            return set()
        lean = lambda o: abs(float(_normal(o)[2])) if o.plane and o.samples else None
        sizes, faces, cones = {}, set(), False
        for f in self.model.part.faces:
            cone = f.kind.name == "GeomAbs_Cone" and abs(abs(f.surface.Cone().SemiAngle()) - math.pi / 4) < 1e-3 \
                and abs(f.surface.Cone().Axis().Direction().Z()) > 0.999
            if f.n in self.model.in_holes or f.n in self.slot_faces \
                    or not (cone or abs((lean(f) or 0) - math.sqrt(0.5)) < 1e-3):
                continue
            leg = round(float(f.box[1][2] - f.box[0][2]), 2)
            near = self.beside.get(f.n, [])
            top = next((o for o, inside in near if not inside and (lean(o) or 0) > 0.999), None)
            wall = any(not inside and (o.cylinder and _k(o.axis) == 2 or lean(o) is not None and lean(o) < 1e-6)
                       for o, inside in near)
            flare = any(inside and (lean(o) or 0) > 0.999 for o, inside in near)  # or a gusset, up from a flat
            if top is None or not wall or flare or leg > 0.2 * min(self.model.size[:2]):
                continue
            sizes.setdefault(leg, []).append("NEAR" if _normal(top)[2] > 0 else "FAR")
            faces.add(f.n)
            cones = cones or cone
        if not (cones or faces and self.rung >= 3):  # straight ones get callouts of their own
            return set()
        said = {leg: set(found) for leg, found in sorted(sizes.items())}
        words = [f"{fmt(leg)} × 45° {'BOTH SIDES' if len(on) > 1 else min(on) + ' SIDE'}" for leg, on in said.items()]
        shared = sum(len(on) for on in said.values()) > len(set().union(*said.values()))
        self.notes.append("CHAMFERS " + ", ".join(words) + ", WHERE MODELED"
                          + (": SEE CAD MODEL FOR WHICH EDGE" if shared else ""))
        self.records += [{"kind": "chamfer", "value": leg, "count": len(found)} for leg, found in sorted(sizes.items())]
        return faces

    def _slopes(self):
        """Faces at an angle: small 45 degree chamfers as such, others by their ends and their angle."""
        chamfers, angles = {}, {}
        size = self.model.size
        for f in self._flat_faces():
            n = _normal(f)
            zero = [k for k in range(3) if abs(n[k]) < 1e-6]
            if _k(n) is not None or f.n in self.chamfered:
                continue
            if self.kind != "tube":
                self.used.add(f.n)
            if len(zero) != 1:
                self.notes.append("COMPOUND ANGLE FACES: SEE CAD MODEL")
                continue
            k = zero[0]
            view = FACE_ON[k]
            i, j = (a for a, _ in SCREEN[view])
            extent = np.subtract(f.box[1], f.box[0])
            lean = math.degrees(math.atan2(abs(n[i]), abs(n[j])))  # of the face, from the screen's horizontal
            point = _screen(view, f.samples[len(f.samples) // 2][0])
            gusset = any(inside and o.plane and o.samples and _k(_normal(o)) in (i, j) for o, inside in self.beside.get(f.n, []))
            if abs(lean - 45) < 0.05 and not gusset and max(extent[i], extent[j]) <= 0.2 * min(size[i], size[j]) + 1e-6:
                chamfers.setdefault((view, round(extent[i], 2)), []).append(point)
                continue
            if self.kind == "tube":
                continue
            if self.kind == "bent":  # the flat pattern and the bend angle size a sloped flange
                angles.setdefault((view, round(lean, 2)), []).append(point)
                continue
            corners = np.array([_screen(view, p) for p in f.points])
            for axis in (0, 1):
                for edge in (corners[:, axis].min(), corners[:, axis].max()):
                    there = corners[np.abs(corners[:, axis] - edge) < 1e-3]
                    self.plans[view].level(axis, edge, there[:, 1 - axis].min())
            if min(lean, abs(lean - 45), 90 - lean) > 0.2:  # less is a draft or a modeling slip, not an angle to set up
                angles.setdefault((view, round(lean, 2)), []).append(point)
        for found, text, kind in ((chamfers, "{} × 45°", "chamfer"), (angles, "{}°", "angle")):
            for (view, value), points in sorted(found.items()):
                point = max(points, key=lambda p: (round(p[0], 3), p[1]))
                lines = [(f"{len(points)}× " if len(points) > 1 else "") + text.format(fmt(value))]
                self.plans[view].callouts.append((point, lines, {"kind": kind, "value": value, "count": len(points)}))

    def _turned(self):
        """Diameters, and the chamfers of the ends."""
        low, high = self.model.low, self.model.high
        axis = (low + high) / 2
        plan = self.plans["main"]
        plan.axes.append((np.array([low[0], axis[1]]), np.array([high[0], axis[1]])))
        outer, cones = {}, {}
        for f in self.model.part.faces:
            if f.axis is None or _k(f.axis) != 0 or f.concave or f.n in self.model.in_holes or not f.samples:
                continue
            if f.cylinder:
                outer.setdefault(round(2 * f.radius, 3), []).append(f)
            elif f.kind.name == "GeomAbs_Cone":
                length = f.box[1][0] - f.box[0][0]
                half = math.degrees(abs(f.surface.Cone().SemiAngle()))
                cones.setdefault((round(length, 2), round(half, 2)), []).append(f)
        self.used |= {f.n for found in (outer, cones) for faces in found.values() for f in faces}
        for d, faces in sorted(outer.items()):
            f = max(faces, key=lambda f: f.box[1][0] - f.box[0][0])
            x = (f.box[0][0] + f.box[1][0]) / 2
            size, threads = _extra(self.drawing, d, "shaft")
            plan.callouts.append((np.array([x, axis[1] + d / 2]),
                                  [f"{{d}}{size}", *threads],
                                  {"kind": "diameter", "value": d, "count": 1}))
            for edge in (f.box[0][0], f.box[1][0]):
                if any(abs(edge - g.box[i][0]) < 1e-3 for g in self.model.part.faces if g.plane for i in (0, 1)):
                    plan.level(0, edge, axis[1] - d / 2)
        for (length, half), faces in sorted(cones.items()):
            f = faces[-1]
            point = _screen("main", [(f.box[0][0] + f.box[1][0]) / 2, f.box[1][1], 0])
            point[1] -= length * math.tan(math.radians(half)) / 2
            text = f"{fmt(length)} × {fmt(half)}°"
            plan.callouts.append((point, [(f"{len(faces)}× " if len(faces) > 1 else "") + text],
                                  {"kind": "chamfer", "value": length, "count": len(faces)}))
            for g in faces:
                at_end = g.box[0][0] < low[0] + 1e-3 or g.box[1][0] > high[0] - 1e-3
                for edge in (g.box[0][0], g.box[1][0]):
                    stands = any(h.plane and h.samples and abs(_normal(h)[0]) > 0.99
                                 and abs(h.samples[0][0][0] - edge) < 1e-3 for h in self.model.part.faces)
                    if not at_end:
                        plan.level(0, edge, g.box[0][1])
                    elif not stands:  # the leg of an end chamfer is in its callout
                        plan.x.pop(round(float(edge), 3), None)
        self._side_flats(axis)
        if self.keyway:
            x, floor = self.keyway
            radius = max((f.radius for faces in outer.values() for f in faces
                          if f.box[0][0] - 1e-3 <= x <= f.box[1][0] + 1e-3), default=None)
            if radius:
                self.section = x
                self.keyway_depth = radius, floor, axis[2] - radius

    def _side_flats(self, axis):
        """Flats and open keyways on a turned part: their distance from the axis."""
        plan = self.plans["main"]
        radial = [f for f in self._flat_faces() if abs(_normal(f)[0]) < 1e-6 and f.n not in self.model.in_holes]
        away = {f.n: float(_normal(f) @ (f.samples[0][0] - axis)) for f in radial}
        edges = self.model.part.edges_among(radial)
        found = {}
        for f in radial:
            if away[f.n] <= 0.01:  # a keyway's wall looks toward its middle
                continue
            walls = [g for e in edges for g, other in ((e.a, e.b), (e.b, e.a))
                     if other is f and abs(float(_normal(g) @ _normal(f))) < 1e-3]
            pair = next(((g, h) for g in walls for h in walls if float(_normal(g) @ _normal(h)) < -0.999), None)
            if pair:
                width = -(away[pair[0].n] + away[pair[1].n])
                text = f"KEYWAY {fmt(width)} WIDE, FLOOR {fmt(away[f.n])} FROM AXIS"
                self.used |= {g.n for g in pair}
            else:
                text = f"FLAT {fmt(away[f.n])} FROM AXIS"
            self.used.add(f.n)
            found.setdefault((text, round(away[f.n], 3)), []).append(f)
            for edge in (f.box[0][0], f.box[1][0]):
                plan.level(0, edge, f.box[0][1])
        for (text, value), faces in sorted(found.items()):
            self.notes.append((f"{len(faces)}× " if len(faces) > 1 else "") + text)
            self.records.append({"kind": "flat", "value": value, "count": len(faces)})

    def _tube_section(self):
        solid = self.model.shape.solids()[0]
        tube = _tube(solid)
        plan = self.plans["right"]
        low, high = self.model.low, self.model.high
        if not tube:
            return
        wall = tube["wall"]
        self.used |= {f.n for f in self.model.part.faces if f.cylinder and _k(f.axis) == 0}
        for f in self._flat_faces():
            n = _normal(f)
            k = _k(n)
            if k in (1, 2) and f.box[1][0] - f.box[0][0] > 0.5 * self.model.size[0] \
                    and min(abs(f.samples[0][0][k] - low[k] - wall), abs(high[k] - wall - f.samples[0][0][k])) < 0.01:
                self.used.add(f.n)  # inside of a wall
            elif 0.05 < abs(n[0]) < 0.999 and any(isinstance(e, str) or e > 0.05 for e in tube["ends"]):
                self.used.add(f.n)  # a cut end
        corner = [f for f in self.model.part.faces if f.cylinder and _k(f.axis) == 0 and not f.concave
                  and f.turn < 2 * math.pi - 0.1]
        text = [f"WALL {fmt(tube['wall'])}"]
        record = {"kind": "wall", "value": tube["wall"], "count": 1}
        point = np.array([-(low[2] + high[2]) / 2, high[1] - tube["wall"] / 2])
        if len(tube["section"]) == 2:  # round
            text.insert(0, f"{{d}}{fmt(tube['section'][0])}")
        plan.callouts.append((point, text, record))
        if corner:
            f = max(corner, key=lambda f: (round(-f.origin[2], 3), f.origin[1]))
            plan.callouts.append((_screen("right", f.samples[len(f.samples) // 2][0]), [f"4× R{fmt(f.radius)}"],
                                  {"kind": "radius", "value": round(f.radius, 3), "count": 4}))
        for end in tube["ends"]:
            if end == "coped":
                self.notes.append("COPED END: SEE CAD MODEL")
            elif end == "mirrored":
                if all(not isinstance(e, str) and e > 0.05 for e in tube["ends"][:2]):  # else one end is square
                    self.notes.append("THE TWO END CUTS ARE MIRROR IMAGES")
            elif end > 0.05:
                self.notes.append(f"END CUT {fmt(end)}° FROM SQUARE")

    def _overall(self):
        main = self.plans["main"]
        main.overall = {0} if self.kind == "turned" else {0, 1}
        if self.kind == "tube":
            main.overall = {0}
            self.plans["right"].overall = {0, 1} if len(_tube(self.model.shape.solids()[0])["section"]) == 3 else set()
        elif self.kind != "turned":
            self.plans["right"].overall = {0}
        if self.round:
            main.overall = set()

    def _section(self):
        """A section through the holes that hidden lines would not make clear."""
        if self.kind != "block" or self.plans["right"].callouts:  # a section would hide what the view shows
            return
        inner = [h for h in self.holes if h["k"] == 2 and (not h["through"] or h["near"] or h["far"])]
        if inner:
            best = max(inner, key=lambda h: (bool(h["near"]), not h["through"], -h["at"][0]))
            self.section = float(best["at"][0])


# Drawing one view with its dimensions

def _linear(canvas, a, c, offset, value, horizontal, prefix=""):
    """A dimension between two points, its line at `offset` on the other axis."""
    axis = 0 if horizontal else 1
    if a[axis] > c[axis]:
        a, c = c, a
    ends = []
    for p in (a, c):
        end = (p[0], offset) if horizontal else (offset, p[1])
        sign = 1 if offset > p[1 - axis] else -1
        start = (p[0], p[1] + sign) if horizontal else (p[0] + sign, p[1])
        over = (end[0], end[1] + 2 * sign) if horizontal else (end[0] + 2 * sign, end[1])
        canvas.line(start, over)
        ends.append(np.array(end, float))
    text = prefix + fmt(value)
    span, need = c[axis] - a[axis], width_of(text) + 8
    way = (ends[1] - ends[0]) / (np.linalg.norm(ends[1] - ends[0]) or 1)
    if span >= need:
        canvas.line(*ends)
        canvas.arrow(ends[0], ends[1])
        canvas.arrow(ends[1], ends[0])
        middle = (ends[0] + ends[1]) / 2
    else:  # arrows from outside, the text past the far end
        canvas.line(ends[0] - way * 5, ends[1] + way * (4 + width_of(text)))
        canvas.arrow(ends[0], ends[0] - way)
        canvas.arrow(ends[1], ends[1] + way)
        middle = ends[1] + way * (4 + width_of(text) / 2)
    at = (middle[0], middle[1] + 1) if horizontal else (middle[0] - 1, middle[1])
    canvas.text(at, text, align="center", angle=0 if horizontal else 90)


def _datum(canvas, at):
    x, y = at
    canvas.circle(at, 1.6)
    for sign in (1, -1):
        arc = [(x + sign * 1.6 * math.cos(t), y + sign * 1.6 * math.sin(t)) for t in np.linspace(0, math.pi / 2, 7)]
        canvas.fill([(x, y), *arc])


def _ordinates(canvas, view, plan, dims, scale, box, axis):
    """Ordinate dimensions below (axis 0) or left (axis 1) of a view. Returns how far out they reach."""
    levels = plan.x if axis == 0 else plan.y
    high = box[axis + 2]
    edge = box[1 - axis]
    found = {}
    for coordinate, start in levels.items():
        value = dims.value(view, axis, coordinate)
        if axis in plan.overall and abs(coordinate * scale - high) < 0.01 \
                and abs(abs(value) * scale - (high - box[axis])) < 0.01:
            continue  # the overall size says it
        found[value] = (coordinate * scale, min(start * scale, found.get(value, (0, 1e9))[1]))
    if not any(found):
        return edge
    i, sign = SCREEN[view][axis]
    zero = sign * dims.datum[i] * scale
    found.setdefault(0, (zero, edge))
    order = sorted(found, key=lambda v: found[v][0])
    positions = spread([found[v][0] for v in order], ROW)
    far = edge - 10 - max(width_of(fmt(abs(v))) for v in order)
    for value, q in zip(order, positions):
        p, start = found[value]
        points = [(p, start - 0.8), (p, edge - 3), (q, edge - 7), (q, edge - 9)]
        if axis == 1:
            points = [(y, x) for x, y in points]
        canvas.path(points)
        at = (q + H / 2, edge - 10) if axis == 0 else (edge - 10, q - H / 2)
        canvas.text(at, fmt(abs(value)), align="right", angle=90 if axis == 0 else 0)
        canvas.dims.append({"kind": "ordinate", "value": abs(value), "view": view, "axis": "xy"[axis]})
    return far


def _callouts(canvas, plan, scale, box):
    """Leaders to a column of texts at the right of the view, in the order of the points so they do not cross."""
    if not plan.callouts:
        return
    left = box[2] + 9
    found = sorted(((point * scale, lines, record) for point, lines, record in plan.callouts),
                   key=lambda c: (-c[0][1], c[0][0]))
    # each block of lines hangs from its first line: spread from the bottom up, with its own height
    tops = []
    ceiling = 1e9
    for point, lines, _ in found:
        top = min(point[1] + 4, ceiling)
        tops.append(top)
        ceiling = top - len(lines) * ROW - 1
    lift = max(0, box[1] + (len(found[-1][1]) - 1) * ROW - tops[-1])
    for (point, lines, record), top in zip(found, tops):
        y = top + lift
        for n, line in enumerate(lines):
            canvas.text((left, y - n * ROW), line)
        elbow = (left - 5, y + H / 2)
        canvas.line(point, elbow)
        canvas.line(elbow, (left - 1, y + H / 2))
        canvas.arrow(point, elbow)
        canvas.dims.append({**record, "text": " / ".join(lines)})


def _diameters(canvas, plan, scale, box):
    """Leaders up to a row of texts over a turned part."""
    found = sorted(((point * scale, lines, record) for point, lines, record in plan.callouts), key=lambda c: c[0][0])
    widths = [max(width_of(t) for t in lines) for _, lines, _ in found]
    places = pack([p[0] for p, _, _ in found], widths, 3)
    y = box[3] + 11
    for (point, lines, record), x in zip(found, places):
        for n, line in enumerate(reversed(lines)):
            canvas.text((x, y + n * ROW), line, align="center")
        canvas.path([point, (x, y - 4), (x, y - 1.2)])
        canvas.arrow(point, (x, y - 4))
        canvas.dims.append({**record, "text": " / ".join(lines)})


def _corner(points, box, axis, far):
    """The drawn point at one end of a view along an axis, the lowest or leftmost one there."""
    edge = box[axis + 2 * far]
    # a curve's extreme falls between two of its points, so take the nearest there is
    near = min((abs(p[axis] - edge) for p in points), default=None)
    if near is None:
        return (edge, box[1]) if axis == 0 else (box[0], edge)
    found = min((p for p in points if abs(p[axis] - edge) < near + 0.05), key=lambda p: p[1 - axis])
    return (edge, found[1]) if axis == 0 else (found[0], edge)


def _size(model, view, axis, drawn):
    exact = float(model.size[SCREEN[view][axis][0]])
    return round(exact if abs(exact - drawn) < 0.005 * drawn else float(drawn), 3)


def _view(name, lines, dims, scale, section=None, cut_mark=False, extra=None):
    """One view and all that hangs on it, on a canvas of its own."""
    canvas = Canvas()
    _draw(canvas, lines, scale)
    box = [v * scale for v in _extent(lines["visible"] + lines["hidden"])]
    plan = dims.plans[name]
    for center, r in plan.marks:
        c, reach = center * scale, r * scale + 2
        canvas.line((c[0] - reach, c[1]), (c[0] + reach, c[1]), "center")
        canvas.line((c[0], c[1] - reach), (c[0], c[1] + reach), "center")
    for center, r in plan.circles:
        canvas.circle(center * scale, r * scale, "center")
    for a, c in plan.axes:
        way = (c - a) / (np.linalg.norm(c - a) or 1)
        canvas.line(a * scale - way * 4, c * scale + way * 4, "center")
    if section:
        _hatch(canvas, section, scale)
    if extra:
        extra(canvas, box)
    ends = [p for item in canvas.items if item["layer"] == "visible" for piece in segments(item) for p in piece]
    bottom = _ordinates(canvas, name, plan, dims, scale, box, 0)
    left = _ordinates(canvas, name, plan, dims, scale, box, 1)
    if name == "main" and (bottom < box[1] or left < box[0]):
        _datum(canvas, (dims.datum[0] * scale, dims.datum[1] * scale))
    if 0 in plan.overall:
        value = _size(dims.model, name, 0, (box[2] - box[0]) / scale)
        y = bottom - (7 if bottom < box[1] else 9)
        _linear(canvas, _corner(ends, box, 0, 0), _corner(ends, box, 0, 1), y, value, True)
        canvas.dims.append({"kind": "overall", "value": value, "view": name, "axis": "x"})
    if 1 in plan.overall:
        value = _size(dims.model, name, 1, (box[3] - box[1]) / scale)
        x = left - (6 if left < box[0] else 8)
        _linear(canvas, _corner(ends, box, 1, 0), _corner(ends, box, 1, 1), x, value, False)
        canvas.dims.append({"kind": "overall", "value": value, "view": name, "axis": "y"})
    if plan.tags:
        _tags(canvas, plan, scale)
    if dims.kind == "turned" and name == "main":
        _diameters(canvas, plan, scale, box)
    else:
        _callouts(canvas, plan, scale, box)
    if cut_mark:
        _cut_mark(canvas, dims.section * scale, box)
    break_at_texts(canvas)
    canvas.origin_box = box
    return canvas


def _tags(canvas, plan, scale):
    """Hole letters beside their holes, clear of thick lines and of each other."""
    thick = np.array([s for item in canvas.items if item["layer"] == "visible" for s in segments(item)])
    lows, highs = thick.min(1), thick.max(1)
    taken = [text_box(item) for item in canvas.items if item["type"] == "text"]
    for center, r, tag in plan.tags:
        c, w = center * scale, width_of(tag, SMALL)
        spot = None
        for reach in (1.0, 2.5, 4.5, 7, 10, 14):
            for angle in (45, 135, 315, 225, 0, 180, 90, 270):
                way = np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
                p = c + way * (r * scale + reach)
                at = (p[0] - w * (0 if way[0] > 0.3 else 1 if way[0] < -0.3 else 0.5),
                      p[1] - SMALL * (0 if way[1] > 0.3 else 1 if way[1] < -0.3 else 0.5))
                area = [at[0] - 0.4, at[1] - 1, at[0] + w + 0.4, at[1] + SMALL + 0.4]
                near = thick[((lows < area[2:]) & (highs > area[:2])).all(1)]
                if not any(overlap(area, t) for t in taken) and not any(crosses(s, area) for s in near):
                    spot = at
                    break
            if spot:
                break
        spot = spot if spot else (c[0] + r * scale + 1, c[1] + r * scale + 1)
        canvas.text(spot, tag, SMALL)
        taken.append([spot[0], spot[1], spot[0] + w, spot[1] + SMALL])


def _cut_mark(canvas, x, box):
    """The cutting plane A-A on the parent view, clear of the other annotation above and below."""
    low, high = canvas.extents()[1], canvas.extents()[3]
    for y, way in ((high + 7, 1), (low - 7, -1)):
        canvas.line((x, y - 4 * way), (x, y), "visible")
        canvas.line((x, y), (x - 6, y), "dimension")
        canvas.arrow((x - 6, y), (x, y))
        canvas.text((x - 8.5, y - H / 2), "A", align="right")
    canvas.line((x, box[1] - 2), (x, box[3] + 2), "center")


# Gears and sprockets

def _ring(wire):
    """(center, angles, radii) of points along an outline, the center weighted by length."""
    points, weights, on = [], [], []
    for edge in wire.edges():
        curve = BRepAdaptor_Curve(edge.wrapped)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        found = np.array([(p.X(), p.Y()) for p in (curve.Value(t0 + (t1 - t0) * i / 6) for i in range(7))])
        on += list(found)
        points += list((found[:-1] + found[1:]) / 2)
        weights += list(np.linalg.norm(np.diff(found, axis=0), axis=1))
    points = np.array(points)
    center = np.average(points, axis=0, weights=weights)
    away = np.array(on) - center
    return center, np.arctan2(away[:, 1], away[:, 0]), np.hypot(*away.T)


def _teeth(angles, radii):
    """How often an outline repeats around its center, when it is a row of teeth; else 0."""
    high, low = radii.max(), radii.min()
    if not 0.02 * high < high - low < 0.5 * high:
        return 0
    order = np.argsort(angles)
    at = np.linspace(-math.pi, math.pi, 2048, endpoint=False)

    def radius(a):
        return np.interp(a, angles[order], radii[order], period=2 * math.pi)

    profile = radius(at)
    if not 0.15 < np.mean(profile > (high + low) / 2) < 0.8:
        return 0
    power = np.abs(np.fft.rfft(profile - profile.mean())) ** 2
    n = int(np.argmax(power[1:400])) + 1
    if n < 8 or power[n] < 0.35 * power[1:].sum():
        return 0
    return n if np.sqrt(np.mean((radius(at + 2 * math.pi / n) - profile) ** 2)) < 0.2 * (high - low) else 0


MODULES = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 2.75, 3, 3.5, 4, 4.5, 5, 5.5, 6, 7, 8, 9, 10,
           11, 12)


def _module(found):
    """The standard module a measured one is, else None."""
    return next((m for m in MODULES if abs(found - m) < 0.005 * m), None)


def _twist(model, gear):
    """Radians that the teeth turn for each millimeter along the axis, right hand positive; None if not found or not
    the same all along, as on a herringbone gear."""
    width = gear["band"][1] - gear["band"][0]
    tip, rates = gear["root" if gear.get("inside") else "outside"] / 2, []
    for edge in model.shape.edges():
        curve = BRepAdaptor_Curve(edge.wrapped)
        t0, t1 = curve.FirstParameter(), curve.LastParameter()
        high = curve.Value(t1).Z() - curve.Value(t0).Z()
        if abs(high) < 0.1 * width:
            continue
        x, y = np.array([(p.X(), p.Y()) for p in (curve.Value(t0 + (t1 - t0) * i / 32) for i in range(33))]).T
        if np.abs(np.hypot(x, y) - tip).max() < 2e-3 * tip:  # along the tip of a tooth
            turn = np.unwrap(np.arctan2(y, x))
            rates.append(float(turn[-1] - turn[0]) / high)
    return float(np.median(rates)) if rates and np.ptp(rates) * width < 5e-3 else None


def _chamfered(model, gear):
    """The gear with the diameters of its tips and roots, which its end faces do not show where the teeth are chamfered."""
    tip, root, far = ("root", "outside", min) if gear["inside"] else ("outside", "root", max)
    across = [2 * np.hypot(*f.points[:, :2].T) for f in model.part.faces]

    def shared(found, near):
        """The diameters near one of the gear's that a face of every tooth has."""
        found = np.sort(found)
        groups = np.split(found, np.flatnonzero(np.diff(found) > 0.01) + 1)
        return [d for g in groups if len(g) >= gear["teeth"] - 2
                and abs((d := float(np.median(g))) - gear[near]) < 0.35 * (gear["outside"] - gear["root"])]

    lands = [float(d.mean()) for d in across if np.ptp(d) < 0.01]
    return gear | {tip: far(shared([far(d) for d in across], tip), default=gear[tip]),
                   root: min(shared(lands, root), key=lambda d: abs(d - gear[root]), default=gear[root])}


def _gear_notes(model, gear):
    """What a gear drawing states, as far as the shape says it for certain."""
    teeth = gear["teeth"]
    module = _module((gear["outside"] - gear["root"]) / 4.5)  # the basic rack of ISO 53, with any profile shift
    rate = _twist(model, gear)
    if module:  # a stub tooth is as deep as a full one of a smaller module: that would be far too large a shift
        sine = min(module * teeth * abs(rate or 0) / 2, 0.99)
        pitch = gear["root"] + 2 * module if gear.get("inside") else gear["outside"] - 2 * module
        if not -0.6 <= (pitch / module - teeth / math.sqrt(1 - sine * sine)) / 2 <= 0.8:
            module = None
    said = gear.get("said") or {}
    said = said if said.get("teeth") == teeth else {}  # of another shape than this one
    module = said.get("module") or module
    word = "NORMAL MODULE" if said.get("helix") else "MODULE"
    notes = [f"{teeth} TEETH" + (f", {word} {module:.6g}" if module else "")]
    if rate is None:
        notes.append("HELIX: SEE CAD MODEL")
    elif abs(rate) * (gear["band"][1] - gear["band"][0]) < 1e-3:
        notes.append("STRAIGHT TEETH")
    else:
        hand = "RIGHT HAND" if rate > 0 else "LEFT HAND"
        sine = module * teeth * abs(rate) / 2 if module else 2
        notes.append(f"HELIX ANGLE {fmt(round(math.degrees(math.asin(sine)), 1))}° {hand}" if sine < 1
                     else f"HELICAL, {hand}: HELIX ANGLE SEE CAD MODEL")
    if said:
        normal = "NORMAL " if said.get("helix") else ""
        rack = "OF THE ISO 53 BASIC RACK: " if said["pressure_angle"] == 20 else "WITH "
        return [*notes, f"{normal}PRESSURE ANGLE {fmt(said['pressure_angle'])}°, PROFILE SHIFT {said['shift']:g}",
                f"INVOLUTE TEETH {rack}ADDENDUM 1, DEDENDUM 1.25 × MODULE",
                *([f"TEETH THINNED {said['backlash']:g} mm ON THE PITCH CIRCLE" + (", NORMAL SECTION" if normal else "")] if said.get("backlash") else [])]
    return [*notes, "PRESSURE ANGLE, PROFILE SHIFT, TOOTH FORM: SEE CAD MODEL"]


def _rack(solid):
    """(the rack turned to show its teeth, its notes), else None."""
    for face in solid.faces().filter_by(b.GeomType.PLANE):
        edges = face.outer_wire().edges()
        if len(edges) < 8 or any(e.geom_type != b.GeomType.LINE for e in edges):
            continue
        n = np.array(tuple(face.normal_at()))
        back = max(edges, key=lambda e: e.length)
        u = np.array(tuple(back.tangent_at(0)))
        y = np.cross(n, u)
        ends = [np.array([tuple(e.position_at(0)), tuple(e.position_at(1))]) for e in edges]
        heights = np.concatenate([p @ y for p in ends])
        if float(np.mean(ends[edges.index(back)] @ y)) > heights.mean():
            y, heights = -y, -heights
        levels = np.unique(np.round(heights, 3))
        if len(levels) != 3:
            continue
        u = np.cross(y, n)

        def along(lines):  # where the tips are
            return sorted(float(p.mean(0) @ u) for p in lines if np.abs(p @ y - levels[2]).max() < 1e-3)

        tips = along(ends)
        other, far = next(((f, far) for f in solid.faces().filter_by(b.GeomType.PLANE)
                           if float(np.dot(tuple(f.normal_at()), n)) < -0.999999 and len(far := along(
                               [np.array([tuple(e.position_at(0)), tuple(e.position_at(1))])
                                for e in f.outer_wire().edges()])) == len(tips)), (None, None))
        if other is None:
            continue
        steps = np.diff(tips)
        if len(tips) < 2 or np.ptp(steps) > 1e-3:
            continue
        pitch = float(steps[0])
        width = abs(float((np.array(tuple(other.center())) - np.array(tuple(face.center()))) @ n))
        shift = (far[0] - tips[0]) * float(u @ np.cross(y, -n))
        helix = math.degrees(math.atan2(abs(shift), width))
        module = _module((levels[2] - levels[1]) / 2.25)
        if module and abs(pitch * math.cos(math.radians(helix)) / math.pi - module) > 0.005 * module:
            module = None
        notes = [f"RACK, {len(tips)} TEETH, PITCH {fmt(pitch)}" + (f", MODULE {fmt(module)}" if module else ""),
                 f"HEIGHT {fmt(levels[2] - levels[0])}, FACE WIDTH {fmt(width)}",
                 "STRAIGHT TEETH" if helix < 0.05 else
                 f"HELIX ANGLE {fmt(round(helix, 1))}° {'LEFT' if shift > 0 else 'RIGHT'} HAND",  # as on a gear, seen from outside
                 "PRESSURE ANGLE, TOOTH FORM: SEE CAD MODEL"]
        return _turn(solid, *_square(n, u)), notes
    return None


def _toothed(solid, inside=False):
    """A gear or sprocket, turned so that its axis is Z through the origin and its back is at 0; else None.

    With `inside`, a ring: the teeth are on an inner outline.
    """
    tried = []
    for face in sorted((f for f in solid.faces() if f.geom_type == b.GeomType.PLANE), key=lambda f: -f.area)[:8]:
        n = np.array(tuple(face.normal_at()))
        if any(abs(float(n @ m)) > 0.999 for m in tried):
            continue
        tried.append(n)
        turned = _turn(solid, *_square(n))
        ends = [f for f in turned.faces() if f.geom_type == b.GeomType.PLANE and abs(f.normal_at().Z) > 0.999]
        rings = [(f, _ring(w)) for f in ends for w in (f.inner_wires() if inside else [f.outer_wire()])]
        if not rings:
            continue
        outer, (center, angles, radii) = max(rings, key=lambda r: r[1][2].max())
        count = _teeth(angles, radii)
        if not count:
            continue
        low, high = bounds(turned.wrapped)
        if not inside and max(high[0] - low[0], high[1] - low[1]) > 2.1 * radii.max():
            continue
        corners = [] if inside else [
            f.center().Z for f in ends  # a hub as wide as the root leaves one face a tooth
            if any(math.hypot(v.X - center[0], v.Y - center[1]) > 0.98 * radii.max() for v in f.vertices())]
        # round lobes, as of a knob, have no corner that far out
        band = corners or [f.center().Z for f, r in rings if r[2].max() > 0.98 * radii.max()]
        width = max(band) - min(band)
        band = (min(band), max(band)) if width > 1e-3 else (low[2], high[2])
        shape = turned.moved(b.Location((-center[0], -center[1], -low[2])))
        rest = {row for _, a, r in map(_ring, (w for f in ends for w in f.wires()))
                if (row := _teeth(a, r)) and not (row == count and 0.8 < r.max() / radii.max() < 1.25)}
        return {"shape": shape, "inside": inside, "teeth": count, "rest": sorted(rest), "outside": 2 * radii.max(), "root": 2 * radii.min(),
                "band": (band[0] - low[2], band[1] - low[2]),
                "tip": float(angles[int(np.argmax(radii))]), "gap": float(angles[int(np.argmin(radii))])}
    return None


class Toothed(Dimensions):
    """A gear or sprocket: its diameters, widths, bore and holes. The teeth are left to the CAD model."""

    def __init__(self, model, drawing, gear):
        self.model, self.kind, self.drawing, self.rung, self.gear = model, "gear", drawing, 3, gear
        self.plans = {name: Plan() for name in ("main", "right", "top")}
        self.datum, self.holes = np.zeros(3), model.holes
        inside = gear.get("inside", False)
        self.notes = _gear_notes(model, gear) if gear.get("cut") else [f"{gear['teeth']} TEETH, TOOTH FORM: SEE CAD MODEL"]
        self.rows, self.groups, self.records, self.slot_faces, self.keyway = [], [], [], set(), None
        self.used = set()
        if any("pressure angle" in str(note).lower() for note in drawing.get("notes") or []):
            self.notes = ["TOOTH FORM: SEE CAD MODEL" if note.startswith("PRESSURE ANGLE, ") else note for note in self.notes]
        # outside = m (z + 2) and root = m (z - 2.5) for a standard spur gear
        module = gear["outside"] / (gear["teeth"] + 2)
        if not gear.get("cut") and abs(gear["root"] - module * (gear["teeth"] - 2.5)) < 0.15 * module and abs(module - round(module, 1)) < 0.004:
            self.notes.append(f"MODULE {fmt(round(module, 1))}")
        self.notes += [f"ANOTHER ROW OF {n} TEETH IS NOT DIMENSIONED: SEE CAD MODEL" for n in gear.get("rest", ())]
        self.records.append({"kind": "teeth", "value": gear["teeth"], "count": 1})
        # windows in the web, well inside the teeth: their corners and depth as a note
        windows = [f for f in model.part.faces if f.cylinder and f.concave and f.turn < math.pi - 0.05
                   and _k(f.axis) == 2 and np.hypot(*f.points[:, :2].T).max() < 0.45 * gear["root"]]
        cut_out = len(windows) >= 4
        if cut_out:
            radii = sorted({round(f.radius, 2) for f in windows if f.radius < 0.1 * gear["root"]})[:5]
            if radii:
                self.notes.append("INSIDE CORNERS " + ", ".join(f"R{fmt(r)}" for r in radii))
                self.records += [{"kind": "radius", "value": r, "count": 1} for r in radii]
            self.notes.append("CUTOUT PROFILE NOT DIMENSIONED: SEE CAD MODEL")
        self.section = 0.0
        main = self.plans["main"]
        words = ("ROOT", "TIP") if inside else ("OUTSIDE", "ROOT")  # a ring's teeth point at its axis
        for d, angle, word in ((gear["outside"], gear["tip"], words[0]), (gear["root"], gear["gap"], words[1])):
            point = d / 2 * np.array([math.cos(angle), math.sin(angle)])
            main.callouts.append((point, [f"{{d}}{fmt(round(d, 2))} {word}"],
                                  {"kind": "diameter", "value": round(d, 2), "count": 1}))
        main.marks.append((np.zeros(2), gear["root"] / 6))
        self._keyways()
        self._bore()
        groups = {}
        bores = {record["value"] for _, _, record in main.callouts if record["kind"] == "hole"}
        for hole in model.holes:
            if hole["k"] == 2 and np.linalg.norm(hole["at"][:2]) > 0.01:
                groups.setdefault(_signature(hole), []).append(hole)
        for _, found in sorted(groups.items(), key=lambda g: str(g[0])):
            centers = [h["at"][:2] for h in found]
            # the fit of the bore is not for a lightening hole that happens to have its size
            alike = round(found[0]["d"], 3) in bores
            lines = _hole_lines(found[0], len(found), {**drawing, "fits": []} if alike else drawing)
            record = {"kind": "hole", "value": round(found[0]["d"], 3), "count": len(found), "view": "main"}
            circle = _circle_of(centers)
            if circle:
                lines.append(f"EQ SP ON {{d}}{fmt(2 * circle[1])} B.C."
                             + (f", FIRST AT {fmt(circle[2])}°" if circle[2] > 0.05 else ""))
                main.circles.append((circle[0], circle[1]))
                record["bolt_circle"] = round(2 * circle[1], 3)
            else:
                for n, c in enumerate(centers, 1):
                    self.rows.append((f"H{len(self.rows) + 1}", round(float(c[0]), 3), round(float(c[1]), 3)))
                    main.tags.append((c, found[0]["outer"] / 2, f"H{len(self.rows)}"))
            main.marks += [(c, found[0]["outer"] / 2) for c in centers]
            main.callouts.append((centers[0] + np.array([0, found[0]["outer"] / 2]), lines, record))
        # holes into the hub or through the web from the side, such as for a set screw
        self.holes = _through_walls([h for h in model.holes if h["k"] != 2])
        for hole in self.holes:
            hole["only"] = self._one_wall(hole)
        self._holes()
        self.holes = model.holes
        angled = [f for f in model.part.faces if f.axis is not None and _k(f.axis) is None and f.cylinder
                  and f.concave and f.turn > math.pi + 0.1]
        if angled:
            self.notes.append("HOLES AT AN ANGLE ARE NOT DIMENSIONED: SEE CAD MODEL")
            self.used |= {f.n for f in angled}
        self._bosses()
        for f in self._flat_faces():
            normal = _normal(f)
            if _k(normal) == 2 and not self._hole_floor(f):
                z = f.samples[0][0][2]
                if model.low[2] + 0.01 < z < model.high[2] - 0.01:
                    self.plans["right"].level(0, -z, f.box[0][1])
        self.plans["right"].overall = {0}
        band = gear["band"]
        if model.size[2] - (band[1] - band[0]) > 0.01:  # else the overall size says it
            self.notes.append(f"FACE WIDTH {fmt(band[1] - band[0])}")
        self.records.append({"kind": "face_width", "value": round(band[1] - band[0], 3), "count": 1})
        if not cut_out:  # else the note of the cutout profile covers what lies inside the teeth
            for f in model.part.faces:
                reach = np.hypot(*f.points[:, :2].T).max()
                if reach < 0.501 * gear["outside"] if inside else reach > 0.499 * gear["root"]:
                    self.used.add(f.n)
            self._say_left()

    def _bore(self):
        """The bore that the hole finder does not see: one with a keyway or flats, or not round."""
        main = self.plans["main"]
        near_axis = [f for f in self.model.part.faces
                     if np.hypot(*f.points[:, :2].T).max() < 0.4 * self.gear["root"] and not (f.plane and f.samples
                     and abs(_normal(f)[2]) > 0.99)]
        self.used |= {f.n for f in near_axis}
        central = [h for h in self.model.holes if h["k"] == 2 and np.linalg.norm(h["at"][:2]) <= 0.01]
        for h in central:
            main.callouts.append((np.array([0, -h["outer"] / 2]), _hole_lines(h, 1, self.drawing),
                                  {"kind": "hole", "value": round(h["d"], 3), "count": 1, "view": "main"}))
        if central:
            return
        faces = self.model.part.faces
        round_ = [f.radius for f in faces if f.cylinder and f.concave and _k(f.axis) == 2 and f.turn > math.pi
                  and np.linalg.norm(f.origin[:2]) < 0.01]
        flats = []  # (direction, distance from the axis) of the flat faces that look at the axis
        for f in self._flat_faces():
            n = _normal(f)
            d = -float(n[:2] @ f.samples[0][0][:2])
            # not the radial flanks of the teeth: a flat of the bore lies well inside the root
            if abs(n[2]) < 1e-6 and d > 0.05 and np.linalg.norm(f.samples[0][0][:2]) < self.gear["root"] * 0.4:
                flats.append((n[:2], d))
        if round_:
            r = max(round_)
            size, threads = _extra(self.drawing, 2 * r, "through")
            lines = [f"{{d}}{size} THRU", *threads]
            record = {"kind": "hole", "value": round(2 * r, 3), "count": 1, "view": "main"}
            if any(d < r for _, d in flats):
                lines.append(f"FLAT {fmt(min(d for _, d in flats))} FROM AXIS")
        else:
            # a pinion cut on its shaft: the walls of a keyway in the shaft are no bore
            if self.model.shape.is_inside(b.Vector(0, 0, sum(self.gear["band"]) / 2)):
                return
            near = min((d for _, d in flats), default=None)
            sides = [n for n, d in flats if abs(d - near) < 0.01] if flats else []
            word = {6: "HEX", 4: "SQUARE"}.get(len({tuple(np.round(n, 3) + 0.0) for n in sides}))
            if not word:
                if flats:
                    self.notes.append("BORE SHAPE: SEE CAD MODEL")
                return
            r, lines = near, [f"{word} BORE {fmt(2 * near)} ACROSS FLATS"]
            record = {"kind": "bore", "value": round(2 * near, 3), "count": 1, "view": "main"}
        main.callouts.append((np.array([0, -r]), lines, record))


def _gear_lines(model, gear):
    """(lines of the views, cut pieces): the face as it is seen, and a section through the axis."""
    front = [e.wrapped for f in model.shape.faces() if f.geom_type == b.GeomType.PLANE and f.normal_at().Z > 0.999
             for e in f.edges()]
    main = _primitives(b.Compound([b.Shape.cast(e) for e in front]).wrapped)
    # the outline alone: cutting the solid of a gear takes seconds more
    cut = BRepAlgoAPI_Section(model.shape.wrapped, gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)))
    pieces = _flattened(b.Shape.cast(cut.Shape()).edges())
    right = [("line", tuple(p), tuple(q)) for p, q in pieces]
    z0, z1 = gear["band"]
    tip = gear["root" if gear.get("inside") else "outside"] / 2  # the tips of the teeth seen beyond the cut
    right += [("line", (-z0, tip), (-z1, tip)), ("line", (-z0, -tip), (-z1, -tip)),
              ("line", (-z0, -tip), (-z0, tip)), ("line", (-z1, -tip), (-z1, tip))]  # the rim beyond the cut
    right += [("circle", (-h["at"][2], h["at"][1]), h["d"] / 2) for h in model.holes if h["k"] == 0]
    none = {"hidden": [], "smooth": []}
    return {"main": {"visible": main, **none}, "right": {"visible": right, **none}}, pieces


# Sections

def _flattened(edges):
    """Edges in a plane square to X, as straight pieces in the right view."""
    pieces = []
    for edge in edges:
        count = 1 if edge.geom_type == b.GeomType.LINE else 32
        points = [edge.position_at(i / count) for i in range(count + 1)]
        pieces += [(np.array((-p.Z, p.Y)), np.array((-q.Z, q.Y))) for p, q in zip(points, points[1:])]
    return pieces


def _cut(model, x):
    """(the part kept on the near side of the plane at X = x, seen from +X, the outline pieces of the cut faces)."""
    low, high = model.low - 1, model.high + 1
    size = high - low
    tool = b.Solid.make_box(high[0] - x, size[1], size[2], b.Plane(origin=(x, low[1], low[2])))
    operation = BRepAlgoAPI_Cut(model.shape.wrapped, tool.wrapped)
    if not operation.IsDone():
        raise ValueError("the section could not be cut")
    kept = b.Shape.cast(operation.Shape())
    faces = [f for f in kept.faces() if f.geom_type == b.GeomType.PLANE
             and (box := f.bounding_box()).size.X < 1e-6 and abs(box.min.X - x) < 1e-6]
    pieces = _flattened(edge for face in faces for edge in face.edges())
    return kept, pieces


def _hatch(canvas, pieces, scale, step=3.0):
    """45 degree thin lines inside the cut faces, by even-odd crossing."""
    if not pieces:
        return
    turn = np.array([[1, 1], [-1, 1]]) / math.sqrt(2)  # to coordinates where the hatch lines are level
    local = [(turn @ (a * scale), turn @ (c * scale)) for a, c in pieces]
    low = min(min(a[1], c[1]) for a, c in local)
    high = max(max(a[1], c[1]) for a, c in local)
    back = turn.T
    for y in np.arange(low + step / 2, high, step):
        cuts = sorted(a[0] + (c[0] - a[0]) * (y - a[1]) / (c[1] - a[1])
                      for a, c in local if (a[1] <= y) != (c[1] <= y))
        for x0, x1 in zip(cuts[::2], cuts[1::2]):
            if x1 - x0 > 0.3:
                canvas.line(back @ (x0, y), back @ (x1, y), "section")


# Tables, notes, title block and frame

def _row_height(columns, row):
    lines = max(len(wrap(str(text), w - 2)) for text, (_, w) in zip(row, columns))
    return TABLE_ROW + 3.5 * max(0, lines - 2)


def _table(columns, rows):
    """columns are (heading, width). Returns a canvas with its upper left corner at the origin."""
    canvas = Canvas()
    width = sum(w for _, w in columns)
    y = 0
    canvas.line((0, 0), (width, 0), "frame", 0.5)
    for n, row in enumerate([[head for head, _ in columns], *rows]):
        step = _row_height(columns, row)
        y -= step
        x = 0
        for text, (_, w) in zip(row, columns):
            lines = wrap(str(text), w - 2)
            for i, line in enumerate(lines):
                canvas.text((x + 1.2, y + (step - SMALL) / 2 + 1.75 * (len(lines) - 1 - 2 * i)), line, SMALL)
            x += w
        canvas.line((0, y), (width, y), "frame", 0.5 if n == 0 else 0.25)
    x = 0
    for _, w in [*columns, ("", 0)]:
        canvas.line((x, 0), (x, y), "frame", 0.25)
        x += w
    return canvas


def _flow(tables, room, later):
    """Tables under each other, as canvases with their top at y = 0: the first has `room` mm of the column, and what
    does not fit goes on to further sheets, each with `later` mm. A table is (title, lines over it, columns, rows, how
    many rows stand side by side)."""
    pages, canvas, y = [], Canvas(), 0.0
    for title, over, columns, rows, across in tables:
        over, rows, name = list(over), list(rows), title
        while over or rows:
            if y + 7 + (4.2 if over else 2 * TABLE_ROW) > room:
                pages.append(canvas)
                canvas, y, room = Canvas(), 0.0, later
            canvas.text((1, -y - H - 1), name)
            y += 7
            while over and y + 4.2 <= room:
                y += 4.2
                canvas.text((1, 1 - y), over.pop(0), SMALL)
            fit = int((room - y - 1.5) // TABLE_ROW) - 1
            if rows and not over and fit > 0:
                chunk, rows = rows[:across * fit], rows[across * fit:]
                per = math.ceil(len(chunk) / across)
                blank = ("",) * len(columns)
                grid = _table(columns * across, [sum((chunk[i] if i < len(chunk) else blank
                                                      for i in range(r, across * per, per)), ()) for r in range(per)])
                canvas.put(grid, 0, -y - 1.5)
                y += 1.5 - grid.extents()[1]
            name = f"{title}, CONTINUED"
            if over or rows:
                pages.append(canvas)
                canvas, y, room = Canvas(), 0.0, later
        y += 5
    return [*pages, canvas]


def _hole_table(dims):
    """The hole table for _flow: each size once, then the positions, three side by side. Records what it calls out."""
    over, records = [], []
    for name, lines, record in dims.groups:
        over += [f"{name}: {line}" if n == 0 else f"      {line}" for n, line in enumerate(lines)]
        records.append({**record, "text": " / ".join(lines)})
    return ("HOLE TABLE" if dims.rows else "HOLES", over, [("HOLE", COLUMN / 3 - 30), ("X", 15), ("Y", 15)],
            [(t, fmt(a), fmt(c)) for t, a, c in dims.rows], 3), records


def _projection_symbol(canvas, x, y, first):
    """A cone seen from the side and from its end, placed as the projection angle places views."""
    cone, center = (x, x + 13) if first else (x + 9, x + 2.4)
    canvas.add("polyline", "frame", 0.3, closed=True,
               points=[_xy(p) for p in ((cone, y - 1.1), (cone + 6, y - 2.2), (cone + 6, y + 2.2), (cone, y + 1.1))])
    for r in (1.1, 2.2):
        canvas.circle((center, y), r, "frame", 0.3)
    canvas.line((x - 1, y), (x + 17, y), "center")
    canvas.line((center, y - 2.7), (center, y + 2.7), "center")


def _title_block(canvas, x, y, fields, first):
    """Lower left corner at (x, y). fields: name -> text; a missing one says so."""
    canvas.rect(x, y, x + TITLE_W, y + TITLE_H, width=0.5)
    rows = [[("NAME", 70), ("NUMBER", 34), ("REV", 12), ("QTY", 14)],
            [("MATERIAL", 130)],
            [("PROCESS", 50), ("GENERAL TOLERANCE", 48), ("MASS", 32)],
            [("SCALE", 24), ("SHEET", 24), ("UNITS", 44), ("PROJECTION", 38)],
            [("DATE", 31), ("DRAWN BY", 39), ("FINISH", 60)]]
    for n, row in enumerate(rows):
        bottom = y + TITLE_H - TITLE_ROW * (n + 1)
        if n:
            canvas.line((x, bottom + TITLE_ROW), (x + TITLE_W, bottom + TITLE_ROW), "frame", 0.25)
        left = x
        for name, w in row:
            if left > x:
                canvas.line((left, bottom), (left, bottom + TITLE_ROW), "frame", 0.25)
            canvas.text((left + 1.5, bottom + 8.4), name, SMALL)
            if name == "PROJECTION":
                _projection_symbol(canvas, left + 9, bottom + 4, first)
            else:
                value = fields.get(name) or ("-" if name in ("REV", "DRAWN BY") else NOT_STATED)
                if width_of(value) <= w - 2.4:
                    canvas.text((left + 1.5, bottom + 2.4), value)
                else:  # set small, on two lines where one is not enough
                    lines = wrap(value, w - 3)
                    if len(lines) > 1:
                        lines = [lines[0], fit(" ".join(lines[1:]), w - 3, SMALL)[0]]
                    for i, line in enumerate(lines):
                        at = 2.4 if len(lines) == 1 else 4.8 - 3.2 * i
                        canvas.text((left + 1.5, bottom + at), line, SMALL)
            left += w


def _frame(canvas, width, height):
    """The drawing frame with zone marks, fields of about 50 mm (ISO 5457)."""
    canvas.rect(MARGIN, MARGIN, width - MARGIN, height - MARGIN, width=0.5)
    canvas.rect(MARGIN / 2, MARGIN / 2, width - MARGIN / 2, height - MARGIN / 2)
    for length, across, horizontal in ((width, height, True), (height, width, False)):
        count = max(2, 2 * round((length - 2 * MARGIN) / 100))
        step = (length - 2 * MARGIN) / count
        for edge, inner in ((MARGIN / 2, MARGIN), (across - MARGIN / 2, across - MARGIN)):
            for i in range(count + 1):
                t = MARGIN + i * step
                if 0 < i < count:
                    canvas.line(*(((t, edge), (t, inner)) if horizontal else ((edge, t), (inner, t))), "frame", 0.25)
                if i < count:
                    label = str(i + 1) if horizontal else "ABCDEFGHJKLM"[count - 1 - i]
                    middle = (edge + inner) / 2
                    at = (t + step / 2, middle - 1.25) if horizontal else (middle, t + step / 2 - 1.25)
                    canvas.text(at, label, SMALL, "center")


# Laying out

def _zone(paper, options):
    """(how much the template is enlarged on this paper, and the paper's size in the template's own mm)"""
    base = _papers(options)[0]
    f = min(paper[1] / base[1], paper[2] / base[2])
    return f, paper[1] / f, paper[2] / f


def _area(paper, options):
    """[x0, y0, x1, y1] of the views: the frame less the column."""
    f = _zone(paper, options)[0]
    return [MARGIN * f + 5, MARGIN * f + 5, paper[1] - (MARGIN + COLUMN) * f - 5, paper[2] - MARGIN * f - 5]


def _arrange(views, model, scale, area, points):
    """(offsets, points on the sheet) that put the middle of the part in each view on the fixed point of that view, or
    None when a view leaves the area or meets another. Views beside each other stay level, over each other in line."""
    middle = (model.low + model.high) / 2
    offsets, at, placed = {}, {}, []
    for name, canvas in views.items():
        spot = [area[i] + points[name][i] * (area[i + 2] - area[i]) for i in (0, 1)]
        dx, dy = (spot[i] - sign * float(middle[axis]) * scale for i, (axis, sign) in enumerate(SCREEN[name]))
        x0, y0, x1, y1 = canvas.extents()
        moved = [x0 + dx, y0 + dy, x1 + dx, y1 + dy]
        if moved[0] < area[0] or moved[1] < area[1] or moved[2] > area[2] or moved[3] > area[3] \
                or any(overlap(moved, other, 3) for other in placed):
            return None
        placed.append(moved)
        offsets[name], at[name] = (dx, dy), _xy(spot)
    return offsets, at


def _scale_text(scale):
    return f"{fmt(scale)}:1" if scale >= 1 else f"1:{fmt(1 / scale)}"


def _choose(build, papers, largest):
    """The largest scale on the first paper that takes the views: build(scale, paper) returns a layout or None."""
    for paper in papers:
        for scale in SCALES:
            if largest * scale > 0.55 * paper[1] and scale > 1 / 200:
                continue
            layout = build(scale, paper)
            if layout:
                return paper, scale, layout
    raise _TooBig("the drawing does not fit on the largest paper at any scale")


def _fields(part, options):
    drawing = part.get("drawing") or {}
    mass = part.get("mass")
    quantity = part.get("quantity")
    return {"NAME": clean(part.get("name") or part.get("label")), "NUMBER": clean(part.get("number"), 40),
            "MATERIAL": clean(part.get("material"), 60), "PROCESS": PROCESSES.get(part.get("process")) or clean(part.get("process"), 30).capitalize(),
            "MASS": "" if mass is None else (f"{fmt(mass / 1000)} kg" if mass >= 1000 else f"{fmt(round(mass, 1))} g"),
            "QTY": clean(quantity, 8), "GENERAL TOLERANCE": clean(drawing.get("tolerance"), 120),
            "FINISH": clean(drawing.get("finish"), 120), "UNITS": "Millimeters",
            "DATE": clean(options.get("date"), 20), "DRAWN BY": clean(options.get("drawn_by"), 30),
            "REV": clean(part.get("rev"), 8)}


def _column(paper, options, table=None, drop=TABLE_DROP, notes=(), iso=None):
    """The column over the title block, its left edge at x = 0, in the template's own mm."""
    top = _zone(paper, options)[2] - MARGIN
    column = Canvas()
    for n, line in enumerate(["NOTES", *notes] if notes else []):  # the last line stands just over the title block
        column.text((2, MARGIN + TITLE_H + 3 + (len(notes) - n) * 4.2), line, SMALL)
    if iso:
        picture = _iso(iso, ISO_BOX)
        box = picture.origin_box
        column.put(picture, (COLUMN - box[0] - box[2]) / 2, top - 5 - ISO_BOX[1] / 2 - (box[1] + box[3]) / 2)
        column.text((COLUMN / 2, top - ISO_BOX[1] - 9), "ISOMETRIC, NOT TO SCALE", SMALL, "center")
    if table:
        column.put(table, 0, top - drop)
    return column


def _sheet(page, options):
    paper, views, fields, column = page
    f, width, height = _zone(paper, options)
    left = width - MARGIN - COLUMN
    template = Canvas()
    _frame(template, width, height)
    template.line((left, MARGIN), (left, height - MARGIN), "frame", 0.5)
    template.put(column, left, 0)
    _title_block(template, left, MARGIN, fields, options.get("projection") == "first")
    sheet = Canvas()
    sheet.put(template, 0, 0, f)
    sheet.put(views, 0, 0)
    return {"width": paper[1], "height": paper[2], "title": fields["NAME"], "items": sheet.items, "dims": sheet.dims,
            "fields": fields, "projection": "first" if options.get("projection") == "first" else "third"}


def _papers(options):
    return PAPER["inch" if options.get("paper") == "inch" else "mm"]


def _iso(lines, box):
    """The isometric view as large as a box of this size."""
    extent = _extent(lines["visible"])
    scale = 1 / max((extent[2] - extent[0]) / box[0], (extent[3] - extent[1]) / box[1], 1e-9)
    canvas = Canvas()
    _draw(canvas, lines, scale, hidden=False, smooth=True)
    canvas.origin_box = [v * scale for v in extent]
    return canvas


def _keyway_depth(canvas, box, scale, model, dims):
    """From the floor of a keyway to the far side of the shaft, over its section."""
    depth_to_floor, far = dims.keyway_depth[1], dims.keyway_depth[2]
    y = (model.low[1] + model.high[1]) / 2 * scale
    value = round(depth_to_floor - far, 3)
    _linear(canvas, (-depth_to_floor * scale, y), (-far * scale, y), box[3] + 8, value, True)
    canvas.dims.append({"kind": "keyway_depth", "value": value, "view": "right"})


class _TooBig(ValueError):
    pass


def _pocketed(model):
    """Many rounded inside corners seen from the front: a plate with lightening pockets."""
    most = 0.15 * min(model.size[:2])  # a larger radius is a sweep of the outline
    return sum(bool(f.cylinder and f.concave and f.turn < 2 * math.pi - 0.05 and _k(f.axis) == 2 and f.radius < most)
               for f in model.part.faces) >= 16


def _crowded(dims, levels, callouts):
    main = dims.plans["main"]
    angles = sum(record["kind"] == "angle" for _, _, record in main.callouts)
    return len(main.x) + len(main.y) > levels or len(main.callouts) > callouts or angles > 3


def _ladder(model, kind, drawing, datum):
    """The rung to start on, chosen by counts before anything is laid out."""
    if kind == "block" and _pocketed(model):  # pockets are noted, not located one by one
        return Dimensions(model, kind, drawing, rung=3, datum=datum)
    dims = Dimensions(model, kind, drawing, datum=datum)
    if _crowded(dims, 26, 9):
        if any(h["k"] == 2 for h in dims.holes):
            dims = Dimensions(model, kind, drawing, rung=2, datum=datum)
        if _crowded(dims, 30, 12):
            dims = Dimensions(model, kind, drawing, rung=3 if kind == "block" else 4, datum=datum)
    return dims


def _bare(model):
    """Overall sizes only, for a part that nothing else could be said about."""
    dims = Dimensions.__new__(Dimensions)
    dims.model, dims.kind, dims.drawing, dims.rung, dims.section, dims.keyway = model, "block", {}, 4, None, None
    dims.plans, dims.holes = {name: Plan() for name in ("main", "right", "top")}, []
    dims.plans["main"].overall, dims.plans["right"].overall = {0, 1}, {0}
    dims.datum, dims.rows, dims.groups, dims.records, dims.used = model.low.copy(), [], [], [], set()
    dims.notes = ["NOT DIMENSIONED BEYOND OVERALL SIZES: SEE CAD MODEL"]
    return dims


def _drawn(part, model, kind, options):
    """One sheet for a model that is already turned to its drawing axes, on the lowest rung that fits."""
    drawing, datum = part.get("drawing") or {}, part.get("_datum")
    lines = {}
    for paper in _papers(options):  # every rung on one paper before a larger one
        dims = _ladder(model, kind, drawing, datum)
        while True:
            try:
                return _lay(part, model, kind, options, dims, lines, papers=[paper])
            except _TooBig:
                if dims.rung == 4:
                    break
                dims = Dimensions(model, kind, drawing, rung=dims.rung + 1, datum=datum)
    raise _TooBig("the drawing does not fit on the largest paper at any scale")


def _lay(part, model, kind, options, dims, lines, cut=None, papers=None):
    """The sheets of these dimensions, as (paper, views, fields, column): one, and more when the table goes on. `lines`
    keeps the projections, which are slow, for another try."""
    drawing = part.get("drawing") or {}

    def project(name, shape):
        if name not in lines:
            lines[name] = _project(shape, VIEWS[name])
        found = dict(lines[name])
        if dims.rung >= 3 or kind == "bent":
            found["hidden"] = []
        return found

    shown = {"main": project("main", model.shape.wrapped)}
    if dims.section is not None and kind != "gear":
        kept, cut = _cut(model, dims.section)
        shown["right"] = _project(kept.wrapped, VIEWS["right"])
        shown["right"]["hidden"] = []
    side, plan = dims.plans["right"], dims.plans["top"]
    plain = kind == "tube" or kind == "block" and all(h["through"] and h["k"] == 2 for h in dims.holes)
    needs_right = dims.section is not None or kind in ("tube", "block", "bent") or side.marks or side.callouts
    if needs_right and "right" not in shown:
        shown["right"] = project("right", model.shape.wrapped)
        if plain:
            shown["right"]["hidden"] = []
    if plan.marks or plan.callouts or plan.x or plan.y:
        shown["top"] = project("top", model.shape.wrapped)
    iso = project("iso", model.shape.wrapped)
    first = options.get("projection") == "first"

    wrapped, notes_h = _notes(dims.notes, drawing)
    drawn = {}

    def views_at(scale):
        if scale not in drawn:
            views = {"main": _view("main", shown["main"], dims, scale, cut_mark=dims.section is not None)}
            keyway = kind == "turned" and dims.section is not None
            for name in ("right", "top"):
                if name in shown:
                    views[name] = _view(name, shown[name], dims, scale, section=cut if name == "right" else None,
                                        extra=(lambda c, box: _keyway_depth(c, box, scale, model, dims))
                                        if keyway and name == "right" else None)
            if dims.section is not None:
                canvas = views["right"]
                box = canvas.origin_box
                canvas.text(((box[0] + box[2]) / 2, canvas.extents()[1] - 8), "SECTION A-A", align="center")
            drawn[scale] = views
        return drawn[scale]

    def build(scale, paper):
        area = _area(paper, options)
        deep = float(model.size[2]) if "right" in shown else 0
        if (float(model.size[0]) + deep / 2) * scale > area[2] - area[0] or float(model.size[1]) * scale > area[3] - area[1]:
            return None
        views = views_at(scale)
        # Stacked goes first for a long part, and else only where beside does not take this scale: the texts at the right
        # of a side view need more than the room beside the main one
        angle = "first" if first else "third"
        order = [angle, f"stacked {angle}"] if "right" in views else [angle]
        if model.size[0] > 3 * model.size[1]:
            order.reverse()
        for points in order:
            shown_ = views
            if points.startswith("stacked") and dims.section is None:  # out of projection, so it says what it is
                end = Canvas()
                end.put(views["right"], 0, 0)
                end.origin_box = views["right"].origin_box
                end.text(((end.origin_box[0] + end.origin_box[2]) / 2, end.extents()[1] - 8), "VIEW FROM THE RIGHT",
                         align="center")
                shown_ = {**views, "right": end}
            found = _arrange(shown_, model, scale, area, POINTS[points])
            if found:
                return shown_, *found
        return None

    paper, scale, (views, offsets, at) = _choose(build, papers or _papers(options), float(max(model.size[:2])))
    canvas = Canvas()
    for key, view in views.items():
        canvas.put(view, *offsets[key])
    canvas.dims += [{**r, "view": "note"} for r in dims.records]
    canvas.views = at
    fields = {**_fields(part, options), "SCALE": _scale_text(scale)}
    tables, records = [], []
    if dims.rows or dims.groups:
        table, records = _hole_table(dims)
        tables.append(table)
    canvas.dims += records
    return _pages(paper, options, canvas, fields, tables, wrapped, notes_h, iso)


def _pages(paper, options, canvas, fields, tables, wrapped, notes_h, iso):
    top = _zone(paper, options)[2] - MARGIN
    later = top - TABLE_DROP - MARGIN - TITLE_H - 2
    first, *more = _flow(tables, later - notes_h, later)
    return [(paper, canvas, fields, _column(paper, options, first, notes=wrapped, iso=iso)),
            *[(paper, Canvas(), fields, _column(paper, options, table, iso=iso)) for table in more]]


def _notes(found, drawing):
    """The wrapped lines of the numbered notes, ours and the designer's, and the height they take."""
    notes = list(dict.fromkeys([*found, *[clean(n, 200) for n in drawing.get("notes") or []]]))
    if any("SEE CAD MODEL" in n and "TOOTH FORM" not in n for n in found):
        drawing.get("_hit", set()).add(("sizes", 0))
    wrapped = []
    for n, text in enumerate(notes, 1):
        lines = wrap(f"{n}. {text}", TITLE_W - 4)
        if len(wrapped) + len(lines) > 30:  # more would reach the isometric view
            wrapped += wrap(f"{n}. {len(notes) - n + 1} MORE NOTES NOT SHOWN", TITLE_W - 4)
            drawing.get("_hit", set()).add(("notes", len(notes) - n + 1))
            break
        wrapped += lines
    return wrapped, (len(wrapped) * 4.2 + 8) if wrapped else 0


def _gear_sheet(part, gear, options):
    model = Model(gear["shape"])
    gear = _chamfered(model, gear)
    dims = Toothed(model, part.get("drawing") or {}, gear)
    shown, cut = _gear_lines(model, gear)
    shown["iso"] = _project(model.shape.wrapped, VIEWS["iso"])
    return _lay(part, model, "gear", options, dims, shown, cut)


def _one(part, shape, options):
    """The sheets of one part, as (paper, views, fields, column)."""
    process = part.get("process")
    if process == "bend":
        return _bent(part, shape, options)
    if process not in ("tube", "bought") and len(shape.solids()) == 1:
        cut = process == "gear"
        rack = cut and _rack(shape.solids()[0])
        if rack:  # its profile as a block, the teeth in a note
            drawing = part.get("drawing") or {}
            part = {**part, "drawing": {**drawing, "notes": [*rack[1], *(drawing.get("notes") or [])]}}
            model = Model(rack[0])
            return _lay(part, model, "block", options, Dimensions(model, "block", part["drawing"], rung=3), {})
        gear = _toothed(shape.solids()[0]) or cut and _toothed(shape.solids()[0], inside=True)
        if gear:
            gear = {**gear, "said": part.get("gear")}
            return _gear_sheet(part, {**gear, "cut": cut}, options)
    model, kind, turned = _turned_to(part, shape)
    return _drawn(turned, model, kind, options)


def _solids(shape):
    solids = shape.solids()
    if not solids:
        raise ValueError("a drawing needs a solid, and this part has none")
    return solids[0] if len(solids) == 1 else b.Compound(solids)


def _turned_to(part, shape):
    """(model, kind, part) with the shape and the designer's datum turned to the drawing axes."""
    x, y, z, kind = _orient(shape, part.get("process"))
    datum = (part.get("drawing") or {}).get("datum")
    try:
        datum = np.array([float(np.dot(a, [float(v) for v in datum])) for a in (x, y, z)])
    except (TypeError, ValueError):
        datum = None
    return Model(_turn(shape, x, y, z)), kind, {**part, "_datum": datum}


def _bent(part, shape, options):
    """The sheet of the bent views and the sheet of the flat pattern with its bend table."""
    model, kind, part = _turned_to({**part, "process": "bend"}, shape)
    k = part.get("k") or 0.44
    face, bends, t = _unfold(shape, k)
    if not bends:
        flat_model, flat_kind, flat_part = _turned_to({**part, "process": None}, shape)
        return _drawn(flat_part, flat_model, "block", options)
    rows = [(n, round(angle, 2), way, round(radius, 3), k, line)
            for n, ((line, angle, way), radius) in enumerate(zip(bends, face.bend_radii), 1)]

    radii = sorted({r for _, _, _, r, _, _ in rows if r})
    note = [f"THICKNESS {fmt(t)}", *([f"INSIDE BEND RADIUS R{fmt(radii[0])}"] if len(radii) == 1 else []),
            "HOLES AND CUTOUTS: SEE THE FLAT PATTERN"]
    dims = Dimensions(model, "bent", part.get("drawing") or {}, datum=part.get("_datum"))
    # the flat pattern is what the holes are made from, so their second operations are called out there
    second = sum(len(h["near"]) + len(h["far"]) + (not h["through"]) for h in dims.holes)
    shared = list(dims.notes)
    dims.notes = [*note, *(["SECOND OPERATIONS: SEE THE FLAT PATTERN"] if face.marks else []), *shared]
    if len(face.marks) < second:
        shared.append("SECOND OPERATIONS NOT ALL SHOWN: SEE CAD MODEL")
        dims.notes.append(shared[-1])
    for plan in dims.plans.values():
        plan.callouts, plan.marks, plan.circles, plan.axes = [], [], [], []
    dims.plans["top"].x, dims.plans["top"].y = {}, {}
    dims.records = [{"kind": "thickness", "value": t, "count": 1}]
    angles = {}
    for f in model.part.faces:
        if f.cylinder and f.concave and f.turn < 2 * math.pi - 0.1 and _k(f.axis) == 2:
            angle = round(math.degrees(f.turn), 2)
            if abs(angle - 90) > 0.05:
                angles.setdefault(angle, []).append(f)
    for angle, faces in sorted(angles.items()):
        point = _screen("main", faces[0].samples[len(faces[0].samples) // 2][0])
        dims.plans["main"].callouts.append((point, [f"{fmt(180 - angle)}° INCLUDED"],
                                            {"kind": "angle", "value": 180 - angle, "count": len(faces)}))
    lines = {}
    bent = _lay(part, model, "bent", options, dims, lines)

    plate = b.Solid.extrude(face, b.Vector(0, 0, t))
    flat = Model(plate)

    def marks(canvas, box, scale):
        for n, angle, way, radius, _, line in rows:
            a, c = line.position_at(0), line.position_at(1)
            canvas.line((a.X * scale, a.Y * scale), (c.X * scale, c.Y * scale), "center")
            middle = line.position_at(0.5)
            upright = abs(c.X - a.X) < abs(c.Y - a.Y)
            at = (middle.X * scale - 1.2, middle.Y * scale) if upright else (middle.X * scale, middle.Y * scale + 1.2)
            canvas.text(at, f"BEND {n}", SMALL, "center", 90 if upright else 0)

    def positions(found):
        for *_, line in rows:
            a, c = line.position_at(0), line.position_at(1)
            if abs(a.X - c.X) < 1e-6:
                found.plans["main"].level(0, a.X, min(a.Y, c.Y))
            elif abs(a.Y - c.Y) < 1e-6:
                found.plans["main"].level(1, a.Y, min(a.X, c.X))

    return bent + _flat_sheet(part, flat, options, marks, positions, rows, t, shared, face.marks, lines["iso"])


def _second(dims, operations, drawing):
    """Countersinks, counterbores, and blind holes of a flat pattern, each with a leader to its hole."""
    plan, holes = dims.plans["main"], [h for h in dims.model.holes if h["k"] == 2]
    found = {}
    for kind, at, d, depth, face in operations:
        bore = next((h["d"] for h in holes if math.dist(h["at"][:2], at) < 0.01), 0)
        found.setdefault((kind, round(d, 3), round(depth, 3), face, round(bore, 3)), []).append(np.array(at))
    for (kind, d, depth, face, bore), spots in sorted(found.items()):
        written, threads = _extra(drawing, d, None if kind == "countersink" else "blind", depth)
        size = f"{{d}}{written}"
        if kind == "countersink":
            line = f"{{cs}} {size} × {fmt(2 * math.degrees(math.atan2((d - bore) / 2, depth)))}°"
        else:
            line = ("{cb} " if kind == "counterbore" else "") + f"{size} {{dp}}{fmt(depth)}"
        line += " FAR SIDE" if face == "bottom" else ""
        alike = bore and sum(abs(h["d"] - bore) < 0.01 for h in holes) == len(spots)  # then one leader says which
        for at, count in [(spots[0], len(spots))] if alike else [(spot, 1) for spot in spots]:
            if not bore:  # not cut through, so the flat pattern has no hole here yet
                plan.marks.append((at, d / 2))
                if dims.rung < 4:
                    for axis in (0, 1):
                        plan.level(axis, at[axis], at[1 - axis])
            record = {"kind": "second", "value": d, "count": count, "view": "main", "far": face == "bottom",
                      "at": [round(float(v), 3) for v in at]}
            plan.callouts.append((at + d / 2 * np.array([0.766, -0.643]),
                                  [(f"{count}× " if count > 1 else "") + line, *threads], record))


def _flat_sheet(part, model, options, marks, positions, rows, t, notes, second, iso):
    dims = _ladder(model, "block", part.get("drawing") or {}, None)
    positions(dims)
    _second(dims, second, part.get("drawing") or {})
    dims.section = None
    dims.plans["right"].overall = set()
    lines = _project(model.shape.wrapped, VIEWS["main"])
    table = [(n, f"{fmt(angle)}°", way.upper(), "" if r is None else fmt(r), fmt(k))
             for n, angle, way, r, k, _ in rows]
    wrapped, notes_h = _notes([*dims.notes, *notes], part.get("drawing") or {})

    def drawn_on(canvas, box, scale):
        marks(canvas, box, scale)
        for kind, (x, y), d, _, face in second:  # a blind hole is not cut, so no view has its circle
            if kind == "blind hole":
                canvas.circle((x * scale, y * scale), d / 2 * scale, "hidden" if face == "bottom" else "visible")

    def build(scale, paper):
        main = _view("main", lines, dims, scale, extra=lambda c, box: drawn_on(c, box, scale))
        main.text(((main.origin_box[0] + main.origin_box[2]) / 2, main.extents()[1] - 8), "FLAT PATTERN",
                  align="center")
        views = {"main": main}
        area = _area(paper, options)
        area[1] += 6  # the line about the thickness stands under the views
        found = _arrange(views, model, scale, area, {"main": (0.48, 0.5)})
        return (views, *found) if found else None

    paper, scale, (views, offsets, at) = _choose(build, _papers(options), float(max(model.size[:2])))
    canvas = Canvas()
    canvas.put(views["main"], *offsets["main"])
    canvas.views = at
    for n, angle, way, radius, k, _ in rows:
        canvas.dims.append({"kind": "bend", "value": angle, "radius": radius, "k": k, "way": way, "view": "table"})
    canvas.dims += [{"kind": "thickness", "value": round(t, 3), "count": 1, "view": "flat"}]
    canvas.dims += [{**r, "view": "note"} for r in dims.records]
    area = _area(paper, options)
    canvas.text((area[0] + 1, area[1] + 1), f"THICKNESS {fmt(t)}. UP AND DOWN ARE SEEN ON THIS VIEW.", SMALL)
    fields = {**_fields(part, options), "SCALE": _scale_text(scale)}
    tables = [("BEND TABLE", [], [("BEND", 18), ("ANGLE", 24), ("DIRECTION", 40), ("RADIUS", 28), ("K", 20)], table, 1)]
    if dims.rows or dims.groups:
        holes, records = _hole_table(dims)
        tables.append(holes)
        canvas.dims += records
    return _pages(paper, options, canvas, fields, tables, wrapped, notes_h, iso)


def sheets(parts, options=None):
    """One sheet for each part, two for a bent one."""
    options = options or {}
    made = []
    lost = []  # for each sheet, the designer's entries that found no diameter
    noted = {}  # the first sheet of each part: what cad_gaps reads of it
    for part in parts:
        shape, start = _solids(part["shape"]), len(made)
        given, hit, met, overall = part.get("drawing") or {}, set(), {}, False
        round_ = [2 * r for f in shape.faces().filter_by(b.GeomType.CYLINDER) if (r := f.radius)] if given.get("fits") else []
        part = {**part, "drawing": {**given, "fits": seated(given.get("fits") or [], round_), "_hit": hit, "_met": met}}
        try:
            made += _one(part, shape, options)
        except Exception as error:  # a made part is never refused: it gets its overall sizes
            print(f"drawing: {clean(part.get('label'))}: {error!r}", file=sys.stderr)
            low, high = (np.array(v) for v in bounds(shape.wrapped))
            model = SimpleNamespace(shape=shape, low=low, high=high, size=high - low, holes=[])
            hit.clear()  # only what this plainer sheet says counts
            met.clear()
            overall = True
            made += _lay(part, model, "block", options, _bare(model), {})
        missing = [f"{clean(part.get('label'))}: {name[:-1]} {clean(e.get('text') if isinstance(e, dict) else e, 40)} "
                   f"for diameter {clean(e.get('diameter') if isinstance(e, dict) else None, 12)} is not on the drawing"
                   for name in ("fits", "threads") for i, e in enumerate(given.get(name) or []) if (name, i) not in hit]
        missing += [f"{clean(part.get('label'))}: {n} notes are not on the drawing" for name, n in hit if name == "notes"]
        lost += [missing] + [[]] * (len(made) - start - 1)
        left_open = "overall" if overall else "sizes" if ("sizes", 0) in hit else None
        noted[start] = {"met": list(met), "open": left_open}
    out = []
    for n, (paper, canvas, fields, column) in enumerate(made, 1):
        page = paper, canvas, {**fields, "SHEET": f"{n} of {len(made)}"}, column
        out.append({**_sheet(page, options), "views": getattr(canvas, "views", {}), "left": lost[n - 1],
                    **noted.get(n - 1, {})})
    return out


# Assembly

def _bought(part):
    return any(word in str(part.get("process") or "").lower() for word in ("cots", "buy", "bought", "purchase"))


def _placed(parts):
    """[(item number, shape in place)]"""
    out = []
    for item, part in enumerate(parts, 1):
        for place in part.get("places") or [None]:
            shape = part["shape"].wrapped
            out.append((item, shape if place is None else shape.Located(placement(place))))
    return out


def _assembly_views(shapes, views, coarse):
    """view -> (lines, {item: visible lines of that item})"""
    compound = b.Compound([b.Shape.cast(s) for _, s in shapes])
    every = shapes
    rough = Bnd_Box()  # only to choose the mesh: an exact box takes seconds on a large assembly
    BRepBndLib.Add_s(compound.wrapped, rough, False)
    size = math.sqrt(rough.SquareExtent())
    huge = len(shapes) > 300
    if huge:  # what is under 2% of the whole can hardly be seen on a sheet, and costs time
        reach = {}
        for _, shape in shapes:
            if shape.TShape() not in reach:
                box = bounds(shape)
                reach[shape.TShape()] = math.dist(*box) if box else 0
        shapes = [(i, s) for i, s in shapes if reach[s.TShape()] > 0.02 * size]
    out = {}
    if coarse:
        BRepMesh_IncrementalMesh(compound.wrapped, size / (300 if huge else 800), False, 0.7 if huge else 0.15, False)
    for name, view in views.items():
        if coarse:
            algo = HLRBRep_PolyAlgo()
            for _, shape in shapes:
                algo.Load(shape)
            algo.Projector(_projector(*view))
            algo.Update()
            to = HLRBRep_PolyHLRToShape()
            to.Update(algo)
        else:
            algo = HLRBRep_Algo()
            for _, shape in shapes:
                algo.Add(shape)
            algo.Projector(_projector(*view))
            algo.Update()
            algo.Hide()
            to = HLRBRep_HLRToShape(algo)
        lines, by_item = [], {}
        for item, shape in shapes:  # each instance apart, to know which item a line belongs to
            found = _primitives(to.VCompound(shape), to.OutLineVCompound(shape))
            lines += found
            by_item.setdefault(item, []).extend(found)
        out[name] = {"visible": lines, "hidden": [], "smooth": []}, by_item
    if not coarse:
        BRepMesh_IncrementalMesh(compound.wrapped, size / 800, False, 0.3, False)
    out["seen"] = _seen(every, views["iso"], size)
    return out


def _intersect(p, q, r, s):
    side = lambda a, c, d: (c[0] - a[0]) * (d[1] - a[1]) - (c[1] - a[1]) * (d[0] - a[0])
    return side(p, q, r) * side(p, q, s) < 0 and side(r, s, p) * side(r, s, q) < 0


def _seen(shapes, view, size):
    """{item: (point in the view's plane, area)} of the parts that show a face: the point lies well inside a patch of
    it that nothing covers, as far from the middle of the picture as can be. `size` is that of the whole, in mm."""
    toward, right = (np.array(v, float) / np.linalg.norm(v) for v in view)
    up = np.cross(toward, right)
    step = size / 900  # a third of a mm on the sheet
    corners, items = [], []
    for item, shape in shapes:
        for face in keys(submap(shape, Kind.TopAbs_FACE)):
            mesh = triangles(TopoDS.Face(face))
            if mesh:
                found = mesh[0][mesh[2]]
                corners.append(found)
                items.append(np.full(len(found), item, np.int32))
    if not corners:
        return {}
    corners, items = np.concatenate(corners), np.concatenate(items)
    flat = np.stack([corners @ right, corners @ up], 2) / step
    deep = corners @ toward
    origin = np.floor(flat.reshape(-1, 2).min(0)) - 2
    flat -= origin
    width, height = (np.ceil(flat.reshape(-1, 2).max(0)) + 3).astype(int)
    nearest, owner = np.full(width * height, -np.inf), np.zeros(width * height, np.int32)
    low = np.ceil(flat.min(1) - 0.5).astype(np.int64)  # the pixel centers inside each triangle's box
    span = np.maximum(np.floor(flat.max(1) - 0.5).astype(np.int64) - low + 1, 0)
    counts = span[:, 0] * span[:, 1]
    total = np.cumsum(counts)
    cuts = np.searchsorted(total, np.arange(2_000_000, total[-1], 2_000_000))
    for part in np.split(np.arange(len(counts)), cuts):  # in pieces: one large face fills many pixels
        if not counts[part].sum():
            continue
        t = np.repeat(part, counts[part])
        k = np.arange(len(t)) - np.repeat(np.cumsum(counts[part]) - counts[part], counts[part])
        x, y = low[t, 0] + k % span[t, 0], low[t, 1] + k // span[t, 0]
        a, u, v = flat[t, 0], flat[t, 1] - flat[t, 0], flat[t, 2] - flat[t, 0]
        p = np.stack([x + 0.5, y + 0.5], 1) - a
        area = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        area[area == 0] = np.inf
        s, r = (p[:, 0] * v[:, 1] - p[:, 1] * v[:, 0]) / area, (u[:, 0] * p[:, 1] - u[:, 1] * p[:, 0]) / area
        inside = np.isfinite(area) & (s >= -1e-9) & (r >= -1e-9) & (s + r <= 1 + 1e-9)
        t, s, r, at = t[inside], s[inside], r[inside], (y * width + x)[inside]
        depth = deep[t, 0] + s * (deep[t, 1] - deep[t, 0]) + r * (deep[t, 2] - deep[t, 0])
        order = np.argsort(depth)  # the nearest is written last
        order = order[depth[order] > nearest[at[order]]]
        nearest[at[order]], owner[at[order]] = depth[order], items[t[order]]
    owner = owner.reshape(height, width)
    ring = ((1, 0), (-1, 0), (1, 1), (-1, 1))
    core = owner > 0
    for shift, axis in ring:
        core &= np.roll(owner, shift, axis) == owner
    level = core.astype(np.int8)
    for _ in range(5):
        for shift, axis in ring:
            core = core & np.roll(core, shift, axis)
        level += core
    ys, xs = np.nonzero(owner)
    ids, levels = owner[ys, xs], level[ys, xs]
    points = (np.stack([xs, ys], 1) + 0.5 + origin) * step
    middle = (points.min(0) + points.max(0)) / 2
    out = {}
    for item in np.unique(ids):
        mine = np.flatnonzero(ids == item)
        best = levels[mine].max()
        if best:
            deep_in = mine[levels[mine] >= min(best, 4)]
            out[int(item)] = points[deep_in[np.argmax(np.linalg.norm(points[deep_in] - middle, axis=1))]], len(mine)
    return out


def _ring_room(extent, scale):
    """How many balloons go round a picture of these extents at this scale."""
    a, c = (max(extent[i + 2] - extent[i], 1e-6) * scale / 2 + 12 for i in (0, 1))
    return max(1, int(math.pi * (3 * (a + c) - math.sqrt((3 * a + c) * (a + 3 * c))) / 11.6))


def _balloons(canvas, anchors, box, scale):
    """Numbered balloons close around the outline of the view, each near its part, no leader crossing another."""
    count = len(anchors)
    radius = 4.5
    space = 2 * radius + 1.5
    drawn = [p for item in canvas.items for p in _points(item)] or [(x, y) for x in box[::2] for y in box[1::2]]
    drawn = np.unique(np.round(np.array(drawn, float)), axis=0)
    fine = np.linspace(0, 2 * math.pi, 721)
    ways = np.stack([np.cos(fine), np.sin(fine)], 1)
    outline = drawn[np.argmax(drawn @ ways.T, axis=0)]  # the farthest drawn point each way round
    margin = 12.0
    while True:
        ring = outline + margin * ways
        along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(ring, axis=0), axis=1))])
        if along[-1] >= 1.1 * space * count:
            break
        margin += 3
    length = along[-1]
    # where each balloon would stand, as a distance along the ring: the nearest place to its part
    wanted = {item: float(along[np.argmin(np.linalg.norm(ring - anchors[item] * scale, axis=1))]) for item in anchors}
    order = sorted(anchors, key=lambda item: (wanted[item], item))
    # cut the circle open where the parts leave the widest gap, so that the first and last balloon keep apart
    gaps = [(wanted[order[i]] - wanted[order[i - 1]]) % length for i in range(count)]
    cut = int(np.argmax(gaps)) if count > 1 else 0
    order = order[cut:] + order[:cut]
    start = wanted[order[0]]
    linear = [(wanted[item] - start) % length for item in order]
    found = spread(linear, space)
    if found[-1] - found[0] > length - space:
        found = [found[0] + i * length / count for i in range(count)]
    spots = {item: np.array([np.interp((start + v) % length, along, ring[:, i]) for i in (0, 1)])
             for item, v in zip(order, found)}
    for _ in range(count * count):  # each swap makes the leaders shorter, so it ends
        swapped = False
        for i, a in enumerate(order):
            for c in order[i + 1:]:
                if _intersect(anchors[a] * scale, spots[a], anchors[c] * scale, spots[c]):
                    spots[a], spots[c] = spots[c], spots[a]
                    swapped = True
        if not swapped:
            break
    for item in order:
        point, spot = anchors[item] * scale, spots[item]
        way = (point - spot) / (np.linalg.norm(point - spot) or 1)
        canvas.line(spot + way * radius, point)
        canvas.arrow(point, spot)
        canvas.circle(spot, radius)
        canvas.text((spot[0], spot[1] - H / 2), str(item), align="center")
        canvas.dims.append({"kind": "balloon", "value": item})


PARTS = [("ITEM", 11), ("NUMBER", 17), ("NAME", 44), ("QTY", 9), ("MATERIAL", 49)]


def assembly(parts, options=None):
    """The assembly sheets: a picture with balloons, the parts list, front and side views with overall sizes.

    Each part is a dict as for sheets(), with "places": a list of 16 number matrices as in model.json, or None.
    Returns a list: the parts list goes on to further sheets where it fills the column.
    """
    options = options or {}
    shapes = _placed(parts)
    if not shapes:
        raise ValueError("an assembly drawing needs parts")
    iso = ((1, -1, 1), (1, 1, 0))
    front, right = ((0, -1, 0), (1, 0, 0)), ((1, 0, 0), (0, 1, 0))
    # the exact hidden line removal is slow on many faces, and can bring the process down
    coarse = len(shapes) > 40 or sum(submap(s, Kind.TopAbs_FACE).Extent() for _, s in shapes) > 1000
    views = _assembly_views(shapes, {"iso": iso, "front": front, "right": right}, coarse)
    rows = []
    for item, part in enumerate(parts, 1):
        count = part.get("quantity") or len(part.get("places") or [None])
        rows.append((item, clean(part.get("number"), 40), clean(part.get("name") or part.get("label")), count,
                     "Bought" if _bought(part) else clean(part.get("material"), 60) or NOT_STATED))
    lines, by_item = views["iso"]
    extent = _extent(lines["visible"])
    # a balloon only for a part that is drawn and shows a face to point at
    seen = {item: found for item, found in views["seen"].items() if by_item.get(item)}
    anchors = {item: point for item, (point, _) in seen.items()}

    first = options.get("projection") == "first"
    def picture_room(paper):
        """(the area of the views, the part of it for the picture, the scale there, how many balloons go round it)"""
        area = _area(paper, options)
        upper = [area[0], area[1] + BAND + 16, area[2], area[3]]  # the picture, over the views and the lines about it
        larger = min((upper[2] - upper[0] - 40) / max(extent[2] - extent[0], 1e-6),
                     (upper[3] - upper[1] - 36) / max(extent[3] - extent[1], 1e-6))
        return area, upper, larger, _ring_room(extent, larger)

    # the template enlarged only where the balloons of all parts cannot stand round the picture on the smaller one
    paper = next((p for p in _papers(options) if picture_room(p)[3] >= len(anchors)), _papers(options)[-1])
    area, upper, larger, _ = picture_room(paper)
    top = _zone(paper, options)[2] - MARGIN
    chunks, tall = [[]], 0
    for row in rows:
        step = _row_height(PARTS, row)
        if chunks[-1] and tall + step > top - 3 - MARGIN - TITLE_H - 9 - TABLE_ROW:
            chunks.append([])
            tall = 0
        chunks[-1].append(row)
        tall += step

    # the sizes from the exact shapes: the drawn outline of a meshed one falls short of a curve
    boxes = {name: _extent(views[name][0]["visible"]) for name in ("front", "right")}
    low, high_ = bounds(b.Compound([b.Shape.cast(s) for _, s in shapes]).wrapped)
    exact = np.subtract(high_, low)

    # front and side views in a band at the bottom, bottom edges level, each middle on its fixed point
    width, floor = area[2] - area[0], area[1] + 16
    spots = dict(zip(("right", "front") if first else ("front", "right"), (area[0] + 0.3 * width,
                                                                           area[0] + 0.74 * width)))

    def beside(scale):
        """The front and side views with their sizes, or None when they leave the band."""
        canvases, reaches = Canvas(), []
        for name, middle in spots.items():
            box = [v * scale for v in boxes[name]]
            canvas = Canvas()
            _draw(canvas, views[name][0], scale, hidden=False)
            for axis in ((0, 1) if name == "front" else (0,)):
                value = round(float(exact[(0, 2)[axis] if name == "front" else 1]), 2)
                if axis == 0:
                    _linear(canvas, (box[0], box[1]), (box[2], box[1]), box[1] - 9, value, True)
                else:
                    _linear(canvas, (box[0], box[1]), (box[0], box[3]), box[0] - 9, value, False)
                canvas.dims.append({"kind": "overall", "value": value, "view": name, "axis": "xy"[axis]})
            dx, dy = middle - (box[0] + box[2]) / 2, floor - box[1]
            label = "FRONT" if name == "front" else "RIGHT SIDE"
            canvas.text((middle - dx, area[1] + 1 - dy), label, SMALL, "center")
            x0, y0, x1, y1 = canvas.extents()
            reaches.append([x0 + dx, y0 + dy, x1 + dx, y1 + dy])
            canvases.put(canvas, dx, dy)
        inside = all(r[0] >= area[0] and r[2] <= area[2] and r[1] >= area[1] and r[3] <= area[1] + BAND
                     for r in reaches)
        return canvases if inside and not overlap(*reaches, 4) else None

    scale, drawn = next(((s, made) for s in SCALES if (made := beside(s)) is not None), (SCALES[-1], Canvas()))
    drawn.views = {name: _xy((x, floor)) for name, x in spots.items()}

    wires = options.get("wires")
    while True:  # many balloons widen their ring, so the picture gives way until all of it has room
        chosen = sorted(sorted(anchors, key=lambda i: -seen[i][1])[:_ring_room(extent, larger)])
        picture = Canvas()
        _draw(picture, lines, larger, hidden=False)
        box = [v * larger for v in extent]
        _balloons(picture, {i: anchors[i] for i in chosen}, box, larger)
        reach = picture.extents()
        if reach[2] - reach[0] <= upper[2] - upper[0] and reach[3] - reach[1] <= upper[3] - upper[1]:
            break
        larger *= 0.92
    middle = (upper[0] + upper[2]) / 2
    drawn.put(picture, middle - (reach[0] + reach[2]) / 2, (upper[1] + upper[3] - reach[1] - reach[3]) / 2)
    under = ["ISOMETRIC, NOT TO SCALE", *["PARTS HIDDEN OR TOO SMALL HAVE NO BALLOON"] * (len(chosen) < len(rows)),
             *[f"{wires} WIRE{'S' * (wires != 1)} NOT SHOWN, SEE THE CUT LIST"] * bool(wires)]
    for n, line in enumerate(under):
        drawn.text((middle, area[1] + BAND + 10 - 4.5 * n), line, SMALL, "center")

    name = {"name": options.get("name") or "Assembly", "number": options.get("number"),
            "process": "assembly", "material": "See parts list", "quantity": 1, "drawing": options.get("drawing"),
            "rev": options.get("rev"),
            "mass": None if any(p.get("mass") is None for p in parts)
            else sum(p["mass"] * (p.get("quantity") or len(p.get("places") or [None])) for p in parts)}
    out = []
    for n, chunk in enumerate(chunks):
        canvas = drawn if n == 0 else Canvas()
        title = "PARTS LIST" if n == 0 else "PARTS LIST, CONTINUED"
        table = Canvas()
        table.text((1, -H - 1), title)
        table.put(_table(PARTS, chunk), 0, -7)
        canvas.dims += [{"kind": "item", "value": r[0], "count": r[3], "text": r[2]} for r in chunk]
        fields = {**_fields(name, options), "SCALE": _scale_text(scale), "SHEET": f"{n + 1} of {len(chunks)}"}
        page = paper, canvas, fields, _column(paper, options, table, drop=3)
        out.append({**_sheet(page, options), "views": getattr(canvas, "views", {})})
    return out
