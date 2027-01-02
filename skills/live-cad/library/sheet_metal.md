# sheet_metal

Bent sheet metal parts for build123d scripts, with their flat pattern. Millimeters and degrees.

- `Sheet(thickness, radius, k=0.44, relief=None)`: One part cut from one sheet. Start with panel(), bend flanges off it, then take folded() or flat().
  - `.panel(outline)`: The base panel: a Face or Sketch on XY. The metal grows to +Z.
  - `.setback(angle=90)`: Distance from the tangent line to the outside mold line. Above 90 degrees, to the outside of the bend.
  - `.flat()`: The flat pattern: one Face on XY.
  - `.bend_lines()`: (edge on the flat pattern, angle, "up" or "down") for the middle of each bend zone.
  - `.folded()`: The bent part: one Solid with .process = "bend", .flat and .bends. Later booleans drop all three.
  - `.tabs(edge_length, count, tab, clearance=0.1)`: Tabs to add to an outline, standing on y = 0: move them to its outer edge. tab is (width, thickness of the panel with the slots). The clearance is all in the slots.
  - `.slots(edge_length, count, tab, clearance=0.1)`: Slots to subtract from the mating panel, centered on y = 0. tab is (width, thickness of the panel with the tabs).
- `Panel(sheet, outline, in_space, in_flat)`: A flat area of the part, in its own x and y. In a flange, y = 0 is the bend and "top" is away from it.
  - `.flange(edge, length=None, angle=90, up=True, start=0, end=0, outline=None)`: Bend a flange off an edge ("left", "right", "top", "bottom" or an Edge of the outline). The edge is the tangent line where the bend starts, so a 90 degree flange adds radius + thickness beyond it. length is the flat length after the bend. start and end are left free at the ends of the edge; start is the end with the smaller x (then y). An outline replaces length: x runs along the edge from the middle of that span, to the right as seen looking out over the edge, and y away from the bend. The bend is as wide as the outline's edge on y = 0.
