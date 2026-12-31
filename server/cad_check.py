"""Can the parts of a kept build be made, and do they fit together? In slices, so that questions can come between."""
import json
import os
import time

from cad_fit import fit
from cad_making import check as made
from cad_mesh import write
from cad_motion import sweep
from cad_processes import PROCESSES
from cad_query import Build

KEPT = 50_000  # answers


def check(job):
    """The findings of build `job["build"]`; `left` is above 0 while there is more to look at."""
    end = time.monotonic() + job["seconds"]
    build, file = Build(job["data"], job["build"]), os.path.join(job["data"], "checks.json")
    try:
        with open(file, "rb") as f:
            kept = json.load(f)
    except (OSError, ValueError):
        kept = {}
    making, left = {}, 0
    for ref, part in build.parts.items():
        process = part.get("process")
        if process in (None, "bought", "wire"):
            continue
        limits = job["limits"].get(process)
        key = json.dumps(["made", part["mesh"], process, limits], sort_keys=True)
        if key not in making:
            if key not in kept and time.monotonic() < end:
                kept[key] = made(build.raw(ref), process, limits)
            making[key] = {"refs": [], "process": process, "name": PROCESSES[process], "findings": kept.get(key)}
            left += key not in kept
        making[key]["refs"].append(ref)
    found = fit(build, kept, max(0.0, end - time.monotonic()))
    ways = sweep(build, kept, max(0.0, end - time.monotonic())) if not found["left"] else {"motion": [], "left": bool(build.joints.all)}
    while len(kept) > KEPT:
        del kept[next(iter(kept))]
    write(file, json.dumps(kept).encode())
    return {"making": [m for m in making.values() if m["findings"]], "overlaps": found["overlaps"],
            "loose": found["loose"], "motion": ways["motion"], "left": left + found["left"] + ways["left"]}
