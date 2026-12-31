"""The checks that follow a build, over HTTP: uv run --no-project --python ">=3.12,<3.15" server/test_checks.py"""
import csv
import io
import json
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
            self.assertLess(strong["where"][0], 30)  # in place, near the fixed end at x = 10
            self.assertGreater(strong["where"][2], 17)
            field = server.ok(f"/api/field?key={strong['field']}")
            mesh = next(p["mesh"] for p in server.ok(f"/api/model.json?b={checks['build']}")["parts"] if p["ref"] == arm)
            header = server.ok(f"/api/mesh/{mesh}")
            points = json.loads(header[4:4 + int.from_bytes(header[:4], "little")])["positions"] // 3
            self.assertEqual(len(field), 16 * points)
            values = struct.unpack(f"<{4 * points}f", field)
            self.assertAlmostEqual(min(values[3::4]), -strong["deflection"], delta=0.02)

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
            self.assertEqual({(r["Part"], r["Make"], r["Process"]) for r in rows},
                             {("CHK-101 Plate", "1", "laser"), ("CHK-102 Post", "1", "mill"),
                              ("CHK-103 Far Block", "1", "print"), ("CHK-104 Arm", "1", "mill")})
            packed = server.ok("/api/export?format=dxf&each=1")
            self.assertEqual(len(zipfile.ZipFile(io.BytesIO(packed)).namelist()), 1)

            # The shop's own limits.
            Path(folder, "shop.json").write_text('{"laser": {"max_thickness": 5}}', "utf-8")
            server.ok("/api/rebuild", {"wait": 600})
            checks = server.ok("/api/check", {"wait": 600})["checks"]
            self.assertEqual({f["rule"] for m in checks["making"] for f in m["findings"]}, {"thickness"})


if __name__ == "__main__":
    unittest.main()
