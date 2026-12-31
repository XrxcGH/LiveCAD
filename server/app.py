"""The state the page and the plugin share."""
import json
import shutil
import threading
import time
from collections import deque

from builder import Builder
from checks import CLIENT, RECORDED, VIEW_CHECKS, need, new_view, part_of
from films import Films
from history import History, read_entry, read_lines
from look import Looks
from pool import Pool
from queries import Queries



class App(Pool, Builder, Looks, History, Films, Queries):
    def __init__(self, data):
        self.data = data
        (data / "mesh").mkdir(exist_ok=True)
        self.cond = threading.Condition()  # guards everything below
        self.rev = 0
        self.pages = []  # newest last
        self.shots = {}  # id -> [Event, png]
        self.model = None
        self.build = {"status": "setup", "id": 0, "seconds": None, "progress": None, "log": "", "error": None,
                      "shown": None, "previous": None, "summary": None, "change": None}
        self.view = new_view()
        self.measure = None
        self.notes = []
        self.noted = 0
        self.encoded = (-1, b"")  # the state as JSON, for the rev it was made at
        said = [a for a in read_lines(data / "activity.jsonl", "id")]
        self.activity = deque(said, maxlen=200)
        self.said = max((int(a["id"]) for a in said), default=0)
        folders = [f for f in data.glob("b*") if f.name[1:].isdigit()]
        entries = filter(None, map(read_entry, folders))
        self.history = {e["id"]: e for e in sorted(entries, key=lambda e: e["id"])}  # oldest first
        self.viewed = None  # when the view last changed, until that is recorded
        self.film = None  # {id, path, done, error}
        self.filming = None  # what the server alone knows of the film being made
        self.looked = None  # the last look change, so that trying a look and undoing it leaves no line
        self.parts = {}  # ref -> model.json entry of the shown build
        self.headers = {}  # mesh hash -> its JSON
        self.shown_path = None
        self.part_looks = {}  # part ref -> look, including parts this build no longer has
        self.face_looks = []  # records, see follow_faces
        self.reload_look = False
        self.catalog = None  # the materials, once a worker has listed them
        self.weighed = None
        self.wanted = 0  # bumped by open, rebuild and saves; the builder catches `done` up to it
        self.done = 0
        self.last_id = max((int(f.name[1:]) for f in folders), default=0)
        self.build["id"] = self.last_id
        # A build cut off by the end of its session, or a download's folder: nothing would ever remove them.
        for left in [*(f for f in folders if int(f.name[1:]) not in self.history), *data.glob("tmp*")]:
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
        for target in (self.builder, self.watcher, self.recorder, self.first_ready):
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
                     "view": self.view, "look": self.look(), "mass": self.weighed, "measure": self.measure,
                     "notes": self.notes, "activity": list(self.activity), "film": self.film}).encode()
            return self.encoded[1]

    def set_view(self, changes, by):
        need(type(by) is str and CLIENT.fullmatch(by), "by must be a short id")
        for key, value in changes.items():
            need(key in VIEW_CHECKS, f"unknown view key: {key}")
            need(VIEW_CHECKS[key](value), f"bad value for {key}")
        with self.cond:
            if by == "claude":  # the page compares refs exactly: one that matches nothing would pass as a change
                for key in ("hidden", "ghost"):
                    if changes.get(key):
                        changes = {**changes, key: self.chosen(changes[key])}
                for ref in [*changes.get("selection", ()), *changes.get("highlight", ()), *changes.get("moves", ())]:
                    need(part_of(ref) in self.parts, f"no such part: {ref}")
            if changes:
                self.view.update(changes, by=by)
                if set(changes) & set(RECORDED):
                    self.viewed = time.time()
                self.touch()

    def shutdown(self):
        self.record_view()
        with self.cond:
            self.closing = True
            workers = list(self.workers)
        for worker in workers:
            worker.kill(now=True)
