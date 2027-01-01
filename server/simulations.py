"""The machine run by real physics; see Simulation in docs/protocol.md."""
import json
import os
import queue
import secrets
import threading
from contextlib import suppress
from pathlib import Path

from checks import Bad, need, studied_runs
from look import write_whole
from pool import Worker

KEPT = 20  # runs on disk, and runs whose loads stand beside a model
PRINTED = 4000  # characters of what the code printed


def loads_file(model_path):
    return os.path.splitext(model_path)[0] + ".loads.json"


def read_loads(path):
    """{name: run}, the one written last at the end. Raises ValueError for a damaged file."""
    try:
        with open(path, "rb") as f:
            runs = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise ValueError(f"{os.path.basename(path)} cannot be read: {e}")
    if type(runs) is not dict:
        raise ValueError(f"{os.path.basename(path)} is not an object")
    return runs


class Simulations:
    """The part of the app that simulates."""

    def simulate(self, code, seconds, name=None):
        """Start a simulation of the shown build, in place of one that still runs. Its state is in `simulation`.
        With a name, what goes through the joints is kept beside the script, for strength.from_run."""
        with self.cond:
            shown = self.shown()
            script = self.shown_path.lower().endswith(".py")
            need(script or name is None, "only a script can use the loads of a run: leave the name out")
            folder = os.path.dirname(self.shown_path) if script else None
            densities = {ref: self.density(ref, part) for ref, part in self.parts.items()}
            keep = name and {"name": name, "path": self.shown_path, "weights": self.moved_mass(), "joints": {
                n: {key: joint[key] for key in ("kind", "point", "direction", "on", "limits", "follows")}
                for n, joint in self.joints.items()}}
            old = None
            if self.simulation and self.simulation["running"]:
                old, self.solver = self.solver, None
            run = self.simulation = {"id": secrets.token_hex(8), "build": shown["build"], "seconds": seconds,
                                     "running": True, "done": 0, "error": None, "summary": None, "output": "", "name": None}
            self.touch()
        if old:
            self.drop(old)
        threading.Thread(target=self.simulated, args=(run, shown, folder, densities, code, keep), daemon=True).start()
        return run

    def simulated(self, run, shown, folder, densities, code, keep):
        reply = {"error": "the simulation stopped"}
        try:
            reply = self.solved(run, shown, folder, densities, code, bool(keep))
            if keep and not reply.get("error"):
                self.keep_loads(run, reply, **keep)
        except queue.Empty:
            reply = {"error": "the simulation took too long"}
        except Exception as e:
            reply = {"error": str(e) or type(e).__name__}
        finally:  # its state must not stay `running`
            with self.cond:
                error = reply.get("error")
                run.update(running=False, done=1, error=error, summary=reply.get("summary"),
                           output=reply.get("output", "")[-PRINTED:])
                if self.simulation is run:
                    self.say("simulate", "Simulation failed" if error else f"Simulated {run['seconds']:g} s", "claude",
                             ok=not error, build=run["build"], detail=error or "")
                    self.touch()

    def keep_loads(self, run, reply, name, path, weights, joints):
        """Write the loads beside the script under this name. A problem is a note: the run itself is good."""
        entry = {"id": run["id"], "build": run["build"], "seconds": run["seconds"], "weights": weights, "joints": joints,
                 **{key: reply[key] for key in ("standing", "gravity", "loads")}}
        file = loads_file(path)
        with self.cond:
            try:
                runs = read_loads(file)  # raises for a damaged one, which may be the person's work
                runs.pop(name, None)
                used = studied_runs(self.parts)
                for old in sorted(runs, key=lambda n: n in used)[:max(len(runs) + 1 - KEPT, 0)]:  # those in use go last
                    del runs[old]
                write_whole(file, json.dumps({**runs, name: entry}))
            except (OSError, ValueError) as e:
                reply["summary"].setdefault("notes", []).append(f"The loads were not kept: {e}")
                return
            run["name"] = name
            if self.checks and name in used:
                self.checks["build"] = None  # check again: a study has the loads of the run before
            self.touch()

    def solved(self, run, shown, folder, densities, code, loads):
        place = self.data / "runs"
        place.mkdir(exist_ok=True)
        bodies = place / f"{run['id']}.npz"

        def progress(done):
            with self.cond:
                run["done"] = done
                self.touch()

        try:
            self.query({"job": "bodies", **shown, "out": str(bodies), "densities": densities}, 300)
            with self.cond:
                need(self.simulation is run, "a newer simulation took its place")
                if not self.solver or self.solver.dead:  # a warm one saves its start
                    self.solver = Worker(self.data, "physics.py")
                    self.workers.add(self.solver)
                solver = self.solver
            try:
                solver.started.wait()
                reply = solver.ask({"bodies": str(bodies), "code": code, "folder": folder, "seconds": run["seconds"],
                                    "out": str(place / run["id"]), "loads": loads}, 600 + 20 * run["seconds"], progress)
                need(reply is not None, f"the simulation stopped: {solver.why[-500:]}")
                return reply
            except BaseException:
                self.drop(solver)
                raise
        finally:
            with suppress(OSError):  # one that is being read stays until the next time
                bodies.unlink(missing_ok=True)
                for old in sorted(place.iterdir(), key=lambda f: f.stat().st_mtime)[:-KEPT]:
                    old.unlink(missing_ok=True)

    def idle_solver(self):
        """Take out the warm physics process, unless it is at work. Call with the lock held."""
        if not self.solver or self.simulation["running"]:
            return []
        solver, self.solver = self.solver, None
        return [solver]

    def run_file(self, name):
        try:
            return Path(self.data, "runs", name).read_bytes()
        except OSError:
            raise Bad("that simulation is gone", 404)
