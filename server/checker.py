"""Checks of each build in the background: made, fitting, and strong enough. See Checks in docs/protocol.md."""
import hashlib
import json
import math
import os
import queue
import threading
import time

from cad_orders import supplied
from checks import Bad, need, sources
from pool import Worker
from simulations import loads_file, read_loads

SLICE = 3  # seconds a check holds a worker, so that a question soon gets its turn
FIELDS = 200  # stress results kept as files


def placed(point, matrix):
    """A point of a mesh, where the part is."""
    m = matrix or [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    return [sum(m[4 * k + i] * v for k, v in enumerate([*point, 1])) for i in range(3)]


def bare(study):
    """The study without its sources, which change nothing in the answer."""
    return {**study, "loads": [{k: v for k, v in load.items() if k != "from"} for load in study["loads"]]}


def stands(part, place):
    """Is the part at this place, 16 numbers like its matrix?"""
    matrix = part["matrix"] or [float(i % 5 == 0) for i in range(16)]
    return all(abs(a - b) <= (1e-4 if i < 12 else 0.01) for i, (a, b) in enumerate(zip(place, matrix)))


def pulls_alike(joint, was, now, pulls):
    """Has the weight that a joint moves, [kg, x, y, z], kept its moment about the joint within 5 percent?

    Once as a whole, and once as the `pulls` of the run turn it, in g: one that stands straight above has hardly any.
    """
    along = sum((c - p) * d for c, p, d in zip(was[1:], joint["point"], joint["direction"]))
    # from the closest point of the joint's line: its own point may be anywhere on it, and far away
    foot = [p + along * d for p, d in zip(joint["point"], joint["direction"])]
    moment, moment_now = ([kg * (c - f) for c, f in zip(center, foot)] for kg, *center in (was, now))
    change = [b - a for a, b in zip(moment, moment_now)]

    def turning(v):
        return max(math.hypot(*(v[i - 2] * pull[i - 1] - v[i - 1] * pull[i - 2] for i in range(3))) for pull in pulls)

    # an arm under 10 mm counts as 10: 5 percent of the nothing of a balanced wheel would be a hair's move
    least = 10 * was[0]
    return (math.hypot(*change) <= 0.05 * max(math.hypot(*moment), least)
            and turning(change) <= 0.05 * max(turning(moment), least * max(math.hypot(*pull) for pull in pulls)))


SETTINGS = {"paper": lambda v: v in ("mm", "inch"), "projection": lambda v: v in ("third", "first"),
            **{key: lambda v: type(v) is str for key in ("tolerance", "finish", "drawn_by")}}

class Checker:
    """The part of the app that checks."""

    def checker(self):
        while True:
            with self.cond:
                self.cond.wait_for(lambda: not self.closing and self.checkable())
                number_ = self.build["shown"]
                self.checks = {"build": number_, "running": True, "progress": None, "seconds": 0, "error": None,
                               "overlaps": [], "loose": [], "unclosed": [], "motion": [], "making": [], "strength": []}
                self.touch()
            start = time.monotonic()
            try:
                self.fit_and_making(number_, start)
                self.studies(number_)
                error = None
            except Exception as e:  # the checker thread must outlive anything
                error = str(e) or ("the check took too long" if isinstance(e, queue.Empty) else type(e).__name__)
            with self.cond:
                if self.checks["build"] != number_ or not self.current_build(number_):
                    if self.checks["build"] == number_:  # cut short: it starts again once builds have settled
                        self.checks = None
                        self.touch()
                else:
                    self.checks.update(running=False, progress=None, error=error,
                                       seconds=round(time.monotonic() - start, 1))
                    bad, unknown = self.troubles(), self.requirements(None)
                    unsure = ((self.open_limits(), "limit"), (len(self.checks["unclosed"]), "part"))
                    left = " and ".join(f"{n} {what}{'s' * (n != 1)}" for n, what in unsure if n)
                    self.say("check", "Checks failed" if error else f"Checks found {bad} thing{'s' * (bad != 1)} to look at"
                             if bad else f"Passed, {sum(n for n, _ in unsure) + unknown} not known" if unknown
                             else f"Passed, {left} not checked" if left
                             else "All checks passed", ok=not bad and not error, build=number_, detail=error or "")
                    self.touch()
            self.rest(again=True)

    def checkable(self):
        """Is there a build to check, and a warm worker that no build needs? Call with the lock held."""
        return self.unchecked() and self.warmed()

    def unchecked(self):
        """Does the shown build still wait for its checks? Call with the lock held."""
        number_ = self.build["shown"]
        return (number_ is not None and self.current_build(number_)
                and (not self.checks or self.checks["build"] != number_))

    def warmed(self):
        """Is a warm worker idle, or one that died? That one makes way for the next, and if that dies too, the check says why.
        One is started when none is there or coming. Call with the lock held."""
        if self.tracer and not any(w.pid and not w.dead for w in self.idle):
            self.tracer.stop()  # it is free sooner than a cold one starts
            return False
        if not self.idle:
            worker = self.spawn()
            self.idle.append(worker)
            threading.Thread(target=self.announce, args=(worker,), daemon=True).start()
        return any(w.started.is_set() for w in self.idle)

    def after_slice(self, fresh):
        """A build waits for the warm worker that a check holds: its slice ends sooner than a cold one starts."""
        with self.cond:
            self.cond.wait_for(lambda: fresh or not self.slicing or any(w.pid and not w.dead for w in self.idle),
                               SLICE + 2)

    def settled(self):
        """Has the last save been built, and checked where it builds? Call with the lock held."""
        return self.done >= self.wanted and (self.build["status"] != "ok" or bool(self.checks) and not self.checks["running"]
                                             and self.checks["build"] == self.build["shown"])

    def current_build(self, number_):
        return self.build["shown"] == number_ and self.wanted == self.done

    def open_limits(self):
        """How many mass limits are not known to be kept, because parts have no mass?"""
        return sum(one["missing"] > 0 and one["mass"] <= one["max"] for one in (self.weighed or {}).get("limits", []))

    def requirements(self, ok):
        """How many of the measured requirements came out so: False for broken, None for not known."""
        return sum(one["ok"] is ok for one in (self.build["summary"] or {}).get("requirements", []))

    def troubles(self):
        c = self.checks
        return (sum(o["kind"] == "overlap" for o in c["overlaps"]) + len(c["loose"]) + len(c["motion"])
                + len(c.get("screws", {}).get("findings", ()))
                + sum(len(m["findings"]) for m in c["making"])
                + sum(not s["ok"] for s in c["strength"])
                + sum(one["mass"] > one["max"] for one in (self.weighed or {}).get("limits", []))
                + self.requirements(False))

    def fit_and_making(self, number_, start):
        limits, most = self.shop(), 0
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.closing or not self.current_build(number_) or self.warmed())
                if self.closing or not self.current_build(number_):
                    return
                self.slicing = True
            try:
                materials = {ref: look["material"] for ref, look in self.part_looks.copy().items() if "material" in look}
                reply = self.query({"job": "check", "data": str(self.data), "build": number_, "limits": limits,
                                    "materials": materials, "seconds": SLICE}, 300)
            finally:
                with self.cond:
                    self.slicing = False
                    self.cond.notify_all()
            left = reply["left"]
            most = max(most, left)
            with self.cond:
                if not self.current_build(number_):
                    return
                self.checks.update({k: reply[k] for k in ("making", "overlaps", "loose", "unclosed", "motion", "screws") if k in reply},
                                   seconds=round(time.monotonic() - start, 1),
                                   progress={"done": most - left, "total": most, "label": "Fit and making"} if left else None)
                self.touch()
            if not left:
                return

    def shop(self):
        """The person's own limits and drawing settings, from shop.json beside the model: {"laser": {"max_thickness": 10},
        "drawing": {"paper": "inch"}}."""
        try:
            with open(os.path.join(os.path.dirname(self.shown_path), "shop.json"), "rb") as f:
                limits = json.load(f)
        except FileNotFoundError:
            return {}
        except ValueError as e:
            raise Bad(f"shop.json is not JSON: {e}")
        need(isinstance(limits, dict) and all(isinstance(v, dict) for v in limits.values()),
             "shop.json must name processes, each with its limits")
        settings = limits.get("drawing", {})
        need(all(k in SETTINGS and SETTINGS[k](v) for k, v in settings.items()),
             "drawing in shop.json takes paper (mm or inch), projection (third or first), and the texts tolerance, finish, and drawn_by")
        return limits

    def supplies(self):
        """What is ordered and not drawn, from supplies.json beside the model, as cad_orders counts it."""
        try:
            with open(os.path.join(os.path.dirname(self.shown_path), "supplies.json"), "rb") as f:
                entries = json.load(f)
        except FileNotFoundError:
            return []
        except ValueError as e:
            raise Bad(f"supplies.json is not JSON: {e}")
        try:
            return supplied(entries)
        except ValueError as e:
            raise Bad(str(e))

    def studies(self, number_):
        """Solve the stress study of each different part that has one."""
        with self.cond:
            if not self.current_build(number_) or self.checks["build"] != number_:  # or a new look or run asked for new checks
                return
            different = {}
            for ref, part in self.parts.items():
                if part.get("study"):
                    other = self.part_looks.get(ref, {}).get("material")
                    other = other if other != part["material"] else None
                    study, note = (part["study"], None) if other else self.as_shown(ref, part)
                    # change the word when the answer changes: results kept without it are solved again
                    key = hashlib.md5(json.dumps([part["mesh"], bare(study), "buckling"], sort_keys=True).encode()).hexdigest()
                    different.setdefault((key, other, note, json.dumps(sources(study))), (study, []))[1].append(ref)
            path = loads_file(self.shown_path)
        if not different:
            return
        try:
            runs = read_loads(path)
        except ValueError:
            runs = {}
        folder, solver = self.data / "fields", None
        folder.mkdir(exist_ok=True)
        try:
            for n, ((key, other, note, _), (study, refs)) in enumerate(different.items()):
                part, answer = self.parts[refs[0]], folder / f"{key}.json"
                with self.cond:
                    if not self.current_build(number_) or self.checks["build"] != number_:
                        return
                    self.checks["progress"] = {"done": n, "total": len(different), "label": f"Strength of {part['label']}"}
                    self.touch()
                if not answer.exists():
                    if solver is None:
                        solver = Worker(self.data, "strength.py")
                        with self.cond:
                            self.workers.add(solver)
                        solver.started.wait()
                    self.solve(solver, {**part, "study": study}, folder / key, answer)
                found = json.loads(answer.read_text("utf-8"))
                with self.cond:
                    if not self.current_build(number_) or self.checks["build"] != number_:
                        return
                    if other:
                        found["ok"] = False
                        found["notes"] = [f"The window shows {other}, and this was solved for {part['material'] or 'the material in the script'}. "
                                          "Set the material in the script.", *found["notes"]]
                    elif note and found["safety"] is not None:  # else the first note says why it could not be solved
                        found["notes"] = [note, *found["notes"]]
                    for source in sources(study):
                        wrong, told = self.against_run(source, runs.get(source["run"]), refs, found.get("reactions"))
                        found["ok"] = found["ok"] and not wrong
                        found["notes"] = [*wrong, *found["notes"], *told]
                    if found["where"]:
                        found["where"] = placed(found["where"], part["matrix"])
                    self.checks["strength"] = [*self.checks["strength"], {
                        "refs": refs, "field": key if found["where"] else None, "needs": study["safety"],
                        "limit": study.get("deflection"), "above": study.get("above"), "yield": study["yield"], **found}]
                    self.touch()
        finally:
            if solver:
                self.drop(solver)
            files = sorted(folder.iterdir(), key=lambda f: f.stat().st_mtime, reverse=True)
            for old in files[2 * FIELDS:]:
                old.unlink(missing_ok=True)

    def as_shown(self, ref, part):
        """(the study with the density that the window sets, the note that says so). Call with the lock held."""
        study, look = part["study"], self.part_looks.get(ref, {})
        density = look.get("density")
        if not density or density == study["density"]:
            return study, None
        note = f"Solved with {density:.4g} g/cm³, the density set in the window."
        # the window keeps an infill as a density below that of the solid material, and a script can give the part one too
        if density < max(study["density"], (self.catalog["density"][look["material"]] if "material" in look else part["density"]) or 0):
            note += (" Stiffness and strength are still those of the solid material: "
                     "a print with infill has less of both, and how much is not known.")
        return {**study, "density": density}, note

    def against_run(self, source, run, refs, reactions):
        """(what makes the loads that a study took from a run wrong by now, what to know about them). Call with the lock held."""
        name, holder = source["run"], source["holder"]
        if type(run) is not dict or not {"id", "joints", "weights", "loads"} <= run.keys():
            return [f"The run {name} is gone or not complete. Simulate the machine with that name again, then save the script."], []
        if run["id"] != source["id"]:
            return [f"{name} was simulated again after this build. Save the script again to take the new loads."], []
        wrong, told, weights = [], [], self.moved_mass()
        felt = [*([holder] if holder else []), *source["carried"]]
        ties = [{one, other} for joints in (run["joints"], self.joints) for one, joint in joints.items()
                for other in (joint["on"], joint["follows"] and joint["follows"][0]) if other]
        # It grows: a joint feels those further out and the one that carries it, whose motion throws it, and the plate of a
        # motor feels the arm that follows it, through the teeth or the belt.
        for joint in felt:
            for tie in ties:
                if joint in tie:
                    felt += tie - set(felt)
        for joint in felt:
            was, now = run["joints"].get(joint), self.joints.get(joint)
            if not was or not now:
                wrong.append(f"There is no joint {joint} {'now' if was else 'in the simulation'}: simulate {name} again.")
                continue
            weight, pulls = run["weights"][joint], [run["loads"][joint][what]["pull"] for what in ("moment", "force")]
            if (math.dist(was["point"], now["point"]) > 0.01 or math.dist(was["direction"], now["direction"]) > 1e-4
                or any(was[key] != now[key] for key in ("kind", "on", "limits", "follows"))):
                wrong.append(f"{joint} is not as it was in the simulation: simulate {name} again.")
            elif math.isnan(weights[joint][0]):
                wrong.append(f"A part that {joint} moves has no mass: set its material, and simulate {name} again.")
            elif abs(weights[joint][0] - weight[0]) > 0.05 * weight[0]:
                wrong.append(f"{joint} moved {weight[0]:.3g} kg in the simulation and moves {weights[joint][0]:.3g} kg now: "
                             f"simulate {name} again.")
            elif not pulls_alike(was, weight, weights[joint], pulls):
                wrong.append(f"The center of what {joint} moves is {math.dist(weight[1:], weights[joint][1:]):.3g} mm from where "
                             f"it was in the simulation: simulate {name} again.")
        parts = [self.parts[ref] for ref in refs]
        if not any(stands(part, source["place"]) for part in parts):  # a copy elsewhere took the study along
            wrong.append("Call study after the part is in its place.")
        elif not any(part.get("joint") == holder for part in parts):
            wrong.append(f"from_run was given {holder!r} as the joint that holds this part, and it is {parts[0].get('joint')!r}.")
        if source["raw"] > 1.5:
            told.append(f"The raw peak was {source['raw']:.2g} times the 10 ms mean that is used: a blow shorter than that is not covered.")
        if holder and reactions and not math.isclose(math.hypot(*reactions), source["held"], rel_tol=0.1, abs_tol=0.001):
            told.append(f"The fixed faces hold {math.hypot(*reactions):.3g} N, and the simulation has {source['held']:.3g} N at {holder}: "
                        "the rest acts on other parts, or is a push, a contact, or gear teeth.")
        return wrong, told

    def solve(self, solver, part, field, answer):
        mesh = self.data / "mesh" / part["mesh"]
        reply = solver.ask({"brep": f"{mesh}.brep", "study": bare(part["study"]), "field": str(field)}, 300)
        if reply is None or "fatal" in reply:
            raise Bad(f"the strength solver stopped: {solver.why[-500:]}")
        if "error" in reply:  # this study cannot be solved as it is
            reply = {"ok": False, "safety": None, "stress": None, "deflection": None, "buckling": None, "frequency": None,
                     "where": None, "notes": [reply["error"]]}
            field.unlink(missing_ok=True)
        temporary = answer.with_suffix(".part")
        temporary.write_text(json.dumps(reply), "utf-8")
        os.replace(temporary, answer)
