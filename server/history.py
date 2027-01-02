"""What is kept in the data folder: builds, activity and view changes, and its limits."""
import contextlib
import json
import os
import re
import shutil
import sys
import time

from checks import RECORDED, number

DISK_LIMIT = 1_000_000_000
NUMBERED = re.compile(r"^[A-Z][A-Z0-9]{1,5}-\d{2,5}\s+")  # the part number before a name
PUBLIC = ("id", "time", "path", "name", "seconds", "summary", "change", "mass")


def lock(folder, wait=0):
    """A handle that holds the folder until this process ends, or None when another still holds it after `wait` s."""
    deadline = time.monotonic() + wait
    while not (handle := try_lock(folder)) and time.monotonic() < deadline:
        time.sleep(0.2)
    return handle


def try_lock(folder):
    handle = open(folder / "lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def read_lines(path, key):
    """The records of a JSON lines file that have a number under `key`; a damaged line is skipped."""
    found = []
    try:
        with open(path, "rb") as f:
            for line in f:
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if type(record) is dict and number(record.get(key)):
                    found.append(record)
    except OSError:
        pass
    return found


def add_line(path, record):
    try:
        with open(path, "a+b") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                cut = f.read(1) != b"\n"  # a line was cut off: start a new one
            else:
                cut = False
            f.write((b"\n" if cut else b"") + json.dumps(record).encode() + b"\n")
    except OSError as e:
        print(f"could not write {path}: {e}", file=sys.stderr)


def mesh_names(file):
    return {p["mesh"] for p in json.loads(file.read_bytes())["parts"]}


def read_entry(folder):
    """The history entry of a kept build, or None when it is damaged or half written."""
    try:
        entry = json.loads((folder / "entry.json").read_bytes())
        meshes = mesh_names(folder / "model.json")
        try:
            meshes |= mesh_names(folder / "diff.json")
        except OSError:
            pass  # none was made, or it is held
        except (ValueError, KeyError, TypeError, RecursionError):
            (folder / "diff.json").unlink(missing_ok=True)  # the next request makes it again
        if folder.name != f"b{int(entry['id'])}" or not all(k in entry for k in (*PUBLIC, "previous")):
            return None
        return {**entry, "meshes": meshes}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def facts(part, mesh):
    return [mesh["volume"], mesh["area"], *part["center"], *part["bbox"][0], *part["bbox"][1]]


UNMOVED = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def placed(part, mesh, table="faces"):
    """The faces or edges where they are, in an order that does not depend on how the shape was made."""
    m = part["matrix"] or UNMOVED

    def turn(v, move):
        return [m[row] * v[0] + m[row + 4] * v[1] + m[row + 8] * v[2] + move * m[row + 12] for row in range(3)]

    found = [(f["type"], [f["area" if table == "faces" else "length"], *turn(f["center"], 1),
                          *(turn(f["normal"], 0) if f.get("normal") else ()), f["radius"] or 0]) for f in mesh[table]]
    return sorted(found, key=lambda f: (f[0], [round(v, 4) for v in f[1]]))


def compare(old, new, mesh):
    """added / removed / changed refs between two builds' parts. The same shape at the same place under another name, as
    when more copies of it come before it in the script, is none of them. renamed: what now stands for another part."""
    def near(x, y):
        return abs(x - y) <= 1e-6 * max(1.0, abs(x), abs(y))

    def differs(a, b):
        meshes = mesh(a["mesh"]), mesh(b["mesh"])
        if not all(map(near, facts(a, meshes[0]), facts(b, meshes[1]))):
            return True
        if (a["mesh"], a["matrix"]) == (b["mesh"], b["matrix"]):
            return False
        # A moved hole keeps volume, area, center and box: only the faces show it.
        # A sheet's hole moves no face, only edges. A solid's edges also tell how it was made, so they are not asked.
        for table in ("faces",) if meshes[0]["volume"] else ("faces", "edges"):
            x, y = placed(a, meshes[0], table), placed(b, meshes[1], table)
            if len(x) != len(y) or any(
                    p[0] != q[0] or len(p[1]) != len(q[1]) or any(abs(i - j) > 1e-3 for i, j in zip(p[1], q[1]))
                    for p, q in zip(x, y)):
                return True
        return False

    def spot(part):
        return part["mesh"], *(round(v, 5) + 0.0 for v in part["matrix"] or UNMOVED)

    moved = {r for r in {**old, **new} if not (r in old and r in new and spot(old[r]) == spot(new[r]))}
    there = {}
    for r in old:
        if r in moved:
            there.setdefault(spot(old[r]), []).append(r)
    was = {r: there[spot(new[r])].pop() for r in new if r in moved and there.get(spot(new[r]))}
    before, now = old.keys() - set(was.values()), new.keys() - was.keys()
    return {"added": [r for r in new if r in now and r not in before], "removed": [r for r in old if r in before and r not in now],
            "changed": [r for r in new if r in now and r in before and differs(old[r], new[r])],
            "renamed": [r for r in new if r in moved and r in old and not (r in now and r in before)]}


def size(folder, counted=None):
    """Bytes of the meshes and of the folders in `counted`. Logs do not count: they must never cost a build."""
    total = 0
    with os.scandir(folder) as found:
        for item in found:
            if item.name == "log.txt" or (counted is not None and item.name not in counted):
                continue
            try:
                total += size(item.path) if item.is_dir(follow_symlinks=False) else item.stat().st_size
            except OSError:
                pass
    return total


def few(refs, most=3):
    names = [r.rsplit("/", 1)[-1] for r in refs]
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def named(refs):
    """What refs are called in one short line: "Front Plate", "Ball Bearing ×6", or "94 parts of Drive Train"."""
    names = {NUMBERED.sub("", re.sub(r"~\d+(?=#|$)", "", r.rsplit("/", 1)[-1])).replace("#", ", ") for r in refs}
    if len(names) == 1:
        return names.pop() + (f" ×{len(refs)}" if len(refs) > 1 else "")
    inside = os.path.commonprefix([r.split("/")[:-1] for r in refs])
    kind = "faces" if all("#face" in r for r in refs) else "parts"
    return f"{len(refs)} {kind}" + (f" of {NUMBERED.sub('', inside[-1])}" if len(inside) > 1 else "")


def built_text(summary, change):
    """(line, detail) for a build."""
    if not change:
        return f"Built {summary['parts']} part{'s' if summary['parts'] != 1 else ''}", ""
    gone = summary.get("dropped")
    did = [(word, change[word]) for word in ("added", "changed", "removed") if change[word]]
    text = ", ".join(f"{word} {named(refs)}" for word, refs in did) or "no change"
    detail = [f"{word.capitalize()}: {few(refs, 20)}" for word, refs in did]
    if abs(change["volume"]) >= 0.5:
        detail.append(f"Volume: {change['volume']:+.0f} mm³")
    return text[0].upper() + text[1:] + (f". Requirements gone: {', '.join(gone)}" if gone else ""), "\n".join(detail)


class History:
    """The part of the app that records and forgets."""

    def say(self, kind, text, by="server", refs=(), ok=True, build=None, detail=""):
        """Add a line to the activity. Call with the lock held."""
        self.said += 1
        line = {"id": self.said, "time": time.time(), "kind": kind, "by": by, "text": text[:500],
                "detail": detail[:2000], "refs": list(refs)[:100], "ok": ok, "build": build}
        self.activity.append(line)
        add_line(self.data / "activity.jsonl", line)
        return line

    def mesh(self, name):
        """The JSON of a mesh."""
        if name not in self.headers:
            with open(self.data / "mesh" / name, "rb") as f:
                self.headers[name] = json.loads(f.read(int.from_bytes(f.read(4), "little")))
        return self.headers[name]

    def part_mesh(self, ref):
        return self.mesh(self.parts[ref]["mesh"]) if ref in self.parts else None

    def load_model(self, number_):
        return json.loads((self.data / f"b{number_}" / "model.json").read_text("utf-8"))

    def load_parts(self, number_):
        return {p["ref"]: p for p in self.load_model(number_)["parts"]}

    def tidy(self, age=600):
        """Keep the builds under the disk limit and remove meshes that no build uses."""
        steps = {}  # mesh -> the meshes of its steps, so that each file is read once
        # with `spared` unknown no mesh is removed, so removing builds would not end
        while self.spared is not None and size(self.data, self.counted()) > DISK_LIMIT:
            with self.cond:
                keep = (self.build["shown"], self.build["previous"])
                oldest = next((n for n in self.history if n not in keep), None)
                if oldest is None:
                    break
                del self.history[oldest]
            shutil.rmtree(self.data / f"b{oldest}", ignore_errors=True)
            self.collect(0, steps)
        self.collect(age, steps)  # younger ones may belong to a comparison still being made

    def counted(self):
        """What can be freed: the meshes and the listed builds."""
        with self.cond:
            return {"mesh", *(f"b{n}" for n in self.history)}

    def collect(self, age, steps=None):
        with self.cond:
            if self.spared is None:
                return
            used = set(self.spared).union(*(e["meshes"] for e in self.history.values()))
        folder, steps = self.data / "mesh", {} if steps is None else steps
        files, parts = list(folder.iterdir()), set(used)
        for file in files:  # the meshes that the steps of a used mesh name are used too
            if file.suffix == ".steps" and file.stem in parts:
                if file.stem not in steps:
                    try:  # the names only: to open each mesh would take seconds with thousands of parts
                        steps[file.stem] = {s["mesh"] for s in json.loads(file.read_bytes())["steps"]}
                    except (OSError, ValueError, KeyError, TypeError, RecursionError):  # damaged
                        steps[file.stem] = set()
                used |= steps[file.stem]
        for file in files:
            try:
                if file.name.split(".")[0] not in used and time.time() - file.stat().st_mtime >= age:
                    file.unlink()
                    self.headers.pop(file.name, None)
            except OSError:
                pass

    def recorder(self):
        """Write how the view moved: at most one line a second, and always the last of a burst."""
        written = 0.0
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.viewed)
            time.sleep(max(0.0, written + 1 - time.monotonic()))
            self.record_view()
            written = time.monotonic()

    def record_view(self):
        with self.cond:
            if self.viewed:
                add_line(self.data / "views.jsonl", {"time": self.viewed, "build": self.build["shown"],
                                                     **{k: self.view[k] for k in RECORDED}})
                self.viewed = None

    def whole_history(self):
        with self.cond:
            return {"builds": [{k: e[k] for k in PUBLIC} for e in self.history.values()],
                    "activity": read_lines(self.data / "activity.jsonl", "id"),
                    "views": read_lines(self.data / "views.jsonl", "time")}

    def clear_history(self):
        """Every kept build but shown and previous, and all of the activity, view changes, and record."""
        with self.cond:
            keep = (self.build["shown"], self.build["previous"])
            for number_ in [n for n in self.history if n not in keep]:
                del self.history[number_]
                shutil.rmtree(self.data / f"b{number_}", ignore_errors=True)
            for folder in self.unread:
                shutil.rmtree(folder, ignore_errors=True)
            self.unread, self.spared = [], set()
            for name in ("activity.jsonl", "views.jsonl", "record.jsonl"):
                (self.data / name).unlink(missing_ok=True)
            used = {s.get("field") for s in (self.checks or {}).get("strength", ())} | {(self.simulation or {}).get("id")}
            files = [f for name in ("kept", "sheets", "fields", "runs") for f in (self.data / name).glob("*")
                     if f.name.split(".")[0] not in used]
            self.activity.clear()
            self.viewed = None
            self.touch()
        for file in files:  # there can be thousands, and nobody has to wait for them
            with contextlib.suppress(OSError):  # a worker may be reading it
                file.unlink()
        self.collect(age=600)
