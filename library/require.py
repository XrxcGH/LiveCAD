"""What the design has to keep, measured on every build. Millimeters, degrees, and kg.

    require(crane, "Height, boom up", size=(None, None, 2000), pose={"Luff": 90})
    require(boom, "Clear of the frame", gap=5, to="FRM-100 Frame", pose={"Luff": 90})
    require(boom, "Room around the boom", gap=2)
    require(crane, "Crane mass", mass=50)
    require(gearbox, "Reduction", value=54 / 18 * 3, least=9)

Every build says whether each is kept, broken, or not known. Not known means too close to its limit to measure, or that a
joint or a part has another name. The name is the text under Requirement in `requirements.md`: the report then takes the
result from the build. Use each name once: for several poses, give each its own name and its own row in the table. Give it
last, like a material: a boolean, a fillet, or a mirror makes a new part without it.
"""
import numbers
import sys

from build123d import Shape

WITH = {"size": ("pose",), "gap": ("to", "pose"), "mass": (), "value": ("least", "most")}  # what goes with each measure


def number(name, what, value, above=-1e30):
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not above < value < 1e30:
        raise ValueError(f"{name}: {what} must be a number{'' if above else ' above 0'}, not {value!r:.40}.")
    return float(value)


def require(thing, name, size=None, gap=None, to=None, mass=None, value=None, least=None, most=None, pose=None):
    """One of these. `size`: at most this long along X, Y, and Z, None where it does not matter. `gap`: at least this far
    from the part or assembly with the label `to`. Without `to`, each part of `thing` from each part outside
    that it does not itself touch as built. `mass`: at most this many kg, as `max_mass`. `value`: a number that the script
    computes, at least `least` and at most `most`. `pose` says where the joints are for a size or a gap, as in `view`."""
    name = " ".join(str(name).split())
    one = {"size": size, "gap": gap, "to": to, "mass": mass, "value": value, "least": least, "most": most, "pose": pose}
    one = {key: given for key, given in one.items() if given is not None}
    kinds = [kind for kind in WITH if kind in one]
    if not name:
        raise ValueError("A requirement needs a name.")
    if not isinstance(thing, Shape):
        raise ValueError(f"{name}: give require a part or a Compound, not a {type(thing).__name__}.")
    if len(kinds) != 1 or not one.keys() <= {*kinds, *WITH[kinds[0]]} or one.keys() == {"value"}:
        raise ValueError(f"{name}: give one of size, gap, mass, and value. pose goes with size and gap, to with gap, "
                         "and least, most, or both with value.")
    if size is not None:
        if not isinstance(size, (tuple, list)) or len(size) != 3 or not any(one["size"]):
            raise ValueError(f"{name}: size is (x, y, z), each the most in mm, or None where it does not matter.")
        one["size"] = [v if v is None else number(name, "size", v, 0) for v in size]
    if mass is not None:
        one["mass"] = number(name, "mass", mass, 0)
    if gap is not None:
        one["gap"] = number(name, "gap", gap)
        if one["gap"] < 0.01:
            raise ValueError(f"{name}: gap must be at least 0.01 mm, not {gap!r:.40}: less cannot be told from touching.")
    for key in ("least", "most"):
        if key in one:
            one[key] = number(name, key, one[key])
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            raise ValueError(f"{name}: value must be a number, not {value!r:.40}.")
        one["value"] = float(value)  # also one that is not finite: the build then says so
    if to is not None and not isinstance(to, str):
        raise ValueError(f"{name}: to is the label of a part or an assembly, in quotes.")
    if pose is not None:
        if not isinstance(pose, dict):
            raise ValueError(f"{name}: pose is {{joint: value}}, as in view, not {pose!r:.40}.")
        one["pose"] = {str(joint): number(name, joint, at) for joint, at in pose.items()}
    if mass is not None:
        thing.max_mass = one["mass"]
    thing._required = [*getattr(thing, "_required", ()), {"name": name, **one}]
    sys.__dict__.setdefault("_live_cad_required", {})[name] = None  # the build then says so when no part that it shows has it
    return thing
