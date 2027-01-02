"""skills/live-cad/library.md and library/ say what the library can do. After a change there: python library/test_reference.py --write"""
import ast
import importlib
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "skills" / "live-cad" / "library.md"  # the index; one page for each module beside it
PAGES = PAGE.with_suffix("")
SHOWN = {
    "sheet_metal": "Sheet Panel",
    "bought": "bearing bearing_size bearings shaft_ring bore_ring shaft_groove bore_groove dowel_pin",
    "stock": "rounded truss isogrid plate gusset box_tube round_tube angle channel holes_along miter cope",
    "machining": "pocket relieved fit_size bore tapped engagement screw_length shaft groove keyway",
    "gears": "spur ring rack pair contact",
    "printing": "clearance teardrop insert_boss gusset bridged_counterbore",
    "strength": "force pressure torque acceleration carried from_run study solve",
    "lighten": "plate tube search pockets hollow solve",
    "wiring": "wire cable ribbon Harness chain route block pins bend_radius gauge_data",
    "motion": "hinge slide",
    "require": "require",
    "keep": "kept",
}


STANDARD = {  # what bd_warehouse has, by the arguments that make it
    ("fastener", "size, length, fastener_type"): "SocketHeadCapScrew ButtonHeadScrew CounterSunkScrew HexHeadScrew PanHeadScrew SetScrew ShoulderScrew",
    ("fastener", "size, fastener_type"): "HexNut HexNutWithFlange SquareNut HeatSetNut PlainWasher ChamferedWasher",
    ("bearing", "size"): "SingleRowDeepGrooveBallBearing SingleRowAngularContactBallBearing",
}
OTHERS = """- `bd_warehouse.shaft_key`: `ShaftKey(shaft_diameter, length)`, `Keyway(key, keyway_type="shaft" or "hub", fit="Loose", "Sliding", or "Tight")`.
- `bd_warehouse.retaining_ring`: `ExternalSnapRing("10")` for a 10 mm shaft and `InternalSnapRing("26")` for a 26 mm bore, `RetainingRingGroove(ring)`. A ring is drawn as it is before it is fitted.
- `bd_warehouse.sprocket`: `Sprocket(num_teeth, chain_pitch=12.7, roller_diameter=7.9375, thickness=2.1336, bore_diameter=0)`.
- `bd_warehouse.open_builds`: rails, plates, motors, and whole actuators such as `CBeamAssembly`, which are bought in one piece. A part of your own among the children of one needs a `process`, or it counts as bought with it and is not checked."""


def standard():
    """The names and sizes in bd_warehouse, or Claude tries them out one by one."""
    lines = ["# bd_warehouse", "", "Standard parts, millimeters. They count as bought. Cut their holes with `bore` and `tapped` of `machining`.", ""]
    for (module, arguments), names in STANDARD.items():
        lines.append(f"- `bd_warehouse.{module}`, all with `({arguments})`:")
        for name in names.split():
            kind = getattr(importlib.import_module(f"bd_warehouse.{module}"), name)
            sizes = {t: kind.sizes(t) for t in sorted(kind.types())}
            lines.append(f"  - `{name}`: " + "; ".join(
                (f'"{t}" ' if len(arguments.split()) > 1 else "") + (" ".join(s) if len(s) <= 31 and module == "bearing" else f"{s[0]} to {s[-1]}")
                for t, s in sizes.items()))
    return [*lines, *OTHERS.splitlines()]


def described(node, name, indent=""):
    arguments = ast.unparse(node.args).removeprefix("self, ").removeprefix("self")
    text = " ".join((ast.get_docstring(node) or "").split())
    return f"{indent}- `{name}({arguments})`: {text}" if text else f"{indent}- `{name}({arguments})`"


def pages():
    """Each page by its path: a script's writer reads only those of the modules in use."""
    index = ["# Library", "", "What a script can import by name, one page each. Written by `library/test_reference.py` from the modules themselves.", ""]
    found_pages = {}
    for module, names in SHOWN.items():
        tree = ast.parse((HERE / f"{module}.py").read_text("utf-8"))
        found = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        lines = [f"# {module}", "", ast.get_docstring(tree), ""]
        for name in names.split():
            node = found[name]
            if isinstance(node, ast.FunctionDef):
                lines.append(described(node, name))
                continue
            methods = [m for m in node.body if isinstance(m, ast.FunctionDef)]
            made = next((m for m in methods if m.name == "__init__"), None)
            arguments = ast.unparse(made.args).removeprefix("self, ").removeprefix("self") if made else ""
            lines.append(f"- `{name}({arguments})`: {' '.join(ast.get_docstring(node).split())}")
            lines += [described(m, f".{m.name}", "  ") for m in methods if not m.name.startswith("_") and ast.get_docstring(m)]
        found_pages[PAGES / f"{module}.md"] = "\n".join(lines) + "\n"
        index.append(f"- [{module}](library/{module}.md): {ast.get_docstring(tree).splitlines()[0]}")
    found_pages[PAGES / "bd_warehouse.md"] = "\n".join(standard()) + "\n"
    index.append("- [bd_warehouse](library/bd_warehouse.md): Standard parts: screws, nuts, washers, bearings, keys, rings, sprockets.")
    found_pages[PAGE] = "\n".join(index) + "\n"
    return found_pages


class Reference(unittest.TestCase):
    def test_page_is_up_to_date(self):
        written = pages()
        self.assertEqual({PAGE, *PAGES.glob("*.md")}, set(written), "run: python library/test_reference.py --write")
        for path, text in written.items():
            self.assertEqual(path.read_text("utf-8"), text, f"{path.name}: run: python library/test_reference.py --write")

    def test_what_the_page_calls_bought_is_bought(self):
        sys.path.insert(0, str(HERE.parent / "server"))
        from cad_script import CATALOG
        for module in CATALOG:
            importlib.import_module(module)
        named = set(re.findall(r"^- `(bd_warehouse\.\w+)`", (PAGES / "bd_warehouse.md").read_text("utf-8"), re.M))
        self.assertEqual(named - set(CATALOG), set())


if __name__ == "__main__":
    if "--write" in sys.argv:
        PAGES.mkdir(exist_ok=True)
        for path, text in pages().items():
            path.write_text(text, "utf-8", newline="\n")
    else:
        unittest.main()
