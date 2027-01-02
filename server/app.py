"""The state the page and the plugin share."""
import json
import re
import shutil
import threading
import time
from collections import deque

from binder import Binder, end_tree
from builder import Builder
from checker import Checker
from checks import CLIENT, RECORDED, VIEW_CHECKS, need, new_view, wrong_pose
from films import Films
from history import History, mesh_names, read_entry, read_lines
from look import Looks
from pool import Pool
from queries import Queries
from release import Release
from simulations import Simulations


class App(Release, Pool, Builder, Checker, Looks, History, Films, Queries, Simulations, Binder):
    def __init__(self, data):
        self.data = data
        (data / "mesh").mkdir(exist_ok=True)
        self.cond = threading.Condition()  # guards everything below
        self.rev = 0
        self.pages = []  # newest last
        self.shots = {}  # id -> [Event, png]
        self.model = None
        self.build = {"status": "setup", "id": 0, "seconds": None, "progress": None, "log": "", "error": None,
                      "shown": None, "previous": None, "summary": None, "change": None, "at_once": 0}
        self.began = None  # the path of a project whose script had no parts yet
        self.view = new_view()
        self.measure = None
        self.notes = []
        self.noted = 0
        self.encoded = (-1, b"")  # the state as JSON, for the rev it was made at
        said = [a for a in read_lines(data / "activity.jsonl", "id")]
        self.activity = deque(said, maxlen=200)
        self.said = max((int(a["id"]) for a in said), default=0)
        folders = [f for f in data.glob("b*") if f.name[1:].isdigit()]
        read = {f: read_entry(f) for f in folders}
        entries = filter(None, read.values())
        self.history = {e["id"]: e for e in sorted(entries, key=lambda e: e["id"])}  # oldest first
        self.viewed = None  # when the view last changed, until that is recorded
        self.film = None  # {id, path, done, error}
        self.released = None  # the last release, see release.py
        self.simulation = None  # the last one, see simulations.py
        self.solver = None  # its warm process
        self.filming = None  # what the server alone knows of the film being made
        self.steps = None  # {build, running, made, left, error} of the last job that found steps
        self.tracing = None  # {build, parts, ready, running}: what the window is to show being made, see plan_steps
        self.sought, self.searched = set(), set()  # refs whose steps have been wanted, and meshes that are done with
        self.owing, self.dry = None, 0  # (worker, build) of a search to go on with; rounds in a row that told nothing
        self.tracer = None  # the worker that finds their steps
        self.looked = None  # the last look change, so that trying a look and undoing it leaves no line
        self.parts = {}  # ref -> model.json entry of the shown build
        self.joints = {}  # name -> joint of the shown build
        self.headers = {}  # mesh hash -> its JSON
        self.shown_path = None
        self.before = {}  # like parts, of the build before the shown one
        self.part_looks = {}  # part ref -> look, including parts this build no longer has
        self.face_looks = []  # records, see follow_faces
        self.reload_look = False
        self.catalog = None  # the materials, once a worker has listed them
        self.weighed = None
        self.limits = []  # the mass limits of the shown build
        self.checks = None  # of the shown build
        self.slicing = False  # a check holds a worker just now
        self.resting = False  # the work went on in another model, so no worker is kept waiting
        self.reports = set()  # the processes that lay out a report
        self.wanted = 0  # bumped by open, rebuild and saves; the builder catches `done` up to it
        self.done = 0
        self.last_id = max((int(f.name[1:]) for f in folders), default=0)
        self.build["id"] = self.last_id
        # A damaged or held file may be the person's work: such a build is not listed, but it and its meshes stay.
        self.unread = [f for f, entry in read.items() if not entry and (f / "entry.json").exists()]
        self.spared = set()  # their meshes, or None when one of them cannot say which
        for folder in self.unread:
            try:
                self.spared |= mesh_names(folder / "model.json")
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                self.spared = None
                break
        # A build cut off by the end of its session, or a download's folder: nothing would ever remove them.
        for left in [*(f for f, entry in read.items() if not entry and f not in self.unread), *data.glob("tmp*")]:
            shutil.rmtree(left, ignore_errors=True)
        self.by = "server"  # who asked for the wanted build
        self.fresh = False  # the wanted build must not reuse a process
        self.watched = {}  # path -> last seen (mtime_ns, size)
        self.current = None  # the worker running a build
        self.closing = False
        self.workers = set()  # every live one
        self.idle = []  # warm or warming, the last used at the end
        # Questions at the same time wait for the warm workers instead of each starting 600 MB of CAD kernel.
        self.asking = threading.Semaphore(2)
        self.tidy(age=0)
        with self.cond:
            self.idle.append(self.spawn())
        for target in (self.builder, self.watcher, self.recorder, self.first_ready, self.checker):
            threading.Thread(target=target, daemon=True).start()

    def touch(self):
        """Call with the lock held after any change."""
        self.rev += 1
        self.cond.notify_all()

    def state(self):
        """The state as JSON bytes, encoded once per rev however many ask."""
        with self.cond:
            if self.encoded[0] != self.rev:
                model = self.model and {**self.model, "files": list(self.watched) or [self.model["path"]]}
                self.encoded = self.rev, json.dumps(
                    {"rev": self.rev, "pages": len(self.pages), "model": model, "build": self.build,
                     "view": self.view, "look": self.look(), "mass": self.weighed, "checks": self.checks,
                     "measure": self.measure,
                     "notes": self.notes, "activity": list(self.activity), "film": self.film,
                     "release": self.released and {k: self.released[k] for k in (
                         "running", "release", "done", "total", "error", "path")},
                     "simulation": self.simulation, "steps": self.steps,
                     "tracing": self.tracing}).encode()
            return self.encoded[1]

    def need_pose(self, pose):
        """Refuse a pose that the joints of the shown model cannot take. Call with the lock held."""
        for name, value in pose.items():
            need(name in self.joints, f"no such joint: {name}. The joints: {', '.join(self.joints) or 'none'}")
            problem = wrong_pose(self.joints[name], value)
            need(not problem, problem)

    def set_view(self, changes, by):
        need(type(by) is str and CLIENT.fullmatch(by), "by must be a short id")
        for key, value in changes.items():
            need(key in VIEW_CHECKS, f"unknown view key: {key}")
            need(VIEW_CHECKS[key](value), f"bad value for {key}")
        with self.cond:
            if "pose" in changes:
                if by == "claude":
                    self.need_pose(changes["pose"])
                else:  # a page may be a build behind: what no longer fits is left out, and one old value refuses nothing else
                    changes = {**changes, "pose": {n: v for n, v in changes["pose"].items()
                                                   if n in self.joints and not wrong_pose(self.joints[n], v)}}
            if by == "claude":  # the page compares refs exactly: one that matches nothing would pass as a change
                for key in ("hidden", "ghost"):
                    if changes.get(key):
                        changes = {**changes, key: self.chosen(changes[key])}
                for ref in [*changes.get("selection", ()), *changes.get("highlight", ())]:
                    self.need_ref(ref)
                for ref in changes.get("moves", ()):
                    need(ref in self.parts, f"no such part: {ref}")
                if changes.get("stress"):
                    solved = self.checks["strength"] if self.checks else []
                    need(any(changes["stress"] in s["refs"] and s["stress"] is not None for s in solved),
                         f"no stress result for {changes['stress']}")
                fit = (changes.get("goto") or {}).get("fit")
                if fit:
                    parts = []
                    for ref in fit:
                        if "#" in ref:
                            self.need_ref(ref)
                            parts.append(ref)
                        else:
                            parts += self.chosen([ref])
                    changes = {**changes, "goto": {**changes["goto"], "fit": parts}}
            if changes:
                self.view.update(changes, by=by)
                if set(changes) & set(RECORDED):
                    self.viewed = time.time()
                self.touch()

    def need_ref(self, ref):
        """Refuse what is no part, and no face or edge of one."""
        part, mark, item = ref.partition("#")
        need(part in self.parts, f"no such part: {ref}")
        if mark:
            found = re.fullmatch(r"(face|edge)([1-9][0-9]{0,8})", item)
            need(found and int(found[2]) <= len(self.part_mesh(part)[found[1] + "s"]), f"no such face or edge: {ref}")

    def shutdown(self):
        self.record_view()
        with self.cond:
            self.closing = True
            workers, reports = list(self.workers), list(self.reports)
        for worker in workers:
            worker.kill(now=True)
        for process in reports:
            end_tree(process)
