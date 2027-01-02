"""uv run --no-project --python ">=3.12,<3.15" server/test_server.py"""
import base64
import http.client
import io
import itertools
import json
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from collections import deque
from pathlib import Path
from unittest import mock

SERVER = Path(__file__).resolve().parent / "server.py"
PNG = b"\x89PNG\r\n\x1a\n" + b"picture"

PARTS = '''
import os
from build123d import *
from ocp_vscode import show, Camera, set_defaults
set_defaults(reset_camera=Camera.KEEP)
print("hello from the script \u2713")
os.write(1, b"written below Python\\n")

block = Box({size}, 20, 30)
legs = [Pos(x, 0, 0) * Cylinder(2, 10) for x in (0, 40)]
for leg in legs:
    leg.label = "leg"
side = Compound(label="side", children=legs)
side.location = Location((100, 0, 0))
flat = Rectangle(3, 4)
show(block, Compound(label="frame", children=[side]), flat)
'''


def scale_script(count, thickness=4.0):
    """`count` placed parts from about 60 shapes: plates with holes, tubes, screws and nuts."""
    return f"""
from bd_warehouse.fastener import HexNut, SocketHeadCapScrew
from build123d import *

def plate(width, thickness):
    body = Box(width, 30, thickness)
    for x in (-width / 3, 0, width / 3):
        body -= Pos(x, 0, 0) * Cylinder(3, thickness * 2)
    return body

shapes = [plate(40 + 2 * i, {thickness} if i == 0 else 4) for i in range(20)]
shapes += [Cylinder(5 + i / 2, 60) - Cylinder(3 + i / 2, 60) for i in range(20)]
sizes = ("M3-0.5", "M4-0.7", "M5-0.8", "M6-1", "M8-1.25")
shapes += [SocketHeadCapScrew(size, length=length, simple=True) for size in sizes for length in (12, 20)]
shapes += [HexNut(size, simple=True) for size in sizes]
show(*[Pos(90 * (i % 25), 90 * (i // 25), 0) * shapes[i % len(shapes)] for i in range({count})],
     names=[f"p{{i}}" for i in range({count})])
"""


class Server:
    def __init__(self, *arguments, env=None):
        self.process = subprocess.Popen(
            ["uv", "run", "--no-project", "--python", ">=3.12,<3.15", str(SERVER), "--parent-stdin", *arguments],
            env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        info = json.loads(self.process.stdout.readline())
        self.port, self.token = info["port"], info["token"]

    def request(self, path, body=None, token=None, headers=None, raw=None):
        """(status, body): parsed when it is JSON. The headers of the answer are left in `self.headers`."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=600)
        headers = {"X-Token": self.token if token is None else token, **(headers or {})}
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        connection.request("GET" if data is None else "POST", path, data, headers)
        response = connection.getresponse()
        content = response.read()
        self.headers = response.headers
        connection.close()
        if response.headers["Content-Type"] == "application/json":
            content = json.loads(content)
        return response.status, content

    def ok(self, path, body=None):
        status, content = self.request(path, body)
        assert status == 200, (status, content)
        return content

    def close(self):
        self.process.stdin.close()
        self.process.wait(20)
        self.process.stdout.close()


def glb_box(data):
    """[[x, y, z] low, high] in mm of everything a GLB file places."""
    doc = json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])
    found = []

    def times(a, b):  # 4x4, column by column
        return [sum(a[r + 4 * k] * b[k + 4 * c] for k in range(4)) for c in range(4) for r in range(4)]

    def walk(index, parent):
        node = doc["nodes"][index]
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        s, t = node.get("scale", [1, 1, 1]), node.get("translation", [0, 0, 0])
        local = node.get("matrix") or [
            (1 - 2 * (y * y + z * z)) * s[0], 2 * (x * y + z * w) * s[0], 2 * (x * z - y * w) * s[0], 0,
            2 * (x * y - z * w) * s[1], (1 - 2 * (x * x + z * z)) * s[1], 2 * (y * z + x * w) * s[1], 0,
            2 * (x * z + y * w) * s[2], 2 * (y * z - x * w) * s[2], (1 - 2 * (x * x + y * y)) * s[2], 0, *t, 1]
        here = times(parent, local)
        for primitive in doc["meshes"][node["mesh"]]["primitives"] if "mesh" in node else []:
            ends = doc["accessors"][primitive["attributes"]["POSITION"]]
            for corner in itertools.product(*zip(ends["min"], ends["max"])):
                found.append([1000 * sum(here[r + 4 * k] * v for k, v in enumerate((*corner, 1))) for r in range(3)])
        for child in node.get("children", []):
            walk(child, here)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        walk(root, [float(i % 5 == 0) for i in range(16)])
    return [[end(p[k] for p in found) for k in range(3)] for end in (min, max)]


def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
    import ctypes  # os.kill(pid, 0) would interrupt the process on Windows
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)
    code = ctypes.c_ulong()
    running = bool(handle) and kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259
    kernel.CloseHandle(handle)
    return running


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="cad-test-"))
        cls.server = Server(env={**os.environ, "LIVE_CAD_TOKEN": "from-the-environment", "SOME_API_KEY": "secret"})

    @classmethod
    def tearDownClass(cls):
        cls.server.close()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def write(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def open(self, name, text=None):
        path = str(self.folder / name) if text is None else self.write(name, text)
        return self.server.ok("/api/open", {"path": path, "wait": 600})

    def after(self, build_id):
        """The state once a build newer than `build_id` has finished."""
        for _ in range(1200):
            build = self.server.ok("/api/state")["build"]
            if build["id"] > build_id and build["status"] in ("ok", "error"):
                return self.server.ok("/api/state")
            time.sleep(0.1)
        self.fail("no new build")

    def mesh(self, name):
        """The JSON of a mesh and the whole block."""
        status, data = self.server.request(f"/api/mesh/{name}")
        self.assertEqual(status, 200)
        return json.loads(data[4:4 + struct.unpack_from("<I", data)[0]]), data

    def parts(self, state):
        """ref -> model.json entry joined with the JSON of its mesh, whose sizes are checked."""
        parts = {}
        for part in self.server.ok(f"/api/model.json?b={state['build']['shown']}")["parts"]:
            mesh, data = self.mesh(part["mesh"])
            length = struct.unpack_from("<I", data)[0]
            floats = mesh["positions"] + mesh["normals"] + mesh["lines"]
            self.assertEqual(len(data), 4 + length + 4 * (floats + mesh["indices"]))
            indices = struct.unpack_from(f"<{mesh['indices']}I", data, 4 + length + 4 * floats)
            self.assertLess(max(indices, default=-1), mesh["positions"] // 3 or 1)
            parts[part["ref"]] = {**mesh, **part}
        return parts

    def test_0_activity_words(self):
        from history import named
        top = "GBX-000 Gearbox/GBX-200 Drive Train/"
        for refs, text in (([top + "GBX-201 Input Shaft"], "Input Shaft"), ([top + "M4 Washer", top + "M4 Washer~2"], "M4 Washer ×2"),
                           ([top + "GBX-201 Input Shaft", top + "Ball~3"], "2 parts of Drive Train"),
                           (["Gearbox/A", "Gearbox/B"], "2 parts"), (["Plate~2#face3"], "Plate, face3"),
                           (["Plate#face1", "Plate#face2"], "2 faces"), (["left~wing"], "left~wing")):
            self.assertEqual(named(refs), text)

    def test_0b_static_touches_no_file_for_a_network_name(self):
        from checks import Bad
        from server import Handler
        with mock.patch.object(Path, "resolve", side_effect=AssertionError("went to the file system")):
            for name in ("\\\\127.0.0.1\\x\\y", "//127.0.0.1/x/y"):
                with self.assertRaises(Bad) as refused:
                    Handler.static(None, name)
                self.assertEqual(refused.exception.status, 404)

    def test_0c_face_colors_follow_and_are_not_lost(self):
        from look import follow_faces, read_look

        def face(z, area):
            return {"type": "plane", "center": [0, 0, z], "normal": [0, 0, 1], "area": area}

        def follow(colored, faces, height=10):
            record = {"ref": "box#face1", "color": "#f00", **colored, "origin": [0, 0, 0]}
            mesh = {"bbox": [[-10, -10, -height / 2], [10, 10, height / 2]], "faces": faces}
            follow_faces([record], lambda ref: mesh)
            return record["on"] and record["ref"]

        self.assertEqual(follow(face(5, 400), [face(10, 400)], height=20), "box#face1")  # twice as high
        self.assertFalse(follow(face(5.5, 50), [face(5, 1550)]))  # the boss is gone: not the plate under it
        self.assertEqual(follow(face(5, 100), [face(5, 125), face(5.5, 100)]), "box#face2")  # by area

        class Faces(list):
            def __iter__(self):
                raise AssertionError("looked through every face")

        self.assertEqual(follow(face(5, 400), Faces([face(5, 400)])), "box#face1")

        path = self.folder / "many.look.json"
        record = {"ref": "box#face1", "color": "#f00", **face(5, 400), "origin": [0, 0, 0]}
        for text in (json.dumps({"parts": {}, "faces": [record] * 301}), "<<<<<<< a merge"):
            path.write_text(text)
            self.assertRaises(ValueError, read_look, str(path), None)

    def test_0d_the_disk_limit_counts_builds_and_meshes_only(self):
        from history import size
        data = self.folder / "sized"
        for name, length in (("b1/log.txt", 10), ("mesh/a", 5), ("views.jsonl", 1000), ("tmp1/x", 100)):
            (data / name).parent.mkdir(parents=True, exist_ok=True)
            (data / name).write_bytes(b"x" * length)
        self.assertEqual(size(data, {"mesh", "b1"}), 5)  # no log, and nothing that cannot be freed

    def test_0e_saves_and_late_answers(self):
        import builder
        from queries import Queries

        # a save while the watcher holds the change: the build is asked for before the lock is let go
        b, gap, asked = builder.Builder(), [], []

        class Watched(threading.Condition):
            def __exit__(self, *error):
                if b.watched["a.py"] == 2 and not asked:
                    gap.append(True)
                return super().__exit__(*error)

        b.cond, b.watched, b.model = Watched(), {"a.py": 1}, {"path": "a.py"}
        b.request = lambda: asked.append(True)
        with mock.patch.object(builder, "stat", return_value=2), \
                mock.patch.object(builder.time, "sleep", side_effect=[None, None, SystemExit]):
            self.assertRaises(SystemExit, b.watcher)
        self.assertEqual((asked, gap), ([True], []))

        # a save as soon as the builder lets go of the lock stops the build it just took on
        b, taken = builder.Builder(), []

        class Saved(threading.Condition):
            def __exit__(self, *error):
                super().__exit__(*error)
                if taken and b.wanted == 1:
                    b.wanted = 2
                    if b.current:
                        b.current.kill()

        worker = mock.Mock(pid=1, dead=False)
        worker.ask.return_value = {}
        b.cond, b.data, b.wanted, b.current, b.fresh = Saved(), self.folder, 1, None, False
        b.last_id, b.model, b.catalog, b.build = 700, {"path": "a.py"}, {}, {}
        b.take, b.touch, b.drop = lambda fresh: taken.append(fresh) or worker, lambda: None, lambda w: None
        b.after_slice = lambda fresh: None
        b.run_build(1)
        worker.kill.assert_called()

        # a measurement that ends after a new build is not shown on it
        q = Queries()
        q.cond, q.build, q.data, q.measure, q.touch = threading.RLock(), {"shown": 1}, ".", None, lambda: None

        def query(job, timeout):
            q.build["shown"] = 2
            return {"measure": {"properties": {}}}

        q.query = query
        q.measure_refs("a", None)
        self.assertIsNone(q.measure)

        # a comparison whose mesh was removed while it was made is made again, not served
        q.history = {2: {"previous": 1, "meshes": set()}, 1: {}}
        q.load_parts, q.mesh = lambda number: {}, None
        (self.folder / "b2").mkdir()
        q.query = lambda job, timeout: (self.folder / "b2" / "diff.json").write_text('{"parts": [{"mesh": "gone"}]}')
        q.data = self.folder
        self.assertRaisesRegex(Exception, "no comparison", q.diff, 2)
        self.assertFalse((self.folder / "b2" / "diff.json").exists())

        # a damaged comparison is refused, and removed so that the next request makes it again
        for text in (bytes(20), b'{"parts": 3}'):
            (self.folder / "b2" / "diff.json").write_bytes(text)
            self.assertRaisesRegex(Exception, "no comparison", q.diff, 2)
            self.assertFalse((self.folder / "b2" / "diff.json").exists())

        # run code that names a face changes nothing once another build is shown
        q.build, q.model, q.shown_path, applied = {"shown": 1}, {"path": "a.py"}, "a.py", []
        q.set_look, q.set_view = lambda *a: applied.append(a), lambda *a: applied.append(a)
        q.materials = lambda: None

        def during(action):
            def query(job, timeout):
                q.build["shown"] += 1
                return {"ran": None, "actions": [action]}
            q.query = query
            return q.run("", 30)["error"]

        for action in (["look", ["box#face2"], {"color": "#f00"}], ["view", {"selection": ["box#edge1"]}]):
            self.assertIn("rebuilt during this run", during(action))
        self.assertEqual(applied, [])
        self.assertIsNone(during(["look", ["box"], {"color": "#f00"}]))
        self.assertEqual(len(applied), 1)

    def test_0f_a_color_never_moves_to_a_face_that_was_there(self):
        from look import follow_faces

        def face(normal, center, area, kind="plane"):
            return {"type": kind, "center": list(center), "normal": normal and list(normal), "area": area}

        def box(x, y, z):
            return [face((s, 0, 0), (s * x / 2, 0, 0), y * z) for s in (-1, 1)] + [
                face((0, s, 0), (0, s * y / 2, 0), x * z) for s in (-1, 1)] + [
                face((0, 0, s), (0, 0, s * z / 2), x * y) for s in (-1, 1)]

        def mesh(faces, size=(40, 40, 10)):
            return {"bbox": [[-v / 2 for v in size], [v / 2 for v in size]], "faces": faces}

        def record(of):
            return {"ref": "p#face1", "color": "#f00", **of, "origin": [0, 0, 0]}

        def follow(colored, old, new):
            colored = record(colored) if "ref" not in colored else colored
            follow_faces([colored], lambda ref: new, lambda ref: old)
            return colored["on"] and new["faces"][int(colored["ref"].split("#face")[1]) - 1]

        # a face that grows as it moves keeps its color: a larger cube, a box of another shape
        for size in ((30, 30, 30), (50, 40, 30)):
            old = mesh(box(20, 20, 20) if size[0] == 30 else box(40, 40, 20))
            new = mesh(box(*size), size)
            for i, was in enumerate(old["faces"]):
                self.assertEqual(follow(was, old, new), new["faces"][i], (size, i))

        # a removed hole leaves its twin alone, and gets its color back
        hole, twin = (face(None, (x, 0, 0), 90, "cylinder") for x in (-10, 10))
        both, one = mesh([hole, twin]), mesh([twin])
        colored = record(hole)
        self.assertFalse(follow(colored, both, one))
        self.assertFalse(follow(colored, one, one))
        self.assertEqual(follow(colored, one, both), hole)

        # a removed boss leaves the plate under it alone, though that face changed
        boss, under = face((0, 0, 1), (0, 0, 6), 400), face((0, 0, 1), (0, 0, 5), 1200)
        self.assertFalse(follow(boss, mesh([boss, under]), mesh([face((0, 0, 1), (0, 0, 5), 1600)])))
        # a narrower bore keeps its color, which does not go to the outer wall of the same size
        bore, outer, narrow = (face(None, (0, 0, 0), a, "cylinder") for a in (500, 628, 377))
        self.assertEqual(follow(bore, mesh([bore, outer]), mesh([outer, narrow])), narrow)
        self.assertFalse(follow(bore, mesh([bore, outer]), mesh([outer])))

    def test_0g_following_300_colors_on_5000_faces_is_quick(self):
        from look import follow_faces

        def face(i, z):
            return {"type": "plane", "center": [i % 100, i // 100, z], "normal": [0, 0, 1], "area": 1.0}

        old, new = ({"bbox": [[0, 0, 0], [100, 50, 20]], "faces": [face(i, z) for i in range(5000)]} for z in (1, 1.5))
        records = [{"ref": f"p#face{i + 1}", "color": "#f00", **face(i, 1), "origin": [50, 25, 10]} for i in range(150)]
        records += [{**r, "area": 1e9} for r in records[:75]] + [{**r, "center": [r["center"][0], -900, 1]}
                                                               for r in records[:75]]
        start = time.monotonic()
        follow_faces(records, lambda ref: new, lambda ref: old)
        self.assertLess(time.monotonic() - start, 5)  # 18 s without the index; a test machine can be slow
        self.assertEqual([r["on"] for r in records], [True] * 150 + [False] * 150)

    def test_0h_workers_and_the_folder_lock(self):
        import pool
        from cad_memory import left, memory
        from checks import Bad
        from history import lock

        with mock.patch.object(pool.subprocess, "Popen", side_effect=OSError("no")) as started:
            pool.Worker(Path("."))
        self.assertIn("--frozen", started.call_args[0][0])  # the lock file binds

        # a worker still importing is not waited for when the server stops
        worker = pool.Worker.__new__(pool.Worker)
        worker.pid, worker.process = None, mock.Mock()
        worker.kill(now=True)
        worker.process.kill.assert_called()
        worker.process.wait.assert_not_called()

        # a job that takes too much memory is stopped
        self.assertGreater(memory(os.getpid()), 1_000_000)
        worker.pid, worker.replies = os.getpid(), queue.Queue()
        worker.process.poll.return_value = 0  # or kill would end this process
        with mock.patch.object(pool, "MEMORY_LIMIT", 1000):
            self.assertRaisesRegex(Bad, "too much memory", worker.ask, {}, 30)
        self.assertGreater(left(), 1_000_000)
        with mock.patch.object(pool, "LARGE", 1000), mock.patch.object(pool, "left", return_value=1):
            self.assertRaisesRegex(Bad, "the computer ran out of memory", worker.ask, {}, 30)
        self.assertRaises(queue.Empty, worker.ask, {}, 1.2)

        # a lock that an old server lets go of in a moment is waited for
        folder = self.folder / "locked"
        folder.mkdir()
        held = lock(folder)
        self.assertIsNone(lock(folder))
        threading.Timer(0.5, held.close).start()
        taken = lock(folder, 5)
        self.assertIsNotNone(taken)
        taken.close()

    def test_1_refusals(self):
        server = self.server
        self.assertEqual(server.token, "from-the-environment")
        lock = subprocess.run(["uv", "lock", "--check", "--script", str(SERVER.with_name("worker.py"))],
                              capture_output=True, text=True)
        self.assertTrue(SERVER.with_name("worker.py.lock").is_file() and lock.returncode == 0, lock.stderr)
        self.assertEqual(server.request("/api/state", token="wrong")[0], 403)
        self.assertEqual(server.request("/api/view", {"explode": 1}, token="")[0], 403)
        self.assertEqual(server.request("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(server.request("/", headers={"Host": "evil.example"})[0], 403)
        for path in ("/static/../server.py", "/static/..%2fserver.py", "/static/..%5cserver.py",
                     "/static/%2e%2e/worker.py", "/static//etc/passwd"):
            self.assertEqual(server.request(path)[0], 404, path)
        for body in ({"path": "relative.py"}, {"path": str(SERVER.with_suffix(".txt"))}, {"path": 3}):
            self.assertEqual(server.request("/api/open", body)[0], 400, body)
        self.assertEqual(server.request("/api/view", raw=b" " * 1_000_001)[0], 400)
        self.assertEqual(server.request("/api/mesh/..%2f..%2fx")[0], 400)
        server.request("/")
        self.assertIn("default-src 'none'", server.headers["Content-Security-Policy"])
        self.assertIn("'sha256-", server.headers["Content-Security-Policy"])
        server.request("/api/state", token="wrong")
        self.assertEqual(server.headers["X-Content-Type-Options"], "nosniff")
        self.assertIsNone(server.headers["Access-Control-Allow-Origin"])

    def test_1b_a_burst_of_connections(self):
        from server import Handler, Server as Listening
        server = Listening(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        connections = []
        for _ in range(100):  # all of them wait at once: nothing accepts yet
            connections.append(http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5))
            connections[-1].connect()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        answers = []
        for connection in connections:
            connection.request("GET", "/")
            answers.append(connection.getresponse().status)
            connection.close()
        self.assertEqual(answers, [200] * 100)

    def test_2_view_validation(self):
        server = self.server
        before = server.ok("/api/state")
        for body in ({"nonsense": 1}, {"explode": 2}, {"explode": True}, {"mode": "solid"},
                     {"highlight": {"a": "url(x)"}}, {"highlight": {"a": "red; x"}},
                     {"moves": {"a": {"position": [0, 0, 0]}}}, {"section": {"axis": "w", "offset": 0, "flip": False}},
                     {"goto": {"zoom": 0}}, {"camera": {"position": [0, 0, 1e999]}}, {"explode": 0, "by": "a b"},
                     {"explode": 0.5, "hidden": [1]}):
            self.assertEqual(server.request("/api/view", body)[0], 400, body)
        self.assertEqual(server.ok("/api/state")["view"], before["view"])
        state = server.ok("/api/view", {"explode": 0.5, "highlight": {"a": "#f00"}, "by": "test"})
        self.assertEqual((state["view"]["explode"], state["view"]["by"]), (0.5, "test"))
        self.assertGreater(state["rev"], before["rev"])

    def test_3_build_measure_change(self):
        state = self.open("parts.py", PARTS.format(size=10))
        build = state["build"]
        self.assertEqual(build["status"], "ok", build)
        self.assertIn("hello from the script \u2713", build["log"])
        self.assertIn("written below Python", build["log"])
        parts = self.parts(state)
        self.assertEqual(sorted(parts), ["block", "flat", "frame/side/leg", "frame/side/leg~2"])
        self.assertAlmostEqual(parts["block"]["volume"], 6000, places=6)
        self.assertEqual(parts["flat"]["volume"], 0)
        self.assertAlmostEqual(parts["frame/side/leg~2"]["center"][0], 140, places=6)  # moved by its parent
        self.assertEqual(parts["frame/side/leg"]["mesh"], parts["frame/side/leg~2"]["mesh"])  # copies share
        self.assertAlmostEqual(parts["frame/side/leg~2"]["matrix"][12], 140, places=6)
        self.assertIsNone(parts["block"]["matrix"])
        block = parts["block"]
        right = next(i for i, f in enumerate(block["faces"], 1) if abs(f["center"][0] - 5) < 1e-6)
        left = next(i for i, f in enumerate(block["faces"], 1) if abs(f["center"][0] + 5) < 1e-6)
        top = next(i for i, f in enumerate(block["faces"], 1) if abs(f["center"][2] - 15) < 1e-6)
        for got, want in zip(block["faces"][right - 1]["normal"], (1, 0, 0)):
            self.assertAlmostEqual(got, want, places=5)

        answer = self.server.ok("/api/measure", {"a": f"block#face{right}", "b": f"block#face{left}"})
        self.assertAlmostEqual(answer["distance"], 10, places=6)
        self.assertAlmostEqual(answer["angle"], 0, places=6)
        answer = self.server.ok("/api/measure", {"a": f"block#face{right}", "b": f"block#face{top}"})
        self.assertAlmostEqual(answer["angle"], 90, places=6)
        side = lambda ref: next(i for i, f in enumerate(parts[ref]["faces"], 1) if f["type"] == "cylinder")
        a, b = (f"{ref}#face{side(ref)}" for ref in ("frame/side/leg", "frame/side/leg~2"))
        answer = self.server.ok("/api/measure", {"a": a, "b": b})
        self.assertAlmostEqual(answer["axis_distance"], 40, places=6)
        self.assertAlmostEqual(answer["distance"], 36, places=6)
        self.assertEqual(self.server.request("/api/measure", {"a": "block#face99"})[0], 400)
        self.server.ok("/api/export", {"path": str(self.folder / "again.step")})

        note = self.server.ok("/api/notes", {"text": "too thin", "ref": "block#face1"})
        self.assertTrue(self.server.ok("/api/notes/done", {"id": note["id"]})["done"])

        # saving rebuilds; the changed part loses its move and face refs, the others keep theirs
        move = {"position": [1, 2, 3], "rotation": [0, 0, 90]}
        self.server.ok("/api/view", {"moves": {"block": move, "flat": move},
                                     "selection": ["block#face1", "block", "gone", "flat#face1"]})
        self.write("parts.py", PARTS.format(size=12))
        state = self.after(build["id"])
        self.assertEqual(state["build"]["change"]["changed"], ["block"])
        self.assertAlmostEqual(state["build"]["change"]["volume"], 1200, places=6)
        self.assertEqual(state["build"]["previous"], build["shown"])
        self.assertEqual(list(state["view"]["moves"]), ["flat"])
        self.assertEqual(state["view"]["selection"], ["block", "flat#face1"])

        activity = {a["text"]: a["detail"] for a in state["activity"]}
        self.assertEqual(activity.get("Changed block"), "Changed: block\nVolume: +1200 mm³")
        history = self.server.ok("/api/history")["builds"]
        self.assertEqual([h["id"] for h in history][-2:], [build["shown"], state["build"]["shown"]])
        self.assertEqual(history[-1]["change"]["changed"], ["block"])

        state = self.open("again.step")
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertIn("frame/side/leg~2", " ".join(self.parts(state)))
        # The library, not the server's module of the same name, for a model without a script too.
        self.assertIn("library", self.server.ok("/api/run", {"code": "import strength\nstrength.__file__", "timeout": 120})["output"])

    def test_4_errors_keep_the_last_good_model(self):
        self.write("helper.py", "def size():\n    return 2\n")
        good = ("from build123d import *\nfrom helper import size\n"
                "with BuildPart() as cube:\n    Box(size(), size(), size())\n")
        state = self.open("uses.py", good)
        self.assertEqual(list(self.parts(state)), ["cube"], state["build"])  # no show(), no result
        shown = state["build"]["shown"]

        self.write("helper.py", "def size():\n    return 1 / 0\n")  # an imported module is watched too
        build = self.after(state["build"]["id"])["build"]
        self.assertEqual((build["status"], build["shown"]), ("error", shown))
        self.assertEqual((Path(build["error"]["file"]).name, build["error"]["line"]), ("helper.py", 2))
        self.assertIn("ZeroDivisionError", build["error"]["message"])

        self.write("helper.py", "def size():\n    return 3\n")
        state = self.after(build["id"])
        self.assertAlmostEqual(state["build"]["summary"]["volume"], 27, places=6)
        shown = state["build"]["shown"]

        build = self.open("uses.py", "from build123d import *\n\nresult = Box(1, 1, 1\n")["build"]
        self.assertEqual((build["status"], build["shown"], build["error"]["line"]), ("error", shown, 3), build)
        self.assertIn("SyntaxError", build["error"]["message"])
        build = self.open("uses.py", "from build123d import *\nresult = Box(1, 1, 1)\nresult.material = '6061'\n")["build"]
        self.assertIn("unknown material '6061', did you mean alu_g6061_t6?", build["error"]["message"])

    def test_5_latest_save_wins(self):
        marker = self.folder / "running"
        slow = ("import pathlib, time\nfrom build123d import *\n"
                f"pathlib.Path({str(marker)!r}).touch()\ntime.sleep(250)\nresult = Box(1, 1, 1)\n")
        self.server.ok("/api/open", {"path": self.write("slow.py", slow), "wait": 0})
        for _ in range(3000):
            if marker.exists():
                break
            time.sleep(0.1)
        self.assertTrue(marker.exists())
        start = time.monotonic()
        self.write("slow.py", "from build123d import *\nresult = Box(2, 2, 2)\n")
        for _ in range(2000):
            build = self.server.ok("/api/state")["build"]
            if build["status"] == "ok" and abs(build["summary"]["volume"] - 8) < 1e-6:
                break
            time.sleep(0.1)
        self.assertAlmostEqual(build["summary"]["volume"], 8, places=6)
        self.assertLess(time.monotonic() - start, 200)  # the 250 s sleep was not waited for

    def test_6_crash_and_empty(self):
        build = self.open("crash.py", "import os\nprint('going')\nos._exit(3)\n")["build"]
        self.assertEqual(build["status"], "error")
        self.assertIn("crashed", build["error"]["message"])
        self.assertIn("going", build["log"])
        build = self.open("nothing.py", "x = 1\n")["build"]
        self.assertIn("no shapes", build["error"]["message"])

        builds = self.server.ok("/api/history")["builds"]
        state = self.open("fresh.py", "from build123d import *\nresult = Compound(label='PMP-000 Water Pump')\n")
        self.assertEqual((state["build"]["status"], state["model"]["title"]), ("new", "PMP-000 Water Pump"), state["build"])
        self.assertEqual(self.server.ok("/api/history")["builds"], builds)
        ran = self.server.ok("/api/run", {"code": "from machining import fit_size\nimport scipy.optimize\nsay('Bearing seats')\nhull = make_hull(Circle(1).edges())  # build123d loads SciPy only now\nlen(parts), hull.area, fit_size(22, 'press')", "timeout": 120})
        self.assertIsNone(ran["error"], ran)
        self.assertIn("Bearing seats", [line["text"] for line in self.server.ok("/api/state")["activity"][-2:]])
        self.write("fresh.py", "from build123d import *\nresult = Compound(label='PMP-000 Water Pump', children=[Box(1, 1, 1)])\n")
        self.assertEqual(self.server.ok("/api/state?wait=60")["build"]["status"], "ok")
        # How many made parts came in one save: copies, bought parts, blocks of a layout, and new names or places are none.
        group = lambda top, *names: (f"from build123d import *\nresult = Compound(label='{top}', children=[" + ", ".join(
            f"Pos({3 * i}) * Box(1, 1, 1)" for i in range(len(names))) + "])\n"
            f"for part, name in zip(result.children, {names!r}):\n    part.label = name\n")
        self.open("whole.py", "from build123d import *\nresult = Compound(label='PMP-000 Water Pump')\n")
        plates = "PMP-101 Plate", "PMP-102 Cover", "PMP-102 Cover", "Screw", "PMP-200 Motor"
        for names, count in (((*plates,), 2), ((*plates, "PMP-201 Shaft"), 1), (("PMP-101 Front Plate", *plates[1:], "PMP-201 Shaft"), 0)):
            self.write("whole.py", group("PMP-000 Water Pump" if count else "PMP-000 Pump", *names))
            build = self.server.ok("/api/state?wait=60")["build"]
            self.assertEqual((build["status"], build["at_once"]), ("ok", count), build)
        self.assertEqual(self.open("old.py", group("PMP-000 Water Pump", *plates))["build"]["at_once"], 0)  # an older design that is opened

        # a history entry that cannot be written: the build is good all the same
        state = self.open("full.py", "import os, sys\nfrom build123d import *\nresult = Box(1, 1, 1)\n"
                          "os.makedirs(os.path.join(os.path.dirname(sys.pycache_prefix), 'entry.part'))\n")
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertIn(state["build"]["shown"], [b["id"] for b in self.server.ok("/api/history")["builds"]])

    def test_6g_rest_lets_the_idle_workers_go_and_the_next_question_still_works(self):
        self.open("rest.py", "from build123d import *\nresult = Box(1, 1, 1)\n")
        self.server.ok("/api/rest", {})
        self.assertEqual(self.server.ok("/api/run", {"code": "len(parts)", "timeout": 120})["output"].strip(), "1")
        # A session starts again: the changed file is opened, and the rest arrives while it builds.
        path = self.write("rest.py", "from build123d import *\nresult = Box(1, 1, 2)\n")
        self.server.ok("/api/open", {"path": path, "wait": 0})
        self.server.ok("/api/rest", {})
        build = self.server.ok("/api/state?wait=120")["build"]
        self.assertEqual((build["status"], round(build["summary"]["volume"], 6)), ("ok", 2))
        self.assertFalse(self.server.ok("/api/check", {"wait": 120})["checks"]["running"])

    def test_6i_a_script_can_bend_sheet_metal_and_its_own_module_wins_over_the_library(self):
        bent = ("from build123d import *\nfrom sheet_metal import Sheet\nsheet = Sheet(2, 2)\n"
                "sheet.panel(Rectangle(40, 30)).flange('right', 20)\nresult = sheet.folded()\n")
        state = self.open("bent.py", bent)
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertEqual([os.path.basename(f) for f in state["model"]["files"]], ["bent.py"])
        self.write("sheet_metal.py", "from build123d import *\nclass Sheet:\n    def __init__(self, *a): pass\n"
                   "    def panel(self, face): return self\n    def flange(self, *a): pass\n    def folded(self): return Box(1, 1, 1)\n")
        try:
            self.assertAlmostEqual(self.open("bent.py", bent)["build"]["summary"]["volume"], 1, places=6)
        finally:
            (self.folder / "sheet_metal.py").unlink()

    def test_6h_a_save_just_made_is_built_before_the_answer(self):
        self.open("saved.py", "from build123d import *\nresult = Box(1, 1, 1)\n")
        self.write("saved.py", "from build123d import *\nresult = Box(2, 2, 2)\n")
        build = self.server.ok("/api/state?wait=60")["build"]  # at once: the watcher has not seen it
        self.assertEqual((build["status"], round(build["summary"]["volume"])), ("ok", 8), build)

    def test_6i_many_solids_nested_builders_and_long_refs(self):
        state = self.open("solids.py", """from build123d import *
balls = Compound([Pos(x * 5, y * 5, 0) * Solid.make_sphere(1) for x in range(12) for y in range(12)])
pins = Compound([Pos(x * 5, y * 5, 10) * Solid.make_cylinder(1, 3) for x in range(12) for y in range(12)])
show(balls, pins, names=["balls", "pins"])
""")
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        answer = self.server.ok("/api/measure", {"a": "balls", "b": "pins"})
        self.assertAlmostEqual(answer["distance"], 9, places=6)

        state = self.open("nested.py", """from build123d import *
with BuildPart() as body:
    Box(40, 40, 10)
    with BuildSketch() as sk:
        Circle(2)
    with Locations((0, 0, 5)):
        with BuildPart() as boss:
            Cylinder(5, 10)
""")
        self.assertEqual(list(self.parts(state)), ["body"], state["build"])

        state = self.open("deep.py", """from build123d import *
def nest(n, leaves):
    group = leaves
    for i in range(n):
        group = [Compound(label=f"level{i:02}" + "x" * 60, children=group)]
    return group[0]
show(*[nest(12, [Box(1, 1, 1)]) for _ in range(2)])
""")
        refs = list(self.parts(state))
        self.assertEqual(len(set(refs)), 2, state["build"])
        self.assertLessEqual(max(map(len, refs)), 310)
        self.assertTrue(all("level00" in r for r in refs), refs)  # the last levels are kept

    def test_6j_a_resized_face_keeps_its_color_in_the_file_too(self):
        script = "from build123d import *\nbox = Box({0}, {0}, {0})\n"
        state = self.open("grows.py", script.format(20))
        parts = self.parts(state)
        top = lambda parts: next(f"box#face{i}" for i, f in enumerate(parts["box"]["faces"], 1) if f["normal"][2] > 0.9)
        self.assertEqual(self.look([top(parts)], color="#f00")[0], 200)
        for side in (30, 44):
            self.write("grows.py", script.format(side))
            state = self.after(state["build"]["id"])
            self.assertEqual(state["look"], {top(self.parts(state)): {"color": "#f00"}}, side)
        stored = json.loads((self.folder / "grows.look.json").read_text())["faces"]
        self.assertAlmostEqual(stored[0]["area"], 44 * 44, places=6)
        self.assertEqual(self.open("grows.py")["look"], state["look"])

    def test_6a_what_a_script_shows(self):
        script = """from build123d import *
with BuildPart(Plane.XZ.offset(50)) as post:
    Box(10, 20, 30)
odd = Pos(40) * Box(1, 1, 1)
odd.label = "a\\u2028b" + "c" * 100
loose = Rot(0, 0, 45) * Rectangle(10, 10).wire()
shell = Pos(100) * Box(20, 20, 20)
ball = Pos(100) * Sphere(3)
placed = Pos(10, 20, 50) * Box(4, 6, 8)
sheet = Pos(0, 0, 90) * Rectangle(5, 5)
twins = [Pos(x, 60, 0) * Box(2, 2, 2) for x in (0, 10, 20)]
twins[0].color, twins[1].color = Color("red"), Color("blue")
show(post, odd, loose, shell, ball, placed, sheet, *twins,
     names=["post", None, "loose", "shell", "ball", "placed", "sheet", "Tr\u00e4ger", "right", "spacer"],
     colors=[Color("red")])
"""
        state = self.open("shows.py", script)
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        parts = self.parts(state)
        self.assertEqual([round(v) for v in (parts["post"]["bbox"][0][1], parts["post"]["bbox"][1][1])], [-65, -35])
        self.assertEqual(parts["post"]["color"], "#ff0000")
        self.assertIn("a_b" + "c" * 77, parts)
        self.assertAlmostEqual(parts["loose"]["bbox"][1][0], 7.071, places=2)

        measured = self.server.ok("/api/measure", {"a": "shell", "b": "ball"})
        self.assertEqual(measured["distance"], 0)
        whole = self.server.ok("/api/measure", {"a": "shell"})["properties"]["a"]
        self.assertEqual((round(whole["volume"]), len(whole["faces"])), (8000, 6))
        kept = self.server.ok("/api/state")["measure"]["properties"]["a"]
        self.assertEqual((round(kept["volume"]), "faces" in kept), (8000, False))

        def export(path, **more):
            return self.server.request("/api/export", {"path": str(self.folder / path), **more})

        self.assertEqual(export("placed.glb", refs=["placed"])[0], 200)
        low, high = glb_box((self.folder / "placed.glb").read_bytes())
        self.assertEqual([round(v) for v in (low[1], high[1], low[2], high[2])], [46, 54, -23, -17])

        refs = ["Tr\u00e4ger", "right", "spacer"]
        for name in ("twins.glb", "twins.step"):
            self.assertEqual(export(name, refs=refs)[0], 200)
        glb = (self.folder / "twins.glb").read_bytes()
        doc = json.loads(glb[20:20 + struct.unpack_from("<I", glb, 12)[0]])
        self.assertEqual({m["name"] for m in doc["meshes"]}, set(refs))
        step = (self.folder / "twins.step").read_text("utf-8", "replace")
        self.assertEqual(len(re.findall(r"PRODUCT\('(?:right|spacer)'", step)), 2)

        status, answer = export("sheet.3mf")
        self.assertEqual(status, 400, answer)
        self.assertRegex(answer["error"], "solids only.*sheet")

    def test_6g_a_step_file_opens_no_other_file(self):
        script = """from build123d import *
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_StepModelType
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFDoc import XCAFDoc_DocumentTool
doc = TDocStd_Document(TCollection_ExtendedString("XmlOcaf"))
tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
tool.AddShape(Compound([Box(1, 1, 1), Pos(3) * Box(2, 2, 2)]).wrapped, True)
tool.UpdateAssemblies()
writer = STEPCAFControl_Writer()
writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs, "ext_")
writer.Write("refers.step")
result = Box(1, 1, 1)
"""
        self.assertEqual(self.open("writes.py", script)["build"]["status"], "ok")
        build = self.open("refers.step")["build"]
        self.assertEqual(build["status"], "error", build["summary"])
        self.assertIn("refers to other files", build["error"]["message"])

        # beside a STEP file, a Python file is not one of the modules `run` can import
        bare = self.folder / "bare"
        bare.mkdir()
        self.assertEqual(self.open("plain.py", "from build123d import *\nresult = Box(1, 1, 1)\n")["build"]["status"], "ok")
        self.assertEqual(self.server.request("/api/export", {"path": str(bare / "vendor.step")})[0], 200)
        (bare / "statistics.py").write_text("raise SystemExit('planted')\n")
        self.assertEqual(self.open("bare/vendor.step")["build"]["status"], "ok")
        answer = self.server.ok("/api/run", {"code": "import statistics\nstatistics.mean([1, 3])"})
        self.assertEqual((answer["output"], answer["error"]), ("2\n", None))

    def look(self, refs, **values):
        return self.server.request("/api/look", {"refs": refs, **values})

    def test_6b_look_mass_and_materials(self):
        script = ("from build123d import *\nbox = Box(20, 20, 10)\n{turn}"
                  "peg = Pos({x}, 0, 0) * Box(10, 10, 10)\npeg.material = 'aluminum'\n")
        # The build says whether the script chose a color, and which parts are a library's.
        said = self.parts(self.open("painted.py", "from build123d import *\nfrom bd_warehouse.fastener import SocketHeadCapScrew\n"
                                    "from bd_materials.finishes import zinc_plate\nfrom bd_materials.materials.metals import mild_steel\n"
                                    "lid = Box(5, 5, 5)\nlid.material, lid.color = 'aluminum', Color('red')\n"
                                    "pin = Pos(20) * Box(5, 5, 5)\npin.material = 'aluminum'\n"
                                    "screw = Pos(40) * SocketHeadCapScrew('M5-0.8', 12, 'iso4762', simple=True)\nscrew.label = 'screw'\n"
                                    "zinc = Pos(60) * SocketHeadCapScrew('M5-0.8', 12, 'iso4762', simple=True)\n"
                                    "zinc.label, zinc.material = 'zinc', mild_steel(finish=zinc_plate())\n"))
        self.assertEqual([(said[n]["painted"], "catalog" in said[n]) for n in ("lid", "pin")], [(True, False), (False, False)])
        self.assertTrue(said["screw"]["catalog"])
        self.assertEqual(said["screw"]["color"], "#2c2e33")  # black oxide, as sold; the library says zinc
        self.assertNotEqual(said["zinc"]["color"], "#2c2e33")  # the script's finish wins
        state = self.open("look.py", script.format(turn="", x=40))
        build = state["build"]
        parts = self.parts(state)
        self.assertEqual((parts["peg"]["material"], parts["peg"]["density"]), ("alu_g6061_t6", 2.7))
        self.assertEqual(parts["peg"]["color"], "#d4d7db")  # like aluminum, not the catalog's near white
        self.assertIsNone(parts["box"]["material"])
        self.assertEqual(state["mass"]["missing"], ["box"])
        self.assertAlmostEqual(state["mass"]["total"], 2.7, places=6)

        catalog = self.server.ok("/api/materials")
        self.assertEqual([m["name"] for m in catalog if not m["color"] or m["color"] == "#ffffff"], [])
        titles = {m["name"]: m["title"] for m in catalog}
        self.assertEqual(titles["alloysteel_g4140_quenched_tempered"], "Alloy Steel 4140, Quenched and Tempered")
        self.assertEqual(titles["alu_g6061_t6"], "Aluminum 6061-T6")
        colors = {m["name"]: m["color"] for m in catalog}
        self.assertEqual([colors[n] for n in ("mildsteel_g1018_cold_drawn", "gold_pure", "silver_pure", "hardwood_oak",
                                              "engineeredwood_mdf", "hardwood_beech")],
                         ["#565a61", "#f2cc6c", "#eeeeec", "#b8925f", "#b29370", "#c79e73"])
        petg = next(m for m in catalog if m["name"] == "petg_generic")
        self.assertEqual((petg["group"], petg["density"]), ("plastics", 1.27))
        for refs, values in ((["box"], {"material": "unobtainium"}), (["box"], {"density": 0}),
                             (["box"], {"opacity": 0}), (["box"], {"color": "red"}), (["nope"], {"color": "#fff"}),
                             (["box#face7"], {"color": "#fff"}), (["box#face1"], {"material": "petg"}),
                             (["box"], {}), (["box", "box#face99"], {"color": "#fff"})):
            self.assertEqual(self.look(refs, **values)[0], 400, (refs, values))
        self.assertFalse((self.folder / "look.look.json").exists())

        # part of a name is enough when it fits one material, and otherwise the answer names some
        self.assertEqual(self.look(["peg"], material="6061")[1]["look"]["peg"], {"material": "alu_g6061_t6"})
        self.assertEqual(self.look(["peg"], material=None)[1]["look"], {})
        self.assertRegex(self.look(["peg"], material="stee")[1]["error"], "did you mean .+, .+")

        face = lambda parts, ref: next(i for i, f in enumerate(parts[ref]["faces"], 1) if f["normal"][0] > 0.9)
        side, peg_side = face(parts, "box"), face(parts, "peg")
        self.assertEqual(self.look(["box"], material="PETG", opacity=0.5)[0], 200)
        status, state = self.look([f"box#face{side}", f"peg#face{peg_side}"], color="#d33")
        self.assertEqual(status, 200, state)
        self.assertEqual(state["look"]["box"], {"material": "petg_generic", "opacity": 0.5})
        self.assertAlmostEqual(state["mass"]["total"], 4 * 1.27 + 2.7, places=6)  # no rebuild needed
        time.sleep(1)
        self.assertEqual(self.server.ok("/api/state")["build"]["id"], build["id"])  # the look file is not watched

        # the same solid made another way (faces numbered differently) and a moved part: the colors follow
        other = "box = extrude(Rectangle(20, 20), amount=5, both=True)\n"
        self.write("look.py", script.format(turn=other, x=90))
        state = self.after(build["id"])
        parts = self.parts(state)
        self.assertEqual(state["look"][f"peg#face{peg_side}"], {"color": "#d33"})
        colored = [f"box#face{face(parts, 'box')}"]
        self.assertNotEqual(colored, [f"box#face{side}"])
        self.assertEqual([r for r in state["look"] if r.startswith("box#")], colored)

        status, state = self.look(["box"], material=None, density=2, opacity=None)
        self.assertEqual(state["look"]["box"], {"density": 2})
        self.assertAlmostEqual(state["mass"]["total"], 4 * 2 + 2.7, places=6)

        # a hostile file: what is invalid is ignored
        stored = json.loads((self.folder / "look.look.json").read_text())
        stored["parts"]["peg"] = {"color": "url(x)", "material": "nope", "density": -1, "opacity": 0.2}
        stored["faces"].append({"ref": "box#face1"})
        self.write("look.look.json", json.dumps(stored))
        state = self.open("look.py")
        self.assertEqual(state["look"]["peg"], {"opacity": 0.2})
        self.assertIn(colored[0], state["look"])
        self.write("look.look.json", "[" * 100000)
        self.assertEqual(self.open("look.py")["look"], {})

    def test_6ba_a_look_that_is_put_back_leaves_no_line(self):
        self.open("undo.py", "from build123d import *\na = Box(1, 1, 1)\nb = Pos(3) * Box(1, 1, 1)\n")
        start = self.server.ok("/api/check", {"wait": 300})["activity"][-1]["id"]  # its line would come between

        def lines(where):
            return [line["text"] for line in where["activity"] if line["id"] > start]

        def look(refs, **values):
            return lines(self.server.ok("/api/look", {"refs": refs, **values}))

        look(["a", "b"], material="brass")
        self.assertEqual(look(["a", "b"], color="#f00"), ["Set material, color of 2 parts"])  # one line for both
        look(["a"], material=None, color=None)  # a canceled dialog puts the parts back one by one
        self.assertEqual(look(["b"], material=None, color=None), [])
        self.assertEqual(lines(self.server.ok("/api/history")), [])

        look(["a"], color="#f00")
        self.assertEqual(len(look(["a"], color="#0f0", by="claude")), 2)  # someone else's change is its own line

    def test_6c_compare(self):
        holes = ("plate = Pos(0, 40) * (Box(80, 20, 4) - [Pos(x) * Cylinder(3, 4) for x in (-{0}, {0})])\n"
                 "loose = Pos(0, -40) * Rectangle({1}, 10).wire()\n")
        state = self.open("holes.py", "from build123d import *\n" + holes.format(30, 10))
        self.write("holes.py", "from build123d import *\n" + holes.format(35, 12))
        state = self.after(state["build"]["id"])
        self.assertEqual(sorted(state["build"]["change"]["changed"]), ["loose", "plate"])
        diff = self.server.ok(f"/api/diff.json?b={state['build']['shown']}")["parts"]
        self.assertEqual(sorted(p["side"] for p in diff if p["ref"] == "loose"), ["added", "removed"])

        sheets = ("plate = Rectangle(80, 20) - [Pos(x) * Circle(3) for x in (-{0}, {0})]\n"
                  "wire = Pos(0, 40) * Polyline((0, 0), ({1}, 5), ({2}, 5), (10, 0))\n")
        state = self.open("sheets.py", "from build123d import *\n" + sheets.format(30, 2, 8))
        self.write("sheets.py", "from build123d import *\n" + sheets.format(35, 3, 7))
        state = self.after(state["build"]["id"])
        self.assertEqual(sorted(state["build"]["change"]["changed"]), ["plate", "wire"])

        state = self.open("diff.py", "from build123d import *\nbox = Box(10, 10, 10)\ngone = Pos(30) * Box(2, 2, 2)\n")
        self.assertEqual(self.server.request(f"/api/diff.json?b={state['build']['shown']}")[0], 404)
        self.write("diff.py", "from build123d import *\nbox = Box(12, 10, 10)\n")
        state = self.after(state["build"]["id"])
        diff = self.server.ok(f"/api/diff.json?b={state['build']['shown']}")
        found = {(p["ref"], p["side"]): self.mesh(p["mesh"])[0]["volume"] for p in diff["parts"]}
        self.assertEqual(sorted(found), [("box", "added"), ("gone", "removed")])
        self.assertAlmostEqual(found["box", "added"], 200, places=6)

        # More copies before the first ones in the script: those keep their place, and only the new ones are new.
        pins = "from build123d import *\npin = lambda x: Pos(x) * Cylinder(1, 5)\nshow({}, names=['pin'] * {})\n"
        state = self.open("copies.py", pins.format("pin(0), pin(9)", 2))
        self.server.ok("/api/view", {"selection": ["pin", "pin#face1"]})
        for order, count, added, changed in ("pin(20), pin(0), pin(9)", 3, ["pin"], []), ("pin(21), pin(0), pin(9)", 3, [], ["pin"]):
            self.write("copies.py", pins.format(order, count))
            state = self.after(state["build"]["id"])
            change = state["build"]["change"]
            self.assertEqual((change["added"], change["changed"], change["removed"]), (added, changed, []))
            # The face was on the pin that has another name now.
            self.assertEqual(state["view"]["selection"], ["pin"])

    def test_6d_code_and_warm_rebuild(self):
        self.write("sizes.py", "SIDE = 10\n")
        script = ("from build123d import *\nfrom sizes import SIDE\nassert 'leak' not in globals()\n"
                  "import builtins\nassert not hasattr(builtins, 'leak')\nbuiltins.leak = 1\n"
                  "show(Box(SIDE, SIDE, SIDE), Pos(20) * Sphere(2), names=['cube', 'ball'])\n")
        state = self.open("code.py", script)
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertIn(str(self.folder / "sizes.py"), state["model"]["files"])

        def run(code, **more):
            return self.server.ok("/api/run", {"code": code, **more})

        answer = run("print(len(parts))\nround(parts['cube'].volume)")
        self.assertEqual((answer["output"], answer["error"]), ("2\n1000\n", None), answer)
        answer = run("parts['cube'].move(Location((5, 0, 0)))\nview(hidden=['ball'])\nlook('cube', color='#123456')\n"
                     "measure('cube', 'ball')['distance']")
        self.assertIsNone(answer["error"], answer)
        state = self.server.ok("/api/state")
        self.assertEqual((state["view"]["hidden"], state["view"]["by"]), (["ball"], "claude"))
        self.assertEqual(state["look"]["cube"], {"color": "#123456"})
        self.assertEqual(run("print(info['cube']['bbox'][0][0], len(info['cube']['faces']))")["output"], "-5.0 6\n")
        answer = run("view(hidden={'ball'})")
        self.assertEqual((answer["error"], self.server.ok("/api/state")["view"]["hidden"]), (None, ["ball"]))

        # claude is told of a ref that matches nothing; a group stands for its parts
        for body in ({"hidden": ["nope"]}, {"selection": ["cube", "nope#face1"]}, {"highlight": {"nope": "#f00"}}):
            self.assertEqual(self.server.request("/api/view", {**body, "by": "claude"})[0], 400, body)
        self.assertEqual(self.server.ok("/api/view", {"ghost": [], "by": "claude"})["view"]["ghost"], [])
        move = {"position": [1, 0, 0], "rotation": [0, 0, 0]}
        for body in ({"highlight": {"cube#face99": "#f00"}}, {"highlight": {"cube#nonsense": "#f00"}},
                     {"selection": ["cube#edge500"]}, {"moves": {"cube#face1": move}}, {"goto": {"fit": ["nope"]}},
                     {"goto": {"fit": ["cube#face7"]}}):
            status, answer = self.server.request("/api/view", {**body, "by": "claude"})
            self.assertEqual(status, 400, body)
            self.assertIn("no such", answer["error"])
        good = {"selection": ["cube#face6", "cube#edge12"], "goto": {"fit": ["cube", "ball#face1"]}, "by": "claude"}
        self.assertEqual(self.server.ok("/api/view", good)["view"]["goto"], {"fit": ["cube", "ball#face1"]})
        self.server.ok("/api/view", {"selection": ["cube#face99"]})  # the page's own are not refused
        self.server.ok("/api/view", {"selection": [], "goto": None})

        # questions at the same time share the warm workers
        pids = []
        asking = [threading.Thread(target=lambda: pids.append(
            run("import os, time\ntime.sleep(0.5)\nos.getpid()", timeout=300)["output"])) for _ in range(6)]
        for thread in asking:
            thread.start()
        for thread in asking:
            thread.join()
        self.assertLessEqual(len(set(pids)), 3, pids)
        answer = run("view(hidden=[])\n1 / 0")
        self.assertIn("ZeroDivisionError", answer["error"])
        self.assertEqual(self.server.ok("/api/state")["view"]["hidden"], ["ball"])  # nothing applied on error
        self.assertIn("timed out", run("print('a')\nimport time\ntime.sleep(60)", timeout=3)["error"])

        # saved: builds at once, in a warm process that has forgotten the last script's imports and builtins
        time.sleep(1)
        self.write("sizes.py", "SIDE = 11\n")
        state = self.server.ok("/api/saved", {"path": str(self.folder / "sizes.py"), "wait": 600})
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertAlmostEqual(state["build"]["summary"]["bbox"][0][0], -5.5, places=6)
        self.assertIsNone(self.server.ok("/api/saved", {"path": str(self.folder / "parts.py")}))
        times = []
        for side in (12, 13, 14):
            start, build = time.monotonic(), state["build"]["id"]
            self.write("sizes.py", f"SIDE = {side}\n")
            state = self.after(build)
            times.append(time.monotonic() - start)
            self.assertAlmostEqual(state["build"]["summary"]["bbox"][0][0], -side / 2, places=6)
        print(f"\n  save to ok with a warm worker: {', '.join(f'{t:.2f} s' for t in times)}", file=sys.stderr)

        # rebuild runs in a process that has had no job; other builds reuse a warm one
        self.write("pid.py", "import os\nfrom build123d import *\n"
                             "print(os.getpid(), os.environ.get('LIVE_CAD_TOKEN'), os.environ.get('SOME_API_KEY'))\n"
                             "result = Box(1, 1, 1)\n")
        first = self.open("pid.py")["build"]["log"]
        again = self.server.ok("/api/rebuild", {"wait": 600})["build"]["log"]
        self.assertNotEqual(first, again)
        self.assertEqual(again.split()[1:3], ["None", "None"])  # no script inherits the server's token or an access key

        # a worker stays when the script imports from folders in folders, which have no __init__.py
        deep = self.folder / "deep" / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (deep / "size.py").write_text("SIDE = 2\n")
        half = self.folder / "half" / "plates"  # and when a package fails halfway, after it took one from such a folder
        half.mkdir(parents=True)
        (half / "front.py").write_text("X = 1\n")
        (half.parent / "__init__.py").write_text("from half.plates.front import X\nraise RuntimeError('half')\n")
        pids = []
        for turn in range(5):
            build = self.open("nested.py", "import os\nfrom build123d import *\nfrom deep.a.b.c.size import SIDE\n"
                                           "try:\n    import half\nexcept RuntimeError:\n    pass\n"
                                           f"print(os.getpid())\nresult = Box(SIDE, 1, {turn + 1})\n")["build"]
            self.assertEqual(build["status"], "ok", build)
            pids.append(build["log"])
        self.assertLess(len(set(pids)), 5, pids)

        self.assertEqual(self.server.request("/api/notes", {"text": "x", "by": "a b"})[0], 400)

        line = self.server.ok("/api/activity", {"text": "Checking the wall", "by": "claude"})
        self.assertEqual((line["kind"], line["ok"]), ("note", True))

    def test_6da_the_persons_modules_win(self):
        names = ("history", "look", "app", "checks", "pool", "films", "queries", "builder", "routes", "server", "worker",
                 "binder", "checker", "report", "stock", "strength", "orders", "require")
        folder = self.folder / "mine"
        folder.mkdir()
        for name in names:
            (folder / f"{name}.py").write_text(f"WHO = 'mine {name}'\n")
        script = ("from build123d import *\n" + "".join(f"import {n}\n" for n in names)
                  + f"print([m.WHO for m in ({', '.join(names)},)])\nresult = Box(1, 1, 1)\n")
        for _ in range(2):  # the second time in a worker that has already had a job
            build = self.open("mine/uses.py", script)["build"]
            self.assertEqual(build["status"], "ok", build)
            self.assertEqual(build["log"].strip(), str([f"mine {n}" for n in names]))
        answer = self.server.ok("/api/run", {"code": "import history\nhistory.WHO"})
        self.assertEqual(answer["output"], "mine history\n", answer)

    def test_6e_export(self):
        state = self.open("out.py", "from build123d import *\nplate = Box(20, 20, 2)\nplate.label = 'plate'\n"
                          "pins = [Pos(x, 0, 5) * Cylinder(2, 8) for x in (-5, 5)]\n"
                          "show(plate, *pins, names=['plate', 'pin', 'pin'])\n")
        self.assertEqual(state["build"]["status"], "ok", state["build"])

        def export(path, **more):
            return self.server.request("/api/export", {"path": str(path), **more})

        for suffix in ("step", "stl", "3mf", "glb", "brep"):
            status, answer = export(self.folder / f"all.{suffix}")
            self.assertEqual(status, 200, answer)
            self.assertEqual((answer["files"][0]["count"], answer["files"][0]["size"] > 100), (3, True))
        self.assertEqual(export(self.folder / "all.stl")[0], 400)  # exists
        self.assertEqual(export(self.folder / "all.stl", overwrite=True, refs=["pin"])[0], 200)
        self.assertEqual(export("relative.stl")[0], 400)
        self.assertEqual(export(self.folder / "all.exe")[0], 400)
        status, answer = export(self.folder / "each", each=True, format="stl")
        self.assertEqual(status, 200, answer)
        self.assertEqual([(Path(f["path"]).name, f["count"]) for f in answer["files"]],
                         [("plate.stl", 1), ("pin.stl", 2)])
        status, data = self.server.request("/api/export?format=stl&each=1")
        self.assertEqual(status, 200, data)
        self.assertEqual(self.server.headers["Content-Disposition"], 'attachment; filename="out.zip"')
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            self.assertEqual(packed.namelist(), ["plate.stl", "pin.stl"])
        self.assertEqual(self.server.request("/api/export?format=stl&each=yes")[0], 400)
        status, data = self.server.request("/api/export?format=step&ref=pin")
        self.assertEqual((status, data[:12]), (200, b"ISO-10303-21"))
        self.assertEqual(self.server.headers["Content-Disposition"], 'attachment; filename="pin.step"')
        self.assertEqual(list(self.folder.glob(".*")), [])  # no temporary files left

        status, answer = export(self.folder / "all.pdf", by="claude")  # a sheet for the assembly, then one for each part
        self.assertEqual((status, answer["titles"]), (200, ["out", "pin", "plate"]), answer)
        self.assertIn("tolerance", [one["rule"] for one in answer["gaps"]])
        status, data = self.server.request("/api/export?format=pdf")
        self.assertEqual((status, data[:5]), (200, b"%PDF-"), data)
        self.assertGreater(int(self.server.headers["X-Gaps"]), 0)
        self.assertNotIn("gaps", export(self.folder / "again.step")[1])
        lines = [one for one in self.server.request("/api/state")[1]["activity"] if one["kind"] == "export" and "to settle" in one["text"]]
        self.assertEqual([one["by"] for one in lines], ["claude", "person"])

        # a material set in the window colors the file too
        status, looked = self.look(["pin"], material="brass")
        self.assertEqual(status, 200, looked)
        data = self.server.request("/api/export?format=step&ref=pin")[1].decode()
        red, _, blue = map(float, re.search(r"COLOUR_RGB\('',([^)]+)\)", data)[1].split(","))
        self.assertGreater(red, blue + 0.1)

        # two parts with one number, in one file and in a file for each
        state = self.open("twice.py", "from build123d import *\na, b = Box(10, 10, 5), Pos(30) * Box(12, 12, 5)\n"
                          "a.label, b.label = 'GBX-101 A', 'GBX-101 B'\nresult = Compound(label='M', children=[a, b])\n")
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        for name, more in (("twice.pdf", {}), ("twice", {"each": True, "format": "pdf"})):
            status, answer = export(self.folder / name, **more)
            self.assertEqual([sorted(one["parts"]) for one in answer["gaps"] if one["rule"] == "number"], [["GBX-101 A", "GBX-101 B"]], answer)

        # a printed part leaves with its best side up, on the bed, in the middle
        state = self.open("tee.py", "from build123d import *\nresult = Pos(50, 0, 0) * (Pos(0, 0, 10) * Box(6, 6, 20) + "
                          "Pos(0, 0, 21) * Box(40, 30, 2))\nresult.label, result.process = 'Tee', 'print'\n")
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        for folder, each in (("tee", True), ("tee.stl", False)):
            status, answer = export(self.folder / folder, **({"each": True, "format": "stl"} if each else {}))
            self.assertEqual(status, 200, answer)
            data = Path(answer["files"][0]["path"]).read_bytes()
            corners = [struct.unpack_from("<3f", data, 84 + 50 * i + 12 + 12 * j)
                       for i in range(struct.unpack_from("<I", data, 80)[0]) for j in range(3)]
            wide = max(x for x, _, z in corners if z < 1) - min(x for x, _, z in corners if z < 1)
            middle = sum(f(x for x, *_ in corners) for f in (min, max)) / 2
            self.assertEqual((round(wide), round(middle)), (40, 0) if each else (6, 50), folder)

    def test_6f_many_parts(self):
        state = self.open("scale.py", scale_script(120))
        self.assertEqual(state["build"]["summary"]["parts"], 120, state["build"])
        parts = self.server.ok(f"/api/model.json?b={state['build']['shown']}")["parts"]
        self.assertLessEqual(len({p["mesh"] for p in parts}), 55)

    def test_6ga_mass_limits(self):
        script = ("from build123d import *\nbox = Box(10, 10, 10)\nbox.label = 'box'\n"
                  "peg = Pos(20, 0, 0) * Box(10, 10, 10)\npeg.label = 'peg'\npeg.material = 'aluminum'\n"
                  "peg.max_mass = 0.0027\narm = Compound(label='arm', children=[box, peg])\n"
                  "arm.max_mass = {most}\nresult = arm\n")
        state = self.open("limits.py", script.format(most=0.004))
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        arm, peg = {"ref": "arm", "mass": 2.7, "max": 4, "missing": 1}, {"ref": "arm/peg", "mass": 2.7, "max": 2.7, "missing": 0}
        self.assertEqual(state["mass"]["limits"], [arm, peg])  # one right at its limit is kept
        model = self.server.ok(f"/api/model.json?b={state['build']['shown']}")
        self.assertEqual(model["limits"], [{"ref": "arm", "max": 4}, {"ref": "arm/peg", "max": 2.7}])
        self.assertEqual([p["limits"] for p in model["parts"]], [[0], [0, 1]])
        status, state = self.look(["arm/box"], density=2)  # no rebuild needed
        self.assertEqual(state["mass"]["limits"][0], {**arm, "mass": 4.7, "missing": 0})
        for most in ("0", "-1", "True", "'2'", "float('nan')", "float('inf')", "1e40"):
            build = self.open("limits.py", script.format(most=most))["build"]
            self.assertEqual(build["status"], "error", most)
            self.assertRegex(build["error"]["message"], "arm has a max_mass of .*in kg", most)

    def test_6gb_requirements(self):
        script = ("from build123d import *\nfrom require import require\nblock = Box(10, 10, 10)\nblock.label = 'block'\n"
                  "require(block, 'Width', size=({most}, None, None))\nrequire(block, 'Block mass', mass=0.002)\n"
                  "arm = Compound(label='arm', children=[block])\n{last}\nresult = arm\n")
        plain = self.open("plain.py", "from build123d import *\nresult = Box(1, 1, 1)\n")
        self.assertEqual(set(plain["build"]["summary"]), {"parts", "volume", "area", "bbox", "warnings"})
        state = self.open("required.py", script.format(most=9, last="require(arm, 'Arm', value=2, least=1)"))
        found = {one["name"]: (one["ok"], one["text"]) for one in state["build"]["summary"]["requirements"]}
        self.assertEqual(found, {"Width": (False, "X 10 mm, at most 9"), "Arm": (True, "2, at least 1")}, state["build"])
        self.assertEqual(state["mass"]["limits"], [{"ref": "arm/block", "name": "Block mass", "max": 2, "mass": 0, "missing": 1}])
        self.look(["arm/block"], density=3)
        # The checks of that build may have been over before it had a mass: those of the next one count it.
        self.open("required.py", script.format(most=9, last="require(arm, 'Arm', value=2, least=1)") + "# again\n")
        checks = self.server.ok("/api/check", {"wait": 300})
        self.assertEqual(checks["activity"][-1]["text"], "Checks found 2 things to look at")  # the width, and the mass
        # The arm loses what it had: said once, by the build that lost it.
        for last, dropped in ("block = None", ["Arm"]), ("block = 1", None):
            self.write("required.py", script.format(most=10, last=last))
            summary = self.server.ok("/api/state?wait=60")["build"]["summary"]
            self.assertEqual((summary.get("dropped"), [one["ok"] for one in summary["requirements"]]), (dropped, [True]))

    def test_6h_joints(self):
        script = """from build123d import *
from motion import hinge
bar, post, drum = Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER)), Pos(0, 80) * Cylinder(5, 40), Pos(0, 0, 20) * Cylinder(5, 5)
bar.label, post.label, drum.label = "Bar", "Post", "Drum"
hinge(bar, Axis.Z, "Turn", limits=(0, LIMIT))
hinge(drum, Axis.Z, "Drum", follows=("Turn", 2))
result = Compound(label="M", children=[bar, post, drum])
"""
        state = self.open("joints.py", script.replace("LIMIT", "120"))
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        for pose in ({"Turn": 121}, {"Drum": 5}, {"Other": 5}, {"Turn": "5"}, [5]):
            self.assertEqual(self.server.request("/api/view", {"pose": pose, "by": "claude"})[0], 400, pose)
        self.assertEqual(self.server.ok("/api/view", {"pose": {"Turn": 90, "Gone": 1}, "by": "page"})["view"]["pose"], {"Turn": 90})  # a page may be a build behind
        self.assertEqual(self.server.ok("/api/view", {"pose": {"Turn": 1e9}, "by": "page"})["view"]["pose"], {})  # also past a new limit
        checks = self.server.ok("/api/check", {"wait": 300})["checks"]
        self.assertEqual(len(checks["motion"]), 1, checks)
        found = checks["motion"][0]
        self.assertEqual((found["joint"], found["kind"], {found["a"], found["b"]}), ("Turn", "hinge", {"M/Bar", "M/Post"}))
        self.assertTrue(80 < found["from"] < 85 and 95 < found["to"] < 100, found)
        ran = self.server.ok("/api/run", {"code": "pose({'Turn': 90})\nview(pose={'Turn': 45})\nround(parts['M/Bar'].bounding_box().max.Y, 3), list(joints)", "timeout": 120})
        self.assertEqual((ran["output"].strip(), ran["error"]), ("(100.0, ['Turn', 'Drum'])", None))
        film = {"path": str(self.folder / "joints.mp4"), "wait": 0}
        for motion in ([{"Turn": 121}], [{"Drum": 5}], [{"Other": 5}], [5], [], "x", 1):
            self.assertEqual(self.server.request("/api/film", {**film, "motion": motion})[0], 400, motion)
        self.assertEqual(self.server.request("/api/film", {**film, "motion": [{"Turn": 90}, {}]})[0], 409)  # fine, but no page
        self.write("joints.py", script.replace("LIMIT", "30"))
        self.assertEqual(self.server.ok("/api/state?wait=60")["view"]["pose"], {})  # 45 is past its limit now
        self.write("joints.py", script.replace("LIMIT", "30").replace('"Turn", 2', '"Turning", 2'))
        self.assertIn("no joint of that name", self.server.ok("/api/state?wait=60")["build"]["error"]["message"])

    def test_6i_simulation(self):
        self.open("swing.py", '''from build123d import *
from motion import hinge
post, bar = Pos(-20, 0) * Box(10, 10, 40), Box(100, 10, 10, align=(Align.MIN, Align.CENTER, Align.CENTER))
post.label, bar.label = "Post", "Bar"
post.material = bar.material = "alu_g6061_t6"
hinge(bar, Axis.Y, "Swing", limits=(-90, 90))
result = Compound(label="M", children=[post, bar])
''')
        for body in ({}, {"code": 1}, {"code": "", "seconds": 0}, {"code": "", "seconds": 121}, {"code": "", "wait": -1},
                     {"code": "", "name": ""}, {"code": "", "name": 5}, {"code": "", "name": "../a"}, {"code": "", "name": "a" * 61}):
            self.assertEqual(self.server.request("/api/simulate", body)[0], 400, body)
        film = {"path": str(self.folder / "swing.mp4"), "wait": 0, "motion": "simulation"}
        self.assertEqual(self.server.request("/api/film", film)[0], 400)  # nothing was simulated yet
        code = "motor('Swing', torque=0.2, speed=300)\ngoal('Swing', TO)\nprint('ready')"
        wrong = self.server.ok("/api/simulate", {"code": code.replace("TO", "200"), "seconds": 1, "wait": 600})["simulation"]
        self.assertEqual((wrong["running"], wrong["summary"]), (False, None), wrong)
        self.assertRegex(wrong["error"], r"^Line 2: Swing goes from -90 to 90")
        self.server.ok("/api/simulate", {"code": code.replace("TO", "-45"), "seconds": 1, "wait": 0})
        loop = self.server.ok("/api/simulate", {"code": "while True: pass", "seconds": 1, "wait": 3})["simulation"]
        self.assertTrue(loop["running"], loop)
        run = self.server.ok("/api/simulate", {"code": code.replace("TO", "-45"), "seconds": 1, "wait": 600})["simulation"]
        self.assertNotEqual(run["id"], loop["id"])  # the endless one gave way
        self.assertEqual((run["error"], run["output"]), (None, "ready\n"), run)
        self.assertAlmostEqual(run["summary"]["joints"]["Swing"]["end"], -45, delta=1)
        # 27 g at 50 mm, held at 45 degrees, is the least that the motor gives
        self.assertGreater(run["summary"]["joints"]["Swing"]["torque"][0], 0.027 * 9.81 * 0.05 * 0.7)
        played = self.server.ok(f"/api/simulation?id={run['id']}")
        self.assertEqual((played["fps"], len(played["joints"]["Swing"]), played["joints"]["Swing"][0]), (60, 61, 0))
        self.assertEqual(self.server.request("/api/simulation?id=../x")[0], 400)
        self.assertEqual(self.server.request("/api/simulation?id=" + "0" * 16)[0], 404)
        self.assertEqual(self.server.request("/api/film", film)[0], 409)  # fine, but no page
        self.assertEqual(self.server.request("/api/film", {**film, "to": self.server.ok("/api/state")["build"]["shown"] - 1})[0], 400)

    def test_7_picture(self):
        self.assertEqual(self.server.request("/api/shot", {})[0], 409)
        page = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
        page.request("GET", f"/api/events?t={self.server.token}")
        events = page.getresponse()

        def draw():
            while True:
                if events.readline() == b"event: shot\n":
                    shot = json.loads(events.readline()[6:])
                    self.server.request(f"/api/shot/{shot['id']}", raw=PNG)
                    return

        thread = threading.Thread(target=draw)
        thread.start()
        while not self.server.ok("/api/state")["pages"]:
            time.sleep(0.1)
        answer = self.server.ok("/api/shot", {"width": 100, "height": 100})
        self.assertEqual(base64.b64decode(answer["png"]), PNG)
        thread.join()
        events.close()
        page.close()
        for _ in range(100):
            if not self.server.ok("/api/state")["pages"]:
                return
            time.sleep(0.1)
        self.fail("the closed page is still counted")

    def test_7a_record_and_report_refuse(self):
        line = {"kind": "time", "category": "Modeling", "seconds": 1}
        for entries in (None, [{**line, "seconds": -1}], [{**line, "seconds": "1"}], [{"kind": "other"}], [{"kind": "request"}], ["x"]):
            self.assertEqual(self.server.request("/api/record", {"entries": entries})[0], 400, entries)
        self.server.ok("/api/record", {"entries": [line, {"kind": "question", "question": "Which?", "answer": None}]})
        good = {"path": str(self.folder / "report.pdf"), "purpose": "", "result": ""}
        for change in ({"path": "report.pdf"}, {"path": str(self.folder / "report.txt")}, {"path": str(self.folder / "no" / "a.pdf")},
                       {"purpose": 1}, {"open": "x"}, {"plan": "free"}, {"paper": "a3"}, {"more": 1}):
            self.assertEqual(self.server.request("/api/report", {**good, **change})[0], 400, change)
        for scene in ({"view": "side"}, {"refs": "x"}, {"refs": ["no/such"]}, {"explode": 2}, {"more": 1}, []):
            self.assertEqual(self.server.request("/api/shot", {"scene": scene})[0], 400, scene)

    def test_7b_film(self):
        target = self.folder / "film.mp4"

        def film(**more):
            return self.server.request("/api/film", {"path": str(target), "wait": 0, **more})

        self.assertEqual(film()[0], 409)  # no page
        for body in ({"path": "film.mp4"}, {"path": str(self.folder / "film.exe")}, {"size": [63, 64]},
                     {"size": [641, 480]}, {"size": [8192, 64]}, {"fps": 61}, {"fps": 0}, {"seconds": 3601},
                     {"speed": 0}, {"speed": 1, "seconds": 1}, {"gap": 0}, {"camera": "x"}, {"specs": 1}, {"steps": 1}, {"nonsense": 1}, {"from": -1}, {"colors": "rainbow"},
                     {"path": str(self.folder / "no" / "film.mp4")}):
            self.assertEqual(film(**body)[0], 400, body)

        def page():
            connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=30)
            connection.request("GET", f"/api/events?t={self.server.token}")
            events = connection.getresponse()
            while not self.server.ok("/api/state")["pages"]:
                time.sleep(0.05)
            return connection, events

        def asked(events):
            while events.readline() != b"event: film\n":
                pass
            return json.loads(events.readline()[6:])

        def now():
            return self.server.ok("/api/state")["film"]

        connection, events = page()
        status, state = film(size=[640, 480], fps=24)
        self.assertEqual(status, 200, state)
        job = asked(events)
        self.assertEqual((job["seconds"], job["size"], job["camera"], job["steps"]), (30, [640, 480], "orbit", False))
        self.assertEqual(film()[0], 409)  # one at a time
        self.server.ok(f"/api/film/{job['id']}/progress", {"done": 0.4})
        self.assertEqual(now()["done"], 0.4)
        movie = b"\0\0\0\x18ftypisom" + bytes(3_000_000)
        self.assertEqual(self.server.request(f"/api/film/{job['id']}", raw=movie)[0], 200)
        self.assertEqual(target.read_bytes(), movie)
        self.assertEqual((now()["done"], now()["error"]), (1, None))
        self.assertEqual(film()[0], 400)  # exists

        film(overwrite=True, steps=True)
        job = asked(events)
        self.assertIs(job["steps"], True)
        self.assertEqual(self.server.request(f"/api/film/{job['id']}", raw=b"MZ" + bytes(100))[0], 400)
        self.assertIn("MP4", now()["error"])
        self.assertEqual(target.read_bytes(), movie)

        film(overwrite=True)
        job = asked(events)
        self.server.ok("/api/film/cancel", {})
        self.assertEqual(now()["error"], "canceled")
        self.assertEqual(self.server.request(f"/api/film/{job['id']}", raw=movie)[0], 400)

        film(overwrite=True)
        asked(events)
        events.close()
        connection.close()
        for _ in range(100):
            if now()["error"]:
                break
            time.sleep(0.1)
        self.assertIn("closed", now()["error"])
        self.assertEqual(list(self.folder.glob(".*")), [])

    def test_7c_history_outlives_a_restart(self):
        data = self.folder / "data"
        first = Server("--data", str(data))
        path = self.write("kept.py", "from build123d import *\nresult = Box(1, 1, 1)\n")
        built = first.ok("/api/open", {"path": path, "wait": 600})["build"]
        self.assertEqual(built["status"], "ok", built)
        for explode in (0.1, 0.2, 0.3, 0.4):
            first.ok("/api/view", {"explode": explode})
        time.sleep(1.5)
        second = Server("--data", str(data))  # the folder is taken
        self.assertEqual(second.ok("/api/history")["builds"], [])
        self.assertIn("Another session", second.ok("/api/state")["activity"][-1]["text"])
        second.close()
        self.write("kept.py", "from build123d import *\nresult = Box(2, 1, 1)\n")
        first.ok("/api/saved", {"path": path, "wait": 600})
        first.ok("/api/check", {"wait": 60})  # its result is a line of the activity
        history = first.ok("/api/history")
        self.assertEqual(len(history["builds"]), 2)
        views = [v["explode"] for v in history["views"]]  # the first may be a later one when the saving starts late
        self.assertEqual((len(views), views[-1]), (2, 0.4), views)
        first.close()

        with open(data / "activity.jsonl", "ab") as f:
            f.write(b'{"id": 99, "te')
        (data / "b50").mkdir()
        (data / "b50" / "entry.json").write_text('{"id": 50')  # damaged, so it is kept
        (data / "b50" / "model.json").write_text('{"parts": [{"mesh": "' + "a" * 32 + '"}]}')
        (data / "mesh" / ("a" * 32)).write_bytes(b"x")
        os.utime(data / "mesh" / ("a" * 32), (0, 0))
        (data / "b51").mkdir()  # cut off before it had an entry
        newest = max((f for f in data.glob("b*") if (f / "diff.json").exists() or (f / "entry.json").exists()
                      and f.name != "b50"), key=lambda f: int(f.name[1:]))
        (newest / "diff.json").write_bytes(bytes(100))
        self.assertEqual(list(data.glob("b*/log.txt")), [])  # read and removed
        (data / "tmp1").mkdir()
        held, taken = open(data / "run-held.txt", "w"), socket.socket()  # an open log, and a port in use
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        third = Server("--data", str(data), "--port", str(port), env={**os.environ, "LIVE_CAD_TOKEN": "old"})
        held.close()
        taken.close()
        self.assertNotEqual(third.port, port)
        self.assertNotEqual(third.token, "old")  # whoever holds the old port may be sent the old one
        self.assertEqual([(data / "tmp1").exists(), (data / "b50").exists(), (data / "b51").exists()],
                         [False, True, False])
        self.assertTrue((data / "mesh" / ("a" * 32)).exists())
        state = third.ok("/api/state")
        self.assertEqual((state["build"]["shown"], state["model"]), (None, None))
        kept = third.ok("/api/history")
        self.assertEqual(kept, history)
        old = kept["builds"][0]["id"]
        model = third.ok(f"/api/model.json?b={old}")
        self.assertEqual(third.request(f"/api/mesh/{model['parts'][0]['mesh']}")[0], 200)
        self.assertAlmostEqual(third.ok(f"/api/diff.json?b={kept['builds'][1]['id']}")["id"], kept["builds"][1]["id"])
        meshes = {n: data / "mesh" / third.ok(f"/api/model.json?b={b['id']}")["parts"][0]["mesh"]
                  for n, b in zip(("old", "new"), kept["builds"])}
        os.utime(meshes["old"], (0, 0))
        brep = Path(f"{meshes['old']}.brep")  # its mesh file is good: only the shape file is damaged
        brep.write_bytes(bytes(brep.stat().st_size))
        meshes["new"].write_bytes(bytes(meshes["new"].stat().st_size))  # as after a power cut
        state = third.ok("/api/open", {"path": path, "wait": 600})
        self.assertEqual(state["build"]["status"], "ok", state["build"])
        self.assertGreater(state["build"]["id"], 50)
        self.assertEqual(state["build"]["previous"], kept["builds"][1]["id"])
        self.assertGreater(state["activity"][-1]["id"], history["activity"][-1]["id"])
        self.assertEqual(third.ok("/api/history")["activity"][:len(history["activity"])], history["activity"])
        self.write("kept.py", "from build123d import *\nresult = Box(1, 1, 1)\n")
        state = third.ok("/api/saved", {"path": path, "wait": 600})
        self.assertGreater(meshes["old"].stat().st_mtime, 1e9)  # used again, so tidy leaves it
        answer = third.ok("/api/run", {"code": "round(parts['result'].volume)"})
        self.assertEqual((answer["output"], answer["error"]), ("1\n", None))
        cleared = third.ok("/api/history/clear", {})
        self.assertFalse((data / "b50").exists())
        after = third.ok("/api/history")
        self.assertEqual([b["id"] for b in after["builds"]], [state["build"]["previous"], state["build"]["shown"]])
        self.assertEqual((cleared["activity"], after["activity"], after["views"]), ([], [], []))
        third.close()

    def test_8_nothing_outlives_stdin(self):
        server = Server()
        pid_file = self.folder / "pid"
        path = self.write("forever.py", f"import os, pathlib, time\n"
                                        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
                                        "time.sleep(1000)\n")
        server.ok("/api/open", {"path": path, "wait": 0})
        for _ in range(3000):
            if pid_file.exists() and pid_file.read_text():
                break
            time.sleep(0.1)
        pid = int(pid_file.read_text())
        self.assertTrue(alive(pid))
        server.close()
        self.assertIsNotNone(server.process.poll())
        time.sleep(1)
        self.assertFalse(alive(pid))

    def test_9z_steps_are_made_when_asked_for(self):
        data = self.folder / "stepped-data"
        shared, self.server = self.server, Server("--data", str(data))
        self.addCleanup(setattr, self, "server", shared)
        self.addCleanup(self.server.close)
        self.open("stepped.py", "from build123d import *\nplate = Box(40, 30, 5) - Cylinder(3, 5)\n")
        build = self.server.ok("/api/state")["build"]["shown"]
        # without what the build found by itself
        for _ in range(600):
            if not self.server.ok("/api/state")["tracing"]["running"]:
                break
            time.sleep(0.1)
        for file in (data / "mesh").glob("*.steps"):
            file.unlink()
        self.assertEqual(self.server.ok(f"/api/steps?b={build}"), {})
        self.assertTrue(self.server.ok("/api/steps", {})["steps"]["running"])
        for _ in range(600):
            steps = self.server.ok("/api/state")["steps"]
            if not steps["running"]:
                break
            time.sleep(0.1)
        self.assertEqual(steps, {"build": build, "running": False, "made": 1, "left": 0, "error": None})
        [found] = self.server.ok(f"/api/steps?b={build}").values()
        self.assertEqual(self.mesh(found[-1]["mesh"])[0]["volume"], 6000)
        self.assertEqual(self.server.request("/api/steps?b=999999")[0], 404)


    def test_9y_the_parts_of_a_build_are_traced_by_themselves(self):
        holes = "[Pos(-145 + 10 * (i % 30), -45 + 10 * (i // 30), 0) * Cylinder(2, 5) for i in range(300)]"
        script = ("from build123d import *\nplate = Box(300, 100, 5) - " + holes + "\n"
                  "block = Pos(0, 100, 0) * (Box(40, 30, 10) - Pos(0, 0, 5) * Cylinder(4, 6))\n"
                  "pin = Pos(0, 200, 0) * Box(5, 5, 20)\npin.process = 'bought'\n")

        def over():
            for _ in range(600):
                if not (tracing := self.server.ok("/api/state")["tracing"])["running"]:
                    return tracing
                time.sleep(0.1)
            self.fail("the steps did not end")

        state = self.open("traced.py", script)
        self.assertTrue(state["tracing"]["running"], state["tracing"])  # the build did not wait for the steps
        build = state["build"]["shown"]
        tracing = over()
        meshes = [tracing["parts"][ref] for ref in ("plate", "block")]
        self.assertEqual((tracing["build"], list(tracing["parts"]), tracing["ready"]), (build, ["plate", "block"], meshes))
        self.assertEqual(set(self.server.ok(f"/api/steps?b={build}")), set(meshes))
        self.write("traced.py", script.replace("40, 30, 10", "40, 30, 12"))
        self.after(build)
        tracing = over()
        self.assertEqual(list(tracing["parts"]), ["block"])  # only what is new or changed
        self.assertEqual(tracing["ready"], [tracing["parts"]["block"]])


class FakeWorker:
    """Stands for a worker process: ready at once unless told otherwise."""

    ever_ready = True

    def __init__(self, data=None, script="worker.py"):
        self.pid, self.dead, self.used, self.started = 1, False, False, threading.Event()
        self.started.set()

    def ask(self, job, timeout, progress=None):
        return {"left": 0, "making": [], "overlaps": [], "loose": [], "motion": [], "unclosed": [],
                "screws": {"findings": [], "checked": 0, "skipped": []}}

    def crashed(self):
        return ""

    def kill(self, now=False):
        self.dead = True


class Rest(unittest.TestCase):
    """A session that starts again, with real workers: what it does by itself leaves none of them."""

    def test_nothing_waits_after_a_restart(self):
        import app as module
        folder = Path(tempfile.mkdtemp(prefix="cad-rest-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        (folder / "data").mkdir()
        app = module.App(folder / "data")
        self.addCleanup(app.shutdown)

        def until(ready):
            with app.cond:
                self.assertTrue(app.cond.wait_for(ready, 600), (app.build, app.checks, app.idle))

        app.rest()  # the file of its last model is gone
        until(lambda: app.build["status"] != "setup")
        self.assertEqual((app.build["status"], app.build["error"]), ("idle", None))
        self.assertTrue(app.materials()["list"])  # as the window asks for them
        until(lambda: not app.workers)
        scripts = {"error": "raise ValueError('odd')", "new": "from build123d import *\nresult = Compound(label='New')",
                   "ok": "import threading, time\nfrom build123d import *\n"  # a thread left running: the build lets its worker go
                         "threading.Thread(target=time.sleep, args=(1000,), daemon=True).start()\nresult = Box(1, 1, 1)"}
        for status, script in scripts.items():
            with self.subTest(status):
                path = folder / f"{status}.py"
                path.write_text(script, "utf-8")
                generation = app.request(str(path))
                app.rest()
                # between a build that let its worker go and its checks there is none for a moment
                until(lambda: app.done >= generation and not app.workers
                      and (app.build["status"] != "ok" or app.checks and not app.checks["running"]))
                self.assertEqual(app.build["status"], status, app.build)
        self.assertEqual((app.checks["build"], app.checks["running"], app.checks["error"]), (app.build["shown"], False, None))


class Units(unittest.TestCase):
    """Parts of the app with stand-ins for the workers: no server, no CAD kernel."""

    def setUp(self):
        import app
        import pool
        self.folder = Path(tempfile.mkdtemp(prefix="cad-unit-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.real = pool.Worker
        patch = mock.patch.object(pool, "Worker", FakeWorker)
        patch.start()
        self.addCleanup(patch.stop)
        self.app = app.App(self.folder)
        self.addCleanup(self.stop)

    def stop(self):
        with self.app.cond:
            self.app.closing = True
            self.app.cond.notify_all()

    def show(self, number_=1, path=None):
        """As if build `number_` had just been accepted."""
        with self.app.cond:
            self.app.shown_path = path or str(self.folder / "a.py")
            self.app.build.update(status="ok", shown=number_, summary={"bbox": [[0, 0, 0], [1, 1, 1]]})
            self.app.touch()

    def until(self, ready):
        with self.app.cond:
            self.assertTrue(self.app.cond.wait_for(ready, 10))

    def checked(self, number_):
        return lambda: self.app.checks and self.app.checks["build"] == number_ and not self.app.checks["running"]

    def saves(self, count):
        """Build `count` saves of one part as the builder does, with a worker that holds each for its steps
        until the checks have run. Returns every worker that was started."""
        import pool
        app, started, release, header = self.app, [], threading.Event(), {"volume": 1000, "area": 600,
                                                                         "bbox": [[0] * 3, [1] * 3], "faces": []}
        head = json.dumps(header).encode()

        class Held(FakeWorker):
            def ask(self, job, timeout, progress=None):
                if job["job"] == "traced":
                    release.wait(10)
                    return {"made": 0, "left": 0}
                if job["job"] == "check":
                    time.sleep(0.3)  # what the take of this job starts beside it has time to
                    return super().ask(job, timeout)
                mesh = f"m{job['id']}"
                (app.data / "mesh" / mesh).write_bytes(len(head).to_bytes(4, "little") + head)
                part = {"ref": "a", "label": "A", "mesh": mesh, "matrix": None, "bbox": header["bbox"], "center": [0] * 3,
                        "color": None, "material": None, "density": 1}
                Path(job["out"], "model.json").write_text(json.dumps({"parts": [part], "joints": []}), "utf-8")
                return {"held": True, "summary": {"parts": 1, "volume": 1000, "area": 600, "bbox": header["bbox"],
                                                  "warnings": []}}

        def start(*args):
            started.append(Held(*args))
            return started[-1]

        path = self.folder / "a.py"
        path.write_text("", "utf-8")
        with app.cond:  # the one that waits since the start makes way for one of these
            app.idle, app.workers = [], set()
        with mock.patch.object(pool, "Worker", start), mock.patch.object(app, "studies"):
            with app.cond:
                app.idle.append(app.spawn())
            for n in range(1, count + 1):
                release.clear()
                app.request(str(path))
                self.until(self.checked(n))
                release.set()
                self.until(lambda: not app.tracer)
        return started

    def test_live_making_starts_no_more_workers(self):
        self.assertEqual(len(self.saves(4)), 2)  # one builds and one waits

    def test_a_check_stops_the_search_when_no_worker_is_warm(self):
        app, stopped = self.app, threading.Event()
        cold, tracer = FakeWorker(), FakeWorker()
        cold.pid = None
        cold.started.clear()
        tracer.stop = stopped.set
        with app.cond:
            app.idle, app.tracer = [cold], tracer
            app.workers = {cold, tracer}
        self.show(1)
        self.assertTrue(stopped.wait(10))
        with app.cond:  # as the thread of the search gives it back
            app.tracer = None
        app.give(tracer)
        self.until(self.checked(1))

    def test_a_stop_before_its_job_is_said_again(self):
        import app  # noqa: F401  (pool is patched, so this class is the real one)
        worker = self.real.__new__(self.real)
        lines = []
        worker.process = mock.Mock(stdin=mock.Mock(write=lines.append))
        worker.replies, worker.pid, worker.halt = queue.Queue(), None, False
        worker.replies.put({"made": 0, "left": 0})
        worker.stop()  # before the thread of the search has written its job
        worker.ask({"job": "traced"}, 10)
        self.assertEqual([json.loads(line)["job"] for line in lines], ["stop", "traced", "stop"])

    def test_what_a_search_did_not_get_to_is_taken_up_again(self):
        """However a round ends early, the same worker goes on with the rest while its build is shown."""
        import films
        app, asked = self.app, []
        why = ""

        class Holds(FakeWorker):
            def ask(self, job, timeout, progress=None):
                if job["job"] != "traced":
                    return super().ask(job, timeout)
                rest = sorted(job["parts"].values())
                asked.append(rest)
                if why == "stopped" and len(asked) == 1:
                    self.halt = True
                    return {"made": 0, "left": 0, "held": True}
                if why == "one part takes all the time" and rest[0].startswith("a"):
                    return {"made": 0, "left": len(rest), "held": True}
                if rest:
                    progress({"mesh": rest[0]})  # one in each round
                return {"made": 1, "left": max(0, len(rest) - 1), "held": len(rest) > 1}

        real, short = films.left, []
        self.show(1)
        for number, why in enumerate(("out of time", "stopped", "low on memory", "one part takes all the time")):
            with self.subTest(why):
                worker, refs = Holds(), [f"{ref}{number}" for ref in "abc"]
                asked.clear()
                short[:] = [True] if why == "low on memory" else []
                with mock.patch.object(films, "left", lambda: 0 if short else real()):
                    with app.cond:
                        app.workers.add(worker)
                        app.parts = {ref: {"mesh": ref} for ref in refs}
                        app.plan_steps(1, "m.py", None)
                        app.trace(worker, 1)
                    if short:
                        time.sleep(0.5)
                        self.assertEqual((asked, app.tracing["running"]), ([], True))  # it waits
                        short.clear()
                    self.until(lambda: sorted(app.tracing["ready"]) == refs and not app.tracing["running"])
                    self.until(lambda: not app.tracer and not app.owing)

    def test_a_part_that_ends_the_search_is_not_tried_again(self):
        app, worker = self.app, FakeWorker()

        def dies(job, timeout, progress=None):
            progress({"mesh": "a"})  # done with, and the worker ends in the next one

        worker.ask = dies
        with app.cond:
            app.workers.add(worker)
            app.parts = {ref: {"mesh": ref} for ref in ("a", "b", "c")}
            app.plan_steps(1, "m.py", None)
            app.trace(worker, 1)
        self.until(lambda: not app.tracer)
        self.assertEqual(app.tracing["ready"], ["a", "b"])
        with app.cond:  # the next build changed nothing
            app.plan_steps(2, "m.py", {"added": [], "changed": []})
        owed = lambda: list(app.tracing["parts"])
        self.assertEqual(owed(), ["c"])  # only the one it never got to
        with app.cond:  # a kept part that was read again has another mesh, though the build says nothing changed
            app.parts["a"] = {"mesh": "a2"}
            app.plan_steps(3, "m.py", {"added": [], "changed": []})
        self.assertEqual(owed(), ["a", "c"])

    def test_a_worker_is_given_back_when_its_build_cannot_be_accepted(self):
        app, traced = self.app, threading.Event()

        class Held(FakeWorker):
            def ask(self, job, timeout, progress=None):
                if job["job"] == "traced":
                    traced.set()
                    return {"made": 0, "left": 0}
                return {"held": True, "summary": {}}

        path = self.folder / "a.py"
        path.write_text("", "utf-8")
        worker = Held()
        with app.cond:
            app.idle, app.workers = [worker], {worker}
        with mock.patch.object(app, "accept", side_effect=KeyError("gone")):
            app.request(str(path))
            self.until(lambda: app.build["status"] == "error")
        self.assertTrue(traced.wait(10))
        self.until(lambda: not app.tracer and worker in app.idle)

    def reported(self, pictured, drawings=False, **more):
        """The answer of a report of a model with one part, with stand-ins for its pictures and its pages."""
        from unittest import mock
        app = self.app
        self.show()
        app.parts, app.weighed = {"M/a": {"ref": "M/a"}}, {"total": 1, "missing": [], "surfaces": [], "limits": []}
        stand_ins = {"materials": lambda: None, "parts_list": lambda: ([], [], [], []), "supplies": lambda: {},
                     "pictured": pictured, "printed": lambda *a: {"pages": 1}, **more}
        with mock.patch.multiple(app, **stand_ins), mock.patch("binder.listed", lambda *a: []):
            return app.report(str(self.folder / "r.pdf"), {"drawings": drawings}, "claude")

    def test_a_save_that_fails_while_the_report_is_drawn(self):
        from checks import Bad

        def pictured(folder, name):
            with self.app.cond:
                self.app.build["status"] = "error"
            return []

        with self.assertRaisesRegex(Bad, "changed while the report was made"):
            self.reported(pictured)

    def test_a_save_that_fails_during_the_drawings_or_the_printing_is_told(self):
        from checks import Bad

        def broken(answer):
            def stand_in(*a):
                with self.app.cond:
                    self.app.build["status"] = "error"
                return answer
            return stand_in

        for more, told in (({"sheets": broken({"left": []})}, "while the report was made"), ({"printed": broken({"pages": 1})}, "while the report was printed")):
            with self.assertRaisesRegex(Bad, told):
                self.reported(lambda *a: [], drawings="sheets" in more, **more)

    def test_a_report_while_checks_run_does_not_say_that_there_are_none(self):
        with self.app.cond:
            self.app.checks = {"build": 1, "running": True}
        answer = self.reported(lambda folder, name: [])
        self.assertTrue(answer["checking"])
        self.assertNotIn("checks of this build", answer["missing"])

    def test_troubles_counts_mass_limits_that_are_over(self):
        app = self.app
        app.checks = {"overlaps": [], "loose": [], "motion": [], "making": [], "strength": [], "unclosed": ["M/Skin~2"],
                      "screws": {"findings": [{"rule": "held"}], "checked": 1, "skipped": []}}
        self.assertEqual(app.troubles(), 1)  # a screwed joint, and nothing weighed yet
        app.checks["screws"]["findings"] = []
        self.assertEqual(app.troubles(), 0)
        app.weighed = {"limits": [{"mass": 5, "max": 4, "missing": 1}, {"mass": 4, "max": 4, "missing": 0}]}
        self.assertEqual(app.troubles(), 1)
        app.build["shown"] = 1
        checks = {**app.checks, "build": 1, "running": False, "seconds": 1, "error": None}
        app.checks = checks
        self.assertEqual([app.checked()[k] for k in ("limits", "over", "open", "unclosed")], [2, 1, 0, ["Skin"]])
        # one finding can hold pairs of parts with other numbers, and lists only the first 50
        app.checks["overlaps"] = [{"kind": "overlap", "a": "M/T-1 Bar", "b": "M/Base", "count": 60, "volume": 5, "depth": 1,
                                   "pairs": [["M/T-1 Bar", "M/Base"]] * 49 + [["M/T-2 Bar~2", "M/Base"]]}]
        self.assertEqual([(o["a"], o["b"], o["count"]) for o in app.checked()["overlaps"]], [("T-1 Bar", "Base", 59), ("T-2 Bar", "Base", 1)])
        self.assertEqual((app.checked()["findings"], app.troubles()), (2, 2))  # one overlap and one limit, not one per row
        app.checks["overlaps"] = []
        checks["screws"]["findings"] = [{"screws": ["a/screw"], "parts": [], "count": 1, "text": "Nothing holds it."}]
        self.assertEqual(app.checked()["screws"], {"checked": 1, "skipped": [], "findings": [
            {"name": "screw", "in": None, "count": 1, "text": "Nothing holds it."}]})
        del checks["screws"]  # a model without screws
        self.assertNotIn("screws", app.checked())
        app.troubles()
        app.checks, app.weighed = None, {"limits": [{"mass": 5, "max": 5, "missing": 1}]}
        with mock.patch.object(app, "fit_and_making"), mock.patch.object(app, "studies"):
            self.show(1)
            self.until(self.checked(1))
        self.assertEqual(app.activity[-1]["text"], "Passed, 1 limit not checked")
        found = {**FakeWorker().ask({}, 1), "unclosed": ["M/Skin", "M/Skin~2"]}
        with mock.patch.object(FakeWorker, "ask", return_value=found):
            self.show(2)
            self.until(self.checked(2))
        self.assertEqual(app.activity[-1]["text"], "Passed, 1 limit and 2 parts not checked")

    def test_a_broken_requirement_is_a_trouble_and_one_not_known_is_said(self):
        app, one = self.app, {"name": "Width", "ref": "M", "text": "9 mm, at most 8", "refs": ["M"], "pose": {}}
        app.weighed = {"limits": []}
        with mock.patch.object(app, "fit_and_making"), mock.patch.object(app, "studies"):
            for number_, (oks, said) in enumerate((([True], "All checks passed"), ([True, None], "Passed, 1 not known"),
                                                   ([None, False], "Checks found 1 thing to look at")), 1):
                with app.cond:
                    self.show(number_)
                    app.build["summary"]["requirements"] = [{**one, "ok": ok} for ok in oks]
                self.until(self.checked(number_))
                self.assertEqual(app.activity[-1]["text"], said)
        self.assertEqual(app.checked()["broken"], 1)  # the report counts it too

    def test_a_requirement_that_is_gone_is_said_once(self):
        app, path = self.app, str(self.folder / "a.py")
        app.by = "user"
        one = lambda name, ref: {"name": name, "ref": ref, "ok": True if ref else None, "text": "", "refs": [], "pose": {}}
        builds = (([one("Clear", "M/Leg"), one("Clear", "M/Leg~2"), one("Width", "M")], None, "Built 0 parts"),
                  ([one("clear ", "M/Leg"), one("Width", "M")], ["Clear (left on 1 of 2 parts)"], "No change. Requirements gone: Clear (left on 1 of 2 parts)"),
                  ([one("Clear", "M/Leg"), one("Clear", "M/Leg~2"), one("Width", "M"), one("New", "M")], None, "No change"),
                  ([one("Clear", ""), one("New", "M")], ["Width"], "No change. Requirements gone: Width"),  # "Clear" says so itself
                  ([one("New", "M"), one("New", "M/Leg")], ["Clear"], "No change. Requirements gone: Clear"), ([], ["New"], "No change. Requirements gone: New"),
                  ([], None, "No change"))
        for number_, (requirements, dropped, said) in enumerate(builds, 1):
            (self.folder / f"b{number_}").mkdir()
            (self.folder / f"b{number_}" / "model.json").write_text('{"parts": [], "joints": [], "limits": []}', "utf-8")
            with self.subTest(number_), app.cond:
                app.accept(number_, path, {"parts": 0, "volume": 0, "requirements": requirements}, 1)
                self.assertEqual((app.build["summary"].get("dropped"), app.activity[-1]["text"]), (dropped, said))

    def test_the_report_takes_what_was_measured(self):
        from binder import with_results
        from checks import required
        summary = {"requirements": [{"name": name, "ref": ref, "ok": ok, "text": text} for name, ref, ok, text in (
            ("height,  Arm up", "M", False, "Z 2012 mm, at most 2000"), ("Clear", "M/Leg", True, "6 mm"), ("Clear", "M/Leg~2", None, "4.8 ± 0.3 mm"),
            ("New", "M", True, "3, at least 2"))]}
        mass = {"limits": [{"ref": "M", "name": "Mass", "mass": 50000.01, "max": 50000, "missing": 0}, {"ref": "M/A", "mass": 1, "max": 2, "missing": 0},
                           {"ref": "M/B", "name": "B", "mass": 1, "max": 2, "missing": 3}]}
        written = [{"requirement": " Height, arm up ", "result": "Met", "source": "Page 4"}, {"requirement": "clear"}, {"requirement": "Mass", "result": "met"},
                   {"requirement": "Finish", "result": "Met", "measured": "a column of the person"}, {"requirement": "Noise"}]
        twice = [{"requirement": "Mass", "value": "50 kg"}, {"requirement": "mass", "value": "5 kg", "result": "met"}, {"requirement": "Noise", "result": "met"}, {"requirement": "Noise"}]
        self.assertEqual([(r["result"], r["measured"], r["by_hand"]) for r in with_results(twice, required({}, {"limits": mass["limits"][:1]}))], [
            *[("not known", "50.00001 kg, at most 50. 2 rows have this name", False)] * 2, ("met", None, True), ("not checked", None, False)])
        for hand in "-", "open", "Not checked yet":
            self.assertEqual([(r["result"], r["by_hand"]) for r in with_results([{"requirement": "Noise", "result": hand}], [])], [(hand.lower(), False)])
        reason = {"name": "Clear", "ok": None, "text": "There is nothing outside of it."}
        self.assertEqual(with_results([], [reason] * 2)[0]["measured"], "There is nothing outside of it. There are 2 with this name, and this is the worst")
        weights = lambda mass, most: required({}, {"limits": [{"ref": "M", "name": "M", "mass": mass, "max": most, "missing": 0}]})[0]["text"]
        self.assertEqual([weights(0.04, 0.05), weights(1234567000, 2e9), weights(999.5, 1000), weights(0.000012, 0.00002)], [
            "0.04 g, at most 0.05", "1234570 kg, at most 2000000", "0.9995 kg, at most 1", "0.000012 g, at most 0.00002"])
        rows = with_results(written, required(summary, mass))
        self.assertEqual([(r["requirement"].strip(), r["result"], r["measured"], r["by_hand"]) for r in rows], [
            ("Height, arm up", "not met", "Z 2012 mm, at most 2000", False),
            ("clear", "not known", "4.8 ± 0.3 mm. There are 2 with this name, and this is the worst", False),
            ("Mass", "not met", "50.00001 kg, at most 50", False), ("Finish", "met", None, True), ("Noise", "not checked", None, False),
            ("New", "met", "3, at least 2", False), ("B", "not known", "1 g, at most 2, without 3 of its parts that have no mass", False)])
        self.assertEqual((rows[0]["source"], rows[-1]["source"]), ("Page 4", "None in requirements.md"))

    def test_a_material_is_checked_again_after_a_rest(self):
        app = self.app
        app.catalog = {"aliases": {"steel": "steel"}, "density": {"steel": 8}}
        app.parts = {"a": {"label": "A", "mesh": "a", "center": [0, 0, 0], "study": {"fixed": ["bottom"]}}}
        mesh = {"volume": 1000, "area": 600, "bbox": [[0] * 3, [1] * 3], "faces": []}
        with mock.patch.object(app, "mesh", return_value=mesh), mock.patch.object(app, "studies"):
            self.show(1)
            self.until(self.checked(1))
            app.rest()  # the work goes on in another model, and this window stays open
            first = app.checks
            app.set_look(["a"], {"material": "steel"})
            self.until(lambda: app.checks is not first and self.checked(1)())

    def test_a_material_is_checked_when_another_model_opens_right_after_it(self):
        app = self.app
        app.catalog = {"aliases": {"steel": "steel"}, "density": {"steel": 8}}
        app.parts = {"a": {"label": "A", "mesh": "a", "center": [0, 0, 0], "density": 1, "study": {"fixed": ["bottom"]}}}
        mesh = {"volume": 1000, "area": 600, "bbox": [[0] * 3, [1] * 3], "faces": []}

        def leave(material):
            with app.cond:  # before the checker sees it
                app.set_look(["a"], {"material": material})
                app.rest()

        solved = []

        def studies(number_):
            solved.append(app.part_looks.get("a", {}).get("material"))
            if len(solved) == 2:
                leave(None)  # while the check of the other material runs

        with mock.patch.object(app, "mesh", return_value=mesh), mock.patch.object(app, "studies", side_effect=studies):
            self.show(1)
            self.until(self.checked(1))
            leave("steel")
            self.until(lambda: len(solved) == 3 and self.checked(1)())
        self.assertEqual(solved, [None, "steel", None])
        self.until(lambda: not app.workers)

    def test_studies_stop_when_a_new_check_is_asked_for(self):
        import checker
        app, solved = self.app, []
        study = {"fixed": [1], "loads": [], "density": 1, "safety": 2, "yield": 40}
        app.parts = {ref: {"label": ref, "mesh": ref, "matrix": None, "center": [0] * 3, "material": None, "density": 1,
                           "study": study} for ref in ("a", "b")}

        def solve(solver, part, field, answer):
            with app.cond:
                solved.append((part["label"], app.checks["build"]))
                if len(solved) == 1:
                    app.checks["build"] = None  # as a new density or a named run does
            answer.write_text(json.dumps({"ok": True, "safety": 3, "where": None, "notes": []}), "utf-8")

        with (mock.patch.object(app, "fit_and_making"), mock.patch.object(app, "solve", solve),
              mock.patch.object(checker, "Worker", FakeWorker)):
            self.show(1)
            self.until(self.checked(1))
        # the first pass ends after one part, and the next one takes that from the cache
        self.assertEqual(solved, [("a", 1), ("b", 1)])
        self.assertEqual(len(app.checks["strength"]), 2)

    def test_a_density_set_in_the_window_counts_in_a_study(self):
        import checker
        app, solved = self.app, []
        app.catalog = {"aliases": {"petg": "petg", "steel": "steel"}, "density": {"petg": 1.27, "steel": 7.85}}
        study = {"fixed": [1], "loads": [{"acceleration": [0, 0, -1]}], "E": 2000, "nu": 0.4, "yield": 40, "density": 1.25, "safety": 2}
        app.parts = {ref: {"label": "Bar", "mesh": "a", "matrix": None, "center": [0] * 3, "material": "petg", "density": 1.27,
                           "study": study} for ref in ("a", "b")}

        def solve(solver, part, field, answer):
            solved.append(part["study"]["density"])
            safety = None if solved[-1] == 4 else 3
            answer.write_text(json.dumps({"ok": bool(safety), "safety": safety, "where": None, "notes": ["Solved" if safety else "Nothing holds the part"]}), "utf-8")

        def shown(**look):
            first = app.checks
            app.set_look(["a"], look)
            self.until(lambda: app.checks is not first and self.checked(1)())
            self.assertIsNone(app.checks["error"])
            return [(s["refs"], s["ok"], s["notes"][:-1]) for s in app.checks["strength"]]

        mesh, plain = {"volume": 1000, "area": 600, "bbox": [[0] * 3, [1] * 3], "faces": []}, (["b"], True, [])
        with (mock.patch.object(app, "mesh", return_value=mesh), mock.patch.object(app, "solve", solve),
              mock.patch.object(checker, "Worker", FakeWorker)):
            self.show(1)
            self.until(self.checked(1))
            said = "Solved with 9 g/cm³, the density set in the window."
            self.assertEqual(shown(density=9), [(["a"], True, [said]), plain])
            [(_, ok, [note]), other] = shown(material="petg", density=0.508)  # as the window sets an infill of 40 percent
            self.assertEqual((ok, other), (True, plain))
            self.assertRegex(note, r"^Solved with 0\.508 g/cm³.* Stiffness and strength are still those of the solid material")
            self.assertEqual(shown(material=None), [(["a"], True, [note]), plain])  # and as `look` may set it
            [(_, ok, [note]), other] = shown(material="steel", density=3)
            self.assertEqual((ok, other), (False, plain))
            self.assertRegex(note, "^The window shows steel, and this was solved for petg")
            self.assertEqual(shown(material=None, density=None), [(["a", "b"], True, [])])
            self.assertEqual(shown(density=4), [(["a"], False, []), plain])  # the reason comes first when it was not solved
            app.parts["a"]["density"] = 0.3  # the script has its own infill, and the study the solid material
            [(_, _, [note]), _] = shown(density=0.6)
            self.assertIn("still those of the solid material", note)
        self.assertEqual(solved, [1.25, 9, 0.508, 4, 0.6])  # what was kept counts again

    def test_limits_of_units_shortened_refs_and_surfaces(self):
        app, plain = self.app, {"material": None, "density": 1, "mesh": "a", "matrix": None, "center": [0] * 3}
        app.limits = [{"ref": ref, "max": most} for ref, most in (("M", 9), ("M/Unit", 1), ("M/Unit/Ring", 1), ("Long/Deep/Rod", 5), ("Far/Lift", 8))]
        app.parts = {"M/Unit/Ring": {**plain, "label": "Ring", "process": "bought", "unit": "M/Unit", "limits": [0, 1, 2]},
                     "M/Unit/Ball": {**plain, "label": "Ball", "process": "bought", "unit": "M/Unit", "limits": [0, 1]},
                     "M/Skin": {**plain, "label": "Skin", "mesh": "open", "limits": [0]},
                     "M/Line": {**plain, "label": "Line", "mesh": "line", "limits": [0]},
                     "Deep/Rod": {**plain, "label": "Rod", "limits": [3]},
                     "Lift/Hook": {**plain, "label": "Hook", "limits": [4]}, "Far/Lift/Pin": {**plain, "label": "Pin", "limits": [4]}}
        with mock.patch.object(app, "mesh", side_effect=lambda name: {"volume": 1000 * (name == "a"), "area": name != "line", "bbox": [[0] * 3, [1] * 3]}):
            app.weigh()
            rows = app.parts_list()[3]
        self.assertEqual([(one["mass"], one["missing"]) for one in app.weighed["limits"]], [(2, 1), (2, 0), (1, 0), (1, 0), (2, 0)])
        self.assertEqual((app.weighed["missing"], app.weighed["surfaces"]), ([], ["M/Skin"]))
        self.assertEqual([(r["name"], r["level"], r["parts"], r["mass"], r.get("max"), r.get("over"), r.get("unknown")) for r in rows], [
            ("M", 0, 4, 2, 9, False, 1), ("Unit", 1, 2, 2, 1, True, 0), ("Ring", 2, 1, 1, 1, False, 0),
            ("Deep", 0, 1, 1, None, None, None), ("Rod", 2, 1, 1, 5, False, 0),
            ("Lift", 1, 2, 2, 8, False, 0), ("Far", 0, 1, 1, None, None, None)])

    def test_loads_of_named_runs_are_kept_beside_the_script(self):
        app, file = self.app, self.folder / "a.loads.json"

        def keep(name):
            run = {"id": "x", "build": 1, "seconds": 1, "name": None}
            reply = {"standing": False, "gravity": [0, 0, -1], "loads": {}, "summary": {}}
            app.keep_loads(run, reply, name, str(self.folder / "a.py"), {}, {})
            return run["name"], reply["summary"].get("notes")

        for n in range(21):
            self.assertEqual(keep(f"Run {n}"), (f"Run {n}", None))
        keep("Run 1")  # again, so it is the newest
        self.assertEqual(list(json.loads(file.read_text("utf-8"))), [f"Run {n}" for n in [*range(2, 21), 1]])
        app.parts = {"M/Arm": {"study": {"loads": [{"from": {"run": "Run 2"}}]}}}
        keep("New")  # the oldest that no study uses goes
        self.assertEqual(list(json.loads(file.read_text("utf-8"))), ["Run 2", *(f"Run {n}" for n in [*range(4, 21), 1]), "New"])
        app.parts = {}
        with mock.patch.object(os, "replace", side_effect=[PermissionError(13, "a build reads it")] * 5 + [None]):
            self.assertRegex(keep("New")[1][0], "^The loads were not kept: .*a build reads it")  # after three tries
            self.assertEqual(keep("New"), ("New", None))
        self.assertEqual(list(self.folder.glob("*.tmp")), [])
        file.write_text("{", "utf-8")
        name, [note] = keep("Run 1")
        self.assertIsNone(name)
        self.assertRegex(note, r"^The loads were not kept: a\.loads\.json cannot be read")
        self.assertEqual(file.read_text("utf-8"), "{")
        self.show(path=str(self.folder / "a.step"))
        with self.assertRaisesRegex(Exception, "only a script"):
            app.simulate("", 1, "Lift")

    DOWN = dict.fromkeys(("moment", "force"), {"pull": [0, 0, -1]})  # the loads of a joint that is at rest when the most goes through it

    def test_loads_of_a_study_are_compared_with_their_run(self):
        app, still = self.app, [float(i % 5 == 0) for i in range(16)]
        elbow = {"kind": "hinge", "point": [100, 0, 0], "direction": [0, 1, 0], "on": "Shoulder", "limits": None, "follows": None}
        joints = {"Shoulder": {**elbow, "point": [0, 0, 0], "on": None}, "Elbow": elbow}
        source = {"run": "Lift", "id": "one", "holder": "Shoulder", "carried": ["Elbow"], "raw": 1.2, "held": 50, "place": still}

        def compare(change=None, run=None, elbow=elbow, part=None, fore=1, reactions=(0, 30, 40)):
            app.joints = {"Shoulder": joints["Shoulder"], **({"Elbow": elbow} if elbow else {})}
            app.parts = {"M/Arm": {"mesh": "arm", "matrix": None, "center": [50, 0, 0], "density": 1, "joint": "Shoulder", **(part or {})},
                         "M/Fore": {"mesh": "fore", "matrix": None, "center": [150, 0, 0], "density": fore, "joint": "Elbow" if elbow else None}}
            kept = {"id": "one", "joints": joints, "weights": {"Shoulder": [2, 100, 0, 0], "Elbow": [1, 150, 0, 0]},
                    "loads": dict.fromkeys(joints, self.DOWN)}
            with mock.patch.object(app, "mesh", return_value={"volume": 1e6}):
                wrong, told = app.against_run({**source, **(change or {})}, kept if run is None else run, ["M/Arm"], reactions)
            return " ".join(wrong), " ".join(told)

        self.assertEqual(compare(), ("", ""))
        self.assertEqual(compare(fore=1.04), ("", ""))
        for said, change in (
                ("The run Lift is gone", dict(run={})),
                ("The run Lift is gone", dict(run=[])),
                ("The run Lift is gone", dict(run={"id": "one", "joints": joints, "mass": {"Shoulder": 2, "Elbow": 1}})),  # without what is compared
                ("Lift was simulated again after this build. Save the script again", dict(run={"id": "two", "joints": joints, "weights": {}, "loads": {}})),
                ("There is no joint Elbow now", dict(elbow=None)),
                ("Elbow is not as it was", dict(elbow={**elbow, "point": [100, 0.02, 0]})),
                ("Elbow is not as it was", dict(elbow={**elbow, "direction": [0, -1, 0]})),
                ("Elbow is not as it was", dict(elbow={**elbow, "limits": [-10, 90]})),
                ("Elbow is not as it was", dict(elbow={**elbow, "follows": ["Shoulder", -1]})),
                ("Elbow moved 1 kg in the simulation and moves 1.5 kg now: simulate Lift again.", dict(fore=1.5)),
                ("A part that Shoulder moves has no mass: set its material, and simulate Lift again. A part that Elbow", dict(fore=None)),
                ("Call study after the part is in its place.", dict(part={"matrix": [*still[:12], 0, 0.02, 0, 1]})),
                ("Call study after the part is in its place.", dict(part={"matrix": [0, 1, 0, 0, -1, 0, 0, 0, *still[8:]]})),
                ("from_run was given 'Shoulder' as the joint that holds this part, and it is 'Elbow'.", dict(part={"joint": "Elbow"})),
                ("from_run was given None as the joint that holds this part", dict(change={"holder": None, "carried": ["Shoulder"], "held": None}))):
            self.assertIn(said, compare(**change)[0])
        wrong, told = compare({"raw": 2.34}, reactions=(0, 0, 40))
        self.assertEqual(wrong, "")
        self.assertRegex(told, r"^The raw peak was 2\.3 times .* The fixed faces hold 40 N, and the simulation has 50 N at Shoulder")
        self.assertEqual(compare(reactions=None), ("", ""))  # an answer that was kept without them
        # only the joint that holds the part is named in the study: what it carries, and what carries it, count too
        for change in ({"limits": [0, 180]}, {"direction": [0, -1, 0]}, {"follows": ["Shoulder", 2]}):
            self.assertIn("Elbow is not as it was", compare({"carried": []}, elbow={**elbow, **change})[0])
        joints["Shoulder"]["limits"] = [0, 90]
        kept = json.loads(json.dumps({"id": "one", "joints": joints, "weights": {"Shoulder": [2, 100, 0, 0], "Elbow": [1, 150, 0, 0]},
                                      "loads": dict.fromkeys(joints, self.DOWN)}))
        on_elbow = dict(change={"holder": "Elbow", "carried": []}, part={"joint": "Elbow"}, run=kept)
        self.assertNotIn("Shoulder", compare(**on_elbow)[0])
        joints["Shoulder"]["limits"] = [0, 180]
        self.assertIn("Shoulder is not as it was", compare(**on_elbow)[0])

    def test_a_weight_that_moved_makes_a_run_old(self):
        app, still = self.app, [float(i % 5 == 0) for i in range(16)]
        hinge = {"kind": "hinge", "direction": [0, 1, 0], "limits": None, "follows": None}
        app.joints = {"Base": {**hinge, "point": [0, 900, 0], "on": None}, "Wrist": {**hinge, "point": [60, 0, 0], "on": "Base"},
                      "Wheel": {**hinge, "point": [0, 0, 0], "on": None}}  # the point of the base is far along its axis
        app.view.update(pose={"Base": 40}, moves={"M/gripper": {"position": [0, 0, 300], "rotation": [0, 0, 0]}})  # all is as built
        masses, holds = {"arm": 1, "gripper": 5, "wheel": 2}, {"Base": "arm", "Wrist": "gripper", "Wheel": "wheel"}
        app.mesh = lambda name: {"volume": 1e6 * masses[name]}

        def stand(**centers):
            centers = {"arm": (0, 0, 0), "gripper": (100, 0, 0), "wheel": (0, 0, 0), **centers}
            app.parts = {f"M/{name}": {"mesh": name, "matrix": None, "center": centers[name], "density": 1, "joint": joint}
                         for joint, name in holds.items()}

        self.show()
        stand()
        with mock.patch.object(app, "simulated") as started:
            app.simulate("", 1, "Lift")
            self.until(lambda: started.called)
        run = json.loads(json.dumps({"id": "one", "loads": dict.fromkeys(app.joints, self.DOWN), **started.call_args.args[-1]}))  # as the file has it

        def told(joint, **centers):
            """What the check says of the part that this joint holds, once the parts have these centers."""
            stand(**centers)
            source = {"run": "Lift", "id": "one", "holder": joint, "carried": [], "raw": 1, "held": 50, "place": still}
            return " ".join(app.against_run(source, run, [f"M/{holds[joint]}"], None)[0])

        self.assertEqual([told(joint) for joint in app.joints], ["", "", ""])
        far = "The center of what Wrist moves is 350 mm from where it was in the simulation: simulate Lift again."
        # the base has it on the wrist, further out: 6 kg whose center is at 83 mm, and then at 375 mm
        base = far.replace("Wrist", "Base").replace("350", "292")
        self.assertEqual(told("Wrist", gripper=(450, 0, 0)), f"{far} {base}")
        self.assertEqual(told("Base", gripper=(450, 0, 0)), f"{base} {far}")
        self.assertIn("The center of what Wrist moves is 20 mm", told("Wrist", gripper=(100, 20, 0)))  # along the axis
        self.assertIn("The center of what Base moves is 5 mm", told("Base", gripper=(106, 0, 0)))  # 6 percent
        self.assertEqual(told("Base", gripper=(100.5, 0, 0)), "")
        # right on the axis there is no moment to compare with
        self.assertEqual(told("Wheel", wheel=(0.3, 0, 0)), "")
        self.assertIn("The center of what Wheel moves is 2 mm", told("Wheel", wheel=(0, 2, 0)))

    def test_a_weight_straight_above_its_joint_has_no_arm_to_compare_with(self):
        import checker
        slide = {"point": [0, 0, 0], "direction": [1, 0, 0]}
        head, still, pushed = [4, 0, 0, 600], [[0, 0, -1]], [[0, 0, -1], [-1, 0, -1]]
        self.assertTrue(checker.pulls_alike(slide, head, [4, 0, 0, 603], still))
        self.assertFalse(checker.pulls_alike(slide, head, [4, 0, 20, 600], still))
        # where the machine speeds up hard, the 600 mm turn it with more than the 20
        self.assertTrue(checker.pulls_alike(slide, head, [4, 0, 20, 600], pushed))
        self.assertFalse(checker.pulls_alike(slide, head, [4, 0, 31, 600], pushed))

    def test_what_follows_the_motor_of_a_plate_makes_its_run_old(self):
        """A plate on the frame names only the motor that it holds, and feels the arm behind the gears."""
        app, still = self.app, [float(i % 5 == 0) for i in range(16)]
        hinge = {"kind": "hinge", "direction": [0, 1, 0], "on": None, "limits": None}
        joints = {"Motor": {**hinge, "point": [0, 0, 0], "follows": None}, "Idler": {**hinge, "point": [30, 0, 0], "follows": ["Motor", -1]},
                  "Arm": {**hinge, "point": [60, 0, 0], "follows": ["Idler", -0.25]}, "Lamp": {**hinge, "point": [0, 0, 900], "follows": None}}
        run = {"id": "one", "joints": joints, "weights": {"Motor": [0.1, 0, 0, 0], "Idler": [0.1, 30, 0, 0], "Arm": [1, 360, 0, 0], "Lamp": [1, 0, 0, 900]},
               "loads": dict.fromkeys(joints, self.DOWN)}

        def told(named, arm=1, out=360, lamp=1, more={}, **changed):
            app.joints = {**{name: {**joint, **changed.get(name, {})} for name, joint in joints.items()}, **more}
            kg = {"Motor": 0.1, "Idler": 0.1, "Arm": arm, "Lamp": lamp, **dict.fromkeys(more, 1)}
            app.parts = {"M/Plate": {"mesh": "Plate", "matrix": None, "center": [0, 0, 0], "density": 1},
                         **{f"M/{n}": {"mesh": n, "matrix": None, "center": [out, 0, 0] if n == "Arm" else j["point"], "density": 1, "joint": n}
                            for n, j in app.joints.items()}}
            source = {"run": "Lift", "id": "one", "holder": None, "carried": [named], "raw": 1, "held": None, "place": still}
            with mock.patch.object(app, "mesh", side_effect=lambda name: {"volume": 1e6 * kg.get(name, 1)}):
                return " ".join(app.against_run(source, run, ["M/Plate"], None)[0])

        self.assertEqual(told("Motor"), "")
        self.assertEqual(told("Motor", lamp=5), "")  # not tied to it
        for named in ("Motor", "Arm"):
            self.assertEqual(told(named, arm=5), "Arm moved 1 kg in the simulation and moves 5 kg now: simulate Lift again.")
        self.assertEqual(told("Motor", out=760), "The center of what Arm moves is 400 mm from where it was in the simulation: simulate Lift again.")
        self.assertEqual(told("Motor", Arm={"follows": ["Idler", -0.5]}), "Arm is not as it was in the simulation: simulate Lift again.")
        self.assertEqual(told("Arm", Motor={"limits": [0, 90]}), "Motor is not as it was in the simulation: simulate Lift again.")
        self.assertEqual(told("Motor", more={"Hand": {**hinge, "point": [0, 0, 50], "follows": ["Motor", 1]}}),
                         "There is no joint Hand in the simulation: simulate Lift again.")

    def test_checker_outlives_anything_and_rests(self):
        app = self.app
        with mock.patch.object(app, "shop", side_effect=TypeError("odd")):
            self.show(1)
            self.until(self.checked(1))
        self.assertEqual(app.checks["error"], "odd")
        idle = list(app.idle)
        app.rest()
        self.assertTrue(idle and all(worker.dead for worker in idle))
        self.assertEqual((app.idle, app.workers), ([], set()))
        self.show(2)  # a worker is started for its checks, and then goes too
        self.until(self.checked(2))
        self.until(lambda: not app.workers)

        def resting(job, timeout):
            app.rest()
            return FakeWorker().ask(job, timeout)

        with mock.patch.object(app, "query", resting):
            self.show(3)
            self.until(self.checked(3))
        self.until(lambda: not app.workers)

    def test_a_worker_that_died_while_it_waited_stops_no_check(self):
        app = self.app
        self.show(1)
        self.until(self.checked(1))
        dead = list(app.idle)
        for worker in dead:
            worker.dead = True
        self.show(2)
        self.until(self.checked(2))
        self.assertTrue(dead and app.checks["error"] is None and not app.workers & set(dead), app.checks)

        def stillborn():  # as with too little memory
            worker = FakeWorker()
            worker.pid, worker.dead, worker.why = None, True, "no room"
            return worker

        app.rest()
        with mock.patch.object(app, "spawn", side_effect=stillborn) as spawn:
            self.show(3)
            self.until(self.checked(3))
            self.assertEqual((app.checks["error"], spawn.call_count), ("no room", 2))

    def test_a_check_cut_short_starts_again(self):
        app = self.app

        def saved(job, timeout):
            with app.cond:
                app.wanted += 1
            return FakeWorker().ask(job, timeout)

        built = threading.Event()  # the builder sees that save too, and would end this moment before it is looked at
        with mock.patch.object(app, "run_build", lambda generation: built.wait(20)):
            with mock.patch.object(app, "query", saved):
                self.show(1)
                self.until(lambda: app.wanted == 1 and app.checks is None)
            with app.cond:
                app.done = 1  # that save did not build
                app.touch()
            built.set()
            self.until(self.checked(1))

    def test_a_build_waits_for_the_worker_a_check_holds(self):
        app, cold = self.app, FakeWorker()
        cold.pid = None
        with app.cond:
            app.slicing, app.idle = True, [cold]
        build = threading.Thread(target=app.after_slice, args=(False,), daemon=True)
        build.start()
        build.join(0.3)
        self.assertTrue(build.is_alive())
        app.give(FakeWorker())
        build.join(2)
        self.assertFalse(build.is_alive())

    def test_what_counts_as_the_same_part(self):
        def at(z, turned=False):
            return ([0, 1, 0, 0, -1, 0, 0, 0] if turned else [1, 0, 0, 0, 0, 1, 0, 0]) + [0, 0, 1, 0, 5 * turned, 0, z, 1]

        plain = {"material": None, "density": None, "process": "laser", "mesh": "a", "label": "Block"}
        app = self.app
        app.parts = {"M/Block": {**plain, "matrix": None}, "M/Block~2": {**plain, "matrix": at(9), "drawing": {}, "k": None},
                     "M/Block~3": {**plain, "matrix": None, "drawing": {"notes": ["Tap"]}}, "M/Block~4": {**plain, "matrix": None, "k": 0.4}}
        for n, (low, high, turned) in enumerate(((0, 10.0625, False), (20, 30.0625, True), (0, 45, False)), 1):
            for name, mesh, z in (("Body", "b", low), ("Rod", "r", high)):
                app.parts[f"M/Cylinder~{n}/{name}"] = {**plain, "process": "bought", "unit": f"M/Cylinder~{n}", "mesh": mesh, "matrix": at(z, turned)}
        with mock.patch.object(app, "mesh", return_value={"volume": 1, "bbox": [[0] * 3, [1] * 3]}):
            make, buy, _, _ = app.parts_list()
            self.assertEqual(sorted(r["quantity"] for r in make), [1, 1, 2])
            self.assertEqual(sorted(r["quantity"] for r in buy), [1, 2])  # the third is run out
            files = app.per_part("out", [r for r in app.parts if "Block" in r], "dxf")
        self.assertEqual(sorted(len(refs) for _, _, refs in files), [1, 3])
        # an order for a made part's material does not set it apart
        app.parts = {"M/Post": {**plain, "matrix": None, "order": {"vendor": "A", "stock": 914.4}},
                     "M/Post~2": {**plain, "matrix": None}}
        with mock.patch.object(app, "mesh", return_value={"volume": 1, "bbox": [[0] * 3, [1] * 3]}):
            self.assertEqual([r["quantity"] for r in app.parts_list()[0]], [2])

    def test_a_file_for_each_row_of_the_parts_list(self):
        app = self.app
        self.show(1)
        plain = {"material": "alu", "density": 2.7, "process": "laser", "mesh": "bar", "matrix": None}
        app.parts = {"M/1": {**plain, "label": "TST-101 Bar"}, "M/2": {**plain, "label": "TST-102 Bar", "material": "steel", "density": 7.85},
                     "M/3": {**plain, "label": "TST-101 Bar"}, "M/4": {**plain, "label": "TST-103 Bör"}, "M/5": {**plain, "label": "TST-103 Bär"},
                     **{f"M/Screw~{n}": {**plain, "label": "Screw", "process": "bought", "mesh": "screw"} for n in range(200)}}
        made = [("TST-101_Bar", ["M/1", "M/3"]), ("TST-102_Bar", ["M/2"]), ("TST-103_B_r", ["M/4"]), ("TST-103_B_r_2", ["M/5"])]
        with mock.patch.object(app, "mesh", return_value={"volume": 1000, "bbox": [[0] * 3, [1] * 3]}):
            def files(kind):
                return [(Path(path).stem, refs) for path, _, refs in app.per_part("out", list(app.parts), kind)]

            self.assertEqual(files("stl"), [*made, ("Screw", [f"M/Screw~{n}" for n in range(200)])])
            self.assertEqual((files("pdf"), files("dxf")), (made, made))
            with mock.patch.object(app, "shown", return_value={}), mock.patch.object(app, "look", return_value={}):
                app.exporting([("a.dxf", "dxf", ["M/1", "M/3"])], False)
                self.assertRaisesRegex(Exception, "one part", app.exporting, [("a.dxf", "dxf", ["M/4", "M/5"])], False)  # only the name differs
            sheets = [[(i["number"], i["material"], i["mass"], i["quantity"]) for i in app.drawing(refs)["items"]] for _, refs in made]
            self.assertEqual(sheets[:2], [[("TST-101", "alu", 2.7, 2)], [("TST-102", "steel", 7.85, 1)]])
            app.part_looks = {"M/3": {"density": 1}}  # one with infill
            self.assertEqual([name for name, _ in files("step")], ["TST-101_Bar", "TST-102_Bar", "TST-101_Bar_2", "TST-103_B_r", "TST-103_B_r_2", "Screw"])
            with mock.patch.object(app, "materials"), mock.patch.object(app, "shown", return_value={}), \
                    mock.patch.object(app, "query", return_value={"left": ["none"], "files": []}) as laid:
                self.assertRaisesRegex(Exception, "nothing here", app.nest, "out", ["M/1", "M/2", "M/3", "M/4"], False)
        asked = [call[0][0] for call in laid.call_args_list]  # a check in the background may ask too
        self.assertEqual([job["parts"] for job in asked if "parts" in job][-1], [["M/1", "M/3", "M/4"], ["M/2"]])  # equal ones together, for the layout

    def test_sheet_layouts_by_stock(self):
        from checks import Bad
        app, folder = self.app, self.folder / "laid"
        self.show(1, str(self.folder / "a.py"))
        plain = {"density": None, "process": "laser", "mesh": "a", "matrix": None}
        app.parts = {"M/A": {**plain, "label": "A", "material": None}, "M/B": {**plain, "label": "B", "material": None},
                     "M/C": {**plain, "label": "C", "material": "steel", "process": "router"},
                     "M/D": {**plain, "label": "D", "material": "steel", "process": "mill"}}
        app.catalog = {"list": [{"name": "steel", "title": "Steel"}, {"name": "alu", "title": "Aluminum"}]}
        app.part_looks = {"M/A": {"material": "alu"}, "M/B": {"material": "steel"}}  # set in the window
        sheets = []

        def laid(job, _):
            if len(job["parts"]) > 1:
                self.assertEqual((job["parts"], job["materials"]), ([["M/A"], ["M/B"], ["M/C"]],
                                                                    {"M/A": "Aluminum", "M/B": "Steel", "M/C": "Steel", "M/D": "Steel"}))
            for n, _ in enumerate(sheets):
                Path(job["out"], f"{n}.dxf").write_text(str(n))
            return {"left": [], "files": [{"path": str(Path(job["out"], f"{n}.dxf")), "refs": ["M/A"], "used": 0.5, "process": "laser",
                                           "material": material, "thickness": 3.0, "number": number} for n, (material, number) in enumerate(sheets)]}

        with mock.patch.object(app, "query", side_effect=laid), mock.patch.object(app, "shown", return_value={}):
            sheets = [("鋼", 1), ("鋁", 1), ("S235 (hot)", 1), ("S235 hot", 1), ("x" * 90, 1), ("x" * 90, 2)]
            answer = app.nest(str(folder), [], False, "claude")
            self.assertEqual(sorted(Path(f["path"]).read_text() for f in answer["files"]), list("012345"))  # no name twice
            self.assertEqual((len(list(folder.iterdir())), answer["old"]), (6, []))
            self.assertRaisesRegex(Bad, "say overwrite", app.nest, str(folder), [], False)
            sheets = sheets[:5]
            old = app.nest(str(folder), [], True)["old"]
            self.assertEqual((len(old), old[0][-12:]), (1, "_Sheet_2.dxf"))
            only = app.nest(str(folder), ["M/A", "M/D"], True)  # one by one: say what is no flat part. In a group, it goes without saying.
            self.assertEqual(only["left"], ["D: no process that starts from a flat sheet"])
            self.assertEqual(app.nest(str(folder), ["M"], True)["left"], [])
            sheets, nothing = [], self.folder / "nothing"
            self.assertRaisesRegex(Bad, "nothing here can be laid out", app.nest, str(nothing), [], False, "claude")
            self.assertFalse(nothing.exists())
            self.assertRaisesRegex(Bad, "one part", app.exporting, [("a.dxf", "dxf", ["M/A", "M/B"])], False)
        self.assertEqual([a["text"] for a in app.activity if a["kind"] == "export"], ["Laid out 6 sheets in laid"])

    def test_clear_history_leaves_no_shapes_behind(self):
        for name in ("kept", "sheets", "fields", "runs"):
            (self.app.data / name).mkdir(exist_ok=True)
            for file in ("old.brep", "shown"):
                (self.app.data / name / file).write_text("x")
        self.app.checks = {"strength": [{"field": "shown"}]}
        self.app.clear_history()
        self.assertEqual({f.name for n in ("kept", "sheets", "fields", "runs") for f in (self.app.data / n).iterdir()}, {"shown"})

    def test_supplies_stand_beside_the_model(self):
        from checks import Bad
        app, file = self.app, self.folder / "supplies.json"
        self.show(1)
        self.assertEqual(app.supplies(), [])
        for text, said in (("[", "not JSON"), ('[{"name": "Glue"}]', "Entry 1 of supplies.json")):
            file.write_text(text, "utf-8")
            self.assertRaisesRegex(Bad, said, app.supplies)
        file.write_text('[{"name": "Glue", "needed": 1, "vendor": "A"}]', "utf-8")
        with app.cond:
            listed, other = (app.exporting([(str(self.folder / f"a.{kind}"), kind, [])], False) for kind in ("csv", "step"))
        self.assertEqual((listed["supplies"][0][1], other["supplies"]), (1, []))

    def reporting(self, path):
        """As far as a report needs a build, with the layout of the PDF left out: (given to the layout, stand-ins)."""
        import binder
        app = self.app
        self.show(1, path)
        with app.cond:
            app.parts, app.weighed = {"a": {}}, {"total": 1, "missing": [], "surfaces": [], "limits": []}
            app.checks = {"build": 1, "running": False, "seconds": 0, "error": None,
                          "overlaps": [], "loose": [], "unclosed": [], "motion": [], "making": [], "strength": []}
            entry = {"id": 1, "time": 0, "seconds": 0, "summary": {"parts": 1}, "change": None, "mass": None}
            app.history[1] = {**entry, "path": path.upper() if os.name == "nt" else path}
            (self.folder / "supplies.json").write_text('[{"name": "Glue", "needed": 1, "vendor": "A"}]', "utf-8")
            app.say("export", "Exported a.step")
            app.say("export", "Exported a.step")
            app.say("export", "Laid out 3 sheets in cut")
            for n in range(220):
                app.say("note", f"line {n}")
        given = {}

        def process(command, **options):
            given.update(json.loads(Path(command[-2]).read_text("utf-8")))
            return mock.Mock(communicate=lambda timeout=None: ('{"pages": 1}', ""))

        stand_ins = [mock.patch.object(app, "parts_list", return_value=([], [], [], [])),
                     mock.patch.object(app, "materials"), mock.patch.object(app, "sheets", return_value={"left": []}),
                     mock.patch.object(binder, "built_text", return_value=("", ""))]
        for stand_in in stand_ins:
            stand_in.start()
            self.addCleanup(stand_in.stop)
        return given, mock.patch.object(binder.subprocess, "Popen", process)

    def test_report_waits_for_the_film(self):
        import binder
        app = self.app
        given, laid_out = self.reporting(str(self.folder / "a.py"))
        app.pages.append(deque())  # a page that is asked to draw

        def report():
            return app.report(str(self.folder / "a.pdf"), {}, "claude")

        def filmed(name, error=None):
            film = app.start_film(str(self.folder / name), {}, False, "claude")
            answers = []
            waiting = threading.Thread(target=lambda: answers.append(report()), daemon=True)
            waiting.start()
            waiting.join(0.5)
            self.assertEqual(answers, [])
            app.end_film(film, error)
            waiting.join(10)
            return answers[0]["film"]

        with laid_out, mock.patch.object(app, "pictured", return_value=[]):
            self.assertEqual(filmed("done.mp4"), None)
            self.assertIn(("done.mp4", "Video of the design"), [(f["file"], f["what"]) for f in given["files"]])
            self.assertEqual(filmed("failed.mp4", "the page was closed"), "the page was closed")
            app.start_film(str(self.folder / "slow.mp4"), {}, False, "claude")
            with mock.patch.object(binder, "FILM_WAIT", 0.1):
                self.assertEqual(report()["film"], "still running")
            self.assertNotIn("slow.mp4", [f["file"] for f in given["files"]])
            app.end_film(app.film["id"], "the graphics context was lost")  # before the report is asked
            self.assertEqual(report()["film"], "the graphics context was lost")

    def test_report_has_the_checks_that_start_while_it_waits_for_the_film(self):
        app = self.app
        given, laid_out = self.reporting(str(self.folder / "a.py"))
        app.pages.append(deque())
        film = app.start_film(str(self.folder / "a.mp4"), {}, False, "claude")
        answers, checks = [], app.checks
        with laid_out, mock.patch.object(app, "pictured", return_value=[]):
            waiting = threading.Thread(target=lambda: answers.append(app.report(str(self.folder / "a.pdf"), {}, "claude")), daemon=True)
            waiting.start()
            with app.cond:
                app.checks = {**checks, "running": True}  # as a new material does
            app.end_film(film, None)
            waiting.join(0.5)
            self.assertEqual(answers, [])
            with app.cond:
                app.checks = {**checks, "seconds": 7}
                app.touch()
            waiting.join(10)
        self.assertEqual((len(answers), given["checks"]["seconds"]), (1, 7))

    def test_no_report_of_an_older_version(self):
        _, laid_out = self.reporting(str(self.folder / "a.py"))
        self.app.build["status"] = "error"  # the last save does not build, and the build before it is still shown
        with laid_out:
            self.assertRaisesRegex(Exception, "does not build now", self.app.report, str(self.folder / "a.pdf"), {}, "claude")

    def test_names_that_a_script_does_not_see(self):
        from pool import SECRET
        hidden = ("GITHUB_TOKEN AWS_SECRET_ACCESS_KEY ANTHROPIC_API_KEY OPENAI_KEYS PGPASSWORD DB_PASS MYSQL_PWD SSHPASS "
                  "GPG_PASSPHRASE PRIVATEKEY GITHUB_PAT GOOGLE_APPLICATION_CREDENTIALS live_cad_token API_KEY1 DB_PASS_PROD DB_PASS1 MYSQL_PWD1 DB_PWD_PROD").split()
        seen = ("PATH PATHEXT PWD OLDPWD HOME TEMP UV_INDEX_INTERNAL_PASSWORD UV_KEYRING_PROVIDER GIT_CONFIG_COUNT "
                "GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 KEYBOARD_LAYOUT PYTHONPATH").split()
        self.assertEqual([name for name in hidden + seen if SECRET.match(name)], hidden)

    def test_report_gathers_one_build_and_every_export(self):
        app, path = self.app, str(self.folder / "a.py")
        given, laid_out = self.reporting(path)
        app.weighed.update(missing=["a"], surfaces=["skin"])
        with laid_out:
            app.report(str(self.folder / "a.pdf"), {}, "claude")
        self.assertEqual(given["summary_of_model"]["missing_mass"], 2)  # a limit is not known for want of either
        self.assertEqual(([(f["file"], f["what"]) for f in given["files"]], len(given["builds"])),
                         ([("a.step", ""), ("cut", "Stock layout, 3 sheets")], 1))
        self.assertEqual(given["order"]["vendors"][0]["lines"][0]["part"], "Glue")
        with mock.patch.object(app, "pictured", side_effect=lambda *a: self.show(2, path) or []):
            self.assertRaisesRegex(Exception, "model changed", app.report, str(self.folder / "b.pdf"), {}, "claude")

    def test_tables_in_linear_time_and_record_times(self):
        from binder import tables, valid_entry
        start = time.monotonic()
        tables("a|b\n" + "-|" * 100_000 + "x\n" + "a|b\n" + "-|\n" * 20_000)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(tables("| A |\n|---|\n| 1 |"), [(["a"], [{"a": "1"}])])
        self.assertFalse(valid_entry({"kind": "request", "text": "x", "t": "noon"}))
        self.assertTrue(valid_entry({"kind": "request", "text": "x", "t": time.time() * 1000}))

    def test_a_report_process_ends_with_its_children(self):
        from binder import end_tree
        sleep = "import time; time.sleep(60)"
        parent = subprocess.Popen(
            [sys.executable, "-c", f"import subprocess, sys; subprocess.run([sys.executable, '-c', {sleep!r}])"],
            stdout=subprocess.PIPE, start_new_session=True)
        time.sleep(1)
        start = time.monotonic()
        end_tree(parent)
        parent.communicate(timeout=30)  # the child holds the pipe: this ends only once both have
        self.assertLess(time.monotonic() - start, 30)


def scale(count=1500):
    """The scale report: python test_server.py scale"""
    folder = Path(tempfile.mkdtemp(prefix="cad-scale-"))
    server = Server()
    try:
        path = folder / "scale.py"
        path.write_text(scale_script(count), encoding="utf-8")
        server.ok("/api/state?wait=300")
        start = time.monotonic()
        state = server.ok("/api/open", {"path": str(path), "wait": 600})
        print(f"first build: {time.monotonic() - start:.1f} s wall, {state['build']['seconds']} s in the worker,",
              state["build"]["status"], state["build"]["summary"] and state["build"]["summary"]["parts"], "parts")
        before = server.ok(f"/api/model.json?b={state['build']['shown']}")["parts"]
        for thickness in (5.0, 6.0):
            start = time.monotonic()
            path.write_text(scale_script(count, thickness), encoding="utf-8")
            state = server.ok("/api/saved", {"path": str(path), "wait": 600})
            seconds = time.monotonic() - start
            _, model = server.request(f"/api/model.json?b={state['build']['shown']}")
            new = {p["mesh"] for p in model["parts"]} - {p["mesh"] for p in before}
            size = int(server.headers["Content-Length"])
            meshes = sum(len(server.request(f"/api/mesh/{name}")[1]) for name in new)
            before = model["parts"]
            print(f"edit of one plate: {seconds:.2f} s wall, {state['build']['seconds']} s in the worker; page "
                  f"downloads model.json {size / 1000:.0f} kB + {len(new)} mesh {meshes / 1000:.0f} kB")
    finally:
        server.close()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["scale"]:
        scale()
    else:
        unittest.main(verbosity=2)
