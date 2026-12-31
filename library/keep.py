"""Keep a part until its own source changes, so that editing one plate does not rebuild a whole machine.

    from keep import kept

    @kept
    def side_plate(width, rib):
        ...
        return part

    screw = kept(lambda size, length: SocketHeadCapScrew(size, length))

A call returns the kept result while its code, the globals it uses, the modules it imports and its arguments
are unchanged. A kept function must depend on nothing else: what it reads from a file, the clock or a random
number is not noticed. What it does besides returning (printing, appending to a list) does not happen again.
Results stay in memory and, when LIVE_CAD_KEEP names a folder, on disk.
"""
import ast
import builtins
import contextlib
import copy
import dataclasses
import datetime
import decimal
import dis
import enum
import fractions
import functools
import hashlib
import importlib.metadata
import importlib.util
import io
import os
import pathlib
import pickle
import re
import sys
import time
import types
import weakref
from collections import OrderedDict

import numpy as np
from build123d import Axis, Color, Location, Plane, Shape, Vector
from build123d.build_common import _get_build_scope
from build123d.topology import Joint, downcast
from OCP.BinTools import BinTools, BinTools_FormatVersion
from OCP.gp import gp_Trsf
from OCP.TopAbs import TopAbs_Orientation
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Shape

MEMORY_LIMIT = 3000
DISK_LIMIT = 2_000_000_000
SHAPE_LIMIT = 50_000
MAGIC = b"livecad-kept-1\n"

LIBRARY = os.path.normcase(os.path.dirname(os.path.abspath(__file__))) + os.sep
INSTALLED = tuple(os.path.normcase(os.path.abspath(p)) + os.sep for p in {sys.prefix, sys.base_prefix})
# Names that reach values the key cannot see.
HIDDEN = {"globals", "locals", "eval", "exec", "__import__", "import_module", "modules", "_getframe",
          "currentframe", "show", "show_object"}
RESULT_PACKAGES = {"build123d", "bd_warehouse", "bd_materials", "OCP", "numpy"}
ATOMS = (type(None), bool, int, float, complex, str, bytes)
MISSING = object()

# on sys, because a worker may import this module again for the next build
_memory, _shapes = sys.__dict__.setdefault("_live_cad_kept", (OrderedDict(), OrderedDict()))
_told = set()
_codes = {}
_modules = weakref.WeakKeyDictionary()
_disk = {"folder": None, "total": 0, "written": 0}


class Unkeyable(Exception):
    """Something cannot be compared between builds. The argument names it."""


# ---------- where things come from ----------

@functools.lru_cache(maxsize=4096)
def origin(path):
    """"installed", "library" or "mine", for the file that code comes from."""
    if path.startswith("<frozen") or path in ("built-in", "frozen"):
        return "installed"
    if path.startswith("<"):  # generated code, such as a dataclass's "<string>"
        return "mine"
    path = os.path.normcase(os.path.abspath(path))
    if path.startswith(INSTALLED) or "site-packages" in path:
        return "installed"
    return "library" if path.startswith(LIBRARY) else "mine"


@functools.lru_cache(maxsize=None)
def distributions():
    return importlib.metadata.packages_distributions()


@functools.lru_cache(maxsize=None)
def version(name):
    top = name.split(".")[0]
    if top in sys.stdlib_module_names or top == "builtins":
        return sys.version
    found = [importlib.metadata.version(d) for d in distributions().get(top, ())]
    return ",".join(found) or sys.version


def module_of(thing):
    """(origin, module) of a class."""
    name = getattr(thing, "__module__", None) or "builtins"
    module = sys.modules.get(name)
    file = getattr(module, "__file__", None) or getattr(sys.modules.get(name.split(".")[0]), "__file__", None)
    if file:
        return origin(file), module
    if name.split(".")[0] in sys.stdlib_module_names or name == "builtins":
        return "installed", module
    raise Unkeyable(name)


def file_digest(path, package, seen):
    """Of a source file of the person or of library/, and of the ones it imports."""
    seen.add(path)
    with open(path, "rb") as f:
        source = f.read()
    h = hashlib.sha256(source)
    if path.endswith(".py"):
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = "." * node.level + (node.module or "")
                base = importlib.util.resolve_name(base, package) if node.level else base
                names = [base] + [f"{base}.{alias.name}" for alias in node.names]
            else:
                continue
            for name in names:
                kind, file, inner = find(name)
                if kind in ("mine", "library") and file not in seen:
                    h.update(name.encode() + file_digest(file, inner, seen))
    return h.digest()


def find(name):
    """(origin, file, package) of an imported module, loaded or not; (None, None, None) when there is none."""
    if name.split(".")[0] in sys.stdlib_module_names:
        return "installed", None, None
    module = sys.modules.get(name)
    if module is not None:
        file, package = getattr(module, "__file__", None), getattr(module, "__package__", None)
    else:
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            return None, None, None
        file, package = spec.origin, spec.parent
    if not file or not os.path.isfile(file):
        return ("installed", None, None) if name in sys.builtin_module_names else (None, None, None)
    return origin(file), os.path.abspath(file), package


def code_info(code):
    """(digest, global names, all names, imports, writes globals) of a code object and those inside it."""
    found = _codes.get(id(code))
    if found:
        return found[1]
    h = hashlib.sha256()
    h.update(repr((code.co_qualname, code.co_argcount, code.co_posonlyargcount, code.co_kwonlyargcount,
                   code.co_flags, code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars)).encode())
    h.update(code.co_code + b"|" + code.co_exceptiontable)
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
            h.update(digest)
            used |= more_used
            names |= more_names
            imports |= more_imports
            writes |= more_writes
        else:
            walker = Walker()
            walker.feed(const)
            h.update(walker.h.digest())
    info = h.digest(), used, names, imports, writes
    if len(_codes) > 20_000:
        _codes.clear()
    _codes[id(code)] = code, info
    return info


# ---------- geometry ----------

def placement(location):
    t = location.Transformation()
    return tuple(t.Value(r, c) for r in range(1, 4) for c in range(1, 5))


def bare(shape):
    """The shape without its place and direction: what copies of it share."""
    return shape.Located(TopLoc_Location()).Oriented(TopAbs_Orientation.TopAbs_FORWARD)


def shape_bytes(shape):
    out = io.BytesIO()
    # without triangles and normals: showing a part must not change its key
    BinTools.Write_s(shape, out, False, False, BinTools_FormatVersion.BinTools_FormatVersion_CURRENT)
    return out.getvalue()


def geometry(shape):
    """What identifies a TopoDS_Shape: the key of the kept call that made it, or else all of its bytes."""
    base = bare(shape)
    known = _shapes.get(hash(base))
    token = known[1] if known and known[0].IsPartner(base) else hashlib.sha256(shape_bytes(base)).digest()
    return token + repr((int(shape.Orientation().value), placement(shape.Location()))).encode()


# ---------- the key ----------

class Walker:
    """Feeds a value, and everything it leads to, into one hash."""

    def __init__(self):
        self.h, self.memo, self.alive, self.name = hashlib.sha256(), {}, [], None

    def put(self, *parts):
        for part in parts:
            data = part if isinstance(part, bytes) else str(part).encode("utf-8", "surrogatepass")
            self.h.update(b"%d:" % len(data))
            self.h.update(data)

    def named(self, name, value, attrs=()):
        outer, self.name = self.name, name
        self.put(name)
        self.feed(value, attrs)
        self.name = outer

    def unknown(self, thing):
        raise Unkeyable(f"{self.name or 'a value'} ({type(thing).__name__})")

    def feed(self, x, attrs=()):
        kind = type(x)
        if kind in ATOMS:
            return self.put(kind.__name__, repr(x))
        if isinstance(x, types.ModuleType):
            return self.module(x, attrs)
        if id(x) in self.memo:
            return self.put("again", self.memo[id(x)])
        if isinstance(x, Shape) and x.__dict__.get("_NodeMixin__parent") is not None and id(x.root) not in self.memo:
            self.feed(x.root)  # its place and looks come from the tree it is in
            return self.feed(x)
        self.memo[id(x)] = len(self.memo)
        self.alive.append(x)  # so that no later object gets the same id
        if kind in (tuple, list):
            self.put(kind.__name__, len(x))
            for item in x:
                self.feed(item, attrs)
        elif kind in (dict, OrderedDict, types.MappingProxyType):
            self.put("dict", len(x))
            for key, value in x.items():
                self.feed(key)
                self.feed(value, attrs)
        elif kind in (set, frozenset):
            digests = []
            for item in x:
                walker = Walker()
                walker.name = self.name
                walker.feed(item)
                digests.append(walker.h.digest())
            self.put(kind.__name__, *sorted(digests))
        elif isinstance(x, Shape):
            self.shape(x)
        elif x is getattr(dataclasses, "_HAS_DEFAULT_FACTORY", None):  # in a generated __init__
            self.put("default factory")
        elif isinstance(x, enum.Enum):
            self.put("enum", x._name_, repr(x._value_))
            self.feed(kind)
        elif isinstance(x, (Vector, Location, Plane, Axis, Color)):
            self.put(kind.__name__, repr(plain(x)))
            self.feed(kind)
        elif isinstance(x, TopoDS_Shape):
            self.put("topods", geometry(x))
        elif isinstance(x, TopLoc_Location):
            self.put("toploc", repr(placement(x)))
        elif isinstance(x, types.CodeType):
            self.put("code", code_info(x)[0])
        elif isinstance(x, types.FunctionType):
            self.function(x)
        elif isinstance(x, types.MethodType):
            self.put("method")
            self.feed(x.__func__)
            self.feed(x.__self__)
        elif isinstance(x, (types.BuiltinFunctionType, types.MethodWrapperType, types.MethodDescriptorType,
                            types.WrapperDescriptorType, types.ClassMethodDescriptorType, np.ufunc)):
            owner = getattr(x, "__self__", None)
            if owner is not None and not isinstance(owner, types.ModuleType) and kind is not np.ufunc \
                    and type(owner).__name__ != "PyCapsule":
                self.feed(owner)  # a bound method: what it is bound to decides what it returns
            module = getattr(x, "__module__", None) or getattr(getattr(x, "__objclass__", None), "__module__", None)
            self.put("builtin", module, getattr(x, "__qualname__", x.__name__), version(module or "builtins"))
        elif isinstance(x, type):
            self.class_(x)
        elif kind is functools.partial:
            self.put("partial")
            for part in (x.func, x.args, x.keywords):
                self.feed(part)
        elif isinstance(x, (staticmethod, classmethod)):
            self.put(kind.__name__)
            self.feed(x.__func__)
        elif isinstance(x, property):
            self.put("property")
            for part in (x.fget, x.fset, x.fdel):
                self.feed(part)
        elif isinstance(x, functools.cached_property):
            self.put("cached_property")
            self.feed(x.func)
        elif kind in (bytearray, range, slice, type(...), type(NotImplemented), re.Pattern, decimal.Decimal,
                      fractions.Fraction, datetime.date, datetime.datetime, datetime.timedelta) \
                or isinstance(x, pathlib.PurePath):
            self.put(kind.__name__, repr(x))
        elif isinstance(x, (np.ndarray, np.generic)) and not x.dtype.hasobject:
            self.put("numpy", kind.__name__, x.dtype.str, repr(x.dtype.descr), x.shape, x.tobytes())
        elif hasattr(x, "__wrapped__") and callable(x):  # lru_cache and the like
            self.put(kind.__name__)
            self.feed(x.__wrapped__)
        else:
            self.instance(x, attrs)

    def instance(self, x, attrs):
        cls = type(x)
        where = module_of(cls)[0]
        slotted = any(c.__dict__.get("__slots__") for c in cls.__mro__[:-1])
        if isinstance(x, tuple) and hasattr(x, "_fields"):
            self.feed(tuple(x), attrs)
        elif dataclasses.is_dataclass(x):
            state = dict(getattr(x, "__dict__", {}))
            state.update((f.name, getattr(x, f.name)) for f in dataclasses.fields(x))
            self.feed(state, attrs)
        elif cls is types.SimpleNamespace or isinstance(x, Joint) or cls.__module__.startswith("bd_materials.") \
                or where != "installed" and not slotted and hasattr(x, "__dict__") \
                and all(c is object or module_of(c)[0] != "installed" for c in cls.__mro__):
            for name, value in vars(x).items():
                self.named(name, value, attrs)
        else:
            self.unknown(x)
        self.feed(cls, attrs)

    def shape(self, s):
        self.put("shape")
        self.feed(type(s))
        self.put(geometry(s._wrapped) if s._wrapped is not None else "empty")
        for name, value in sorted(s.__dict__.items()):
            if name not in ("_wrapped", "_history", "_NodeMixin__parent", "_NodeMixin__children"):
                self.named(name, value)
        self.named("children", list(s.__dict__.get("_NodeMixin__children", ())))

    def module(self, module, attrs):
        name, file = module.__name__, getattr(module, "__file__", None)
        if file is None:
            if name in sys.builtin_module_names or name.split(".")[0] in sys.stdlib_module_names \
                    or getattr(sys.modules.get(name.split(".")[0]), "__file__", None):
                return self.put("module", name, version(name))
            raise Unkeyable(f"{name} (a module without a file)")
        if origin(file) == "installed":
            return self.put("module", name, version(name))
        digest = _modules.get(module)
        if digest is None:
            digest = _modules[module] = file_digest(os.path.abspath(file), module.__package__, set())
        self.put("module", name, digest)
        # what the script changed in the module after importing it
        for attr in sorted(attrs):
            if attr in module.__dict__ and (id(module), attr) not in self.memo:
                self.memo[id(module), attr] = len(self.memo)
                self.named(f"{name}.{attr}", module.__dict__[attr], attrs)

    def imports(self, imports, names, package):
        for name, level, fromlist in sorted(imports, key=repr):
            if level:
                name = importlib.util.resolve_name("." * level + name, package)
            for each in [name, *(f"{name}.{item}" for item in fromlist)]:
                module = sys.modules.get(each)
                if module is not None:
                    self.module(module, names | set(fromlist))
                    continue
                kind, file, inner = find(each)
                if kind in ("mine", "library"):
                    self.put("import", each, file_digest(file, inner, set()))
                elif each == name:
                    self.put("import", each, version(each) if kind else "none")

    def function(self, f):
        kept_function = f.__dict__.get("__kept__")
        if kept_function is not None:
            self.put("kept")
            return self.feed(kept_function)
        code = f.__code__
        kind = origin(code.co_filename)
        digest, used, names, imports, writes = code_info(code)
        self.put("function", kind, f.__qualname__)
        if kind == "installed":
            self.put(f.__module__, version(f.__module__ or "builtins"))
            if functools.reduce(lambda at, n: getattr(at, n, None), f.__qualname__.split("."),
                                sys.modules.get(f.__module__)) is f:
                return
        elif kind == "library":
            path = os.path.abspath(code.co_filename)
            self.put(file_digest(path, f.__globals__.get("__package__"), set()))
        else:
            self.put(digest)
        self.named("defaults", f.__defaults__)
        self.named("keyword defaults", f.__kwdefaults__)
        for name, cell in zip(code.co_freevars, f.__closure__ or ()):
            try:
                value = cell.cell_contents
            except ValueError:
                self.put("empty", name)
            else:
                self.named(name, value, names)
        if kind != "mine":
            return
        if writes:
            raise Unkeyable(f"{f.__qualname__} (it changes a global)")
        for name, value in f.__dict__.items():
            if name != "__wrapped__":
                self.named(name, value)
        scope = f.__globals__
        for name in sorted(used):
            value = scope.get(name, MISSING)
            if name in HIDDEN:
                raise Unkeyable(f"{name} (it reaches values that cannot be checked)")
            if value is MISSING:
                value = getattr(builtins, name, MISSING)
            if value is MISSING:
                self.put("missing", name)
            else:
                self.named(name, value, names)
        hidden = (HIDDEN - {"show", "show_object", "modules"}) & names
        if hidden:
            raise Unkeyable(f"{min(hidden)} (it reaches values that cannot be checked)")
        self.imports(imports, names, scope.get("__package__"))

    def class_(self, cls):
        where, module = module_of(cls)
        self.put("class", cls.__module__ if where != "mine" else "", cls.__qualname__)
        if where == "installed":
            return self.put(version(cls.__module__))
        if where == "library":
            return self.module(module, ())
        self.feed(cls.__bases__)
        if issubclass(cls, enum.Enum):
            self.put(repr([(n, m._value_) for n, m in cls.__members__.items()]))
        skip = {"__dict__", "__weakref__", "__module__", "__firstlineno__", "__static_attributes__",
                "__annotations__", "__annotate__", "__annotate_func__", "__annotations_cache__",
                "__dataclass_fields__", "__dataclass_params__", "_abc_impl", "__parameters__"}
        for name, value in cls.__dict__.items():
            if name in skip or type(value).__name__ in ("member_descriptor", "getset_descriptor", "_tuplegetter"):
                continue
            # an Enum's and a namedtuple's own machinery
            if issubclass(cls, enum.Enum) and not isinstance(value, (types.FunctionType, property, classmethod,
                                                                     staticmethod)):
                continue
            if issubclass(cls, tuple) and name in ("__new__", "_make", "_replace", "_asdict", "__getnewargs__"):
                continue
            self.named(f"{cls.__qualname__}.{name}", value)


def plain(x):
    """The numbers of a Vector, Location, Plane, Axis or Color."""
    if isinstance(x, Vector):
        return x.X, x.Y, x.Z
    if isinstance(x, Location):
        return placement(x.wrapped)
    if isinstance(x, Plane):
        return plain(x.origin), plain(x.x_dir), plain(x.z_dir)
    if isinstance(x, Axis):
        return plain(x.position), plain(x.direction)
    return tuple(x)


def key_of(function, args, kwargs):
    walker = Walker()
    walker.put(MAGIC, sys.version, *(version(p) for p in ("build123d", "bd_warehouse", "bd_materials", "OCP")))
    walker.named(getattr(function, "__qualname__", "the function"), function)
    for i, value in enumerate(args):
        walker.named(f"argument {i + 1}", value)
    for name, value in kwargs.items():
        walker.named(f"argument {name}", value)
    return walker.h.hexdigest()


# ---------- copies ----------

def duplicate(x, memo):
    """A copy that shares geometry: moving, relabeling and reparenting it leave `x` as it was."""
    if type(x) in ATOMS:
        return x
    if id(x) in memo:
        return memo[id(x)]
    cls = type(x)
    if isinstance(x, (list, tuple, dict, set, frozenset, enum.Enum)):
        root = cls.__module__.split(".")[0]
        if root not in RESULT_PACKAGES | {"builtins", "collections"}:
            raise Unkeyable(f"a result of type {cls.__name__}")
        if isinstance(x, enum.Enum):
            return x
        if isinstance(x, list):
            made = memo[id(x)] = cls()
            made.extend(duplicate(item, memo) for item in x)
        elif isinstance(x, dict):
            made = memo[id(x)] = cls()
            for key, value in x.items():
                made[duplicate(key, memo)] = duplicate(value, memo)
        else:
            made = memo[id(x)] = cls(duplicate(item, memo) for item in x)
        return made
    if cls.__module__.split(".")[0] not in RESULT_PACKAGES:
        raise Unkeyable(f"a result of type {cls.__name__}")
    if isinstance(x, (Shape, Joint)):
        made = memo[id(x)] = cls.__new__(cls)
        for name, value in x.__dict__.items():
            if name == "_NodeMixin__parent":
                continue
            if name == "_history":  # refers to the shapes the part was made from
                value = None
            elif name == "_wrapped" and value is not None:
                value = downcast(value.Located(value.Location()))  # its own place, the same TShape
            elif name == "_NodeMixin__children":
                value = [duplicate(child, memo) for child in value]
                for child in value:
                    child.__dict__["_NodeMixin__parent"] = made
            else:
                value = duplicate(value, memo)
            made.__dict__[name] = value
        return made
    if isinstance(x, (Vector, Location, Plane, Axis, Color)):
        return copy.deepcopy(x)
    if isinstance(x, np.ndarray) and not x.dtype.hasobject:
        return x.copy()
    if dataclasses.is_dataclass(x) and cls.__dataclass_params__.frozen:
        return x
    return copy.deepcopy(x, memo)


def shapes_in(x, seen):
    if id(x) in seen:
        return
    seen.add(id(x))
    if isinstance(x, Shape):
        yield x
        for child in x.__dict__.get("_NodeMixin__children", ()):
            yield from shapes_in(child, seen)
    elif isinstance(x, (list, tuple, dict)):
        for item in x.values() if isinstance(x, dict) else x:
            yield from shapes_in(item, seen)


def remember(result, key):
    """So that a kept shape, passed to another kept function, need not be read byte by byte."""
    for i, shape in enumerate(shapes_in(result, set())):
        if shape._wrapped is not None:
            base = bare(shape._wrapped)
            known = _shapes.get(hash(base))
            if not known or not known[0].IsPartner(base):
                _shapes[hash(base)] = base, hashlib.sha256(f"{key}/{i}".encode()).digest()
    while len(_shapes) > SHAPE_LIMIT:
        _shapes.popitem(last=False)


# ---------- disk ----------

def read_shape(data):
    shape = TopoDS_Shape()
    BinTools.Read_s(shape, io.BytesIO(data))
    return shape


def make_location(values):
    if values == (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0):
        return TopLoc_Location()
    t = gp_Trsf()
    t.SetValues(*values)
    return TopLoc_Location(t)


def make_shape(base, values, orientation):
    return downcast(base.shape.Located(make_location(values)).Oriented(TopAbs_Orientation(orientation)))


def make_base(data):
    return Base(shape=read_shape(data))


def make_value(cls, numbers):
    if cls is Plane:
        return Plane(*numbers)
    if cls is Axis:
        return Axis(*numbers)
    if cls is Location:
        return Location(make_location(numbers))
    return cls(*numbers)


class Base:
    """A TShape, written once however many shapes of a result share it."""

    def __init__(self, shape=None, data=None):
        self.shape, self.data = shape, data

    def __reduce__(self):
        return make_base, (self.data,)


class Writer(pickle.Pickler):
    """build123d's own pickling keeps places as 32-bit floats and copies each shared shape, so not that."""

    def __init__(self, out):
        super().__init__(out, protocol=5)
        self.bases = {}

    def reducer_override(self, x):
        if isinstance(x, TopoDS_Shape):
            base = bare(x)
            found = self.bases.get(hash(base))
            if not found or not found[0].IsPartner(base):
                found = self.bases[hash(base)] = base, Base(data=shape_bytes(base))
            return make_shape, (found[1], placement(x.Location()), int(x.Orientation().value))
        if isinstance(x, TopLoc_Location):
            return make_location, (placement(x),)
        if type(x) in (Vector, Location, Plane, Axis, Color):
            return make_value, (type(x), plain(x))
        return NotImplemented


class Reader(pickle.Unpickler):
    """Only classes of the CAD packages and plain builtins, and the few functions that pickle needs."""

    def find_class(self, module, name):
        if (module, name) == (__name__, name) and name in ("make_shape", "make_base", "make_location",
                                                           "make_value"):
            return globals()[name]
        if module == "builtins" and name in ("bytearray", "complex", "frozenset", "set", "slice", "range",
                                             "object", "list", "dict", "tuple"):
            return getattr(builtins, name)
        if (module, name) == ("collections", "OrderedDict"):
            return OrderedDict
        root = module.split(".")[0]
        if root in RESULT_PACKAGES and "__" not in name:
            found = super().find_class(module, name)
            if root == "numpy" and name in ("_reconstruct", "scalar", "_frombuffer"):
                return found
            if isinstance(found, type) and found.__module__.split(".")[0] in RESULT_PACKAGES \
                    and found is not np.memmap:
                return found
        raise pickle.UnpicklingError(f"{module}.{name} is not allowed")


def folder():
    return os.environ.get("LIVE_CAD_KEEP")


def path_of(key):
    return os.path.join(folder(), key + ".kept")


def save(key, result):
    if not folder():
        return
    out = io.BytesIO()
    Writer(out).dump(result)
    data = out.getvalue()
    os.makedirs(folder(), exist_ok=True)
    temporary = f"{path_of(key)}.{os.getpid()}.tmp"
    with open(temporary, "wb") as f:
        f.write(MAGIC + hashlib.sha256(key.encode() + data).digest() + data)
    os.replace(temporary, path_of(key))
    _disk["total"] += len(data)
    _disk["written"] += len(data)
    # other processes write here too, so the total is counted again now and then
    if _disk["folder"] != folder() or _disk["total"] > DISK_LIMIT or _disk["written"] > DISK_LIMIT // 20:
        trim()


def trim():
    """Delete the longest unused files until the folder is under its limit."""
    files = []
    for entry in os.scandir(folder()):
        if entry.name.endswith((".kept", ".tmp")):
            stat = entry.stat()
            if entry.name.endswith(".kept") or time.time() - stat.st_mtime > 3600:
                files.append((stat.st_mtime, stat.st_size, entry.path))
    total = sum(size for _, size, _ in files)
    if total > DISK_LIMIT:
        for _, size, path in sorted(files):
            if total <= DISK_LIMIT * 0.9:
                break
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass
    _disk.update(folder=folder(), total=total, written=0)


def load(key):
    if not folder():
        return MISSING
    try:
        with open(path_of(key), "rb") as f:
            content = f.read()
        head = len(MAGIC)
        data = content[head + 32:]
        if content[:head] != MAGIC or content[head:head + 32] != hashlib.sha256(key.encode() + data).digest():
            return MISSING
        result = Reader(io.BytesIO(data)).load()
        os.utime(path_of(key))
        return result
    except Exception:  # missing, damaged or foreign: build it anew
        return MISSING


# ---------- the decorator ----------

def tell(function, reason):
    name = getattr(function, "__qualname__", "a function")
    if (name, reason) not in _told:
        _told.add((name, reason))
        print(f"keep: {name} is built every time, because {reason} cannot be kept; pass plain values instead.")


def store(key, result):
    _memory[key] = [result, time.time()]
    while len(_memory) > MEMORY_LIMIT:
        _memory.popitem(last=False)
    remember(result, key)


def kept(function):
    """Call `function` again only when something it depends on has changed. See the module's docstring."""

    @functools.wraps(function, updated=())
    def call(*args, **kwargs):
        if _get_build_scope() is not None:  # it would add to the builder, which a kept result cannot
            tell(function, "a call inside a BuildPart, BuildSketch, BuildLine or Locations block")
            return function(*args, **kwargs)
        try:
            key = key_of(function, args, kwargs)
        except Unkeyable as error:
            tell(function, error.args[0])
            return function(*args, **kwargs)
        except Exception as error:
            tell(function, f"something in it ({type(error).__name__}: {error})")
            return function(*args, **kwargs)
        entry = _memory.get(key)
        if entry:
            _memory.move_to_end(key)
            if time.time() - entry[1] > 3600:  # so that the file does not look unused
                entry[1] = time.time()
                if folder():
                    with contextlib.suppress(OSError):
                        os.utime(path_of(key))
            return duplicate(entry[0], {})
        found = load(key)
        if found is not MISSING:
            store(key, found)
            return duplicate(found, {})
        result = function(*args, **kwargs)
        try:
            stored = duplicate(result, {})
        except Exception as error:
            tell(function, str(error.args[0]) if isinstance(error, Unkeyable) else "its result")
            return result
        store(key, stored)
        try:
            save(key, stored)
        except Exception as error:
            tell(function, f"on disk, its result ({type(error).__name__}: {error})")
        return duplicate(stored, {})

    call.__kept__ = function
    return call
