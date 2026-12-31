"""The machine run by real physics; see Simulation in docs/protocol.md."""
import os
import queue
import secrets
import threading
from contextlib import suppress
from pathlib import Path

from checks import Bad, need
from pool import Worker

KEPT = 20  # runs on disk
PRINTED = 4000  # characters of what the code printed


class Simulations:
    """The part of the app that simulates."""

    def simulate(self, code, seconds):
        """Start a simulation of the shown build, in place of one that still runs. Its state is in `simulation`."""
        with self.cond:
            shown = self.shown()
            folder = os.path.dirname(self.shown_path) if self.shown_path.lower().endswith(".py") else None
            densities = {ref: self.density(ref, part) for ref, part in self.parts.items()}
            old = None
            if self.simulation and self.simulation["running"]:
                old, self.solver = self.solver, None
            run = self.simulation = {"id": secrets.token_hex(8), "build": shown["build"], "seconds": seconds,
                                     "running": True, "done": 0, "error": None, "summary": None, "output": ""}
            self.touch()
        if old:
            self.drop(old)
        threading.Thread(target=self.simulated, args=(run, shown, folder, densities, code), daemon=True).start()
        return run

    def simulated(self, run, shown, folder, densities, code):
        reply = {"error": "the simulation stopped"}
        try:
            reply = self.solved(run, shown, folder, densities, code)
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

    def solved(self, run, shown, folder, densities, code):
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
                                    "out": str(place / run["id"])}, 600 + 20 * run["seconds"], progress)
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
