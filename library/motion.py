"""Joints, so that a machine can move. Millimeters and degrees.

    hinge(arm, Axis((0, 0, 400), (0, 1, 0)), "Shoulder", limits=(-30, 110))
    slide(carriage, Axis.Z, "Lift", limits=(0, 600))
    hinge(gear, Axis((36, 0, 0), (0, 0, 1)), "Second Gear", follows=("Motor", -18 / 54))

A joint belongs to the part or labeled Compound that moves, and everything in it moves along. How the model is
built is 0 on every joint. A joint inside something that moves is carried by it; `on` names another joint that
carries it. `follows` is (joint, ratio), for gears, belts, racks, and screws: this joint's value is the ratio times
the value of that one. When a name comes up more than once, such as in four equal legs, the closest one in the tree is
meant. Give a joint last, like a material: a boolean makes a new part without it.
"""


def joint(kind, thing, axis, name, limits, on, follows):
    if not str(name).strip():
        raise ValueError("A joint needs a name.")
    if limits is not None:
        low, high = map(float, limits)
        if not low <= 0 <= high or low == high:
            raise ValueError(f"The limits of {name} must contain 0, which is how the model is built: got {low:g} to {high:g}.")
        limits = [low, high]
    if follows is not None:
        follows = [str(follows[0]), float(follows[1])]
    here = axis.located(thing.global_location.inverse())  # kept in its own frame, so it holds after a move
    thing.joint = {"kind": kind, "name": str(name).strip()[:80], "point": list(here.position), "direction": list(here.direction),
                   "limits": limits, "on": on, "follows": follows}
    return thing


def hinge(thing, axis, name, limits=None, on=None, follows=None):
    """`thing` turns about the axis, which is given as the thing stands now. Positive is by the right-hand rule."""
    return joint("hinge", thing, axis, name, limits, on, follows)


def slide(thing, axis, name, limits=None, on=None, follows=None):
    """`thing` moves along the axis. To follow a hinge, the ratio is in mm per degree."""
    return joint("slide", thing, axis, name, limits, on, follows)
