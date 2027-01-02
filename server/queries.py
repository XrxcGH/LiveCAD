"""Questions about a build: measure, run, export, compare."""
import json
import os
import posixpath
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from binder import parted
from cad_processes import PROCESSES
from checks import EXPORTS, FLAT, NAMED, Bad, need
from history import compare, few
from cad_orders import listed

PRINTED = 8000  # characters of what `run` printed that go into an answer


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._")[:80] or "part"


class Queries:
    """The part of the app that answers about shapes."""

    def shown(self):
        with self.cond:
            need(self.build["shown"] is not None, "nothing is built yet")
            return {"data": str(self.data), "build": self.build["shown"]}

    def measure_refs(self, a, b):
        shown = self.shown()
        answer = self.query({"job": "measure", **shown, "a": a, "b": b}, 60)["measure"]
        with self.cond:
            if self.build["shown"] == shown["build"]:  # not of a model that has since been replaced
                # without the face and edge lists, which every state event would carry
                self.measure = {**answer, "properties": {
                    k: {n: v for n, v in p.items() if n not in ("faces", "edges")}
                    for k, p in answer["properties"].items()}}
                self.touch()
        return answer

    def run(self, code, timeout):
        start = time.monotonic()
        log = self.data / f"run-{secrets.token_hex(8)}.txt"
        with self.cond:
            need(self.model, "no model is open")
            path = self.shown_path or self.model["path"]  # a new project can already look things up
            job = {"job": "run", "data": str(self.data), "build": self.build["shown"], "code": code, "log": str(log),
                   "folder": os.path.dirname(path), "script": path.lower().endswith(".py"), "path": path}
        try:
            reply = self.query(job, timeout)
            error, actions = reply["ran"], reply["actions"]
            if any(a[0] == "look" for a in actions):
                self.materials()  # may ask a worker, so before the lock
            with self.cond:  # no build ends between the check and the changes
                need(self.build["shown"] == job["build"] or not re.search(r"#(face|edge)\d", json.dumps(actions)),
                     "the model was rebuilt during this run, run it again")
                for action in actions:
                    if action[0] == "say":
                        need(action[1].strip(), "say something")
                        self.say("say", action[1], "claude")
                        self.touch()
                    elif action[0] == "view":
                        self.set_view(action[1], "claude")
                    else:
                        self.set_look(action[1], action[2], "claude")
        except (Bad, TypeError, AttributeError) as e:  # a timeout, a crash, or a bad view() or look()
            error = str(e)
        try:
            with open(log, "rb") as f:
                f.seek(max(0, os.path.getsize(log) - 80_000))
                output = f.read().decode("utf-8", "replace").replace("\r\n", "\n")
            log.unlink()
        except OSError:
            output = ""
        if (more := len(output) - PRINTED) > 0:
            half = PRINTED // 2
            output = f"{output[:half]}\n[{more:,} characters are left out here: print less, or write them to a file]\n{output[-half:]}"
        return {"output": output, "error": error, "seconds": round(time.monotonic() - start, 2)}

    def chosen(self, refs):
        """The part refs that `refs` name: parts, or groups of them; none means all."""
        with self.cond:
            need(self.build["shown"] is not None, "nothing is built yet")
            if not refs:
                return list(self.parts)
            found = {}
            for ref in refs:
                under = [p for p in self.parts if p == ref or p.startswith(ref + "/")]
                need(under, f"no such part: {ref}")
                found.update(dict.fromkeys(under))
            return list(found)

    def drawing(self, refs):
        """What a drawing of these parts says, apart from what is measured. Call with the lock held."""
        make, buy, _, _ = self.parts_list(refs)
        need(make, "a drawing needs a part that is made: these are bought or wires")
        settings = self.shop().get("drawing", {})
        usual = {k: v for k, v in settings.items() if k in ("tolerance", "finish")}
        items = []
        for row in make + buy:
            part = self.parts[row["refs"][0][0]]
            number, name = parted(row["name"])
            items.append({**{k: row[k] for k in ("quantity", "material", "mass", "refs")}, "label": row["name"], "number": number,
                          "name": name, "process": part.get("process") or "", "k": part.get("k"), "gear": part.get("gear"), "made": not row["bought"],
                          "drawing": {**usual, **part.get("drawing", {})}})
        whole = posixpath.commonpath(refs).split("/")[-1] or Path(self.shown_path).stem
        number, name = parted(re.sub(r"~\d+$", "", whole))
        wires = sum(bool(self.parts[r].get("wire")) and self.parts[r].get("process") != "bought" for r in refs)
        return {"items": items, "options": {**settings, "number": number, "name": name, "date": time.strftime("%Y-%m-%d"),
                                            "drawing": usual, "wires": wires}}

    def sheets(self, path):
        """Write the sheets of the whole model as JSON for drawing.py. The answer names what could not be drawn, and
        what the sheets leave open."""
        with self.cond:
            what = self.drawing(list(self.parts))
            job = {"job": "export", **self.shown(), "log": str(self.data / f"export-{secrets.token_hex(8)}.txt"), "name": "", "colors": {}, "materials": {},
                   "files": [{"path": str(path), "format": "pdf", "refs": [], "own": False, "drawing": what}]}
        return self.query(job, 900)

    def exporting(self, targets, own):
        """The job that writes [(path, format, refs)]. Call with the lock held since the refs were chosen, so that all of
        it is of one build, and for a format in NAMED after materials()."""
        for _, kind, refs in targets:
            need(kind != "dxf" or len({self.flat(r) for r in refs}) == 1,
                 "a DXF file takes one part: name it with refs, or use each")
        named = {r for _, kind, refs in targets if kind in ("dxf", "csv") for r in refs}
        colors = {r: v.get("color") or self.catalog["color"][v["material"]] for r, v in self.look().items()
                  if ("color" in v or "material" in v) and "#" not in r}
        return {"job": "export", **self.shown(), "log": str(self.data / f"export-{secrets.token_hex(8)}.txt"),
                "supplies": self.supplies() if any(kind == "csv" for _, kind, _ in targets) else [],
                "name": safe_name(Path(self.shown_path).stem),
                "colors": colors, "materials": self.titles(named),
                "densities": {r: self.density(r, self.parts[r]) for r in named}, "printer": self.shop().get("print") if own else None,
                "files": [{"path": str(Path(path).parent / f".{secrets.token_hex(8)}.{kind}"), "format": kind, "refs": refs,
                           "own": own, "drawing": self.drawing(refs) if kind == "pdf" else None} for path, kind, refs in targets]}

    def export(self, targets, job, by=None):
        """Do the job of `exporting`. Each file appears whole, under its final name, or not at all. The answer names what
        a drawing lacks, and the titles of its sheets."""
        temporary = [Path(f["path"]) for f in job["files"]]
        try:
            answer = self.query(job, 600)
            for source, (path, kind, _) in zip(temporary, targets):
                if kind == "pdf":  # the worker wrote the sheets
                    self.printed("drawing.py", source, path)
                else:
                    os.replace(source, path)
            if by and (counted := [one for one in answer.get("gaps", []) if one["rule"] != "unread"]):
                with self.cond:
                    self.say("export", f"{len(counted)} thing{'s' if len(counted) > 1 else ''} to settle on the drawings", by,
                             ok=not any(one["rule"] in ("thread", "fit", "number") for one in counted),
                             detail="\n".join(f"{', '.join(one['parts'])}: {one['text']}" for one in counted))
                    self.touch()
            return answer
        except OSError as e:
            raise Bad(f"could not write the file: {e}")
        finally:
            for file in [*temporary, Path(job["log"])]:
                file.unlink(missing_ok=True)

    def per_part(self, folder, refs, kind):
        """One (path, format, refs) for each different part, under a name of its own."""
        need(kind != "csv", "a cut list is one file: leave each out")
        if kind == "pdf":
            refs = [r for r in refs if self.parts[r].get("process") != "bought" and not self.parts[r].get("wire")]
            need(refs, "a drawing needs a part that is made: these are bought or wires")
        if kind == "dxf":
            refs = [r for r in refs if self.parts[r].get("process") in FLAT]
            need(refs, "no part here has a process that starts from a flat sheet: " + ", ".join(FLAT))
        different = {}  # a row of the parts list is a file; a flat pattern says less, but has the number on it too
        for ref, title in self.titles(refs).items():
            key = self.flat(ref) if kind == "dxf" else self.row_of(ref, title)[0]
            different.setdefault(key, []).append(ref)
        targets, names = [], set()
        for same in different.values():
            base = name = safe_name(self.parts[same[0]]["label"])
            n = 1
            while name.lower() in names:
                n += 1
                name = f"{base}_{n}"
            names.add(name.lower())
            targets.append((os.path.join(folder, f"{name}.{kind}"), kind, same))
        return targets

    def not_flat(self, asked):
        """What to say of parts that were asked for one by one and start from no flat sheet. Call with the lock held."""
        return [f"{self.parts[r]['label']}: no process that starts from a flat sheet"
                for r in dict.fromkeys(asked) if r in self.parts and self.parts[r].get("process") not in FLAT]

    def nest(self, folder, asked, overwrite, by=None):
        """Write all flat patterns laid out on stock sheets, a DXF for each. Answers as export_to does, and with the
        sheets of an earlier layout that still lie there."""
        self.materials()  # for their names
        with tempfile.TemporaryDirectory(dir=self.data) as out:
            with self.cond:
                refs, left, flats = self.chosen(asked), self.not_flat(asked), {}
                for _, _, same in self.per_part("", refs, "dxf"):  # equal ones are laid out as one, whatever their names
                    flats.setdefault(self.flat(same[0])[1:], []).extend(same)
                job = {"job": "nest", **self.shown(), "log": str(Path(out, "log.txt")), "out": out, "shop": self.shop(),
                       "materials": self.titles(refs), "parts": list(flats.values())}
            answer = self.query(job, 900)
            left += answer["left"]
            need(answer["files"], "nothing here can be laid out: " + "; ".join(left[:5]))
            files, stems = [], {}
            for f in answer["files"]:
                stock = f["process"], f["material"], f["thickness"]
                if stock not in stems:  # two materials can shorten to one name
                    base = stem = f"{safe_name(f'{PROCESSES[stock[0]]} {stock[1]}')[:60]}_{stock[2]:g}_mm"
                    while stem.lower() in (s.lower() for s in stems.values()):
                        stem = f"{base}_{len(stems) + 1}"
                    stems[stock] = stem
                files.append({"path": os.path.join(folder, f"{stems[stock]}_Sheet_{f['number']}.dxf"), "refs": f["refs"],
                              "count": len(f["refs"]), "size": os.path.getsize(f["path"]), "used": f["used"]})
            existing = [f["path"] for f in files if os.path.lexists(f["path"])]
            need(overwrite or not existing, f"the file exists, say overwrite: {', '.join(existing[:5])}")
            try:
                os.makedirs(folder, exist_ok=True)
                for made, f in zip(answer["files"], files):
                    shutil.move(made["path"], f["path"])
                new = {os.path.basename(f["path"]) for f in files}
                old = sorted(n for n in os.listdir(folder) if re.fullmatch(r".+_mm(_\d+)?_Sheet_\d+\.dxf", n) and n not in new)
            except OSError as e:
                raise Bad(f"could not write the file: {e}")
        if by:
            with self.cond:
                self.say("export", f"Laid out {len(files)} sheet{'s' * (len(files) != 1)} in {os.path.basename(folder)}", by, refs,
                         detail=few(refs, 20))
                self.touch()
        return {"files": files, "left": left, "old": old}

    def material(self, ref):
        """The one set in the window, or the script's own."""
        return self.part_looks.get(ref, {}).get("material") or self.parts[ref]["material"]

    def titles(self, refs):
        """What the materials of these parts are called. Call with the lock held, and after materials()."""
        titles = {m["name"]: m["title"] for m in self.catalog["list"]} if self.catalog else {}
        return {r: titles.get(self.material(r), self.material(r)) for r in refs}

    def flat(self, ref):
        """All that one flat pattern stands for: the name on it, and what it is cut from and how."""
        part = self.parts[ref]
        return part["label"], part["mesh"], part.get("k"), part.get("process"), self.material(ref)

    def export_to(self, path, refs, each, overwrite, kind, by):
        if each:
            need(kind in EXPORTS, "format must be one of " + ", ".join(EXPORTS))
        else:
            kind = os.path.splitext(path)[1][1:].lower()
            need(kind in EXPORTS, "path must end in ." + ", .".join(EXPORTS))
            need(os.path.isdir(os.path.dirname(path)), "the folder does not exist")
        if kind in NAMED:
            self.materials()
        with self.cond:  # one build's parts throughout
            left = self.not_flat(refs) if each and kind == "dxf" else []
            refs = self.chosen(refs)
            targets = self.per_part(path, refs, kind) if each else [(path, kind, refs)]
            job = self.exporting(targets, each)
            unsourced = len(listed(self.parts[r] for r in refs)["without"]) if kind == "csv" else 0
        existing = [t for t, _, _ in targets if os.path.lexists(t)]
        need(overwrite or not existing, f"the file exists, say overwrite: {', '.join(existing[:5])}")
        try:
            if each:
                os.makedirs(path, exist_ok=True)
        except OSError as e:
            raise Bad(f"could not make the folder: {e}")
        answer = self.export(targets, job, by)
        left += answer["left"]
        files = [{"path": t, "refs": r, "count": len(r), "size": os.path.getsize(t)} for t, _, r in targets]
        with self.cond:
            self.say("export", f"Exported {os.path.basename(path)}", by, refs, detail=few(refs, 20))
            self.touch()
        return ({"files": files, "left": left} | ({"unsourced": unsourced} if unsourced else {})
                | ({"titles": answer["titles"]} if answer.get("titles") else {})
                | ({"gaps": answer["gaps"]} if answer.get("gaps") else {}))

    def diff(self, build):
        """diff.json of a kept build, made at the first request."""
        gone = Bad("there is no comparison for that build", 404)
        with self.cond:
            entry = self.history.get(build)
            if not entry or entry["previous"] not in self.history:
                raise gone
        file = self.data / f"b{build}" / "diff.json"
        try:
            if not file.exists():
                old, new = self.load_parts(entry["previous"]), self.load_parts(build)
                self.query({"job": "diff", "data": str(self.data), "new": build, "old": entry["previous"],
                            **compare(old, new, self.mesh)}, 120)
            data = file.read_bytes()
            meshes = {p["mesh"] for p in json.loads(data)["parts"]}
        except (OSError, Bad):
            raise gone
        except (ValueError, KeyError, TypeError, RecursionError):
            try:
                file.unlink(missing_ok=True)  # damaged: the next request makes it again
            except OSError:
                pass
            raise gone
        with self.cond:
            entry["meshes"].update(meshes)
        if not all((self.data / "mesh" / name).exists() for name in meshes):
            file.unlink(missing_ok=True)  # tidy removed one while it was made; the next request makes it again
            raise gone
        return data
