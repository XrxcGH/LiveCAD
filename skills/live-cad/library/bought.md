# bought

Light stand-ins for bought parts: ball bearings, retaining rings, and dowel pins. Millimeters and degrees.

Bearing sizes follow ISO 15 (radial) and ISO 104 (thrust), with common miniature, inch, and flanged ones; rings
follow DIN 471 (shafts) and DIN 472 (bores). The numbers were checked against makers' tables. Every part is one
solid on the Z axis with `label`, `material`, and `process = "bought"`. What is inside a bearing, and the width and
lugs of a ring, are drawn simply. `nema_mount(17)` gives the sizes a motor is mounted by. Parallel keys are in bd_warehouse: `ShaftKey(shaft_diameter, length)`.

- `bearing(name, closed=True)`: A ball bearing centered on the origin. `closed` has shields; open shows the balls, as one faceted ring. Corner radii are drawn as chamfers of that size. "6004", "608", "R8", "F688" (flanged: the flange is flush with the -Z face), "51104" (thrust: two washers, `closed` changes nothing).
- `bearing_size(name, closed=True)`: (bore, outer diameter, width) of a bearing in mm; a few are narrower when open (`closed=False`).
- `bearings(bore=None, outer=None)`: Names of the bearings there are, of that bore and outer diameter if given.
- `shaft_ring(d)`: DIN 471 ring as it sits in its groove on a shaft of `d` mm, centered on its thickness.
- `bore_ring(D)`: DIN 472 ring as it sits in its groove in a bore of `D` mm, centered on its thickness.
- `shaft_groove(d)`: Cutter for the groove of `shaft_ring(d)`, centered on z = 0: move both to the same place.
- `bore_groove(D)`: Cutter for the groove of `bore_ring(D)`, centered on z = 0: move both to the same place.
- `dowel_pin(d, length)`: ISO 8734 hardened dowel pin (m6, drawn at `d`) with small chamfers, from z = -length/2 to length/2.
