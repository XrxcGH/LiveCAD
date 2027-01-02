"""One .zip with everything about a project, see Release in docs/protocol.md. Standard library only."""
import csv
import getpass
import hashlib
import io
import itertools
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

from binder import noted, parted, with_results
from cad_orders import listed
from checks import FLAT, Bad, need, required
from queries import safe_name

FORMAT = 1
TEXT_FILES = (".py", ".md", ".csv", ".step", ".stp", ".brep", ".dxf")  # those that are searched for private paths
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{d}{n}" for d in ("COM", "LPT") for n in range(10))}  # no file on Windows
# what report.py reads as a file, and the names that the person gave to be printed
UNSCRUBBED = ("cover", "drawings", "pictures", "prepared_by", "prepared_for", "drawn_by")
# names of people that are also words of a drawing or a shop, beside those that the plugin's own texts use
WORDS = {"april", "art", "august", "axle", "bevel", "bill", "blunt", "bronze", "brown", "burr", "bush", "cam", "chase",
         "chip", "chuck", "clamp", "clay", "coat", "cord", "dash", "deg", "dia", "die", "door", "drew", "dutch", "gate",
         "gold", "grant", "grey", "handle", "iron", "jack", "jig", "june", "knob", "lane", "latch", "lathe", "lever",
         "lid", "mason", "miles", "miller", "opt", "paint", "peg", "pierce", "qty", "ray", "reed", "rich", "rivet",
         "rose", "rusty", "sand", "sander", "servo", "shim", "silver", "std", "stepper", "stone", "taper", "temper",
         "tin", "trace", "typ", "wheel", "worm", "zinc"}
WHAT = {"1 Report": "The project report, with the drawings at its end",
        "2 Requirements": "What was required, and how it came out",
        "3 Research": "Documents used, decisions, and what was looked up",
        "4 Drawings": "Dimensioned drawings of the assembly and of each made part",
        "5 CAD": "STEP of the whole and of each part, and the source",
        "6 Manufacturing": "Flat patterns and 3D print files",
        "7 Parts and Orders": "Parts list, what to order, and wires",
        "8 Time and Tokens": "What the work took"}
TURNS = [(order, signs) for order in itertools.permutations(range(3)) for signs in itertools.product((1, -1), repeat=3)
         # the 24 quarter turns: those that mirror are left out
         if signs[0] * signs[1] * signs[2] == (1 if order in ((0, 1, 2), (1, 2, 0), (2, 0, 1)) else -1)]


def letters(n):
    """1 A, 26 Z, 27 AA"""
    return (letters((n - 1) // 26) if n > 26 else "") + chr(65 + (n - 1) % 26)


def value(text):
    n = 0
    for char in text.upper():
        n = 26 * n + ord(char) - 64
    return n


def named(text, most=50):
    """A file name that works on Windows, macOS, and Linux, and is short."""
    out = safe_name(text)[:most].strip("._") or "part"
    return "_" + out if out.split(".")[0].upper() in RESERVED else out


def unused(name, taken):
    base, n = name, 1
    while name.lower() in taken:
        n += 1
        name = f"{base}_{n}"
    taken.add(name.lower())
    return name


def record(mesh_name, header):
    """What a shape is compared by: its faces (and without volume its edges), seen from its center."""
    center = header["center"]

    def row(one, size):
        way = one.get("normal") or one.get("axis") or (0, 0, 0)
        return [one["type"], one[size], one.get("radius") or 0, *(a - b for a, b in zip(one["center"], center)), *way]

    return {"mesh": mesh_name, "volume": header["volume"], "area": header["area"],
            "faces": [row(f, "area") for f in header["faces"]],
            "edges": [] if header["volume"] else [row(e, "length") for e in header["edges"]]}


def turned(turn, vector):
    order, signs = turn
    return [signs[i] * vector[order[i]] for i in range(3)]


def near(a, b):
    return abs(a - b) <= max(0.001, 1e-6 * abs(a))


def rows(found, turn):
    out = []
    for kind, size, radius, *rest in found:
        way = turned(turn, rest[3:])
        # an axis points either way, the normal of a plane does not
        if kind != "plane" and next((v for v in way if abs(v) > 1e-6), 0) < 0:
            way = [-v for v in way]
        out.append((kind, [size, radius, *turned(turn, rest[:3]), *way]))
    return sorted(out, key=lambda r: (r[0], [round(v, 2) for v in r[1]]))


def turns(a, b):
    """The quarter turns under which two records are one shape, the identity first."""
    if a["mesh"] == b["mesh"]:
        yield TURNS[0]
        return
    if not (near(a["volume"], b["volume"]) and near(a["area"], b["area"])
            and len(a["faces"]) == len(b["faces"]) and len(a["edges"]) == len(b["edges"])):
        return
    # of a free-form face only area and center are known, which a left and a right hand gear share
    if any(row[0] == "other" for one in (a, b) for row in one["faces"] + one["edges"]):
        return
    still = [rows(a[table], TURNS[0]) for table in ("faces", "edges")]
    for turn in TURNS:
        if all(x[0] == y[0] and all(map(near, x[1], y[1]))
               for table, found in zip(("faces", "edges"), still) for x, y in zip(found, rows(b[table], turn))):
            yield turn


def close(a, b):
    """Equal, but for 0.01 in any number."""
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 0.01
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(close, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    return a == b


def differs(old, new):
    """(which of shape, material, process, drawing differ, whether it had to be turned). Each side has `record`,
    `material`, `process`, and `drawing`, with its datum from the center of the part."""
    found = list(turns(old["record"], new["record"]))
    out = [] if found else ["shape"]
    out += [key for key in ("material", "process") if old[key] != new[key]]
    plain = lambda notes: {k: v for k, v in notes.items() if k != "datum"}
    a, b = old["drawing"].get("datum"), new["drawing"].get("datum")
    same = plain(old["drawing"]) == plain(new["drawing"]) and (
        a == b if a is None or b is None else any(close(turned(t, b), a) for t in found or TURNS[:1]))
    return out + ([] if same else ["drawing"]), bool(found) and found[0] != TURNS[0]


def shape_change(a, b):
    if not near(a["volume"], b["volume"]):
        return f"shape: volume {a['volume']:.6g} to {b['volume']:.6g} mm³"
    if len(a["faces"]) != len(b["faces"]):
        return f"shape: {len(a['faces'])} to {len(b['faces'])} faces"
    return "shape: same volume, faces differ"


def compare(manifest, shapes, parts):
    """Give each of `parts` (number -> part) its revision and changes. Answers (removed, retired): what is gone since the
    last release, and every part that ever was and is no more, with its record."""
    then = lambda p: {**p, "record": shapes["parts"][p["id"]]}
    old = {p["id"]: then(p) for p in (manifest or {}).get("parts", ())}
    retired = {p["id"]: then(p) for p in (manifest or {}).get("retired", ())}
    gone = {i: p for i, p in old.items() if i not in parts}
    new = [i for i in parts if i not in old and i not in retired]
    renamed = {}
    for i in new:
        same = [g for g, p in gone.items() if not differs(p, parts[i])[0]]
        if len(same) == 1 and sum(not differs(gone[same[0]], parts[j])[0] for j in new) == 1:
            renamed[i] = same[0]
    for i, part in parts.items():
        was = old.get(i) or retired.get(i) or gone.get(renamed.get(i))
        if not was:
            part["revision"], part["changes"] = "A", ["new"] if manifest else []
            continue
        kinds, was_turned = differs(was, part)
        part["revision"] = letters(value(was["revision"]) + 1) if kinds else was["revision"]
        changes = [f"renamed from {was['name']}"] if i in renamed else ["new"] if i not in old else []
        for kind in kinds:
            changes.append(shape_change(was["record"], part["record"]) if kind == "shape" else
                           "drawing notes" if kind == "drawing" else f"{kind}: {was[kind]} to {part[kind]}")
        if i in old and was["quantity"] != part["quantity"]:
            changes.append(f"quantity {was['quantity']} to {part['quantity']}")
        elif i in old and "shape" not in kinds and (was_turned or not close(was["places"], part["places"])):
            changes.append("moved")
        part["changes"] = changes
    removed = [(p["name"], p["revision"]) for i, p in gone.items() if i not in renamed.values()]
    kept = ("id", "name", "revision", "material", "process", "drawing", "record")
    retired = {i: p for i, p in {**retired, **gone}.items() if i not in parts}
    return removed, [{k: p[k] for k in kept} for p in retired.values()]


def last_release(folder, stem, model):
    """(the letter of the next release, manifest and shapes of the last one or None). Only zips are read."""
    highest, zips = 0, {}
    for entry in Path(folder).iterdir() if os.path.isdir(folder) else ():
        match = re.fullmatch(rf"{re.escape(stem)}-([a-z]{{1,2}})(\.zip)?", entry.name, re.I)
        if match:  # also a folder or another file of this name takes its letter
            highest = max(highest, value(match[1]))
            if match[2] and entry.is_file():
                zips[value(match[1])] = entry
    for n in sorted(zips, reverse=True):
        try:
            with zipfile.ZipFile(zips[n]) as z:
                found = [i for i in z.namelist() if re.fullmatch(r"[^/]+/manifest\.json", i)]
                if not found:
                    continue  # a file of the person's
                manifest = json.loads(z.read(found[0]))
                shapes = json.loads(z.read(found[0].replace("manifest", "shapes")))
            assert manifest["format"] == FORMAT and type(shapes["parts"]) is dict
            other = manifest["model"]
        except Exception:
            raise Bad(f"releases/{zips[n].name} cannot be read. Fix it or move it.")
        need(other == model, f"releases/{zips[n].name} is of {other}, not of {model}: rename one of the scripts")
        return letters(highest + 1), manifest, shapes
    return letters(highest + 1), None, None


def alone(names):
    return rf"(?<![A-Za-z0-9])(?:{names})(?![A-Za-z0-9])"


def is_word(name):
    """Can the name of an account stand for something else in a note, as in "RADIUS 0.5 MAX"?"""
    root, seen = Path(__file__).parent.parent, re.compile(alone(re.escape(name)), re.I)
    texts = itertools.chain(root.glob("docs/*.md"), root.glob("skills/**/*.md"), root.glob("library/*.py"))
    return len(name) < 3 or name.lower() in WORDS or any(seen.search(f.read_text("utf-8")) for f in texts)


def scrubber(folders, token=""):
    """A function that takes absolute paths, the name of the account, and the window's token out of a text."""
    roots = sorted({str(f).rstrip("\\/") for f in folders if len(Path(f).parts) > 1}, key=len, reverse=True)
    steps = []
    for root in roots:
        pattern = r"[\\/]+".join(map(re.escape, re.split(r"[\\/]+", root)))
        steps.append((re.compile(r"(?<![\w.:-])" + pattern + r"(?:([\\/]+)|(?![\w.-]))", re.I if os.name == "nt" else 0),
                      lambda m: "" if m[1] else "(folder)"))
    try:
        user = getpass.getuser()
    except Exception:  # no account name to take out
        user = ""
    if user.lower() in ("user", "admin", "administrator", "root", "runner", "runneradmin"):
        user = ""
    if user:
        short = re.escape(re.sub(r"[ .]", "", user)[:6]) + r"~\d+"  # as Windows shortens it in a path
        names = "|".join([short, *map(re.escape, sorted({user, urllib.parse.quote(user)}, key=len, reverse=True))])
        ends = r"(?![A-Za-z0-9])"
        steps += [
            (re.compile(rf"((?:(?<![A-Za-z0-9])|(?<=%5C)|(?<=%2F))(?:users|home)(?:[\\/]|%5C|%2F)+)(?:{names}){ends}", re.I), lambda m: m[1] + "user"),
            (re.compile(rf"(?<=[\\/]){short}|(?<![A-Za-z0-9]){short}(?=[\\/])", re.I), lambda m: "user"),
            (re.compile(rf"(?<![\w.+-])(?:{names})(?=@[\w-]+\.)", re.I), lambda m: "user"),
            # a name that is a word, such as max, goes only where it is the name: a note has to stay as it is
            (re.compile(rf"(\b(?:(?:made|created|written|drawn|designed|modell?ed|checked|approved|saved|exported|prepared) by"
                        rf"|(?:author|creator|owner|account|user|username)\s*[:=])\s*[\"']?)(?:{names}){ends}", re.I)
             if is_word(user) else re.compile(alone(names), re.I),
             lambda m: (m[1] if m.re.groups else "") + "user")]

    def last(m):
        found = m[0].rstrip("\\/.,;:)")
        name = re.split(r"[\\/]+", found)[-1]
        return ("user" if name.lower() == user.lower() else name) + m[0][len(m[0].rstrip(".,;:)")):]

    end = r"[^\s\"'<>|*?`]*"
    steps += [
        (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:(?:/|\\{1,2})(?=[^\\/\s\"']{2})" + end), last),
        (re.compile(r"\\\\[\w.$-]{2,}\\" + end), last),
        (re.compile(r"(?<![\w.:/\\~-])/(?:home|Users|root|tmp|var|private|mnt|media|Volumes|opt|srv|workspace)/" + end), last),
        (re.compile(r"https?://(?:127\.0\.0\.1|localhost|\[::1\])[^\s\"'<>]*[?&]t=[^\s\"'<>]*"), lambda m: "(the CAD window)"),
        (re.compile(r"(?<=[?&]t=)[\w-]{20,}"), lambda m: "(token)")]
    if token:
        steps.append((re.compile(re.escape(token)), lambda m: "(token)"))

    def scrub(data):
        if isinstance(data, str):
            for pattern, put in steps:
                data = pattern.sub(put, data)
            return data
        if isinstance(data, dict):
            return {k: v if k in UNSCRUBBED else scrub(v) for k, v in data.items()}
        return [scrub(v) for v in data] if isinstance(data, (list, tuple)) else data

    return scrub


def scrub_file(path, scrub):
    """Whether something had to be taken out."""
    text = path.read_bytes().decode("utf-8", "surrogateescape")
    clean = scrub(text)
    if clean != text:
        path.write_bytes(clean.encode("utf-8", "surrogateescape"))
    return clean != text


def write_csv(path, table):
    text = lambda v: f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and v != "-" else v  # or a spreadsheet would run it
    path.parent.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows([map(text, row) for row in table])


def revised(table, revisions):
    """The table with a column of revisions, when a row of it names a made part."""
    head, *body = table
    found = [next((revisions[c] for c in row if isinstance(c, str) and c in revisions), "-") for row in body]
    return [[*head, "Revision"], *([*r, rev] for r, rev in zip(body, found))] if set(found) - {"-"} else table


def verify(path):
    """The finished zip against its own manifest: every file there, as it says, and nothing else."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        top = names[0].split("/")[0] if names else ""
        listing = json.loads(z.read(f"{top}/manifest.json"))["files"]
        need(sorted(names) == sorted([f"{top}/{f['path']}" for f in listing] + [f"{top}/manifest.json"]),
             "the package does not hold what its manifest lists, so it was not written")
        for f in listing:
            data = z.read(f"{top}/{f['path']}")
            need(len(data) == f["bytes"] and hashlib.sha256(data).hexdigest() == f["sha256"],
                 f"{f['path']} in the package is not what its manifest says, so it was not written")


class Release:
    """The part of the app that writes the package. It stands before Binder and History, whose `printed` and `say` it
    adds to while it runs."""

    released = None  # the run, see make_release

    def releasing(self):
        return bool(self.released) and self.released.get("thread") is threading.current_thread()

    def say(self, kind, text, *args, **more):
        # the report inside a release is not a file that the person has
        if not (self.releasing() and kind == "export" and not text.startswith("Saved release ")):
            return super().say(kind, text, *args, **more)

    def printed(self, script, source, path):
        if self.releasing():
            data = json.loads(Path(source).read_text("utf-8"))
            scrub = self.released["scrub"]
            if isinstance(data, dict):
                if data.get("document"):
                    data["requests"] = []  # the person's own words belong in the report alone
                if data.get("drawings"):
                    sheets = Path(data["drawings"])
                    sheets.write_text(json.dumps(scrub(json.loads(sheets.read_text("utf-8")))), "utf-8")
            Path(source).write_text(json.dumps(scrub(data)), "utf-8")
        return super().printed(script, source, path)

    def make_release(self, words, wait, by, token=""):
        """Start a release, or go on waiting for the one that runs. Answers how far it is."""
        with self.cond:
            run = self.released
            if run and run["running"]:
                need(run["words"] == words, "a release is being made: call it again with the same texts", 409)
            elif not (run and not run["told"] and run["words"] == words and self.current_build(run["build"])):
                run = self.released = {"running": True, "told": False, "words": words, "build": None, "release": None,
                                       "previous": None, "path": None, "done": 0, "total": 0, "error": None,
                                       "unchanged": False, "files": 0, "parts": 0, "open": [], "changes": [],
                                       "not_checked": []}
                run["thread"] = threading.Thread(target=self.released_run, args=(run, by, token), daemon=True)
                self.touch()
                run["thread"].start()
            self.cond.wait_for(lambda: not run["running"], wait)
            run["told"] = not run["running"]
            if run["error"]:
                raise Bad(run["error"], 409)
            return {k: v for k, v in run.items() if k not in ("thread", "words", "scrub", "told", "build")}

    def released_run(self, run, by, token):
        try:
            self.catch_up()
            with self.cond:
                self.resting = False
                self.cond.notify_all()
            self.wait(lambda: self.closing or self.settled(), 600)
            self.materials()  # for their names
            with tempfile.TemporaryDirectory(dir=self.data, ignore_cleanup_errors=True) as folder:
                self.package(run, Path(folder), by, token)
        except Bad as e:
            run["error"] = str(e)
        except Exception as e:  # the caller waits for an end, whatever happens
            run["error"] = f"the release failed: {type(e).__name__}: {e}"
        finally:
            with self.cond:
                run["running"] = False
                self.touch()

    def inputs(self):
        """The files that the release is of: path in the package -> bytes. Call with the lock held."""
        model = Path(self.shown_path)
        out, taken = {}, set()
        for path in [model, *(Path(p) for p in self.watched if p.lower().endswith(".py"))]:
            try:
                inside = path.relative_to(model.parent).as_posix()
            except ValueError:
                inside = path.name
            if f"5 CAD/Source/{inside}" not in out:
                out[f"5 CAD/Source/{unused(inside, taken)}"] = path.read_bytes()
        for name in ("requirements.md", "shop.json", "supplies.json"):
            if (model.parent / name).is_file():
                out[name] = (model.parent / name).read_bytes()
        return out

    def same_build(self, build, look, inputs):
        """Refuse to go on when what the files are made of has changed."""
        self.catch_up()
        with self.cond:
            need(self.current_build(build) and self.build["status"] == "ok" and json.dumps(self.look(), sort_keys=True) == look
                 and self.inputs() == inputs, "the model changed while the release was made: call release again")

    def made_parts(self, make, usual, scrub):
        """number (else name) -> what is known of each made part. Call with the lock held."""
        parts, clash = {}, []
        for row in make:
            lead = row["refs"][0][0]
            part = self.parts[lead]
            header = self.mesh(part["mesh"])
            notes = {**usual, **(part.get("drawing") or {}), **({"k": part["k"]} if part.get("k") is not None else {})}
            if "datum" in notes:
                notes["datum"] = [a - b for a, b in zip(notes["datum"], header["center"])]
            notes, name = scrub(notes), scrub(row["name"])  # as the manifest says them, or the next release sees a change
            places = []
            for refs in row["refs"]:
                one = self.parts[refs[0]]
                matrix = one["matrix"] or [float(i % 5 == 0) for i in range(16)]
                places.append([*one["center"], *(matrix[i] for i in (0, 1, 2, 4, 5, 6, 8, 9, 10))])
            number = parted(name)[0] or name
            new = {"id": number, "name": name, "labels": [row["name"]], "quantity": row["quantity"],
                   "material": self.material(lead), "process": part.get("process"), "drawing": notes,
                   "record": record(part["mesh"], header), "mass": row["mass"], "places": sorted(places), "lead": lead}
            if number not in parts:
                parts[number] = new
            elif differs(parts[number], new)[0]:
                clash.append(number)
            else:  # built in two places, which gives two meshes
                parts[number]["quantity"] += new["quantity"]
                parts[number]["places"] = sorted(parts[number]["places"] + places)
                parts[number]["labels"].append(row["name"])
        names = ", ".join(list(dict.fromkeys(clash))[:10])
        need(not clash, f"Different parts are called {names}. Give each its own number or name.")
        return parts

    def open_points(self, parts, beside):
        """([(name, detail)] that keep it from being ready, what was not checked). Call with the lock held."""
        c = self.checked()
        out = [(f"overlap: {' + '.join(sorted((o['a'], o['b'])))}", f"{o['volume']:.4g} mm³") for o in c["overlaps"]]
        out += [(f"motion: {m['joint']}: {m['a']} + {m['b']}", f"{m['volume']:.4g} mm³") for m in c["motion"]]
        out += [(f"loose: {group[0]}", "touches nothing") for group in c["loose"]]
        out += [(f"making: {m['name']}", text) for m in c["making"] for text in m["findings"]]
        out += [(f"strength: {s['name']}", "; ".join(s.get("notes") or []) or "does not pass its study")
                for s in c["strength"] if not s["ok"]]
        screws = c.get("screws") or {"findings": [], "skipped": []}
        out += [(f"screw: {f['name']}" + (f" in {f['in']}" if f["in"] else ""), f["text"]) for f in screws["findings"]]
        written = noted(beside / "requirements.md")["requirement"]
        judged = with_results(written, required(self.build["summary"], self.weighed))
        out += [(f"requirement: {r['requirement']}", f"{r['result']}" + (f": {r['measured']}" if r.get("measured") else ""))
                for r in judged if r["result"] in ("not met", "not known")]
        out += [(f"mass limit: {one['ref'].split('/')[-1]}",
                 f"{one['mass']:.6g} g, at most {one['max']:g}" + (f", without {one['missing']} parts" if one["missing"] else ""))
                for one in self.weighed["limits"] if "name" not in one and (one["mass"] > one["max"] or one["missing"])]
        out += [(f"process not stated: {p['name']}", "") for p in parts.values() if not p["process"]]
        skipped = [f"{s['count']} screws ({s['why']})" for s in screws["skipped"]]
        skipped += [f"requirement: {r['requirement']}" for r in judged if r["result"] == "not checked"]
        return out, skipped + [f"overlaps with {name}, not a closed solid" for name in c["unclosed"]]

    def lists(self, build, refs, supplies, materials, densities):
        """`tables` of cad_query.py, in a worker."""
        with tempfile.TemporaryDirectory(dir=self.data, ignore_cleanup_errors=True) as folder:
            out = Path(folder, "tables.json")
            asked = json.dumps([{"data": str(self.data), "build": build, "materials": materials,
                                 "densities": densities}, refs, supplies])
            code = ("import json\nfrom cad_query import tables, titled\n"
                    f"asked, refs, supplies = json.loads({asked!r})\n"
                    f"found = json.dumps(tables(titled(asked), refs, supplies))\n"
                    f"with open({str(out)!r}, 'w', encoding='utf-8') as f: f.write(found)")
            answer = self.query({"job": "run", "data": str(self.data), "build": build, "code": code, "script": False,
                                 "log": str(Path(folder, "log.txt")), "folder": str(self.data), "path": ""}, 600)
            need(not answer["ran"], f"the parts and order lists could not be made: {answer['ran']}")
            return json.loads(out.read_text("utf-8"))

    def package(self, run, out, by, token):
        with self.cond:
            need(self.build["shown"] is not None, "nothing is built yet")
            need(self.done >= self.wanted and self.build["status"] == "ok", "the model does not build now: fix it first")
            c = self.checks
            need(c and not c["running"] and c["build"] == self.build["shown"], "the checks are still running: call release again")
            need(not c["error"], f"the checks ended with an error: {c['error']}")
            build = run["build"] = self.build["shown"]
            model = Path(self.shown_path)
            beside = model.parent
            scrub = run["scrub"] = scrubber([beside, self.data, Path.home(), tempfile.gettempdir(),
                                             Path(__file__).parent.parent], token)
            look = json.dumps(self.look(), sort_keys=True)
            inputs = self.inputs()
            make, buy, wires, _ = self.parts_list()
            usual = {k: v for k, v in self.shop().get("drawing", {}).items() if k in ("tolerance", "finish")}
            parts = self.made_parts(make, usual, scrub)
            points, not_checked = self.open_points(parts, beside)
            made = {ref for row in make for refs in row["refs"] for ref in refs}
            rest = sorted([p["label"], self.mesh(p["mesh"])["volume"], *p["center"]]
                          for ref, p in self.parts.items() if ref not in made)
            supplies = self.supplies()
            stem = named(model.stem, 40)
            letter, last, shapes = last_release(beside / "releases", stem, model.name)
            try:
                removed, retired = compare(last, shapes, parts)
                basis = hashlib.sha256(json.dumps(
                    [run["words"], points, {k: v.decode("utf-8", "replace") for k, v in inputs.items() if "/" not in k}],
                    sort_keys=True).encode()).hexdigest()
                facts = {"bought": sorted([row["name"], row["quantity"]] for row in buy),
                         "order": {**listed(self.parts.values(), supplies), "wires": wires},
                         "sheets": self.shop().get("drawing", {}), "basis": basis}
                facts = json.loads(json.dumps(scrub(facts)))
                same = bool(last) and not removed and not any(p["changes"] for p in parts.values()) and all(
                    close(last[k], v) for k, v in facts.items()) and close(shapes["rest"], scrub(rest))
            except (KeyError, TypeError, ValueError, AttributeError):
                raise Bad("the last release in releases cannot be read. Fix it or move it.")
            if same:
                letter = last["release"]
                run.update(unchanged=True, release=letter, path=str(beside / "releases" / f"{stem}-{letter}.zip"))
                return
            run.update(release=letter, previous=last and last["release"])

            # every job of the export is made here, so that all are of this build
            revisions = {label: p["revision"] for p in parts.values() for label in [p["id"], *p["labels"]]}
            jobs, taken = [], set()

            def job(kind, path, refs, own, what, **item):
                target = out / path
                target.parent.mkdir(parents=True, exist_ok=True)
                made = self.exporting([(str(target), kind, refs)], own)
                jobs.append((kind, path, what, made, (str(target), kind, refs)))
                if kind == "pdf":
                    drawing = made["files"][0]["drawing"]
                    (drawing["items"][0] if own else drawing["options"]).update(item)
                return made

            refs = list(self.parts)
            root = next(iter(self.parts)).split("/")[0]
            job("step", f"5 CAD/{named(root)}.step", refs, False, None)
            for p in sorted(parts.values(), key=lambda p: p["id"]):
                base = unused(named(p["name"]), taken) + f"_rev_{p['revision']}"
                p["files"] = []
                solid, n, lead = p["record"]["volume"] > 0, p["quantity"], p["lead"]
                wanted = [("step", "5 CAD/Parts", [lead] * n), ("pdf", "4 Drawings", [lead])]
                wanted += [("dxf", "6 Manufacturing/Flat Patterns", [lead] * n)] if p["process"] in FLAT else []
                wanted += [("3mf", "6 Manufacturing/3D Print", [lead] * n)] if p["process"] == "print" else []
                for kind, where, some in wanted:
                    if kind in ("pdf", "3mf") and not solid:
                        points.append((f"{'drawing' if kind == 'pdf' else 'print'}: {p['name']}", "not a solid"))
                        continue
                    more = {"rev": p["revision"], "quantity": n} if kind == "pdf" else {}
                    job(kind, f"{where}/{base}.{kind}", some, True, p, **more)
            if make and len(make) + len(buy) > 1:
                made = job("pdf", "4 Drawings/Assembly.pdf", refs, False, None, rev=letter)
                for item in made["files"][0]["drawing"]["items"]:
                    item.update(made=False, **({"rev": revisions[item["label"]]} if item["label"] in revisions else {}))
            titles = self.titles(refs)
            densities = {r: self.density(r, self.parts[r]) for r in refs}
            run.update(total=len(jobs) + 7, parts=len(parts))
            self.touch()

        def step():
            with self.cond:
                run["done"] += 1
                self.touch()

        drawn = {}  # what drawings leave open -> the parts

        def gaps(answer):
            for gap in answer.get("gaps", ()):
                if gap["rule"] == "unread":
                    not_checked.append(gap["text"])
                else:
                    drawn.setdefault(gap["text"], {}).update(dict.fromkeys(gap["parts"] or [gap["rule"]]))

        for path, data in inputs.items():
            if path.startswith("5 CAD/") or path == "requirements.md":
                target = out / (path if "/" in path else f"2 Requirements/{path}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if target.suffix.lower() in TEXT_FILES and scrub_file(target, scrub) and target.suffix == ".py":
                    points.append((f"source: {target.name}", "an absolute path or a name was taken out, so this copy may not run"))
        for kind, path, part, made, target in jobs:
            try:
                answer = self.export([target], made)
                gaps(answer)
                points.extend(("drawing: not all drawn", text) for text in answer["left"])
                if part:
                    part["files"].append(path)
                if kind != "pdf" and kind != "3mf":
                    scrub_file(out / path, scrub)
            except Bad as e:
                if kind == "step":
                    raise
                what = {"dxf": "flat", "3mf": "print", "pdf": "drawing"}[kind]
                points.append((f"{what}: {part['name'] if part else 'assembly'}", str(e)))
            step()
        tables = self.lists(build, refs, supplies, titles, densities)
        for name, table in scrub(tables).items():
            if name == "parts" or len(table) > 1:
                write_csv(out / "7 Parts and Orders" / f"{name}.csv", revised(table, revisions) if name == "parts" else table)
        self.same_build(build, look, inputs)

        words = run["words"]

        def unique():
            # what many sheets leave open alike is one point
            sheets = [(f"drawing{'s' * (len(names) > 1)}: {', '.join([*names][:3])}"
                       + f", and {len(names) - 3} more" * (len(names) > 3), text) for text, names in drawn.items()]
            return [{"name": n, "detail": d} for n, d in dict.fromkeys((scrub(n), scrub(d)) for n, d in [*points, *sheets])]

        def paper(document, path, more=None):
            target = out / path
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                self.paper(document, str(target), words, more)
            except Bad as e:
                points.append((f"document: {target.name}", str(e)))
            step()

        target = out / "1 Report" / "Project Report.pdf"
        target.parent.mkdir()
        try:
            asked = [f"{p['name']}: {p['detail']}".rstrip(": ") for p in unique()]
            answer = self.report(str(target), {**words, "open": [*words.get("open", []), *asked]}, by,
                                 [{"file": name, "what": what} for name, what in WHAT.items()
                                  if name != "6 Manufacturing" or (out / name).is_dir()])
            gaps(answer)
            points.extend(("drawing: not all drawn", text) for text in answer.get("undrawn", ()))
            if "pictures" in answer.get("missing", ()):
                points.append(("pictures", "no 3D page was open, so the documents have none"))
        except Bad as e:
            points.append(("document: Project Report.pdf", str(e)))
        step()
        paper("requirements", "2 Requirements/Requirements.pdf")
        paper("research", "3 Research/Research Overview.pdf")
        paper("parts", "7 Parts and Orders/Parts List.pdf")
        paper("record", "8 Time and Tokens/Time and Tokens.pdf")
        found = unique()
        folders = [{"name": f.name, "what": WHAT[f.name]} for f in sorted(out.iterdir())
                   if f.name in WHAT and any(one.is_file() for one in f.rglob("*"))]
        paper("start", "Start Here.pdf",
              {"release": {"letter": letter, "ready": not found, "open": found, "folders": folders}})
        found = unique()

        changes = [{"part": p["name"], "from": was, "to": p["revision"], "text": p["changes"]}
                   for was, p in (({q["id"]: q["revision"] for q in (last or {}).get("parts", ())}.get(p["id"]), p)
                                  for p in parts.values()) if p["changes"]]
        changes += [{"part": name, "from": rev, "to": None, "text": ["removed"]} for name, rev in removed]
        keys = ("id", "name", "revision", "quantity", "material", "process", "mass", "drawing", "places", "changes", "files")
        manifest = scrub({
            "format": FORMAT, "model": model.name, "release": letter, "previous": run["previous"],
            "date": time.strftime("%Y-%m-%d"), "units": {"length": "mm", "mass": "g", "angle": "degrees"},
            "parts": [{k: p[k] for k in keys} for p in parts.values()], **facts,
            "removed": [name for name, _ in removed],
            "retired": [{k: v for k, v in p.items() if k != "record"} for p in retired],
            "open": found, "not_checked": list(dict.fromkeys(not_checked))})
        records = {**{p["id"]: p["record"] for p in retired}, **{i: p["record"] for i, p in parts.items()}}
        (out / "shapes.json").write_text(json.dumps(scrub({"parts": records, "rest": rest})), "utf-8")
        files = sorted(f for f in out.rglob("*") if f.is_file())
        manifest["files"] = [{"path": f.relative_to(out).as_posix(), "bytes": f.stat().st_size,
                              "sha256": hashlib.sha256(f.read_bytes()).hexdigest()} for f in files]
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1), "utf-8")
        self.same_build(build, look, inputs)
        final = self.zipped(out, beside / "releases", f"{stem}-{letter}")
        step()

        count = lambda test: sum(map(test, changes))
        summary = ", ".join(f"{n} {what}" for n, what in (
            (count(lambda c: bool(c["from"] and c["to"] and c["from"] != c["to"])), "changed"),
            (count(lambda c: c["text"] == ["new"]), "new"), (count(lambda c: c["to"] is None), "removed")) if n)
        with self.cond:
            run.update(path=str(final), files=len(files) + 1, open=found, changes=changes,
                       not_checked=manifest["not_checked"])
            self.say("export", f"Saved release {letter}: {summary or (f'{len(parts)} parts' if not last else 'no part changed')}",
                     by, detail=str(final))
            self.touch()

    def zipped(self, folder, releases, name):
        """Write the folder as releases/name.zip. It has that name only once it is whole and checked."""
        final = releases / f"{name}.zip"
        try:
            releases.mkdir(exist_ok=True)
            part = releases / f".{name}.{secrets.token_hex(8)}.part"
            try:
                with zipfile.ZipFile(part, "x", zipfile.ZIP_DEFLATED) as z:
                    for file in sorted(folder.rglob("*")):
                        if file.is_file():
                            z.write(file, f"{name}/{file.relative_to(folder).as_posix()}")
                verify(part)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
        except (OSError, zipfile.BadZipFile) as e:
            raise Bad(f"the package could not be written: {e}")
        end = time.monotonic() + 10
        while True:  # on Windows a virus scanner or a sync tool may hold the file for a moment
            try:
                need(not os.path.lexists(final), f"{final.name} is there already. The whole package is in releases/{part.name}")
                os.rename(part, final)
                return final
            except OSError as e:
                if time.monotonic() > end:
                    raise Bad(f"the package could not be renamed: {e}. It is whole in releases/{part.name}")
                time.sleep(0.5)
