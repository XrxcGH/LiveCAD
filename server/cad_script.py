"""Running the script or reading the file, and what it shows."""
import builtins
import contextlib
import functools
import json
import numbers
import os
import re
import sys
import tokenize
import traceback
import types

import bd_materials
import build123d as b
from bd_materials.finishes import black_oxide
from bd_materials.materials.metals import mild_steel
from bd_warehouse.fastener import SetScrew, SocketHeadCapScrew
from OCP.TopAbs import TopAbs_ShapeEnum as Kind
from OCP.TopoDS import TopoDS_Shape

from cad_materials import color_of, helped
from cad_mesh import keys, submap
from cad_motion import joints_of
from cad_processes import PROCESSES
from cad_orders import checked


@contextlib.contextmanager
def captured(path):
    """Send everything written to stdout and stderr, from Python or C, to a file."""
    log = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0))
    kept = os.dup(1), os.dup(2)
    os.dup2(log, 1)
    os.dup2(log, 2)
    os.close(log)
    try:
        yield
    finally:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(Exception):
                stream.flush()
        for number, keep in enumerate(kept, 1):
            os.dup2(keep, number)
            os.close(keep)


LIBRARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library")  # what scripts may import
SHOWN = []
REF_LIMIT = 300  # characters of a ref


def show(*objects, names=None, colors=None, **ignored):
    names = [names] if isinstance(names, str) else names or []
    colors = [colors] if isinstance(colors, str) else colors or []
    for i, thing in enumerate(objects):
        SHOWN.append((thing, names[i] if i < len(names) else None, colors[i] if i < len(colors) else None))


def show_object(obj, name=None, options=None, **more):
    SHOWN.append((obj, name, (options or {}).get("color") or more.get("color")))


class Ignore:
    """Stands for every other ocp_vscode name: any attribute or call does nothing."""

    def __call__(self, *args, **kwargs):
        return self

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self


def fake_ocp_vscode():
    SHOWN.clear()
    module = types.ModuleType("ocp_vscode")
    module.show, module.show_object, module.push_object = show, show_object, show_object
    ignored = ("show_all", "show_objects", "show_clear", "reset_show", "set_port", "set_defaults",
               "set_viewer_config", "set_colormap", "status", "Camera", "Collapse", "ColorMap", "Animation")
    for name in ignored:
        setattr(module, name, Ignore())
    module.__all__ = ["show", "show_object", "push_object", *ignored]

    def other(name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Ignore()

    module.__getattr__ = other
    sys.modules["ocp_vscode"] = module
    builtins.show, builtins.show_object = show, show_object


def as_color(value):
    if value is None:
        return None
    try:
        if isinstance(value, str):
            return b.Color(value)
        value = tuple(value)  # a build123d Color iterates but cannot be sliced
        scale = 255 if max(value[:3]) > 1 else 1
        return b.Color(*(v / scale for v in value[:3]))
    except (ValueError, TypeError, IndexError, KeyError):
        return None


TAKEN = ("process", "study", "wire", "k", "drawing")  # what extra_of takes as it stands
SAID = ("label", "material", "color", "order", "joint", "max_mass", *TAKEN)  # all that parts_of reads; a material sets the color


def said(thing):
    """What the script said on a shape or a builder itself, without what build123d has there under the same names."""
    own = vars(thing)
    found = {name: value for name in SAID if (value := own.get(name, own.get(f"_{name}"))) is not None}
    if not found.get("label"):  # empty when nobody set it
        found.pop("label", None)
    if "color" in found and (finished := own.get("_material")) and finished.pbr and stands_in(found["color"], finished):
        del found["color"]
    return found


def hand_over(builder, name, value, plain=b.Builder.__setattr__):
    """Set an attribute of a builder. What the script says on one goes to its shape at once, or as its block ends, and
    not over what the script said on the shape itself."""
    plain(builder, name, value)
    shape = getattr(builder, "_placed_obj", None)  # set as the block ends, and what .part, .sketch, and .line give after it
    if shape is None or name not in (*SAID, "_placed_obj"):
        return
    mine, given = said(builder), vars(builder).setdefault("_given", {})
    # build123d puts a label on the shape itself
    own = {n: v for n, v in said(shape).items() if v is not given.get(n) and v is not mine.get(n)}
    for n in SAID:
        if n in own:
            setattr(shape, n, own[n])  # again: a material brings its color
        elif n in mine or n in given:
            setattr(shape, n, mine.get(n))
            given[n] = said(shape).get(n)


b.Builder.__setattr__ = hand_over  # so it also holds for a builder in a loop or a function, and for copies of its shape


def shapes(thing, name, color):
    """(shape, fallback label, color) for anything that can be shown."""
    if isinstance(thing, b.Builder):
        thing = thing._output_obj()  # where the builder's plane and locations put it; _obj is at the origin
    if isinstance(thing, b.Shape):
        yield thing, name, color
    elif isinstance(thing, TopoDS_Shape):
        yield b.Compound.cast(thing), name, color
    elif isinstance(thing, dict):
        for key, item in thing.items():
            yield from shapes(item, str(key), color)
    elif isinstance(thing, (list, tuple)):
        for item in thing:
            yield from shapes(item, name, color)
    elif isinstance(getattr(thing, "wrapped", None), TopoDS_Shape):
        yield b.Compound.cast(thing.wrapped), name, color


def inside(a, other):
    """Is every piece of shape `a` also a piece of `other`?"""
    for kind in (Kind.TopAbs_SOLID, Kind.TopAbs_FACE, Kind.TopAbs_EDGE, Kind.TopAbs_VERTEX):
        pieces = submap(a, kind)
        if pieces.Extent():
            within = submap(other, kind)
            return all(within.Contains(piece) for piece in keys(pieces))
    return False


def collect(namespace):
    """The (shape, label, color) roots, by show(), then `result`, then every top-level shape."""
    variables = {name: value for name, value in namespace.items() if not name.startswith("_")}
    names = {}
    for name, value in variables.items():
        names.setdefault(id(value), name)
        if isinstance(value, b.Builder):
            names.setdefault(id(value._output_obj()), name)
    if SHOWN:
        return [(s, n or names.get(id(s)), c) for thing, name, color in SHOWN
                for s, n, c in shapes(thing, name, as_color(color))]
    if "result" in variables:
        found = list(shapes(variables["result"], "result", None))
        if found:
            return found
    found = []
    for name, value in variables.items():
        # a builder inside another has given its shape to that one already
        if isinstance(value, b.Builder) and value.builder_parent is not None and value.mode != b.Mode.PRIVATE:
            continue
        if isinstance(value, (b.Shape, b.Builder)):
            found += [(s, name, None) for s, _, _ in shapes(value, name, None) if s._wrapped is not None]
    ids = {id(s) for s, _, _ in found}
    found = [f for f in found if not any(id(node) in ids for node in f[0].path[:-1])]
    kept = []
    for i, (shape, name, color) in enumerate(found):
        if not any(j != i and inside(shape.wrapped, other.wrapped)
                   and (j < i or not inside(other.wrapped, shape.wrapped))
                   for j, (other, _, _) in enumerate(found)):
            kept.append((shape, name, color))
    return kept


def new_project(namespace):
    """The name of a project that has no parts yet: `result` is a Compound with a label and nothing in it."""
    result = namespace.get("result")
    if isinstance(result, b.Compound) and result.label and not result.children and result._wrapped is None:
        return "".join(c if c.isprintable() else "_" for c in str(result.label))[:80]
    return None


def material_of(shape):
    """(listed name, g/cm³) of a shape's material, its own or an ancestor's."""
    finished = shape.material
    if finished is None:
        return None, None
    try:
        name = bd_materials.canonical_name(finished)
    except (ValueError, TypeError):  # the script's own material
        name = getattr(finished.material, "name", "custom")
    density = finished.material.density
    return str(name).lower(), density / 1000 if density else None


CATALOG = tuple(f"bd_warehouse.{module}" for module in (  # the modules of parts that are bought
    "fastener", "bearing", "bushing", "flange", "open_builds", "o_rings", "retaining_ring", "shaft_key", "sprocket"))


def oxidize_screws():
    """Socket head and set screws are sold as alloy steel with black oxide; the library gives them zinc. A material or
    color that the script then gives a screw still wins."""
    for cls in (SocketHeadCapScrew, SetScrew):
        @functools.wraps(cls.__init__)
        def init(self, *args, _made=cls.__init__, **kwargs):
            _made(self, *args, **kwargs)
            if type(self) in (SocketHeadCapScrew, SetScrew):  # a kind of screw of its own keeps what the library says
                self.material = mild_steel(finish=black_oxide())
                self.color = b.Color("#2c2e33")  # as the window draws black oxide

        cls.__init__ = init


oxidize_screws()


def bought(shape):
    return getattr(shape, "process", None) == "bought" or type(shape).__module__ in CATALOG


NEEDED = {"study": {"fixed", "loads", "E", "nu", "yield", "density", "safety"},  # what the checks and report read
          "wire": {"name", "gauge", "color", "length", "start", "end"}}
DRAWN = {"tolerance", "finish", "fits", "threads", "datum", "notes"}  # what only the designer can say on a drawing


def fastener_of(shape):
    """What the screw check reads of a screw, a nut, or a heat-set insert of bd_warehouse, or None."""
    kinds = {cls.__name__ for cls in type(shape).__mro__ if cls.__module__ == "bd_warehouse.fastener"}
    if not kinds & {"Screw", "Nut"}:
        return None
    mine = {"kind": "screw" if "Screw" in kinds else "insert" if "HeatSetNut" in kinds else "nut",
            "d": round(shape.thread_diameter, 4), "pitch": round(shape.thread_pitch, 4)}
    if getattr(shape, "hand", "right") == "left":
        mine["hand"] = "left"
    if not shape.simple:  # a modeled thread is not checked
        return mine
    if "Screw" not in kinds:
        return mine | {"length": shape.nut_data["m"]}
    start = shape.length_offset() + shape.grip_length + shape.thread_offset  # of the thread, from the head down
    mine |= {"length": shape.length, "thread": [round(start, 4), round(start + shape.thread_length, 4)]}
    return mine | {key: True for key, name in (("set", "SetScrew"), ("shoulder", "ShoulderScrew")) if name in kinds}


def order_of(shape):
    """part.order as the script set it. build123d gives shapes a number of this name, for its own sorting."""
    order = vars(shape).get("order")
    return None if isinstance(order, (int, float)) else order


def extra_of(shape, ref, inside=False):
    """What the script says about how a part is made and loaded; see Making in docs/protocol.md."""
    extra = {key: value for key in TAKEN
             if (value := getattr(shape, key, None)) is not None and not callable(value)}  # every Shape has a wire()
    if bought(shape):
        extra.setdefault("process", "bought")
    if fastener := fastener_of(shape):
        extra["fastener"] = fastener
    if extra.get("process") == "gear" and getattr(shape, "rack", None) is False:  # what library/gears.py says of its teeth
        extra["gear"] = {n: getattr(shape, n) for n in ("teeth", "module", "pressure_angle", "shift", "helix", "backlash")}
    if (order := order_of(shape)) is not None:
        extra["order"] = checked(order, ref)
        if extra.get("process") != "bought" and not inside and "stock" not in extra["order"]:
            raise ValueError(f'{ref} has an order but is not bought. Set part.process = "bought", give the "stock" and '
                             '"cut" of its material, or take the order away.')
    for key, needed in NEEDED.items():
        if key in extra and not (isinstance(extra[key], dict) and needed <= extra[key].keys()):
            raise ValueError(f"{ref} has a {key} that lacks some of {', '.join(sorted(needed))}. "
                             f"Make it with {'strength.study' if key == 'study' else 'wiring.wire'}().")
    notes = extra.get("drawing", {})
    if not isinstance(notes, dict) or not notes.keys() <= DRAWN:
        raise ValueError(f"{ref} has a drawing that is not a dict of {', '.join(sorted(DRAWN))}.")
    for key in ("threads", "fits"):  # the check and the drawing go through them
        if not isinstance(notes.get(key), (list, tuple, type(None))):
            raise ValueError(f"{ref} has a drawing whose {key} is not a list.")
    module, threads = type(shape).__module__, {}  # the diameters at which it is meant to reach into another part
    if fastener:  # the screws, nuts, and inserts that the screw check reads; a washer has no thread
        threads = {fastener["d"]: shape.thread_size}
        if fastener["kind"] == "insert":
            threads[shape.nut_diameter] = "Knurl"
    elif module == "bd_warehouse.retaining_ring" and hasattr(shape, "ring_dict"):  # drawn as it is before it is fitted
        threads = {shape.ring_dict["d2"]: "Groove"}
    if threads:
        extra["drawing"] = {"threads": [{"diameter": d, "text": text} for d, text in threads.items()], **notes}
    if extra.get("process", "wire") not in (*PROCESSES, "wire"):
        raise ValueError(f"{ref} has the process {extra['process']!r}. Use one of: {', '.join(PROCESSES)}, wire.")
    try:
        json.dumps(extra, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{ref} has a study, wire, or drawing that cannot be kept: {e}") from None
    return extra


def stands_in(color, finished):
    """Is this the color that the material gave the shape?"""
    return all(abs(x - y) < 1e-3 for x, y in zip(tuple(color)[:3], finished.pbr.interpolate_color()[:3]))


def shown_color(shape, name, color):
    """The color to show. A plain material gives the shape its catalog color, which is only a stand-in."""
    finished = shape.material
    if color is None or finished is None or finished.finish or finished.color or not finished.pbr:
        return color
    return color_of(name) or color if stands_in(color, finished) else color


def in_ref(label):
    """A label as it stands in a ref. A name from a file reaches Claude: no line breaks of any kind, and no essay."""
    return "".join(c if c.isprintable() else "_" for c in str(label))[:80].replace("/", "_").replace("#", "_")


def called(path, label):
    """Is a part or an assembly of this path called so? One that is there more than once is, each time."""
    return any(f"/{name}/" in f"/{p}/" for p in (path, re.sub(r"~\d+(?=/|$)", "", path)) for name in (label, in_ref(label)))


def parts_of(roots):
    """Walk the trees. Returns (ref, label, color, material, shape in global position, extra) per part, the joints, the
    mass limits, and what library/require.py asks for, each with the refs of its parts."""
    used, given, parts, joints, limits, paths, required = set(), set(), [], [], [], [], []

    def walk(shape, parent, fallback, color, forced, unit=None, carrier=None, sold=None, counts=(), kit=False, threaded=None,
             needs=()):
        label = in_ref(shape.label or fallback or "part")
        ref = base = parent + label
        n = 1
        while ref in used:
            n += 1
            ref = f"{base}~{n}"
        used.add(ref)
        # kit: in an assembly of open_builds that the script did not call bought itself. A process or an order that it sets
        # on a child there makes that a piece of its own, which is still bought when it has no process.
        own = getattr(shape, "process", None)
        if kit and (own is not None or order_of(shape) is not None):
            unit, sold, kit = None, None, own is None
        if unit is not None and sold is None and order_of(shape) is not None:
            raise ValueError(f"{ref} has an order but is inside {unit}, which comes in one piece. "
                             "Put the order on that assembly.")
        color = forced or (shape.color if shape.color is not None else color)
        if isinstance(getattr(shape, "joint", None), dict):  # see library/motion.py
            carrier = len(joints)
            trsf = shape.global_location.wrapped.Transformation()
            joints.append((ref, shape.joint, [[trsf.Value(row, column) for column in range(1, 5)] for row in range(1, 4)]))
        wanted = list(getattr(shape, "_required", ()))
        if (most := getattr(shape, "max_mass", None)) is not None:
            if isinstance(most, bool) or not isinstance(most, numbers.Real) or not 0 < most < 1e30:
                raise ValueError(f"{ref} has a max_mass of {most!r:.40}. Write its limit in kg, "
                                 "a number above 0, such as part.max_mass = 2.5.")
            counts = (*counts, len(limits))  # by index: a part's ref may be shortened
            limits.append({"ref": ref, "max": round(float(most) * 1000, 6)})
            if named := next((one for one in reversed(wanted) if one.get("mass") == most), None):
                limits[-1]["name"] = named["name"]
                wanted.remove(named)
        for one in wanted:
            needs = (*needs, len(required))
            required.append({**one, "ref": ref, "refs": []})
        if shape.children:
            outermost = unit is None and (kit or bought(shape))
            if outermost:
                unit = ref  # it comes as one piece, whatever it is drawn of
                kit = kit or own is None and type(shape).__module__ == "bd_warehouse.open_builds"
            if (order := order_of(shape)) is not None:
                if unit is None:
                    raise ValueError(f'{ref} has an order but is not bought. Set its process to "bought", '
                                     "or put the order on each part in it that is bought or cut from stock.")
                if outermost:
                    sold = checked(order, ref)
            modeled = fastener_of(shape)  # with a modeled thread it is a body and a thread: the body stands for it
            first = len(parts)
            for i, child in enumerate(shape.children):
                walk(child, ref + "/", None, color, forced, unit, carrier, sold, counts, kit, None if i else modeled, needs)
            if type(shape).__name__ == "StepperMotor":  # its shaft is drawn into its body, which has no bore for it
                for *_, extra in parts[first:]:
                    extra["drawn"] = ref
        elif shape._wrapped is not None and not shape.wrapped.IsNull():
            placed = shape.wrapped.Located(shape.global_location.wrapped)
            material = material_of(shape)
            # nested levels add up to a text of any length: keep the last ones
            short, n = ref, 1
            while len(short) > REF_LIMIT and "/" in short:
                short = short.split("/", 1)[1]
            base = short
            while short in given:
                n += 1
                short = f"{base}~{n}"
            given.add(short)
            extra = extra_of(shape, short, kit or unit is not None)
            if kit:
                extra.setdefault("process", "bought")
            if threaded:
                extra["fastener"] = threaded
            if unit and short == ref:
                extra |= {"process": "bought", "unit": unit, **({"kit": True} if kit else {})}
                extra.pop("order", None)  # what comes in one piece is ordered as one
                if sold:
                    extra["order"] = sold
            # for the window: whether the script chose the color (else it is the material's, which the window knows
            # better), and whether the part is out of a library of bought parts
            own_material = shape.material
            if color is not None:
                extra["painted"] = not (own_material is not None and own_material.pbr and not own_material.finish
                                        and not own_material.color and stands_in(color, own_material))
            if type(shape).__module__ in CATALOG:
                extra["catalog"] = True
            if carrier is not None:
                extra["joint"] = carrier
            if counts:
                extra["limits"] = list(counts)
            for i in needs:
                required[i]["refs"].append(short)
            paths.append(ref)
            parts.append((short, label, shown_color(shape, material[0], color), material, placed, extra))

    # a color given to show() wins over the shapes' own, as in ocp_vscode
    for shape, name, color in roots:
        walk(shape, "", name, None, color)
    joints = joints_of(joints, required)
    for *_, extra in parts:
        if "joint" in extra:
            extra["joint"] = joints[extra["joint"]]["name"]
    for one in required:
        if "to" in one:
            one["others"] = [part[0] for part, path in zip(parts, paths) if called(path, one["to"])]
    return parts, joints, limits, required


class Empty(Exception):
    def __str__(self):
        return ("The script produced no shapes. Call show(...), set `result`, "
                "or keep a shape in a top-level variable.")


def local(path, folder):
    if path.startswith("<"):  # generated code, such as a dataclass's "<string>"
        return False
    path = os.path.normcase(os.path.abspath(path))
    return path.startswith(os.path.normcase(folder) + os.sep) and "site-packages" not in path


def described(error, folder):
    frames = traceback.extract_tb(error.__traceback__)
    mine = [f for f in frames if local(f.filename, folder)]
    where = (mine[-1].filename, mine[-1].lineno) if mine else (None, None)
    message = helped(f"{type(error).__name__}: {error}")
    if isinstance(error, SyntaxError) and error.filename and local(error.filename, folder):
        where, message = (error.filename, error.lineno), f"{type(error).__name__}: {error.msg}"
    if isinstance(error, Empty):
        where, message, mine = (None, None), str(error), []
    # their own lines, and the last one inside a library: what lies between tells nobody anything
    text = "".join(traceback.format_list(mine + ([] if frames[-1:] == mine[-1:] else frames[-1:]) if mine else frames)
                   + traceback.format_exception_only(error))
    files = [f.filename for f in mine] + ([where[0]] if where[0] else [])
    return {"message": message, "file": where[0], "line": where[1], "traceback": text[-6000:]}, files


def run_script(path):
    fake_ocp_vscode()
    folder = os.path.dirname(path)
    os.chdir(folder)
    sys.path[0] = folder
    sys.path.append(LIBRARY)  # last, so that the person's own module of that name wins
    sys.argv = [path]
    main = types.ModuleType("__main__")
    main.__file__ = path
    sys.modules["__main__"] = main
    with tokenize.open(path) as f:
        source = f.read()
    try:
        exec(compile(source, path, "exec"), main.__dict__)
    except SystemExit as e:
        if e.code not in (None, 0):
            raise
    return main.__dict__


def imported(before):
    """Files of the local modules the script imported, so the server can watch them."""
    installed = tuple(os.path.normcase(p) + os.sep for p in {sys.prefix, sys.base_prefix, LIBRARY})
    for name in set(sys.modules) - before:
        file = getattr(sys.modules.get(name), "__file__", None)
        if file and os.path.isfile(file):
            file = os.path.abspath(file)
            if not os.path.normcase(file).startswith(installed) and "site-packages" not in file:
                yield file
