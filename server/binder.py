"""The project report: gathers what this model, its record, and requirements.md know. report.py lays it out."""
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

from cad_processes import PROCESSES
from checks import Bad, need, number, required, same_name, strings
from history import NUMBERED, add_line, built_text, read_lines
from cad_orders import listed
from pool import HERE

TEXTS = ("purpose", "result")  # what only the writer of the design can say
LISTS = ("open", "risks", "next")
KINDS = {"request": ("text",), "question": ("question", "answer"), "opened": ("how", "what", "by"),
         "time": ("category", "seconds"), "plan": ("window", "used"),
         "tokens": ("model", "category", "input", "output", "cache_read", "cache_write"), "mixed": ("why",)}
COUNTS = ("input", "output", "cache_read", "cache_write")
ASSEMBLIES = 12  # pictures of them at most
FILM_WAIT = 180  # seconds a report waits for a film that is being made: a request may end after 300 without an answer
IDENTITY = [float(i % 5 == 0) for i in range(16)]
WAITING = "Waiting for the person"
METHOD = [
    "Shapes, sizes, and volumes are exact: they come from the solid model. Mass is volume times the density of the material, or the density that was set.",
    "Overlaps and loose parts come from the exact shapes of every pair of parts that are near each other. Threads and press fits that overlap on purpose are counted apart.",
    "The making checks compare each part with usual limits of its process, or with those of the shop when they were given. A shop has the last word.",
    "A strength study is a linear calculation of one part, fixed and loaded as stated: static stress, buckling of a perfect shape, and the lowest natural frequency, with the masses that the study says the part carries. The buckling factor must reach the needed safety factor too. A real part with small flaws buckles sooner. It says nothing about fatigue, impact, joints, forced vibration, or loads that were not stated.",
    "Times are measured by the clock in the main conversation. Tokens are the counts that the API reported for each answer, agents included.",
]


def valid_entry(e):
    """Is this a line of the record, as record.ts sends it?"""
    fields = KINDS.get(e.get("kind")) if type(e) is dict else None
    return bool(fields) and number(e.get("t", 0), 1e15) and number(e.get("carried", 0)) and e.get("carried", 0) >= 0 and all(k in e and (number(e[k]) and e[k] >= 0 if k in (*COUNTS, "seconds", "used")
                                            else type(e[k]) is str or k == "answer" and e[k] is None) for k in fields)


def saved(activity):
    """The files that the activity tells of, each once."""
    files = {}
    for a in activity:
        if a["kind"] != "export" or not a["ok"]:
            continue
        if layout := re.fullmatch(r"Laid out (\d+ sheets?) in (.+)", a["text"]):
            files[layout[2]] = f"Stock layout, {layout[1]}"
        elif a["text"].startswith("Saved "):  # a PDF that was saved is a report, one that was exported holds drawings
            name = os.path.basename(a["detail"].splitlines()[0])
            files[name] = "Video of the design" if name.endswith(".mp4") else "Project report" if name.endswith(".pdf") else ""
        elif a["text"].startswith("Exported "):
            files[a["text"].split(" ", 1)[1]] = ""
    return [{"file": file, "what": what} for file, what in files.items()]


def tables(text):
    """The Markdown tables of a text, each as (heads, rows)."""
    cells = lambda line: [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
    found, lines, end = [], text.splitlines(), 0
    for i, line in enumerate(lines[1:], 1):
        # Simple tests, and no row read twice: one pattern for it all takes cubic time, with the interpreter locked.
        if i >= end and "-" in line and "|" in line and re.fullmatch(r"[\s:|-]+", line) and "|" in lines[i - 1]:
            heads, rows, end = [h.lower() for h in cells(lines[i - 1])], [], i + 1
            while end < len(lines) and "|" in lines[end]:
                rows.append(dict(zip(heads, cells(lines[end]))))
                end += 1
            found.append((heads, rows))
    return found


def noted(file):
    """Requirements, documents, and decisions from the tables of requirements.md."""
    out = {"requirement": [], "document": [], "decision": []}
    try:
        text = file.read_text("utf-8", "replace")
    except OSError:
        text = ""
    for heads, rows in tables(text):
        kind = next((k for k in out if k in heads), None)
        if kind:
            out[kind] += [{k: v for k, v in row.items() if v} for row in rows if row.get(kind)]
    return out


def with_results(written, measured):
    """The rows of requirements.md with their results: what the build measured wins over what was written there.
    One that has no row there gets one."""
    found = {}
    for one in measured:
        found.setdefault(same_name(one["name"]), []).append(one)

    def outcome(ones):
        worst = min(ones, key=lambda one: (False, None, True).index(one["ok"]))
        more = f". There are {len(ones)} with this name, and this is the worst" if len(ones) > 1 else ""
        return {"result": {False: "not met", None: "not known", True: "met"}[worst["ok"]], "measured": worst["text"].rstrip(".") + more, "by_hand": False}

    rows, there = [], Counter(same_name(row["requirement"]) for row in written)
    for row in written:
        name, by_hand = same_name(row["requirement"]), (row.get("result") or "not checked").lower()
        new = outcome(found[name]) if name in found else {"result": by_hand, "by_hand": by_hand in ("met", "not met"), "measured": None}
        if name in found and there[name] > 1:  # which row it is of cannot be known
            new |= {"result": "not known", "measured": f"{new['measured']}. {there[name]} rows have this name"}
        rows.append({**row, **new})
    return rows + [{"requirement": ones[0]["name"], "source": "None in requirements.md", **outcome(ones)}
                   for name, ones in found.items() if name not in there]


def end_tree(process):
    """End a process with its children: on Windows killing `uv` leaves its Python running."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)  # it was started as a session of its own


def parted(label):
    """("GBX-101", "Front Plate")"""
    match = NUMBERED.match(label)
    return (match[0].strip(), label[match.end():]) if match else (None, label)


class Binder:
    """The part of the app that writes the report."""

    def record(self, entries):
        need(type(entries) is list and len(entries) <= 5000 and all(map(valid_entry, entries)), "bad record entries")
        for entry in entries:
            add_line(self.data / "record.jsonl", entry)

    def recorded(self):
        """What the record says, summed up."""
        try:
            lines = (self.data / "record.jsonl").read_text("utf-8", "replace").splitlines()
        except OSError:
            lines = []
        found = {kind: [] for kind in KINDS}
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if valid_entry(entry):
                found[entry["kind"]].append(entry)
        seconds, spent, models, windows = Counter(), Counter(), {}, Counter()
        for e in found["time"]:
            seconds[e["category"]] += e["seconds"]
        for e in found["tokens"]:
            spent[e["category"]] += sum(e[k] for k in COUNTS)
            models.setdefault(e["model"], Counter()).update({k: e.get(k, 0) for k in (*COUNTS, "carried")})
        for e in found["plan"]:
            windows[e["window"]] += e["used"]
        waiting = seconds.pop(WAITING, 0)
        names = sorted({*seconds, *spent}, key=lambda n: -seconds[n])
        moment = lambda e: {**e, "time": e.get("t", 0) / 1000}
        mixed = any(e.get("tokens_mixed") is True for entries in found.values() for e in entries)
        return {**({"tokens_mixed": True} if mixed else {}),
                "requests": [moment(e) for e in found["request"]], "questions": [moment(e) for e in found["question"]],
                "opened": [moment(e) for e in found["opened"]], "waiting": waiting,
                "time": [{"category": n, "seconds": seconds[n], "tokens": spent[n]} for n in names],
                "tokens": [{"model": m, **{k: c[k] for k in (*COUNTS, "carried")}} for m, c in models.items()],
                "tokens_mixed": bool(found["mixed"]),
                "windows": [{"kind": w, "used": round(u, 1)} for w, u in windows.items()]}

    def row_of(self, ref, title):
        """(what sets a part apart, in a list and as a file, its mass in g, its order), with the title of its material.
        Call with the lock held."""
        part = self.parts[ref]
        volume, density = self.mesh(part["mesh"])["volume"], self.density(ref, part)
        grams = volume * density / 1000 if density and volume > 0 else None
        # what its sheet and the order list say counts too; a made part's order is only of its material, and that of a
        # unit is of all of it
        order = part.get("order") if part.get("process") == "bought" and not part.get("unit") else None
        said = json.dumps([part.get("drawing") or {}, part.get("k"), order], sort_keys=True)
        return (part["mesh"], part["label"], part.get("process"), title, grams, said), grams, order

    def parts_list(self, refs=None):
        """(make, buy, wires, assemblies) of these parts of the shown build, or of all. Each part that is made or
        bought has `refs`: for every one of it a list, of one ref or of all in a unit. Call with the lock held."""
        make, wires, groups, units = {}, [], {}, {}
        for ref, title in self.titles(self.parts if refs is None else refs).items():
            part, (key, grams, order) = self.parts[ref], self.row_of(ref, title)
            steps = ref.split("/")
            inside = part["unit"].count("/") + 1 if part.get("unit") else len(steps)
            rows = {"/".join(steps[:n]): None for n in range(1, inside)}
            # a part or a unit has a row only for its limit; by index, as the ref of a part may be shortened
            for one in (self.weighed["limits"][i] for i in part.get("limits", ())):
                if not ref.startswith(one["ref"]):  # shortened: its row stands under the end of the whole path
                    rows.pop(next((path for path in rows if one["ref"].endswith(f"/{path}")), None), None)
                rows[one["ref"]] = one
            for path, one in rows.items():
                group = groups.setdefault(path, {"name": path.split("/")[-1], "level": path.count("/"), "parts": 0, "mass": 0})
                group["parts"] += 1
                group["mass"] += grams or 0
                if one:
                    group |= {"max": one["max"], "over": one["mass"] > one["max"], "unknown": one["missing"]}
            if part.get("wire"):
                w = part["wire"]
                wires.append({"name": w["name"], "gauge": str(w["gauge"]), "color": str(w["color"]), "length": w["length"],
                              "from": str(w["start"]), "to": str(w["end"])})
                if part.get("process") != "bought":  # a bought one is to be ordered too
                    continue
            if part.get("unit"):  # bought in one piece
                unit = units.setdefault(part["unit"], {"refs": [], "mass": 0, "materials": set(), "order": part.get("order")})
                unit["refs"].append(ref)
                unit["mass"] += grams or 0
                unit["materials"].add(title)
                continue
            row = make.setdefault(key, {"name": part["label"], "quantity": 0, "process": PROCESSES.get(part.get("process")),
                                        "material": title, "mass": grams, "size": [round(b - a, 2) for a, b in zip(*self.mesh(part["mesh"])["bbox"])],
                                        "bought": part.get("process") == "bought", "order": order, "refs": []})
            row["quantity"] += 1
            row["refs"].append([ref])
        for ref, unit in units.items():
            name = re.sub(r"~\d+$", "", ref.split("/")[-1])
            # one that stands otherwise inside, such as a cylinder run out, is drawn on its own
            home, seats = self.parts[unit["refs"][0]]["matrix"] or IDENTITY, []
            for r in unit["refs"]:
                m = self.parts[r]["matrix"] or IDENTITY
                seats.append((self.parts[r]["mesh"], tuple(
                    # 0.137: or sizes such as 1.5875 round either way
                    round(1000 * sum(home[4 * i + k] * (m[4 * j + k] - (home[12 + k] if j == 3 else 0)) for k in range(3)) + 0.137)
                    for j in range(4) for i in range(3))))
            row = make.setdefault((name, json.dumps(unit["order"], sort_keys=True), *sorted(seats)), {
                "name": name, "quantity": 0, "process": PROCESSES["bought"], "mass": unit["mass"] or None, "bought": True,
                "material": unit["materials"].pop() if len(unit["materials"]) == 1 else None, "order": unit["order"], "refs": []})
            row["quantity"] += 1
            row["refs"].append(unit["refs"])
        rows = sorted(make.values(), key=lambda r: r["name"])
        return [r for r in rows if not r["bought"]], [r for r in rows if r["bought"]], wires, list(groups.values())

    def printed(self, script, source, path):
        """Lay out a PDF in an environment of its own; the script answers with one line of JSON."""
        uv = os.environ.get("UV") or shutil.which("uv") or "uv"
        try:
            process = subprocess.Popen(
                [uv, "run", "--frozen", "--script", str(HERE / script), str(source), str(path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", start_new_session=True)
        except OSError as e:
            raise Bad(f"the PDF could not be made: {e}")
        with self.cond:
            self.reports.add(process)
        err = ""
        try:
            out, err = process.communicate(timeout=300)
            answer = json.loads(out.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            end_tree(process)
            process.communicate()
            raise Bad("the PDF took longer than 300 s", 504)
        except (ValueError, IndexError):
            raise Bad(f"the PDF could not be made: {err[-500:]}")
        finally:
            with self.cond:
                self.reports.discard(process)
        need("error" not in answer, answer.get("error"))
        return answer

    def pictured(self, folder, name):
        """The model from all sides and each assembly alone, as far as a page is open to draw them."""
        with self.cond:
            refs = list(self.parts)
        tops = list(dict.fromkeys("/".join(r.split("/")[:2]) for r in refs if r.count("/") > 1))[:ASSEMBLIES]
        scenes = [("The whole model", {})]
        if len(refs) > 1:
            scenes.append(("The parts moved apart", {"explode": 0.6}))
        scenes += [(f"{side.capitalize()} view", {"view": side}) for side in ("front", "right", "top")]
        scenes += [(top.split("/")[-1], {"refs": [top]}) for top in tops]
        out = []
        for i, (caption, scene) in enumerate(scenes):
            try:
                png = self.picture(1600, 1200, scene, 60)
            except Bad:  # no page, or it is busy: the report says that there are no pictures
                break
            file = Path(folder, f"{i}.png")
            file.write_bytes(png)
            out.append({"file": str(file), "caption": caption})
        return out

    def checked(self):
        """The checks of the shown build, with names in place of refs. Call with the lock held."""
        c = self.checks
        if not c or c["running"] or c["build"] != self.build["shown"]:
            return None
        name = lambda ref: re.sub(r"~\d+$", "", ref.split("/")[-1])
        cuts = {}
        for o in c["overlaps"]:
            if o["kind"] == "overlap":  # the same two parts in another place are the same finding
                pairs = Counter((name(a), name(b)) for a, b in o.get("pairs") or [[o["a"], o["b"]]])
                pairs[name(o["a"]), name(o["b"])] += o["count"] - pairs.total()  # only the first 50 are listed
                for (a, b), count in pairs.items():
                    row = cuts.setdefault((a, b), {"a": a, "b": b, "count": 0, "volume": 0, "depth": 0})
                    row["count"] += count
                    row |= {k: max(row[k], o[k]) for k in ("volume", "depth")}
        limits = self.weighed["limits"]
        return {"build": c["build"], "seconds": c["seconds"], "error": c["error"],
                "findings": self.troubles(), "limits": len(limits), "over": sum(one["mass"] > one["max"] for one in limits), "open": self.open_limits(),
                "broken": self.requirements(False),
                "fits": sum(o["kind"] == "fit" for o in c["overlaps"]),
                "overlaps": list(cuts.values()),
                **({"screws": {"checked": screws["checked"],
                               "skipped": [{"why": s["why"], "count": s["count"]} for s in screws["skipped"]],
                               "findings": [{"name": name(f["screws"][0]), "in": name(f["parts"][0]) if f["parts"] else None,
                                             "count": f["count"], "text": f["text"]} for f in screws["findings"]]}}
                   if (screws := c.get("screws")) else {}),
                "motion": [{**m, "a": name(m["a"]), "b": name(m["b"])} for m in c["motion"]],
                "loose": [[name(r) for r in group] for group in c["loose"]],
                "unclosed": list(dict.fromkeys(map(name, c["unclosed"]))),
                "making": [{"name": name(m["refs"][0]), "quantity": len(m["refs"]), "process": m["name"],
                            "findings": [f["text"] for f in m["findings"]]} for m in c["making"]],
                "strength": [{"name": name(s["refs"][0]), **{k: s.get(k) for k in (
                    "ok", "safety", "needs", "stress", "yield", "deflection", "limit", "buckling", "frequency", "above",
                    "notes")}} for s in c["strength"]]}

    def gathered(self, body):
        """All that the report and the single documents are laid out from, but for pictures and drawings. Kept until
        something changes, so that a package gathers it once."""
        self.wait(lambda: self.closing or self.settled(), 60)  # a save or a new material during the film starts the build or its checks again
        self.materials()  # for their names
        with self.cond:
            notes_in = [self.data / "record.jsonl", Path(self.shown_path or ".").parent / "requirements.md",
                        Path(self.shown_path or ".").parent / "supplies.json"]
            stamp = (self.rev, json.dumps(body, sort_keys=True),
                     *(f.stat().st_mtime_ns if f.is_file() else None for f in notes_in))
        if (kept := getattr(self, "kept_facts", None)) and kept[0] == stamp:
            return dict(kept[1])
        with self.cond:
            need(self.build["shown"] is not None, "nothing is built yet")
            need(self.done >= self.wanted, "the model is still building: ask for the report again")
            need(self.build["status"] == "ok", "the model does not build now: fix it, then make the report")
            label = next(iter(self.parts)).split("/")[0]
            code, title = parted(label)
            make, buy, wires, assemblies = self.parts_list()
            low, high = self.build["summary"]["bbox"]
            facts = {"utc_offset": time.localtime().tm_gmtoff // 60, "title": title, "number": code, "file": os.path.basename(self.shown_path), "date": time.strftime("%Y-%m-%d"),
                     "build": self.build["shown"], "make": make, "buy": buy, "order": listed(self.parts.values(), self.supplies()),
                     "wires": wires, "assemblies": assemblies,
                     "checks": self.checked(), "checking": bool(self.checks and self.checks["running"]), "method": METHOD,
                     "summary_of_model": {"parts": len(self.parts), "different": len(make) + len(buy), "mass": self.weighed["total"],
                                          "size": [b - a for a, b in zip(low, high)], "missing_mass": len(self.weighed["missing"]) + len(self.weighed["surfaces"])},
                     "builds": [{"id": e["id"], "time": e["time"], "seconds": e["seconds"], "parts": e["summary"]["parts"],
                                 "mass": (e.get("mass") or {}).get("total"), "change": built_text(e["summary"], e["change"])[0]}
                                for e in self.history.values()
                                if os.path.normcase(e["path"]) == os.path.normcase(self.shown_path)],
                     "files": saved(read_lines(self.data / "activity.jsonl", "id"))}
            measured = required(self.build["summary"], self.weighed)
            beside = Path(self.shown_path).parent
        notes, told = noted(beside / "requirements.md"), self.recorded()
        facts |= {k: v for k, v in told.items() if k != "windows"}
        facts |= {k: body.get(k) for k in ("prepared_for", "prepared_by", "paper")}
        facts["plan"] = {"name": body.get("plan"), "windows": told["windows"]}
        facts["requirements"] = with_results(notes["requirement"], measured)
        facts["documents"] = [{**d, "title": d["document"], "used_for": d.get("used for")} for d in notes["document"]]
        facts["summary"] = {**{k: body.get(k) for k in (*TEXTS, *LISTS)},
                            "decisions": [{"what": d["decision"], "why": d.get("why")} for d in notes["decision"]]}
        self.kept_facts = stamp, facts
        return dict(facts)

    def paper(self, document, target, texts, more=None):
        """Write one of the single documents, see report.py, to `target`: from the data that the report uses, with the
        keys of `more` added. The answer says how long it is."""
        facts = {**self.gathered(texts), "document": document, **(more or {})}
        with tempfile.TemporaryDirectory(dir=self.data, ignore_cleanup_errors=True) as folder:
            if document == "start":
                try:
                    facts["cover"] = str(Path(folder, "cover.png"))
                    Path(facts["cover"]).write_bytes(self.picture(1600, 1200, {}, 60))
                except Bad:  # no page, or it is busy
                    facts["cover"] = None
            source = Path(folder, "paper.json")
            source.write_text(json.dumps(facts), "utf-8")
            answer = self.printed("report.py", source, target)
        with self.cond:
            need(self.current_build(facts["build"]) and self.build["status"] == "ok",
                 "the model changed while the document was made, make it again")
        return answer

    def report(self, path, body, by):
        """Write the report to `path`; the answer says how long it is."""
        with self.cond:  # the page draws the pictures, and the report lists the film
            self.cond.wait_for(lambda: self.closing or not self.filming, FILM_WAIT)
            film = "still running" if self.filming else self.film and self.film["error"]  # it may have failed before this
        facts = self.gathered(body)
        with tempfile.TemporaryDirectory(dir=self.data, ignore_cleanup_errors=True) as folder:
            facts["pictures"] = self.pictured(folder, facts["title"])
            with self.cond:
                need(self.current_build(facts["build"]) and self.build["status"] == "ok",  # a save that fails leaves the build
                     "the model changed while the report was made, make it again")
            facts["cover"] = facts["pictures"][0]["file"] if facts["pictures"] else None
            undrawn = []
            if body.get("drawings", True):
                try:
                    laid = self.sheets(Path(folder, "sheets.json"))
                    undrawn, facts["gaps"] = laid["left"], laid.get("gaps", [])
                    facts["drawings"] = str(Path(folder, "sheets.json"))
                except Bad as e:
                    undrawn = [f"none, {e}"]
            with self.cond:  # a save may fail while the sheets are drawn
                need(self.current_build(facts["build"]) and self.build["status"] == "ok",
                     "the model changed while the report was made, make it again")
            source = Path(folder, "report.json")
            source.write_text(json.dumps(facts), "utf-8")
            answer = self.printed("report.py", source, path)
        with self.cond:
            need(self.current_build(facts["build"]) and self.build["status"] == "ok",
                 f"the model changed while the report was printed, so {path} is of the build before: make it again with overwrite")
            self.say("export", f"Saved {os.path.basename(path)}", by, detail=path)
            self.touch()
        lost = [what for what, there in (("requirements", facts["requirements"]), ("documents", facts["documents"]),
                                         ("decisions", facts["summary"]["decisions"]), ("pictures", facts["pictures"]),
                                         ("checks of this build", facts["checks"] or facts["checking"]), ("requests", facts["requests"])) if not there]
        return {"path": path, "pages": answer["pages"], "missing": lost, "undrawn": undrawn,
                "film": film, "checking": facts["checking"], **({"gaps": facts["gaps"]} if facts.get("gaps") else {})}


def check_report(body):
    """The texts of a report request, or Bad."""
    for key, value in body.items():
        if key in TEXTS or key in ("prepared_for", "prepared_by"):
            need(type(value) is str and len(value) <= 5000, f"{key} must be a text")
        elif key in LISTS:
            need(strings(value) and len(value) <= 100, f"{key} must be a list of texts")
        elif key == "plan":
            need(value in ("pro", "max", "ultra"), "plan must be pro, max, or ultra")
        elif key == "drawings":
            need(type(value) is bool, "drawings must be true or false")
        elif key == "paper":
            need(value in ("a4", "letter"), "paper must be a4 or letter")
        else:
            raise Bad(f"unknown report key: {key}")
    return body
