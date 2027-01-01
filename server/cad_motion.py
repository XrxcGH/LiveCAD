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


def closest(joints, wanted, ref):
    """Of the joints of that name, the one with the longest way in common with `ref`, or None."""
    same = lambda other: next((i for i, (a, b) in enumerate(zip(other.split("/"), ref.split("/"))) if a != b), 99)
    return max((j for j in joints if wanted in (j["given"], j["name"])), key=lambda j: same(j["ref"]), default=None)


def joints_of(nodes, required=()):
    """The joints of a tree, given as [(ref, joint, global location matrix)] from the root down; what they name is resolved.

    Each of `required` with a `pose` gets `at`, the same with the names of the joints that it means: a copy has its own.
    A name with a number is one joint of the whole model. It is noted in `numbered`, as copies cannot mean it each."""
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

    def other(wanted, near, what):
        named = closest([j for j in found if j is not near], wanted, near["ref"])
        if named is None:
            raise ValueError(f"The joint {near['name']} {what} {wanted}, and there is no joint of that name.")
        return named["name"]

    for j in found:
        above = [k for k in found if j["ref"].startswith(k["ref"] + "/")]
        j["on"] = other(j["on"], j, "is carried by") if j["on"] else above[-1]["name"] if above else None
        if j["follows"]:
            j["follows"] = [other(j["follows"][0], j, "follows"), j["follows"][1]]
    for one in required:
        if pose := one.get("pose"):
            means = {name: closest(found, name, one["ref"]) for name in pose}
            one["numbered"] = next((name for name, j in means.items() if j and name != j["given"]), None)
            # each name by itself; one with a number is its own joint, and comes last so that it wins over a plain one
            numbered = lambda name: bool(means[name]) and name != means[name]["given"]
            one["at"] = {j["name"] if (j := means[name]) else name: pose[name] for name in sorted(pose, key=numbered)}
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
BLIND = 9  # looks, after one that found the pair this near, in which the gap is not measured
FAR = 20.0  # mm: gaps are measured up to here
LAST = {}  # (folder, build) -> the pairs to look at


class Pair:
    """Two parts that move against each other when one joint moves."""

    def __init__(self, joint, x, y, speed, spans, places, own, rates):
        self.joint, self.x, self.y, self.speed, self.spans, self.places = joint, x, y, speed, spans, places
        self.own = own  # the joints that move x and not y, and those that move y and not x
        self.rates = rates  # how far each of those goes when `joint` goes by 1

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
    units = [p.get("drawn") or (r if p.get("kit") else p.get("unit") or r) for r in refs for p in [build.parts[r]]]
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
            steps_ = [[s for s in moving[body[n]] if s[0] not in shared] for n in (i, j)]
            own, rates = [[joints.all[s] for s, _ in part] for part in steps_], [[ratio for _, ratio in part] for part in steps_]
            place = lambda n, name=name: lambda value: (joints.matrix(body[n], {name: value}) if body[n] else np.eye(4)) @ homes[n]
            found.append(Pair(name, refs[i], refs[j], speed, spans, (place(i), place(j)), own, rates))
    return found


def turned(build, ref, point, axis):
    """The points of a part, seen along an axis: [x, y, height], the axis at 0, 0."""
    points, matrix = solid(build, ref).points, build.parts[ref]["matrix"]
    if matrix:
        home = np.reshape(matrix, (4, 4)).T
        points = points @ home[:3, :3].T + home[:3, 3]
    first = np.linalg.svd(axis[None])[2][1]
    return (points - point) @ np.stack([first, np.cross(axis, first), axis], axis=1)


def repeats(points):
    """How often a shape comes to lie on itself in one turn about its height axis, from its points."""
    radius = np.hypot(points[:, 0], points[:, 1])
    rim = points[(radius > radius.max() - 0.01) & (np.abs(points[:, 2] - points[radius.argmax(), 2]) < 0.01)]
    count = len(np.unique(np.round(rim[:, :2], 2), axis=0))
    cell = 0.02
    keys_ = lambda p: (np.floor(p / cell).astype(np.int64) + 2**20) @ np.array([1, 2**21, 2**42])
    # each point also in the cells next to it, so that rounding cannot part two that are the same
    known = np.unique([keys_(points + np.array(s) * cell / 4) for s in np.ndindex(2, 2, 2)] +
                      [keys_(points - np.array(s) * cell / 4) for s in np.ndindex(2, 2, 2)])
    for n in range(count, 1, -1):
        if count % n == 0:
            c, s = math.cos(2 * math.pi / n), math.sin(2 * math.pi / n)
            if np.isin(keys_(points @ np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])), known).all():
                return n
    return 1


def outside(build, ref, shape, radius, least):
    """The points of a part from a radius on, with the inner ends of the walls that reach there: a wide foot counts."""
    triangles, out = solid(build, ref).index.reshape(-1, 3), radius > least
    walls = triangles[out[triangles].any(axis=1) & (np.ptp(shape[triangles, 2], axis=1) > 0.01)]
    out[walls] = True
    return shape[out]


def period(build, pair):
    """After how much of the joint's way two gears in mesh stand as before, tooth for tooth; None if they never do."""
    first, second = pair.own
    if len(first) != 1 or len(second) != 1 or first[0]["kind"] != "hinge" or second[0]["kind"] != "hinge":
        return None
    axis, between = np.array(first[0]["direction"], float), np.subtract(second[0]["point"], first[0]["point"])
    if abs(axis @ second[0]["direction"]) < 1 - 1e-9:
        return None
    distance = np.linalg.norm(between - axis * (between @ axis))
    shapes = [turned(build, ref, np.array(j["point"], float), axis) for ref, j in ((pair.x, first[0]), (pair.y, second[0]))]
    radii = [np.hypot(s[:, 0], s[:, 1]) for s in shapes]
    margin = 1 + solid(build, pair.x).dev + solid(build, pair.y).dev
    # only what the other one can reach has to repeat: spokes and a keyway do not matter
    near = [outside(build, ref, s, r, distance - other.max() - margin)
            for ref, s, r, other in zip((pair.x, pair.y), shapes, radii, reversed(radii))]
    if not all(map(len, near)):
        return None
    turns = [repeats(s) * abs(rate[0]) / 360 for s, rate in zip(near, pair.rates)]
    for k in range(1, 13):
        way = k / turns[0]
        if abs(way * turns[1] - round(way * turns[1])) < 1e-6 and round(way * turns[1]):
            return way
    return None


CELLS = 600


def around(build, ref, point, axis, uneven=False):
    """[least radius, most, least height, most] of each triangle of a part around an axis.

    With `uneven`, only of the triangles that a turn about the axis takes elsewhere: not those of surfaces of
    revolution about it, whose normals all meet the axis.
    """
    part, one, home = build.parts[ref], solid(build, ref), np.eye(4)
    if part["matrix"]:
        home = np.reshape(part["matrix"], (4, 4)).T
    across = np.linalg.svd(axis[None])[2][1:]  # two directions square to it
    points = one.points @ home[:3, :3].T + home[:3, 3] - point
    height, flat = points @ axis, points @ across.T
    radius = np.linalg.norm(flat, axis=1)
    corners, keep = one.index.reshape(-1, 3), np.ones(len(one.index) // 3, bool)
    for f in build.header(ref)["faces"] if uneven else []:
        used = one.index[f["start"]:f["start"] + f["count"]]
        if not len(used):
            continue
        even = np.abs(np.cross(one.normals[used] @ home[:3, :3].T, points[used]) @ axis).max() < 1e-3
        keep[f["start"] // 3:(f["start"] + f["count"]) // 3] = not even
    corners = corners[keep]
    if not len(corners):
        return np.zeros((0, 4))
    p, r, h = flat[corners], radius[corners], height[corners]
    along = np.roll(p, -1, axis=1) - p
    t = np.clip(-(p * along).sum(2) / np.maximum((along * along).sum(2), 1e-12), 0, 1)
    least = np.linalg.norm(p + t[..., None] * along, axis=2).min(1)
    side = p[..., 0] * along[..., 1] - p[..., 1] * along[..., 0]
    least[(side > 0).all(1) | (side < 0).all(1)] = 0  # the axis goes through it
    return np.stack([least, r.max(1), h.min(1), h.max(1)], axis=1)


def harmless(build, pair):
    """Can this turn change nothing, whatever the angle? Then no pose has to be looked at.

    When one part turns about an axis, how much the two share can only change at a radius and height that uneven
    surfaces of both reach. When both turn, about parallel axes, they stay apart if their radii never add up to the distance.
    """
    first, second = pair.own
    if len(first) > 1 or len(second) > 1 or any(j["kind"] != "hinge" for j in first + second):
        return False
    margin = TOUCH + solid(build, pair.x).dev + solid(build, pair.y).dev
    hinge = (first or second)[0]
    point, axis = np.array(hinge["point"], float), np.array(hinge["direction"], float)
    if first and second:
        other = np.array(second[0]["point"], float)
        if abs(axis @ second[0]["direction"]) < 1 - 1e-9:
            return False
        between = other - point
        x, y = around(build, pair.x, point, axis), around(build, pair.y, other, axis)
        y[:, 2:] += between @ axis
        low, high = max(x[:, 2].min(), y[:, 2].min()) - margin, min(x[:, 3].max(), y[:, 3].max()) + margin
        distance = np.linalg.norm(between - axis * (between @ axis))
        step = (high - low) / CELLS
        for h in np.arange(low, high, step) if step > 0 else []:
            reach = [t[(t[:, 2] < h + step + margin) & (t[:, 3] > h), 1].max(initial=-math.inf) for t in (x, y)]
            if sum(reach) + margin > distance:
                return False
        return True
    x, y = around(build, pair.x, point, axis, True), around(build, pair.y, point, axis, True)
    if not len(x) or not len(y):
        return True
    x += np.array([-1, 1, -1, 1]) * margin
    low = np.maximum(x[:, [0, 2]].min(0), y[:, [0, 2]].min(0))
    high = np.minimum(x[:, [1, 3]].max(0), y[:, [1, 3]].max(0))
    if (high <= low).any():
        return True
    step, reached = (high - low) / CELLS, []
    for spans in (x, y):
        a = np.clip(np.floor((spans[:, [0, 2]] - low) / step), 0, CELLS).astype(int)
        b = np.clip(np.floor((spans[:, [1, 3]] - low) / step) + 1, 0, CELLS).astype(int)
        count = np.zeros((CELLS + 1, CELLS + 1), int)
        for i, j, sign in ((a, a, 1), (b, a, -1), (a, b, -1), (b, b, 1)):
            np.add.at(count, (i[:, 0], j[:, 1]), sign)
        reached.append(count.cumsum(0).cumsum(1)[:-1, :-1] > 0)
    return not (reached[0] & reached[1]).any()


def collide(build, pair):
    """[from, to, worst value, volume there] where the two cut into each other, or None; False when a mesh that is not closed hides it."""
    a, b = solid(build, pair.x), solid(build, pair.y)
    if a.manifold is None or b.manifold is None:
        return False
    if harmless(build, pair):
        return None

    def cut(value, far=FAR):
        """(gap, common volume). With `far` 0 the gap, which takes ten times as long, is not measured."""
        moved_b = b.manifold.transform(pair.between(value)[:3])
        gap = far and a.manifold.min_gap(moved_b, far)
        if gap > TOUCH + a.dev + b.dev:
            return gap, 0.0
        common = a.manifold ^ moved_b
        return 0.0, sum(v for v, _, _ in thick_pieces(common, a, b)) if not common.is_empty() else 0.0

    if any(low <= 0 <= high for low, high in pair.spans) and cut(0.0, 0)[1]:
        return None  # it does so as built, which the overlaps say
    def looked(spans):
        hits = []
        for low, high, looks in spans:
            least = max(min(MOVE / pair.speed, (high - low) / 12), (high - low) / looks)  # small teeth pass in less
            value, near = low, 2 * least * pair.speed + a.dev + b.dev
            far, blind = near, 0
            while True:
                # Looking far takes long between fine meshes, and only pays when there is nothing near.
                gap, volume = cut(value, 0 if blind else far)
                if blind:
                    blind -= 1
                else:
                    far = min(FAR, 2 * far) if gap >= far else max(near, 1.5 * gap)
                    blind = BLIND if gap - a.dev - b.dev <= least * pair.speed else 0
                if volume:
                    hits.append((value, volume))
                if value >= high:
                    break
                value = min(high, value + max(least, (gap - a.dev - b.dev) / pair.speed))
        return hits

    once = period(build, pair)
    whole = [(low, high, LOOKS) for low, high in pair.spans]
    # a quarter of the looks, where that is no coarser than all of them over the whole way
    short = [(low, low + once, LOOKS // 4) if once and high - low >= 4 * once else (low, high, looks) for low, high, looks in whole]
    hits = looked(short)
    if hits and short != whole:
        hits = looked(whole) or hits  # to say from where to where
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
    """{"motion": [...], "unclosed": {ref}, "left": n}: what collides while each joint goes through its range, the others as
    built, and the parts that were not looked at, because their mesh is not closed."""
    if not build.joints.all:
        return {"motion": [], "unclosed": set(), "left": 0}
    end = time.monotonic() + seconds
    where = build.data, build.number
    if where not in LAST:
        LAST.clear()
        LAST[where] = [(p, p.key(build)) for p in pairs_of(build, build.joints)]
    found, unclosed, left, done = [], set(), 0, 0
    for pair, key in LAST[where]:
        if key not in kept:
            if done and time.monotonic() >= end:
                left += 1
                continue
            kept[key] = collide(build, pair)
            done += 1
        if kept[key] is False:
            unclosed |= {ref for ref in (pair.x, pair.y) if solid(build, ref).manifold is None}
        elif kept[key]:
            low, high, worst, volume = kept[key]
            found.append({"joint": pair.joint, "kind": build.joints.all[pair.joint]["kind"], "a": pair.x, "b": pair.y, "from": low, "to": high, "worst": worst, "volume": volume})
    return {"motion": sorted(found, key=lambda f: -f["volume"]), "unclosed": unclosed, "left": left}
