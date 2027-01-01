"""Worker processes: one warm one waits; see Speed in docs/protocol.md."""
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from cad_memory import left, memory
from checks import Bad, need

HERE = Path(__file__).resolve().parent
IDLE = 2  # warm workers kept
MEMORY_LIMIT = 1e9 * float(os.environ.get("LIVE_CAD_MEMORY") or 4)  # of a worker at its job; a file can ask for any amount
# A model script needs no access keys. uv keeps its own, for a private package index.
# GIT_CONFIG_KEY_0 is a setting's name, and git fails without it.
SECRET = re.compile(r"(?!UV_|GIT_CONFIG_KEY_).*(TOKEN|SECRET|PASSW|PASSPHRASE|CREDENTIAL|PASS[0-9]*(_|$)|_PWD[0-9]*(_|$)|KEYS?[0-9]*(_|$)|(^|_)PAT(_|$))", re.I)
LARGE, LOW = 1e9, 5e8  # a worker over LARGE is stopped when less than LOW is left for everything on the computer
STOP_SECONDS = 5  # the most that a job waits for the worker that finds how parts were made


class Worker:
    """One `uv run --script`: a warm process that takes one job at a time."""

    ever_ready = False  # until then a build waits for `setup`: the CAD kernel may be downloading
    halt = False  # a stop was asked for, maybe before the thread of the job had written it

    def __init__(self, data, script="worker.py"):
        self.script = script
        self.pid = None
        self.killed = False
        self.used = False  # has it had a job
        self.most = 0  # memory seen at this job
        self.started = threading.Event()  # set when ready, or when it died before that
        self.replies = queue.Queue()
        self.errors = deque(maxlen=40)
        self.process = None
        uv = os.environ.get("UV") or shutil.which("uv") or "uv"
        # Without compiled bytecode every worker would take most of a minute to import the CAD kernel.
        env = {**{k: v for k, v in os.environ.items() if not SECRET.match(k)}, "PYTHONUTF8": "1", "UV_COMPILE_BYTECODE": "1",
               "LIVE_CAD_KEEP": str(data / "kept")}  # for keep.py and strength.py in library/
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        try:
            self.process = subprocess.Popen(
                [uv, "run", "--frozen", "--script", str(HERE / script)], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=env)
        except OSError as e:
            self.errors.append(f"could not start uv: {e}")
            self.started.set()
            self.replies.put(None)
            return
        self.drain = threading.Thread(target=self._drain, daemon=True)
        self.drain.start()
        threading.Thread(target=self._read, daemon=True).start()

    def _drain(self):
        for line in self.process.stderr:
            self.errors.append(line.decode("utf-8", "replace").rstrip())

    def _read(self):
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "ready" in message:
                self.pid = message["ready"]
                Worker.ever_ready = Worker.ever_ready or self.script == "worker.py"
                self.started.set()
            else:
                self.replies.put(message)
        self.process.wait()
        self.drain.join(2)
        self.started.set()
        self.replies.put(None)

    @property
    def dead(self):
        return self.process is None or self.process.poll() is not None

    @property
    def why(self):
        return "\n".join(self.errors).strip() or f"the build process exited with code {self.process.poll()}"

    def ask(self, job, timeout, progress=None):
        """The reply, or None when the process died. Raises queue.Empty after `timeout` seconds."""
        self.used, self.most = True, 0
        try:
            self.process.stdin.write((json.dumps(job) + "\n").encode())
            self.process.stdin.flush()
        except (OSError, ValueError, AttributeError):
            return None
        if self.halt:  # the worker forgets a stop that came before the job
            self.stop()
        deadline, look = time.monotonic() + timeout, time.monotonic() + 1
        while True:
            now = time.monotonic()
            if now >= look:
                look = now + 1
                now_used = memory(self.pid) if self.pid else 0
                self.most = max(self.most, now_used)
                if now_used > MEMORY_LIMIT:
                    self.kill(now=True)
                    raise Bad(f"this needs too much memory, so it was stopped at {now_used / 1e9:.1f} GB")
                if now_used > LARGE and left() < LOW:
                    self.kill(now=True)
                    raise Bad(f"the computer ran out of memory, so this was stopped at {now_used / 1e9:.1f} GB. "
                              "Close other programs and try again")
            try:
                reply = self.replies.get(timeout=max(0, min(look, deadline) - now))
            except queue.Empty:
                if time.monotonic() >= deadline:
                    raise
                continue
            if reply is None or "progress" not in reply:
                return reply
            if progress:
                progress(reply["progress"])

    def crashed(self):
        """What it was at, for a message after it died."""
        return f" at {self.most / 1e9:.1f} GB of memory" if self.most > LARGE else ""

    def stop(self):
        """End the job under way at its next step. Only `traced` looks."""
        self.halt = True
        try:
            self.process.stdin.write(b'{"job": "stop"}\n')
            self.process.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def kill(self, now=False):
        self.killed = True
        if self.process is None:
            return
        # On Windows killing `uv` leaves its Python running, so kill that by its own pid.
        if self.pid and self.process.poll() is None:
            try:
                os.kill(self.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError:
                pass
        try:
            self.process.stdin.close()
        except OSError:
            pass
        if not self.pid:
            # still importing: it exits by itself when it sees its stdin closed
            if now:
                self.process.kill()  # no wait: a new server may want this one's port and folder
            return
        try:
            self.process.wait(2)
        except subprocess.TimeoutExpired:
            self.process.kill()


class Pool:
    """The part of the app that lends workers out."""

    def spawn(self):
        worker = Worker(self.data)
        self.workers.add(worker)
        return worker

    def take(self, fresh=False):
        """An idle worker, the last used first; with `fresh`, one that never had a job."""
        with self.cond:
            warm = lambda: any(w.pid and not w.dead for w in self.idle)
            if self.tracer and not fresh and not warm():  # it is free sooner than a cold one starts
                self.tracer.stop()
                self.cond.wait_for(lambda: not self.tracer or warm(), STOP_SECONDS)
            for worker in [w for w in self.idle if w.dead]:
                self.idle.remove(worker)
                self.workers.discard(worker)
            usable = [w for w in self.idle if not (fresh and w.used)]
            # another one rather than the one whose search is to go on: a build would take its shapes
            owed = self.owing and self.owing[0]
            worker = next((w for w in reversed(usable) if w.pid and w is not owed),
                          next((w for w in reversed(usable) if w.pid), usable[0] if usable else None))
            if worker:
                self.idle.remove(worker)
            else:
                worker = self.spawn()
            extra = self.surplus()
        for old in extra:
            self.drop(old)
        threading.Thread(target=self.spare, args=(worker, fresh), daemon=True).start()
        return worker

    def spare(self, first, fresh):
        """Keep one waiting, and after a rebuild one that is unused again."""
        first.started.wait()  # two that import at once would each take longer, and the first has work
        with self.cond:
            back = self.idle or self.tracer  # the one that looks for steps comes back
            if self.closing or self.resting or first.dead or back and not (fresh and all(w.used for w in self.idle)):
                return
            worker = self.spawn()
            self.idle.append(worker)
            extra = self.surplus()
        for old in extra:
            self.drop(old)
        self.announce(worker)

    def announce(self, worker):
        worker.started.wait()
        with self.cond:
            self.cond.notify_all()  # the checks and a build wait for an idle one

    def give(self, worker):
        with self.cond:
            self.idle.append(worker)
            extra = self.surplus()
            self.cond.notify_all()
        for old in extra:
            self.drop(old)

    def rest(self, again=False):
        """Let the idle ones go: the work went on in another model. The next job starts one again. With `again`, after
        a job that did not end the rest, and not while a build or its checks still need one."""
        with self.cond:
            if again and (not self.resting or self.wanted > self.done or self.unchecked()
                          or self.checks and self.checks["running"]):
                return
            self.resting = True  # a build under way is still checked, and then lets its worker go too
            idle, self.idle = self.idle + self.idle_solver(), []
        for worker in idle:
            self.drop(worker)

    def surplus(self):
        """Take out what is over the limit, used ones first. Call with the lock held."""
        extra = []
        while len(self.idle) > IDLE:
            extra.append(next((w for w in self.idle if w.used), None)
                         or next((w for w in self.idle if not w.pid), self.idle[0]))
            self.idle.remove(extra[-1])
        return extra

    def drop(self, worker):
        worker.kill()
        with self.cond:
            self.workers.discard(worker)
            self.cond.notify_all()  # the checks start one when none is left

    def done_with(self, worker, reply):
        if reply is None or reply.get("retire") or worker.dead:
            self.drop(worker)
        else:
            self.give(worker)

    def query(self, job, timeout):
        """Run one job in a warm worker; a build never waits for it."""
        if job.get("job") not in ("check", "materials"):  # a window asks for the materials by itself
            with self.cond:
                self.resting = False
        with self.asking:
            worker = self.take()
            worker.started.wait()
            if not worker.pid or worker.dead:
                self.drop(worker)
                raise Bad(worker.why)
            try:
                reply = worker.ask(job, timeout)
            except queue.Empty:
                self.drop(worker)
                raise Bad(f"timed out after {timeout:g} s", 504)
            except Bad:
                self.drop(worker)
                raise
            self.done_with(worker, reply)
            need(reply is not None, f"the CAD process crashed{worker.crashed()}; the geometry may be at fault")
            need("error" not in reply, reply.get("error"))
            return reply
