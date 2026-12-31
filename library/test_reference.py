"""skills/live-cad/library.md says what the library can do. After a change there: python library/test_reference.py --write"""
import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent / "skills" / "live-cad" / "library.md"
SHOWN = {
    "sheet_metal": "Sheet Panel",
    "stock": "rounded truss isogrid plate gusset box_tube round_tube angle channel holes_along miter cope",
    "machining": "pocket relieved fit_size bore tapped engagement shaft groove keyway",
    "printing": "clearance teardrop insert_boss gusset bridged_counterbore",
    "strength": "force pressure torque acceleration study solve",
    "lighten": "plate tube search pockets hollow solve",
    "wiring": "wire cable ribbon Harness chain route block pins bend_radius gauge_data",
    "motion": "hinge slide",
    "keep": "kept",
}


def described(node, name, indent=""):
    arguments = ast.unparse(node.args).removeprefix("self, ").removeprefix("self")
    text = " ".join((ast.get_docstring(node) or "").split())
    return f"{indent}- `{name}({arguments})`: {text}" if text else f"{indent}- `{name}({arguments})`"


def page():
    lines = ["# Library", "", "What a script can import by name. Written by `library/test_reference.py` from the modules themselves."]
    for module, names in SHOWN.items():
        tree = ast.parse((HERE / f"{module}.py").read_text("utf-8"))
        found = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        lines += ["", f"## {module}", "", ast.get_docstring(tree), ""]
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
    return "\n".join(lines) + "\n"


class Reference(unittest.TestCase):
    def test_page_is_up_to_date(self):
        self.assertEqual(PAGE.read_text("utf-8"), page(), "run: python library/test_reference.py --write")


if __name__ == "__main__":
    if "--write" in sys.argv:
        PAGE.write_text(page(), "utf-8", newline="\n")
    else:
        unittest.main()
