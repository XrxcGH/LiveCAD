"""Live CAD viewer server: HTTP and main. Standard library only. See docs/protocol.md."""
import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import select
import shutil
import signal
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from app import App
from checks import EXPORTS, MESH, NAMED, Bad, need
from history import lock
from queries import safe_name
from films import FILM_LIMIT
from routes import Routes

PAGE = Path(__file__).resolve().parent / "page"


MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".json": "application/json",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
        ".wasm": "application/wasm"}
POLICY = ("default-src 'none'; script-src 'self'{}; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
          "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(Routes, BaseHTTPRequestHandler):
    timeout = 30
    policy = POLICY.format("")
    app = None
    token = ""

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Content-Security-Policy", self.policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def send(self, status, body, kind="application/json", headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for header in headers or [("Cache-Control", "no-store")]:
            self.send_header(*header)
        self.end_headers()
        self.wfile.write(body)

    def drain(self, length):
        """Read what is left of a refused body, or the client sees a reset and no answer."""
        self.connection.settimeout(2)
        left = min(length, 50_000_000)
        try:
            while left > 0 and (chunk := self.rfile.read1(min(left, 65536))):
                left -= len(chunk)
        except OSError:
            pass
        self.connection.settimeout(self.timeout)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method):
        try:
            url = urlsplit(self.path)
            path, query = url.path, parse_qs(url.query)
            port = self.server.server_address[1]
            try:
                length = max(0, int(self.headers.get("Content-Length") or 0))
            except ValueError:
                raise Bad("bad Content-Length")
            refused = self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}")
            if path.startswith("/api/"):
                given = self.headers.get("X-Token") or query.get("t", [""])[0]
                refused = refused or not secrets.compare_digest(given.encode(), self.token.encode())
            film = re.fullmatch(r"/api/film/([0-9a-f]{16})", path)
            limit = FILM_LIMIT if film else 40_000_000 if path.startswith("/api/shot/") else 1_000_000
            if refused or length > limit:
                self.drain(length)
                raise Bad("forbidden", 403) if refused else Bad("the request body is too large")
            if film and method == "POST":
                try:
                    self.app.receive_film(film[1], self.rfile, length)
                except Bad:
                    self.close_connection = True
                    self.drain(length)
                    raise
                return self.send(200, {})
            body = self.rfile.read(length) if length else b""
            if method == "GET":
                self.get(path, query)
            else:
                self.post(path, body)
        except Bad as e:
            self.send(e.status, {"error": str(e)})
        except (ConnectionError, TimeoutError):
            pass
        except Exception as e:  # say why, rather than close the connection without a word
            traceback.print_exc()
            with contextlib.suppress(OSError):
                self.send(500, {"error": f"{type(e).__name__}: {e}"})

    def get(self, path, query):
        app = self.app
        if path == "/" or path.startswith("/static/"):
            return self.static("index.html" if path == "/" else unquote(path[8:]))
        if path == "/api/state":
            wait = query.get("wait", ["0"])[0]
            need(re.fullmatch(r"\d{1,9}(\.\d{1,9})?", wait), "wait must be a number of seconds")
            if float(wait) > 0:
                app.catch_up()  # or the build before a save passes as the current one
            return self.send(200, app.wait(lambda: app.build["status"] not in ("setup", "building"),
                                           min(float(wait), 300)))
        if path == "/api/events":
            return self.events()
        if path == "/api/materials":
            return self.send(200, app.materials()["list"])
        if path == "/api/history":
            return self.send(200, app.whole_history())
        if path in ("/api/model.json", "/api/diff.json", "/api/steps"):
            build = query.get("b", [""])[0]
            need(re.fullmatch(r"[0-9]{1,9}", build), "b must be a build number")
            if path == "/api/diff.json":
                return self.send(200, app.diff(int(build)))
            if path == "/api/steps":
                return self.send(200, app.steps_of_build(int(build)))
            try:
                return self.send(200, (app.data / f"b{int(build)}" / "model.json").read_bytes())
            except OSError:
                raise Bad("that build is gone", 404)
        if path.startswith("/api/mesh/"):
            name = path[len("/api/mesh/"):]
            need(MESH.fullmatch(name), "not a mesh name")
            try:
                data = (app.data / "mesh" / name).read_bytes()
            except OSError:
                raise Bad("that mesh is gone", 404)
            return self.send(200, data, "application/octet-stream",
                             [("Cache-Control", "private, max-age=31536000, immutable")])
        if path == "/api/field":
            key = query.get("key", [""])[0]
            need(MESH.fullmatch(key), "not a field name")
            try:
                return self.send(200, (app.data / "fields" / key).read_bytes(), "application/octet-stream")
            except OSError:
                raise Bad("that field is gone", 404)
        if path == "/api/simulation":
            name = query.get("id", [""])[0]
            need(re.fullmatch(r"[0-9a-f]{16}", name), "not a simulation")
            return self.send(200, app.run_file(name))
        if path == "/api/export":
            return self.download(query)
        raise Bad("not found", 404)

    def download(self, query):
        app, kind = self.app, query.get("format", [""])[0]
        need(kind in EXPORTS, "format must be one of " + ", ".join(EXPORTS))
        each, sheets = query.get("each", ["0"])[0], query.get("sheets", ["0"])[0]
        need(each in ("0", "1") and sheets in ("0", "1"), "each and sheets must be 0 or 1")
        need(sheets == "0" or (each, kind) == ("1", "dxf"), "sheets needs each and the format dxf")
        if kind in NAMED:
            app.materials()
        gaps = 0  # things to settle on the drawings
        with tempfile.TemporaryDirectory(dir=app.data) as folder:
            with app.cond:  # one build's parts throughout
                asked = query.get("ref", [])
                refs, left = app.chosen(asked), app.not_flat(asked) if (each, kind) == ("1", "dxf") else []
                one = len(refs) == 1 and each == "0"
                stem = safe_name(app.parts[refs[0]]["label"] if one else Path(app.shown_path).stem)
                if sheets == "0":
                    targets = (app.per_part(folder, refs, kind) if each == "1"
                               else [(os.path.join(folder, f"{stem}.{kind}"), kind, refs)])
                    job = app.exporting(targets, each == "1")
            if sheets == "1":
                laid = app.nest(folder, asked, False)
                left, targets = laid["left"], [(f["path"], kind, f["refs"]) for f in laid["files"]]
            else:
                answer = app.export(targets, job, "person")
                left += answer["left"]
                gaps = sum(one["rule"] != "unread" for one in answer.get("gaps", []))
            if each == "1":
                name, pack = f"{stem}.zip", io.BytesIO()
                with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as archive:
                    for file, _, _ in targets:
                        archive.write(file, os.path.basename(file))
                data = pack.getvalue()
            else:
                name, data = f"{stem}.{kind}", Path(targets[0][0]).read_bytes()
        self.send(200, data, "application/octet-stream",
                  [("Cache-Control", "no-store"), ("Content-Disposition", f'attachment; filename="{name}"'),
                   ("X-Left", quote("; ".join(left)[:1000])), *([("X-Gaps", str(gaps))] if gaps else [])])

    def static(self, name):
        # Checked before any file system call: a UNC name would make Windows log in to that host.
        if not re.fullmatch(r"[\w-]+(?:[./][\w-]+)*", name):
            raise Bad("not found", 404)
        try:
            file = (PAGE / name).resolve()
            if not file.is_relative_to(PAGE.resolve()):
                raise Bad("not found", 404)
            data = file.read_bytes()
        except (OSError, ValueError):
            raise Bad("not found", 404)
        if file.name == "index.html":
            inline = re.search(rb'<script type="importmap">(.*?)</script>', data, re.DOTALL)
            if inline:
                # The HTML parser turns CRLF into LF before the hash is checked.
                digest = hashlib.sha256(inline[1].replace(b"\r\n", b"\n")).digest()
                self.policy = POLICY.format(f" 'sha256-{base64.b64encode(digest).decode()}'")
        self.send(200, data, MIME.get(file.suffix.lower(), "application/octet-stream"))

    def events(self):
        app = self.app
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        page = deque()  # (event, data) for this page alone
        with app.cond:
            app.pages.append(page)
            app.touch()
        sent, quiet_since = -1, time.monotonic()
        try:
            while not app.closing:
                with app.cond:
                    app.cond.wait_for(lambda: app.rev != sent or page, 0.5)
                    out = b""
                    while page:
                        event, data = page.popleft()
                        out += f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()
                    if app.rev != sent:
                        sent = app.rev
                        out += b"event: state\ndata: " + app.state() + b"\n\n"
                # A page sends nothing on this connection, so readable means it closed.
                if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1024):
                    break
                if not out and time.monotonic() - quiet_since >= 15:
                    out = b": ping\n\n"
                if out:
                    self.wfile.write(out)
                    self.wfile.flush()
                    quiet_since = time.monotonic()
                    time.sleep(1 / 30)
        except OSError:
            pass
        finally:
            with app.cond:
                app.pages[:] = [p for p in app.pages if p is not page]
                if app.filming and app.filming["page"] is page:
                    app.end_film(app.film["id"], "the page was closed")
                app.touch()

    def post(self, path, raw):
        app = self.app
        if path.startswith("/api/shot/"):
            shot = app.shots.get(path[len("/api/shot/"):])
            need(shot, "no such picture request")
            need(raw.startswith(b"\x89PNG\r\n\x1a\n"), "not a PNG")
            shot[1] = raw
            shot[0].set()
            return self.send(200, {})
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            raise Bad("the body is not JSON")
        need(type(body) is dict, "the body must be an object")
        report = re.fullmatch(r"/api/film/([0-9a-f]{16})/(progress|error)", path)
        if report:
            return self.film_report(report[1], report[2], body)
        route = getattr(self, "post_" + path[len("/api/"):].replace("/", "_"), None) if path.startswith("/api/") else None
        if not route:
            raise Bad("not found", 404)
        route(body)


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # two pages loading at once ask for dozens of modules together
    allow_reuse_address = os.name != "nt"  # on Windows reuse would let two servers share a port

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--data")
    parser.add_argument("--parent-stdin", action="store_true")
    args = parser.parse_args()
    # Taken out of the environment, so that no worker or script inherits it.
    Handler.token = token = os.environ.pop("LIVE_CAD_TOKEN", None) or secrets.token_urlsafe(24)
    # Bound before the data folder is locked: an old server that is still stopping holds both.
    server = None
    for _ in range(20 if args.port else 0):
        try:
            server = Server(("127.0.0.1", args.port), Handler)
            break
        except OSError:
            time.sleep(0.25)
    if not server:
        server = Server(("127.0.0.1", 0), Handler)  # the caller reads the port and token from the line printed
        if args.port:  # an open page still sends the old token to whoever holds the old port
            Handler.token = token = secrets.token_urlsafe(24)
    data, held, temporary = None, None, None
    if args.data:
        data = Path(args.data).resolve()
        data.mkdir(parents=True, exist_ok=True)
        held = lock(data, 2)  # kept open: the system releases it when this process dies
    if not held:  # no folder was given, or another server uses it
        data = temporary = Path(tempfile.mkdtemp(prefix="cad-view-")).resolve()
    for left in [*data.glob("run-*.txt"), *data.glob("export-*.txt")]:
        try:
            left.unlink(missing_ok=True)
        except OSError:
            pass  # still open somewhere; the next start removes it
    Handler.app = app = App(data)
    if args.data and temporary:
        with app.cond:
            app.say("note", "Another session uses this folder's history. This session's builds are not kept.", ok=False)
            app.touch()
    port = server.server_address[1]

    def stop(*_):
        app.shutdown()
        if temporary:
            shutil.rmtree(temporary, ignore_errors=True)
        os._exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print(json.dumps({"url": f"http://127.0.0.1:{port}/?t={token}", "port": port, "token": token}), flush=True)
    if args.parent_stdin:
        def watch_parent():
            try:
                while os.read(0, 4096):
                    pass
            finally:
                stop()
        threading.Thread(target=watch_parent, daemon=True).start()
    server.serve_forever()

if __name__ == "__main__":
    main()
