import contextlib
import copy as copy_module
import importlib
import io
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest

import numpy as np
from build123d import *
from bd_materials.materials.metals import mild_steel
from bd_warehouse.fastener import HexNut, SocketHeadCapScrew

import keep
from keep import kept

HERE = os.path.dirname(os.path.abspath(__file__))


def counter(log):
    """Counts the runs of a kept function. It holds only the path, so that it can be part of a key."""
    def ran():
        with open(log, "a") as f:
            f.write("x")
    return ran


class Project(unittest.TestCase):
    """A person's folder, built the way the server builds it: the script anew, their modules forgotten."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        sys.path.insert(0, self.folder)
        self.addCleanup(sys.path.remove, self.folder)
        self.addCleanup(sys.modules.__setitem__, "__main__", sys.modules["__main__"])
        self.log = os.path.join(self.folder, "log")
        self.mine = set()
        self.addCleanup(self.forget)
        os.environ.pop("LIVE_CAD_KEEP", None)
        keep._memory.clear()
        keep._shapes.clear()
        keep._told.clear()

    def forget(self):
        for name in self.mine:
            sys.modules.pop(name, None)

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w") as f:
            f.write(textwrap.dedent(text))

    def build(self, script, **modules):
        """(namespace, times a kept function ran, what was printed)"""
        self.forget()
        for name, text in modules.items():
            self.write(name + ".py", text)
            self.mine.add(name)
        self.write("script.py", script)
        importlib.invalidate_caches()
        main = sys.modules["__main__"] = types.ModuleType("__main__")
        main.__file__ = os.path.join(self.folder, "script.py")

        sys.modules["builtins"].ran = counter(self.log)
        open(self.log, "w").close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            source = "from build123d import *\nfrom keep import kept\n" + textwrap.dedent(script)
            exec(compile(source, main.__file__, "exec"), main.__dict__)
        with open(self.log) as f:
            return main.__dict__, len(f.read()), out.getvalue()

    def check(self, before, after, rebuilds=1, modules=None, changed=None):
        """`before` builds once and is then kept; `after` builds `rebuilds` times."""
        self.assertEqual(self.build(before, **(modules or {}))[1:], (1, ""))
        self.assertEqual(self.build(before, **(modules or {}))[1:], (0, ""))
        self.assertEqual(self.build(after, **(changed or modules or {}))[1:], (rebuilds, ""))


PLATE = """
    W = 10
    DEPTH = {"d": [5, (1, 2)]}
    OTHER = 1
    def hole(): return 2
    @kept
    def plate(t=3):
        ran()
        return Box(W, DEPTH["d"][0], t) - Cylinder(hole(), t)
    result = plate()
"""


class Changes(Project):
    def edit(self, old, new, script=PLATE, rebuilds=1):
        self.assertIn(old, script)
        self.check(script, script.replace(old, new), rebuilds)

    def test_constant(self):
        self.edit("W = 10", "W = 11")

    def test_nested_constant(self):
        self.edit("(1, 2)", "(1, 3)")

    def test_type_of_constant(self):
        self.edit("W = 10", "W = 10.0")

    def test_called_helper(self):
        self.edit("return 2", "return 1")

    def test_body(self):
        self.edit("Cylinder(hole(), t)", "Cylinder(hole(), 9)")

    def test_default_argument(self):
        self.edit("t=3", "t=4")

    def test_argument(self):
        self.edit("plate()", "plate(4)")

    def test_label_material_and_mass_limit_outside(self):
        script = """
            from bd_materials.materials.metals import mild_steel
            @kept
            def plate():
                ran()
                return Box(1, 2, 3)
            result = plate()
            result.label, result.material, result.max_mass = "a", mild_steel(), 1
        """
        changed = script.replace('"a"', '"b"').replace("mild_steel(), 1", "None, 2")
        self.assertNotEqual(changed, script)
        self.check(script, changed, rebuilds=0)
        # each call answers a copy, so what was set on one is not on the next
        self.assertEqual(self.build(script + "    print(repr(plate().label))\n")[2], "''\n")

    def test_unrelated_edits(self):
        self.edit("OTHER = 1", "\n\n    OTHER = 2\n    def more(): return 5\n    # a comment", rebuilds=0)

    def test_class_method(self):
        script = """
            class Sizes:
                wide = 8
                def tall(self): return 4
                @property
                def deep(self): return 2
            @kept
            def part():
                ran()
                s = Sizes()
                return Box(s.wide, s.tall(), s.deep)
            result = part()
        """
        for old, new in (("return 4", "return 5"), ("wide = 8", "wide = 9"), ("return 2", "return 3")):
            keep._memory.clear()
            self.edit(old, new, script)

    def test_base_class(self):
        self.edit("return 4", "return 5", """
            class Base:
                def tall(self): return 4
            class Sizes(Base): pass
            @kept
            def part():
                ran()
                return Box(1, 1, Sizes().tall())
            result = part()
        """)

    def test_dataclass_enum_namedtuple(self):
        script = """
            from dataclasses import dataclass, field
            from enum import Enum
            from typing import NamedTuple
            @dataclass
            class Sizes:
                w: float = 8
                holes: list = field(default_factory=lambda: [1])
            class Kind(Enum):
                SMALL = 1
            class Pair(NamedTuple):
                a: int = 3
            SIZES = Sizes()
            @kept
            def part(sizes, kind):
                ran()
                return Box(sizes.w + SIZES.holes[0], Pair().a, kind.value)
            result = part(Sizes(), Kind.SMALL)
        """
        for old, new in (("w: float = 8", "w: float = 9"), ("[1]", "[2]"), ("SMALL = 1", "SMALL = 2"),
                         ("a: int = 3", "a: int = 4"), ("Sizes(), Kind", "Sizes(7), Kind")):
            keep._memory.clear()
            self.edit(old, new, script)

    def test_closure(self):
        script = """
            def make(size):
                @kept
                def part():
                    ran()
                    return Box(size, 1, 1)
                return part
            result = make(4)()
        """
        self.edit("make(4)", "make(5)", script)

    def test_nested_lambda(self):
        self.edit("+ 1", "+ 2", """
            @kept
            def part():
                ran()
                size = lambda: (lambda: 3 + 1)()
                return Box(size(), 1, 1)
            result = part()
        """)

    def test_kept_calls_kept_and_recursion(self):
        script = """
            def twice(n): return 1 if n == 0 else 2 * twice(n - 1)
            @kept
            def pin(): 
                ran()
                return Cylinder(1, twice(2))
            @kept
            def pair():
                return [pin(), Pos(9) * pin()]
            result = pair()
        """
        self.edit("twice(2)", "twice(3)", script)

    def test_module_constant_and_function(self):
        script = """
            import sizes
            from sizes import depth
            @kept
            def part():
                ran()
                return Box(sizes.W, depth(), 1)
            result = part()
        """
        sizes = "W = 4\ndef depth(): return 2\ndef unused(): return 0\n"
        for edited in (sizes.replace("W = 4", "W = 5"), sizes.replace("return 2", "return 3")):
            keep._memory.clear()
            self.check(script, script, modules={"sizes": sizes}, changed={"sizes": edited})

    def test_imported_function_ignores_the_rest_of_its_module(self):
        script = """
            from sizes import depth
            @kept
            def part():
                ran()
                return Box(1, depth(), 1)
            result = part()
        """
        self.check(script, script, 0, {"sizes": "def depth(): return 2\nW = 1\n"},
                   {"sizes": "def depth(): return 2\nW = 9\n"})

    def test_module_of_a_module(self):
        script = """
            import outer
            @kept
            def part():
                ran()
                return Box(outer.width(), 1, 1)
            result = part()
        """
        outer = "from inner import W\ndef width(): return W\n"
        self.check(script.replace("outer.width()", "outer.W"), script.replace("outer.width()", "outer.W"),
                   modules={"outer": outer, "inner": "W = 3"}, changed={"outer": outer, "inner": "W = 4"})

    def test_import_inside(self):
        script = """
            @kept
            def part():
                ran()
                import sizes
                from sizes import H
                return Box(sizes.W, H, 1)
            result = part()
        """
        self.check(script, script, modules={"sizes": "W = 3\nH = 1"}, changed={"sizes": "W = 3\nH = 2"})

    def test_module_changed_by_the_script(self):
        script = """
            import sizes
            sizes.W = 5
            @kept
            def part():
                ran()
                return Box(sizes.W, 1, 1)
            result = part()
        """
        self.check(script, script.replace("sizes.W = 5", "sizes.W = 6"), modules={"sizes": "W = 3"})

    def test_library_file(self):
        library = os.path.join(self.folder, "lib")
        os.mkdir(library)
        sys.path.insert(0, library)
        self.addCleanup(sys.path.remove, library)
        self.addCleanup(setattr, keep, "LIBRARY", keep.LIBRARY)
        self.addCleanup(keep.origin.cache_clear)
        keep.LIBRARY = os.path.normcase(library) + os.sep
        self.mine.add("tool")
        script = """
            from tool import size
            @kept
            def part():
                ran()
                return Box(size(), 1, 1)
            result = part()
        """
        self.write("lib/tool.py", "N = 2\ndef size(): return N\n")
        self.assertEqual(self.build(script)[1], 1)
        self.assertEqual(self.build(script)[1], 0)
        self.write("lib/tool.py", "N = 3\ndef size(): return N\n")
        self.assertEqual(self.build(script)[1], 1)

    def test_plain_values(self):
        script = """
            AT = (Vector(1, 2, 3), Location((1, 0, 0)), Plane.XZ, Axis.Z, Color("red"), {1, "a", "b"},
                  mild_steel())
            import math, numpy
            TABLE = numpy.arange(3)
            @kept
            def part():
                ran()
                return Box(AT[0].X + math.floor(1.5) + TABLE[1], 1, 1)
            result = part()
        """
        script = "from bd_materials.materials.metals import mild_steel\n" + textwrap.dedent(script)
        for old, new in (("2, 3)", "2, 4)"), ("(1, 0, 0)", "(2, 0, 0)"), ("XZ", "YZ"), ("Axis.Z", "Axis.X"),
                         ('"red"', '"blue"'), ('"b"}', '"c"}'), ("arange(3)", "arange(4)")):
            keep._memory.clear()
            self.edit(old, new, script)

    def test_shape_arguments(self):
        script = """
            @kept
            def base():
                return Box(4, 4, 4)
            @kept
            def drilled(part):
                ran()
                return part - Cylinder(1, 9)
            stock = base()
            own = Box(3, 3, 3)
            result = drilled(stock), drilled(own)
        """
        self.assertEqual(self.build(script)[1], 2)
        self.assertEqual(self.build(script)[1], 0)
        for old, new in (("Box(4, 4, 4)", "Box(4, 4, 5)"), ("Box(3, 3, 3)", "Box(3, 3, 2)"),
                         ("stock = base()", "stock = Pos(1) * base()"),
                         ("stock = base()", "stock = base(); stock.label = 'a'"),
                         ("stock = base()", "stock = base(); stock.thickness = 2"),
                         ("own = Box(3, 3, 3)", "own = Box(3, 3, 3); own.color = Color('red')")):
            keep._memory.clear()
            self.build(script)
            self.assertEqual(self.build(script.replace(old, new))[1:], (1, ""), new)

    def test_imported_mesh_as_argument(self):
        script = """
            export_stl(Box(2, 2, 2), "mesh.stl")
            @kept
            def size(part):
                ran()
                return Box(part.bounding_box().size.X, 1, 1)
            result = size(import_stl("mesh.stl"))
        """
        os.chdir(self.folder)
        self.addCleanup(os.chdir, HERE)
        self.check(script, script.replace("Box(2, 2, 2)", "Box(3, 2, 2)"))

    def test_child_of_an_assembly_as_argument(self):
        script = """
            @kept
            def size(part):
                ran()
                return Box(part.parent.children[1].volume, 1, 1)
            a, b = Box(1, 1, 1), Box(2, 2, 2)
            whole = Compound(children=[a, b])
            result = size(a)
        """
        self.check(script, script.replace("Box(2, 2, 2)", "Box(2, 2, 3)"))

    def test_not_kept(self):
        for value in ("open(__file__)", "__import__('random').Random(1)", "object()", "iter([1])"):
            script = f"""
                THING = {value}
                @kept
                def part():
                    ran()
                    THING
                    return Box(1, 1, 1)
                result = part(), part()
            """
            _, runs, out = self.build(script)
            self.assertEqual(runs, 2)
            self.assertEqual(out.count("\n"), 1, out)
            self.assertIn("THING", out)

    def test_not_kept_context_globals_and_results(self):
        for body, call in (("return Box(1, 1, 1)", "\nwith BuildPart():\n    part(); part()"),
                           ("return Box(globals()['x'], 1, 1)", "x = 1; part(); part()"),
                           ("from_run(''); return Box(1, 1, 1)", "from_run = len; part(); part()"),  # the key cannot see its file
                           ("global x; x = 1; return Box(1, 1, 1)", "part(); part()"),
                           ("return lambda: 1", "part(); part()"),
                           ("\n    with BuildPart() as p:\n        Box(1, 1, 1)\n    return p", "part(); part()")):
            keep._told.clear()
            script = f"@kept\ndef part():\n    ran()\n    {body}\n{call}\n"
            _, runs, out = self.build(script)
            self.assertEqual((runs, out.count("\n")), (2, 1), (body, out))

    def test_context_locations_are_applied(self):
        names, runs, _ = self.build("""
            @kept
            def part():
                ran()
                return Box(1, 1, 1)
            first = part()
            with BuildPart() as made:
                with Locations((5, 0, 0)):
                    part()
                    Box(1, 1, 1)
        """)
        self.assertEqual(runs, 2)


def assembly():
    plate = Box(40, 30, 3) - Cylinder(4, 3)
    plate.label, plate.color = "plate", Color("red")
    plate.material = mild_steel()
    plate.process, plate.flat, plate.bends = "bend", Face.make_rect(4, 5), [(Edge.make_line((0, 0), (1, 0)), 90, "up")]
    plate.study = {"at": Location((100.123456789, 0, 0), (10, 20, 30)), "plane": Plane.XZ,
                   "axis": Axis.Z, "v": Vector(1.000000001, 2, 3)}
    RigidJoint("top", plate, Location((0, 0, 1.5)))
    screw = SocketHeadCapScrew("M3-0.5", 8)
    screws = [copy_module.copy(screw), Pos(10) * copy_module.copy(screw)]
    for i, s in enumerate(screws):
        s.label = f"screw {i}"
    whole = Compound(label="whole", children=[plate, *screws, HexNut("M3-0.5")])
    whole.extra = {"main": plate}
    return whole




def leaves(shape):
    return [shape.wrapped] if not shape.children else [x for c in shape.children for x in leaves(c)]


class Results(Project):
    def same(self, a, b):
        self.assertEqual((type(a), a.label), (type(b), b.label))
        np.testing.assert_allclose(keep.plain(a.location), keep.plain(b.location), atol=1e-12)
        self.assertEqual(None if a.color is None else tuple(a.color), None if b.color is None else tuple(b.color))
        self.assertEqual(repr(a.material), repr(b.material))
        self.assertEqual(sorted(a.__dict__), sorted(b.__dict__))
        self.assertAlmostEqual(a.volume, b.volume, 6)
        self.assertEqual(len(a.children), len(b.children))
        for x, y in zip(a.children, b.children):
            self.assertIs(y.parent, b)
            self.same(x, y)

    def test_copy_shares_geometry_and_is_independent(self):
        made = kept(assembly)
        first, second = made(), made()
        self.assertIsNot(first, second)
        for a, b in zip(leaves(first), leaves(second)):
            self.assertTrue(a.IsPartner(b))
        self.assertTrue(first.children[1].wrapped.IsPartner(first.children[2].wrapped))
        self.same(first, second)
        first.label = "changed"
        first.location = Location((0, 0, 50))
        first.children[0].location = Location((9, 9, 9))
        first.children[0].study["at"] = None
        first.children[0].bends.clear()
        first.children = first.children[:1]
        first.extra["main"].color = Color("blue")
        third = made()
        self.same(second, third)
        self.assertEqual(len(third.children[0].bends), 1)
        self.assertIs(third.extra["main"], third.children[0])
        self.assertIs(third.children[0].joints["top"].parent, third.children[0])
        holder = Compound(children=[third])
        self.assertIsNone(made().parent)
        self.assertIsNotNone(holder)

    def test_disk(self):
        os.environ["LIVE_CAD_KEEP"] = store = os.path.join(self.folder, "kept")
        ran = counter(self.log)

        @kept
        def made():
            ran()
            return assembly()

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            first = made()
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(len(os.listdir(store)), 1)
        keep._memory.clear()
        keep._shapes.clear()
        second = made()
        self.assertEqual(os.path.getsize(self.log), 1)  # loaded, not built again
        self.assertFalse(leaves(first)[0].IsPartner(leaves(second)[0]))  # it did come from disk
        self.same(first, second)
        self.assertTrue(second.children[1].wrapped.IsPartner(second.children[2].wrapped))
        a, b = first.children[0], second.children[0]
        np.testing.assert_allclose(keep.plain(a.study["at"]), keep.plain(b.study["at"]), atol=1e-12)
        self.assertEqual(tuple(a.study["v"]), tuple(b.study["v"]))
        self.assertEqual(b.study["plane"], Plane.XZ)
        self.assertEqual((b.process, b.bends[0][1:]), ("bend", (90, "up")))
        self.assertAlmostEqual(b.flat.area, 20)
        self.assertIs(b.joints["top"].parent, b)
        self.assertIs(second.extra["main"], b)

        path = os.path.join(store, os.listdir(store)[0])
        with open(path, "rb") as f:
            good = f.read()
        for bad in (b"", b"nonsense", good[:-9], good[:-9] + b"123456789", pickle.dumps(os.system)):
            with open(path, "wb") as f:
                f.write(bad)
            keep._memory.clear()
            self.same(first, made())
            with open(path, "rb") as f:
                self.assertGreater(len(f.read()), 1000)  # written anew

    def test_reader_allows_only_listed_classes(self):
        for bad in ("os:system", "builtins:eval", "subprocess:Popen", "numpy:memmap", "build123d:import_step",
                    "build123d:BuildPart", "build123d.topology:os"):
            with self.assertRaises(keep.Unkeyable, msg=bad):
                keep.decode(["o", bad, {}], [])

    def test_limits(self):
        os.environ["LIVE_CAD_KEEP"] = store = os.path.join(self.folder, "kept")
        for name, value in (("MEMORY_LIMIT", 2), ("DISK_LIMIT", 3000)):
            self.addCleanup(setattr, keep, name, getattr(keep, name))
            setattr(keep, name, value)
        made = kept(lambda i: "x" * 1000 + str(i))
        for i in range(2):
            made(i)
        for i, age in enumerate((100, 50)):  # the first is the longest unused
            os.utime(keep.path_of(keep.key_of(made.__kept__, (i,), {})), (time.time() - age,) * 2)
        made(2)
        self.assertEqual(len(keep._memory), 2)
        names = os.listdir(store)
        self.assertLessEqual(sum(os.path.getsize(os.path.join(store, n)) for n in names), 3000)
        self.assertNotIn(os.path.basename(keep.path_of(keep.key_of(made.__kept__, (0,), {}))), names)

    def test_disk_across_processes(self):
        self.write("part.py", """
            from keep import kept
            from build123d import *
            NAMES = {"a", "b", "c", "d"}
            @kept
            def base():
                print("ran base")
                return Box(2, 2, 2) - Cylinder(0.5, 2)
            @kept
            def two(part, names=NAMES):
                print("ran two")
                return Compound(children=[part, Pos(5) * Box(*[len(names)] * 3)])
            print(two(base()).volume > 60, two(Box(1, 1, 1)).volume > 60)
        """)
        env = {**os.environ, "LIVE_CAD_KEEP": os.path.join(self.folder, "kept"), "PYTHONPATH": HERE}
        outs = [subprocess.run([sys.executable, "-B", "part.py"], cwd=self.folder, env=env, capture_output=True,
                               text=True, timeout=280).stdout.split() for _ in range(2)]
        self.assertEqual(outs[0].count("ran"), 3, outs)
        self.assertEqual(outs[1], ["True", "True"])


class Speed(Project):
    def test_time(self):
        names, _, _ = self.build("""
            W, T = 30, 3
            def hole(): return Cylinder(3, T)
            @kept
            def plate(i):
                return Box(W + i, 20, T) - hole()
            @kept
            def row(n):
                return Compound(children=[Pos(0, 25 * i) * plate(i) for i in range(n)])
            def machine():
                return [plate(i) for i in range(300)]
            machine()
        """)
        plate, machine = names["plate"], names["machine"]
        plate(0)
        started = time.perf_counter()
        for _ in range(200):
            plate(0)
        one = (time.perf_counter() - started) / 200
        started = time.perf_counter()
        parts = machine()
        many = time.perf_counter() - started
        names["row"](300)
        started = time.perf_counter()
        names["row"](300)
        whole = time.perf_counter() - started
        print(f"\nkept call {one * 1000:.3f} ms, 300 kept parts {many:.3f} s, kept assembly of 300 {whole:.3f} s")
        self.assertEqual(len(parts), 300)
        self.assertLess(one, 0.001)
        self.assertLess(many, 0.3)
        self.assertLess(whole, 0.3)


if __name__ == "__main__":
    unittest.main()
