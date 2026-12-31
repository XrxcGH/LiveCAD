"""A wall bracket carrying a post, held by an M6 socket head screw. Millimeters."""
import bd_materials
from bd_warehouse.fastener import SocketHeadCapScrew
from build123d import *

WIDTH, DEPTH, THICK = 70, 40, 8      # base plate
WALL_HEIGHT = 36                     # upright leg
POST_DIAMETER, POST_HEIGHT = 14, 34
POST_X, SCREW_X = 12, -20            # positions along the plate
SCREW_LENGTH = 16
FILLET = 4

with BuildPart() as body:
    Box(WIDTH, DEPTH, THICK, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with Locations((-WIDTH / 2 + THICK / 2, 0, THICK)):
        Box(THICK, DEPTH, WALL_HEIGHT, align=(Align.CENTER, Align.CENTER, Align.MIN))
    inner = body.edges().filter_by(Axis.Y).filter_by_position(Axis.Z, THICK, THICK)
    fillet(inner.sort_by(Axis.X)[0], radius=2 * FILLET)
    fillet(body.edges().filter_by(Axis.Z).group_by(Axis.X)[-1], radius=2 * FILLET)
    with Locations((SCREW_X, 0, THICK)):
        CounterBoreHole(radius=3.3, counter_bore_radius=5.6, counter_bore_depth=4)
    with Locations((POST_X, 0, THICK)):
        Hole(radius=POST_DIAMETER / 2, depth=THICK / 2)
    with Locations(Plane.YZ.offset(-WIDTH / 2 + THICK)):
        with Locations((-10, THICK + 24), (10, THICK + 24)):
            Hole(radius=2.75, depth=THICK)

bracket = body.part
bracket.label, bracket.material = "BRK-101 Bracket", bd_materials.resolve("alu_g6061_t6")

post = Pos(POST_X, 0, THICK / 2) * Cylinder(
    POST_DIAMETER / 2, POST_HEIGHT, align=(Align.CENTER, Align.CENTER, Align.MIN))
post = chamfer(post.edges().sort_by(Axis.Z)[-1], 1.5)
post.label, post.material = "BRK-102 Post", bd_materials.resolve("brass_c360_half_hard")

screw = SocketHeadCapScrew("M6-1", length=SCREW_LENGTH, simple=True)
screw.location = Location((SCREW_X, 0, THICK - 4))
screw.label, screw.material = "M6x16 Socket Head Screw", bd_materials.resolve("stainless_g304_annealed")

show(Compound(label="BRK-000 Post Bracket", children=[bracket, post, screw]))
