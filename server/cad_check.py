"""Can the parts of a kept build be made, and do they fit together? In slices, so that questions can come between."""
import hashlib
import json
import os
import time
from pathlib import Path

from cad_bolts import bolts
from cad_fit import fit
from cad_making import check as made
from cad_mesh import write
from cad_motion import sweep
from cad_processes import PROCESSES
from cad_query import Build

KEPT = 50_000  # answers
# Answers of other rules than these are not used again.
RULES = hashlib.md5(b"".join(Path(__file__).with_name(f"cad_{m}.py").read_bytes()
                             for m in ("making", "fit", "motion", "bolts"))).hexdigest()


def kept_answers(folder):
    """What earlier checks of these rules found, or nothing."""
    try:
        with open(os.path.join(folder, "checks.json"), "rb") as f:
            kept = json.load(f)
        return kept if kept.pop("rules", None) == RULES else {}
    except (OSError, ValueError):
        return {}


def check(job):
    """The findings of build `job["build"]`; `left` is above 0 while there is more to look at."""
    end = time.monotonic() + job["seconds"]
    build, file = Build(job["data"], job["build"]), os.path.join(job["data"], "checks.json")
    kept = kept_answers(job["data"])
    making, left = {}, 0
    for ref, part in build.parts.items():
        process = part.get("process")
        if process in (None, "bought", "wire"):
            continue
        limits = job["limits"].get(process)
        material = part.get("material") if process in ("bend", "router") else None  # the others do not depend on it
        key = json.dumps(["made", part["mesh"], process, limits, material], sort_keys=True)
        if key not in making:
            if key not in kept and time.monotonic() < end:
                kept[key] = made(build.raw(ref), process, limits, material)
            making[key] = {"refs": [], "process": process, "name": PROCESSES[process], "findings": kept.get(key)}
            left += key not in kept
        making[key]["refs"].append(ref)
    screws = bolts(build, kept, max(0.0, end - time.monotonic()), job.get("materials", {}))
    found = fit(build, kept, max(0.0, end - time.monotonic()), screws["told"])
    ways = sweep(build, kept, max(0.0, end - time.monotonic())) if not found["left"] else {"motion": [], "unclosed": set(), "left": bool(build.joints.all)}
    unclosed = found["unclosed"] | ways["unclosed"]
    # an open surface always, and no drawn line
    unclosed = [ref for ref in build.parts if (header := build.header(ref))["area"] and (ref in unclosed or not header["volume"])]
    while len(kept) > KEPT:
        del kept[next(iter(kept))]
    write(file, json.dumps({**kept, "rules": RULES}).encode())
    return {"making": [m for m in making.values() if m["findings"]], "overlaps": found["overlaps"],
            "loose": found["loose"], "unclosed": unclosed, "motion": ways["motion"],
            # only a model with screws has it
            **({"screws": {key: screws[key] for key in ("findings", "checked", "skipped", "whole") if key in screws}}
               if screws["checked"] or screws["skipped"] else {}),
            "left": left + screws["left"] + found["left"] + ways["left"]}
