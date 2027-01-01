"""Does each screw pass through, does something hold it, and does enough thread hold?

For the screws, nuts, and heat-set inserts of bd_warehouse, and round holes. A screw is looked at against each part
whose box meets its own: a hole along its shank is a clearance hole (wider than the screw) or a thread (narrower,
but not under the minor diameter less 5%). A hole that gives under half a thread holds nothing. What cannot be told
is counted as not checked, never guessed.

Only cylinders count as thread, so no countersink, drill point, or chamfer does. The length of a hole is from its
first to its last point, and that of a blind tap drill includes the room past the thread: only a `depth` on the
part's `drawing` thread says where the thread ends.
"""
import hashlib
import importlib.util
import json
import math
import os
import re
import time

import numpy as np

from cad_fit import candidates, cylinder, solid

PLAY = 0.02  # mm that meshing may move an axis or a length
OFF = 0.1  # mm that a screw may be beside its thread
SKEW = math.sin(math.radians(0.5))
LOOSE = ("Behind its thread the screw goes on into a clearance hole of a part that no checked screw joins to the part "
         "with the thread. Is it a relief hole? If that part is meant to be held, put the thread in it, or a nut behind it, "
         "and a clearance hole in the part under the head.")
MINOR = 1.082532  # basic minor diameter of an internal thread (ISO 68-1, and ASME B1.1): d less this times the pitch
TOO_NARROW = 0.95  # of the minor diameter: under this, no tap drill
HOLDS = 50  # % of a full thread: a wider hole holds nothing
MACHINING = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library", "machining.py")
HOLES, RULE = {}, []
OPEN = "a slot, a teardrop, or a hole that is open to one side"
MODELED = "a modeled thread"
LEVEL = "a hole as wide as the screw: plain, or tapped and drawn at the thread's diameter"
FOREIGN = "a nut or an insert that is not of bd_warehouse"
MISBUILT = "a nut or an insert whose shape is not as bd_warehouse builds it"
FACETED = "a hole without a round face, as in a mesh from an STL file"
# "Hex Nut", "locknut", "HexNut(M5-0.8)", "nut_1032", "Threaded insert"
NAMED = re.compile(r"(?i)(nut|insert)s?(?![a-z])")


def rule():
    """library/machining.py, read by its path: a person's own machining.py must not replace it."""
    if not RULE:
        spec = importlib.util.spec_from_file_location("_livecad_machining", MACHINING)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        RULE.append(module)
    return RULE[0]


def kind_of(material):
    """"steel", "aluminum", or "plastic" for a listed material, None for what the rule does not know."""
    import bd_materials
    try:
        known = bd_materials.resolve(material).material
    except (ValueError, TypeError, KeyError):  # the script's own material
        return None
    family = str(known.family)
    if family == "aluminum":
        return "aluminum"
    if family.endswith("steel") or family == "stainless":
        return "steel"
    return "plastic" if known.category == "plastic" and family not in ("rubber", "TPU") else None


def holes(build, ref):
    """(full, open): the round holes of a mesh as arrays (point, axis, radius, low, high), and those open to one side."""
    name = build.part(ref)["mesh"]
    if name not in HOLES:
        mesh, groups = solid(build, ref), []
        seen = np.empty((len(build.header(ref)["faces"]), 7))  # point, axis, radius of each group
        for face in build.header(ref)["faces"]:
            if face["type"] != "cylinder" or not face["count"]:
                continue
            found = cylinder(face, mesh.points, mesh.normals, mesh.index)
            if not found or not found[3]:
                continue
            a, axis, radius, _ = found
            points = mesh.points[mesh.index[face["start"]:face["start"] + face["count"]]].astype(float)
            near = np.flatnonzero(np.abs(seen[:len(groups), 6] - radius) < 0.01)
            if len(near):
                p, q = seen[near, :3], seen[near, 3:6]
                near = near[(np.linalg.norm(np.cross(q, axis), axis=1) < 1e-3)
                            & (np.linalg.norm(np.cross(a - p, q), axis=1) < 0.01)]
            if len(near):
                groups[near[0]][3].append(points)
            else:
                seen[len(groups)] = *a, *axis, radius
                groups.append((a, axis, radius, [points]))
        made = [], []
        for a, axis, radius, faces in groups:
            side = np.cross(axis, (1, 0, 0) if abs(axis[0]) < 0.9 else (0, 1, 0))
            side /= np.linalg.norm(side)
            runs = []  # faces that meet along the axis are one hole
            for low, high, points in sorted(((((p - a) @ axis).min(), ((p - a) @ axis).max(), p) for p in faces),
                                            key=lambda run: run[0]):
                if runs and low <= runs[-1][1] + 0.01:
                    runs[-1][1] = max(runs[-1][1], high)
                    runs[-1][2].append(points)
                else:
                    runs.append([low, high, [points]])
            for low, high, points in runs:
                out = np.concatenate(points) - a
                angles = np.sort(np.arctan2(out @ np.cross(axis, side), out @ side))
                covered = 360 - math.degrees(np.diff(angles, append=angles[0] + 2 * math.pi).max())
                if covered >= 150:  # less is the rounding of a corner
                    made[covered < 300].append((a, axis, radius, low, high))
        if len(HOLES) >= 4000:
            HOLES.clear()
        HOLES[name] = tuple(
            tuple(np.array([hole[k] for hole in found], float).reshape((len(found), 3) if k < 2 else len(found))
                  for k in range(5)) for found in made)
    return HOLES[name]


def stands(build, ref):
    """Is the fastener's mesh where bd_warehouse builds it, its axis on Z?"""
    mine, mesh = build.part(ref)["fastener"], solid(build, ref)
    low, high = mesh.points.min(0), mesh.points.max(0)
    if mine["kind"] != "screw":  # from Z=0 up
        return abs(low[2]) < 0.1 and high[2] >= mine["length"] - 0.1 and np.abs(low[:2] + high[:2]).max() < 0.4
    # from its head down to the end of its thread, around the core of the thread
    return abs(low[2] + mine["thread"][1]) < 0.1 and any(
        not hole and math.hypot(axis[0], axis[1]) < 1e-3 and math.hypot(a[0], a[1]) < 0.01
        for a, axis, _, hole in mesh.cylinders)


def around(build, y, rel, tip):
    """Does the box of part `y` lie around the shank?"""
    points = solid(build, y).points @ rel[:3, :3].T + rel[:3, 3]
    low, high = points.min(0), points.max(0)
    return bool((low[:2] < 0).all() and (high[:2] > 0).all() and low[2] < -PLAY and high[2] > PLAY - tip)


def walled(build, y, rel, tip, inner, outer):
    """Does part `y` have the wall of a hole around the shank: points of its mesh between these two radii, on all sides?
    A shaft that a set screw presses on has them on one side only."""
    points = solid(build, y).points @ rel[:3, :3].T + rel[:3, 3]
    radius = np.hypot(points[:, 0], points[:, 1])
    wall = points[(radius >= inner) & (radius <= outer) & (points[:, 2] <= PLAY)]
    near = wall[wall[:, 2] >= -tip - PLAY]
    angles = np.sort(np.arctan2(near[:, 1], near[:, 0]))
    if len(near) < 6 or np.diff(angles, append=angles[0] + 2 * math.pi).max() >= math.radians(110):
        return None
    # from and to, measured from the head down: a hole through a wall has points at its ends only, past the tip too
    return max(float(-wall[:, 2].max()), 0.0), float(-wall[:, 2].min())


def along(a, axis, low, high, rel, tip):
    """Lines of a part in the screw's frame, cut to those parallel to it and beside its shank.

    Returns (which, where each passes the screw's axis (x, y), from, to), from and to measured from the head down.
    """
    a, axis = a @ rel[:3, :3].T + rel[:3, 3], axis @ rel[:3, :3].T
    which = np.flatnonzero(np.hypot(axis[:, 0], axis[:, 1]) <= SKEW)
    a, axis = a[which], axis[which]
    ends = -(a[:, 2, None] + np.stack([low[which], high[which]], 1) * axis[:, 2, None])
    start, end = ends.min(1), ends.max(1)
    beside = np.minimum(end, tip) - np.maximum(start, 0) > PLAY
    which, a, axis, start, end = which[beside], a[beside], axis[beside], start[beside], end[beside]
    middle = -(np.maximum(start, 0) + np.minimum(end, tip)) / 2
    at = a + ((middle - a[:, 2]) / axis[:, 2])[:, None] * axis
    return which, at[:, :2], start, end


def look(build, x, y, rel):
    """[[what, distance, diameter, from, to], ...] that part `y` has along the screw `x`."""
    screw, other = build.part(x)["fastener"], build.part(y).get("fastener")
    unread = [0, 0, 0, 0]
    if "thread" not in screw:  # a modeled thread
        return []
    d, tip = screw["d"], screw["thread"][1]
    if other:  # a nut or an insert
        if "length" not in other:
            return [["modeled", *unread]]
        if abs(other["d"] - d) > 0.05:
            return []
        if not stands(build, y):
            return [["misbuilt", *unread]] if around(build, y, rel, tip) else []
        _, at, start, end = along(np.zeros((1, 3)), np.array([[0.0, 0, 1]]), np.zeros(1),
                                  np.array([other["length"]]), rel, tip)
        if not len(at) or math.hypot(*at[0]) >= d / 2:
            return []
        return [[other["kind"], math.hypot(*at[0]), d, float(start[0]), float(end[0])]]
    if NAMED.search(build.part(y)["label"]):  # whatever its hole is like, it may be what holds
        return [["foreign", *unread]] if around(build, y, rel, tip) else []
    full, opened = holes(build, y)
    which, at, start, end = along(full[0], full[1], full[3], full[4], rel, tip)
    distance, radius = np.hypot(at[:, 0], at[:, 1]), full[2][which]
    found = [["hole", float(distance[i]), float(2 * radius[i]), float(start[i]), float(end[i])]
             for i in np.flatnonzero(distance < radius)]
    which, at, start, end = along(opened[0], opened[1], opened[3], opened[4], rel, tip)
    radius = opened[2][which]
    for i in np.flatnonzero(radius <= d):  # wider is a pocket, not a slot
        # the ends of a slot are two half holes: anywhere between them is in it
        for j in np.flatnonzero(np.abs(radius - radius[i]) < 0.01):
            way = at[j] - at[i]
            share = min(max(float(-at[i] @ way / (way @ way or 1)), 0), 1)
            if math.hypot(*(at[i] + share * way)) < radius[i]:
                return found + [["open", 0, float(2 * radius[i]), float(start[i]), float(end[i])]]
    if not found and (wall := walled(build, y, rel, tip, (d - MINOR * screw["pitch"]) * TOO_NARROW / 2, d)):
        return [["faceted", 0, 0, *wall]]
    return found


def number(value):
    return f"{round(value, 2):g}"


def depth_of(part, hole):
    """How deep the script says the thread of a hole of this diameter is: `depth` on its `drawing` thread, or None."""
    for entry in (part.get("drawing") or {}).get("threads") or []:
        try:
            if abs(float(entry["diameter"]) - hole) < 0.05 and float(entry["depth"]) > 0:
                return float(entry["depth"])
        except (KeyError, TypeError, ValueError):  # the script can write anything there
            pass
    return None


def loose(beside, holders, d, pitch, tip):
    """A part that lies wholly behind what holds furthest from the head, and that the screw enters by more than a pitch
    through a clearance hole: or None."""
    far = max(min(high, tip) for spans in holders.values() for _, high in spans)
    for other, found in beside:
        spans = [(low, high, wide) for what, _, wide, low, high in found if what == "hole"]
        if spans and min(low for low, _, _ in spans) >= far - PLAY and any(
                d - PLAY <= wide <= 2 * d and min(high, tip) - max(low, 0) > pitch + PLAY for low, high, wide in spans):
            return other
    return None


def judge(build, ref, beside, told, materials, whole, tapped, gripped):
    """([(rule, part or None, text)], why it is not checked or None) of one screw. Fills `told` with (screw, part),
    `gripped` with {screw: (parts that it joins, those of them that a relief hole would have to be joined to)},
    `whole` with the screw when a tapped hole that says no depth counts over its whole length, and `tapped` with
    (part, hole diameter, screw diameter, pitch) of each hole that the screw holds in."""
    screw = build.part(ref)["fastener"]
    if "thread" not in screw:
        return [], MODELED
    if screw.get("shoulder"):
        return [], "a shoulder screw"
    if not stands(build, ref):
        return [], "its shape is not as bd_warehouse builds it"
    d, pitch, (start, end) = screw["d"], screw["pitch"], screw["thread"]
    findings, why, holders = {}, None, {}
    maybe = None  # why something may hold the screw that cannot be judged
    wider = {}  # part: its hole that is too wide to hold
    unsure = []  # (from, to, why) of a hole that may be the one to hold in
    spans_of = {}  # part: (from, to) of its holes
    for other, found in beside:
        for what, off, wide, low, high in found:
            if what == "open":
                why = OPEN
                continue
            if what in ("modeled", "foreign", "misbuilt", "faceted"):
                maybe = {"modeled": MODELED, "foreign": FOREIGN, "misbuilt": MISBUILT, "faceted": FACETED}[what]
                if what == "faceted":
                    unsure.append((other, low, high, FACETED))
                continue
            if what == "hole":
                if wide > 2 * d:  # a bore that the screw stands in, not its clearance hole
                    continue
                spans_of.setdefault(other, []).append((low, high))
                if wide >= d - PLAY:
                    if wide <= d + PLAY:
                        maybe = maybe or LEVEL
                        unsure.append((other, low, high, LEVEL))
                    play = max(wide - d, 0)
                    if off > play / 2 + PLAY:
                        told.add((ref, other))
                        findings["pass", other] = (
                            f"The screw does not pass: its axis is {number(off)} mm off that of a {number(wide)} mm "
                            f"hole with {number(play)} mm of play. Put both on one axis.")
                    continue
                if wide < (d - MINOR * pitch) * TOO_NARROW:
                    why = "a hole too narrow to tap, as for a screw that cuts its own thread"
                    continue
                full = (d - wide) / (MINOR * pitch) * 100
                if full < HOLDS:
                    wider[other] = wide, full
                    continue
                what = "thread"
                tapped.add((other, round(wide, 4), d, pitch))
                if depth := depth_of(build.part(other), wide):
                    high = min(high, low + depth)
                else:
                    whole.add(ref)
            if off > OFF:
                told.add((ref, other))
                findings["off", other] = (f"The screw is {number(off)} mm off the axis of its "
                                          f"{'tapped hole' if what == 'thread' else what}. Put both on one axis.")
            if what != "thread" and build.part(other)["fastener"].get("hand") != screw.get("hand"):
                hands = ("left-hand", "right-hand")
                findings["held", other] = (f"Nothing holds the screw: the {what} has a {hands[not build.part(other)['fastener'].get('hand')]} "
                                           f"thread and the screw a {hands[not screw.get('hand')]} one.")
                continue
            if what != "thread" and abs(build.part(other)["fastener"]["pitch"] - pitch) > 0.01:
                findings["held", other] = (
                    f"Nothing holds the screw: the {what} has a pitch of {number(build.part(other)['fastener']['pitch'])} mm "
                    f"and the screw one of {number(pitch)} mm.")
                continue
            holders.setdefault((other, what), []).append((low, high))
    jams = {}
    for (other, what), spans in holders.items():
        into = max(min(low for low, _ in spans), 0)
        # a screw threaded to its head still has two pitches without thread there
        if start > 2 * pitch + PLAY and start - into > pitch + PLAY:
            jams[other, what] = into
            findings["short", other] = (
                f"The plain shank reaches {number(start - into)} mm into the "
                f"{'tapped hole' if what == 'thread' else what}: take a shorter screw, or one threaded to the head.")
    far = max((min(high, end) for spans in holders.values() for _, high in spans), default=0)

    def too_wide(wide, full):
        return (f"The hole does not hold the screw: {number(wide)} mm gives {math.floor(full)}% of a full thread, "
                f"under {HOLDS}%. Drill it {number(d - pitch)} mm and tap it.")

    def behind(low, high):  # wholly behind what holds, and entered by more than a pitch
        return holders and low >= far - PLAY and min(high, end) - max(low, 0) > pitch + PLAY

    # a set screw pushes: what its tip stands in is not held by it
    if holders and not screw.get("set"):
        # a part that the screw has a hole in front of the thread of is already clamped
        why = why or next((reason for other, low, high, reason in unsure
                           if behind(low, high) and all(behind(*span) for span in spans_of.get(other, []))), None)
        if not why and not maybe and (other := loose(beside, holders, d, pitch, end)):
            findings["loose", other] = LOOSE
        for other, (wide, full) in wider.items():
            if not why and all(behind(*span) for span in spans_of[other]):
                told.add((ref, other))
                findings["held", other] = too_wide(wide, full)
    if holders and not screw.get("set"):
        threaded = {other for (other, what), spans in holders.items()
                    if sum(max(min(high, end) - max(low, 0), 0) for low, high in spans) > pitch + PLAY}
        clamped = {other for other, spans in spans_of.items() if other not in wider
                   and other not in {part for part, _ in holders} and any(low < far - PLAY for low, _ in spans)}
        # a nut or an insert is this screw's own: what it joins to is what the screw clamps
        tapped_parts = {other for other, what in holders if what == "thread"}
        gripped[ref] = threaded | clamped, tapped_parts or clamped
    short, unknown = [], None
    # what counts is what holds furthest from the head: what is nearer is clamped, however much thread it has
    furthest = max((min(low for low, _ in spans) for spans in holders.values()), default=0)
    for (other, what), spans in holders.items():
        if min(low for low, _ in spans) < furthest - PLAY:
            continue
        have = sum(max(min(high, end) - max(low, start), 0) for low, high in spans)
        kind = None
        if what == "thread":
            material = materials.get(other) or build.part(other).get("material")
            kind = kind_of(material) if material else None
            if not kind:
                named = " ".join(str(material).split())[:40]
                unknown = f"the thread rule does not know the material {named}" if material else "a thread in a part without a material"
                continue
            need, deep = rule().ENGAGEMENT[kind] * d, sum(high - low for low, high in spans)
        else:
            need = deep = max(high - low for low, high in spans)  # a nut's full height, an insert's full length
        if have >= need - PLAY:
            return [(rule_, other_, text) for (rule_, other_), text in findings.items()], why
        short.append((have / need, other, what, kind, have, need, deep))
    why = why or maybe or unknown
    if not holders and not why:  # else it is a tight hole that the screw passes
        for other, (wide, full) in wider.items():
            told.add((ref, other))
            findings["held", other] = too_wide(wide, full)
    if short and unknown is None and maybe is None:
        if screw.get("set"):
            why = why or "the length of thread of a set screw, which pushes and does not pull"
        else:
            _, other, what, kind, have, need, deep = max(short, key=lambda one: one[0])
            there = f"in {kind}" if what == "thread" else f"in the {what}"
            if (other, what) in jams and end >= jams[other, what] + need:
                fix = findings["short", other]
            elif deep < need - PLAY:
                fix = f"The thread there is {number(deep)} mm long: make it longer."
            else:
                fix = f"Take a screw at least {number(need - have)} mm longer."
            findings["short", other] = f"{number(have)} mm of thread {there}, {number(need)} mm asked. {fix}"
    if not holders and not why and not any(rule_ == "held" for rule_, _ in findings):
        findings["held", None] = "Nothing holds the screw: tap a hole for it, or add a nut or an insert."
    return [(rule_, other, text) for (rule_, other), text in findings.items()], why


def screwlike(label):
    """Does the last word of a part's name say that it is a screw? "bolt_1", "M5_SHCS_16", not "Screw plate"."""
    words = [w.lower() for t in re.split(r"[\W_]+", label) if len(w := t.strip("0123456789")) > 2 and w.isalpha()]
    return bool(words and re.fullmatch(r"(\w*(screw|bolt)|shcs|bhcs|fhcs)s?", words[-1])
                and not re.search(r"(lead|ball) ?screws?$", " ".join(words)))


def bolts(build, kept, seconds, materials={}):
    """{"findings", "checked", "skipped", "told", "left"}, going on from what `kept` already holds.

    `materials` are those set in the window, by part: they win over the script's.
    `whole` is there when screws are held by tapped holes that say no depth: how many.

    `told` holds the (screw, part) that a finding here explains, so that the fit check keeps quiet about them.
    The findings are there once `left` is 0.
    """
    end = time.monotonic() + seconds
    refs = list(build.parts)
    parts = [build.parts[r] for r in refs]
    fasteners = [p.get("fastener") for p in parts]
    screws = np.array([bool(f) and f["kind"] == "screw" for f in fasteners], bool)
    skipped, findings, told, whole, tapped = {}, {}, set(), set(), set()
    # a screw that says nothing about itself, as one of a STEP file
    for ref, part, mine in zip(refs, parts, fasteners):
        if not mine and part.get("process") in (None, "bought") and screwlike(part["label"]):
            skipped.setdefault("not a screw of bd_warehouse", []).append(ref)
    found = {"findings": [], "checked": 0, "skipped": [], "told": told, "tapped": tapped, "left": 0}
    waiting, beside = {}, {}
    if screws.any():
        boxes = np.array([p["bbox"] for p in parts], float)
        first, second = candidates(boxes[:, 0] - PLAY, boxes[:, 1] + PLAY)
        one = screws[first] != screws[second]
        first, second = first[one], second[one]
        swap = screws[second]
        first, second = np.where(swap, second, first), np.where(swap, first, second)
        matrices = np.array([np.reshape(p["matrix"] or np.eye(4).ravel(), (4, 4)).T for p in parts], float)
        rel = np.linalg.inv(matrices)[first] @ matrices[second]
        stamps = np.rint(rel[:, :3] * np.array([1e6, 1e6, 1e6, 1e4])).astype(np.int64)
        says = [json.dumps(f or bool(NAMED.search(p["label"])), sort_keys=True) for f, p in zip(fasteners, parts)]
        for n, (x, y) in enumerate(zip(first.tolist(), second.tolist())):
            mark = hashlib.blake2b(stamps[n].tobytes() + (says[x] + says[y]).encode(), digest_size=12).hexdigest()
            key = f"bolt2:{parts[x]['mesh']}:{parts[y]['mesh']}:{mark}"
            if key not in kept and key not in waiting:
                waiting[key] = x, y, rel[n]
            beside.setdefault(x, []).append((refs[y], key))
    done = 0
    for key, (x, y, place) in waiting.items():
        if done and time.monotonic() >= end:
            found["left"] = len(waiting) - done
            return found
        kept[key] = look(build, refs[x], refs[y], place)
        done += 1
    judged, gripped = [], {}
    for i in np.flatnonzero(screws).tolist():
        ref = refs[i]
        if parts[i].get("unit") and "thread" in fasteners[i]:  # what is bought in one piece holds together
            continue
        made, why = judge(build, ref, [(other, kept[key]) for other, key in beside.get(i, [])], told, materials, whole, tapped,
                          gripped)
        if why:
            skipped.setdefault(why, []).append(ref)
        else:
            found["checked"] += 1
        judged.append((i, ref, made))
    groups = []  # parts that the screws join, from one part to the next
    for joined, _ in gripped.values():
        for group in [group for group in groups if group & joined]:
            joined = joined | group
            groups.remove(group)
        groups.append(joined)
    for i, ref, made in judged:
        for rule_, other, text in made:  # equal joints are one finding
            if rule_ == "loose":  # another screw may join that part to the same one: then this hole is a relief
                if any(other in group and group & gripped[ref][1] for group in groups):
                    continue
                rule_ = "held"
            key = rule_, parts[i]["mesh"], other and build.part(other)["mesh"], text
            entry = findings.setdefault(key, {"rule": rule_, "text": text, "count": 0, "screws": [], "parts": []})
            entry["count"] += 1
            if len(entry["screws"]) < 50:
                entry["screws"].append(ref)
                if other and other not in entry["parts"]:
                    entry["parts"].append(other)
    found["findings"] = sorted(findings.values(), key=lambda f: ("pass", "off", "held", "short").index(f["rule"]))
    found["skipped"] = [{"why": why, "count": len(of), "screws": of[:50]} for why, of in skipped.items()]
    if whole:
        found["whole"] = len(whole)
    return found
