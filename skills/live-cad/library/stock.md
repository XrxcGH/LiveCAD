# stock

Plates and tubes that a shop can cut. Millimeters and degrees.

Outlines are one Face or Sketch in the XY plane. Tubes run along +Z from z = 0, centered on the Z axis, with
width along X and height along Y: "right" is +X, "left" -X, "top" +Y, "bottom" -Y. Cut a tube (holes, miter,
cope) before you move it.

- `rounded(outline, tool)`: The outline with every inside corner rounded to a radius of tool / 2 or more, tool in mm. A cutout must be wider than the tool (a round hole may be its size). A blind notch in a cutout that is narrower than the tool is filled in.
- `truss(outline, nodes, rib, corner, pads=None, least=50)`: The outline with triangular pockets between the nodes. Lengths in mm, `least` in mm2. nodes: (x, y) or (x, y, pad_radius), usually hole centers; `pads` is the radius for those without one (default: rib). Ribs of width `rib` follow a Delaunay triangulation of the nodes and points on the outline.
- `isogrid(outline, side, rib, corner, keep=(), least=50)`: The outline with a grid of equilateral pockets of `side` mm. keep: (x, y, radius) zones left solid.
- `plate(outline, thickness)`: The outline extruded to +Z by `thickness` mm.
- `gusset(points, hole, thickness=None, margin=8)`: A joint plate around holes at `points`, `margin` mm of material outside each hole. hole: one diameter, or one for each point, in mm. Without a thickness the result is the flat outline.
- `box_tube(width, height, wall, length, corner=None)`: A rectangular tube. corner: outside corner radius in mm, default 1.5 x wall (steel); 0 is sharp. The inside radius is corner - wall, or sharp if that is not positive.
- `round_tube(diameter, wall, length)`: A round tube of outside `diameter` mm.
- `angle(width, height, wall, length)`: A sharp cornered angle with its legs on the left and bottom.
- `channel(width, height, wall, length)`: A sharp cornered channel, web on the bottom, open to the top.
- `holes_along(tube, side, diameter, pitch, start, rows=1, row_pitch=None, through=True)`: The cutters for holes along one side of a tube; subtract the result from the tube. The first hole is `start` mm from the low end, then every `pitch` mm. Rows are centered on the side. through=True cuts both walls, False only the named one (the cutter stops at the tube axis).
- `miter(tube, end, angle, long='top')`: The tube with its "start" (low z) or "end" cut `angle` degrees from square. The `long` side, "top", "bottom", "left", or "right", keeps the full length.
- `cope(tube, end, other_diameter, angle=90)`: A round tube with its "start" (low z) or "end" fitted to a tube of `other_diameter` mm that meets it at `angle` degrees. The other tube's axis lies in the XZ plane and crosses this axis at the present end, so the length stays the length to its centerline.
