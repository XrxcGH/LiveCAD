"""Exact shapes to triangles, shared between builds by the hash of the shape."""
import functools
import hashlib
import io
import itertools
import json
import math
import os
import re

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib_ToolTriangulatedShape
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_Box
from OCP.GCPnts import GCPnts_TangentialDeflection
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_CurveType as Curve, GeomAbs_SurfaceType as Surface
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum as Kind
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_FormatVersion
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as ShapeMap
from OCP.gp import gp_Trsf

FACE_TYPES = {Surface.GeomAbs_Plane: "plane", Surface.GeomAbs_Cylinder: "cylinder",
              Surface.GeomAbs_Cone: "cone", Surface.GeomAbs_Sphere: "sphere", Surface.GeomAbs_Torus: "torus"}


def submap(shape, kind):
    """Sub-shapes of one kind, numbered from 1 in OpenCascade order."""
    found = ShapeMap()
    TopExp.MapShapes_s(shape, kind, found)
    return found


def keys(found):
    return (found.FindKey(i) for i in range(1, found.Extent() + 1))


def xyz(p):
    return [p.X(), p.Y(), p.Z()]


def properties(shape, how):
    props = GProp_GProps()
    how(shape, props)
    return props.Mass(), xyz(props.CentreOfMass())


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return None if box.IsVoid() else [xyz(box.CornerMin()), xyz(box.CornerMax())]


def triangles(face):
    """Points, normals and triangle indices (from 0) of one meshed face, or None."""
    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face, location)
    if mesh is None:
        return None
    count = range(1, mesh.NbNodes() + 1)
    points = np.array([p.Coord() for p in map(mesh.Node, count)])
    BRepLib_ToolTriangulatedShape.ComputeNormals_s(face, mesh)
    normals = np.array([n.Coord() for n in map(mesh.Normal, count)])
    if not location.IsIdentity():
        trsf = location.Transformation()
        matrix = np.array([[trsf.Value(r, c) for c in range(1, 5)] for r in range(1, 4)])
        points, normals = points @ matrix[:, :3].T + matrix[:, 3], normals @ matrix[:, :3].T
    normals /= np.maximum(np.sqrt((normals * normals).sum(1)), 1e-12)[:, None]
    # by number: a loop over mesh.Triangles() takes 26 times as long
    index = np.array([t.Get() for t in map(mesh.Triangle, range(1, mesh.NbTriangles() + 1))], dtype=np.uint32) - 1
    if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
        normals = -normals
        index = index[:, [0, 2, 1]]
    return points, normals, index, mesh, location


def face_entry(face):
    surface = BRepAdaptor_Surface(face)
    kind = surface.GetType()
    area, center = properties(face, BRepGProp.SurfaceProperties_s)
    entry = {"type": FACE_TYPES.get(kind, "other"), "area": area, "center": center,
             "normal": None, "radius": None, "axis": None}
    if kind == Surface.GeomAbs_Cylinder:
        entry["radius"], entry["axis"] = surface.Cylinder().Radius(), xyz(surface.Cylinder().Axis().Direction())
    elif kind == Surface.GeomAbs_Cone:
        entry["axis"] = xyz(surface.Cone().Axis().Direction())
    elif kind == Surface.GeomAbs_Sphere:
        entry["radius"] = surface.Sphere().Radius()
    elif kind == Surface.GeomAbs_Torus:
        entry["radius"], entry["axis"] = surface.Torus().MajorRadius(), xyz(surface.Torus().Axis().Direction())
    return entry


def edge_entry(edge):
    entry = {"type": "other", "length": 0.0, "center": [0.0, 0.0, 0.0], "radius": None, "axis": None}
    if BRep_Tool.Degenerated_s(edge):
        entry["center"] = xyz(BRep_Tool.Pnt_s(TopExp.FirstVertex_s(edge)))
        return entry
    curve = BRepAdaptor_Curve(edge)
    entry["length"], entry["center"] = properties(edge, BRepGProp.LinearProperties_s)
    if curve.GetType() == Curve.GeomAbs_Line:
        entry["type"], entry["axis"] = "line", xyz(curve.Line().Direction())
    elif curve.GetType() == Curve.GeomAbs_Circle:
        circle = curve.Circle()
        entry.update(type="circle", radius=circle.Radius(), center=xyz(circle.Location()),
                     axis=xyz(circle.Axis().Direction()))
    return entry


def mesh_part(shape, deflection):
    BRepTools.Clean_s(shape)
    BRepMesh_IncrementalMesh(shape, deflection, False, 0.3, True)
    edges = submap(shape, Kind.TopAbs_EDGE)
    lines = [None] * edges.Extent()  # points along each edge; empty for seams
    positions, normals, indices, faces = [], [], [], []
    nodes = start = 0
    for found in keys(submap(shape, Kind.TopAbs_FACE)):
        face = TopoDS.Face(found)
        entry, mesh = face_entry(face), triangles(face)
        entry.update(start=start, count=0)
        faces.append(entry)
        if mesh is None:
            continue
        points, normal, index, triangulation, location = mesh
        positions.append(points)
        normals.append(normal)
        indices.append(index.ravel() + nodes)
        nodes += len(points)
        entry["count"] = index.size
        start += index.size
        if entry["type"] == "plane":
            entry["normal"] = normal[0].tolist()
        for e in keys(submap(face, Kind.TopAbs_EDGE)):
            edge, at = TopoDS.Edge(e), edges.FindIndex(e) - 1
            if BRep_Tool.IsClosed_s(edge, face):
                lines[at] = []
            elif lines[at] is None:
                polygon = BRep_Tool.PolygonOnTriangulation_s(edge, triangulation, location)
                if polygon is not None:
                    lines[at] = points[[polygon.Node(i) - 1 for i in range(1, polygon.NbNodes() + 1)]]
    segments, entries, start = [], [], 0
    for at, found in enumerate(keys(edges)):
        edge = TopoDS.Edge(found)
        points = lines[at]
        if BRep_Tool.Degenerated_s(edge):
            points = []
        elif points is None:  # a wire: no face to take the points from
            sampled = GCPnts_TangentialDeflection(BRepAdaptor_Curve(edge), 0.3, deflection)
            points = np.array([xyz(sampled.Value(i)) for i in range(1, sampled.NbPoints() + 1)])
        segment = np.stack([points[:-1], points[1:]], axis=1).ravel() if len(points) > 1 else np.zeros(0)
        segments.append(segment)
        entries.append({**edge_entry(edge), "start": start, "count": segment.size})
        start += segment.size

    def join(arrays, kind):
        return np.concatenate([np.asarray(a).ravel() for a in arrays] or [[]]).astype(kind)

    return (join(positions, "<f4"), join(normals, "<f4"), join(indices, "<u4"), join(segments, "<f4"),
            faces, entries)


def weighted_center(entries, weight):
    total = sum(e[weight] for e in entries)
    return [sum(e["center"][k] * e[weight] for e in entries) / total for k in range(3)] if total else None


def write(path, data):
    temporary = f"{path}.{os.getpid()}.part"
    with open(temporary, "wb") as f:
        f.write(data)
    os.replace(temporary, path)


def hex_color(rgb):
    return "#%02x%02x%02x" % tuple(round(v * 255) for v in tuple(rgb)[:3])


HEADERS = {}  # hash -> the JSON of its mesh
CHECKED = set()  # shape files that this process found whole: reading each one at every build would be slow


def placement(matrix):
    """TopLoc_Location of a model.json matrix."""
    if matrix is None:
        return TopLoc_Location()
    trsf = gp_Trsf()
    trsf.SetValues(*(matrix[row + 4 * column] for row in range(3) for column in range(4)))
    return TopLoc_Location(trsf)


def split(shape):
    """(the shape without its place, the place as 16 numbers column by column or None)."""
    location = shape.Location()
    plain = shape.Located(TopLoc_Location())
    trsf = location.Transformation()
    matrix = [trsf.Value(row, column) if row < 4 else float(column == 4)
              for column in range(1, 5) for row in range(1, 5)]
    moves = any(abs(value - (i % 5 == 0)) > 1e-12 for i, value in enumerate(matrix))  # not the identity
    return plain, matrix if moves else None


def read_header(path):
    with open(path, "rb") as f:
        return json.loads(f.read(int.from_bytes(f.read(4), "little")))


@functools.lru_cache(200)
def vertices(data, name):
    """Every point of a mesh: of its faces and of its lines, which is all a wire has."""
    faces, normals, lines = (HEADERS[name][k] for k in ("positions", "normals", "lines"))
    with open(os.path.join(data, "mesh", name), "rb") as f:
        f.seek(int.from_bytes(f.read(4), "little"), 1)
        floats = np.frombuffer(f.read(4 * (faces + normals + lines)), "<f4")
    return np.concatenate([floats[:faces], floats[faces + normals:]]).reshape(-1, 3)


def hashed(shape):
    """(the name of its mesh, its shape file, that without what differs between equal shapes) of a shape without place."""
    text = io.BytesIO()
    BRepTools.Write_s(shape, text, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_1)
    # The seven flags of each sub-shape record what was done to it, not what it is.
    stable = re.sub(rb"(?m)^[01]{7}\r?$", b"", text.getvalue())
    return hashlib.sha256(stable).hexdigest()[:32], text.getvalue(), stable


def mesh_of(shape, data):
    """The hash of a shape without place, meshing it only if no build has before. None if empty."""
    name, text, stable = hashed(shape)
    path = os.path.join(data, "mesh", name)
    if os.path.exists(path):
        try:
            HEADERS[name] = HEADERS.get(name) or read_header(path)
            if name not in CHECKED:
                with open(path + ".brep", "rb") as f:  # measuring and export read this one
                    if re.sub(rb"(?m)^[01]{7}\r?$", b"", f.read()) != stable:
                        raise ValueError("the shape file is damaged")
                CHECKED.add(name)
            for file in (path, path + ".brep"):  # in use again, so the next tidy leaves it
                os.utime(file)
            return name
        except (OSError, ValueError):
            pass  # damaged: write it again
    box = bounds(shape)  # slow, so not for a shape that is known
    if box is None:
        return None
    deflection = min(max(0.001 * math.dist(*box), 0.01), 0.5)
    write(path + ".brep", text)
    positions, normals, indices, lines, faces, edges = mesh_part(shape, deflection)
    solids = [properties(s, BRepGProp.VolumeProperties_s) for s in keys(submap(shape, Kind.TopAbs_SOLID))]
    solids = [{"volume": v, "center": c} for v, c in solids]
    header = {
        "volume": sum(s["volume"] for s in solids), "area": sum(f["area"] for f in faces),
        "center": (weighted_center(solids, "volume") or weighted_center(faces, "area")
                   or weighted_center(edges, "length")
                   or [(p + q) / 2 for p, q in zip(*box)]),
        "bbox": box, "valid": BRepCheck_Analyzer(shape, True, True).IsValid(),
        "positions": positions.size, "normals": normals.size, "lines": lines.size, "indices": indices.size,
        "faces": faces, "edges": edges,
    }
    encoded = json.dumps(header, allow_nan=False).encode()
    encoded += b" " * (-len(encoded) % 4)
    write(path, len(encoded).to_bytes(4, "little") + encoded
          + positions.tobytes() + normals.tobytes() + lines.tobytes() + indices.tobytes())
    HEADERS[name] = header
    return name


class Placer:
    """model.json entries for shapes in place; one mesh and one bounding box per distinct shape."""

    def __init__(self, data):
        self.data, self.seen, self.names = data, ShapeMap(), {}

    def entry(self, shape):
        """{mesh, matrix, bbox, center} of a placed shape, or None when there is nothing in it."""
        plain, matrix = split(shape)
        key = self.seen.Add(plain), plain.Orientation()
        if key not in self.names:
            self.names[key] = mesh_of(plain, self.data)
        name = self.names[key]
        if name is None:
            return None
        return {"mesh": name, **there(self.data, name, HEADERS[name], matrix)}


def there(data, name, header, matrix):
    """{matrix, bbox, center} of a mesh at that place."""
    box, center = header["bbox"], header["center"]
    if matrix:
        turn = np.array(matrix).reshape(4, 4).T
        turn, shift = turn[:3, :3], turn[:3, 3]
        # Corners are exact for quarter turns; otherwise the mesh points give the tight box.
        square = all(min(abs(v), abs(abs(v) - 1)) < 1e-9 for row in turn.tolist() for v in row)
        points = np.array(list(itertools.product(*zip(*box)))) if square else vertices(data, name)
        if not len(points):
            points = np.array(box)
        points = points @ turn.T + shift
        box = [points.min(0).tolist(), points.max(0).tolist()]
        center = (turn @ center + shift).tolist()
    return {"matrix": matrix, "bbox": box, "center": center}
