"""Reads how a part was made. Standard library only: the server and its workers both ask."""
import json
import math
import re

MESH = re.compile(r"[0-9a-f]{32}")
READ = set()  # step meshes whose header was read: after that it is enough that they are there


def read_steps(folder, name, tube):
    """The steps that NAME.steps in the mesh folder holds for a part, or None: none, damaged, or made for a tube when
    the part is none (or the other way round)."""
    try:
        kept = json.loads((folder / f"{name}.steps").read_bytes())
        for step in kept["steps"]:
            mesh, matrix = step["mesh"], step["matrix"]
            if not MESH.fullmatch(mesh) or not (matrix is None or len(matrix) == 16 and all(map(math.isfinite, matrix))):
                return None
            if mesh in READ:
                (folder / mesh).stat()
            else:
                with open(folder / mesh, "rb") as f:
                    json.loads(f.read(int.from_bytes(f.read(4), "little")))
                READ.add(mesh)
        return kept["steps"] if tube is None or kept["tube"] == tube else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return None
