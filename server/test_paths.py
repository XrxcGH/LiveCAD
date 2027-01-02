"""The ways that arriving parts take (page/paths.js, run in node), checked with volumes. Run: python server/test_paths.py"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import build123d as b
import manifold3d
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cad_mesh import Placer, read_header  # noqa: E402

PLACES = 20  # looked at along each straight move


def model(shapes, data):
    """What the page knows of {ref: shape}: (parts, meshes)."""
    placer, parts, meshes = Placer(data), [], {}
    for ref, shape in shapes.items():
        place = placer.entry(getattr(shape, "wrapped", shape))
        parts.append({"ref": ref, **place})
        name = place["mesh"]
        if name not in meshes:
            path = os.path.join(data, "mesh", name)
            header = read_header(path)
            with open(path, "rb") as f:
                f.seek(4 + math.ceil(int.from_bytes(f.read(4), "little") / 4) * 4)
                floats = [np.frombuffer(f.read(4 * header[k]), "<f4") for k in ("positions", "normals", "lines")]
                index = np.frombuffer(f.read(4 * header["indices"]), "<u4")
            meshes[name] = {"positions": floats[0].tolist(), "normals": floats[1].tolist(), "index": index.tolist(),
                            "faces": header["faces"]}
    return parts, meshes


def paths(parts, meshes, arriving, seconds=60):
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy(HERE / "page" / "paths.js", Path(folder, "paths.mjs"))
        Path(folder, "in.json").write_text(json.dumps(
            {"parts": parts, "meshes": meshes, "arriving": arriving, "seconds": seconds}), "utf-8")
        Path(folder, "run.mjs").write_text(
            "import { readFileSync } from 'node:fs';\nimport { pathsFor } from './paths.mjs';\n"
            "const job = JSON.parse(readFileSync(new URL('./in.json', import.meta.url)));\n"
            "const began = performance.now();\nconst out = pathsFor(job);\n"
            "console.log(JSON.stringify({ ...out, ms: performance.now() - began }));\n", "utf-8")
        done = subprocess.run(["node", str(Path(folder, "run.mjs"))], capture_output=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)


def solids(parts, meshes):
    """ref -> the volume of the part at its place, or None when its mesh is not closed."""
    out = {}
    for part in parts:
        mesh = meshes[part["mesh"]]
        points = np.array(mesh["positions"]).reshape(-1, 3)
        _, first, weld = np.unique(np.rint(points * 1e4).astype(np.int64), axis=0, return_index=True, return_inverse=True)
        triangles = weld.reshape(-1)[np.array(mesh["index"])].reshape(-1, 3)
        triangles = triangles[(triangles != np.roll(triangles, 1, axis=1)).all(axis=1)]
        try:
            made = manifold3d.Manifold(manifold3d.Mesh(np.ascontiguousarray(points[first], np.float32),
                                                       np.ascontiguousarray(triangles, np.uint32)))
        except Exception:
            out[part["ref"]] = None
            continue
        if part["matrix"]:
            made = made.transform(np.array(part["matrix"]).reshape(4, 4).T[:3])
        out[part["ref"]] = None if made.is_empty() else made
    return out


def clashes(volumes, there, waves, ways):
    """{(arriving, already there): mm3 more overlap on the way than in its place}. `ways`: ref -> offsets from its place;
    `waves`: lists of refs in the order that they come; those of one wave count each other as there."""
    found, there = {}, set(there)
    for wave in waves:
        for ref in wave:
            moving, points = volumes[ref], [[0, 0, 0], *ways[ref]]
            for other in (there | set(wave)) - {ref}:
                if other in wave and ways[other] == points[1:]:
                    continue  # they move as one
                still = volumes[other]
                if moving is None or still is None:
                    continue
                # only what the boxes on the way can meet
                box, there_box = moving.bounding_box(), still.bounding_box()
                if any(box[k] + min(p[k] for p in points) > there_box[k + 3]
                       or box[k + 3] + max(p[k] for p in points) < there_box[k] for k in range(3)):
                    continue
                common = moving ^ still
                final = common.volume()
                for a, z in zip(points, points[1:]):
                    for k in range(1, PLACES + 1):
                        at = [p + (q - p) * k / PLACES for p, q in zip(a, z)]
                        meet = moving.translate(at) ^ still
                        # where it is counts too: only what overlaps in the place, of the one and of the other
                        more = max(meet.volume() - final, (meet - common).volume(),
                                   (meet.translate([-v for v in at]) - common).volume())
                        if more > max(1.0, 0.002 * min(moving.volume(), still.volume())):
                            found[ref, other] = max(found.get((ref, other), 0), round(more, 1))
        there |= set(wave)
    return found


def in_order(result):
    return [[ref for ref, way in result["paths"].items() if way["wave"] == n] for n in range(result["waves"])]


def rod(r, z0, z1):
    return b.Pos(0, 0, z0) * b.Cylinder(r, z1 - z0, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MIN))


def screw():
    """An M5 x 16 as its shapes are: the head from z = 0 up, the shank down."""
    return (rod(4.25, 0, 5) + rod(2.5, -16, 0) - rod(2, 2, 5)).clean()


class Paths(unittest.TestCase):
    def arrive(self, shapes, arriving):
        with tempfile.TemporaryDirectory() as data:
            os.mkdir(os.path.join(data, "mesh"))
            parts, meshes = model(shapes, data)
        result = paths(parts, meshes, arriving)
        ways = {ref: way["legs"] for ref, way in result["paths"].items()}
        self.assertEqual(set(ways), set(arriving))
        there = [p["ref"] for p in parts if p["ref"] not in arriving]
        self.assertEqual(clashes(solids(parts, meshes), there, in_order(result), ways), {})
        return result

    def comes_from(self, result, ref, side):
        """One straight move, from `side` of its place."""
        legs = result["paths"][ref]["legs"]
        self.assertEqual(len(legs), 1, (ref, legs))
        along = sum(x * y for x, y in zip(legs[0], side)) / math.hypot(*legs[0]) / math.hypot(*side)
        self.assertGreater(along, 0.999, (ref, legs))

    def test_screws_go_in_tip_first_whichever_way_they_point(self):
        # a clearance hole in a plate over a tapped hole in a block, whose thread overlaps the screw
        plate = b.Box(30, 30, 6) - b.Cylinder(2.75, 6)
        block = b.Pos(0, 0, -13) * b.Box(30, 30, 20) - rod(2.1, -18, -3)
        for turn, up in ((b.Rot(0, 0, 0), (0, 0, 1)), (b.Rot(180, 0, 0), (0, 0, -1)), (b.Rot(0, 90, 0), (1, 0, 0)),
                         (b.Rot(0, 40, 0), (math.sin(math.radians(40)), 0, math.cos(math.radians(40))))):
            with self.subTest(up=up):
                got = self.arrive({"plate": turn * plate, "block": turn * block, "screw": turn * b.Pos(0, 0, 3) * screw()},
                                  ["screw"])
                self.comes_from(got, "screw", up)
                self.assertGreater(math.hypot(*got["paths"]["screw"]["legs"][0]), 16)

    def test_a_washer_goes_on_before_its_screw(self):
        plate = b.Box(30, 30, 20) - rod(2.1, -10, 10)
        washer = rod(5, 10, 11) - rod(2.75, 10, 11)
        got = self.arrive({"screw": b.Pos(0, 0, 11) * screw(), "washer": washer, "plate": plate},
                          ["screw", "washer", "plate"])
        waves = {ref: way["wave"] for ref, way in got["paths"].items()}
        self.assertLess(waves["plate"], waves["washer"])
        self.assertLess(waves["washer"], waves["screw"])
        self.comes_from(got, "screw", (0, 0, 1))
        self.comes_from(got, "washer", (0, 0, 1))

    def test_a_bearing_comes_into_a_blind_pocket_from_the_open_side(self):
        # turned so that the open side points down, to the side that a box of the model does not suggest
        block = b.Box(40, 40, 20) - rod(11, -10, -3)
        bearing = rod(11, -10, -3) - rod(4, -10, -3)
        self.comes_from(self.arrive({"block": block, "bearing": bearing}, ["bearing"]), "bearing", (0, 0, -1))

    def test_a_gear_comes_onto_a_shaft_from_the_end_without_the_shoulder(self):
        shaft = rod(5, 0, 60) + rod(8, 10, 15)
        gear = rod(20, 15, 25) - rod(5, 15, 25)
        self.comes_from(self.arrive({"shaft": shaft, "gear": gear}, ["gear"]), "gear", (0, 0, 1))

    def test_a_part_without_a_free_way_stays_at_its_place(self):
        shell = b.Box(40, 40, 40) - b.Box(30, 30, 30)
        got = self.arrive({"shell": shell, "core": b.Box(10, 10, 10)}, ["core"])
        self.assertEqual(got["paths"]["core"]["legs"], [])
        # nor does it start in mid-air inside a closed space that is wider than its way is long
        got = self.arrive({"shell": b.Box(200, 200, 200) - b.Box(190, 190, 190), "core": b.Box(10, 10, 10)}, ["core"])
        self.assertEqual(got["paths"]["core"]["legs"], [])

    def test_a_ring_in_a_groove_does_not_hold_back_the_gear(self):
        shaft = rod(5, 0, 40) - (rod(6, 26, 27) - rod(4, 26, 27)) + rod(8, 5, 10)
        ring = rod(7, 26, 27) - rod(4, 26, 27)
        got = self.arrive({"shaft": shaft, "gear": rod(20, 10, 25) - rod(5, 10, 25), "ring": ring}, ["gear", "ring"])
        self.assertEqual(got["paths"]["ring"]["legs"], [])
        self.comes_from(got, "gear", (0, 0, 1))

    def test_a_motor_and_its_shaft_go_in_as_one(self):
        # neither moves alone: the collar of the shaft is shut into the body
        body = rod(10, 0, 20) - rod(6, 5, 15) - rod(3, 15, 20)
        rotor = rod(5, 6, 14) + rod(3, 6, 30)
        wheel = rod(12, 22, 32) - rod(3, 22, 30)
        got = self.arrive({"wheel": wheel, "motor/body": body, "motor/rotor": rotor}, ["motor/body", "motor/rotor"])
        for ref in ("motor/body", "motor/rotor"):
            self.comes_from(got, ref, (0, 0, -1))

    def test_a_base_comes_before_what_stands_on_it(self):
        # a deck, four posts, a lid, and screws down through lid and posts: the screws first in the list
        corners = [(x, y) for x in (-30, 30) for y in (-20, 20)]
        deck = b.Box(80, 60, 6) - [b.Pos(x, y, 0) * b.Cylinder(2, 6) for x, y in corners]
        shapes = {f"screw{n}": b.Pos(x, y, 29) * (rod(3, 0, 3) + rod(2, -12, 0)) for n, (x, y) in enumerate(corners)}
        shapes |= {f"post{n}": b.Pos(x, y, 13) * (b.Cylinder(5, 20) - b.Cylinder(2, 20)) for n, (x, y) in enumerate(corners)}
        shapes |= {"lid": b.Pos(0, 0, 26) * deck, "deck": deck}
        waves = {ref: way["wave"] for ref, way in self.arrive(shapes, list(shapes))["paths"].items()}
        posts, screws = ([waves[f"{kind}{n}"] for n in range(4)] for kind in ("post", "screw"))
        self.assertLess(waves["deck"], min(posts), waves)
        self.assertLess(max(posts), waves["lid"], waves)
        self.assertLess(waves["lid"], min(screws), waves)
        # on a table that was there before, the set has no base of its own
        on_table = {**shapes, "table": b.Pos(0, 0, -8) * b.Box(100, 80, 10)}
        waves = {ref: way["wave"] for ref, way in self.arrive(on_table, list(shapes))["paths"].items()}
        self.assertLess(waves["lid"], min(waves[f"screw{n}"] for n in range(4)), waves)

    def test_a_lid_comes_after_the_posts_that_it_lies_on(self):
        # square posts leave sideways from under the lid, and are smaller than it
        plate = b.Box(80, 60, 6)
        shapes = {f"post{n}": b.Pos(x, y, 13) * b.Box(10, 10, 20) for n, (x, y) in
                  enumerate((x, y) for x in (-30, 30) for y in (-20, 20))}
        shapes |= {"lid": b.Pos(0, 0, 26) * plate, "deck": plate}
        for extra in {}, {"table": b.Pos(0, 0, -8) * b.Box(100, 80, 10)}:
            waves = {ref: way["wave"] for ref, way in self.arrive({**shapes, **extra}, list(shapes))["paths"].items()}
            posts = [waves[f"post{n}"] for n in range(4)]
            self.assertLess(waves["deck"], min(posts), waves)
            self.assertLess(max(posts), waves["lid"], waves)

    def test_a_plate_comes_before_the_shaft_that_stands_in_it(self):
        # the shaft is held between two plates with a wheel on it, and a motor beside them is the base
        shapes = {"back": rod(40, 0, 10) - rod(4, 0, 10), "front": rod(40, 34, 44) - rod(4, 34, 44),
                  "shaft": (rod(4, -3, 40) + rod(6, 10, 14)).clean(), "wheel": rod(15, 20, 30) - rod(4, 20, 30),
                  "motor": b.Pos(55, 0, -20) * b.Box(30, 30, 120)}
        waves = {ref: way["wave"] for ref, way in self.arrive(shapes, list(shapes))["paths"].items()}
        self.assertLess(waves["back"], waves["shaft"], waves)
        self.assertLess(waves["shaft"], waves["wheel"], waves)
        self.assertLess(waves["wheel"], waves["front"], waves)

    def test_a_key_does_not_come_before_the_shaft_that_it_sits_in(self):
        # the shaft can leave to the side at once; the key only after the cap over it
        shaft = rod(6, 0, 40) - b.Pos(5, 0, 20) * b.Box(4, 4, 12)
        key = b.Pos(5.5, 0, 20) * b.Box(5, 4, 12)
        cap = b.Pos(10, 0, 20) * b.Box(4, 8, 8)
        got = self.arrive({"shaft": shaft, "key": key, "cap": cap}, ["shaft", "key", "cap"])
        waves = {ref: way["wave"] for ref, way in got["paths"].items()}
        self.assertLess(waves["shaft"], waves["key"])
        self.assertLess(waves["key"], waves["cap"])

    def test_an_overlap_frees_only_itself_and_not_the_wall_beyond(self):
        # a floor of 5 mm and a roof, open to the sides: a block stands 0.1 mm deep in the floor
        frame = (b.Pos(0, 0, -2.5) * b.Box(60, 30, 5) + b.Pos(0, 0, 25) * b.Box(60, 30, 5)
                 + b.Pos(0, 12.5, 11.25) * b.Box(60, 5, 22.5))
        got = self.arrive({"frame": frame, "block": b.Pos(0, 0, 9.9) * b.Box(20, 20, 20)}, ["block"])
        legs = got["paths"]["block"]["legs"]
        self.assertTrue(all(-1e-6 < p[2] < 2.7 for p in legs), legs)  # neither into the floor nor into the roof

    def test_holes_through_both_walls_do_not_free_the_way_through_the_walls(self):
        # a plug a little large for its tube, and a hole through both: along the hole, the plug would cut the tube
        hole = b.Pos(0, 0, 10) * b.Rot(90, 0, 0) * b.Cylinder(2, 80)
        tube = rod(30, 0, 100) - rod(28, 0, 100) - hole
        got = self.arrive({"tube": tube, "plug": rod(28.05, 0, 20) - hole}, ["plug"])
        legs = got["paths"]["plug"]["legs"]
        self.assertTrue(all(abs(p[0]) < 1e-6 and abs(p[1]) < 1e-6 for p in legs), legs)

    def test_a_part_too_large_to_look_at_whole_is_not_taken_as_free(self):
        # a cover in a tray with many holes, and a lip over one of its edges
        tray = b.Pos(0, 0, -2) * b.Box(900, 900, 4)
        tray -= [b.Pos(x * 55 - 385, y * 55 - 385, -2) * b.Cylinder(5, 4) for x in range(15) for y in range(15)]
        tray += b.Pos(-452.5, 0, 5) * b.Box(5, 900, 14) + b.Pos(-446, 0, 10.5) * b.Box(18, 900, 3)
        self.arrive({"tray": tray, "cover": b.Pos(0, 0, 2) * b.Box(898, 898, 4)}, ["cover"])

    def test_a_newer_question_ends_the_older_search_and_what_has_shown_stays(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(HERE / "page" / "fitting.js", Path(folder, "fitting.mjs"))
            Path(folder, "run.mjs").write_text("""
const workers = [];
globalThis.Worker = class { constructor() { workers.push(this); this.ended = false; } postMessage() {} terminate() { this.ended = true; } };
const { fitOf, kept } = await import('./fitting.mjs');
const build = () => ({ parts: [] });
const old = fitOf(build(), ['a'], true), film = fitOf(build(), ['a']), next = fitOf(build(), ['a'], true);
const shown = new Map(), late = { done: false, waves: 1, paths: {} };
kept(shown, 'a', 0.2, late);
const after = kept(shown, 'a', 0.5, { done: true, waves: 1, paths: { a: { wave: 0, legs: [[1, 0, 0]] } } });
console.log(JSON.stringify({ ended: workers.map(w => w.ended), done: [old.done, film.done, next.done],
  after: Object.keys(after.paths) }));
process.exit();
""", "utf-8")
            done = subprocess.run(["node", str(Path(folder, "run.mjs"))], capture_output=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        got = json.loads(done.stdout)
        self.assertEqual(got, {"ended": [True, False, False], "done": [True, False, False], "after": []})

    def test_the_window_plays_the_items_wave_by_wave(self):
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(HERE / "page" / "order.js", Path(folder, "order.mjs"))
            Path(folder, "run.mjs").write_text("""
import { inWaves, paced } from './order.mjs';
const part = ref => ({ ref }), plate = part('plate'), lid = part('lid'), pins = [part('a'), part('b')];
// the lid is made first in the script, but goes on last; the pins are bought and came with it
const items = [{ lead: lid, parts: [lid, ...pins], old: new Map(), states: 'steps' }, { lead: plate, parts: [plate], old: new Map() }];
const fit = { waves: 3, paths: { plate: { wave: 0 }, a: { wave: 1 }, b: { wave: 1 }, lid: { wave: 2 } } };
const got = inWaves(items, fit);
const all = Array.from({ length: 30 }, (_, n) => ({ wave: n }));
const { rate, least, end } = paced(all, 0, 10, () => 0.9);
console.log(JSON.stringify({ order: got.map(i => i.parts.map(p => p.ref)), states: got.map(i => i.states ?? null),
  seconds: end / 1000, real: least / rate, deadlines: all.map(i => i.deadline) }));
""", "utf-8")
            done = subprocess.run(["node", str(Path(folder, "run.mjs"))], capture_output=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        got = json.loads(done.stdout)
        self.assertEqual(got["order"], [["plate"], ["a", "b"], ["lid"]])
        self.assertEqual(got["states"], [None, None, "steps"])
        self.assertAlmostEqual(got["real"], 0.5)  # also when 30 waves take longer than asked
        self.assertAlmostEqual(got["seconds"], 15)
        self.assertEqual(got["deadlines"], sorted(got["deadlines"]))

    def test_a_part_has_its_new_shape_before_anything_goes_into_it(self):
        # a plate gets holes and its screws in one save: nothing to wait for on the screws' side, as far as paths go
        with tempfile.TemporaryDirectory() as folder:
            shutil.copy(HERE / "page" / "order.js", Path(folder, "order.mjs"))
            Path(folder, "run.mjs").write_text("""
import { inWaves } from './order.mjs';
const part = ref => ({ ref }), plate = part('plate'), screws = [part('a'), part('b')];
const items = [{ lead: screws[0], parts: screws, old: new Map(), states: null },
  { lead: plate, parts: [plate], old: new Map([['plate', plate]]), asked: true }];
console.log(JSON.stringify([{ waves: 1, paths: {} }, { waves: 1, paths: { a: { wave: 0 }, b: { wave: 0 } } }]
  .map(fit => inWaves(items, fit).map(i => [i.parts.map(p => p.ref), i.asked ?? null]))));
""", "utf-8")
            done = subprocess.run(["node", str(Path(folder, "run.mjs"))], capture_output=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr
        for got in json.loads(done.stdout):
            self.assertEqual(got, [[["plate"], False], [["a", "b"], None]])

    def test_many_parts_in_time(self):
        shapes, plate = {}, b.Box(300, 200, 10)
        spots = [(x * 18 - 126, y * 18 - 81) for x in range(15) for y in range(10)]
        plate -= [b.Pos(x, y, 0) * b.Cylinder(2.1, 10) for x, y in spots]
        washer, one = rod(5, 5, 6) - rod(2.75, 5, 6), b.Pos(0, 0, 6) * screw()
        shapes["plate"] = plate
        for n, (x, y) in enumerate(spots):
            shapes[f"washer{n}"], shapes[f"screw{n}"] = b.Pos(x, y, 0) * washer, b.Pos(x, y, 0) * one
        with tempfile.TemporaryDirectory() as data:
            os.mkdir(os.path.join(data, "mesh"))
            parts, meshes = model(shapes, data)
        got = paths(parts, meshes, list(shapes)[1:])
        print(f"300 parts: {got['ms']:.0f} ms, {got['waves']} waves")
        self.assertEqual(sum(not way["legs"] for way in got["paths"].values()), 0)
        self.assertLess(got["ms"], 4000)


if __name__ == "__main__":
    unittest.main()
