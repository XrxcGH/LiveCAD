"""Watching the files and building: the latest save wins."""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import time
from collections import Counter

from checks import Bad, failure, need, new_view, part_of, required, same_name, wrong_pose
from history import built_text, compare
from look import look_file, read_look
from pool import Worker

BUILD_LIMIT = 300


def stat(path):
    try:
        s = os.stat(path)
        return s.st_mtime_ns, s.st_size
    except OSError:
        return None


def same_box(a, b):
    return all(abs(x - y) < 1e-4 for x, y in zip(sum(a["bbox"], []), sum(b["bbox"], [])))


def made(refs):
    """The numbers of the made parts among these, without those of sub-assemblies, which a block of a layout has."""
    return {found.group() for ref in refs if (found := re.match(r"[A-Z]{2,6}-\d{3}(?<!00)(?= )", ref.split("/")[-1]))}


class Builder:
    """The part of the app that builds."""

    owing = None  # a search for steps that is to go on, see films.resume

    def first_ready(self):
        with self.cond:
            worker = self.idle[0]
        worker.started.wait()
        with self.cond:
            if self.wanted == 0:
                if worker.pid or worker.killed:  # one that was let go did not fail
                    self.build["status"] = "idle"
                else:
                    self.build.update(status="error", error=failure(worker.why))
                self.touch()

    def request(self, path=None, by="server", fresh=False):
        """Ask for a build of `path` (default: the current model). Returns its generation."""
        with self.cond:
            if path:
                self.reload_look = True
                if not self.model or self.model["path"] != path:
                    self.watched = {}
                self.model = {"path": path, "name": os.path.basename(path)}
            need(self.model, "no model is open")
            self.watched[self.model["path"]] = stat(self.model["path"])
            self.resting = False
            self.wanted += 1
            self.by, self.fresh = by, fresh or self.fresh
            if self.current:
                self.current.kill()
            if self.tracer:  # the build goes first
                self.tracer.stop()
            self.build.update(status="building" if Worker.ever_ready else "setup", error=None, progress=None,
                              id=self.last_id + 1)
            self.touch()
            return self.wanted

    def wait(self, ready, seconds):
        """The state, once `ready()` holds or `seconds` have passed."""
        with self.cond:
            self.cond.wait_for(ready, seconds)
        return self.state()

    def saved(self, path):
        """The generation to wait for, or None when `path` is not watched."""
        def same(p):
            return os.path.normcase(os.path.normpath(p))

        with self.cond:
            match = next((p for p in self.watched if same(p) == same(path)), None)
            if match is None:
                return None
            now = stat(match)
            if now is not None and now != self.watched[match]:
                self.watched[match] = now
                self.request()
            return self.wanted

    def catch_up(self):
        """Ask for the build of a save that the watcher has yet to notice."""
        with self.cond:
            watched = list(self.watched)
        for path in watched:
            self.saved(path)

    def builder(self):
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.wanted > self.done and not self.closing)
                generation = self.wanted
            try:
                self.run_build(generation)
            except Exception as e:  # the builder thread must outlive anything
                self.finish(generation, failure(f"internal error: {type(e).__name__}: {e}"))
            self.rest(again=True)  # a build that failed or has no parts is not checked

    def finish(self, generation, error):
        with self.cond:
            if generation == self.wanted:
                self.build.update(status="error", error=error, progress=None)
                line = f" at line {error['line']}" if error["line"] else ""
                self.say("build", f"Build failed{line}", self.by, ok=False, build=self.build["id"],
                         detail=error["message"])
                self.done = generation
                self.touch()

    def run_build(self, generation):
        with self.cond:
            fresh, self.fresh = self.fresh, False
        self.after_slice(fresh)
        worker = self.take(fresh)
        worker.started.wait()
        with self.cond:  # one block: a save in between would find no build to stop
            if generation != self.wanted:  # it never got the job, so it is still good
                self.fresh = self.fresh or fresh
                return self.give(worker)
            usable = worker.pid and not worker.dead
            if usable:
                self.current = worker
                self.last_id += 1
                number_, path = self.last_id, self.model["path"]
                self.build.update(status="building", id=number_)
                self.touch()
        if not usable:
            self.drop(worker)
            return self.finish(generation, failure(worker.why))

        def progress(value):
            with self.cond:
                if generation == self.wanted:
                    self.build["progress"] = value
                    self.touch()

        out = self.data / f"b{number_}"
        out.mkdir()
        log = out / "log.txt"
        start, started_ns = time.monotonic(), time.time_ns()
        job = {"job": "build", "path": path, "data": str(self.data), "out": str(out), "log": str(log), "id": number_,
               "materials": self.catalog is None and os.path.exists(look_file(path))}
        try:
            reply = worker.ask(job, BUILD_LIMIT, progress)
        except queue.Empty:
            reply = {"error": failure(f"the build took longer than {BUILD_LIMIT} s and was stopped"), "retire": True}
        except Bad as e:  # it took too much memory
            reply = {"error": failure(str(e)), "retire": True}
        seconds = round(time.monotonic() - start, 2)
        if reply is None:
            try:
                code = worker.process.wait(5)
            except subprocess.TimeoutExpired:
                code = None
            reply = {"error": failure(f"the build process crashed{worker.crashed()} (exit code {code}); "
                                      "the CAD kernel may have failed on this geometry"), "retire": True}
        with self.cond:
            self.current = None
            stale = generation != self.wanted
        if stale:
            self.drop(worker)
            shutil.rmtree(out, ignore_errors=True)
            return
        held = reply.get("held")  # it keeps what it noted until `trace` has asked
        if not held:
            self.done_with(worker, reply)
        try:
            text = log.read_bytes()[-16000:].decode("utf-8", "replace").replace("\r\n", "\n")[-4000:]
        except OSError:
            text = ""
        try:
            log.unlink()  # nothing else reads it, and a script can print gigabytes
        except OSError:
            pass
        with self.cond:
            if generation != self.wanted:
                shutil.rmtree(out, ignore_errors=True)
                return held and self.trace(worker, number_)
            self.watch(path, reply.get("deps", []), bool(reply.get("error")), started_ns)
            self.build.update(seconds=seconds, log=text, progress=None)
            self.catalog = reply.get("materials") or self.catalog
            if reply.get("error"):
                shutil.rmtree(out, ignore_errors=True)
                self.finish(generation, reply["error"])
            elif reply.get("new"):  # nothing to show or to keep yet
                shutil.rmtree(out, ignore_errors=True)
                self.model["title"] = reply["new"]
                self.began = path
                self.build.update(status="new", error=None)
                self.done = generation
                self.touch()
            else:
                try:
                    self.accept(number_, path, reply["summary"], seconds)
                except BaseException:
                    if held:  # else its worker is never given back
                        self.trace(worker, number_)
                    raise
                self.done = generation
                self.touch()
            if held:
                self.trace(worker, number_)
        self.tidy()

    def watch(self, path, deps, failed, started_ns):
        keep = {path: self.watched.get(path)}
        if failed:
            keep.update(self.watched)
        for dep in deps:
            if dep == path:
                continue
            if dep in self.watched:
                keep[dep] = self.watched[dep]
            else:
                now = stat(dep)
                # saved while this build was reading it: an unknown signature makes the watcher rebuild
                keep[dep] = None if now and now[0] > started_ns else now
        self.watched = keep

    def accept(self, number_, path, summary, seconds):
        model = self.load_model(number_)
        parts, joints = {p["ref"]: p for p in model["parts"]}, {j["name"]: j for j in model["joints"]}
        old = self.parts
        if path != self.shown_path:
            old, self.view = {}, new_view()
        previous, change, before = None, None, {}
        prior = next((e for e in reversed(self.history.values())
                      if os.path.normcase(e["path"]) == os.path.normcase(path)), None)
        if prior:  # also the last one of an earlier session
            try:
                before = old or self.load_parts(prior["id"])
                change = {"volume": summary["volume"] - prior["summary"]["volume"],
                          **compare(before, parts, self.mesh)}
                previous = prior["id"]
            except (OSError, ValueError, KeyError, TypeError):
                pass  # its files are gone or damaged
        # the first build of an opened file says nothing of how it came to be, and the first one of a new project does
        at_once = len(made(parts) - made(before)) if change or self.began == path else 0
        self.began = None
        changed = {*change["changed"], *change["renamed"]} if change else set()
        keep = lambda ref: part_of(ref) in parts and not ("#" in ref and part_of(ref) in changed)
        view = self.view
        view["hidden"] = [r for r in view["hidden"] if part_of(r) in parts]
        view["ghost"] = [r for r in view["ghost"] if part_of(r) in parts]
        view["selection"] = [r for r in view["selection"] if keep(r)]
        view["highlight"] = {r: c for r, c in view["highlight"].items() if keep(r)}
        view["stress"] = None  # of the last build
        view["pose"] = {n: v for n, v in view["pose"].items() if n in joints and not wrong_pose(joints[n], v)}
        view["moves"] = {r: m for r, m in view["moves"].items()
                         if r in parts and (r not in old or same_box(old[r], parts[r]))}
        self.parts, self.joints, self.measure, self.before = parts, joints, None, before
        self.limits = model.get("limits", [])  # none in a build of an older version
        if self.reload_look or path != self.shown_path:
            try:
                self.part_looks, self.face_looks = read_look(look_file(path), self.catalog)
            except ValueError:  # damaged: show none, and set_look will not write over it
                self.part_looks, self.face_looks = {}, []
            self.reload_look = False
        self.shown_path = path
        self.follow()
        self.weigh()
        self.plan_steps(number_, path, change)
        if prior:  # a requirement that is gone, or that one of several copies lost in a boolean
            had, has = required(prior["summary"], prior["mass"]), required(summary, self.weighed)
            was, still = (Counter(same_name(one["name"]) for one in ones) for ones in (had, has))
            names = {same_name(one["name"]): one["name"] for one in had}
            told = {same_name(one["name"]) for one in has if not one["ref"]}  # the build itself says that it is on no part
            if gone := [names[key] + (f" (left on {still[key]} of {n} parts)" if still[key] else "")
                        for key, n in was.items() if still[key] < n and key not in told]:
                summary["dropped"] = gone
        self.build.update(status="ok", error=None, shown=number_, previous=previous, summary=summary, change=change,
                          at_once=at_once)
        name = os.path.basename(path)
        entry = {"id": number_, "time": time.time(), "path": path, "name": name, "seconds": seconds,
                 "summary": summary, "change": change, "mass": self.weighed, "previous": previous}
        temporary = self.data / f"b{number_}" / "entry.part"
        try:
            temporary.write_text(json.dumps(entry), "utf-8")
            os.replace(temporary, self.data / f"b{number_}" / "entry.json")
        except OSError as e:  # the build still counts for this session
            print(f"could not write the history entry: {e}", file=sys.stderr)
        self.history[number_] = {**entry, "meshes": {p["mesh"] for p in parts.values()}}
        text, detail = built_text(summary, change)
        self.say("build", text, self.by, (change["changed"] + change["added"]) if change else (), build=number_,
                 detail=detail)

    def watcher(self):
        pending = {}
        while True:
            time.sleep(0.15)
            if self.owing:
                self.resume()
            with self.cond:
                watched = dict(self.watched)
            for path, seen in watched.items():
                now = stat(path)
                if now is None or now == seen:
                    pending.pop(path, None)
                elif pending.get(path) != now:
                    pending[path] = now  # wait until it stops changing
                else:
                    pending.pop(path)
                    with self.cond:
                        if path in self.watched and self.watched[path] != now:
                            self.watched[path] = now
                            self.request()  # in the same block, so /api/saved cannot answer in between
