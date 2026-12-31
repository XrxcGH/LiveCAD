"""Joints: which there are, how they place the parts, and what collides on the way."""
import hashlib
import math
import time

import numpy as np

from cad_fit import TOUCH, candidates, exact_common, solid, thick_pieces
from cad_mesh import placement


class Joints:
    """The joints of a model, each {"name", "kind", "ref", "point", "direction", "limits", "on", "follows"}.

    Point and direction are in the coordinates of the whole model as it was built.
    """

    def __init__(self, listed, parts):
        self.all = {j["name"]: j for j in listed}
        self.body = {ref: part.get("joint") for ref, part in parts.items()}  # the joint that moves each part, or None

    def check(self, pose):
        for name, value in pose.items():
            joint = self.all.get(name)
            if joint is None:
                raise ValueError(f"There is no joint {name}. The joints: {', '.join(self.all) or 'none'}.")
            if joint["follows"]:
                raise ValueError(f"{name} follows {joint['follows'][0]}: move that one.")
            if joint["limits"] and not joint["limits"][0] - 1e-9 <= value <= joint["limits"][1] + 1e-9:
                raise ValueError(f"{name} goes from {joint['limits'][0]:g} to {joint['limits'][1]:g}, not to {value:g}.")

    def value(self, name, pose):
        j = self.all[name]
        return j["follows"][1] * self.value(j["follows"][0], pose) if j["follows"] else float(pose.get(name, 0))

    def chain(self, name):
        """This joint and all that carry it, the innermost first."""
        while name:
            yield name
            name = self.all[name]["on"]

    def matrix(self, name, pose):
        """Where a part of this joint goes: multiply its place, as built, from the left."""
        total = np.eye(4)
        for step in self.chain(name):
            total = moved(self.all[step], self.value(step, pose)) @ total
        return total


def moved(joint, value):
    """The motion of one joint as a matrix."""
    m, d = np.eye(4), np.array(joint["direction"], float)
    if joint["kind"] == "slide":
        m[:3, 3] = value * d
        return m
    p, a = np.array(joint["point"], float), math.radians(value)
    k = np.array([[0, -d[2], d[1]], [d[2], 0, -d[0]], [-d[1], d[0], 0]])
    m[:3, :3] = np.eye(3) + math.sin(a) * k + (1 - math.cos(a)) * (k @ k)  # Rodrigues
    m[:3, 3] = p - m[:3, :3] @ p
    return m


def joints_of(nodes):
    """The joints of a tree, given as [(ref, joint, global location matrix)] from the root down; what they name is resolved."""
    found = []
    for ref, joint, place in nodes:
        name, n = joint["name"], 1
        while any(j["name"] == name for j in found):
            n += 1
            name = f"{joint['name']}~{n}"
        turn = np.array(place, float)
        found.append({**joint, "name": name, "ref": ref, "given": joint["name"],
                      "point": (turn[:3, :3] @ joint["point"] + turn[:3, 3]).tolist(),
                      "direction": (turn[:3, :3] @ joint["direction"]).tolist()})

    def closest(wanted, near, what):
        """The joint of that name with the longest way in common with `near`."""
        same = lambda ref: next((i for i, (a, b) in enumerate(zip(ref.split("/"), near["ref"].split("/"))) if a != b), 99)
        named = [j for j in found if wanted in (j["given"], j["name"]) and j is not near]
        if not named:
            raise ValueError(f"The joint {near['name']} {what} {wanted}, and there is no joint of that name.")
        return max(named, key=lambda j: same(j["ref"]))["name"]

    for j in found:
        above = [k for k in found if j["ref"].startswith(k["ref"] + "/")]
        j["on"] = closest(j["on"], j, "is carried by") if j["on"] else above[-1]["name"] if above else None
        if j["follows"]:
            j["follows"] = [closest(j["follows"][0], j, "follows"), j["follows"][1]]
    by_name = {j["name"]: j for j in found}
    for j in found:
        for what, step in (("carried by", lambda k: k["on"]), ("following", lambda k: k["follows"] and k["follows"][0])):
            seen, k = set(), j["name"]
            while k:
                if k in seen:
                    raise ValueError(f"The joint {j['name']} ends up {what} itself.")
                seen.add(k)
                k = step(by_name[k])
        del j["given"]
    return found


SAMPLES = 72  # poses at which boxes are compared; between them they are widened by how far a part can get
MOVE = 1.0  # mm: parts in contact are looked at again after this much motion
LOOKS = 120  # at most for one pair in contact
FAR = 20.0  # mm: gaps are measured up to here
LAST = {}  # (folder, build) -> the pairs to look at


class Pair:
    """Two parts that move against each other when one joint moves."""

    def __init__(self, joint, x, y, speed, spans, places):
        self.joint, self.x, self.y, self.speed, self.spans, self.places = joint, x, y, speed, spans, places

    def between(self, value):
        """Where y is from x."""
        a, b = (place(value) for place in self.places)
        return np.linalg.inv(a) @ b

    def key(self, build):
        poses = [np.rint(self.between(v) * 1e4).astype(np.int64).tobytes() for span in self.spans for v in (*span, 0, sum(span) / 3)]
        stamp = hashlib.blake2b(b"".join(poses) + repr((self.spans, round(self.speed, 4))).encode(), digest_size=12).hexdigest()
        return f"motion1:{build.parts[self.x]['mesh']}:{build.parts[self.y]['mesh']}:{stamp}"


def leaders(joints, name, joint):
    """[(joint of the chain, its ratio to `joint`)] for those that move when `joint` does, the innermost first."""
    found = []
    for step in joints.chain(name):
        ratio, k = 1.0, step
        while joints.all[k]["follows"]:
            ratio *= joints.all[k]["follows"][1]
            k = joints.all[k]["follows"][0]
        found.append((step, ratio if k == joint else 0.0))
    return found


def pairs_of(build, joints):
    """Every pair whose boxes come near each other somewhere on the way of a joint."""
    refs = list(build.parts)
    homes = np.array([np.reshape(build.parts[r]["matrix"] or np.eye(4).ravel(), (4, 4)).T for r in refs], float)
    boxes = np.array([build.parts[r]["bbox"] for r in refs], float)
    corners = np.array([[(b[i][0], b[j][1], b[k][2]) for i in (0, 1) for j in (0, 1) for k in (0, 1)] for b in boxes])
    body = [joints.body[r] for r in refs]
    units = [build.parts[r].get("unit") or r for r in refs]
    found = []
    for name, joint in joints.all.items():
        limits = joint["limits"] or ([-180, 180] if joint["kind"] == "hinge" else None)
        if joint["follows"] or not limits:
            continue
        chains = {b: leaders(joints, b, name) if b else [] for b in set(body)}
        moving = {b: [s for s in chain if s[1]] for b, chain in chains.items()}
        if not any(moving.values()):
            continue
        values = np.linspace(*limits, SAMPLES)
        spread = values[1] - values[0]

        def speeds(i):
            """How fast each joint of its chain can move part i at most, in mm per unit of `name`."""
            out, reach = {}, 0.0
            for step, ratio in moving[body[i]]:
                k = joints.all[step]
                if k["kind"] == "slide":
                    out[step] = abs(ratio)
                    reach += abs(ratio) * (limits[1] - limits[0])
                else:
                    arm = np.linalg.norm(np.cross(corners[i] - k["point"], k["direction"]), axis=1).max() + reach
                    out[step] = abs(ratio) * arm * math.pi / 180
                    reach += 2 * arm
            return out

        fast = [speeds(i) if moving[b] else {} for i, b in enumerate(body)]
        pad = np.array([sum(f.values()) for f in fast]) * spread / 2 + 0.1
        near = {}
        for n, value in enumerate(values):
            at = {b: joints.matrix(b, {name: value}) if b else np.eye(4) for b in chains}
            turn = np.array([at[b] for b in body])
            now = np.einsum("nij,nkj->nki", turn[:, :3, :3], corners) + turn[:, None, :3, 3]
            for i, j in zip(*candidates(now.min(axis=1) - pad[:, None], now.max(axis=1) + pad[:, None])):
                if body[i] != body[j] and units[i] != units[j]:
                    near.setdefault((min(i, j), max(i, j)), []).append(n)
        for (i, j), steps in near.items():
            shared = {s for s, _ in chains[body[i]]} & {s for s, _ in chains[body[j]]}  # what carries both does not count
            speed = sum(v for f in (fast[i], fast[j]) for s, v in f.items() if s not in shared)
            if not speed:
                continue
            spans, first = [], steps[0]
            for a, b in zip(steps, [*steps[1:], None]):
                if b != a + 1:
                    spans.append((max(limits[0], values[first] - spread / 2), min(limits[1], values[a] + spread / 2)))
                    first = b
            place = lambda n, name=name: lambda value: (joints.matrix(body[n], {name: value}) if body[n] else np.eye(4)) @ homes[n]
            found.append(Pair(name, refs[i], refs[j], speed, spans, (place(i), place(j))))
    return found


def collide(build, pair):
    """[from, to, worst value, volume there] where the two cut into each other, or None."""
    a, b = solid(build, pair.x), solid(build, pair.y)
    if a.manifold is None or b.manifold is None:
        return None

    def cut(value):
        moved_b = b.manifold.transform(pair.between(value)[:3])
        gap = a.manifold.min_gap(moved_b, FAR)
        if gap > TOUCH + a.dev + b.dev:
            return gap, 0.0
        common = a.manifold ^ moved_b
        return 0.0, sum(v for v, _, _ in thick_pieces(common, a, b)) if not common.is_empty() else 0.0

    if any(low <= 0 <= high for low, high in pair.spans) and cut(0.0)[1]:
        return None  # it does so as built, which the overlaps say
    hits = []
    for low, high in pair.spans:
        least = max(MOVE / pair.speed, (high - low) / LOOKS)
        value = low
        while True:
            gap, volume = cut(value)
            if volume:
                hits.append((value, volume))
            if value >= high:
                break
            value = min(high, value + max(least, (gap - a.dev - b.dev) / pair.speed))
    if not hits:
        return None
    worst, volume = max(hits, key=lambda h: h[1])
    x, y = (build.raw(ref).Moved(placement(place(worst).T.ravel().tolist())) for ref, place in zip((pair.x, pair.y), pair.places))
    exact = exact_common(x, y)
    if exact is not None:  # else the meshes are all there is
        volume = sum(v for _, v, _ in exact)
        if not volume:
            return None
    return [hits[0][0], hits[-1][0], worst, volume]


def sweep(build, kept, seconds):
    """{"motion": [...], "left": n}: what collides while each joint goes through its range, the others as built."""
    if not build.joints.all:
        return {"motion": [], "left": 0}
    end = time.monotonic() + seconds
    where = build.data, build.number
    if where not in LAST:
        LAST.clear()
        LAST[where] = [(p, p.key(build)) for p in pairs_of(build, build.joints)]
    found, left, done = [], 0, 0
    for pair, key in LAST[where]:
        if key not in kept:
            if done and time.monotonic() >= end:
                left += 1
                continue
            kept[key] = collide(build, pair)
            done += 1
        if kept[key]:
            low, high, worst, volume = kept[key]
            found.append({"joint": pair.joint, "kind": build.joints.all[pair.joint]["kind"], "a": pair.x, "b": pair.y, "from": low, "to": high, "worst": worst, "volume": volume})
    return {"motion": sorted(found, key=lambda f: -f["volume"]), "left": left}
