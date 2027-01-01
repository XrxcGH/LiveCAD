"""Materials and colors set in the window, face following, and mass."""
import bisect
import json
import math
import os
import tempfile
import time

from checks import FACE, LOOK_CHECKS, Bad, keys, need, number, studied_runs, vector
from history import few, named

LOOK_LIMIT = 1_000_000
ALIKE = 100  # faces of one area among which a color that moved far is still looked for
FACE_LIMIT = 300  # colored faces; each one is followed at every build


def look_file(model_path):
    return os.path.splitext(model_path)[0] + ".look.json"


def valid_look(values, catalog):
    """The keys of `values` that are valid, with the material under its listed name."""
    good = {k: values[k] for k in LOOK_CHECKS if values.get(k) is not None and LOOK_CHECKS[k](values[k])}
    if "material" in good:
        name = catalog and catalog["aliases"].get(good.pop("material").lower())
        if name:
            good["material"] = name
    return good


FACE_KEYS = ("ref", "color", "type", "center", "normal", "area", "origin")


def read_look(path, catalog):
    """(part looks, face records) from a look file, which anyone may have written.

    Raises ValueError for a file that cannot be loaded, so that nothing is written over it."""
    try:
        with open(path, "rb") as f:
            raw = f.read(LOOK_LIMIT + 1)
        if len(raw) > LOOK_LIMIT:
            raise ValueError(f"it is over {LOOK_LIMIT} bytes")
        data = json.loads(raw)
    except FileNotFoundError:
        return {}, []
    except (OSError, RecursionError) as e:
        raise ValueError(str(e))
    if type(data) is not dict:
        raise ValueError("it is not an object")
    parts = data.get("parts") if type(data.get("parts")) is dict else {}
    faces = data.get("faces") if type(data.get("faces")) is list else []
    parts = {ref: good for ref, v in parts.items() if type(v) is dict and (good := valid_look(v, catalog))}
    records = [{k: r[k] for k in FACE_KEYS} for r in faces
               if keys(r, FACE_KEYS) and type(r["ref"]) is str and FACE.fullmatch(r["ref"])
               and LOOK_CHECKS["color"](r["color"]) and type(r["type"]) is str and vector(r["center"])
               and vector(r["origin"]) and number(r["area"]) and (r["normal"] is None or vector(r["normal"]))]
    if len(records) > FACE_LIMIT:
        raise ValueError(f"it has over {FACE_LIMIT} colored faces")
    return parts, records


def write_whole(path, text):
    """Write a file beside the model, all of it or nothing."""
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
        for left in (2, 1, 0):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:  # on Windows, while a build reads it
                if not left:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def write_look(path, parts, records):
    data = {"parts": parts, "faces": [{k: r[k] for k in FACE_KEYS} for r in records]}
    text = json.dumps(data, indent=1)
    if len(text) > LOOK_LIMIT:  # it could not be read back
        raise OSError(f"it would be over {LOOK_LIMIT} bytes")
    write_whole(path, text)


def middle(mesh):
    return [(a + b) / 2 for a, b in zip(*mesh["bbox"])]


def signature(mesh, number_):
    """What identifies a face, in the mesh's own coordinates, so that moving a part changes nothing."""
    face = mesh["faces"][number_ - 1]
    return {"type": face["type"], "center": face["center"], "normal": face["normal"], "area": face["area"],
            "origin": middle(mesh)}


def rounded(*values):
    return tuple(round(v, 4) for v in values)


def surface(face):
    """Equal for a face and for the same face, unchanged, in another build."""
    return (face["type"], *rounded(*face["center"], *(face["normal"] or ()), face["area"]))


def plane(face):
    return rounded(*face["normal"], sum(c * n for c, n in zip(face["center"], face["normal"])))


class Faces:
    """A part's faces, found by area or by place, and what the build before had of them."""

    def __init__(self, mesh, before):
        self.faces, self.known = mesh["faces"], before is not None
        old = before["faces"] if before else []
        was = {surface(f) for f in old}
        self.kept = {i for i, f in enumerate(self.faces, 1) if surface(f) in was}
        self.planes = {}  # plane -> the old flat faces in it
        for face in old:
            if face["normal"]:
                self.planes.setdefault(plane(face), set()).add(surface(face))
        self.turned = {}  # normal -> flat faces that are not as they were
        columns = {}  # type -> area, x, y and z, each with the face's number
        for i, face in enumerate(self.faces, 1):
            for column, value in zip(columns.setdefault(face["type"], ([], [], [], [])), (face["area"], *face["center"])):
                column.append((value, i))
            if face["normal"] and i not in self.kept:
                self.turned.setdefault(rounded(*face["normal"]), []).append(i)
        self.columns = {kind: [sorted(c) for c in four] for kind, four in columns.items()}

    def near(self, kind, windows):
        """Numbers of one type's faces, from whichever column narrows them most. `windows[c]` are its ranges."""
        found = None
        for column, ranges in zip(self.columns.get(kind, ()), windows):
            cuts = [(bisect.bisect_left(column, (low,)), bisect.bisect_right(column, (high, math.inf)))
                    for low, high in ranges]
            if cuts and (found is None or sum(z - a for a, z in cuts) < found[0]):
                found = sum(max(0, z - a) for a, z in cuts), column, cuts
        return [i for a, z in found[2] for _, i in found[1][a:z]] if found else []

    def may_take(self, i, own):
        """May a color move to face `i`? Not to one that was there, nor into the plane of another old face."""
        face = self.faces[i - 1]
        return i not in self.kept and (not face["normal"] or self.planes.get(plane(face), own) <= own)


def follow_faces(records, meshes, before=lambda ref: None):
    """Point each face record at the face it describes now; `on` says whether it has one."""
    taken, found = set(), {}
    for record in records:
        record["on"] = False
    # (how far the face may have moved, as a share of the part's diagonal; how much its area may differ).
    # Exact faces first, so a moved one cannot take another's place; then near ones; then the same area anywhere;
    # then the only changed flat face that faces the same way.
    for share, spread in ((1e-6, 1e-6), (0.05, 0.8), (math.inf, 0.01), (None, None)):
        for record in records:
            ref, number_ = FACE.fullmatch(record["ref"]).groups()
            mesh = meshes(ref)
            if record["on"] or not mesh:
                continue
            own, count = int(number_), len(mesh["faces"])
            exact, same = share == 1e-6, {surface(record)}

            def index():  # made only when a record needs more than its own face
                if ref not in found:
                    found[ref] = Faces(mesh, before(ref))
                return found[ref]

            def free(i):
                return (ref, i) not in taken and (exact or index().may_take(i, same))

            if share is None:
                if record["normal"] is None or not index().known:
                    continue
                only = []
                for i in index().turned.get(rounded(*record["normal"]), ()):
                    if mesh["faces"][i - 1]["type"] == record["type"] and free(i):
                        only.append(i)
                        if len(only) > 1:
                            break
                best = only[0] if len(only) == 1 else None
            else:
                here = middle(mesh)
                # Unmoved in the part, or unmoved from the middle of a part that grew.
                grown = [h + c - o for h, c, o in zip(here, record["center"], record["origin"])]
                reach = share * math.dist(*mesh["bbox"]) + 1e-6

                def rank(i):
                    face = mesh["faces"][i - 1]
                    gap = min(math.dist(face["center"], record["center"]), math.dist(face["center"], grown))
                    if gap > reach:  # the cheapest test first: most faces fail it
                        return None
                    a, b = face["normal"], record["normal"]
                    differs = abs(face["area"] - record["area"]) / max(face["area"], record["area"], 1e-9)
                    if face["type"] != record["type"] or (a is None) != (b is None):
                        return None
                    if differs > spread or (a and sum(x * y for x, y in zip(a, b)) < 0.999):
                        return None
                    return None if not free(i) else (round(differs, 3), gap, i != own, i)

                # An unchanged face keeps its number, so most records cost one look.
                best = rank(own) if exact and own <= count else None
                if not best:
                    areas = [(record["area"] * (1 - spread) - 1e-6, record["area"] / (1 - spread) + 1e-6)]
                    places = [[(at - reach, at + reach) for at in (record["center"][k], grown[k])]
                              if share < math.inf else [] for k in range(3)]
                    near = index().near(record["type"], [areas, *places])
                    if share == math.inf and len(near) > ALIKE:
                        near = []  # anywhere among so many of one area would be a guess
                    best = min(filter(None, map(rank, near)), default=None)
                best = best and best[3]
            if best:
                taken.add((ref, best))
                record.update(signature(mesh, best), ref=f"{ref}#face{best}", on=True)


class Looks:
    """The part of the app that keeps looks and weighs."""

    def look(self):
        looks = {ref: v for ref, v in self.part_looks.items() if ref in self.parts}
        looks.update({r["ref"]: {"color": r["color"]} for r in self.face_looks if r["on"]})
        return looks

    def before_mesh(self, ref):
        """The mesh a part had in the build before, or None."""
        try:
            return self.mesh(self.before[ref]["mesh"]) if ref in self.before else None
        except (OSError, ValueError):
            return None

    def follow(self):
        """Follow the colored faces into a new build, and note in the look file where they went."""
        def stored(record):
            return json.dumps([record[k] for k in FACE_KEYS])

        was = [stored(r) for r in self.face_looks]
        follow_faces(self.face_looks, self.part_mesh, self.before_mesh)
        moved = {old: r for old, r in zip(was, self.face_looks) if old != stored(r)}
        if not moved or self.catalog is None:  # without the catalog, reading the file would drop its materials
            return
        path = look_file(self.shown_path)
        try:
            parts, records = read_look(path, self.catalog)  # another session may have written it
            if any(stored(r) in moved for r in records):
                write_look(path, parts, [moved.get(stored(r), r) for r in records])
        except (ValueError, OSError):
            pass  # the file stays as it is

    def density(self, ref, part):
        """In g/cm3, as the window or else the script has it, or None."""
        look = self.part_looks.get(ref, {})
        return look.get("density") or (
            self.catalog["density"][look["material"]] if "material" in look else part["density"])

    def moved_mass(self):
        """{joint: [kg, x, y, z]}: all the parts that it moves, also through other joints, and their center of mass as
        built. NaN when one of them has no material. Call with the lock held."""
        found = {joint: [0.0] * 4 for joint in self.joints}
        for ref, part in self.parts.items():
            volume, joint = self.mesh(part["mesh"])["volume"], part.get("joint")
            kg = volume * (self.density(ref, part) or math.nan) / 1e6 if volume > 0 else 0
            while joint:
                found[joint] = [total + kg * one for total, one in zip(found[joint], (1, *part["center"]))]
                joint = self.joints[joint]["on"]
        return {joint: [kg, *(moment / (kg or 1) for moment in moments)] for joint, (kg, *moments) in found.items()}

    def weigh(self):
        total, moment, missing, surfaces = 0.0, [0.0, 0.0, 0.0], [], []
        limits = [{**limit, "mass": 0.0, "missing": 0} for limit in self.limits]
        for ref, part in self.parts.items():
            header, density, counts = self.mesh(part["mesh"]), self.density(ref, part), part.get("limits", ())
            volume = header["volume"]
            if volume <= 0 or not density:
                if volume > 0:
                    missing.append(ref)
                elif not header["area"]:  # a drawn line weighs nothing
                    continue
                elif counts:  # no material gives an open surface a mass
                    surfaces.append(ref)
                for i in counts:
                    limits[i]["missing"] += 1
                continue
            grams = volume * density / 1000
            for i in counts:
                limits[i]["mass"] += grams
            total += grams
            moment = [m + grams * c for m, c in zip(moment, part["center"])]
        for limit in limits:
            limit["mass"] = round(limit["mass"], 6)  # as max is, so that a mass right at its limit is not over it
        self.weighed = {"total": total, "center": [m / total for m in moment] if total else None, "missing": missing,
                        "surfaces": surfaces, "limits": limits}

    def materials(self):
        if self.catalog is None:
            self.catalog = self.query({"job": "materials"}, 60)["materials"]
            self.rest(again=True)
        return self.catalog

    def set_look(self, refs, values, by="person"):
        need(values and set(values) <= set(LOOK_CHECKS), "give material, density, color or opacity")
        for key, value in values.items():
            need(value is None or LOOK_CHECKS[key](value), f"bad value for {key}")
        if values.get("material") is not None:
            catalog, asked = self.materials(), values["material"].lower()
            close = sorted({name for alias, name in catalog["aliases"].items() if asked and asked in alias})
            name = catalog["aliases"].get(asked) or (close[0] if len(close) == 1 else None)
            need(name, f"unknown material: {values['material']}" + (f"; did you mean {', '.join(close[:8])}?" if close else ""))
            values = {**values, "material": name}
        if self.shown_path and os.path.exists(look_file(self.shown_path)):
            self.materials()  # without the catalog, reading the file would drop its materials
        with self.cond:
            need(self.build["shown"] is not None, "nothing is built yet")
            # The file, not memory: another session, or a person, may have changed it since it was loaded.
            try:
                parts, records = read_look(look_file(self.shown_path), self.catalog)
            except ValueError as e:
                raise Bad(f"the look file is damaged, so it is left as it is: {e}")
            follow_faces(records, self.part_mesh, self.before_mesh)
            before = dict(parts), {r["ref"]: r["color"] for r in records}
            for ref in refs:
                face = FACE.fullmatch(ref)
                if not face:
                    need(ref in self.parts, f"no such part: {ref}")
                    new = {**parts.get(ref, {}), **values}
                    parts[ref] = {k: v for k, v in new.items() if v is not None}
                    if not parts[ref]:
                        del parts[ref]
                    continue
                mesh, number_ = self.part_mesh(face[1]), int(face[2])
                need(mesh and number_ <= len(mesh["faces"]), f"no such face: {ref}")
                need(all(k == "color" or v is None for k, v in values.items()), "a face takes only a color")
                if "color" in values:
                    records = [r for r in records if not (r["on"] and r["ref"] == ref)]
                    if values["color"] is not None:
                        records.append({"ref": ref, "color": values["color"], **signature(mesh, number_), "on": True})
            need(len(records) <= FACE_LIMIT, f"at most {FACE_LIMIT} faces can have their own color")
            try:
                write_look(look_file(self.shown_path), parts, records)
            except OSError as e:
                raise Bad(f"could not save the look file: {e}")
            self.part_looks, self.face_looks = parts, records
            self.weigh()
            # check again: strength counts the density and tells of the material, loads from a run are for the masses of
            # then, and the thread that a screw needs is for the material that it is in
            if self.checks and ({"material", "density"} & set(values) and (
                    any(self.parts.get(ref, {}).get("study") for ref in refs) or studied_runs(self.parts))
                    or "material" in values and any("fastener" in p for p in self.parts.values())):
                self.checks["build"] = None
                self.resting = False
            # A change right after one by the same person on the same parts is one line with it, and no line when
            # it puts back what was there: a dialog that is canceled does that, part by part.
            changed, log = dict.fromkeys(values), self.data / "activity.jsonl"
            last, self.looked = self.looked, None
            if (last and self.activity and self.activity[-1] is last["line"] and last["line"]["by"] == by
                    and time.time() - last["line"]["time"] <= 60 and set(refs) <= set(last["refs"])):
                self.activity.pop()
                try:
                    os.truncate(log, last["start"])
                except OSError:
                    pass
                refs, changed, before = last["refs"], {**last["changed"], **changed}, last["before"]
                if (parts, {r["ref"]: r["color"] for r in records}) == before:
                    self.touch()
                    return
            start = log.stat().st_size if log.exists() else 0
            what = "Recolored" if set(changed) == {"color"} else f"Set {', '.join(changed)} of"
            line = self.say("look", f"{what} {named(refs)}", by, refs, detail=few(refs, 20))
            self.looked = {"line": line, "refs": refs, "changed": changed, "before": before, "start": start}
            self.touch()
