"""A kept build's exact shapes: measure, run code, export, compare."""
import ast
import csv
import hashlib
import json
import math
import os
import re
import sys
import traceback
import types
from collections import Counter, OrderedDict
from collections.abc import Mapping
from pathlib import Path

import build123d as b
import build123d.exporters3d
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopoDS import TopoDS, TopoDS_Shape

from cad_flat import _plate, _unfold, cut_list, write_dxf, write_sheet
from cad_materials import helped
from cad_mesh import HEADERS, Placer, bounds, keys, placement, properties, read_header, submap, there, write, xyz
from cad_motion import Joints
from cad_script import LIBRARY, captured
from cad_orders import listed
from cad_processes import PROCESSES

# build123d passes labels without the multi-byte flag, so STEP and GLB get accented names encoded twice.
_extended = build123d.exporters3d.TCollection_ExtendedString
build123d.exporters3d.TCollection_ExtendedString = lambda text: _extended(text, True)

SHAPES = OrderedDict()  # hash -> exact shape without its place, the last used 2000


class Lazy(Mapping):
    def __init__(self, names, make):
        self.names, self.make, self.made = dict.fromkeys(names), make, {}

    def __getitem__(self, name):
        if name not in self.made:
            if name not in self.names:
                raise KeyError(name)
            self.made[name] = self.make(name)
        return self.made[name]

    def __iter__(self):
        return iter(self.names)

    def __len__(self):
        return len(self.names)


def within(inner, outer):
    """Is one box of `bounds` inside another?"""
    return all(o - 1e-6 <= i for i, o in zip(inner[0], outer[0])) and all(
        i <= o + 1e-6 for i, o in zip(inner[1], outer[1]))


class Build:
    """A kept build: model.json and the exact shapes behind its meshes."""

    def __init__(self, data, number):
        self.data, self.number = data, number
        self.parts, self.joints = {}, Joints([], {})
        if number is None:  # a new project
            return
        with open(os.path.join(data, f"b{number}", "model.json"), "rb") as f:
            model = json.load(f)
        self.parts = {p["ref"]: p for p in model["parts"]}
        self.joints = Joints(model.get("joints", []), self.parts)  # none in a build of an older version
        self.home = {ref: part["matrix"] for ref, part in self.parts.items()}

    def pose(self, values):
        """Move the parts to where they are at these values of the joints."""
        self.joints.check(values)
        at = {name: self.joints.matrix(name, values) for name in self.joints.all}
        for ref, part in self.parts.items():
            if part.get("joint"):
                home = np.array(self.home[ref] or np.eye(4).ravel()).reshape(4, 4).T
                self.parts[ref] = {**part, **there(self.data, part["mesh"], self.header(ref), (at[part["joint"]] @ home).T.ravel().tolist())}

    def part(self, ref):
        if ref not in self.parts:
            raise ValueError(f"no such part: {ref}")
        return self.parts[ref]

    def raw(self, ref):
        """The part's shape without its place, kept in memory by hash."""
        name = self.part(ref)["mesh"]
        if name not in SHAPES:
            shape = TopoDS_Shape()
            BRepTools.Read_s(shape, os.path.join(self.data, "mesh", name + ".brep"), BRep_Builder())
            SHAPES[name] = shape
            while len(SHAPES) > 2000:
                SHAPES.popitem(last=False)
        SHAPES.move_to_end(name)
        return SHAPES[name]

    def placed(self, ref):
        return self.raw(ref).Located(placement(self.part(ref)["matrix"]))

    def header(self, ref):
        name = self.part(ref)["mesh"]
        if not HEADERS.get(name):
            HEADERS[name] = read_header(os.path.join(self.data, "mesh", name))
        return HEADERS[name]

    def in_place(self, ref, entry):
        """A face or edge entry of the mesh, moved to where the part is."""
        matrix = self.part(ref)["matrix"]
        if not matrix:
            return dict(entry)
        turn = np.array(matrix).reshape(4, 4).T
        moved = dict(entry)
        moved["center"] = (turn[:3, :3] @ entry["center"] + turn[:3, 3]).tolist()
        for key in ("normal", "axis"):
            if entry.get(key) is not None:
                moved[key] = (turn[:3, :3] @ entry[key]).tolist()
        return moved

    def info(self, ref):
        header = self.header(ref)
        return {**header, **self.part(ref),
                **{k: [self.in_place(ref, e) for e in header[k]] for k in ("faces", "edges")}}

    def shape(self, ref):
        """A fresh build123d shape, so that changing it changes nothing kept."""
        shape = b.Compound.cast(self.placed(ref))
        shape.label = self.part(ref)["label"]
        if self.part(ref)["color"]:
            shape.color = b.Color(self.part(ref)["color"])
        return shape

    def picked(self, ref):
        """The exact shape a ref names, its entry, direction and axis."""
        name, _, item = ref.partition("#")
        part, header = self.part(name), self.header(name)
        shape = self.placed(name)
        if not item:
            return shape, {**part, **{k: header[k] for k in ("volume", "area", "valid")}}, None, None
        for word, kind, table in (("face", Kind.TopAbs_FACE, "faces"), ("edge", Kind.TopAbs_EDGE, "edges")):
            number = item[len(word):]
            if item.startswith(word) and number.isdigit() and 0 < int(number) <= len(header[table]):
                break
        else:
            raise ValueError(f"no such face or edge: {ref}")
        found = submap(shape, kind).FindKey(int(number))
        entry = self.in_place(name, header[table][int(number) - 1])
        direction = axis = None
        if entry["type"] == "plane":
            direction = ("normal", entry["normal"])
        elif entry["axis"] is not None:
            direction = ("line", entry["axis"])
            if entry["type"] == "circle":
                axis = entry["center"]
            elif word == "face":
                surface = BRepAdaptor_Surface(TopoDS.Face(found))
                solid = {"cylinder": surface.Cylinder, "cone": surface.Cone, "torus": surface.Torus}[entry["type"]]()
                axis = xyz(solid.Axis().Location())
        return found, entry, direction, axis

    def measure(self, a, b_=None):
        refs = [a] + ([b_] if b_ else [])
        picks = [self.picked(ref) for ref in refs]
        answer = {"a": a, "b": b_, "properties": {k: p[1] for k, p in zip("ab", picks)}}
        if len(picks) == 2:
            (first, _, d1, p1), (second, _, d2, p2) = picks
            def between(x, y):
                found = BRepExtrema_DistShapeShape()
                found.LoadS1(x)
                found.LoadS2(y)
                found.SetMultiThread(True)  # toothed and other many-faced parts take half the time or less
                found.Perform()
                if not found.IsDone():
                    raise ValueError("the distance could not be computed")
                return found

            gap = between(first, second)
            if gap.Value() > 1e-7:  # OpenCascade sees that one is inside the other only between bare solids
                sides = [[(s, bounds(s)) for s in list(keys(submap(side, Kind.TopAbs_SOLID))) or [side]]
                         for side in (first, second)]
                # their surfaces do not touch, so one is inside the other only if its box is
                gap = next((g for x, p in sides[0] for y, q in sides[1]
                            if (within(p, q) or within(q, p)) and (g := between(x, y)).Value() <= 1e-7), gap)
            answer["distance"] = gap.Value()
            answer["points"] = [xyz(gap.PointOnShape1(1)), xyz(gap.PointOnShape2(1))]
            if d1 and d2 and d1[1] and d2[1]:
                cosine = min(1.0, abs(float(np.dot(d1[1], d2[1]))))
                angle = math.degrees(math.acos(cosine))
                # a plane against a line or axis: the angle to the plane, not to its normal
                answer["angle"] = angle if d1[0] == d2[0] else 90 - angle
                if p1 and p2 and cosine > 0.999999:
                    answer["axis_distance"] = float(np.linalg.norm(np.cross(np.subtract(p2, p1), d1[1])))
        return answer


def measure(job):
    model = Build(job["data"], job["build"])
    answer = model.measure(job["a"], job["b"])
    if not job["b"] and "#" not in job["a"]:  # one whole part: all that is known of it
        answer["properties"]["a"] = model.info(job["a"])
    return {"measure": answer}


def run(job):
    """Python over the shown shapes. say(), view(), and look() are only collected; the server applies them."""
    model = Build(job["data"], job["build"])
    actions = []
    names = {"__name__": "__run__"}
    exec("from build123d import *", names)
    parts, info = Lazy(model.parts, model.shape), Lazy(model.parts, model.info)

    def pose(values):
        model.pose(values)
        parts.made.clear()
        info.made.clear()

    names.update(parts=parts, info=info, measure=model.measure, pose=pose, joints=model.joints.all,
                 say=lambda text: actions.append(["say", str(text)]),
                 view=lambda **keys: actions.append(["view", keys]),
                 look=lambda refs, **keys: actions.append(
                     ["look", [refs] if isinstance(refs, str) else list(refs), keys]))
    error = None
    os.chdir(job["folder"])
    # Beside a STEP or BREP file, Python files are not run. The server's own folder has modules named as in the library.
    sys.path[0] = job["folder"] if job["script"] else LIBRARY
    sys.path.append(LIBRARY)
    if job["script"]:  # its modules find the model as in a build, as strength.from_run does; the worker puts this back
        main = sys.modules["__main__"] = types.ModuleType("__main__")
        main.__file__ = job["path"]
    with captured(job["log"]):
        try:
            tree = ast.parse(job["code"], "<run>")
            last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
            exec(compile(tree, "<run>", "exec"), names)
            if last:
                value = eval(compile(ast.Expression(last.value), "<run>", "eval"), names)
                if value is not None:
                    print(value if isinstance(value, str) else repr(value))
            actions = json.loads(json.dumps(actions, default=list))  # sets become lists; the rest fails here
        except BaseException as e:
            lines = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == "<run>"]
            lines = lines or [getattr(e, "lineno", None)]
            error = helped("".join(traceback.format_exception_only(e)).strip()) + (f" (line {lines[-1]})" if lines[-1] else "")
    return {"ran": error, "actions": [] if error else actions}


def titled(job):
    """The build, with the materials by the names that the server gives: those set in the window win over the script's."""
    model = Build(job["data"], job["build"])
    for ref, title in job["materials"].items():
        model.part(ref)["material"] = title
    for ref, density in job.get("densities", {}).items():  # g/cm3, as the window or else the script has it
        model.part(ref)["density"] = density
    return model


def flattened(model, ref):
    """(flat face, bends, second operations, thickness) of a part that starts from a sheet."""
    part, shape = model.part(ref), b.Compound.cast(model.raw(ref))
    if part.get("process") == "bend":
        face, bends, thickness = _unfold(shape, part.get("k", 0.44))
        return face, bends, (), thickness
    face, marks, thickness = _plate(shape)
    return face, (), marks, thickness


def pattern(model, refs, path):
    """The flat pattern of one part as DXF, with its bend lines, its second operations, and how many to make."""
    part, (face, bends, marks, thickness) = model.part(refs[0]), flattened(model, refs[0])
    write_dxf(path, face, bends, marks, ", ".join(filter(None, (
        part["label"], part["material"], f"{thickness:.2f} mm thick", f"make {len(refs)}"))))


def nested(job):
    """All flat patterns on stock sheets, for each process, material, and thickness: one DXF for each sheet."""
    from cad_making import LIMITS
    from cad_nest import nest

    def named(refs):
        return ", ".join(name + f" ({n})" * (n > 1) for name, n in Counter(model.part(r)["label"] for r in refs).items())

    model, flats, stocks, files, left = titled(job), [], [], [], []
    with captured(job["log"]):
        for refs in job["parts"]:  # each a list of equal parts
            part = model.part(refs[0])
            try:
                *flat, t = flattened(model, refs[0])
            except ValueError as e:
                left.append(f"{named(refs)}: {e}".replace("#face", f"{refs[0]}#face"))
                continue
            flats.append(((part["process"], part["material"] or ""), t, refs, flat))
        for kind, t, refs, flat in sorted(flats, key=lambda f: f[:2]):
            if not stocks or stocks[-1][0] != kind or t - stocks[-1][1] > 0.005:  # the same but for rounding is one stock
                stocks.append((kind, t, []))
            stocks[-1][2].append((refs, flat))
        for (process, material), t, pieces in stocks:
            t = round(t + 1e-6, 4)  # 3/32 in ends in a 5, which would round either way
            limits = {**LIMITS[process], **job["shop"].get(process, {})}
            gap = max(5, t, 2 * limits.get("tool", 0))  # for the heat of a cut, or for the cutter
            found = nest([(flat[0], len(refs)) for refs, flat in pieces], limits["sheet"], gap)
            left += [f"{named(pieces[i][0])}: too large for a sheet of {' x '.join(f'{v:g}' for v in limits['sheet'])} mm"
                     for i in found["left"]]
            waiting = [iter(refs) for refs, _ in pieces]
            for n, sheet in enumerate(found["sheets"], 1):
                path = os.path.join(job["out"], f"{len(files)}.dxf")
                there_ = [next(waiting[i]) for i, *_ in sheet["places"]]  # equal parts can have names of their own
                write_sheet(path, limits["sheet"], [(*pieces[i][1], model.part(ref)["label"], *place)
                                                    for ref, (i, *place) in zip(there_, sheet["places"])])
                files.append({"path": path, "refs": there_, "used": round(sheet["used"], 3),
                              "process": process, "material": material, "thickness": t, "number": n})
    return {"files": files, "left": left}


PARTS = ["Number", "Part", "Quantity", "Make or buy", "Process", "Material", "Section or thickness (mm)",
         "Length or size (mm)", "Bends", "Ends (degrees)", "Mass each (g)", "Mass total (g)"]
ORDERS = ["Vendor", "Part", "Number", "Needed", "Pack", "Packs to order", "Price of a pack", "Total", "Currency", "Link"]
WIRES = ["Wire", "Gauge", "Color", "From", "To", "Cut length (mm)"]
UNSAID = "Not stated"  # the model does not say; "n/a" is what cannot apply to such a part


def _named(name):
    """(number, name) of a name such as "GBX-101 Front Plate", as the report parts them."""
    found = re.match(r"([A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,8}){0,3}-\d{2,6})\s+(.+)", name, re.S)
    return found.groups() if found else (UNSAID, name)


def _filled(head, rows):
    """A table whose every cell says something, and no text of which a spreadsheet runs as a formula."""
    def cell(v):
        if v is None or isinstance(v, str) and not v.strip():
            return UNSAID
        return f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    return [head, *([cell(v) for v in row] for row in rows)]


def tables(model, refs, supplies=()):
    """What to cut, print, buy, order, and wire: {"parts", "orders", "wires"}, each [head, row, ...]."""
    by = lambda sizes: " x ".join(v if isinstance(v, str) else f"{v:g}" for v in sizes)
    rounded = lambda g: UNSAID if g is None else round(g, 1) or float(f"{g:.3g}")

    def grams(ref):
        density, volume = model.part(ref).get("density"), b.Compound.cast(model.raw(ref)).volume
        return volume * density / 1000 if density and volume > 0 else None

    alike, units = {}, {}
    for ref in refs:
        part = model.part(ref)
        if unit := part.get("unit"):
            units.setdefault(unit, []).append(ref)
        elif not part.get("wire"):
            key = (part["label"], part.get("process") or "", part["material"] or "", part.get("k", 0.44),
                   part.get("mesh", ref), part.get("density"))
            alike.setdefault(key, []).append(ref)
    found = {}
    for (label, process, material, k, *_), same in alike.items():
        [row] = cut_list([(label, process, material, b.Compound.cast(model.raw(same[0])), k)])
        mass = grams(same[0])
        found.setdefault(repr((row, rounded(mass))), [row, mass, 0])[2] += len(same)
    rows = []
    for row, mass, count in sorted(found.values(),
                                   key=lambda f: [f[0][key] for key in ("process", "material", "section", "label")]):
        process, ends = row["process"], row.get("ends")
        flat = "flat" in row and process in ("laser", "waterjet", "router", "bend")
        rows.append([*_named(row["label"]), count, "Buy" if process == "bought" else "Make", PROCESSES.get(process, process),
                     row["material"], by(row["section"]) or "n/a",
                     by(row.get("flat") or row.get("size") or [row["length"]]), row.get("bends", 0 if flat else "n/a"),
                     "n/a" if ends is None else "Square" if not any(ends)  # two angles, each may be "coped"
                     else by(ends[:1]) + " and " + by(ends[1:2]) + "".join(f", {v}" for v in ends[2:]),
                     rounded(mass), rounded(mass * count if mass is not None else None)])
    bought = {}  # units: bought in one piece
    for unit, inside in units.items():
        masses = [grams(ref) for ref in inside]
        materials = {model.part(ref)["material"] for ref in inside}
        key = (re.sub(r"~\d+$", "", unit.split("/")[-1]),
               "Mixed" if len(materials) > 1 else materials.pop(),
               None if None in masses else sum(masses))
        bought[key] = bought.get(key, 0) + 1
    rows += [[*_named(name), count, "Buy", "Bought", material, "n/a", UNSAID, "n/a", "n/a", rounded(mass),
              rounded(mass * count if mass is not None else None)]
             for (name, material, mass), count in sorted(bought.items(), key=lambda item: item[0][0])]
    # shortcut: a spreadsheet may reread a number such as 00570 or 1E5; an apostrophe would become part of it,
    # so write an .xlsx if that bites
    order = listed((model.part(r) for r in refs), supplies)
    orders = [[section["vendor"], *(line[key] for key in ("part", "number", "needed", "pack", "packs", "price", "total",
                                                          "currency", "link"))]
              for section in order["vendors"] for line in section["lines"]]
    orders += [[UNSAID, name, _named(name)[0], count, UNSAID, UNSAID, UNSAID, UNSAID, "n/a", UNSAID]
               for name, count in order["without"]]
    wires = [[*(str(w[k]) for k in ("name", "gauge", "color", "start", "end")), round(w["length"])]
             for r in refs if (w := model.part(r).get("wire"))]
    return {"parts": _filled(PARTS, rows), "orders": _filled(ORDERS, orders), "wires": _filled(WIRES, wires)}


def table(model, refs, path, supplies=()):
    """The tables as one CSV file, each with its head, a blank line between them."""
    found = tables(model, refs, supplies)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerows(found["parts"])
        for extra in (found["orders"], found["wires"]):
            if len(extra) > 1:
                out.writerows([[], *extra])


SHEETS = 600  # kept answers


def age(file):
    try:
        return os.path.getmtime(file)
    except OSError:  # the history was just cleared
        return 0


def drawn(folder, item, make):
    """make(), or what it answered for the same shapes, words, and code before."""
    code = [Path(f).read_bytes() for f in sorted(Path(__file__).parent.glob("cad_*.py"))]
    key = hashlib.sha256(b"".join([json.dumps(item, sort_keys=True).encode(), *code])).hexdigest()[:32]
    place = Path(folder, "sheets")
    place.mkdir(exist_ok=True)
    file = place / f"{key}.json"
    try:
        found = json.loads(file.read_bytes())
        os.utime(file)
        return found
    except (OSError, ValueError):
        pass
    answer = make()
    write(str(file), json.dumps(answer, allow_nan=False).encode())
    for old in sorted(place.iterdir(), key=age)[:-SHEETS]:
        old.unlink(missing_ok=True)
    return answer


def drawing(model, work, path, folder, pages):
    """The sheets of a drawing as JSON for drawing.py: the assembly when there is more than one kind of part, then each
    part that is made. The answer names what could not be drawn, or not all of it, and why, and the titles of the sheets.
    `pages` gets (item, its sheets) of each made part."""
    from cad_drawing import assembly, sheets  # only drawings need it

    items, left, out = [], [], []
    whole, options = work["options"], {k: v for k, v in work["options"].items() if k != "wires"}  # only the assembly names them
    says = [{**{k: v for k, v in item.items() if k != "refs"},  # all that a sheet depends on
             "shapes": [[model.part(r)["mesh"], model.part(r)["matrix"]] for r in item["refs"][0]]} for item in work["items"]]
    for item in work["items"]:
        place = lambda ref: placement(model.part(ref)["matrix"])
        home = place(item["refs"][0][0])  # a unit is drawn, and put in its places, by its first part
        shapes = [model.raw(r).Located(home.Inverted().Multiplied(place(r))) for r in item["refs"][0]]
        items.append({**item, "shape": b.Compound.cast(shapes[0]) if len(shapes) == 1 else b.Compound([b.Shape.cast(s) for s in shapes]),
                      "places": [model.part(refs[0])["matrix"] for refs in item["refs"]]})
    if len(items) > 1:
        places = [i["places"] for i in items]
        out += drawn(folder, [says, places, whole], lambda: assembly(items, whole))
    for item, said in zip(items, says):
        if item["made"]:
            try:
                own = [[mesh, matrix if len(said["shapes"]) > 1 else 0] for mesh, matrix in said["shapes"]]
                made = drawn(folder, [{**said, "shapes": own}, options], lambda: sheets([item], options))
                out += made
                pages.append(({k: v for k, v in item.items() if k not in ("shape", "places")}, made))
            except ValueError as e:
                left.append(str(e))
    if not out:
        raise ValueError("nothing here can be drawn: " + "; ".join(left or ["it is all bought"]))
    write(path, json.dumps(out, allow_nan=False).encode())
    return (left + list(dict.fromkeys(text for sheet in out for text in sheet.get("left", []))),
            [sheet["title"] for sheet in out])


def standing(shape, limits):
    """A printed part the way it goes on the printer: its best side up, on the bed, in the middle."""
    from cad_making import upright

    shape = shape.moved(b.Plane((0, 0, 0), z_dir=tuple(upright(shape.wrapped, limits))).location.inverse())
    box = shape.bounding_box()
    return shape.moved(b.Location((-box.center().X, -box.center().Y, -box.min.Z)))


def open_points(model, pages, folder):
    """The gaps of all the drawings of an export."""
    from cad_bolts import bolts
    from cad_check import kept_answers
    from cad_gaps import gaps

    screwed = bolts(model, kept_answers(folder), 20)  # the answers are not written back: that is the check's work
    return gaps(pages, screwed["tapped"], screwed["left"] > 0)


def export(job):
    model, left, titles, pages = titled(job), [], [], []

    copies = {}  # parts that share a mesh but not a name or color need a shape each, or the file mixes them up

    def node(ref, own):
        part = model.part(ref)
        color = job["colors"].get(ref) or part["color"]
        key = part["mesh"], part["label"], color
        if key not in copies:
            copies[key] = BRepBuilderAPI_Copy(model.raw(ref)).Shape()
        shape = b.Compound.cast(copies[key] if own else copies[key].Located(placement(part["matrix"])))
        shape.label = part["label"]
        if color:
            shape.color = b.Color(color)
        return shape

    def tree(refs, own):
        if own:
            return node(refs[0], True)
        root = {}
        for ref in refs:
            branch = root
            *groups, leaf = ref.split("/")
            for group in groups:
                branch = branch.setdefault(group, {})
            branch[leaf] = ref

        def grow(label, branch):
            if isinstance(branch, str):
                return node(branch, False)
            return b.Compound(label=label, children=[grow(*item) for item in branch.items()])

        items = list(root.items())
        return grow(*items[0]) if len(items) == 1 else grow(job["name"], root)

    with captured(job["log"]):
        for item in job["files"]:
            refs, own, path, kind = item["refs"], item["own"], item["path"], item["format"]
            if kind == "step":
                b.export_step(tree(refs, own), path)
            elif kind == "glb":
                # wrapped, because export_gltf turns a root that has a place of its own in the wrong frame
                b.export_gltf(b.Compound(label=job["name"], children=[tree(refs, own)]), path, binary=True, linear_deflection=0.05, angular_deflection=0.3)
            elif kind == "dxf":
                pattern(model, refs, path)
            elif kind == "csv":
                table(model, refs, path, job["supplies"])
            elif kind == "pdf":
                lacking, named = drawing(model, item["drawing"], path, job["data"], pages)
                left, titles = left + lacking, titles + named
            else:
                shapes_ = [node(ref, own) for ref in (refs[:1] if own else refs)]
                if own and kind in ("stl", "3mf") and model.part(refs[0]).get("process") == "print":
                    shapes_ = [standing(shapes_[0], job["printer"])]
                if kind == "3mf":
                    flat = [r for r in refs if not submap(model.raw(r), Kind.TopAbs_SOLID).Extent()]
                    if flat:
                        raise ValueError(f"3MF takes solids only, and these are not: {', '.join(flat[:5])}. "
                                         "Export the other parts by ref")
                    mesher = b.Mesher()
                    mesher.add_shape(shapes_)
                    mesher.write(path)
                else:
                    whole = shapes_[0] if len(shapes_) == 1 else b.Compound(shapes_)
                    if kind == "stl":
                        b.export_stl(whole, path, tolerance=0.01, angular_tolerance=0.2)
                    else:
                        b.export_brep(whole, path)
            if not os.path.isfile(path) or not os.path.getsize(path):
                raise ValueError(f"the {kind} export wrote nothing")
    found = open_points(model, pages, job["data"]) if pages else []
    return {"left": left, "titles": titles} | ({"gaps": found} if found else {})


def cut(a, b_):
    """`a` minus `b_`, or None when the boolean fails."""
    try:
        operation = BRepAlgoAPI_Cut(a, b_)
        return operation.Shape() if operation.IsDone() else None
    except Exception:
        return None


def nothing(shape, source):
    """Is the result of a cut from `source` empty, apart from rounding slivers?"""
    if submap(source, Kind.TopAbs_SOLID).Extent():
        return sum(properties(s, BRepGProp.VolumeProperties_s)[0]
                   for s in keys(submap(shape, Kind.TopAbs_SOLID))) < 1e-6
    kind = Kind.TopAbs_FACE if submap(source, Kind.TopAbs_FACE).Extent() else Kind.TopAbs_EDGE
    return not submap(shape, kind).Extent()


def diff(job):
    new, old = Build(job["data"], job["new"]), Build(job["data"], job["old"])
    entries = [{**new.parts[r], "side": "added"} for r in job["added"]]
    entries += [{**old.parts[r], "side": "removed"} for r in job["removed"]]
    placer = Placer(job["data"])
    for ref in job["changed"]:
        after, before = new.placed(ref), old.placed(ref)
        added, removed = cut(after, before), cut(before, after)
        if added is None or removed is None:
            added, removed = after, before
        for side, shape, source, part in (("added", added, after, new.parts[ref]),
                                          ("removed", removed, before, old.parts[ref])):
            if not nothing(shape, source) and (place := placer.entry(shape)):
                entries.append({**part, **place, "side": side})
    write(os.path.join(job["data"], f"b{job['new']}", "diff.json"),
          json.dumps({"id": job["new"], "parts": entries}, allow_nan=False).encode())
    return {}
