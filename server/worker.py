# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["build123d==0.13.*", "bd_warehouse==0.4.*", "manifold3d==4.*"]
# ///
"""A warm CAD process: builds, measures, runs questions and exports, one job at a time. See docs/protocol.md."""
import builtins
import contextlib
import gc
import importlib
import io
import json
import os
import queue
import sys
import threading
import time

# The protocol gets private copies of stdin and stdout before anything else can touch them,
# at file-descriptor level so that C and C++ writes are covered too.
PROTO = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
JOBS = os.fdopen(os.dup(0), "r", encoding="utf-8")
os.dup2(2, 1)
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)

import cad_lazy  # noqa: F401  (first: it makes the next import twice as fast)
import build123d as b
import build123d.importers
from bd_warehouse import fastener  # noqa: F401  (imported here so scripts do not wait for it)
from OCP.STEPConstruct import STEPConstruct_ExternRefs

from cad_check import check
from cad_materials import catalog
from cad_memory import memory
from cad_mesh import HEADERS, Placer, hex_color, write
from cad_query import Build, diff, export, measure, nested, run
import cad_steps
from cad_require import judged, lost
from cad_script import SHOWN, Empty, captured, collect, described, imported, new_project, parts_of, run_script


class Reader(build123d.importers.STEPCAFControl_Reader):
    """A STEP file may name other files, on this machine or a network share. OpenCascade would open them."""

    def Transfer(self, doc):
        refs = STEPConstruct_ExternRefs(self.Reader().WS())
        refs.LoadExternRefs()
        if refs.NbExternRefs():
            raise ValueError("this STEP file refers to other files, which are not opened")
        return super().Transfer(doc)


build123d.importers.STEPCAFControl_Reader = Reader


# ---------- build ----------

HELD = []  # the parts of the last build, while what was noted of them is kept for `traced`
OWED = []  # not empty while a search of them is still to come or to go on: other jobs leave HELD then
STOP = threading.Event()  # the server wants this worker back


def forget():
    HELD.clear()
    OWED.clear()
    cad_steps.forget()


def build(job):
    path, out, data = job["path"], job["out"], job["data"]
    before = set(sys.modules)
    deps, reply = [], {}
    stem, suffix = os.path.splitext(os.path.basename(path))
    script = suffix.lower() == ".py"
    asked = sys._live_cad_required = {}  # the names that library/require.py is called with
    # Only notes what was made from what: the steps are found after the answer.
    with captured(job["log"]), cad_steps.watched(keep=True) if script else contextlib.nullcontext():
        try:
            if script:
                sys.pycache_prefix = os.path.join(out, "pycache")  # never load stale bytecode
                namespace = run_script(path)
                reply["new"] = new_project(namespace)
                roots = [] if reply["new"] else collect(namespace)
            else:
                read = b.import_brep if suffix.lower() == ".brep" else b.import_step
                roots = [(read(path), stem, None)]
            if not reply.get("new"):
                parts, joints, limits, required = parts_of(roots)
                reply["summary"] = save(parts, joints, limits, required, data, out, job["id"])
                if gone := lost(asked, [*required, *limits]):
                    reply["summary"]["requirements"] = [*reply["summary"].get("requirements", ()), *gone]
                if script:
                    HELD[:] = parts
                    OWED.append(True)  # also when the search has to wait from the start, as on low memory
            if job["materials"]:
                reply["materials"] = catalog()
        except BaseException as e:
            reply["error"], deps = described(e, os.path.dirname(path))
    reply["deps"] = sorted({*deps, *imported(before)})
    if not HELD:  # nothing will ask how these were made
        cad_steps.forget()
    return reply


def save(parts, joints, limits, required, data, out, build_id):
    """Write model.json and the meshes it needs; return the summary."""
    placer, entries, warnings, headers = Placer(data), [], [], []
    told = 0.0
    for done, (ref, label, color, (material, density), shape, extra) in enumerate(parts):
        if time.monotonic() - told > 0.1:
            send({"progress": {"done": done, "total": len(parts), "label": label}})
            told = time.monotonic()
        place = placer.entry(shape)
        if place is None:
            continue
        headers.append(HEADERS[place["mesh"]])
        if not headers[-1]["valid"]:
            warnings.append(f"{ref} is not a valid solid")
        entries.append({"ref": ref, "label": label, **place,
                        "color": color if color is None or type(color) is str else hex_color(color),
                        "material": material, "density": density, **extra})
    if not entries:
        raise Empty()
    write(os.path.join(out, "model.json"),
          json.dumps({"id": build_id, "parts": entries, "joints": joints, "limits": limits}, allow_nan=False).encode())
    boxes = [e["bbox"] for e in entries]
    return {"parts": len(entries), "volume": sum(h["volume"] for h in headers),
            "area": sum(h["area"] for h in headers),
            "bbox": [[min(x[0][k] for x in boxes) for k in range(3)],
                     [max(x[1][k] for x in boxes) for k in range(3)]],
            "warnings": warnings,
            **({"requirements": judged(Build(data, build_id), required, limits)} if required else {})}


def stepped(job):
    """Run the script again, every kept function too, and keep how the wanted parts were made. It writes no build."""
    sys.__dict__["_live_cad_again"] = True  # see library/keep.py
    try:
        with captured(os.devnull), cad_steps.watched():
            sys.pycache_prefix = os.path.join(job["data"], "pycache")  # never load stale bytecode
            parts = parts_of(collect(run_script(job["path"])))[0]
            return cad_steps.make(job["data"], parts, job["parts"], job["seconds"])
    except BaseException as e:  # sys.exit in the script must not end the worker
        return {"error": f"{type(e).__name__}: {e}"}
    finally:
        del sys.__dict__["_live_cad_again"]


def traced(job):
    """How the wanted parts of the last build were made, told part by part. Then the shapes are forgotten, unless the
    time or a stop left some of them out."""
    OWED.clear()
    try:
        reply = cad_steps.make(job["data"], HELD, job["parts"], job["seconds"],
                               lambda mesh: send({"progress": {"mesh": mesh}}), STOP.is_set)
        if job["parts"] and (reply["left"] or STOP.is_set()):
            OWED.append(True)
        return reply
    finally:
        if not OWED:
            forget()
        gc.collect()


# ---------- the process ----------

class Clean:
    """What a script commonly changes, to be put back after each job."""

    def __init__(self):
        self.modules, self.path, self.argv = set(sys.modules), list(sys.path), list(sys.argv)
        self.cwd, self.builtins = os.getcwd(), dict(vars(builtins))
        self.main, self.threads = sys.modules["__main__"], threading.active_count()
        self.streams = sys.stdin, sys.stdout, sys.stderr

    def broken(self, holding=False):
        """With `holding`, shapes are kept on purpose, and the memory is measured after `traced`."""
        return (threading.active_count() > self.threads or not holding and memory() > 1_500_000_000
                or any(s is not None and s.closed for s in self.streams))

    def restore(self):
        installed = tuple(os.path.normcase(p) + os.sep for p in {sys.prefix, sys.base_prefix})
        found = {}  # before any is removed: a folder without __init__.py looks for the one around it each time
        for name in set(sys.modules) - self.modules:
            module = sys.modules.get(name)
            found[name] = [getattr(module, "__file__", None)] if getattr(module, "__file__", None) else []
            try:
                found[name] += list(getattr(module, "__path__", []))
            except KeyError:  # a folder without __init__.py whose package failed halfway and is gone: only a person's own one does
                found[name].append("")
        for name, files in found.items():
            if any(not os.path.normcase(os.path.abspath(f)).startswith(installed) for f in files):
                del sys.modules[name]
        for name in ("ocp_vscode",):
            sys.modules.pop(name, None)
        os.chdir(self.cwd)
        sys.path[:], sys.argv = self.path, list(self.argv)
        for name in set(vars(builtins)) - set(self.builtins):
            delattr(builtins, name)
        vars(builtins).update(self.builtins)
        sys.modules["__main__"] = self.main
        sys.stdin, sys.stdout, sys.stderr = self.streams
        sys.pycache_prefix = None
        sys.path_importer_cache.clear()
        importlib.invalidate_caches()
        SHOWN.clear()
        gc.collect()


def send(message):
    PROTO.write(json.dumps(message) + "\n")
    PROTO.flush()


# What many scripts load at their first use, slowest first: with it loaded, a first build waits some seconds less.
SOON = ["scipy.spatial", "bd_warehouse.gear", "bd_warehouse.bearing", "bd_warehouse.pipe", "bd_warehouse.sprocket"]


def next_job(jobs):
    """The next job. While there is none, load what many scripts need."""
    while SOON:
        try:
            return jobs.get(timeout=0.5)
        except queue.Empty:
            importlib.import_module(SOON.pop(0))
    return jobs.get()


def weighed(job):
    from cad_bodies import bodies  # few models are simulated
    bodies(Build(job["data"], job["build"]), job["out"], job["densities"])
    return {}


def main():
    jobs = queue.Queue()

    def listen():
        for line in JOBS:
            job = json.loads(line)
            if job["job"] == "stop":  # not a job: it ends the one under way
                STOP.set()
            else:
                STOP.clear()
                jobs.put(job)
        os._exit(0)  # the server is gone, even if a job is still running

    threading.Thread(target=listen, daemon=True).start()
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(line_buffering=True, errors="replace")
    sys.dont_write_bytecode = True  # leave no __pycache__ in the user's folder
    clean = Clean()
    handlers = {"build": build, "measure": measure, "run": run, "export": export, "nest": nested, "diff": diff,
                "check": check, "bodies": weighed, "steps": stepped, "traced": traced,
                "materials": lambda job: {"materials": catalog()}}
    builds = 0
    send({"ready": os.getpid()})
    while True:
        job = next_job(jobs)
        if job["job"] in ("build", "steps") or job["job"] != "traced" and not OWED:
            forget()
        try:
            reply = handlers[job["job"]](job)
        except Exception as e:
            reply = {"error": str(e) or type(e).__name__}
        builds += job["job"] in ("build", "steps")
        retire = builds >= 100 or clean.broken(bool(HELD) and job["job"] in ("build", "traced"))
        send({**reply, "retire": retire, "held": bool(HELD) and not retire})
        if retire:
            os._exit(0)
        clean.restore()


if __name__ == "__main__":
    main()
