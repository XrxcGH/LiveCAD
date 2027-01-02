# require

What the design has to keep, measured on every build. Millimeters, degrees, and kg.

    require(crane, "Height, boom up", size=(None, None, 2000), pose={"Luff": 90})
    require(boom, "Clear of the frame", gap=5, to="FRM-100 Frame", pose={"Luff": 90})
    require(boom, "Room around the boom", gap=2)
    require(crane, "Crane mass", mass=50)
    require(gearbox, "Reduction", value=54 / 18 * 3, least=9)

Every build says whether each is kept, broken, or not known. Not known means too close to its limit to measure, or that a
joint or a part has another name. The name is the text under Requirement in `requirements.md`: the report then takes the
result from the build. Use each name once: for several poses, give each its own name and its own row in the table. Give it
last, like a material: a boolean, a fillet, or a mirror makes a new part without it.

- `require(thing, name, size=None, gap=None, to=None, mass=None, value=None, least=None, most=None, pose=None)`: One of these. `size`: at most this long along X, Y, and Z, None where it does not matter. `gap`: at least this far from the part or assembly with the label `to`. Without `to`, each part of `thing` from each part outside that it does not itself touch as built. `mass`: at most this many kg, as `max_mass`. `value`: a number that the script computes, at least `least` and at most `most`. `pose` says where the joints are for a size or a gap, as in `view`.
