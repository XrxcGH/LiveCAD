"""Materials and colors set in the window, face following, and mass."""
import json
import math
import os
import tempfile
import time

from checks import FACE, LOOK_CHECKS, Bad, keys, need, number, vector
from history import few, named

LOOK_LIMIT = 1_000_000
FACE_LIMIT = 300  # colored faces; each one is matched against every face of its part at every build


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


def write_look(path, parts, records):
    data = {"parts": parts, "faces": [{k: r[k] for k in FACE_KEYS} for r in records]}
    text = json.dumps(data, indent=1)
    if len(text) > LOOK_LIMIT:  # it could not be read back
        raise OSError(f"it would be over {LOOK_LIMIT} bytes")
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def middle(mesh):
    return [(a + b) / 2 for a, b in zip(*mesh["bbox"])]


def signature(mesh, number_):
    """What identifies a face, in the mesh's own coordinates, so that moving a part changes nothing."""
    face = mesh["faces"][number_ - 1]
    return {"type": face["type"], "center": face["center"], "normal": face["normal"], "area": face["area"],
            "origin": middle(mesh)}


def follow_faces(records, meshes):
    """Point each face record at the face it describes now; `on` says whether it has one."""
    taken = set()
    for record in records:
        record["on"] = False
    # (how far the face may have moved, as a share of the part's diagonal; how much its area may differ).
    # Exact faces first, so a moved one cannot take another's place; then near ones; then the same area anywhere.
    for share, spread in ((1e-6, 1e-6), (0.05, 0.8), (math.inf, 0.01)):
        for record in records:
            ref, number_ = FACE.fullmatch(record["ref"]).groups()
            mesh = meshes(ref)
            if record["on"] or not mesh:
                continue
            here = middle(mesh)
            offset = [c - o for c, o in zip(record["center"], record["origin"])]
            own, count = int(number_), len(mesh["faces"])
            reach = share * math.dist(*mesh["bbox"]) + 1e-6

            def rank(i):
                face = mesh["faces"][i - 1]
                a, b = face["normal"], record["normal"]
                differs = abs(face["area"] - record["area"]) / max(face["area"], record["area"], 1e-9)
                if (ref, i) in taken or face["type"] != record["type"] or (a is None) != (b is None):
                    return None
                if differs > spread or (a and sum(x * y for x, y in zip(a, b)) < 0.999):
                    return None
                # Unmoved in the part, or unmoved from the middle of a part that grew.
                gap = min(math.dist(face["center"], record["center"]),
                          math.dist([c - m for c, m in zip(face["center"], here)], offset))
                return None if gap > reach else (round(differs, 3), gap, i != own, i)

            # An unchanged face keeps its number, so most records cost one look.
            best = rank(own) if share == 1e-6 and own <= count else None
            best = best or min(filter(None, map(rank, range(1, count + 1))), default=None)
            if best:
                i = best[3]
                taken.add((ref, i))
                record.update(signature(mesh, i), ref=f"{ref}#face{i}", on=True)


class Looks:
    """The part of the app that keeps looks and weighs."""

    def look(self):
        looks = {ref: v for ref, v in self.part_looks.items() if ref in self.parts}
        looks.update({r["ref"]: {"color": r["color"]} for r in self.face_looks if r["on"]})
        return looks

    def weigh(self):
        total, moment, missing = 0.0, [0.0, 0.0, 0.0], []
        for ref, part in self.parts.items():
            volume = self.mesh(part["mesh"])["volume"]
            if volume <= 0:
                continue
            look = self.part_looks.get(ref, {})
            density = look.get("density") or (
                self.catalog["density"][look["material"]] if "material" in look else part["density"])
            if not density:
                missing.append(ref)
                continue
            grams = volume * density / 1000
            total += grams
            moment = [m + grams * c for m, c in zip(moment, part["center"])]
        self.weighed = {"total": total, "center": [m / total for m in moment] if total else None, "missing": missing}

    def materials(self):
        if self.catalog is None:
            self.catalog = self.query({"job": "materials"}, 60)["materials"]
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
            follow_faces(records, self.part_mesh)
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
