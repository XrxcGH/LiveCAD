"""What a request may contain, and the small names the other modules share."""
import re
from decimal import Decimal

SUFFIXES = (".py", ".step", ".stp", ".brep")
EXPORTS = ("step", "stl", "3mf", "glb", "brep", "dxf", "csv", "pdf")
NAMED = ("dxf", "csv", "pdf")  # those that say what a material is called
FLAT = ("laser", "waterjet", "router", "bend")  # processes that start from a flat sheet
COLOR = re.compile(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,30}")
CLIENT = re.compile(r"[A-Za-z0-9-]{1,40}")
FACE = re.compile(r"(.*)#face([1-9][0-9]{0,8})", re.DOTALL)
MESH = re.compile(r"[0-9a-f]{32}")
RECORDED = ("camera", "hidden", "ghost", "highlight", "section", "explode", "mode", "pose")


class Bad(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def need(ok, what):
    if not ok:
        raise Bad(what)


def number(v, most=1e12):
    return type(v) in (int, float) and abs(v) < most  # also refuses nan and inf


def vector(v, n=3):
    return type(v) is list and len(v) == n and all(map(number, v))


def strings(v):
    return type(v) is list and all(type(s) is str for s in v)


def keys(v, required, optional=()):
    return type(v) is dict and set(required) <= set(v) <= set(required) | set(optional)


VIEW_CHECKS = {
    "camera": lambda v: v is None or (
        keys(v, ("position", "target", "up", "height", "projection"))
        and vector(v["position"]) and vector(v["target"]) and vector(v["up"])
        and number(v["height"]) and v["height"] > 0 and v["projection"] in ("orthographic", "perspective")),
    "goto": lambda v: v is None or (
        keys(v, (), ("view", "orbit", "zoom", "fit"))
        and v.get("view", "iso") in ("iso", "front", "back", "left", "right", "top", "bottom")
        and ("orbit" not in v or vector(v["orbit"], 2))
        and ("zoom" not in v or (number(v["zoom"]) and v["zoom"] > 0))
        and ("fit" not in v or strings(v["fit"]))),
    "hidden": strings,
    "ghost": strings,
    "selection": strings,
    "highlight": lambda v: type(v) is dict and all(type(c) is str and COLOR.fullmatch(c) for c in v.values()),
    "section": lambda v: v is None or (
        keys(v, ("axis", "offset", "flip")) and v["axis"] in ("x", "y", "z")
        and number(v["offset"]) and type(v["flip"]) is bool),
    "explode": lambda v: number(v) and 0 <= v <= 1,
    "mode": lambda v: v in ("shaded", "plain", "wireframe", "xray"),
    "pose": lambda v: type(v) is dict and all(number(n) for n in v.values()),
    "stress": lambda v: v is None or type(v) is str,
    "compare": lambda v: number(v) and 0 <= v <= 1,
    "moves": lambda v: type(v) is dict and all(
        keys(m, ("position", "rotation")) and vector(m["position"]) and vector(m["rotation"]) for m in v.values()),
}


LOOK_CHECKS = {
    "material": lambda v: type(v) is str and len(v) <= 100,
    "density": lambda v: number(v) and v > 0,
    "color": lambda v: type(v) is str and bool(re.fullmatch(r"#(?:[0-9a-fA-F]{3}){1,2}", v)),
    "opacity": lambda v: number(v) and 0.1 <= v <= 1,
}


FILM = {"from": None, "to": None, "speed": None, "seconds": None, "gap": 2, "camera": "orbit",
        "size": [1920, 1080], "fps": 30, "captions": True, "specs": True, "background": "light", "colors": "materials", "motion": False, "steps": False}


FILM_CHECKS = {
    "from": lambda v: v is None or (type(v) is int and 0 < v < 10 ** 9),
    "to": lambda v: v is None or (type(v) is int and 0 < v < 10 ** 9),
    "speed": lambda v: v is None or (number(v) and v > 0),
    "seconds": lambda v: v is None or (number(v) and 0 < v <= 3600),
    "gap": lambda v: v is None or (number(v) and 0 < v <= 3600),
    "camera": lambda v: v in ("orbit", "follow", "grow", "still", "recorded"),
    "size": lambda v: type(v) is list and len(v) == 2 and all(type(n) is int and 64 <= n <= 4096 and not n % 2
                                                            for n in v),
    "fps": lambda v: type(v) is int and 1 <= v <= 60,
    "captions": lambda v: type(v) is bool,
    "specs": lambda v: type(v) is bool,
    "steps": lambda v: type(v) is bool,
    "background": lambda v: v in ("light", "dark"),
    "colors": lambda v: v in ("materials", "assemblies"),
    "motion": lambda v: type(v) is bool or v == "simulation" or type(v) is list and 0 < len(v) <= 200 and all(map(VIEW_CHECKS["pose"], v)),
}


SCENE_CHECKS = {
    "view": lambda v: v in ("iso", "front", "back", "left", "right", "top", "bottom"),
    "refs": strings,
    "explode": VIEW_CHECKS["explode"],
    "section": VIEW_CHECKS["section"],
    "background": lambda v: v in ("white", "light", "dark"),
}


def new_view():
    return {"camera": None, "goto": None, "hidden": [], "ghost": [], "highlight": {}, "selection": [],
            "section": None, "explode": 0, "mode": "shaded", "by": "person", "compare": 0, "moves": {}, "pose": {}, "stress": None}


def failure(message):
    return {"message": message, "file": None, "line": None, "traceback": ""}


def wrong_pose(joint, value):
    """Why a joint cannot stand at this value, or None."""
    name, limits = joint["name"], joint["limits"]
    if joint["follows"]:
        return f"{name} follows {joint['follows'][0]}: move that one"
    if limits and not limits[0] - 1e-6 <= value <= limits[1] + 1e-6:
        return f"{name} goes from {limits[0]:g} to {limits[1]:g}, not to {value:g}"


def same_name(name):
    """What two names of a requirement have in common when they are the same one."""
    return " ".join(name.split()).casefold()


def required(summary, mass):
    """What the script of a build requires, each with how it came out: the measured ones, and the mass limits with a name."""
    found = list(summary.get("requirements", ()))
    for one in (mass or {}).get("limits", ()):
        if "name" in one:
            by, unit = (1, "g") if one["max"] < 1000 else (1000, "kg")
            for digits in range(6, 16):  # one that is over never reads as if it were not
                weight, most = (f"{Decimal(f'{one[key] / by:.{digits}g}'):f}" for key in ("mass", "max"))
                if weight != most or one["mass"] <= one["max"]:
                    break
            lacking = f", without {one['missing']} of its parts that have no mass" if one["missing"] else ""
            found.append({"name": one["name"], "ref": one["ref"], "ok": False if one["mass"] > one["max"] else None if one["missing"] else True,
                          "text": f"{weight} {unit}, at most {most}{lacking}"})
    return found


def part_of(ref):
    return ref.split("#", 1)[0]


def sources(study):
    """What strength.from_run said of the loads that it took from a simulation, each once."""
    found = [load["from"] for load in study["loads"] if "from" in load]
    return [one for i, one in enumerate(found) if one not in found[:i]]


def studied_runs(parts):
    """The names of the runs that the studies of these parts take their loads from."""
    return {source["run"] for part in parts.values() if part.get("study") for source in sources(part["study"])}
