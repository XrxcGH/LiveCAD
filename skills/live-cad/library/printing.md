# printing

Features that print well on an FDM printer. Millimeters, printed upward along +Z.

- `clearance(fit)`: Gap per side between printed parts, "tight", "slide", or "loose". It depends on the printer and material: print a test pair.
- `teardrop(diameter, length, axis='X', flat=False)`: Cutter for a horizontal hole without support, centered on the origin. `flat` bridges the top.
- `insert_boss(size, height, wall=None)`: (add, cut) for a heat-set insert boss from Z=0 up to `height`; the insert goes in from the top.
- `gusset(size, thickness)`: Triangular brace under an overhang: wall at X=0, overhang at Z=0, 45 degree underside.
- `bridged_counterbore(size, depth, layer=0.2, length=100)`: Counterbore cutter that faces the bed (Z=0, going up) and prints without support. Above the counterbore, one layer leaves two bridges beside the hole and the next closes them to a square, so every bridge spans between printed material. `length` is from the bed face.
