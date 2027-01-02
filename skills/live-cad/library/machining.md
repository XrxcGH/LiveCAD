# machining

Cutters and turned parts that can be machined. Millimeters.

A cutter starts at Z=0 and goes down into the part: move it to the face, then subtract it.

- `pocket(outline, depth, tool, floor_radius=0)`: Cutter for a pocket milled with an end mill of diameter `tool`; `outline` lies on Z=0.
- `relieved(outline, tool)`: The outline with dog-bone corners, so that a sharp-cornered part seats in `pocket(...)` of it.
- `fit_size(diameter, fit)`: (smallest, largest) hole diameter in mm: "press" is P7, "slide" is H7, "loose" is F8.
- `bore(diameter, depth, fit)`: Cutter for a bearing or pin seat, at the middle of the tolerance.
- `tapped(size, depth, blind=True)`: Tap drill cutter, for "M5" or "1/4-20". `depth` is the thread depth if blind, else the thickness to drill through.
- `engagement(size, material)`: Least thread depth in mm for "steel", "aluminum", or "plastic".
- `screw_length(size, grip, hold, kind=None)`: The shortest standard screw length that has `hold` mm of thread past `grip` mm, such as the plates it clamps. Both are measured from under the head, and from the top of a countersunk head. `kind` is a screw type of bd_warehouse: socket head cap screws, "iso4762" or "asme_b18.3", when it is not given. The inch table of bd_warehouse starts at 3/4 in: shorter inch screws are sold, so check a short inch joint yourself.
- `shaft(steps, chamfer=0.5, undercuts=False)`: Turned shaft from Z=0 up: `steps` is [(diameter, length), ...].
- `groove(diameter, width, depth, z)`: Ring cutter from `z` to `z + width` on a shaft. For DIN 471 rings, bd_warehouse has RetainingRingGroove.
- `keyway(width, depth, length, diameter, z)`: Keyseat cutter with round ends on the +X side of a shaft, `length` overall from `z` up. For DIN 6885 sizes, bd_warehouse has Keyway(ShaftKey(diameter, length)).
