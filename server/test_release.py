"""The package of a release. Unit needs nothing but Python: python -m unittest test_release.Unit. Package runs the
server with the CAD kernel: uv run --no-project --python ">=3.12,<3.15" --with "pypdf>=7.2" server/test_release.py"""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import release
from checks import Bad

ASKED = "please make me a gearbox for the zebra"
TOKEN = "Zt0ken-abcdefghijklmnopqrstuvwxyz"


def header(mesh, faces, volume=1000.0, shift=(0, 0, 0)):
    """A made-up mesh header: faces as (type, area, center, direction)."""
    found = [{"type": kind, "area": area, "center": [a + b for a, b in zip(center, shift)], "radius": None,
              "normal": list(way) if kind == "plane" else None, "axis": None if kind == "plane" else list(way)}
             for kind, area, center, way in faces]
    return {"volume": volume, "area": sum(f[1] for f in faces), "center": list(shift), "faces": found, "edges": []}


FACES = [("plane", 10.0, (3, 0, 0), (1, 0, 0)), ("plane", 20.0, (0, 2, 0), (0, 1, 0)),
         ("plane", 30.0, (0, 0, 1), (0, 0, 1)), ("cylinder", 40.0, (1, 1, -1), (1, 0, 0))]
# the same, turned a quarter about Z
TURNED = [(k, a, (-c[1], c[0], c[2]), (-d[1], d[0], d[2])) for k, a, c, d in FACES]


def shape(faces=FACES, mesh="m", **more):
    return release.record(mesh, header(mesh, faces, **more))


def part(number, faces=FACES, mesh=None, **more):
    return {"id": number, "name": f"{number} Part", "quantity": 1, "material": "alu", "process": "laser", "drawing": {},
            "record": shape(faces, mesh or str(faces)), "places": [[0.0] * 12], **more}


def after(parts, last=None):
    """compare(), and what the manifest and shapes of this release then hold."""
    manifest, shapes = last or (None, None)
    removed, retired = release.compare(manifest, shapes, parts)
    records = {**{p["id"]: p["record"] for p in retired}, **{i: p["record"] for i, p in parts.items()}}
    return ({"parts": list(parts.values()), "retired": [{k: v for k, v in p.items() if k != "record"} for p in retired]},
            {"parts": records}), removed


def check_package(test, path, folder):
    """Extract into an empty folder and compare with the manifest. Answers (manifest, path in the package -> bytes)."""
    with zipfile.ZipFile(path) as z:
        z.extractall(folder)
    top = Path(folder, Path(path).stem)
    found = {f.relative_to(top).as_posix(): f.read_bytes() for f in top.rglob("*") if f.is_file()}
    manifest = json.loads(found["manifest.json"])
    test.assertEqual(sorted([f["path"] for f in manifest["files"]] + ["manifest.json"]), sorted(found))
    for f in manifest["files"]:
        test.assertEqual((f["bytes"], f["sha256"]), (len(found[f["path"]]), hashlib.sha256(found[f["path"]]).hexdigest()))
    return manifest, found


def private(folders):
    """Texts that no file of a package may hold."""
    forms = [form for f in folders for form in (str(f), str(f).replace("\\", "/"), str(f).replace("\\", "\\\\"))]
    return [*forms, TOKEN]


class Base:
    """The app without a CAD kernel: one made part, and files that say what they were made from."""

    def __init__(self, root):
        self.data, self.project = root / "data", root / "project"
        self.data.mkdir()
        self.project.mkdir()
        self.shown_path = str(self.project / "gearbox.py")
        Path(self.shown_path).write_text(f"IMPORTED = r'{self.project / 'motor.step'}'\n", "utf-8")
        (self.project / "requirements.md").write_text("| Requirement | Result |\n|---|---|\n| Quiet | not checked |\n", "utf-8")
        self.watched = {self.shown_path: None}
        self.cond = threading.Condition()
        self.wanted = self.done = 1
        self.closing = self.resting = False
        self.build = {"shown": 1, "status": "ok", "summary": {"requirements": []}}
        self.checks = {"build": 1, "running": False, "error": None}
        self.weighed = {"limits": []}
        self.parts = {"GBX-000/GBX-101 Plate": {"label": "GBX-101 Plate", "mesh": "m1", "matrix": None, "center": [0, 0, 0],
                                                 "process": "laser"}}
        self.headers = {"m1": header("m1", FACES)}
        self.said, self.exports, self.fails = [], 0, {}

    def touch(self):
        self.cond.notify_all()

    def catch_up(self):
        pass

    def wait(self, ready, seconds):
        pass

    def settled(self):
        return True

    def materials(self):
        pass

    def current_build(self, number):
        return number == self.build["shown"]

    def checked(self):
        return {"overlaps": [], "motion": [], "loose": [], "making": [], "strength": [], "unclosed": []}

    def look(self):
        return {}

    def shop(self):
        return {}

    def supplies(self):
        return []

    def mesh(self, name):
        return self.headers[name]

    def material(self, ref):
        return "alu"

    def titles(self, refs):
        return dict.fromkeys(refs, "Aluminum")

    def parts_list(self):
        return [{"name": p["label"], "quantity": 2, "mass": 90.0, "refs": [[ref], [ref]]}
                for ref, p in self.parts.items()], [], [], []

    def exporting(self, targets, own):
        path, kind, refs = targets[0]
        drawing = {"items": [{"label": self.parts[r]["label"]} for r in refs], "options": {}}
        return {"files": [{"path": str(Path(path).with_name(f".{Path(path).name}")), "drawing": drawing}]}

    def source(self, data):
        file = self.data / "source.json"
        file.write_text(json.dumps(data), "utf-8")
        return file

    def export(self, targets, job, by=None):
        path, kind, _ = targets[0]
        self.exports += 1
        if error := self.fails.get(kind):
            raise error
        if kind == "pdf":
            self.printed("drawing.py", self.source(job["files"][0]["drawing"]), path)
        else:
            Path(path).write_text(f"{kind} of {self.project}{os.sep}gearbox.py in {self.data}\n", "utf-8")
        return {"left": []}

    def printed(self, script, source, path):
        Path(path).write_bytes(Path(source).read_bytes())  # the "PDF" holds what it was printed from

    def facts(self, words, **more):
        return {"requests": [{"text": ASKED}], "summary": words, "opened": [{"what": str(Path.home() / "motor.pdf")}],
                "notes": f"zzperson at http://127.0.0.1:5/?t={TOKEN} and {TOKEN}", **more}

    def report(self, path, words, by, files=None):
        self.printed("report.py", self.source(self.facts(words, files=files)), path)
        self.say("export", f"Saved {Path(path).name}", by, detail=path)
        return {"missing": []}

    def paper(self, document, target, words, more=None):
        self.printed("report.py", self.source(self.facts(words, document=document, **(more or {}))), target)

    def say(self, kind, text, by="server", refs=(), ok=True, build=None, detail=""):
        self.said.append(text)

    def density(self, ref, part):
        return 2.7

    def lists(self, build, refs, supplies, materials, densities):
        return {"parts": [["Part", "Quantity"], ["GBX-101 Plate", 2]], "orders": [["Vendor"]], "wires": [["From"]]}


class Fake(release.Release, Base):
    # the stand-in for the tables of cad_query.py comes before the real one
    lists = Base.lists


class Unit(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patch = mock.patch.object(release.getpass, "getuser", return_value="zzperson")
        patch.start()
        self.addCleanup(patch.stop)

    def released(self, app, **words):
        return app.make_release(words, 60, "claude", TOKEN)

    def test_letters(self):
        for n, text in ((1, "A"), (26, "Z"), (27, "AA"), (52, "AZ"), (53, "BA")):
            self.assertEqual((release.letters(n), release.value(text)), (text, n))

    def test_names_that_windows_does_not_take(self):
        self.assertEqual(release.named("con"), "_con")
        self.assertEqual(release.named("Nul.step"), "_Nul.step")
        self.assertEqual(len(release.named("x" * 200)), 50)

    def test_a_turned_or_shifted_shape_is_the_same_and_a_mirrored_one_is_not(self):
        same = lambda a, b: bool(list(release.turns(a, b)))
        one = shape()
        self.assertTrue(same(one, shape(mesh="other", shift=(5, -2, 7))))
        self.assertTrue(same(one, shape(TURNED, "turned")))
        self.assertTrue(same(one, shape([(k, a + 1e-9, c, d) for k, a, c, d in FACES], "near")))
        self.assertFalse(same(one, shape([(k, a, (-c[0], c[1], c[2]), (-d[0], d[1], d[2])) for k, a, c, d in FACES], "mirror")))
        self.assertFalse(same(one, shape([("plane", 10.01, (3, 0, 0), (1, 0, 0)), *FACES[1:]], "bigger")))
        self.assertFalse(same(one, shape([*FACES[:3], ("cylinder", 40.0, (1, 1, -1), (0, 1, 0))], "axis")))
        gear = [*FACES[:3], ("other", 40.0, (1, 1, -1), (0, 0, 0))]
        self.assertFalse(same(shape(gear, "left"), shape(gear, "right")))
        self.assertTrue(same(shape(gear, "left"), shape(gear, "left")))

    def test_revisions(self):
        wide = [("plane", 11.0, (3, 0, 0), (1, 0, 0)), *FACES[1:]]
        first, _ = after({"1": part("1"), "2": part("2", wide)})
        second, _ = after({"1": part("1", wide)}, first)  # 2 is gone, 1 changes
        self.assertEqual(second[0]["parts"][0]["revision"], "B")
        self.assertIn("faces differ", second[0]["parts"][0]["changes"][0])
        third, _ = after({"1": part("1"), "2": part("2", wide)}, second)  # A, B, A gives C; 2 comes back as it was
        self.assertEqual([p["revision"] for p in third[0]["parts"]], ["C", "A"])
        renamed, removed = after({"1": part("1"), "3": part("3", wide)}, third)
        self.assertEqual((renamed[0]["parts"][1]["revision"], removed), ("A", []))
        self.assertEqual(renamed[0]["parts"][1]["changes"], ["renamed from 2 Part"])
        both, removed = after({"4": part("4", wide), "5": part("5", wide)}, renamed)  # two could be it: no guess
        self.assertEqual([p["changes"] for p in both[0]["parts"]], [["new"], ["new"]])
        self.assertEqual(len(removed), 2)
        moved = {"4": part("4", wide, places=[[1.0] * 12]), "5": part("5", wide, quantity=2, material="steel")}
        changed, _ = after(moved, both)
        self.assertEqual(moved["4"]["changes"], ["moved"])
        self.assertEqual(moved["5"]["changes"], ["material: alu to steel", "quantity 1 to 2"])

    def test_a_damaged_release_is_refused(self):
        releases = self.root / "releases"
        releases.mkdir()
        (releases / "a-A.zip").write_bytes(b"not a zip")
        with self.assertRaisesRegex(Bad, "cannot be read"):
            release.last_release(releases, "a", "a.py")
        self.assertEqual(os.listdir(releases), ["a-A.zip"])

    def test_private_things_are_taken_out(self):
        folder = self.root / "Jane Doe" / "project"
        scrub = release.scrubber([folder], TOKEN)
        self.assertEqual(scrub(f"see {folder / 'a' / 'x.step'}"), f"see a{os.sep}x.step")
        for text in ("C:\\Users\\zzperson\\x.pdf", "D:/work/x.pdf", "/home/zzperson/x.pdf", "\\\\server\\share\\x.pdf"):
            self.assertEqual(scrub(f"read {text}."), "read x.pdf.", text)
        self.assertEqual(scrub(f"by ZZperson, {TOKEN}"), "by user, (token)")
        link = "https://example.com/home/parts/tmp/x.pdf, ±0.1 mm, M3x0.5"
        self.assertEqual(scrub(link), link)
        self.assertEqual(scrub({"prepared_by": "zzperson", "n": [1.5]}), {"prepared_by": "zzperson", "n": [1.5]})

    def test_the_account_goes_from_every_form_of_a_path(self):
        for account, short, coded in (("zzperson", "ZZPERS~1", "zzperson"), ("max", "MAX~1", "max"), ("Jane Doe", "JANEDO~1", "Jane%20Doe")):
            with mock.patch.object(release.getpass, "getuser", return_value=account):
                scrub = release.scrubber([self.root], TOKEN)
            for text, clean in (
                    (rf"C:\Users\{account}\x.pdf", "x.pdf"), (rf"C:\\Users\\{account}\\x.pdf", "x.pdf"),
                    (f"C:/Users/{account}/x.pdf", "x.pdf"), (f"/home/{account}/x.pdf", "x.pdf"),
                    (f"file:///C:/Users/{coded}/x.pdf", "file:///x.pdf"), (f"C%3A%2FUsers%2F{coded}%2Fx.pdf", "C%3A%2FUsers%2Fuser%2Fx.pdf"),
                    (rf"C:\Users\{short}\x.pdf", "x.pdf"), (rf"..\Users\{account}\x.pdf", r"..\Users\user\x.pdf"),
                    (rf"{short}\AppData", r"user\AppData"), (rf"C:\Users\{account}", "user"), (f"/Users/{account}.", "user."),
                    (f"Made by {account}", "Made by user"), (f"author: '{account}'", "author: 'user'")):
                self.assertEqual(scrub(text), clean, text)

    def test_an_account_named_like_a_word_changes_no_note(self):
        for account in ("max", "art", "mark", "will", "cam", "knob"):
            with mock.patch.object(release.getpass, "getuser", return_value=account):
                scrub = release.scrubber([self.root], TOKEN)
            name = account.upper()
            for text in (f"RADIUS 0.5 {name}", f"{name} torque 5 N·m", f"min/{account}", f"size = {account}(a, b)", f"5 mm @ {account}. load", f"{account}~5 N·m"):
                self.assertEqual(scrub(text), text)
            self.assertEqual(scrub(f"{account}@example.com"), "user@example.com")
        self.assertFalse(release.is_word("zzperson"))

    def test_a_package_holds_what_its_manifest_says_and_nothing_private(self):
        app = Fake(self.root)
        answer = self.released(app, purpose="p")
        self.assertEqual((answer["release"], answer["previous"], answer["parts"]), ("A", None, 1))
        releases = app.project / "releases"
        self.assertEqual(os.listdir(releases), ["gearbox-A.zip"])
        manifest, found = check_package(self, answer["path"], self.root / "out")
        self.assertEqual(answer["files"], len(found))
        self.assertEqual(sorted(found), sorted([
            "Start Here.pdf", "1 Report/Project Report.pdf", "2 Requirements/Requirements.pdf",
            "2 Requirements/requirements.md", "3 Research/Research Overview.pdf", "4 Drawings/GBX-101_Plate_rev_A.pdf",
            "5 CAD/GBX-000.step", "5 CAD/Parts/GBX-101_Plate_rev_A.step", "5 CAD/Source/gearbox.py",
            "6 Manufacturing/Flat Patterns/GBX-101_Plate_rev_A.dxf", "7 Parts and Orders/Parts List.pdf",
            "7 Parts and Orders/parts.csv", "8 Time and Tokens/Time and Tokens.pdf", "manifest.json", "shapes.json"]))
        self.assertIn("GBX-101 Plate,2,A", found["7 Parts and Orders/parts.csv"].decode("utf-8-sig"))
        self.assertEqual(json.loads(found["4 Drawings/GBX-101_Plate_rev_A.pdf"])["items"][0]["rev"], "A")
        for name, data in found.items():
            text = data.decode("utf-8", "replace")
            for secret in [*private([app.project, app.data, Path.home()]), "zzperson"]:
                self.assertNotIn(secret.lower(), text.lower(), name)
            self.assertEqual(ASKED in text, name == "1 Report/Project Report.pdf", name)
        # what is open: the source lost a path, and the report was told so
        self.assertEqual([p["name"] for p in manifest["open"]], ["source: gearbox.py"])
        self.assertIn("source: gearbox.py", found["1 Report/Project Report.pdf"].decode())
        start = json.loads(found["Start Here.pdf"])
        self.assertFalse(start["release"]["ready"])
        self.assertEqual([f["name"] for f in start["release"]["folders"]], [
            "1 Report", "2 Requirements", "3 Research", "4 Drawings", "5 CAD", "6 Manufacturing", "7 Parts and Orders",
            "8 Time and Tokens"])
        self.assertEqual(manifest["not_checked"], ["requirement: Quiet"])
        self.assertEqual(app.said, ["Saved release A: 1 parts"])

        again = self.released(app, purpose="p")
        self.assertEqual((again["unchanged"], again["release"]), (True, "A"))
        self.assertEqual(os.listdir(releases), ["gearbox-A.zip"])

        before = (releases / "gearbox-A.zip").read_bytes()
        (releases / "gearbox-B").mkdir()  # the person's own: its letter is taken
        app.parts["GBX-000/GBX-101 Plate"]["mesh"] = "m2"
        app.headers["m2"] = header("m2", FACES, volume=900.0)
        app.fails["dxf"] = Bad("a hole is open")
        answer = self.released(app, purpose="p")
        self.assertEqual((answer["release"], answer["previous"]), ("C", "A"))
        self.assertEqual(answer["changes"], [{"part": "GBX-101 Plate", "from": "A", "to": "B",
                                              "text": ["shape: volume 1000 to 900 mm³"]}])
        self.assertIn({"name": "flat: GBX-101 Plate", "detail": "a hole is open"}, answer["open"])
        self.assertEqual((releases / "gearbox-A.zip").read_bytes(), before)
        self.assertEqual(app.said[-1], "Saved release C: 1 changed")

    def test_no_package_after_an_error(self):
        app = Fake(self.root)
        app.fails["pdf"] = RuntimeError("stopped halfway")
        with self.assertRaisesRegex(Bad, "stopped halfway"):
            self.released(app)
        self.assertFalse((app.project / "releases").exists())
        app.fails.clear()
        with mock.patch.object(release, "verify", side_effect=Bad("not what its manifest says")):
            with self.assertRaisesRegex(Bad, "manifest"):
                self.released(app)
        self.assertEqual(os.listdir(app.project / "releases"), [])

    def test_a_change_while_it_is_written_ends_it(self):
        app = Fake(self.root)
        app.paper = lambda *a, **k: Path(app.shown_path).write_text("changed", "utf-8")
        with self.assertRaisesRegex(Bad, "the model changed"):
            self.released(app)
        self.assertFalse((app.project / "releases").exists())

    def test_the_lists_are_asked_of_a_worker(self):
        app = Fake(self.root)
        cad = types.ModuleType("cad_query")
        cad.titled = lambda job: {r: (job["materials"][r], d) for r, d in job["densities"].items()}
        cad.tables = lambda model, refs, supplies: {"parts": [[model, refs, supplies]]}

        def query(job, timeout):  # what the "run" job of cad_query.py does with the code
            with mock.patch.dict(sys.modules, cad_query=cad):
                exec(job["code"], {})
            return {"ran": None}

        app.query = query
        self.assertEqual(release.Release.lists(app, 1, ["a"], [], {"a": "Steel"}, {"a": 7.8}), {"parts": [[{"a": ["Steel", 7.8]}, ["a"], []]]})

    def test_the_zip_is_compared_with_its_manifest(self):
        def zipped(listed, **files):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                z.writestr("a-A/manifest.json", json.dumps({"files": listed}))
                for name, content in files.items():
                    z.writestr(f"a-A/{name}", content)
            return data

        entry = {"path": "x", "bytes": 1, "sha256": hashlib.sha256(b"1").hexdigest()}
        release.verify(zipped([entry], x="1"))
        for broken in (zipped([entry], x="2"), zipped([entry]), zipped([entry], x="1", y="1")):
            with self.assertRaises(Bad):
                release.verify(broken)


MODEL = '''
from build123d import *

def ready(part, label, process):
    part.label, part.process, part.material = label, process, "alu_g6061_t6"
    return part

plate = ready(Box(100, 60, 6) - Pos(20, 0, 0) * Cylinder({hole}, 6), "GBX-101 Plate", "laser")
block = ready(Pos(0, 0, 40) * Box(20, 20, 20), "GBX-102 Block", "mill")
result = Compound(label="GBX-000 Gearbox", children=[plate, block])
'''
# What a project can say of the account it was made with: {name} as it is, {short} as Windows shortens it in a path.
SAID = [r"C:\Users\{name}\a.pdf", r"C:\\Users\\{name}\\b.pdf", "file:///C:/Users/{name}/c.pdf", "/home/{name}/d.pdf",
        r"C:\Users\{short}\e.pdf", "made by {name}", "{name}@example.com"]


def inside(data):
    """Every text that a file holds, also in the files and the streams that are packed in it."""
    yield data.decode("utf-8", "replace")
    yield data.decode("utf-16-le", "replace")
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            yield "\n".join(z.namelist()) + z.comment.decode("utf-8", "replace")
            for name in z.namelist():
                yield from inside(z.read(name))
    if data[:4] == b"%PDF":
        from pypdf import PdfReader
        from pypdf.generic import StreamObject
        reader = PdfReader(io.BytesIO(data))
        yield from (page.extract_text() for page in reader.pages)
        yield str(reader.metadata)
        for number in reader.xref_objStm.keys() | {n for some in reader.xref.values() for n in some}:
            one = reader.get_object(number)
            yield str(one)
            if isinstance(one, StreamObject) and one.get("/Subtype") != "/Image":
                yield one.get_data().decode("utf-8", "replace")


class Package(unittest.TestCase):
    """With the server and the CAD kernel. It needs report.py's documents, binder.py's `paper`, cad_query.py's
    `tables`, and the REV cell of cad_drawing.py."""

    def test_no_file_holds_the_name_of_the_account(self):
        from test_server import Server
        for account, short in ("zzperson", "ZZPERS~1"), ("max", "MAX~1"):
            with self.subTest(account), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                project, data = Path(folder, account, "project"), Path(folder, "data")
                project.mkdir(parents=True)
                said = [line.format(name=account, short=short) for line in SAID]
                model = project / "gearbox.py"
                clip = ('clip = ready(Pos(0, 0, 80) * Box(20, 20, 5), "GBX-103 Clip", "print")\n'
                        f'plate.drawing = {{"notes": {["RADIUS 0.5 MAX", *said]!r}}}\n')
                model.write_text("".join(f"# {line}\n" for line in said)
                                 + MODEL.format(hole=3).replace("result =", clip + "result =").replace("[plate, block]", "[plate, block, clip]"), "utf-8")
                (project / "requirements.md").write_text("# Needed\n\n" + "".join(f"- {line}\n" for line in said), "utf-8")
                # as the account of the person who runs the server
                server = Server("--data", str(data), env={**os.environ, **dict.fromkeys(("LOGNAME", "USER", "LNAME", "USERNAME"), account)})
                self.addCleanup(shutil.rmtree, data, True)
                try:
                    server.ok("/api/open", {"path": str(model), "wait": 600})
                    server.ok("/api/record", {"entries": [{"kind": "request", "t": 0, "text": f"{ASKED}: {'; '.join(said)}"}]})
                    made = server.ok("/api/release", {"wait": 600, "purpose": "; ".join(said)})
                    _, found = check_package(self, made["path"], Path(folder, "out"))
                finally:
                    server.close()
                kinds = {Path(name).suffix for name in found}
                self.assertLessEqual({".pdf", ".step", ".3mf", ".dxf", ".csv", ".json", ".py", ".md"}, kinds, made["open"])
                name = re.escape(account)
                # lines of a PDF break anywhere, so the spaces are taken out first
                left = re.compile(name if account == "zzperson" else
                                  rf"(?:users|home)(?:[\\/]|%5C|%2F)+{name}(?![a-z])|{name}@|madeby{name}(?![a-z])|[\\/]{name}[\\/]", re.I)
                for path, content in found.items():
                    for text in inside(content):
                        text = re.sub(r"\s", "", text)
                        self.assertIsNone(left.search(text), path)
                        self.assertNotIn(short[:-1].lower(), text.lower(), path)
                sheet = re.sub(r"\s", "", "".join(inside(found["4 Drawings/GBX-101_Plate_rev_A.pdf"])))
                self.assertIn("RADIUS0.5MAX", sheet)

    def test_release(self):
        from pypdf import PdfReader
        from test_server import Server

        def text(data):
            reader = PdfReader(io.BytesIO(data))
            return "\n".join([p.extract_text() for p in reader.pages] + [str(reader.metadata or "")])

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            project = Path(folder, "project")
            project.mkdir()
            model = project / "gearbox.py"
            model.write_text(MODEL.format(hole=3), "utf-8")
            (project / "shop.json").write_text(json.dumps({"drawing": {"tolerance": "±0.1 mm"}}), "utf-8")
            data = Path(folder, "data")
            server = Server("--data", str(data))
            self.addCleanup(shutil.rmtree, data, True)
            try:
                server.ok("/api/open", {"path": str(model), "wait": 600})
                server.ok("/api/record", {"entries": [
                    {"kind": "request", "t": 0, "text": f"{ASKED}, as in {project / 'brief.pdf'}"}]})
                made = lambda: server.ok("/api/release", {"wait": 600, "purpose": "To turn a shaft."})
                first = made()
                self.assertEqual((first["running"], first["release"], first["parts"]), (False, "A", 2), first)
                manifest, found = check_package(self, first["path"], Path(folder, "a"))
                for wanted in ("Start Here.pdf", "1 Report/Project Report.pdf", "3 Research/Research Overview.pdf",
                               "4 Drawings/Assembly.pdf", "4 Drawings/GBX-101_Plate_rev_A.pdf", "5 CAD/Source/gearbox.py",
                               "5 CAD/Parts/GBX-102_Block_rev_A.step", "7 Parts and Orders/parts.csv",
                               "6 Manufacturing/Flat Patterns/GBX-101_Plate_rev_A.dxf"):
                    self.assertIn(wanted, found, first["open"])
                open_ = [point["detail"] for point in manifest["open"]]
                self.assertEqual(len(open_), len(set(open_)), open_)  # said once for all sheets
                self.assertIn("REV", text(found["4 Drawings/GBX-101_Plate_rev_A.pdf"]))
                for name, content in found.items():
                    said = text(content) if name.endswith(".pdf") else content.decode("utf-8", "replace")
                    for secret in [*private([project, data, Path.home()]), server.token]:
                        self.assertNotIn(secret.lower(), said.lower(), name)
                    if name != "1 Report/Project Report.pdf":
                        self.assertNotIn("zebra", said, name)

                self.assertTrue(made()["unchanged"])
                before = Path(first["path"]).read_bytes()
                model.write_text(MODEL.format(hole=4), "utf-8")
                server.ok("/api/saved", {"path": str(model), "wait": 600})
                second = made()
                self.assertEqual((second["release"], second["previous"]), ("B", "A"), second)
                manifest, _ = check_package(self, second["path"], Path(folder, "b"))
                self.assertEqual({p["id"]: p["revision"] for p in manifest["parts"]}, {"GBX-101": "B", "GBX-102": "A"})
                # 36000 - π·9·6 and 36000 - π·16·6
                self.assertIn("shape: volume 35830.4 to 35698.4 mm³", second["changes"][0]["text"])
                self.assertEqual(Path(first["path"]).read_bytes(), before)
            finally:
                server.close()


if __name__ == "__main__":
    unittest.main()
