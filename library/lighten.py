"""Take material away where it carries little, and size what stays by the stress. Millimeters, newtons, MPa.

Plate and tube loads lie in the plane of the walls; forces across a plate are not covered. A plate in net
compression is also checked for buckling as one wide column with a free end; twisting sideways and shear
buckling of the whole plate are not. The safety of pocketed plates and cut tubes is lowered for the corner and
node stresses that the plate grid and the tube truss do not see; confirm a part that matters with strength.solve.
"""
from math import ceil, dist, hypot, pi, sqrt
from types import SimpleNamespace

import numpy as np
from build123d import *
from scipy import ndimage, sparse
from scipy.sparse.linalg import splu
from scipy.spatial import Delaunay

from stock import box_tube, need, offset_wire, one_face

MARGIN = 1.08   # aim this far above the safety asked for, so that a finer grid still passes
SPOT = 4        # mm2: a higher stress over less area than this is taken as noise of the stepped grid edge
CORNER = 1.4    # the grid reads the peak at pocket corners up to this much too low
NODE = 2.1      # chords and diagonals bend at the nodes: a solid model reads up to this much above the truss
TWIST = 3.3     # the same for the corner chords of a twisted tube, against solid models with end plates
SLENDER = 1     # Euler end factor: both ends pinned, the cautious choice for a rib between two nodes


def properties(material):
    """(E MPa, Poisson ratio, yield MPa, density kg/m3) of what strength.properties takes."""
    from strength import properties as read    # here: server/strength.py shares the name
    m = read(material)
    return m["E"], m["nu"], m["yield"], 1000 * m["density"]


# ---------------------------------------------------------------- the grid solver

def element(E, nu):
    """A square bilinear element with incompatible modes (Wilson Q6), so that thin ribs bend correctly.

    Returns the stiffness per mm of thickness and the matrices that give the stress at the four edge middles.
    """
    D = E / (1 - nu * nu) * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
    signs = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)])

    def b(x, y):
        B = np.zeros((3, 12))
        for i, (sx, sy) in enumerate(signs):
            dx, dy = sx * (1 + sy * y) / 4, sy * (1 + sx * x) / 4
            B[0, 2 * i], B[1, 2 * i + 1], B[2, 2 * i], B[2, 2 * i + 1] = dx, dy, dy, dx
        B[0, 8], B[2, 9], B[2, 10], B[1, 11] = -2 * x, -2 * x, -2 * y, -2 * y
        return B

    g = 1 / sqrt(3)
    K = sum(b(x, y).T @ D @ b(x, y) for x in (-g, g) for y in (-g, g))
    back = -np.linalg.solve(K[8:, 8:], K[8:, :8])
    full = np.vstack([np.eye(8), back])
    stress = [D @ b(x, y) @ full for x, y in ((0, -1), (1, 0), (0, 1), (-1, 0))]
    return K[:8, :8] + K[:8, 8:] @ back, stress


def segments(wires):
    """Straight pieces (x0, y0, x1, y1) of the wires."""
    made = []
    for wire in wires:
        for edge in wire.edges():
            count = 1 if edge.geom_type == GeomType.LINE else max(4, ceil(edge.length / 0.8))
            points = [edge @ (i / count) for i in range(count + 1)]
            made += [(p.X, p.Y, q.X, q.Y) for p, q in zip(points, points[1:])]
    return np.array(made).reshape(-1, 4)


class Grid:
    def __init__(self, face, h=None):
        box = face.bounding_box()
        if h is None:
            h = min(2.0, max(1.0, sqrt(face.area / 30000)))
            h = max(h, sqrt(face.area / 100000))
        self.h = h
        self.nx, self.ny = ceil(box.size.X / h) + 2, ceil(box.size.Y / h) + 2
        # centered on the outline, so a mirrored problem gets a mirrored grid
        self.x0 = (box.min.X + box.max.X - self.nx * h) / 2
        self.y0 = (box.min.Y + box.max.Y - self.ny * h) / 2
        cy, cx = np.mgrid[0:self.ny, 0:self.nx]
        self.cx, self.cy = self.x0 + (cx + 0.5) * h, self.y0 + (cy + 0.5) * h

    def fill(self, lines):
        """The share of each cell inside the closed loops, from 4 x 4 samples (even-odd rule)."""
        xs = self.x0 + (np.arange(4 * self.nx) + 0.5) * self.h / 4
        x0, y0, x1, y1 = lines.T
        inside = np.zeros((4 * self.ny, 4 * self.nx), bool)
        for row in range(4 * self.ny):
            y = self.y0 + (row + 0.5) * self.h / 4 + 1e-7
            hit = (y0 <= y) != (y1 <= y)
            if hit.any():
                at = np.sort(x0[hit] + (y - y0[hit]) * (x1[hit] - x0[hit]) / (y1[hit] - y0[hit]))
                inside[row] = np.searchsorted(at, xs) % 2 == 1
        return inside.reshape(self.ny, 4, self.nx, 4).mean((1, 3))


def analyze(grid, share, thickness, E, nu, fixed, loads):
    """Plane stress on the grid. Returns cell von Mises stress, cell stress (sx, sy, sxy), deflection and the
    reactions of the fixed holes as loads ((x, y, r), (fx, fy))."""
    h, nx, ny = grid.h, grid.nx, grid.ny
    solid = share > 0.02
    # loose crumbs would make the system singular: keep only what hangs together with a support
    label, _ = ndimage.label(solid, structure=np.ones((3, 3)))
    near = np.zeros_like(solid)
    for x, y, r in fixed:
        near |= np.hypot(grid.cx - x, grid.cy - y) <= r + 1.5 * h
    held = np.unique(label[near & solid])
    held = held[held > 0]
    need(len(held), "A fixed hole touches no material; give fixed holes that lie on the plate.")
    solid &= np.isin(label, held)
    row, col = np.nonzero(solid)
    first = row * (nx + 1) + col
    nodes = np.stack([first, first + 1, first + nx + 2, first + nx + 1], 1)
    used, local = np.unique(nodes, return_inverse=True)
    local = local.reshape(-1, 4)
    dofs = np.stack([2 * local, 2 * local + 1], 2).reshape(-1, 8)
    K, at = element(E, nu)
    values = (share[solid] * thickness)[:, None] * K.ravel()[None, :]
    size = 2 * len(used)
    system = sparse.coo_matrix((values.ravel(), (np.repeat(dofs, 8, 1).ravel(), np.tile(dofs, 8).ravel())),
                               (size, size)).tocsr()
    px, py = grid.x0 + (used % (nx + 1)) * h, grid.y0 + (used // (nx + 1)) * h
    free, force = np.ones(size, bool), np.zeros(size)
    for x, y, r in fixed:
        hold = np.hypot(px - x, py - y) <= r + h
        free[0::2][hold] = free[1::2][hold] = False
    for (x, y, r), (fx, fy) in loads:
        total = hypot(fx, fy)
        if total == 0:
            continue
        gap = np.hypot(px - x, py - y)
        facing = np.clip(((px - x) * fx + (py - y) * fy) / (total * np.maximum(gap, 1e-9)), 0, None)
        weight = (facing + 1e-9) * (gap <= r + 1.2 * h) * free[0::2]
        need(weight.sum() > 0, f"The load at ({x:g}, {y:g}) touches no free material; move it onto the plate.")
        force[0::2] += fx * weight / weight.sum()
        force[1::2] += fy * weight / weight.sum()
    keep = np.nonzero(free)[0]
    cut = system[keep][:, keep].tocsc()
    cut += sparse.diags(cut.diagonal() * 1e-9)
    lu = splu(cut, permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0, options={"SymmetricMode": True})
    u = np.zeros(size)
    u[keep] = lu.solve(force[keep])
    ue = u[dofs]
    mises, mean = np.zeros(len(dofs)), np.zeros((len(dofs), 3))
    for matrix in at:
        sx, sy, sxy = s = (ue @ matrix.T).T * 2 / h    # the element is in its own units, -1 to 1
        mises = np.maximum(mises, np.sqrt(sx * sx - sx * sy + sy * sy + 3 * sxy * sxy))
        mean += s.T / 4
    # a partly filled cell counts its middle stress: its edges may lie outside the material
    sx, sy, sxy = mean.T
    mises = np.where(share[solid] >= 0.99, mises, np.sqrt(sx * sx - sx * sy + sy * sy + 3 * sxy * sxy))
    vm, sig = np.zeros(share.shape), np.zeros(share.shape + (3,))
    vm[solid], sig[solid] = mises, mean
    held = np.nonzero(~free)[0]
    pull = system[held] @ u - force[held]
    of = np.argmin([np.hypot(px[held // 2] - x, py[held // 2] - y) - r for x, y, r in fixed], axis=0)
    reactions = [(tuple(hole), (pull[(of == i) & (held % 2 == 0)].sum(), pull[(of == i) & (held % 2 == 1)].sum()))
                 for i, hole in enumerate(fixed)]
    return vm, sig, float(np.hypot(u[0::2], u[1::2]).max()), reactions


def measured(grid, share, fixed, loads):
    """The cells whose stress counts: mostly solid, and clear of the point supports on the hole rims."""
    counts = share >= 0.5
    for x, y, r in list(fixed) + [c for c, _ in loads]:
        counts &= np.hypot(grid.cx - x, grid.cy - y) > r + max(3.0, 2 * grid.h)    # in mm, so grids compare
    return counts


def highest(vm, h):
    """The stress that is reached over at least SPOT mm2."""
    k = min(vm.size, ceil(SPOT / (h * h)))
    return float(np.partition(vm.ravel(), -k)[-k])


def bearing(thickness, loads):
    return max((hypot(*f) / (2 * c[2] * thickness) for c, f in loads), default=0)


def column(E, thickness, area, fixed, loads):
    """The safety against buckling of the whole plate, as a wide column from the loads to the fixed holes."""
    ax, ay = np.mean([(x, y) for x, y, _ in fixed], axis=0)
    push = length = 0
    for (x, y, _), (fx, fy) in loads:
        d = hypot(ax - x, ay - y)
        if d > 1e-6:
            push += (fx * (ax - x) + fy * (ay - y)) / d
            length = max(length, d)
    if push <= 1e-9:
        return float("inf")
    # shortcut: the mean width of the material; a plate with a narrow neck needs a real buckling analysis
    return pi * pi * E * (area / length) * thickness ** 3 / 12 / (2 * length) ** 2 / push


def solve(face, thickness, material, fixed, loads, h=None):
    """.safety, .deflection (mm), .stress (MPa) of a flat plate as it is; h is the cell size in mm."""
    E, nu, strength, _ = properties(material)
    face = one_face(face)
    grid = Grid(face, h)
    share = grid.fill(segments(face.wires()))
    vm, _, moved, held = analyze(grid, share, thickness, E, nu, fixed, loads)
    peak = max(highest(vm * measured(grid, share, fixed, loads), grid.h), bearing(thickness, list(loads) + held))
    safety = min(strength / max(peak, 1e-9), column(E, thickness, face.area, fixed, loads))
    return SimpleNamespace(safety=safety, deflection=moved, stress=peak)


# ---------------------------------------------------------------- plates

def shrunk(corners, offsets):
    """The triangle with each side moved inward; offsets[i] belongs to the side opposite corners[i]."""
    a, b, c = corners
    sides = dist(b, c), dist(c, a), dist(a, b)
    area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
    if area < 1e-6:
        return None
    # barycentric weights: a new corner keeps the two offsets of its sides and the rest of the height
    lam = [d * s / (2 * area) for d, s in zip(offsets, sides)]
    if sum(lam) >= 0.999:
        return None
    made = []
    for i in range(3):
        w = [lam[j] if j != i else 1 - sum(lam) + lam[i] for j in range(3)]
        made.append(tuple(sum(w[j] * corners[j][k] for j in range(3)) for k in (0, 1)))
    return made


def disc(x, y, r):
    return Face(Wire.make_circle(r, Plane((x, y, 0))))


def rounded_pockets(core, corner, least):
    """The pocket outlines from a core face that stays `corner` inside the pocket."""
    made, taken = [], []
    for part in core.faces() if core is not None else []:
        # a pocket around an island would cut it loose
        if part.area < 1e-2 or part.inner_wires():
            continue
        try:
            pocket = Face(part.outer_wire().offset_2d(corner))
        except Exception:
            continue
        # pieces of a core that meet in one point give pockets that overlap: keep the first
        if pocket.area >= least and all(pocket.distance_to(other) > 0.1 for other in taken):
            taken.append(pocket)
            made.append(pocket.outer_wire())
    return made


def pattern_points(face, holes, pattern):
    box = face.bounding_box()
    step = min(90.0, max(25.0, sqrt(face.area) / 4))
    high = step * sqrt(3) / 2
    lattice = [((box.min.X + box.max.X) / 2 + (i + (j % 2) / 2) * step, (box.min.Y + box.max.Y) / 2 + j * high)
               for j in range(-ceil(box.size.Y / high / 2) - 1, ceil(box.size.Y / high / 2) + 2)
               for i in range(-ceil(box.size.X / step / 2) - 1, ceil(box.size.X / step / 2) + 2)]
    if pattern == "isogrid":
        return lattice
    points = [(x, y) for x, y, _ in holes]
    for side in face.outer_wire().edges():
        count = max(1, ceil(side.length / step))
        points += [(p.X, p.Y) for p in (side @ (i / count) for i in range(count + 1))]
    fixed_points = list(points)
    points += [p for p in lattice if face.is_inside((p[0], p[1], 0))
               and face.outer_wire().distance_to(Vertex(*p, 0)) > 0.45 * step
               and all(dist(p, q) > 0.6 * step for q in fixed_points)]
    return list({(round(x, 3), round(y, 3)): (x, y) for x, y in points}.values())


def cut_pattern(face, triangles, points, widths, corners, border, pads, holes, least):
    """The pocket wires: one in each triangle, clear of the border, the hole rings and the other holes."""
    message = "The rib is too wide for this outline; give a smaller rib or a smaller tool."
    inners, made = {}, []
    for triangle, corner in zip(triangles, corners):
        if corner not in inners:
            inners[corner] = Face(offset_wire(face.outer_wire(), -(border + corner), Kind.ARC, message))
        inner = inners[corner]
        offsets = [corner + widths[tuple(sorted((triangle[(i + 1) % 3], triangle[(i + 2) % 3])))] / 2
                   for i in range(3)]
        small = shrunk([points[i] for i in triangle], offsets)
        if small is None:
            continue
        core = Face(Wire.make_polygon([(x, y, 0) for x, y in small]))
        if (inner.distance_to(Vertex(*small[0], 0)) > 1e-6
                or core.outer_wire().distance_to(inner.outer_wire()) < 1e-6):
            core = core & inner
        cx, cy = (sum(p[k] for p in small) / 3 for k in (0, 1))
        reach = max(dist((cx, cy), p) for p in small)
        near = [disc(x, y, r + corner) for x, y, r in pads if dist((x, y), (cx, cy)) < reach + r + corner]
        for x, y, size, wire in holes:
            if dist((x, y), (cx, cy)) < reach + size + border + corner:
                near.append(Face(offset_wire(wire, border + corner, Kind.ARC, message)))
        if core is not None and near:
            core -= near
        made += rounded_pockets(core, corner, least)
    return made


def plate(outline, thickness, material, fixed, loads, keep=(), safety=2, tool=4, rib=None, pattern="truss",
          deflection=None):
    """The outline with pockets, the lightest that passes. See the module text for what is covered.

    fixed: holes that hold it, each (x, y, radius). loads: [((x, y, radius), (fx, fy) in N), ...]. keep: circles
    (x, y, radius) that stay solid. Returns .face, .before and .after (g), .safety, .deflection (mm), .rounds.
    """
    need(thickness > 0 and tool > 0 and safety > 0, "Thickness, tool and safety must be more than 0.")
    need(pattern in ("truss", "isogrid"), 'The pattern must be "truss" or "isogrid".')
    need(fixed, "Give at least one fixed hole that holds the plate.")
    need(loads and any(hypot(*f) > 0 for _, f in loads), "Give at least one load.")
    E, nu, strength, density = properties(material)
    face = one_face(outline)
    grid = Grid(face)
    base = segments(face.wires())
    grams = thickness * density * 1e-6
    margin, fine = MARGIN, Grid(face, 0.7 * grid.h)

    def run(lines, grid=grid, corner=CORNER):
        share = grid.fill(lines)
        vm, sig, moved, held = analyze(grid, share, thickness, E, nu, fixed, loads)
        counts = measured(grid, share, fixed, loads)
        peak = max(corner * highest(vm * counts, grid.h), bearing(thickness, list(loads) + held))
        buckling = column(E, thickness, share.sum() * grid.h ** 2, fixed, loads)
        return vm * counts, sig, share, moved, min(strength / max(peak, 1e-9), buckling)

    _, _, _, moved, reached = run(base, corner=1)
    need(reached >= safety, f"The full plate only reaches a safety of {reached:.2f}; use a thicker plate, "
                            "a stronger material or a smaller load.")
    need(deflection is None or moved <= deflection,
         f"The full plate already bends {moved:.3g} mm; use a thicker plate or allow more deflection.")
    before = face.area * grams
    best = SimpleNamespace(face=face, before=before, after=before, safety=reached, deflection=moved)
    rounds = best.rounds = [{"mass": before, "safety": reached, "note": "Full plate."}]

    wmin = rib or max(1.5, thickness)  # the least that a cutting service takes
    holes = []  # (x, y, size, wire) for the holes of the outline that have no ring of their own
    rings = [(c[0], c[1], c[2]) for c in list(fixed) + [c for c, _ in loads]]
    for wire in face.inner_wires():
        box, edge = wire.bounding_box(), wire.edges()[0]
        x, y = box.center().X, box.center().Y
        size = edge.radius if len(wire.edges()) == 1 and edge.geom_type == GeomType.CIRCLE else box.diagonal / 2
        if not any(dist((x, y), (p[0], p[1])) < 1e-3 for p in rings + list(keep)):
            holes.append((x, y, size, wire))
    points = pattern_points(face, rings + list(keep) + [(x, y, s) for x, y, s, _ in holes], pattern)
    need(len(points) >= 3, "The outline is too small for pockets.")
    triangles = [tuple(int(i) for i in s) for s in Delaunay(points).simplices]
    edges = sorted({tuple(sorted((t[i], t[(i + 1) % 3]))) for t in triangles for i in range(3)})
    widths = dict.fromkeys(edges, wmin * 2)
    border, ring = wmin * 2, max(wmin * 2, 3.0)
    corners = [max(tool / 2, 3.0)] * len(triangles)
    least = max(50.0, 4 * tool * tool)

    last = 0
    for _ in range(10):
        allow = strength / (safety * margin * CORNER)
        pads = [(x, y, r + max(ring, 0.4 * r)) for x, y, r in rings] + list(keep)
        try:
            wires = cut_pattern(face, triangles, points, widths, corners, border, pads, holes, least)
        except ValueError:
            break
        if not wires:
            break
        lines = np.vstack([base, segments(wires)])
        vm, sig, share, moved, reached = run(lines)
        made = Face(face.outer_wire(), face.inner_wires() + wires)
        mass = made.area * grams
        buckles, used, claimed = 0, {}, np.zeros(vm.shape, bool)
        for edge in edges:
            (ax, ay), (bx, by) = points[edge[0]], points[edge[1]]
            length, w = dist((ax, ay), (bx, by)), widths[edge]
            tx, ty = (bx - ax) / length, (by - ay) / length
            along = (grid.cx - ax) * tx + (grid.cy - ay) * ty
            across = np.abs((grid.cy - ay) * tx - (grid.cx - ax) * ty)
            cells = (along >= 0) & (along <= length) & (across <= w / 2 + grid.h) & (share >= 0.5)
            claimed |= cells
            ratio = vm[cells].max(initial=0) / allow
            middle = cells & (along > length / 4) & (along < 3 * length / 4) & (across <= w / 2)
            if middle.any():
                sx, sy, sxy = sig[middle].mean(0)
                push = -(sx * tx * tx + sy * ty * ty + 2 * sxy * tx * ty) * w * thickness
                if push > 0:
                    inertia = min(thickness * w ** 3, w * thickness ** 3) / 12
                    critical = pi * pi * E * inertia / (SLENDER * length) ** 2
                    over = push * safety / critical
                    buckles += over > 1
                    # in plane the strength against buckling grows with w cubed, across only with w
                    ratio = max(ratio, over ** (1 / 3) if w < thickness else over)
            used[edge] = ratio
        stiff = deflection is None or moved <= deflection
        previous = best.after
        passes = reached >= safety * margin and stiff and not buckles and made.is_valid
        if passes and mass < best.after:
            # one grid can flatter a stress peak, so a new best must also pass on a finer one
            check = run(lines, fine)[4]
            if check >= safety:
                best.face, best.after, best.deflection = made, mass, moved
                best.safety = min(reached, check)
                note = "Passes and is the lightest so far."
            else:
                passes, margin = False, margin * min(1.25, 1.03 * safety / check)
                note = f"A finer grid gives only {check:.2f}; widening ribs."
            reached = min(reached, check)
        elif passes:
            note = "Passes, but is not lighter."
        elif buckles:
            note = f"{buckles} ribs could buckle; widening them."
        else:
            note = "Too stressed or bends too much; widening ribs."
        rounds.append({"mass": mass, "safety": reached, "note": note})
        if best.after < before and (best.face is not made or mass > 0.99 * previous):
            break    # past the lightest one that passes, or gaining grams: more rounds only cost time

        changed = False
        for edge, ratio in used.items():
            factor = min(2.0, max(1.12, ratio ** 0.8)) if ratio > 1 else max(0.7, ratio ** 0.3) if ratio < 0.6 else 1
            if not stiff:
                factor = max(factor, min(1.6, sqrt(moved / deflection)) * (1.0 if ratio > 0.3 else 0.9))
            wide = max(wmin, widths[edge] * factor)
            changed |= abs(wide - widths[edge]) > 0.05
            widths[edge] = wide
        for i, t in enumerate(triangles):
            if max(used[tuple(sorted((t[j], t[(j + 1) % 3])))] for j in range(3)) > 1:
                corners[i] = min(round(corners[i] * 1.3, 2), max(3 * tool, 3.0))
        rest = vm[~claimed].max(initial=0) / allow
        # widening ribs did not help, so the peak sits in the border or a hole ring
        stuck = not passes and reached < 1.03 * last
        last = reached
        if rest > 1 or stuck or (not passes and max(used.values()) <= 1):
            grow = min(1.6, max(1.25, rest))
            border, ring, changed = border * grow, ring * grow, True
        elif rest < 0.5 and passes and (border > wmin or ring > wmin):
            border, ring, changed = max(wmin, border * 0.75), max(wmin, ring * 0.75), True
        if not changed and (passes or margin == MARGIN):
            break
    return best


# ---------------------------------------------------------------- tubes

def tube(width, height, wall, length, material, bending=(0, 0), shear=(0, 0), axial=0, torsion=0, keep=(),
         safety=2, tool=4):
    """A box tube with truss cutouts. bending (Mx, My) and torsion in N mm, shear (Fx, Fy) and axial in N.

    The loads count over the whole length. The deflection is that of a cantilever under the end moments, and the
    axial force counts as compression on that cantilever (Euler with a free end). The safety of a cut tube is
    its truss stress raised for the bending at the nodes. keep: [(from, to), ...] along the length stay closed.
    Returns .part, .before and .after (g), .safety, .deflection (mm), .rounds.
    """
    need(tool > 0 and safety > 0, "Tool and safety must be more than 0.")
    E, nu, strength, density = properties(material)
    solid = box_tube(width, height, wall, length)
    (mx, my), (fx, fy) = (abs(v) for v in bending), (abs(v) for v in shear)
    flow = abs(torsion) / (2 * (width - wall) * (height - wall))

    def section(chord):
        """Area and second moments of the four corner chords, leg width `chord`."""
        flange = 4 * chord * wall
        leg = max(chord - wall, 0)
        web = 4 * leg * wall
        ix = flange * ((height - wall) / 2) ** 2 + web * (height / 2 - wall - leg / 2) ** 2 + web * leg ** 2 / 12
        iy = (flange * ((width - chord) / 2) ** 2 + flange * chord ** 2 / 12
              + web * ((width - wall) / 2) ** 2)
        return flange + web, ix, iy

    def stress(area, ix, iy):
        return mx * height / 2 / ix + my * width / 2 / iy + abs(axial) / area

    iw, ih = width - 2 * wall, height - 2 * wall
    area = width * height - iw * ih
    ix, iy = (width * height ** 3 - iw * ih ** 3) / 12, (height * width ** 3 - ih * iw ** 3) / 12
    tau = max(fy / (2 * height * wall) + flow / wall, fx / (2 * width * wall) + flow / wall)
    full = strength / max(hypot(stress(area, ix, iy), sqrt(3) * tau), 1e-9)
    def euler(second):
        return pi * pi * E * second / (2 * length) ** 2 / abs(axial) if axial else float("inf")

    full = min(full, euler(min(ix, iy)))
    need(full >= safety, f"The full tube only reaches a safety of {full:.2f}; use a larger or thicker tube.")
    grams = density * 1e-6
    corner, least_width = tool / 2, max(1.5, wall / 2)
    allow = strength / (safety * MARGIN)
    result = SimpleNamespace(part=solid, face=None, before=solid.volume * grams, after=solid.volume * grams,
                             safety=full, deflection=(mx / ix + my / iy) * length ** 2 / (2 * E))
    rounds = result.rounds = [{"mass": result.before, "safety": full, "note": "Full tube."}]

    def size_wall(depth, force, chord, pitch):
        """(diagonal width, safety) of one wall of outside `depth`, or None if it cannot be cut."""
        free = depth - 2 * chord
        if free < tool:
            return None
        diagonal = hypot(free, pitch / 2)
        push = (force / 2 + flow * depth) * diagonal / free
        d = least_width
        while d < pitch / 2:
            inertia = min(wall * d ** 3, d * wall ** 3) / 12
            holds = min(strength * d * wall / NODE / max(push, 1e-9),
                        pi * pi * E * inertia / diagonal ** 2 / max(push, 1e-9))
            if holds >= safety * MARGIN:
                return d, holds
            d += 0.5
        return None

    best = None
    for pitch in (p * max(width, height) for p in (0.8, 1.0, 1.25, 1.6, 2.0, 2.5)):
        chord = max(least_width, 1.5 * wall + 1)
        while chord < min(width, height) / 2:
            a, cx_, cy_ = section(chord)
            sigma = stress(a, cx_, cy_)
            # twisting: the walls push the chord to and fro between their nodes
            twist = max(flow * depth / (depth - 2 * chord) for depth in (width, height)) * pitch / 2 / (a / 4)
            # a corner chord is an angle with legs `chord`: it buckles as a column between two nodes
            # (thin equal angle: least r^2 = chord^2 / 24) or as a leg with one free edge (plate factor 0.43)
            column = pi * pi * E * chord ** 2 / 24 / pitch ** 2
            leg = 0.43 * pi * pi * E / (12 * (1 - nu * nu)) * (wall / chord) ** 2
            holds = min(strength / max(NODE * sigma + TWIST * twist, 1e-9), min(column, leg) / max(sigma + twist, 1e-9),
                        euler(min(cx_, cy_)))
            if holds >= safety * MARGIN:
                break
            chord += 0.5
        else:
            continue
        sides = [size_wall(height, fy, chord, pitch), size_wall(width, fx, chord, pitch)]
        if None in sides:
            continue
        cutters = []
        for depth, across, (d, _), turn in ((height, width, sides[0], Vector(1, 0, 0)),
                                             (width, height, sides[1], Vector(0, 1, 0))):
            half = depth / 2 - chord
            count = int((length - 2 * chord) / (pitch / 2)) - 1
            if count < 1:
                continue
            start = (length - (count + 1) * pitch / 2) / 2
            for i in range(count):
                z, up = start + i * pitch / 2, 1 if i % 2 else -1
                tri = [(z, up * half), (z + pitch, up * half), (z + pitch / 2, -up * half)]
                small = shrunk(tri, [d / 2 + corner, d / 2 + corner, corner])
                if small is None:
                    continue
                zs = [p[0] for p in small]
                if any(min(zs) - corner < z1 and max(zs) + corner > z0 for z0, z1 in keep):
                    continue
                side = Vector(0, 0, 1).cross(turn)
                loop = Wire.make_polygon([Vector(0, 0, pz) + side * s for pz, s in small])
                core = Face(loop)
                pocket = Face(core.outer_wire().offset_2d(corner))
                if pocket.area < 4 * tool * tool:
                    continue
                cutters.append(extrude(pocket, amount=across / 2 + 1, dir=turn, both=True))
        if not cutters:
            continue
        made = solid - cutters
        if len(made.solids()) != 1:
            continue
        mass = made.volume * grams
        reached = min(holds, sides[0][1], sides[1][1], full)
        rounds.append({"mass": mass, "safety": reached,
                       "note": f"Bay {pitch:.0f} mm, chords {chord:.1f} mm passes."})
        if best is None or mass < best:
            best = mass
            a, jx, jy = section(chord)
            result.part, result.after, result.safety = made, mass, reached
            result.deflection = (mx / jx + my / jy) * length ** 2 / (2 * E)
    return result


# ---------------------------------------------------------------- search

def search(make, ranges, study, start=None, most=16):
    """The lightest values of `make` that pass strength.solve, with at most `most` solves.

    make(**values) gives the part, and study(part) puts a strength.study on it and returns it.
    ranges: {name: (low, high, step)}. Returns .part, .values, .rounds (volume in mm3, safety,
    buckling, frequency, note).
    """
    import strength

    top = {k: int((hi - lo) / step + 1e-9) for k, (lo, hi, step) in ranges.items()}

    def value(k, i):
        return round(ranges[k][0] + i * ranges[k][2], 9)

    now = {k: top[k] if start is None else max(0, min(top[k], round((start[k] - ranges[k][0]) / ranges[k][2])))
           for k in ranges}
    rounds, parts, solved = [], {}, {}

    def build(at):
        key = tuple(at.values())
        if key not in parts:
            try:
                parts[key] = make(**{k: value(k, i) for k, i in at.items()})
            except Exception:
                parts[key] = None
        return parts[key]

    def attempt(at):
        key = tuple(at.values())
        if key in solved:
            return solved[key]
        values = {k: value(k, i) for k, i in at.items()}
        part, got = build(at), None
        if part is not None:
            try:
                got = strength.solve(study(part))
            except Exception:
                got = None
        ok = bool(got and got.ok)
        rounds.append({"values": values, "volume": None if part is None else part.volume,
                       "safety": got.safety if got else None,
                       "buckling": getattr(got, "buckling", None), "frequency": getattr(got, "frequency", None),
                       "note": "Passes." if ok else "Fails." if got else "Could not be built or solved."})
        solved[key] = ok, got
        return ok, got

    ok, got = attempt(now)
    if not ok and start is not None:
        now = dict(top)
        ok, got = attempt(now)
    need(ok, "Even the start values fail; raise the upper ends of the ranges or lower the load.")
    base_part, base_safety = build(now), got.safety

    # one step down in each value: how much volume it saves for the safety it costs
    worth, high = {}, dict(now)
    for k in ranges:
        if high[k] == 0 or len(rounds) >= most:
            continue
        one = {**high, k: high[k] - 1}
        ok, got = attempt(one)
        saved = base_part.volume - build(one).volume if build(one) is not None else 0
        lost = base_safety - got.safety if got else base_safety
        worth[k] = (ok, saved / max(lost, 1e-9))

    for k in sorted(worth, key=lambda k: -worth[k][1]):
        if not worth[k][0]:
            continue
        low, hi = 0, now[k]
        # first try one step down, which passed with the start values
        guess = now[k] - 1
        while low < hi and len(rounds) < most:
            ok, _ = attempt({**now, k: guess})
            if ok:
                hi = guess
            else:
                low = guess + 1
            guess = (low + hi) // 2
        now[k] = hi
    return SimpleNamespace(part=build(now), values={k: value(k, i) for k, i in now.items()}, rounds=rounds)


# ---------------------------------------------------------------- machined pockets and printed shells

def pockets(part, face, floor, rib, tool, cell, keep=()):
    """The part with a grid of square pockets cut into a flat face, leaving `floor` below and `rib` between.

    keep: (x, y, radius) left solid, in the face's plane; on a face that looks up or down x and y are the
    world x and y. Pockets go at most 5 x tool deep and skip anything that would break into another feature.
    """
    need(min(floor, rib, tool, cell) > 0, "Floor, rib, tool and cell must be more than 0.")
    need(face.geom_type == GeomType.PLANE, "Pick a flat face for the pockets.")
    corner = tool / 2
    need(cell - rib >= tool, "The cell must be at least the rib plus the tool diameter.")
    normal = face.normal_at()
    side = (1, 0, 0) if abs(normal.X) < 0.9 else (0, 1, 0)
    flat = Plane(origin=normal * face.center().dot(normal), x_dir=Vector(side) - normal * Vector(side).dot(normal),
                 z_dir=normal)
    local = flat.to_local_coords(face)
    depth = min(5 * tool, -flat.to_local_coords(part).bounding_box().min.Z - floor)
    need(depth > 0, "The part is not thicker than the floor at this face; use a thinner floor.")
    message = "The face is too narrow for a pocket with these ribs."
    inner = Face(offset_wire(local.outer_wire(), -(rib + corner), Kind.ARC, message))
    avoid = [Face(offset_wire(w, rib + corner, Kind.ARC, message)) for w in local.inner_wires()]
    avoid += [disc(x, y, r + corner) for x, y, r in keep]
    box = local.bounding_box()
    nx, ny = ceil(box.size.X / cell), ceil(box.size.Y / cell)
    x0, y0 = (box.min.X + box.max.X - nx * cell) / 2, (box.min.Y + box.max.Y - ny * cell) / 2
    half = (cell - rib) / 2 - corner
    cutters = []
    for i in range(nx):
        for j in range(ny):
            x, y = x0 + (i + 0.5) * cell, y0 + (j + 0.5) * cell
            square = Face.make_rect(max(2 * half, 0.01), max(2 * half, 0.01), Plane((x, y, 0)))
            core = square & inner
            if core is not None and avoid:
                core -= avoid
            for wire in rounded_pockets(core, corner, 4 * corner * corner):
                pocket = Face(wire)
                cutter = flat.from_local_coords(extrude(pocket, amount=depth, dir=(0, 0, -1)))
                # the pocket with its rib and floor must be all material
                around = Face(wire.offset_2d(rib * 0.99))
                probe = flat.from_local_coords(extrude(around, amount=depth + floor * 0.99, dir=(0, 0, -1)))
                got = probe & part
                if got is not None and got.volume > probe.volume * (1 - 1e-5):
                    cutters.append(cutter)
    need(cutters, "No pocket fits on this face; use a smaller cell, rib, floor or tool.")
    made = part - cutters
    need(len(made.solids()) == 1, "The pockets would cut the part apart; use a thicker floor or rib.")
    return made.solids()[0]


def hollow(part, wall, rib, cell, openings=()):
    """A printed part as a shell with a square grid of ribs inside, running along Z. openings: faces left open."""
    need(min(wall, rib, cell) > 0 and cell > rib, "Wall, rib and cell must be more than 0, and cell over rib.")
    message = "This shape cannot be hollowed with that wall; use a thinner wall or a simpler shape."
    try:
        inside = offset(part, amount=-wall)
        shell = offset(part, amount=-wall, openings=list(openings)) if openings else part - inside
        need(shell.is_valid and 0 < shell.volume < part.volume and inside.volume < part.volume, message)
    except Exception as error:
        raise ValueError(message) from error
    box = part.bounding_box()
    mid = box.center()
    slabs = []
    for axis, size in ((0, box.size.X), (1, box.size.Y)):
        count = int(size / cell)
        for i in range(count):
            at = [mid.X, mid.Y, mid.Z]
            at[axis] += (i - (count - 1) / 2) * cell
            dims = [box.size.X + 2, box.size.Y + 2, box.size.Z + 2]
            dims[axis] = rib
            slabs.append(Pos(*at) * Box(*dims))
    if not slabs:
        return shell
    ribs = inside & Compound(slabs[0].fuse(*slabs[1:]).solids() if len(slabs) > 1 else slabs)
    made = shell + ribs if ribs is not None else shell
    need(made.is_valid and len(made.solids()) == 1, message)
    return made.solids()[0]
