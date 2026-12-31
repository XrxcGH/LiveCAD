"""What server/physics.py needs of a build: every part's mass, inertia, place, and triangles.

Mass is in kg, lengths are in mm, inertia is in kg mm2 about the center of mass, in the mesh's own coordinates.
"""
import json
import os

import manifold3d
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from cad_mesh import xyz


def volume_properties(build, ref):
    """(volume, center, inertia per unit of volume) from the exact shape, whatever its place."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(build.raw(ref), props)
    matrix = props.MatrixOfInertia()  # about the center of mass
    inertia = np.array([[matrix.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    return props.Mass(), xyz(props.CentreOfMass()), inertia / props.Mass()


def triangles(build, ref):
    """(points, triangles) of the display mesh, with the points that faces share joined."""
    header = build.header(ref)
    with open(os.path.join(build.data, "mesh", build.part(ref)["mesh"]), "rb") as f:
        f.seek(int.from_bytes(f.read(4), "little"), 1)
        floats = np.frombuffer(f.read(4 * (header["positions"] + header["normals"] + header["lines"])), "<f4")
        index = np.frombuffer(f.read(4 * header["indices"]), "<u4")
    points = floats[:header["positions"]].reshape(-1, 3)
    _, first, weld = np.unique(np.rint(points * 1e4).astype(np.int64), axis=0, return_index=True, return_inverse=True)
    faces = weld.reshape(-1)[index].reshape(-1, 3)
    return points[first], faces[(faces != np.roll(faces, 1, axis=1)).all(axis=1)]


def bodies(build, out, densities=None):
    """Write the file `out`, an npz with a JSON description and the meshes. `densities` wins over those in the script."""
    parts, arrays, meshes, lacking = [], {}, {}, []
    for ref, part in build.parts.items():
        if build.header(ref)["volume"] <= 0:
            continue  # a sketch or a bare edge: nothing to weigh or to hit
        density = part.get("density") if densities is None else densities.get(ref)
        if not density:
            lacking.append(ref)
            continue
        name = part["mesh"]
        if name not in meshes:
            volume, center, inertia = volume_properties(build, ref)
            points, faces = triangles(build, ref)
            hull = manifold3d.Manifold.hull_points(points).volume()
            meshes[name] = volume, center, inertia
            arrays[f"v_{name}"], arrays[f"f_{name}"] = points, faces
            arrays[f"h_{name}"] = np.array(hull / volume)  # how far it is from convex
        volume, center, inertia = meshes[name]
        mass = volume * density / 1e6
        parts.append({"ref": ref, "label": part["label"], "unit": part.get("unit"), "mesh": name, "mass": mass,
                      "center": center, "inertia": (inertia * mass).tolist(), "matrix": part["matrix"],
                      "joint": build.joints.body[ref], "wire": bool(part.get("wire"))})
    if lacking:
        more = f" and {len(lacking) - 5} more" if len(lacking) > 5 else ""
        raise ValueError(f"These parts have no mass: {', '.join(lacking[:5])}{more}. Set part.material on each.")
    if not parts:
        raise ValueError("The model has no solid part to simulate.")
    described = {"parts": parts, "joints": list(build.joints.all.values()), "cache": os.path.join(build.data, "mesh")}
    with open(out, "wb") as f:
        np.savez(f, described=json.dumps(described), **arrays)
