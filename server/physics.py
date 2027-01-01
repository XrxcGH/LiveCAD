# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["mujoco-core==4.2.0", "coacd==1.0.14", "manifold3d==4.*", "numpy"]
# ///
"""The machine run by real physics, one job per line. Outside: mm, kg, N, N·m, degrees, seconds. Inside: SI.

MuJoCo simulates one rigid body per joint, from the bodies file that cad_bodies.py writes. The job's code says what
drives it:

    motor("Shoulder", torque=2.6, speed=5676, ratio=48, count=1, efficiency=0.9, inertia=0, limit=None)
        A DC motor: stall torque in N·m and free speed in rpm at the motor, then the gearing. A slide also takes
        radius=15 (mm of the drum or pinion) or lead=8 (mm per turn of a screw). inertia is in kg·m² at the motor.
        limit is the largest torque in N·m at the motor, where its controller limits the current. torque and speed stay
        those of the data sheet, so the speed under a load below the limit stays right.
    goal("Shoulder", 90, at=0.5, kp=None, kd=None)   go there from 0.5 s on; kp in N·m per degree (or N per mm)
    friction("Shoulder", 0.2)                        N·m or N against the motion
    load("lamp/arm", 2.5, at=(0, 0, 200))            kg more, fixed to a part, at a point of the model as built
    push("lamp/arm", (0, 0, -50), at=(0, 0, 200), start=1, end=1.2)    N
    free("line/box")                                 loose: it falls, slides, and can be gripped
    floor(z=0, grip=0.6)    stand()    touching(True)    gravity(0, 0, -9806.65)    grip("claw/pad", 0.9)
    every(0.01)
    def control(t, joints): return {"Shoulder": 0.5}    duty from -1 to 1, held until the next call

A motor holds where its goal says, or as built without one, and feeds gravity forward. In the summary, drive is the
torque or force that a follower gets from what it follows, and energy_J is the motors' mechanical work divided by
their efficiency.
"""
import contextlib
import io
import json
import math
import os
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

# Private copies of stdin and stdout, so that what C++ prints cannot break the protocol.
PROTO = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
JOBS = os.fdopen(os.dup(0), "r", encoding="utf-8")
os.dup2(2, 1)
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
os.environ.setdefault("OMP_NUM_THREADS", "4")

import coacd
import manifold3d
import mujoco
import numpy as np

STEPS = (0.001, 0.00025, 0.0001)  # s; the second when the first is not stable, both smaller ones for thin parts
FPS = 60
CONVEX = 1.01             # a hull with more than this times the volume of its part is cut into pieces
# CoACD. real_metric makes the threshold a length in mm whatever the size of the part: walls are then within 0.3 mm.
CUT = dict(threshold=0.8, real_metric=True, mcts_iterations=60, mcts_max_depth=2, resolution=1000, seed=0)
LONG, MANY = 80, 500  # mm and triangles: more of both, and a mesh is cut into lengths before CoACD sees it
STIFF = [0.999, 0.9999, 0.001, 0.5, 2]  # solimp of what a real machine has no give in; MuJoCo's own is soft
WN = 40.0                 # rad/s, how brisk a goal without gains is
NEAR = 2.0                # degrees or mm: how far off a stuck motor pushes with its full integral rate
STUCK = 0.1               # s that a goal is held back before the motor pushes harder
FAST = 500.0              # m/s: beyond this the numbers are nonsense
GRIP = 0.5
G = 9.80665
MEAN = 0.01               # s: a raw peak at a stop or a contact depends on the time step, the mean over this does not
NO_ARM = 1e-3             # m: a moment of less than this times the force is rounding, or something small that turns


class BlewUp(ValueError):
    pass


class TooFast(Exception):
    """Something moves too far in one step for a thin part."""


def send(message):
    PROTO.write(json.dumps(message, allow_nan=False) + "\n")
    PROTO.flush()


def vector(value, what):
    found = np.array(value, float)
    if found.shape != (3,) or not np.isfinite(found).all():
        raise ValueError(f"{what} is three numbers, such as (0, 0, 100).")
    return found


def positive(value, what, or_zero=False):
    value = float(value)
    if not (math.isfinite(value) and (value > 0 or or_zero and value == 0)):
        raise ValueError(f"{what} must be {'0 or more' if or_zero else 'above 0'}, not {value:g}.")
    return value


class Script:
    """What the job's code declares. Every name is checked when it is used, so that the error has its line."""

    def __init__(self, parts, joints):
        self.parts, self.joints = {p["ref"]: p for p in parts}, {j["name"]: j for j in joints}
        self.motors, self.goals, self.frictions, self.grips = {}, {}, {}, {}
        self.loads, self.pushes, self.loose = [], [], {}
        self.ground, self.standing, self.touches, self.period = None, False, False, 0.01
        self.pull = np.array([0, 0, -9806.65])

    def names(self):
        return {n: getattr(self, n) for n in ("motor", "goal", "friction", "load", "push", "free", "floor", "stand",
                                                "touching", "gravity", "grip", "every")}

    def joint(self, name):
        found = self.joints.get(name)
        if found is None:
            raise ValueError(f"There is no joint {name}. The joints: {', '.join(self.joints) or 'none'}.")
        if found["follows"]:
            raise ValueError(f"{name} follows {found['follows'][0]}: drive that one.")
        return found

    def under(self, ref):
        """The refs of a part, or of all parts of an assembly."""
        found = [r for r in self.parts if r == ref or r.startswith(f"{ref}/")]
        if not found:
            every = sorted({"/".join(r.split("/")[:n]) for r in self.parts for n in range(1, r.count("/") + 2)})
            more = f" and {len(every) - 20} more" if len(every) > 20 else ""
            raise ValueError(f"There is no part {ref}. Parts and assemblies: {', '.join(every[:20])}{more}.")
        return found

    def motor(self, name, torque, speed, ratio=1, count=1, efficiency=0.9, inertia=0, radius=None, lead=None, limit=None):
        kind = self.joint(name)["kind"]
        torque, speed, ratio = positive(torque, "torque"), positive(speed, "speed"), positive(ratio, "ratio")
        count, inertia = positive(count, "count"), positive(inertia, "inertia", True)
        if not 0 < efficiency <= 1:
            raise ValueError(f"efficiency is above 0 and at most 1, not {efficiency:g}.")
        arm = 1.0
        if kind == "slide":
            if (radius is None) == (lead is None):
                raise ValueError(f"{name} is a slide: give the motor a radius or a lead in mm.")
            arm = positive(radius, "radius") / 1000 if lead is None else positive(lead, "lead") / (2000 * math.pi)
        elif radius is not None or lead is not None:
            raise ValueError(f"{name} is a hinge: radius and lead are for slides.")
        stall = torque * ratio * count * efficiency / arm
        top = stall if limit is None else stall * min(1.0, positive(limit, "limit") / torque)
        free = speed * math.pi / 30 / ratio * arm
        self.motors[name] = SimpleNamespace(stall=stall, top=top, slope=stall / free, efficiency=efficiency,
                                            armature=inertia * count * (ratio / arm) ** 2)

    def goal(self, name, value, at=0, kp=None, kd=None):
        joint = self.joint(name)
        if name not in self.motors:
            raise ValueError(f"{name} has no motor: call motor({name!r}, ...) first.")
        value = float(value)
        low, high = joint["limits"] or (-math.inf, math.inf)
        if not low - 1e-9 <= value <= high + 1e-9:
            raise ValueError(f"{name} goes from {low:g} to {high:g}, not to {value:g}.")
        if (kp is None) != (kd is None):
            raise ValueError("Give both kp and kd, or neither.")
        self.goals.setdefault(name, []).append((positive(at, "at", True), value, kp, kd))

    def friction(self, name, value):
        self.joint(name)
        self.frictions[name] = positive(value, "friction", True)

    def load(self, ref, mass, at=None):
        self.under(ref)
        self.loads.append((ref, positive(mass, "The mass of a load"), None if at is None else vector(at, "at")))

    def push(self, ref, force, at=None, start=0, end=math.inf):
        self.under(ref)
        self.pushes.append((ref, vector(force, "A force"), None if at is None else vector(at, "at"),
                            float(start), float(end)))

    def free(self, ref):
        refs = self.under(ref)
        for other, taken in self.loose.items():
            if set(refs) & set(taken):
                raise ValueError(f"{ref} is already loose as part of {other}.")
        held = next((self.parts[r]["joint"] for r in refs if self.parts[r]["joint"]), None)
        if held:
            raise ValueError(f"{ref} moves with the joint {held}, so it cannot be loose.")
        self.loose[ref] = refs

    def floor(self, z=0, grip=None):
        self.ground = float(z), None if grip is None else positive(grip, "grip", True)

    def stand(self):
        self.standing = True

    def touching(self, on=True):
        self.touches = bool(on)

    def gravity(self, x, y, z):
        self.pull = vector((x, y, z), "gravity")

    def grip(self, ref, value):
        for r in self.under(ref):
            self.grips[r] = positive(value, "grip", True)

    def every(self, seconds):
        self.period = positive(seconds, "every")


def lengths(solid):
    """A long mesh with many triangles, cut across: CoACD's time grows much faster than the number of triangles."""
    box = solid.bounding_box()
    k = max(range(3), key=lambda k: box[k + 3] - box[k])
    if box[k + 3] - box[k] <= LONG or solid.num_tri() <= MANY:
        return [solid]
    halves = solid.split_by_plane([float(n == k) for n in range(3)], (box[k] + box[k + 3]) / 2)
    return [found for half in halves if not half.is_empty() for found in lengths(half)]


def to_cut(points, faces, ref):
    """What CoACD is given for one mesh: [(points, triangles)]."""
    try:
        solid = manifold3d.Manifold(manifold3d.Mesh(points.astype(np.float32), faces.astype(np.uint32)))
    except manifold3d.ManifoldError:  # CoACD would close it, in many minutes
        raise ValueError(f"The surface of {ref} has a gap, so what touches it cannot be simulated. Make it a closed solid.")
    meshes = [] if solid.is_empty() else [half.to_mesh() for half in lengths(solid)]
    found = [(np.asarray(m.vert_properties)[:, :3], np.asarray(m.tri_verts)) for m in meshes]
    return found if len(found) > 1 else [(points, faces)]


def pieces(data, names, folder, cut):
    """{mesh: its convex pieces as point arrays}. With `cut`, what is hollow is cut up, once, and kept beside it.
    `names`: {mesh: a part that has it}."""
    found, work = {}, []
    for name in names:
        kept = os.path.join(folder, f"{name}.coacd2.npz")  # the number goes up when the cutting changes
        if not cut or data[f"h_{name}"] <= CONVEX:
            found[name] = [data[f"v_{name}"]]
        elif os.path.exists(kept):
            with np.load(kept) as file:
                found[name] = [file[k] for k in file.files]
        else:
            work += [(name, mesh) for mesh in to_cut(data[f"v_{name}"], data[f"f_{name}"], names[name])]

    def convex(item):
        points, faces = item[1]
        return coacd.run_coacd(coacd.Mesh(points.astype(float), faces.astype(np.int32)), **CUT)

    with ThreadPoolExecutor(4) as pool:  # CoACD lets go of the GIL
        for n, ((name, _), result) in enumerate(zip(work, pool.map(convex, work))):
            send({"progress": round(0.2 * n / len(work), 3)})
            found.setdefault(name, []).extend(np.asarray(v) for v, _ in result)
    for name in {name for name, _ in work}:
        temporary = os.path.join(folder, f"{name}.{os.getpid()}.part")
        with open(temporary, "wb") as f:
            np.savez(f, *found[name])
        os.replace(temporary, os.path.join(folder, f"{name}.coacd2.npz"))
    return found


def thickness(points, faces):
    """About how thick a part is, in m: twice its volume over its area, which is the wall of a sheet or a tube."""
    a, b, c = (points[faces[:, k]].astype(float) for k in range(3))
    volume = abs(np.einsum("ij,ij->", a, np.cross(b, c))) / 6
    return 2 * volume / (np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2) / 1000


def combined(items):
    """(mass, center, inertia about it) of [(mass, center, inertia about its own center)]."""
    mass = sum(m for m, _, _ in items)
    center = sum(m * c for m, c, _ in items) / mass
    inertia = sum(i + m * ((c - center) @ (c - center) * np.eye(3) - np.outer(c - center, c - center))
                  for m, c, i in items)
    return mass, center, inertia


class Machine:
    """The MuJoCo model of one job, in SI units."""

    def __init__(self, data, described, script, step):
        self.script, parts, joints = script, script.parts, script.joints
        loose = {r: ref for ref, refs in script.loose.items() for r in refs}
        self.key = {r: ("free", loose[r]) if r in loose else ("joint", p["joint"]) if p["joint"]
                    else ("base",) if script.standing else ("ground",) for r, p in parts.items()}
        # where each part is and what it weighs, as built
        self.mass, self.place = {}, {}
        for ref, p in parts.items():
            matrix = np.reshape(p["matrix"] or np.eye(4).ravel(), (4, 4)).T.astype(float)
            turn, shift = matrix[:3, :3], matrix[:3, 3] / 1000
            self.place[ref] = turn, shift
            self.mass[ref] = (p["mass"], turn @ p["center"] / 1000 + shift, turn @ p["inertia"] @ turn.T / 1e6)
        items = {key: [] for key in self.key.values()}
        for ref, key in self.key.items():
            items[key].append(self.mass[ref])
        for name in joints:
            items.setdefault(("joint", name), [])
        if script.standing and not items.get(("base",)):
            raise ValueError("stand() has no part to stand on: every part is moved by a joint or is loose.")
        for ref, mass, at in script.loads:
            key = self.key_of(ref)
            if key != ("ground",):
                at = self.center(ref) if at is None else at / 1000
                items[key].append((mass, at, np.zeros((3, 3))))
        # a body's frame stands at world orientation, at its own center when it can fly, so that it flies well
        whole = {key: combined(found) for key, found in items.items() if found}
        standing = whole[("base",)][1] if script.standing else np.zeros(3)
        self.origin = {key: whole[key][1] if key[0] == "free" else standing if key != ("ground",) else np.zeros(3)
                       for key in items}
        if script.ground:
            self.above_floor(data)
        self.build(data, described, whole, step)

    def above_floor(self, data):
        """What can move as a whole must not start in the floor, which would throw it up."""
        z, lowest = self.script.ground[0], math.inf
        for ref, part in self.script.parts.items():
            if not part["wire"] and (self.key[ref][0] == "free" or self.script.standing):
                turn, shift = self.place[ref]
                lowest = min(lowest, float((data[f"v_{part['mesh']}"] @ turn[2]).min() + shift[2] * 1000))
        if lowest < z - 1:
            low = math.floor(lowest * 10) / 10
            raise ValueError(f"The floor at z = {z:g} mm cuts into the model, which reaches down to z = {low:g} mm: "
                             f"write floor(z={low:g}).")

    def key_of(self, ref):
        """The body that a part or an assembly is on; an assembly over several takes the one that carries the rest."""
        keys = {self.key[r] for r in self.script.under(ref)}

        def carriers(key):
            name = key[1] if key[0] == "joint" else None
            while name:
                yield ("joint", name)
                name = self.script.joints[name]["on"]
            if self.script.standing and key[0] != "free":
                yield ("base",)

        for key in keys:
            if all(key == other or key in carriers(other) for other in keys):
                return key
        raise ValueError(f"{ref} is spread over parts that move apart: name one part.")

    def center(self, ref):
        return combined([self.mass[r] for r in self.script.under(ref)])[1]

    def build(self, data, described, whole, step):
        script = self.script
        spec = mujoco.MjSpec()
        spec.compiler.degree = False
        spec.compiler.inertiafromgeom = 0
        option = spec.option
        option.timestep, option.gravity = step, script.pull / 1000
        option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
        option.cone, option.impratio = mujoco.mjtCone.mjCONE_ELLIPTIC, 10  # so that gripped things do not creep
        # A joint's two sides collide under touching() too when both move; apart() leaves out what meets at the joint.
        option.disableflags |= mujoco.mjtDisableBit.mjDSBL_AUTORESET | mujoco.mjtDisableBit.mjDSBL_FILTERPARENT
        hard = [4 * step, 1]  # stiffer than MuJoCo's usual contacts and stops
        bodies, names, neighbors = {}, {}, []

        def body(key):
            if key in bodies:
                return bodies[key]
            joint = script.joints[key[1]] if key[0] == "joint" else None
            above = None
            if joint:
                above = ("joint", joint["on"]) if joint["on"] else ("base",) if script.standing else ("ground",)
            parent = body(above) if above and above in self.origin else spec.worldbody
            made = parent.add_body(name=f"b{len(bodies)}")
            made.pos = self.origin[key] - (self.origin[above] if above in self.origin else 0)
            names[made.name] = (f"the joint {key[1]}" if joint else f"the loose {key[1]}" if key[0] == "free"
                                else "the standing base" if key[0] == "base" else "the fixed parts")
            bodies[key] = made
            if key[0] != "ground":
                mass, center, inertia = whole.get(key) or (1e-6, self.origin[key], np.eye(3) * 1e-9)
                made.explicitinertial = True
                made.mass, made.ipos = mass, center - self.origin[key]
                made.fullinertia = inertia[[0, 1, 2, 0, 0, 1], [0, 1, 2, 1, 2, 2]]
            if key[0] in ("free", "base"):
                made.add_freejoint(name=f"free{len(bodies)}")
            if joint:
                kind = mujoco.mjtJoint.mjJNT_SLIDE if joint["kind"] == "slide" else mujoco.mjtJoint.mjJNT_HINGE
                axle = made.add_joint(name=key[1], type=kind, axis=joint["direction"],
                                      pos=np.array(joint["point"]) / 1000 - self.origin[key])
                if joint["limits"]:
                    axle.limited = mujoco.mjtLimited.mjLIMITED_TRUE
                    axle.range = np.array(joint["limits"]) * self.unit(key[1])
                    axle.solref_limit, axle.solimp_limit = [2 * step, 1], STIFF
                motor = script.motors.get(key[1])
                # step * slope makes the motor's back EMF implicit, so stable, and unlike joint damping it is
                # something the solver of contacts and gears knows about
                axle.armature = motor.armature + step * motor.slope if motor else 0
                axle.frictionloss = script.frictions.get(key[1], 0)
                axle.solref_friction, axle.solimp_friction = [2 * step, 1], STIFF
                if above in self.origin:
                    neighbors.append({above, key})
            return made

        for key in self.origin:
            body(key)
        self.geoms, self.thin, meshes, of_body = [], [], {}, {}
        meet = script.ground or script.loose or script.touches  # else nothing can touch, and shapes only cost time
        solid = [(ref, part) for ref, part in script.parts.items() if meet and not part["wire"]]
        names_of = {part["mesh"]: ref for ref, part in solid}
        # a plane needs only the hull: cut into pieces only when parts can meet each other
        for mesh_name, hulls in pieces(data, names_of, described["cache"], script.loose or script.touches).items():
            meshes[mesh_name] = []
            for k, points in enumerate(hulls):
                mesh = spec.add_mesh(name=f"{mesh_name}.{k}", uservert=(points / 1000).ravel())
                mesh.inertia = mujoco.mjtMeshInertia.mjMESH_INERTIA_SHELL
                meshes[mesh_name].append(mesh.name)
        for n, (ref, part) in enumerate(solid):
            key = self.key[ref]
            turn, shift = self.place[ref]
            quat = np.zeros(4)
            mujoco.mju_mat2Quat(quat, turn.ravel())
            holder, loose = bodies[key], key[0] == "free"
            if script.touches and not loose:  # a body of its own, so that a pair of parts can be left out
                holder = holder.add_body(name=f"p{n}")
                of_body[holder.name] = key
            thin = thickness(data[f"v_{part['mesh']}"], data[f"f_{part['mesh']}"])
            grip = script.grips.get(ref)
            for name in meshes[part["mesh"]]:
                holder.add_geom(
                    name=f"g{len(self.geoms)}", type=mujoco.mjtGeom.mjGEOM_MESH, meshname=name,
                    pos=shift - self.origin[key], quat=quat, condim=4, solref=hard, solimp=STIFF,
                    friction=[GRIP if grip is None else grip, 0.005, 0.0001], priority=0 if grip is None else 2,
                    contype=2 if loose else 1, conaffinity=3 if loose else int(script.touches))
                self.geoms.append(ref)
                self.thin.append(thin)
        if script.ground:
            z, grip = script.ground
            spec.worldbody.add_geom(name="floor", type=mujoco.mjtGeom.mjGEOM_PLANE, size=[0, 0, 1],
                                    pos=[0, 0, z / 1000],
                                    friction=[0.6 if grip is None else grip, 0.005, 0.0001],
                                    priority=int(grip is not None), condim=4, solref=hard, solimp=STIFF,
                                    contype=0, conaffinity=3)
        for name, joint in script.joints.items():
            if joint["follows"]:
                driver, ratio = joint["follows"]
                # A tendon of the two, held at 0: a joint equality is soft against the light side and ignores the ratio.
                cord = spec.add_tendon(name=f"t{name}")
                cord.wrap_joint(name, 1)
                cord.wrap_joint(driver, -ratio * self.unit(name) / self.unit(driver))
                equal = spec.add_equality(name=f"e{name}", type=mujoco.mjtEq.mjEQ_TENDON, name1=cord.name,
                                          objtype=mujoco.mjtObj.mjOBJ_TENDON)
                equal.data[:5] = 0
                equal.solref, equal.solimp = [2 * step, 1], STIFF
        self.model = spec.compile()
        if script.touches:
            self.model = self.apart(spec, neighbors, of_body)
        self.overlaps()
        self.bodies = {key: self.model.body(made.name).id for key, made in bodies.items()}
        self.names = {self.model.body(name).id: what for name, what in names.items()}

    def as_built(self):
        """What touches before anything has moved."""
        state = mujoco.MjData(self.model)
        mujoco.mj_forward(self.model, state)
        return state.contact

    def apart(self, spec, neighbors, of_body):
        """The model without contacts between parts on the two sides of a joint that touch as built: they would jam."""
        model = self.model
        model.geom_margin[:] = 0.0002
        met = {tuple(sorted(model.body(int(model.geom_bodyid[g])).name for g in c.geom)) for c in self.as_built()}
        for one, other in met:
            if {of_body.get(one), of_body.get(other)} in neighbors:
                spec.add_exclude(bodyname1=one, bodyname2=other)
        return spec.compile()

    def overlaps(self):
        """A loose part that starts inside another would be thrown out of it."""
        model = self.model
        for c in self.as_built():
            names = [model.geom(int(g)).name for g in c.geom]
            if "floor" in names or c.dist >= -0.001:
                continue
            a, b = (self.geoms[int(n[1:])] for n in names)
            if a != b and {self.key[a][0], self.key[b][0]} & {"free"}:
                raise ValueError(f"{a} and {b} overlap by {-c.dist * 1000:.2g} mm as built: move one of them.")

    def unit(self, name):
        """One degree or one mm, in SI."""
        return math.pi / 180 if self.script.joints[name]["kind"] == "hinge" else 0.001


class Joints(dict):
    """What control() sees."""

    def __init__(self, machine, state):
        super().__init__()
        self.machine, self.state = machine, state

    def at(self, ref):
        """Where the center of a part or an assembly is now, in mm."""
        machine = self.machine
        key = machine.key_of(ref)
        body = machine.bodies[key]
        local = machine.center(ref) - machine.origin[key]
        return (self.state.xpos[body] + self.state.xmat[body].reshape(3, 3) @ local) * 1000


def simulate(machine, control, seconds, last, keep):
    """Run it. Returns what happened at every step, in SI, with what loads() needs only to `keep` them. TooFast ends it
    unless this is the `last` step to try."""
    script, model = machine.script, machine.model
    state = mujoco.MjData(model)
    mujoco.mj_forward(model, state)
    step = model.opt.timestep
    count = round(seconds / step)
    names = list(script.joints)
    qadr = [model.joint(n).qposadr[0] for n in names]
    dofs = [model.joint(n).dofadr[0] for n in names]
    joint_ids = [model.joint(n).id for n in names]
    moving = [machine.bodies[("joint", n)] for n in names]
    motored = list(script.motors)
    groups = []  # for each motor, the dofs that move with it and how much
    for name in motored:
        group = []
        for n in names:
            ratio, k = 1.0, n
            while script.joints[k]["follows"]:
                driver, r = script.joints[k]["follows"]
                ratio *= r * machine.unit(k) / machine.unit(driver)
                k = driver
            if k == name:
                group.append((model.joint(n).dofadr[0], ratio))
        groups.append(group)
    pushes = []
    for ref, force, at, start, end in script.pushes:
        key = machine.key_of(ref)
        if key == ("ground",):
            raise ValueError(f"{ref} is fixed to the ground, so a push does nothing.")
        local = (machine.center(ref) if at is None else at / 1000) - machine.origin[key]
        pushes.append((machine.bodies[key], local, force, start, end))
    free = {key: (machine.bodies[key], model.jnt_qposadr[model.body_jntadr[machine.bodies[key]]])
            for key in machine.bodies if key[0] in ("free", "base")}

    q = np.zeros((count + 1, len(names)))
    speed = q.copy()
    force, moment = (np.zeros((count + 1, len(names), 3)) for _ in range(2))
    felt = {key: np.zeros((count + 1, len(names), 3)) for key in ("pull", "turning", "speeding") if keep}
    torque = np.zeros((count + 1, len(motored)))
    frames = [min(count, round(n / FPS / step)) for n in range(int(seconds * FPS + 1e-9) + 1)]
    poses, contacts = {key: [] for key in free}, {}
    integral, stuck, current = [0.0] * len(motored), [0.0] * len(motored), [None] * len(motored)
    duty, joints = {}, Joints(machine, state)
    wanted, inertia, six = set(frames), np.zeros((model.nv, model.nv)), np.zeros(6)
    period = max(1, round(script.period / step))
    found = [model.geom(g).name for g in range(model.ngeom)]
    shapes = [name if name == "floor" else machine.geoms[int(name[1:])] for name in found]

    follows = [n for n in names if script.joints[n]["follows"]]
    ties = [model.equality(f"e{n}").id for n in follows]
    drive = np.zeros((count + 1, len(follows)))
    slides = np.array([script.joints[n]["kind"] == "slide" for n in names])
    # what a loose part could pass through: for each pair of a loose shape and another, half the other's thickness
    thin = np.array([machine.thin[int(n[1:])] if n != "floor" else math.inf for n in found])
    free_body = {machine.bodies[key] for key in machine.bodies if key[0] == "free"}
    movers = [g for g in range(model.ngeom) if model.geom_bodyid[g] in free_body]
    others = model.geom_bodyid[None, :] != model.geom_bodyid[movers, None]
    others &= np.isfinite(thin)[None, :]
    least = thin.min() / 2 if movers else math.inf
    passed = None  # the part that something may have gone through

    def record(i):
        q[i], speed[i] = state.qpos[qadr], state.qvel[dofs]
        if i in wanted:
            for key, (_, at) in free.items():
                turn = np.zeros(9)
                mujoco.mju_quat2Mat(turn, state.qpos[at + 3:at + 7])
                matrix = np.eye(4)
                matrix[:3, :3] = turn.reshape(3, 3)
                matrix[:3, 3] = (state.qpos[at:at + 3] - matrix[:3, :3] @ machine.origin[key]) * 1000
                poses[key] += [matrix] * frames.count(i)

    record(0)
    before_at = state.geom_xpos.copy()
    for i in range(count):
        t = i * step
        if control and i % period == 0:
            for n, name in enumerate(names):
                unit = machine.unit(name)
                joints[name] = SimpleNamespace(value=state.qpos[qadr[n]] / unit, speed=state.qvel[dofs[n]] / unit)
            duty = control(t, joints) or {}
            if not isinstance(duty, dict):
                raise ValueError("control returns a dict of duties by joint, or nothing.")
            for name, value in duty.items():
                script.joint(name)
                if name not in script.motors:
                    raise ValueError(f"control drives {name}, which has no motor.")
                if not math.isfinite(float(value)):
                    raise ValueError(f"control gives {name} a duty that is not a number.")
        mujoco.mj_fullM(model, state, inertia)
        applied, before = np.zeros(len(motored)), np.zeros(len(motored))
        held_back = np.zeros(len(motored), bool)
        for n, name in enumerate(motored):
            motor, k = script.motors[name], names.index(name)
            position, rate = state.qpos[qadr[k]], state.qvel[dofs[k]]
            if name in duty:
                u = max(-1.0, min(1.0, float(duty[name])))
            else:
                unit = machine.unit(name)
                goal = max((g for g in script.goals.get(name, []) if g[0] <= t), key=lambda g: g[0],
                           default=(0, 0, None, None))
                if goal is not current[n]:
                    current[n], integral[n] = goal, 0.0
                _, target, kp, kd = goal
                error = target * unit - position
                held = sum(r * state.qfrc_bias[d] for d, r in groups[n])  # gravity and the like
                if kp is None:
                    heavy = sum(r * r * inertia[d, d] for d, r in groups[n])
                    braking = max(motor.top - abs(held), 0.1 * motor.top) / heavy
                    # as fast as it can still stop, and critically damped near the goal
                    fastest = motor.stall / motor.slope
                    want = math.copysign(min(WN / 2 * abs(error), math.sqrt(braking * abs(error)), fastest), error)
                    if integral[n] * error < 0:  # it broke free and crossed the goal: stop pushing
                        integral[n] = 0.0
                    stuck[n] = stuck[n] + step if abs(rate) < 0.2 * abs(want) else 0.0
                    if stuck[n] > STUCK:  # held back, not just starting: push harder, as far as the motor goes
                        integral[n] += min(4 * motor.top / (NEAR * unit), heavy * WN ** 3) * error * step
                        integral[n] = max(-motor.top, min(motor.top, integral[n]))
                    effort = 2 * WN * heavy * (want - rate) + integral[n] + held
                else:
                    effort = (kp * error - kd * rate) / unit + held
                u = max(-1.0, min(1.0, (effort + motor.slope * rate) / motor.stall))
            raw = u * motor.stall - motor.slope * rate  # the motor's straight line, never more than stall or its limit
            state.qfrc_applied[dofs[k]] = applied[n] = max(-motor.top, min(motor.top, raw))
            if motor.top < motor.stall:  # at its current limit the torque does not fall with speed, so no back EMF then
                held_back[n] = abs(raw) >= motor.top
                model.dof_armature[dofs[k]] = motor.armature + (0 if held_back[n] else step * motor.slope)
            before[n] = rate
        state.xfrc_applied[:] = 0
        for body, local, push, start, end in pushes:
            if start <= t < end:
                point = state.xpos[body] + state.xmat[body].reshape(3, 3) @ local
                state.xfrc_applied[body, :3] += push
                state.xfrc_applied[body, 3:] += np.cross(point - state.xipos[body], push)
        mujoco.mj_step(model, state)

        # nonsense stops here. cvel is taken at the center of the whole tree: move it to each body's own center
        away = state.xipos - state.subtree_com[model.body_rootid]
        moving_at = state.cvel[:, 3:] + np.cross(state.cvel[:, :3], away)
        wrong = (any(w.number for w in state.warning) or not np.isfinite(state.qpos).all()
                 or np.abs(moving_at).max() > FAST)
        if wrong:
            worst = int(np.argmax(np.nan_to_num(np.abs(state.qacc), nan=np.inf))) if model.nv else 0
            where = machine.names.get(model.dof_bodyid[worst], "a body") if model.nv else "a body"
            raise BlewUp(f"The simulation blew up at {t:.3g} s at {where}. Look for parts that overlap as built, "
                         "a very light part under a large force, or a motor or push that is too strong.")
        record(i + 1)
        moved = state.geom_xpos - before_at
        before_at[:] = state.geom_xpos
        if i and movers and passed is None and 2 * np.linalg.norm(moved, axis=1).max() > least:
            travel = np.linalg.norm(moved[movers, None] - moved[None], axis=2)
            apart = np.linalg.norm(state.geom_xpos[movers, None] - state.geom_xpos[None], axis=2)
            near = apart < model.geom_rbound[movers, None] + model.geom_rbound[None] + travel
            through = np.argwhere(others & near & (travel > thin / 2))
            if len(through):
                if not last:
                    raise TooFast
                passed = shapes[through[0][1]]
        rows = np.flatnonzero(state.efc_type[:state.nefc] == mujoco.mjtConstraint.mjCNSTR_EQUALITY)
        for row in rows:
            drive[i + 1, ties.index(state.efc_id[row])] = state.efc_force[row]
        for n, name in enumerate(motored):
            k = names.index(name)
            motor = script.motors[name]
            got = applied[n] - (0 if held_back[n] else motor.slope * (state.qvel[dofs[k]] - before[n]))  # with its end speed
            torque[i + 1, n] = max(-motor.top, min(motor.top, got))
        if names:
            mujoco.mj_rnePostConstraint(model, state)
            turn = state.xmat[moving].reshape(-1, 3, 3)
            # a slide's point goes along with it
            anchor = state.xanchor[joint_ids] + state.xaxis[joint_ids] * np.where(slides, q[i], 0)[:, None]
            arm = state.subtree_com[model.body_rootid[moving]] - anchor
            through = state.cfrc_int[moving]
            # into the frame of the carried part, which is the model's as built
            force[i + 1] = np.einsum("nji,nj->ni", turn, through[:, 3:])
            moment[i + 1] = np.einsum("nji,nj->ni", turn, through[:, :3] + np.cross(arm, through[:, 3:]))
            if keep:
                felt["turning"][i + 1] = np.einsum("nji,nj->ni", turn, state.cvel[moving, :3])
                for n, body in enumerate(moving):
                    # with gravity in it, as an accelerometer reads it: what the mass feels is the opposite
                    mujoco.mj_objectAcceleration(model, state, mujoco.mjtObj.mjOBJ_BODY, body, six, 0)
                    felt["pull"][i + 1, n], felt["speeding"][i + 1, n] = -(six[3:] @ turn[n]) / G, six[:3] @ turn[n]
        totals = {}
        for c in range(state.ncon):
            touch = state.contact[c]
            mujoco.mj_contactForce(model, state, c, six)
            pair = tuple(sorted(shapes[g] for g in touch.geom))
            totals[pair] = totals.get(pair, 0) + float(np.linalg.norm(six[:3]))
        for pair, total in totals.items():
            if total > contacts.get(pair, (0, 0))[0]:
                contacts[pair] = total, t
        if i % max(1, count // 8) == 0:
            send({"progress": round(0.2 + 0.8 * i / count, 3)})
    return SimpleNamespace(step=step, names=names, motored=motored, q=q, speed=speed, torque=torque, force=force,
                           moment=moment, frames=frames, poses=poses, contacts=contacts, state=state, free=free,
                           follows=follows, drive=drive, passed=passed, **felt)


def rounded(value, digits=3):
    """Three digits: a reader pays for each."""
    if isinstance(value, dict):
        return {k: rounded(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [rounded(v, digits) for v in value]
    if isinstance(value, (bool, str, np.bool_)) or value is None:
        return bool(value) if isinstance(value, np.bool_) else value
    value = float(f"{float(value):.{digits}g}")
    return int(value) if value == int(value) else value


def summary(machine, run):
    script, step = machine.script, run.step
    joints, energy = {}, 0.0

    def peak(values):
        """[the largest, when]"""
        i = int(np.argmax(np.abs(values) if values.ndim == 1 else np.linalg.norm(values, axis=1)))
        return [values[i], i * step]

    for k, name in enumerate(run.names):
        unit = machine.unit(name)
        value, rate = run.q[:, k] / unit, run.speed[:, k] / unit
        found = joints[name] = {"end": value[-1], "speed": abs(peak(rate)[0]), "force": peak(run.force[:, k]),
                                "moment": peak(run.moment[:, k])}
        if name in run.follows:
            drive = run.drive[:, run.follows.index(name)]
            found["drive"] = [abs(peak(drive)[0]), peak(drive)[1]]
        if name not in run.motored:
            continue
        torque = run.torque[:, run.motored.index(name)]
        power = torque * run.speed[:, k]
        energy += power.clip(0).sum() * step / script.motors[name].efficiency
        found["torque"] = [abs(peak(torque)[0]), peak(torque)[1]]
        found["power"] = np.abs(power).max()
        found["stall"] = np.abs(torque).max() / script.motors[name].stall
        goals = sorted(script.goals.get(name, []), key=lambda g: g[0])
        reports = []
        for n, (at, target, _, _) in enumerate(goals):
            until = goals[n + 1][0] if n + 1 < len(goals) else math.inf
            start = round(at / step)
            window = value[start:len(value) if until == math.inf else round(until / step)]
            if not len(window):
                continue
            move = target - window[0]
            out = np.flatnonzero(np.abs(window - target) > max(0.02 * abs(move), 0.1))
            settled = "never" if len(out) and out[-1] == len(window) - 1 else (out[-1] + 1 if len(out) else 0) * step
            reports.append({"target": target, "settled": settled,
                            "overshoot": max(0, ((window - target) * np.sign(move)).max())})
        if reports:
            found["goals"] = reports
    result = {"joints": joints, "energy_J": energy}
    contacts = sorted(run.contacts.items(), key=lambda c: -c[1][0])[:5]
    if contacts:
        result["contacts"] = [{"a": a, "b": b, "force": f, "t": t} for (a, b), (f, t) in contacts]
    loose = {}
    for key, (body, _) in run.free.items():
        dof = machine.model.body_dofadr[body]
        rate = run.state.qvel[dof:dof + 6]
        center = machine.center(key[1]) if key[0] == "free" else machine.origin[key]
        end = run.poses[key][-1]
        loose[key[1] if key[0] == "free" else "base"] = {
            "at": end[:3, :3] @ (center * 1000) + end[:3, 3],
            "moving": bool(np.linalg.norm(rate[:3]) > 0.005 or np.linalg.norm(rate[3:]) > 0.1)}
    if loose:
        result["loose"] = loose
    seconds = (len(run.q) - 1) * step
    notes = [f"The goal of {name} at {at:g} s starts after the run ends at {seconds:g} s, so it does nothing."
             for name, goals in script.goals.items() for at, *_ in goals if at >= seconds]
    if run.passed:
        notes.append(f"A loose part moved more than half the thickness of {run.passed} in one step of "
                     f"{step * 1000:g} ms, so it may have passed through it.")
    if run.follows:
        notes.append("The sideways force of gear teeth or a belt on a bearing is not in force and moment: "
                     "it depends on a pitch radius, which follows does not say.")
    result = rounded(result)
    if notes:
        result["notes"] = notes
    return result


def turned(vectors, axis, angle):
    """The vectors turned about the axis by an angle in rad, or each by its own."""
    angle = np.expand_dims(angle, -1)
    return (np.cos(angle) * vectors + np.sin(angle) * np.cross(axis, vectors)
            + (1 - np.cos(angle)) * np.expand_dims(vectors @ axis, -1) * axis)


def loads(machine, run):
    """{joint: {"moment": instant, "force": instant}}: what goes through a joint when the most does, and through those that
    strength.from_run reads with it: the joints that it carries, and for one on the fixed frame the others there.

    All of it is the mean over MEAN around that instant, and `raw` is how many times higher the peak of a single step is.
    Teeth or a belt push the part that the joint moves, and not the one that holds it. For a joint on the fixed frame,
    "frame" has the instants at which the most goes into the frame, where those are others.
    `size` is that most, in N·m or N. The moment in it is about the point of the joint's line closest to what the joint
    moves: the joint's own point may be anywhere on that line, where a steady weight would hide the rest.
    `weight` is [kg, x, y, z] of everything that the joint moves, in the axes and the place of the carried part as built,
    with what is on further joints where it stands then. What hangs on a hinge that turns freely counts at the height of its
    axis: it does not steady the part that holds it.
    """
    names, joints = run.names, [machine.script.joints[n] for n in run.names]
    axes, units = [np.array(j["direction"]) for j in joints], [machine.unit(n) for n in names]
    # the forces of a step belong to where the joints stood before it
    value, steps = run.q[:-1], np.arange(len(run.q) - 1)
    angle = value * [j["kind"] == "hinge" for j in joints]
    drive = np.zeros_like(value)  # what the ties of follows give each joint, along its axis
    for name, got in zip(run.follows, run.drive[1:].T):
        n, (driver, ratio) = names.index(name), machine.script.joints[name]["follows"]
        d = names.index(driver)
        drive[:, n] += got
        drive[:, d] -= got * ratio * units[n] / units[d]
    moved = {name: np.zeros(4) for name in names}  # [kg, x, y, z] in m as built, also through other joints
    for name in names:
        body, above = machine.bodies["joint", name], name
        kg, center = machine.model.body_mass[body], machine.model.body_ipos[body] + machine.origin["joint", name]
        while above:
            moved[above] += kg * np.array([1, *center])
            above = machine.script.joints[above]["on"]
    along = [(moved[n][1:] / moved[n][0] - np.array(j["point"]) / 1000) @ axis for n, j, axis in zip(names, joints, axes)]

    def held(n, what, span=slice(None)):
        """In the axes of the part that holds the joint: a steady push is steady there, however fast the joint spins."""
        return turned(getattr(run, what)[1:][span, n], axes[n], angle[span, n])

    pose = mujoco.MjData(machine.model)
    places = [machine.model.joint(name).qposadr[0] for name in names]

    def mean(n, what, span):
        """In the axes of the part that the joint moves."""
        return turned(held(n, what, span).mean(0), axes[n], -angle[span, n].mean())

    def acting(n, span):
        """Where the weight of all that joint n moves acts in the pose, in m."""
        model, body, joint = machine.model, machine.bodies["joint", names[n]], machine.model.joint(names[n]).id
        at = model.body_mass[body] * pose.xipos[body]
        for k, other in enumerate(joints):
            if other["on"] == names[n]:
                at = at + moved[names[k]][0] * acting(k, span)
        at = at / moved[names[n]][0]
        if joints[n]["kind"] == "hinge" and not joints[n]["follows"] and names[n] not in run.motored:
            arm, pull = pose.xanchor[joint] - at, pose.xmat[body].reshape(3, 3) @ mean(n, "force", span)
            arm = arm - (arm @ pose.xaxis[joint]) * pose.xaxis[joint]
            # only up along the force: what stands on the hinge, or lies level on a stop, still acts at its center
            at = at + max(arm @ pull, 0) / max(pull @ pull, 1e-12) * pull
        return at

    def weight(n, span):
        body = machine.bodies["joint", names[n]]
        pose.qpos[places] = value[span].mean(0)
        mujoco.mj_kinematics(machine.model, pose)
        center = (acting(n, span) - pose.xpos[body]) @ pose.xmat[body].reshape(3, 3)
        return [moved[names[n]][0], *(center + machine.origin["joint", names[n]]) * 1000]

    def means(n, span):
        at = value[span, n].mean() / units[n]
        return {"value": math.remainder(at, 360) if joints[n]["kind"] == "hinge" else at,  # many turns take up the digits
                **{what: mean(n, what, span) for what in ("force", "moment")},
                "drive": drive[span, n].mean(), "weight": weight(n, span)}

    half, found = round(MEAN / 2 / run.step), {}
    low, high = np.maximum(steps - half, 0), np.minimum(steps + half + 1, len(steps))

    def peaks(k, frame):
        """{"moment": (step, raw, size), "force": ...}: the largest means through joint k, or into the `frame`."""
        most, sizes = {}, {}
        for what, kind in (("moment", "hinge"), ("force", "slide")):
            through = getattr(run, what)[1:, k] - drive[:, k, None] * axes[k] * (frame and joints[k]["kind"] == kind)
            if what == "moment":
                through = through - along[k] * np.cross(axes[k], run.force[1:, k])
            total = np.vstack([np.zeros(3), turned(through, axes[k], angle[:, k]).cumsum(0)])
            sizes[what] = np.linalg.norm(total[high] - total[low], axis=1) / (high - low)
            i = int(np.argmax(sizes[what]))
            size = sizes[what][i]
            most[what] = i, np.linalg.norm(through, axis=1).max() / size if size > 1e-9 else 1, size
        if most["moment"][2] < NO_ARM * most["force"][2]:
            i, raw, _ = most["force"]
            most["moment"] = i, raw, sizes["moment"][i]
        return most

    for k, name in enumerate(names):
        body = machine.bodies["joint", name]
        read = [n for n, j in enumerate(joints) if n == k or j["on"] == name or not (j["on"] or joints[k]["on"])]

        def instant(i, raw, size):
            span = slice(low[i], high[i])
            return {"t": i * run.step, "raw": raw, "size": size,
                    "center": (machine.model.body_ipos[body] + machine.origin["joint", name]) * 1000,
                    **{key: getattr(run, key)[1:][span, k].mean(0) for key in ("pull", "turning", "speeding")},
                    "joints": {names[n]: means(n, span) for n in read}}

        whole = peaks(k, False)
        found[name] = {what: instant(*peak) for what, peak in whole.items()}
        if not joints[k]["on"]:
            frame = {what: instant(*peak) for what, peak in peaks(k, True).items() if peak != whole[what]}
            found[name].update({"frame": frame} if frame else {})
    return rounded(found, 6)


def described_error(error):
    """One plain sentence, with the line of the code that failed."""
    line = None
    if isinstance(error, SyntaxError) and error.filename == "<code>":
        line = error.lineno
    else:
        mine = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == "<code>"]
        line = mine[-1] if mine else None
    message = str(error) if type(error) in (ValueError, BlewUp) else f"{type(error).__name__}: {error}"
    return f"Line {line}: {message}" if line and type(error) is not BlewUp else message


def answer(job):
    seconds = positive(job.get("seconds", 3), "seconds")
    if seconds > 120:
        raise ValueError("Simulate at most 120 seconds at a time.")
    with np.load(job["bodies"]) as data:
        data = dict(data)
    described = json.loads(str(data["described"]))
    folder = job.get("folder")
    before = set(sys.modules)
    if folder:
        sys.path.insert(0, folder)
    control, printed = None, io.StringIO()
    try:
        for step in STEPS:
            last = step == STEPS[-1]
            script = Script(described["parts"], described["joints"])
            printed.seek(0)
            printed.truncate()
            with contextlib.redirect_stdout(printed):
                names = script.names()
                exec(compile(job["code"], "<code>", "exec"), names)
                control = names.get("control")
                machine = Machine(data, described, script, step)
                try:
                    run = simulate(machine, control, seconds, last, job.get("loads"))
                    break
                except TooFast:
                    continue
                except BlewUp:
                    if step <= STEPS[1]:
                        raise
        out = {"seconds": seconds, "fps": FPS,
               "joints": {n: np.round(run.q[run.frames, k] / machine.unit(n), 4).tolist()
                          for k, n in enumerate(run.names)},
               "free": {key[1]: [np.round(m.T.ravel(), 6).tolist() for m in found]
                        for key, found in run.poses.items() if key[0] == "free"},
               "base": [np.round(m.T.ravel(), 6).tolist() for m in run.poses[("base",)]] if script.standing else None,
               "torque": {n: np.round(run.torque[run.frames, k], 4).tolist() for k, n in enumerate(run.motored)}}
        with open(job["out"], "w", encoding="utf-8") as f:
            json.dump(out, f, allow_nan=False)
        kept = {"loads": loads(machine, run), "standing": script.standing,
                "gravity": rounded(script.pull / 1000 / G, 6)} if job.get("loads") else {}
        return {"summary": summary(machine, run), "output": printed.getvalue()[-20_000:], **kept}
    except (Exception, SystemExit, KeyboardInterrupt) as e:  # the code's sys.exit() must not end the solver
        return {"error": described_error(e), "output": printed.getvalue()[-20_000:]}
    finally:
        if folder:
            sys.path.remove(folder)
            # the next job reads the files again
            for name in set(sys.modules) - before:
                if str(getattr(sys.modules[name], "__file__", "")).startswith(os.path.abspath(folder)):
                    del sys.modules[name]


def main():
    mujoco.set_mju_user_warning(lambda message: None)  # counted after each step instead, and no log file
    coacd.set_log_level("off")
    send({"ready": os.getpid()})
    for line in JOBS:
        try:
            reply = answer(json.loads(line))
        except Exception as e:
            failed = f"The simulation failed ({type(e).__name__}: {e})."
            reply = {"error": str(e) if isinstance(e, ValueError) else failed}
        send(reply)


if __name__ == "__main__":
    main()
