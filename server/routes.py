"""The POST requests: check the body, then act."""
import base64
import os
import re

from binder import check_report
from checks import CLIENT, FILM, FILM_CHECKS, SCENE_CHECKS, SUFFIXES, Bad, need, number, strings, vector

NOTES = 1000  # kept


class Routes:
    """The POST half of the handler."""

    @staticmethod
    def seconds(body):
        wait = body.get("wait", 60)
        need(number(wait) and 0 <= wait <= 600, "wait must be 0 to 600")
        return wait

    @staticmethod
    def by(body, default="person"):
        by = body.get("by", default)
        need(type(by) is str and CLIENT.fullmatch(by), "by must be a short id")
        return by

    @staticmethod
    def file_path(body):
        path = body.get("path")
        need(type(path) is str and "\0" not in path and os.path.isabs(path), "path must be absolute")
        return os.path.normpath(path)

    def post_open(self, body):
        path, wait, by = self.file_path(body), self.seconds(body), self.by(body)
        need(path.lower().endswith(SUFFIXES), "path must end in " + ", ".join(SUFFIXES))
        need(os.path.isfile(path), "no such file")
        with self.app.cond:
            if not self.app.model or path != self.app.model["path"]:
                self.app.say("open", f"Opened {os.path.basename(path)}", by)
        self.built(self.app.request(path, by), wait)

    def post_rebuild(self, body):
        wait = self.seconds(body)
        self.built(self.app.request(by=self.by(body), fresh=True), wait)

    def post_rest(self, body):
        self.app.rest()
        self.send(200, {})

    def post_check(self, body):
        wait, app = self.seconds(body), self.app
        with app.cond:  # asked for: checks start again where the workers were let go
            app.resting = False
            app.cond.notify_all()
        self.send(200, app.wait(app.settled, wait))

    def post_saved(self, body):
        path = self.file_path(body)
        wait = self.seconds({"wait": body.get("wait", 20)})
        generation = self.app.saved(path)
        if generation is None:
            return self.send(200, None)
        self.built(generation, wait)

    def built(self, generation, wait):
        self.send(200, self.app.wait(lambda: self.app.done >= generation, wait))

    def post_run(self, body):
        code, timeout = body.get("code"), body.get("timeout", 30)
        need(type(code) is str and len(code) <= 200_000, "code must be a string")
        need(number(timeout) and 0 < timeout <= 600, "timeout must be up to 600")
        self.send(200, self.app.run(code, timeout))

    def post_simulate(self, body):
        code, seconds, wait, app = body.get("code"), body.get("seconds", 3), self.seconds(body), self.app
        need(type(code) is str and len(code) <= 200_000, "code must be a string")
        need(number(seconds) and 0 < seconds <= 120, "seconds must be up to 120")
        name = body.get("name")
        need(name is None or type(name) is str and re.fullmatch(r"[\w-][\w -]{0,59}", name),
             "name must be 1 to 60 letters, digits, spaces, - or _")
        run = app.simulate(code, seconds, name)
        state = app.wait(lambda: app.simulation is not run or not run["running"], wait)
        if app.simulation is not run:
            raise Bad("a newer simulation took its place", 409)
        self.send(200, state)

    def post_export(self, body):
        refs, each, overwrite = body.get("refs", []), body.get("each", False), body.get("overwrite", False)
        need(strings(refs), "refs must be a list of refs")
        need(type(each) is bool and type(overwrite) is bool, "each and overwrite must be true or false")
        kind = body.get("format", "")
        need(type(kind) is str, "format must be a string")
        need(type(body.get("sheets", False)) is bool, "sheets must be true or false")
        if body.get("sheets"):
            need(each and kind.lstrip(".").lower() == "dxf", "sheets needs each and the format dxf")
            return self.send(200, self.app.nest(self.file_path(body), refs, overwrite, self.by(body)))
        self.send(200, self.app.export_to(self.file_path(body), refs, each, overwrite, kind.lstrip(".").lower(),
                                          self.by(body)))

    def post_activity(self, body):
        text, kind, refs, ok = body.get("text"), body.get("kind", "note"), body.get("refs", []), body.get("ok", True)
        need(type(text) is str and 0 < len(text.strip()) <= 500, "text must be 1 to 500 characters")
        need(type(kind) is str and re.fullmatch(r"[a-z]{1,20}", kind), "kind must be a short word")
        need(strings(refs) and len(refs) <= 100 and type(ok) is bool, "bad refs or ok")
        by = self.by(body)
        with self.app.cond:
            line = self.app.say(kind, text, by, refs, ok)
            self.app.touch()
        self.send(200, line)

    def post_history_clear(self, body):
        self.app.clear_history()
        self.send(200, self.app.state())

    def post_steps(self, body):
        self.app.make_steps()
        self.send(200, self.app.state())

    def post_film(self, body):
        path, by = self.file_path(body), self.by(body)
        overwrite, wait = body.get("overwrite", False), body.get("wait", 120)
        options = {k: v for k, v in body.items() if k not in ("path", "by", "overwrite", "wait")}
        for key, value in options.items():
            need(key in FILM_CHECKS, f"unknown film key: {key}")
            need(FILM_CHECKS[key](value), f"bad value for {key}")
        need(options.get("speed") is None or options.get("seconds") is None, "give speed or seconds, not both")
        options = {**FILM, **options}
        if options["speed"] is None and options["seconds"] is None:
            options["seconds"] = 30
        need(type(overwrite) is bool, "overwrite must be true or false")
        need(number(wait) and 0 <= wait <= 3600, "wait must be 0 to 3600")
        need(path.lower().endswith(".mp4"), "path must end in .mp4")
        need(os.path.isdir(os.path.dirname(path)) and not os.path.isdir(path), "the folder does not exist")
        need(overwrite or not os.path.lexists(path), "the file exists, say overwrite")
        app = self.app
        with app.cond:
            if options["motion"] == "simulation":
                need(app.simulation and app.simulation["summary"] and app.simulation["build"] == app.build["shown"],
                     "there is no simulation of this build yet, call simulate first")
                need(options["to"] in (None, app.build["shown"]), "the simulation is of the last build, so the film must end there")
            else:
                need(not options["motion"] or app.joints, "nothing in this model has a joint, so it cannot move")
            for pose in options["motion"] if type(options["motion"]) is list else []:
                app.need_pose(pose)
        film = app.start_film(path, options, overwrite, by)
        self.send(200, app.wait(lambda: not app.making(film), wait))

    def post_film_cancel(self, body):
        with self.app.cond:
            if self.app.filming:
                self.app.end_film(self.app.film["id"], "canceled")
        self.send(200, self.app.state())

    def film_report(self, film, what, body):
        if what == "progress":
            done = body.get("done")
            need(number(done) and 0 <= done <= 1, "done must be 0 to 1")
            self.app.film_progress(film, done)
        else:
            error = body.get("error")
            need(type(error) is str and 0 < len(error) <= 2000, "error must be a string")
            need(self.app.making(film), "no such film")
            self.app.end_film(film, error[:500])
        self.send(200, {})

    def post_record(self, body):
        self.app.record(body.get("entries"))
        self.send(200, {})

    def post_report(self, body):
        path, by, overwrite = self.file_path(body), self.by(body), body.get("overwrite", False)
        need(type(overwrite) is bool, "overwrite must be true or false")
        need(path.lower().endswith(".pdf"), "path must end in .pdf")
        need(os.path.isdir(os.path.dirname(path)) and not os.path.isdir(path), "the folder does not exist")
        need(overwrite or not os.path.lexists(path), "the file exists, say overwrite")
        words = check_report({k: v for k, v in body.items() if k not in ("path", "by", "overwrite")})
        self.send(200, self.app.report(path, words, by))

    def post_release(self, body):
        wait, by = self.seconds(body), self.by(body)
        words = check_report({k: v for k, v in body.items() if k not in ("wait", "by")})
        self.send(200, self.app.make_release(words, wait, by, self.token))

    def post_look(self, body):
        by = self.by(body)
        body.pop("by", None)
        refs = body.pop("refs", None)
        need(strings(refs) and refs, "refs must be a list of refs")
        self.app.set_look(refs, body, by)
        self.send(200, self.app.state())

    def post_view(self, body):
        by = body.pop("by", "person")
        self.app.set_view(body, by)
        self.send(200, self.app.state())

    def post_measure(self, body):
        a, b = body.get("a"), body.get("b")
        need(type(a) is str and (b is None or type(b) is str), "a and b must be refs")
        self.send(200, self.app.measure_refs(a, b))

    def post_notes(self, body):
        text, ref, point, by = body.get("text"), body.get("ref"), body.get("point"), self.by(body)
        need(type(text) is str and 0 < len(text.strip()) <= 4000, "text must be 1 to 4000 characters")
        need(ref is None or type(ref) is str, "ref must be a string")
        need(point is None or vector(point), "point must be [x, y, z]")
        app = self.app
        with app.cond:
            app.noted += 1
            note = {"id": app.noted, "ref": ref, "point": point, "text": text, "by": by, "done": False}
            app.notes.append(note)
            del app.notes[:-NOTES]
            app.touch()
        self.send(200, note)

    def post_notes_done(self, body):
        with self.app.cond:
            note = next((n for n in self.app.notes if type(body.get("id")) is int and n["id"] == body["id"]), None)
            need(note, "no such note")
            note["done"] = True
            self.app.touch()
        self.send(200, note)

    def post_shot(self, body):
        width, height = body.get("width", 1200), body.get("height", 800)
        need(all(type(v) is int and 0 < v <= 8192 for v in (width, height)), "width and height must be 1 to 8192")
        scene = body.get("scene")
        need(scene is None or type(scene) is dict, "scene must be an object")
        for key, value in (scene or {}).items():
            need(key in SCENE_CHECKS, f"unknown scene key: {key}")
            need(SCENE_CHECKS[key](value), f"bad value for {key}")
        if scene and scene.get("refs"):
            with self.app.cond:
                self.app.chosen(scene["refs"])  # refuses a part that is not there
        png = self.app.picture(width, height, scene, 60 if scene else 10)
        if "path" not in body:
            return self.send(200, {"png": base64.b64encode(png).decode()})
        path, overwrite = self.file_path(body), body.get("overwrite", False)
        need(path.lower().endswith(".png"), "path must end in .png")
        need(type(overwrite) is bool, "overwrite must be true or false")
        need(os.path.isdir(os.path.dirname(path)), "the folder does not exist")
        try:
            with open(path, "wb" if overwrite else "xb") as f:
                f.write(png)
        except FileExistsError:
            raise Bad("the file exists, say overwrite") from None
        self.send(200, {"path": path, "size": len(png)})
