"""Keep a part until its own source changes, so that editing one plate does not rebuild a whole machine.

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
"""
import ast
import builtins
import contextlib
import dataclasses
import dis
import enum
import functools
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import sys
import time
import types
from collections import OrderedDict

import numpy as np
from build123d import Axis, Color, Location, Plane, Shape, Vector
from build123d.build_common import _get_build_scope
from build123d.topology import Joint, downcast
from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Iterator, TopoDS_Shape

MEMORY_LIMIT = 3000
DISK_LIMIT = 2_000_000_000
MAGIC = b"livecad-kept-5\n"

LIBRARY = os.path.normcase(os.path.dirname(os.path.abspath(__file__))) + os.sep
INSTALLED = tuple(os.path.normcase(os.path.abspath(p)) + os.sep for p in {sys.prefix, sys.base_prefix})
CAD = ("build123d", "bd_warehouse", "bd_materials")
# Names that reach values the key cannot see, or that show a part, which a kept call would not do again.
HIDDEN = {"globals", "eval", "exec", "__import__", "import_module", "show", "show_object", "from_run"}
ATOMS = (type(None), bool, int, float, complex, str, bytes, range, slice, type(...))

# on sys, because a worker imports this module again for the next build
_memory, _shapes = sys.__dict__.setdefault("_live_cad_kept", (OrderedDict(), OrderedDict()))
_told, _codes, _modules = set(), {}, {}


class Unkeyable(Exception):
    """Something cannot be compared between builds, or cannot be copied. The argument names it."""


# ---------- where code comes from ----------

@functools.lru_cache(maxsize=4096)
def origin(path):
    """"installed", "library" or "mine", for the file that code comes from."""
    if path.startswith("<"):  # "<frozen ...>", or generated code such as a dataclass's "<string>"
        return "installed" if path.startswith("<frozen") else "mine"
    path = os.path.normcase(os.path.abspath(path))
    if path.startswith(INSTALLED) or "site-packages" in path:
        return "installed"
    return "library" if path.startswith(LIBRARY) else "mine"


@functools.lru_cache(maxsize=None)
def version(name):
    top = (name or "builtins").split(".")[0]
    if top in sys.stdlib_module_names or top == "builtins":
        return sys.version
    # Asking which package a module comes from reads all of them, which takes seconds: the last resort.
    with contextlib.suppress(importlib.metadata.PackageNotFoundError):
        return importlib.metadata.version(top)
    return getattr(sys.modules.get(top), "__version__", None) or ",".join(map(importlib.metadata.version, owners().get(top, ()))) or sys.version


owners = functools.cache(importlib.metadata.packages_distributions)


def file_digest(path, name, seen):
    """Of a source file of the person or of library/, and of the ones it imports."""
    seen.add(path)
    with open(path, "rb") as f:
        source = f.read()
    h = hashlib.sha256(source)
    package = name if os.path.basename(path).startswith("__init__.") else name.rpartition(".")[0]
    for node in ast.walk(ast.parse(source)) if path.endswith(".py") else ():
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            base = importlib.util.resolve_name(base, package) if node.level else base
            names = [base] + [f"{base}.{alias.name}" for alias in node.names]
        else:
            continue
        for each in names:
            if each.split(".")[0] in sys.stdlib_module_names:
                continue
            try:  # finds it without running it
                module = sys.modules.get(each)
                file = module.__file__ if module else importlib.util.find_spec(each).origin
            except (ImportError, AttributeError, ValueError):
                continue  # a name in a module, not a module
            if file and os.path.isfile(file) and origin(file) != "installed" and os.path.abspath(file) not in seen:
                h.update(each.encode() + file_digest(os.path.abspath(file), each, seen))
    return h.digest()


def code_info(code):
    """(digest, global names, all names, imports, writes a global) of a code object and those inside it."""
    if id(code) in _codes:
        return _codes[id(code)][1]
    parts = [code.co_qualname, code.co_argcount, code.co_posonlyargcount, code.co_kwonlyargcount, code.co_flags,
             code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars, code.co_code.hex(),
             code.co_exceptiontable.hex()]
    used, names, imports, writes = set(), set(code.co_names), set(), False
    steps = list(dis.get_instructions(code))
    for i, step in enumerate(steps):
        if step.opname in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS"):
            used.add(step.argval)
        elif step.opname in ("STORE_GLOBAL", "DELETE_GLOBAL"):
            writes = True
        elif step.opname == "IMPORT_NAME":
            imports.add((step.argval, steps[i - 2].argval or 0, tuple(steps[i - 1].argval or ())))
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            digest, more_used, more_names, more_imports, more_writes = code_info(const)
            parts.append(digest)
            used, names, imports = used | more_used, names | more_names, imports | more_imports
            writes |= more_writes
        else:
            parts.append(Tree().walk(const))
    info = hashlib.sha256(json.dumps(parts).encode()).hexdigest(), used, names, imports, writes
    _codes[id(code)] = code, info  # holds the code, so that no other gets its id
    return info


# ---------- geometry ----------

def placement(location):
    t = location.Transformation()
    return tuple(t.Value(r, c) for r in range(1, 4) for c in range(1, 5))


def bare(shape):
    """The shape without its place and direction: what copies of it share."""
    return shape.Located(TopLoc_Location()).Oriented(TopAbs_Orientation.TopAbs_FORWARD)


def geometry(shape):
    """What identifies a TopoDS_Shape: the key of the kept call that made it, or else all of its bytes."""
    base = bare(shape)
    known = _shapes.get(hash(base))
    if known and known[0].IsPartner(base):
        token = known[1]
    else:
        # Without triangles, so that showing a part does not change its key, unless a mesh is all there is.
        out, meshed, faces = io.BytesIO(), False, TopExp_Explorer(base, TopAbs_ShapeEnum.TopAbs_FACE)
        while faces.More() and not meshed:
            meshed = BRep_Tool.Surface_s(TopoDS.Face(faces.Current())) is None
            faces.Next()
        BinTools.Write_s(base, out, meshed, False, BinTools_FormatVersion.BinTools_FormatVersion_CURRENT)
        token = hashlib.sha256(out.getvalue()).hexdigest()
    return [token, int(shape.Orientation().value), placement(shape.Location())]


def plain(x):
    """The numbers of a Vector, Location, Plane, Axis or Color."""
    if isinstance(x, Vector):
        return x.X, x.Y, x.Z
    if isinstance(x, Location):
        return tuple(x.position), tuple(x.orientation)
    if isinstance(x, Plane):
        return plain(x.origin), plain(x.x_dir), plain(x.z_dir)
    if isinstance(x, Axis):
        return plain(x.position), plain(x.direction)
    return tuple(x)


# ---------- values as a tree of plain JSON ----------

VALUES = (Vector, Location, Plane, Axis, Color)


@functools.lru_cache(maxsize=None)
def cad_class(path):
    """The class named "module:name", only from the CAD packages and only a kind that a result holds."""
    module, name = path.split(":")
    if module.split(".")[0] in CAD:
        cls = getattr(importlib.import_module(module), name, None)
        if isinstance(cls, type) and cls.__module__.split(".")[0] in CAD and (
                issubclass(cls, (Shape, Joint, enum.Enum, *VALUES)) or module.startswith("bd_materials.")):
            return cls
    raise Unkeyable(f"a result of type {path}")


def own(cls):
    """Whether all of an object's state is in its __dict__: the person's class, with nothing from C below."""
    files = [getattr(sys.modules.get(c.__module__), "__file__", None) for c in cls.__mro__[:-1]]
    return all(files) and all(origin(f) == "mine" for f in files) and not any(
        "__slots__" in c.__dict__ for c in cls.__mro__[:-1])


class Tree:
    """A value as lists and atoms. For a key it follows everything the value leads to and only has to differ
    when the value does. For a result (`shapes` is a list) it holds what `decode` needs to make a copy."""

    def __init__(self, shapes=None):
        self.shapes, self.memo, self.alive, self.name = shapes, {}, [], None

    def named(self, name, value, attrs=()):
        outer, self.name = self.name, name
        node = [name, self.walk(value, attrs)]
        self.name = outer
        return node

    def number(self, x):
        self.memo[id(x)] = len(self.memo)
        self.alive.append(x)  # so that no later object gets the same id

    def kind(self, cls):
        if self.shapes is None:
            return self.walk(cls)
        path = f"{cls.__module__}:{cls.__qualname__}"
        cad_class(path)
        return path

    def walk(self, x, attrs=()):
        """attrs: the names the code uses, to see what a script changed in a module after importing it."""
        cls, key = type(x), self.shapes is None
        if x is None or cls in (bool, int, float, str):
            return x
        if isinstance(x, float) and not key:
            return float(x)
        if isinstance(x, types.ModuleType) and key:
            return self.module(x, attrs)
        if isinstance(x, TopoDS_Shape):
            if x.IsNull():
                return ["w", None]
            if key:
                return ["w", geometry(x)]
            self.shapes.append(downcast(x.Located(x.Location())))
            return ["w", len(self.shapes) - 1]
        if id(x) in self.memo:
            return ["@", self.memo[id(x)]]
        if cls is tuple:
            return ["t", [self.walk(v, attrs) for v in x]]
        if isinstance(x, enum.Enum):
            return ["e", self.kind(cls), x._name_, repr(x._value_)]
        if isinstance(x, VALUES):
            return ["v", self.kind(cls), plain(x)]
        if isinstance(x, tuple) and hasattr(x, "_fields"):
            return ["n", self.kind(cls), [self.walk(v, attrs) for v in x]]
        if cls is list:
            self.number(x)
            return ["l", [self.walk(v, attrs) for v in x]]
        if cls in (dict, OrderedDict) or key and cls is types.MappingProxyType:
            self.number(x)
            return ["d", [[self.walk(k), self.walk(v, attrs)] for k, v in x.items()]]
        if key and isinstance(x, Shape) and x.__dict__.get("_NodeMixin__parent") is not None \
                and id(x.root) not in self.memo:
            return [self.walk(x.root), self.walk(x)]  # its place and looks come from the tree it is in
        if isinstance(x, (Shape, Joint)) or cls.__module__.startswith("bd_materials.") or key and hasattr(
                x, "__dict__") and (dataclasses.is_dataclass(x) and not isinstance(x, type)
                                    or cls is types.SimpleNamespace or own(cls)):
            self.number(x)
            path = self.kind(cls)
            # the history refers to the shapes the part was made from, and decode sets the parent again
            return ["o", path, {name: None if name == "_history" else self.named(name, value, attrs)[1]
                                for name, value in vars(x).items() if name != "_NodeMixin__parent"}]
        if not key:
            raise Unkeyable(f"a result of type {cls.__name__}")
        return self.code(x, attrs)

    # ----- what only a key holds -----

    def code(self, x, attrs):
        cls = type(x)
        if cls in (complex, bytes, range, slice, type(...)):
            return [cls.__name__, repr(x)]
        if cls in (set, frozenset):  # their order differs from run to run
            return [cls.__name__, sorted(json.dumps(Tree().named(self.name, v)) for v in x)]
        if isinstance(x, (np.ndarray, np.generic)) and not x.dtype.hasobject:
            return ["numpy", cls.__name__, repr(x.dtype.descr), x.shape, hashlib.sha256(x.tobytes()).hexdigest()]
        self.number(x)
        if isinstance(x, types.FunctionType):
            return self.function(x)
        if isinstance(x, type):
            return self.class_(x)
        if isinstance(x, types.MethodType):
            return ["method", self.walk(x.__func__), self.walk(x.__self__)]
        if isinstance(x, (types.BuiltinFunctionType, types.MethodDescriptorType, types.WrapperDescriptorType,
                          types.ClassMethodDescriptorType, np.ufunc)):
            owner = getattr(x, "__self__", None)
            if isinstance(owner, types.ModuleType):
                owner = None  # else what a method is bound to decides what it returns
            module = getattr(x, "__module__", None) or getattr(getattr(x, "__objclass__", None), "__module__", None)
            return ["builtin", self.walk(owner), module, getattr(x, "__qualname__", x.__name__), version(module)]
        if isinstance(x, (staticmethod, classmethod)):
            return [cls.__name__, self.walk(x.__func__)]
        if isinstance(x, property):
            return ["property", self.walk(x.fget), self.walk(x.fset), self.walk(x.fdel)]
        if isinstance(x, functools.cached_property):
            return ["cached", self.walk(x.func)]
        if callable(x) and hasattr(x, "__wrapped__"):  # functools.cache and the like
            return ["wrapped", self.walk(x.__wrapped__)]
        raise Unkeyable(f"{self.name or 'a value'} ({cls.__name__})")

    def module(self, module, attrs):
        name, file = module.__name__, getattr(module, "__file__", None)
        if file is None and name.split(".")[0] not in sys.stdlib_module_names | set(sys.builtin_module_names):
            raise Unkeyable(f"{name} (a module without a file)")
        if file is None or origin(file) == "installed":
            return ["module", name, version(name)]
        if module not in _modules:
            _modules[module] = file_digest(os.path.abspath(file), name, set()).hex()
        changed = []  # what the script set in the module after importing it
        for attr in sorted(attrs):
            if attr in module.__dict__ and (id(module), attr) not in self.memo:
                self.memo[id(module), attr] = len(self.memo)
                changed.append(self.named(f"{name}.{attr}", module.__dict__[attr], attrs))
        return ["module", name, _modules[module], changed]

    def function(self, f):
        if "__kept__" in f.__dict__:
            return self.walk(f.__kept__)
        code = f.__code__
        where = origin(code.co_filename)
        digest, used, names, imports, writes = code_info(code)
        node = ["function", where, f.__qualname__]
        if where == "installed":
            found = sys.modules.get(f.__module__)
            for part in f.__qualname__.split("."):
                found = getattr(found, part, None)
            node += [f.__module__, version(f.__module__)]
            if found is f:
                return node
        elif where == "library":
            node.append(file_digest(os.path.abspath(code.co_filename), f.__module__, set()).hex())
        else:
            node.append(digest)
        node += [self.named("defaults", f.__defaults__), self.named("keyword defaults", f.__kwdefaults__)]
        for name, cell in zip(code.co_freevars, f.__closure__ or ()):
            try:
                node.append(self.named(name, cell.cell_contents, names))
            except ValueError:  # an empty cell
                node.append(name)
        if where != "mine":
            return node
        if writes:
            raise Unkeyable(f"{f.__qualname__} (it changes a global)")
        if HIDDEN & names:
            raise Unkeyable(f"{min(HIDDEN & names)} (what it does cannot be checked)")
        node += [self.named(name, value) for name, value in f.__dict__.items() if name != "__wrapped__"]
        for name in sorted(used):
            scope = f.__globals__ if name in f.__globals__ else vars(builtins)
            node.append(self.named(name, scope[name], names) if name in scope else ["missing", name])
        for name, level, fromlist in sorted(imports, key=repr):
            if level:
                name = importlib.util.resolve_name("." * level + name, f.__globals__.get("__package__"))
            module = importlib.import_module(name)  # as the function itself would
            node.append(self.module(module, names | set(fromlist)))
            node += [self.module(getattr(module, item), names) for item in fromlist
                     if isinstance(getattr(module, item, None), types.ModuleType)]
        return node

    def class_(self, cls):
        module = sys.modules.get(cls.__module__)
        file = getattr(module, "__file__", None)
        where = origin(file) if file else "mine" if cls.__module__ == "__main__" else "installed"
        node = ["class", cls.__module__ if where != "mine" else "", cls.__qualname__]
        if where == "installed":
            return node + [version(cls.__module__)]
        if where == "library":
            return node + [self.module(module, ())]
        node += [self.walk(base) for base in cls.__bases__]
        members = cls.__dict__.items()
        skip = {"__dict__", "__weakref__", "__module__", "__firstlineno__", "__static_attributes__",
                "__annotations__", "__annotate__", "__annotate_func__", "__annotations_cache__",
                "__dataclass_fields__", "__dataclass_params__", "_abc_impl", "__parameters__"}
        if issubclass(cls, enum.Enum):  # the values and the methods, not the machinery
            node.append(repr([(n, m._value_) for n, m in cls.__members__.items()]))
            members = [(n, v) for n, v in members
                       if isinstance(v, (types.FunctionType, property, classmethod, staticmethod))]
        if issubclass(cls, tuple):
            skip |= {"__new__", "_make", "_replace", "_asdict", "__getnewargs__"}
        for f in cls.__dict__.get("__dataclass_fields__", {}).values():
            node += [self.named(f.name, value) for value in (f.default, f.default_factory)
                     if value is not dataclasses.MISSING]
        for name, value in members:
            generated = getattr(getattr(value, "__code__", None), "co_filename", "") == "<string>"
            if name not in skip and not generated and type(value).__name__ not in (
                    "member_descriptor", "getset_descriptor", "_tuplegetter"):
                node.append(self.named(f"{cls.__qualname__}.{name}", value))
        return node


def key_of(function, args, kwargs):
    tree = Tree()
    node = [MAGIC.decode(), sys.version, [version(p) for p in (*CAD, "OCP")],
            tree.named(getattr(function, "__qualname__", "the function"), function)]
    node += [tree.named(f"argument {name}", value) for name, value in (*enumerate(args, 1), *kwargs.items())]
    return hashlib.sha256(json.dumps(node).encode()).hexdigest()


def encode(result):
    """(tree, shapes). Raises Unkeyable for what cannot be copied exactly."""
    shapes = []
    return Tree(shapes).walk(result), shapes


def decode(tree, shapes):
    """A new copy each time, which shares the geometry: moving or relabeling it leaves the kept one as it was."""
    made = []

    def walk(node):
        if not isinstance(node, list):
            return node
        tag, head = node[0], node[1]
        if tag == "@":
            return made[head]
        if tag == "t":
            return tuple(walk(v) for v in head)
        if tag == "w":
            return None if head is None else downcast(shapes[head].Located(shapes[head].Location()))
        if tag == "l":
            made.append(out := [])
            out.extend(walk(v) for v in head)
            return out
        if tag == "d":
            made.append(out := {})
            for key, value in head:
                out[walk(key)] = walk(value)
            return out
        cls = cad_class(head)
        if tag == "e":
            return cls[node[2]]
        if tag == "n":
            return tuple.__new__(cls, [walk(v) for v in node[2]])
        if tag == "v":
            out = next(c for c in VALUES if issubclass(cls, c))(*node[2])
            out.__class__ = cls  # Rotation, Pos
            return out
        made.append(out := cls.__new__(cls))
        for name, value in node[2].items():
            out.__dict__[name] = walk(value)
        for one in out.__dict__.get("_required", ()):  # as if require was called again, which notes the name
            sys.__dict__.setdefault("_live_cad_required", {})[one["name"]] = None
        for child in out.__dict__.get("_NodeMixin__children", ()):
            child.__dict__["_NodeMixin__parent"] = out
        return out

    return walk(tree)


# ---------- memory and disk ----------

def noting():
    """(noted, remember) of server/cad_steps.py while a build notes how its parts are made: what is not made again
    then still shows how it was made."""
    return sys.__dict__.get("_live_cad_history")


def recall(shapes, history):
    if hook := noting():
        for shape, states in zip(shapes, history):
            hook[1](shape, states)


def store(key, tree, shapes, history):
    _memory[key] = [tree, shapes, time.time(), history]
    while len(_memory) > MEMORY_LIMIT:
        _memory.popitem(last=False)
    for i, shape in enumerate(shapes):  # so that passing it to a kept function need not read it byte by byte
        base = bare(shape)
        known = _shapes.get(hash(base))
        if not known or not known[0].IsPartner(base):
            _shapes[hash(base)] = base, f"{key}/{i}"
    while len(_shapes) > 50_000:
        _shapes.popitem(last=False)


def folder():
    return os.environ.get("LIVE_CAD_KEEP")


def path_of(key):
    return os.path.join(folder(), key + ".kept")


def touch(key):
    """So that the file does not look unused."""
    if folder():
        with contextlib.suppress(OSError):
            os.utime(path_of(key))


def save(key, tree, shapes, history):
    if not folder():
        return
    # one compound holds all shapes, so that what they share is written once and stays shared
    builder, together, out = BRep_Builder(), TopoDS_Compound(), io.BytesIO()
    builder.MakeCompound(together)
    for shape in (*shapes, *(state for states in history for state in states)):
        builder.Add(together, shape)
    BinTools.Write_s(together, out)
    text = json.dumps([tree, [len(states) for states in history]]).encode()
    data = b"%d\n" % len(text) + text + out.getvalue()
    os.makedirs(folder(), exist_ok=True)
    temporary = f"{path_of(key)}.{os.getpid()}.tmp"
    with open(temporary, "wb") as f:
        f.write(MAGIC + hashlib.sha256(key.encode() + data).digest() + data)
    os.replace(temporary, path_of(key))
    trim()


def trim():
    """Delete the longest unused files until the folder is under its limit."""
    files = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(folder())
             if e.name.endswith((".kept", ".tmp"))]
    total = sum(size for _, size, _ in files)
    for _, size, path in sorted(files):
        if total <= DISK_LIMIT:
            break
        with contextlib.suppress(OSError):
            os.remove(path)
            total -= size


def load(key):
    """(result,) from disk, or None. Reading runs no code: JSON, shape data, and classes of the CAD packages."""
    if not folder():
        return None
    try:
        with open(path_of(key), "rb") as f:
            content = f.read()
        head = len(MAGIC)
        data = content[head + 32:]
        if content[:head] != MAGIC or content[head:head + 32] != hashlib.sha256(key.encode() + data).digest():
            return None
        length, rest = data.split(b"\n", 1)
        together, shapes = TopoDS_Shape(), []
        BinTools.Read_s(together, io.BytesIO(rest[int(length):]))
        each = TopoDS_Iterator(together)
        while each.More():
            shapes.append(downcast(each.Value()))
            each.Next()
        tree, counts = json.loads(rest[:int(length)])
        first = len(shapes) - sum(counts)
        shapes, states = shapes[:first], iter(shapes[first:])
        history = [[next(states) for _ in range(count)] for count in counts]
        result = decode(tree, shapes)
        store(key, tree, shapes, history)
        recall(shapes, history)
        touch(key)
        return (result,)
    except Exception:  # missing, damaged or foreign: build it anew
        return None


# ---------- the decorator ----------

def noted(pair):
    """The result of a kept (result, names that `require` was called with); the names are noted again."""
    result, names = pair
    sys.__dict__.setdefault("_live_cad_required", {}).update(dict.fromkeys(names))
    return result

def tell(function, reason):
    name = getattr(function, "__qualname__", "a function")
    if (name, reason) not in _told:
        _told.add((name, reason))
        print(f"keep: {name} is built every time, because {reason} cannot be kept; pass plain values instead.")


def described(error):
    return error.args[0] if isinstance(error, Unkeyable) else f"something in it ({type(error).__name__}: {error})"


def kept(function):
    """Call `function` again only when something it depends on has changed. See the module's docstring."""

    @functools.wraps(function, updated=())
    def call(*args, **kwargs):
        if sys.__dict__.get("_live_cad_again"):  # the worker watches how each part is made: nothing kept is used
            return function(*args, **kwargs)
        key = None
        if _get_build_scope() is not None:  # it would add to the builder, which a kept result cannot
            tell(function, "a call inside a BuildPart, BuildSketch, BuildLine or Locations block")
        else:
            try:
                key = key_of(function, args, kwargs)
            except Exception as error:
                tell(function, described(error))
        if key is None:
            return function(*args, **kwargs)
        entry = _memory.get(key)
        if entry:
            _memory.move_to_end(key)
            if time.time() - entry[2] > 3600:
                entry[2] = time.time()
                touch(key)
            recall(entry[1], entry[3])
            return noted(decode(entry[0], entry[1]))
        found = load(key)
        if found:
            return noted(found[0])
        # a requirement that a later cut loses is on no shape of the result, so the names are kept beside it
        asked = sys.__dict__.setdefault("_live_cad_required", {})
        had = dict(asked)
        asked.clear()
        try:
            result = function(*args, **kwargs)
        finally:
            names = list(asked)
            asked.clear()
            asked.update(had | dict.fromkeys(names))
        try:
            tree, shapes = encode((result, names))
            copy = noted(decode(tree, shapes))
        except Exception as error:
            tell(function, described(error))
            return result
        hook = noting()
        history = [hook[0](shape) for shape in shapes] if hook else []
        store(key, tree, shapes, history)
        try:
            save(key, tree, shapes, history)
        except Exception as error:
            tell(function, f"on disk, its result ({type(error).__name__}: {error})")
        return copy

    call.__kept__ = function
    return call
