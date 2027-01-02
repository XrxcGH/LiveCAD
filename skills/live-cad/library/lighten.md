# lighten

Take material away where it carries little, and size what stays by the stress. Millimeters, newtons, MPa.

Plate and tube loads lie in the plane of the walls; forces across a plate are not covered. A plate in net
compression is also checked for buckling as one wide column with a free end; twisting sideways and shear
buckling of the whole plate are not. The safety of pocketed plates and cut tubes is lowered for the corner and
node stresses that the plate grid and the tube truss do not see; confirm a part that matters with strength.solve.

- `plate(outline, thickness, material, fixed, loads, keep=(), safety=2, tool=4, rib=None, pattern='truss', deflection=None)`: The outline with pockets, the lightest that passes. See the module text for what is covered. fixed: holes that hold it, each (x, y, radius). loads: [((x, y, radius), (fx, fy) in N), ...]. keep: circles (x, y, radius) that stay solid. Returns .face, .before and .after (g), .safety, .deflection (mm), .rounds.
- `tube(width, height, wall, length, material, bending=(0, 0), shear=(0, 0), axial=0, torsion=0, keep=(), safety=2, tool=4)`: A box tube with truss cutouts. bending (Mx, My) and torsion in N mm, shear (Fx, Fy) and axial in N. The loads count over the whole length. The deflection is that of a cantilever under the end moments, and the axial force counts as compression on that cantilever (Euler with a free end). The safety of a cut tube is its truss stress raised for the bending at the nodes. keep: [(from, to), ...] along the length stay closed. Returns .part, .before and .after (g), .safety, .deflection (mm), .rounds.
- `search(make, ranges, study, start=None, most=16)`: The lightest values of `make` that pass strength.solve, with at most `most` solves. make(**values) gives the part, and study(part) puts a strength.study on it and returns it. ranges: {name: (low, high, step)}. Returns .part, .values, .rounds (volume in mm3, safety, buckling, frequency, note).
- `pockets(part, face, floor, rib, tool, cell, keep=())`: The part with a grid of square pockets cut into a flat face, leaving `floor` below and `rib` between. keep: (x, y, radius) left solid, in the face's plane; on a face that looks up or down x and y are the world x and y. Pockets go at most 5 x tool deep and skip anything that would break into another feature.
- `hollow(part, wall, rib, cell, openings=())`: A printed part as a shell with a square grid of ribs inside, running along Z. openings: faces left open.
- `solve(face, thickness, material, fixed, loads, h=None)`: .safety, .deflection (mm), .stress (MPa) of a flat plate as it is; h is the cell size in mm.
