"""Questions about a build: measure, run, export, compare."""
import json
import os
import re
import secrets
import time
from pathlib import Path

from checks import EXPORTS, FLAT, Bad, need
from history import compare, few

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
                   "folder": os.path.dirname(path), "script": path.lower().endswith(".py")}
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

    def export(self, targets, own):
        """Write [(path, format, refs)]. Each file appears whole, under its final name, or not at all."""
        with self.cond:
            colors = {r: v.get("color") or self.catalog["color"][v["material"]] for r, v in self.look().items()
                      if ("color" in v or "material" in v) and "#" not in r}
        job = {"job": "export", **self.shown(), "log": str(self.data / f"export-{secrets.token_hex(8)}.txt"),
               "name": safe_name(Path(self.shown_path).stem),
               "colors": colors}
        temporary = [Path(path).parent / f".{secrets.token_hex(8)}.{kind}" for path, kind, _ in targets]
        job["files"] = [{"path": str(t), "format": kind, "refs": refs, "own": own}
                        for t, (_, kind, refs) in zip(temporary, targets)]
        try:
            self.query(job, 600)
            for source, (path, _, _) in zip(temporary, targets):
                os.replace(source, path)
        except OSError as e:
            raise Bad(f"could not write the file: {e}")
        finally:
            for file in [*temporary, Path(job["log"])]:
                file.unlink(missing_ok=True)

    def per_part(self, folder, refs, kind):
        """One (path, format, refs) for each different part, under a name of its own."""
        need(kind != "csv", "a cut list is one file: leave each out")
        if kind == "dxf":
            refs = [r for r in refs if self.parts[r].get("process") in FLAT]
            need(refs, "no part here has a process that starts from a flat sheet: " + ", ".join(FLAT))
        different = {}
        for ref in refs:
            different.setdefault(self.parts[ref]["mesh"], []).append(ref)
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

    def export_to(self, path, refs, each, overwrite, kind, by):
        with self.cond:  # one build's parts throughout
            refs = self.chosen(refs)
            if each:
                need(kind in EXPORTS, "format must be one of " + ", ".join(EXPORTS))
                targets = self.per_part(path, refs, kind)
            else:
                kind = os.path.splitext(path)[1][1:].lower()
                need(kind in EXPORTS, "path must end in ." + ", .".join(EXPORTS))
                need(os.path.isdir(os.path.dirname(path)), "the folder does not exist")
                need(kind != "dxf" or len({self.parts[r]["mesh"] for r in refs}) == 1,
                     "a DXF file takes one part: name it with refs, or use each")
                targets = [(path, kind, refs)]
        existing = [t for t, _, _ in targets if os.path.lexists(t)]
        need(overwrite or not existing, f"the file exists, say overwrite: {', '.join(existing[:5])}")
        try:
            if each:
                os.makedirs(path, exist_ok=True)
        except OSError as e:
            raise Bad(f"could not make the folder: {e}")
        self.export(targets, each)
        files = [{"path": t, "refs": r, "count": len(r), "size": os.path.getsize(t)} for t, _, r in targets]
        with self.cond:
            self.say("export", f"Exported {os.path.basename(path)}", by, refs, detail=few(refs, 20))
            self.touch()
        return {"files": files}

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
