"""Films and pictures: the page draws them, the server receives the file."""
import os
import queue
import secrets
import sys
import threading
import time
from pathlib import Path

from builder import BUILD_LIMIT
from cad_memory import left
from cad_states import read_steps
from checks import Bad, need
from pool import LOW

FILM_LIMIT = 4 * 1024 ** 3
STEP_SECONDS = 60  # of finding steps, after the script has run
TRACE_SECONDS = 5  # of finding the steps of new and changed parts, right after a build


class Films:
    """The part of the app that makes one film at a time, and pictures."""

    def picture(self, width, height, scene=None, wait=10):
        """The PNG that the newest page draws: its window, or with `scene` a picture made for keeping."""
        key, shot = secrets.token_hex(8), [threading.Event(), None]
        with self.cond:
            if not self.pages:
                raise Bad("no page is open", 409)
            self.shots[key] = shot
            self.pages[-1].append(("shot", {"id": key, "width": width, "height": height, "scene": scene}))
            self.cond.notify_all()
        answered = shot[0].wait(wait)
        self.shots.pop(key, None)
        if not answered:
            raise Bad("the page did not answer", 504)
        return shot[1]

    def make_steps(self):
        """Start the job that finds how the parts of the shown build were made. Its state is in `steps`."""
        with self.cond:
            shown = self.shown()
            need(self.shown_path.lower().endswith(".py"), "only a script has steps")
            if self.steps and self.steps["running"]:
                raise Bad("the steps are already being made", 409)
            job = {"job": "steps", "path": self.shown_path, "data": shown["data"],
                   "parts": {ref: p["mesh"] for ref, p in self.parts.items()}, "seconds": STEP_SECONDS}
            run = self.steps = {"build": shown["build"], "running": True, "made": 0, "left": 0, "error": None}
            self.touch()
        threading.Thread(target=self.made_steps, args=(run, job), daemon=True).start()

    def made_steps(self, run, job):
        answer = {"error": "the steps stopped"}
        try:
            reply = self.query(job, BUILD_LIMIT + job["seconds"])
            answer = {"made": reply["made"], "left": reply["left"]}
        except Exception as e:
            answer = {"error": str(e) or type(e).__name__}
        finally:  # its state must not stay `running`
            with self.cond:
                run.update(answer, running=False)
                self.touch()

    def plan_steps(self, number_, path, change):
        """What the window is to show being made in build `number_`: {ref: mesh} of its new and changed parts, and of
        those that the build before it owes. Call with the lock held."""
        new = set(self.parts if change is None else change["added"] + change["changed"])
        self.sought |= new
        made = {r: p["mesh"] for r, p in self.parts.items()
                if r in self.sought and p.get("process") not in ("bought", "wire") and "wire" not in p}
        if not path.lower().endswith(".py"):
            made = {}
        self.searched |= {m for m in made.values() if m not in self.searched and (self.data / "mesh" / f"{m}.steps").exists()}
        # Also a part that did not change: one that was kept and read again has another mesh, which needs steps too.
        wanted = {r: m for r, m in made.items() if r in new or m not in self.searched}
        ready = sorted({m for m in wanted.values() if m in self.searched})
        self.tracing = {"build": number_, "parts": wanted, "ready": ready, "running": False}

    def trace(self, worker, number_):
        """Have the worker that holds what build `number_` noted find how its new parts were made, then give it back.
        It is asked also when there is nothing to find, so that it forgets. Call with the lock held."""
        run, parts = self.tracing, {}
        if run and run["build"] == number_:
            parts = {r: m for r, m in run["parts"].items() if m not in run["ready"]}
            if parts and left() < LOW:  # nothing is found while the computer is low on memory: later
                run.update(running=True, ended="low on memory")
                print(f"the steps of build {number_} wait: low on memory", file=sys.stderr)
                self.owing = worker, number_
                return self.give(worker)
            run["running"] = bool(parts)
        self.tracer, worker.halt = worker, False
        job = {"job": "traced", "data": str(self.data), "parts": parts, "seconds": TRACE_SECONDS}
        threading.Thread(target=self.traced, args=(worker, run, job), daemon=True).start()

    def traced(self, worker, run, job):
        def told(value):
            with self.cond:
                self.searched.add(value["mesh"])
                run["ready"] = [*run["ready"], value["mesh"]]
                self.touch()

        reply, before = None, len(run["ready"]) if job["parts"] else 0
        try:
            reply = worker.ask(job, BUILD_LIMIT, told if job["parts"] else None)
        except (queue.Empty, Bad) as e:  # too slow or too much memory: the parts show without their steps
            print(f"could not find the steps: {e}", file=sys.stderr)
        finally:
            if reply is None:  # it ended the worker: a later build must not try the same part again
                under_way = next((m for m in job["parts"].values() if m not in run["ready"]), None)
                if under_way:
                    told({"mesh": under_way})
            self.done_with(worker, reply)  # first, so that a job that waits for it finds it
            with self.cond:
                if self.tracer is worker:
                    self.tracer = None
                if job["parts"]:
                    self.ended(worker, reply, run, job, before)
                self.cond.notify_all()
            self.rest(again=True)

    def ended(self, worker, reply, run, job, before):
        """Say why a search ended, and note what is left of it: the worker keeps the shapes for that. Call with the
        lock held."""
        rest = [m for m in job["parts"].values() if m not in run["ready"]]
        why = ("done" if not rest else "the worker ended" if reply is None else
               "stopped for another job" if worker.halt else "out of time")
        held = bool(rest and reply and reply.get("held"))
        dry = 0
        if held and why == "out of time" and len(run["ready"]) == before:
            dry = self.dry + 1
            if dry > 1:  # this one alone takes all the time, twice: done with, without steps, so that the others go on
                self.searched.add(rest[0])
                run["ready"] = [*run["ready"], rest[0]]
                dry = 0
        self.dry = dry
        if held and run is self.tracing:
            self.owing = worker, run["build"]
        run.update(running=held and run is self.tracing, ended=why)
        if rest:
            print(f"the search for the steps of build {run['build']} ended, {why}: {len(rest)} to go", file=sys.stderr)
        self.touch()

    def resume(self):
        """Go back to a worker that still holds what its search did not get to, once nothing else needs it."""
        with self.cond:
            if not self.owing:
                return
            worker, number_ = self.owing
            gone = worker.dead or worker not in self.workers
            if not gone and (self.tracer or worker not in self.idle or self.wanted > self.done or self.unchecked()
                             or self.checks and self.checks["running"] or left() < LOW):
                return
            self.owing = None
            if not gone:
                self.idle.remove(worker)
                self.trace(worker, number_)  # of a build that is no longer shown: it only forgets
            elif self.tracing and self.tracing["build"] == number_:
                self.tracing["running"] = False
            self.touch()

    def steps_of_build(self, build):
        """{mesh: steps} for the parts of a build that have them."""
        try:
            tubes = {}
            for part in self.load_parts(build).values():
                tubes.setdefault(part["mesh"], part.get("process") == "tube")
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            raise Bad("that build is gone", 404)
        folder = self.data / "mesh"
        return {mesh: found for mesh, tube in tubes.items() if (found := read_steps(folder, mesh, tube))}

    def start_film(self, path, options, overwrite, by):
        with self.cond:
            if self.filming:
                raise Bad("a film is already being made", 409)
            if not self.pages:
                raise Bad("no page is open", 409)
            film = secrets.token_hex(8)
            self.film = {"id": film, "path": path, "done": 0, "error": None}
            self.filming = {"page": self.pages[-1], "heard": time.monotonic(), "overwrite": overwrite, "by": by}
            self.pages[-1].append(("film", {"id": film, "path": path, **options}))
            self.touch()
        threading.Thread(target=self.stalled, args=(film,), daemon=True).start()
        return film

    def making(self, film):
        return bool(self.filming) and self.film["id"] == film

    def end_film(self, film, error=None):
        with self.cond:
            if self.making(film):
                by, self.filming = self.filming["by"], None
                self.film.update(error=error, done=self.film["done"] if error else 1)
                name = os.path.basename(self.film["path"])
                self.say("export", "Film failed" if error else f"Saved {name}", by, ok=not error,
                         detail=error or self.film["path"])
                self.touch()

    def stalled(self, film):
        with self.cond:
            while self.making(film):
                if time.monotonic() - self.filming["heard"] > 60:
                    self.end_film(film, "the page made no progress for 60 s")
                self.cond.wait(1)

    def film_progress(self, film, done):
        with self.cond:
            need(self.making(film), "no such film")
            self.filming["heard"] = time.monotonic()
            self.film["done"] = done
            self.touch()

    def receive_film(self, film, source, length):
        """Stream the upload beside the target, then give it its name."""
        with self.cond:
            need(self.making(film), "no such film")
            path, overwrite = Path(self.film["path"]), self.filming["overwrite"]
        temporary = path.parent / f".{secrets.token_hex(8)}.part"
        try:
            with open(temporary, "xb") as f:
                head = source.read(min(length, 12))
                if head[4:8] != b"ftyp":
                    raise Bad("not an MP4 file")
                f.write(head)
                left = length - len(head)
                while left > 0 and (chunk := source.read(min(left, 1 << 20))):
                    f.write(chunk)
                    left -= len(chunk)
                    with self.cond:
                        need(self.making(film), "the film was stopped")
                        self.filming["heard"] = time.monotonic()
                need(left == 0, "the upload was cut off")
            need(overwrite or not os.path.lexists(path), "the file exists, say overwrite")
            with self.cond:
                need(self.making(film), "the film was stopped")
                os.replace(temporary, path)
                self.end_film(film)
        except (Bad, OSError) as e:
            self.end_film(film, str(e))
            raise Bad(str(e))
        finally:
            temporary.unlink(missing_ok=True)
