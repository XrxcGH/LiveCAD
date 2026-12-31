"""Flat patterns of one material and thickness, laid out on as few stock sheets as a greedy search finds."""
import math
import time

import build123d as b
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_TangentialDeflection
from scipy import fft, ndimage

CHORD = 0.05  # mm between a curve and the segments that stand for it
CELLS = 1.5e6


def _segments(face):
    """(outline and cutouts as an array of segments, how far the true outline may be from them)."""
    found, slack = [], 0.0
    for edge in face.edges():
        if edge.geom_type == b.GeomType.LINE:
            points = [edge.position_at(0), edge.position_at(1)]
        else:
            curve = GCPnts_TangentialDeflection(BRepAdaptor_Curve(edge.wrapped), 0.1, CHORD)
            points = [curve.Value(i) for i in range(1, curve.NbPoints() + 1)]
            points = [b.Vector(p.X(), p.Y(), p.Z()) for p in points]
            slack = 2 * CHORD  # the deflection is a target for splines, not a bound
        found += [((p.X, p.Y), (q.X, q.Y)) for p, q in zip(points, points[1:])]
    return np.array(found), slack


def _raster(segments, nx, ny, h):
    """Every cell that the part has any of: those its outline runs through, and those with their center inside."""
    mask = np.zeros((ny, nx), bool)
    crossings = np.zeros((ny, nx + 1), np.int32)
    for p, q in segments:
        way = q - p
        cuts = [np.array([0.0, 1.0])]
        for axis in (0, 1):
            if way[axis]:
                low, high = sorted((p[axis], q[axis]))
                cuts.append((np.arange(math.floor(low / h) + 1, math.ceil(high / h)) * h - p[axis]) / way[axis])
        cuts = np.sort(np.concatenate(cuts))
        middles = p + way * ((cuts[1:] + cuts[:-1]) / 2)[:, None]
        col, row = np.floor(middles / h).astype(int).T
        mask[np.clip(row, 0, ny - 1), np.clip(col, 0, nx - 1)] = True
        if way[1]:
            low, high = sorted((p[1], q[1]))
            row = np.arange(math.ceil(low / h - 0.5), math.ceil(high / h - 0.5))
            x = p[0] + ((row + 0.5) * h - p[1]) * way[0] / way[1]
            np.add.at(crossings, (row, np.clip(np.ceil(x / h - 0.5).astype(int), 0, nx)), 1)
    return mask | (np.cumsum(crossings, axis=1)[:, :nx] % 2 == 1)


def _turned(segments, slack, angle, h):
    """(mask, lower left corner of the mask in the face's turned coordinates, size of the part)."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    points = segments @ np.array([[c, s], [-s, c]])
    low = points.min((0, 1)) - slack
    size = points.max((0, 1)) + slack - low
    nx, ny = (max(1, math.ceil(v / h - 1e-7)) for v in size)
    return _raster(np.round(points - low, 9), nx, ny, h), low, size


def _grown(mask, need, h):
    """(the cells another part must stay out of, how many cells that reaches past the mask)."""
    reach = math.ceil(need / h) + 1
    step = np.maximum(np.abs(np.arange(-reach, reach + 1)) - 1, 0) * h
    disk = np.hypot(step[:, None], step[None, :]) < need - 1e-9
    disk[reach, reach] = True
    return ndimage.binary_dilation(np.pad(mask, reach), disk), reach


def _search(sheet, turns, floor, reach):
    """(right end, top, column, row, turn) of the free place that ends furthest left, else None."""
    grid = sheet["grid"]
    height, width = grid.shape
    widest = max(mask.shape[1] for mask, *_ in turns.values())
    # an earlier copy took the best place there was, so no later one ends left of it
    start = max(0, floor - widest)
    part = grid[:, start:min(width, sheet["right"] + reach + widest + 1)]
    shape = fft.next_fast_len(height, True), fft.next_fast_len(part.shape[1], True)
    taken = fft.rfft2(part.astype(np.float32), shape)
    best = None
    for turn, (mask, *_) in turns.items():
        ny, nx = mask.shape
        if ny > height or nx > part.shape[1]:
            continue
        overlap = fft.irfft2(taken * np.conj(fft.rfft2(mask.astype(np.float32), shape)), shape)
        free = overlap[:height - ny + 1, :part.shape[1] - nx + 1] < 0.5
        while free.any():
            col = int(free.any(0).argmax())
            row = int(free[:, col].argmax())
            found = start + col + nx, row + ny, start + col, row, turn
            if best is not None and found >= best:
                break
            if not (part[row:row + ny, col:col + nx] & mask).any():  # the FFT only proposes
                best = found
                break
            free[row, col] = False
    return best


def _put(sheet, grown, reach, col, row):
    grid = sheet["grid"]
    x0, y0 = col - reach, row - reach
    x1, y1 = min(grid.shape[1], x0 + grown.shape[1]), min(grid.shape[0], y0 + grown.shape[0])
    grid[max(0, y0):y1, max(0, x0):x1] |= grown[max(0, -y0):y1 - y0, max(0, -x0):x1 - x0]


def nest(pieces, sheet, gap=5.0, edge=10.0, turns=(0, 90, 180, 270), seconds=20):
    """Lay [(flat face, count)] out on sheets of (width, height) mm.

    {"sheets": [{"places": [(piece, degrees counterclockwise, x, y)], "used": share}], "left": [piece]}
    A placed face is face.moved(b.Location((x, y, 0), (0, 0, angle))). `left` fits on no empty sheet.
    """
    deadline = time.monotonic() + seconds
    across, up = (v - 2 * edge for v in sheet)
    if gap < 0 or edge < 0 or min(across, up) <= 0:
        raise ValueError(f"a {sheet[0]:g} x {sheet[1]:g} mm sheet has no room with edge {edge:g} and gap {gap:g}")
    h = max(1.0, math.sqrt(sheet[0] * sheet[1] / CELLS))
    width, height = int(across / h + 1e-7), int(up / h + 1e-7)
    faces = [face for face, _ in pieces]
    outlines = [_segments(face) for face in faces]
    slackest = max((slack for _, slack in outlines), default=0)
    areas = [face.area for face in faces]
    sheets, left = [], []
    shelf = None  # [sheet, column, row, height of the row] once time is up

    def new(closed=False):
        sheets.append({"grid": np.zeros((height, width), bool), "right": 0, "places": [], "area": 0, "closed": closed})
        return sheets[-1]

    def place(target, i, angle, x, y):
        target["places"].append((i, angle, float(x), float(y)))
        target["area"] += areas[i]

    for i in sorted(range(len(pieces)), key=lambda i: (-areas[i], i)):
        count = pieces[i][1]
        if count < 1:
            continue
        segments, slack = outlines[i]
        every = {angle: _turned(segments, slack, angle, h) for angle in turns}
        fitting, seen = {}, set()
        for angle, (mask, low, size) in every.items():
            key = mask.shape, mask.tobytes()
            if mask.shape[0] <= height and mask.shape[1] <= width and key not in seen:
                seen.add(key)
                fitting[angle] = mask, low, size
        if not fitting:
            # the cells round up, so a part that only just fits gets a sheet of its own
            alone = next(((a, low) for a, (_, low, size) in every.items()
                          if size[0] <= across + 1e-7 and size[1] <= up + 1e-7), None)
            if alone is None:
                left.append(i)
                continue
            for _ in range(count):
                place(new(closed=True), i, alone[0], *(edge - alone[1]))
            continue

        grown = {angle: _grown(mask, gap + slack + slackest, h) for angle, (mask, *_) in fitting.items()}
        reach = next(iter(grown.values()))[1]
        floors, full = {}, set()
        for _ in range(count):
            if time.monotonic() > deadline:
                angle = min(fitting, key=lambda a: fitting[a][0].shape)
                mask, low, _ = fitting[angle]
                ny, nx = mask.shape
                space = math.ceil((gap + slack + slackest) / h - 1e-7)
                if shelf and shelf[1] + nx > width:
                    shelf = [shelf[0], 0, shelf[2] + shelf[3] + space, 0]
                if not shelf or shelf[2] + ny > height:
                    shelf = [new(closed=True), 0, 0, 0]
                target, col, row, tall = shelf
                place(target, i, angle, *(edge + np.array([col, row]) * h - low))
                shelf = [target, col + nx + space, row, max(tall, ny)]
                continue
            for n, target in enumerate(sheets):
                if target["closed"] or n in full:
                    continue
                best = _search(target, fitting, floors.get(n, 0), reach)
                if best:
                    break
                full.add(n)
            else:
                n, target = len(sheets), new()
                angle = min(fitting, key=lambda a: fitting[a][0].shape[::-1])
                ny, nx = fitting[angle][0].shape
                best = nx, ny, 0, 0, angle
            right, _, col, row, angle = best
            floors[n] = right
            target["right"] = max(target["right"], right)
            _put(target, grown[angle][0], reach, col, row)
            place(target, i, angle, *(edge + np.array([col, row]) * h - fitting[angle][1]))

    area = sheet[0] * sheet[1]
    return {"sheets": [{"places": s["places"], "used": s["area"] / area} for s in sheets], "left": left}
