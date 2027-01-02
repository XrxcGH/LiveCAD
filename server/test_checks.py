"""The checks that follow a build, over HTTP: uv run --no-project --python ">=3.12,<3.15" server/test_checks.py"""
import csv
import io
import json
import os
import re
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from test_server import Server

MODEL = '''
from build123d import *
import strength

def ready(part, label, process, material="alu_g6061_t6"):
    part.label, part.process, part.material = label, process, material
    return part

plate = Box(100, 60, 6)
for x in (-40, 40):
    plate -= Pos(x, 0, 0) * Cylinder(3, 6)
plate = ready(plate - Pos(0, 20, 0) * Cylinder({hole}, 6), "CHK-101 Plate", "laser")
post = ready(Pos(0, 0, {up}) * Box(20, 20, 40), "CHK-102 Post", "mill")
far = ready(Pos(0, 0, 200) * Box(10, 10, 10), "CHK-103 Far Block", "print", "petg")
arm = ready(Pos(10, 0, 23) * Pos(50, 0, 0) * Box(100, 10, 10), "CHK-104 Arm", "mill")
ends = arm.faces().sort_by(Axis.X)
strength.study(arm, ends[0], [strength.force(ends[-1], (0, 0, -100))])
result = Compound(label="CHK-100 Check", children=[plate, post, far, arm])
'''

# An upper arm that carries a forearm of the same length, in a group with a place of its own. Friction holds both level.
ARM = '''
from build123d import *
from motion import hinge
from strength import from_run, study

END = (Align.MIN, Align.CENTER, Align.CENTER)
fore = Pos(100, 0, 0) * Box(100, 10, {thick}, align=END)
arm = Box(100, 10, 10, align=END)
fore.label, arm.label = "Fore", "Arm"
fore.material = arm.material = "alu_g6061_t6"
hinge(fore, Axis((100, 0, 0), (0, 1, 0)), "Elbow")
half = Pos(0, 0, 30) * Compound(label="Half", children=[arm, fore])
arm, fore = half.children
hinge(half, Axis((0, 0, 30), (0, 1, 0)), "Shoulder")
ends = arm.faces().sort_by(Axis.X)
{study}
result = Compound(label="M", children=[half])
'''
STUDY = 'study(arm, ends[0], from_run("Lift", "Shoulder", {"Elbow": ends[-1]}))'
HELD = 'friction("Shoulder", 5)\nfriction("Elbow", 5)\nload("M/Half/Fore", 1)'


class Tests(unittest.TestCase):
    def test_what_a_check_finds_and_what_it_exports(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            server = Server("--data", str(Path(folder, "data")))
            self.addCleanup(server.close)
            file = Path(folder, "check.py")

            def built(hole, up):
                file.write_text(MODEL.format(hole=hole, up=up), "utf-8")
                state = server.ok("/api/open", {"path": str(file), "wait": 600})
                self.assertEqual(state["build"]["status"], "ok", state["build"]["error"])
                state = server.ok("/api/check", {"wait": 600})
                self.assertEqual((state["checks"]["build"], state["checks"]["running"], state["checks"]["error"]),
                                 (state["build"]["shown"], False, None))
                return state

            # The post stands 1 mm deep in the plate, a hole is too small to cut, and one block touches nothing.
            state = built(hole=1, up=22)
            checks = state["checks"]
            plate, post, far, arm = (f"CHK-100 Check/{name}" for name in (
                "CHK-101 Plate", "CHK-102 Post", "CHK-103 Far Block", "CHK-104 Arm"))
            cuts = {frozenset((o["a"], o["b"])): o for o in checks["overlaps"]}
            self.assertEqual(set(cuts), {frozenset((plate, post))})
            cut = cuts[frozenset((plate, post))]
            self.assertAlmostEqual(cut["volume"], 400, delta=1)
            self.assertAlmostEqual(cut["depth"], 1, delta=0.01)
            self.assertAlmostEqual(cut["center"][2], 2.5, delta=0.01)
            self.assertEqual(checks["loose"], [[far]])
            self.assertEqual([(m["refs"], m["process"]) for m in checks["making"]], [([plate], "laser")])
            self.assertEqual({f["rule"] for f in checks["making"][0]["findings"]}, {"hole-size"})

            # A cantilever of 100 mm: 100 N x 100 mm / (10^3 / 6) = 60 MPa, and F L^3 / 3 E I = 0.58 mm.
            [strong] = checks["strength"]
            self.assertTrue(strong["ok"], strong)
            self.assertAlmostEqual(strong["stress"], 60, delta=8)
            self.assertAlmostEqual(strong["deflection"], 0.58, delta=0.04)
            # (1.875^2 / (2 pi L^2)) sqrt(E I / (rho A)): 811 Hz. It buckles sideways far above the loads, if at all.
            self.assertAlmostEqual(strong["frequency"], 811, delta=25)
            self.assertGreater(strong["buckling"] or 1000, 2)
            self.assertLess(strong["where"][0], 30)  # in place, near the fixed end at x = 10
            self.assertGreater(strong["where"][2], 17)
            field = server.ok(f"/api/field?key={strong['field']}")
            points, triangles = struct.unpack("<2I", field[:8])
            self.assertEqual(len(field), 8 + 28 * points + 12 * triangles)
            values = struct.unpack(f"<{7 * points}f", field[8:8 + 28 * points])
            self.assertAlmostEqual(min(values[6::7]), -strong["deflection"], delta=0.02)
            self.assertAlmostEqual(max(values[3::7]), strong["peak"], delta=0.1 * strong["peak"])

            # Another material in the window is not what was solved, until it is put back.
            for material, ok in (("petg", False), (None, True)):
                server.ok("/api/look", {"refs": [arm], "material": material})
                [again] = server.ok("/api/check", {"wait": 600})["checks"]["strength"]
                self.assertEqual((again["ok"], again["safety"]), (ok, strong["safety"]))
                self.assertEqual(any("petg" in note for note in again["notes"]), not ok)

            # Colors of a part without a result are refused, those of the arm go away with the next build.
            self.assertEqual(server.request("/api/view", {"stress": post, "by": "claude"})[0], 400)
            self.assertEqual(server.ok("/api/view", {"stress": arm})["view"]["stress"], arm)
            state = built(hole=4, up=23)
            self.assertIsNone(state["view"]["stress"])
            self.assertEqual((state["checks"]["overlaps"], state["checks"]["making"]), ([], []))
            self.assertEqual(len(state["checks"]["strength"]), 1)
            self.assertFalse(state["activity"][-1]["ok"])  # the loose block

            # Flat patterns of the sheet parts only, and a cut list of everything.
            files = server.ok("/api/export", {"path": folder, "each": True, "format": "dxf"})["files"]
            self.assertEqual([f["refs"] for f in files], [[plate]])
            drawing = Path(files[0]["path"]).read_text("utf-8")
            self.assertIn("CUT", drawing)
            self.assertIn("make 1", drawing)
            self.assertEqual(server.request("/api/export", {"path": str(Path(folder, "a.dxf"))})[0], 400)
            rows = list(csv.DictReader(io.StringIO(server.ok("/api/export?format=csv").decode("utf-8-sig"))))
            self.assertEqual({(r["Number"], r["Part"], r["Quantity"], r["Process"]) for r in rows},
                             {("CHK-101", "Plate", "1", "Laser cut"), ("CHK-102", "Post", "1", "Machined, 3 axes"),
                              ("CHK-103", "Far Block", "1", "3D printed"), ("CHK-104", "Arm", "1", "Machined, 3 axes")})
            self.assertTrue(all(all(r.values()) for r in rows), rows)
            sheets = str(Path(folder, "sheets"))
            answer = server.ok("/api/export", {"path": sheets, "each": True, "format": "dxf", "sheets": True})
            self.assertEqual((answer["left"], len(answer["files"]), answer["files"][0]["refs"]), ([], 1, [plate]))
            self.assertRegex(Path(answer["files"][0]["path"]).name, r"^Laser_cut_.*6061.*_6_mm_Sheet_1\.dxf$")
            self.assertIn("SHEET", Path(answer["files"][0]["path"]).read_text("utf-8"))
            self.assertEqual(server.request("/api/export", {"path": sheets, "each": True, "format": "dxf", "sheets": True})[0], 400)
            self.assertEqual(server.request("/api/export", {"path": sheets, "each": True, "format": "stl", "sheets": True})[0], 400)
            packed = server.ok("/api/export?format=dxf&each=1&sheets=1")
            self.assertEqual(len(zipfile.ZipFile(io.BytesIO(packed)).namelist()), 1)
            self.assertEqual(server.request("/api/export?format=stl&each=1&sheets=1")[0], 400)
            packed = server.ok("/api/export?format=dxf&each=1")
            self.assertEqual(len(zipfile.ZipFile(io.BytesIO(packed)).namelist()), 1)

            # Drawings: the assembly, then a sheet for each part. What the script says about a part is on its sheet.
            pdf = str(Path(folder, "drawings.pdf"))
            answer = server.ok("/api/export", {"path": pdf})
            self.assertEqual(answer["left"], [])
            self.assertGreaterEqual(len(re.findall(rb"/Type /Page\b", Path(pdf).read_bytes())), 5)
            files = server.ok("/api/export", {"path": folder, "each": True, "format": "pdf"})["files"]
            self.assertEqual(sorted(Path(f["path"]).stem[:7] for f in files), ["CHK-101", "CHK-102", "CHK-103", "CHK-104"])

            # The shop's own limits.
            Path(folder, "shop.json").write_text('{"laser": {"max_thickness": 5}}', "utf-8")
            server.ok("/api/rebuild", {"wait": 600})
            checks = server.ok("/api/check", {"wait": 600})["checks"]
            self.assertEqual({f["rule"] for m in checks["making"] for f in m["findings"]}, {"thickness"})

    def test_a_study_takes_its_loads_from_a_simulation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            server = Server("--data", str(Path(folder, "data")))
            self.addCleanup(server.close)
            file, kept = Path(folder, "arm.py"), Path(folder, "arm.loads.json")

            def saved(thick, study=STUDY):
                file.write_text(ARM.format(thick=thick, study=study), "utf-8")
                state = server.ok("/api/open", {"path": str(file), "wait": 600})
                self.assertEqual(state["build"]["status"], "ok", state["build"]["error"])

            def simulated(**more):
                run = server.ok("/api/simulate", {"code": HELD, "seconds": 0.5, "wait": 600, **more})["simulation"]
                self.assertEqual((run["error"], run["name"]), (None, more.get("name")), run)

            def strong():
                checks = server.ok("/api/check", {"wait": 600})["checks"]
                self.assertIsNone(checks["error"])
                [found] = checks["strength"]
                return found["ok"], found, " ".join(found["notes"])

            saved(10, study="")
            simulated()
            self.assertFalse(kept.exists())  # without a name nothing is saved
            simulated(name="Lift")
            self.assertEqual(list(json.loads(kept.read_text("utf-8"))), ["Lift"])
            saved(10)
            ok, found, notes = strong()
            self.assertTrue(ok, notes)
            # Level, by hand: 27 g at 50 mm and 1.027 kg at 150 mm bend the root with 1524 N mm, over 10^3 / 6 mm^3.
            self.assertAlmostEqual(found["stress"], 9.15, delta=1.3)
            self.assertNotRegex(notes, "Lift|fixed faces hold|raw peak")  # the fixed faces hold what the joint does
            # code that is run finds the file of the model too
            ran = server.ok("/api/run", {"code": "from strength import from_run\nlen(from_run('Lift', 'Shoulder', {}))", "timeout": 120})
            self.assertEqual((ran["error"], ran["output"]), (None, "1\n"))

            # A heavier forearm, by its material in the window or by its shape, needs a new run.
            old = r"Elbow moved 0\.027\d* kg in the simulation and moves 0\.054\d* kg now: simulate Lift again\."
            server.ok("/api/look", {"refs": ["M/Half/Fore"], "density": 5.4})
            ok, _, notes = strong()
            self.assertFalse(ok)
            self.assertRegex(notes, old)
            server.ok("/api/look", {"refs": ["M/Half/Fore"], "density": None})
            self.assertTrue(strong()[0])
            saved(20)
            ok, _, notes = strong()
            self.assertFalse(ok)
            self.assertRegex(notes, old)

            # The new run has other loads than the study, until the script is saved again.
            simulated(name="Lift")
            ok, _, notes = strong()
            self.assertFalse(ok)
            self.assertIn("Lift was simulated again after this build. Save the script again", notes)
            saved(20)
            ok, _, notes = strong()
            self.assertTrue(ok, notes)

            # a forearm that stands 3 mm further to the side hangs on the elbow by another arm, with the same mass
            text = file.read_text("utf-8")
            file.write_text(text.replace("fore = Pos(100, 0, 0)", "fore = Pos(100, 3, 0)"), "utf-8")
            server.ok("/api/open", {"path": str(file), "wait": 600})
            ok, _, notes = strong()
            self.assertFalse(ok)
            self.assertIn("The center of what Elbow moves is 3 mm from where it was in the simulation: simulate Lift again.", notes)
            server.ok("/api/history/clear", {})
            self.assertTrue(kept.exists())  # it is the person's, like the script

    def test_one_stock_for_plates_with_counterbores(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            server = Server("--data", str(Path(folder, "data")))
            self.addCleanup(server.close)
            model = Path(folder, "plates.py")
            model.write_text("""from build123d import *
parts = []
for n, bore in enumerate((0, 44, 52)):
    part = Pos(80 * n) * (Box(60, 60, 10) - (Pos(0, 0, 2) * Cylinder(bore / 2, 6) if bore else None))
    part.label, part.process, part.material = f"Plate {n}", "router", "alu_g6061_t6"
    parts.append(part)
for n, turn in enumerate(((0, 0, 0), (90, 0, 0), (0, 90, 0))):  # 3/32 in: the thickness of each differs by rounding
    part = Pos(100 * n, 200, 0) * Rot(*turn) * Box(50, 40 + n, 3 / 32 * IN)
    part.label, part.process, part.material = f"Shim {n}", "laser", "alu_g6061_t6"
    parts.append(part)
side = Box(1500, 700, 3)
for n, name in enumerate(("Left Side", "Right Side")):
    part = Pos(0, 0, 200 + 100 * n) * side
    part.label, part.process, part.material = name, "laser", "alu_g6061_t6"
    parts.append(part)
result = Compound(label="Plates", children=parts)
""", "utf-8")
            state = server.ok("/api/open", {"path": str(model), "wait": 120})
            self.assertEqual(state["build"]["status"], "ok", state["build"])
            answer = server.ok("/api/export", {"path": str(Path(folder, "out")), "each": True, "format": "dxf", "sheets": True})
            self.assertEqual([(f["count"], Path(f["path"]).name) for f in answer["files"]],
                         [(3, "Laser_cut_Aluminum_6061-T6_2.3813_mm_Sheet_1.dxf"), (3, "Routed_plate_Aluminum_6061-T6_10_mm_Sheet_1.dxf")], answer)
            self.assertEqual([side in " ".join(answer["left"]) for side in ("Left Side", "Right Side")], [True, True], answer["left"])

    def test_drawings_of_a_machine_in_little_memory(self):
        """All sheets of a gearbox with 66 parts, or a plain word that the memory was too small: never a crash."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            server = Server("--data", str(Path(folder, "data")), env={**os.environ, "LIVE_CAD_MEMORY": "3"})
            self.addCleanup(server.close)
            model = Path(__file__).resolve().parent.parent / "examples" / "gearbox.py"
            state = server.ok("/api/open", {"path": str(model), "wait": 600})
            self.assertEqual((state["build"]["status"], state["build"]["summary"]["parts"]), ("ok", 66), state["build"])
            pdf = Path(folder, "gearbox.pdf")
            status, answer = server.request("/api/export", {"path": str(pdf)})
            if status != 200:
                self.assertRegex(answer["error"], "memory, so")
                return
            self.assertEqual(answer["left"], [])
            parts = server.ok(f"/api/model.json?b={state['build']['shown']}")["parts"]
            made = {(p["label"], p["mesh"]) for p in parts if p.get("process") != "bought" and not p.get("unit")}
            self.assertEqual(len(re.findall(rb"/Type /Page\b", pdf.read_bytes())), 1 + len(made), sorted(m[0] for m in made))


if __name__ == "__main__":
    unittest.main()
