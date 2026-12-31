"""uv run --with playwright python server/test_page.py  (needs Chrome: Playwright's Chromium has no H.264)"""
import base64
import itertools
import json
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
POST = "BRK-000 Post Bracket/BRK-102 Post"
PANELS = "Properties", "Appearance and material", "Parts table", "Activity", "Notes"
DIALOGS = "Material", "Appearance", "Section view", "Exploded view", "Move", "Export", "Make a film"
# One sub-assembly of two copies beside a loose part.
MACHINE = """from build123d import *
pins = [Pos(x, 0, 0) * Box(10, 10, 10) for x in (0, 20)]
for pin in pins:
    pin.label = "pin"
plate = Pos(10, 30, 0) * Box(30, 30, 5)
plate.label = "plate"
show(Compound(label="machine", children=[Compound(label="Gearbox", children=pins), plate]))
"""
LOSE = """async () => {
  const lose = document.querySelector('#gl').getContext('webgl2').getExtension('WEBGL_lose_context');
  const wait = ms => new Promise(done => setTimeout(done, ms));
  lose.loseContext();
  await wait(300);
  lose.restoreContext();
  await wait(1500);
}"""
# What a film writes on its frames.
NOTE_TEXT = """() => {
  const { prototype } = OffscreenCanvasRenderingContext2D, { fillText } = prototype;
  window.drawn = new Set();
  prototype.fillText = function (text, ...rest) { window.drawn.add(text); return fillText.call(this, text, ...rest); };
}"""
BEGINNING = "import('/static/timeline.js').then(m => m.beginning([{ path: 'a' }, { path: 'b' }, { path: 'b' }]))"
# A model that grows by one box a second, twice in quick succession: how unevenly the camera moves from
# frame to frame, as a share of its distance, how far it goes in all, how much of the frame the model (or
# for follow, the new box) fills at most, and the camera's distance at the end over that at the first
# build, and at the last build over that at the end.
CAMERA = """async how => {
  const [{ viewAt }, { makeTimeline }, THREE] = await Promise.all(['/static/film.js', '/static/timeline.js', 'three'].map(m => import(m)));
  const builds = [0, 9, 10, 30, 60].map((time, i) => ({ id: i + 1, time, path: 'a', name: 'a', summary: { bbox: [[0, 0, 0], [i * 60 + 50, 40, 30]] } }));
  const views = [{ time: 9.5, section: { axis: 'x', offset: 0, flip: false }, hidden: ['a'], camera: null }];
  const timeline = makeTimeline({ builds, views, activity: [] }, { seconds: 20, camera: how });
  timeline.own = { number: '', name: 'a' };
  const boxes = (i, fresh) => Array.from({ length: i + 1 }, (_, k) => new THREE.Box3(new THREE.Vector3(k * 60, 0, 0), new THREE.Vector3(k * 60 + 50, 40, 30))).slice(fresh ? -1 : 0);
  const now = { position: [300, -400, 300], target: [0, 0, 0], up: [0, 0, 1], height: 100, projection: 'orthographic' };
  const seen = [], size = [640, 360];
  let edge = 0, whole = true;
  const far = [];
  for (let t = 0; t < 20; t += 1 / 30) {
    const view = viewAt(timeline, t, { camera: how }, size, now, boxes), c = view.camera, i = timeline.indexAt(t);
    whole &&= !view.section && !view.hidden.length;
    seen.push(new THREE.Vector3(...c.position));
    const camera = new THREE.PerspectiveCamera(c.fov, size[0] / size[1], 1, 1e5);
    camera.position.copy(seen.at(-1));
    camera.up.set(...c.up);
    camera.lookAt(...c.target);
    camera.updateMatrixWorld();
    far.push(seen.at(-1).distanceTo(new THREE.Vector3(...c.target)));
    // On its way to the next parts, the camera leaves these.
    if (how === 'follow' && (timeline.starts[i + 1] ?? 20) - t < 2 && t < 19.5) continue;
    for (const { min, max } of boxes(i, how === 'follow' && t < 19.5)) for (const x of [min.x, max.x]) for (const y of [min.y, max.y]) for (const z of [min.z, max.z]) {
      const p = new THREE.Vector3(x, y, z).project(camera);
      edge = Math.max(edge, Math.abs(p.x), Math.abs(p.y));
    }
  }
  const uneven = seen.slice(2).map((p, i) => p.clone().sub(seen[i + 1]).sub(seen[i + 1].clone().sub(seen[i])).length() / p.length());
  const path = seen.slice(1).reduce((sum, p, i) => sum + p.distanceTo(seen[i]), 0);
  return { uneven: Math.max(...uneven), edge, whole, path, back: far.at(-1) / far[0], last: far[Math.ceil(timeline.starts.at(-1) * 30)] / far.at(-1) };
}"""
# The share of a picture that is clearly red.
RED = """async data => {
  const image = new Image();
  image.src = data;
  await image.decode();
  const g = new OffscreenCanvas(image.width, image.height).getContext('2d');
  g.drawImage(image, 0, 0);
  const { data: p } = g.getImageData(0, 0, image.width, image.height);
  let red = 0;
  for (let i = 0; i < p.length; i += 4) red += p[i] > p[i + 1] + 60 && p[i] > p[i + 2] + 60;
  return red / (p.length / 4);
}"""
PLAY = """data => new Promise((done, fail) => {
    const video = document.querySelector('video');
    video.onloadeddata = () => done([video.duration, video.videoWidth, video.videoHeight]);
    video.onerror = () => fail(video.error.message);
    video.src = data;
})"""


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        model = Path(folder) / "bracket.py"
        shutil.copy(HERE.parent / "examples" / "bracket.py", model)
        server = subprocess.Popen(
            ["uv", "run", "--no-project", "--python", ">=3.12,<3.15", str(HERE / "server.py"),
             "--parent-stdin", "--data", str(Path(folder) / "data")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            check(json.loads(server.stdout.readline()), model)
        finally:
            server.stdin.close()
            server.wait(30)
    print("page: ok")


def run_tool(page, name):
    page.keyboard.press("Alt+c")
    page.locator("#find").fill(name)
    page.keyboard.press("Enter")


def screens(page):
    """Opens each part of the window in turn and gives its name."""
    yield "start"
    page.locator("#gl").click(position={"x": 60, "y": 400}, button="right")
    yield "right-click menu"
    page.keyboard.press("Escape")
    for button in "#bMenu", "#viewButton", "#bTabs":
        page.locator(button).click()
        yield button
        page.keyboard.press("Escape")
    page.keyboard.press("Alt+c")
    yield "search"
    page.keyboard.press("Escape")
    for name in PANELS:
        run_tool(page, name + " panel")
        yield name
        page.locator("#dockClose").click()
    for name in DIALOGS:
        run_tool(page, name)
        page.locator("#dialog").wait_for()
        yield name
        for tab in page.locator("#dialog [role=tab]").all()[1:]:
            tab.click()
            yield f"{name}, {tab.inner_text()}"
        page.keyboard.press("Escape")
    page.locator("#track .slot").first.hover()
    yield "tooltip"


def fixed(page, api, load, picture, folder):
    """What once went wrong."""
    machine = folder / "machine.py"
    machine.write_text(MACHINE, "utf-8")
    assert api("open", {"path": str(machine), "wait": 240})["build"]["status"] == "ok"
    load("light")
    api("view", {"selection": [], "by": "claude"})

    def settle():
        page.wait_for_timeout(700)
        return api("state")

    before = picture()
    page.evaluate(LOSE)
    assert picture() == before, "a lost graphics context does not come back"

    page.get_by_role("tab", name="Gearbox").click()
    assert settle()["view"]["hidden"] == ["machine/plate"]
    assert page.get_by_role("tab", name="Gearbox").get_attribute("aria-selected") == "true", "the one tab is not selected"
    page.get_by_role("tab", name="Whole model").click()
    assert settle()["view"]["hidden"] == [], "Whole model does not bring the parts back"

    api("look", {"refs": ["machine/Gearbox/pin~2"], "color": "#ff0000"})
    run_tool(page, "Appearance and material panel")
    page.locator("#dockBody .use", has_text="#ff0000").wait_for()

    api("view", {"selection": ["machine/plate"]})
    run_tool(page, "Properties panel")
    density = page.get_by_label("Density")
    density.fill("1")
    page.keyboard.press("Escape")
    state = settle()
    assert "density" not in state["look"].get("machine/plate", {}), "Escape saved the half-typed density"
    assert state["view"]["selection"] == ["machine/plate"], "Escape in a field cleared the selection"
    page.locator("#dockClose").click()

    run_tool(page, "Make a film")
    page.get_by_label("Length or speed").fill("1")
    page.get_by_label("Length or speed").press("Enter")
    assert page.locator("#dialog").is_visible(), "Enter closed the film dialog"
    # A full-size film takes minutes without a graphics card.
    with page.expect_download(timeout=300_000):
        page.get_by_role("button", name="Save the film").click()
        assert page.get_by_label("Background").is_disabled(), "a setting can be changed during a film"
        assert page.get_by_role("button", name="Save the film").is_disabled(), "a second film can be started"
        # Another tool takes the dialog's place; the film goes on.
        run_tool(page, "Measure")


def check(ready, model):
    base = f"http://127.0.0.1:{ready['port']}/"

    def api(path, body=None):
        request = urllib.request.Request(base + "api/" + path, None if body is None else json.dumps(body).encode(),
                                         {"X-Token": ready["token"], "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as answer:
            return json.load(answer)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", args=["--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 850, "height": 1290})
        errors = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))

        def load(theme):
            page.context.add_cookies([{"name": "cad-theme", "value": theme, "url": base}])
            page.goto(ready["url"])
            page.locator("#docState.ok").wait_for(timeout=60_000)
            # The build is done before its parts are here, and only then is the model's own name known.
            page.locator("#docName", has_text=re.compile(r"\S")).wait_for(timeout=60_000)
            page.wait_for_timeout(1000)

        def picture():
            page.wait_for_timeout(600)
            return page.locator("#gl").screenshot()

        state = api("open", {"path": str(model), "wait": 240})
        assert state["build"]["status"] == "ok", state["build"]
        load("light")
        assert page.locator("#tree .part").count() >= 3, "the tree lacks parts"

        run_tool(page, "Properties panel")
        box = page.locator("#gl").bounding_box()
        for across, down in [(.5, .5), (.45, .55), (.55, .6), (.4, .45), (.6, .55)]:
            page.mouse.click(box["x"] + box["width"] * across, box["y"] + box["height"] * down)
            page.wait_for_timeout(300)
            if api("state")["view"]["selection"]:
                break
        assert api("state")["view"]["selection"], "a click selects nothing"
        assert "Reference" in page.locator("#dockBody").inner_text(), "Properties stays empty"
        page.locator("#dockClose").click()

        api("view", {"selection": [], "by": "claude"})
        whole = picture()
        api("view", {"section": {"axis": "x", "offset": 0, "flip": False}, "by": "claude"})
        cut = picture()
        assert cut != whole, "the section does not draw"
        load("dark")
        assert picture() != cut, "the dark theme does not draw"
        api("view", {"section": None, "by": "claude"})

        page.evaluate(NOTE_TEXT)
        film = model.with_name("film.mp4")
        answer = api("film", {"path": str(film), "seconds": 1, "size": [320, 240], "wait": 180})["film"]
        assert answer["done"] == 1 and not answer["error"], answer
        drawn = page.evaluate("[...window.drawn]")
        assert "Post Bracket" in drawn and "BRK-000" in drawn, f"the film does not name the model: {drawn}"
        assert page.evaluate(BEGINNING) == 1, "a film starts with another model"
        cameras = {how: page.evaluate(CAMERA, how) for how in ("orbit", "follow", "grow", "still")}
        for how, camera in cameras.items():
            assert camera["uneven"] < 0.002 and camera["edge"] < 0.9 and camera["whole"], f"the film's camera jumps with {how}: {camera}"
        assert cameras["still"]["path"] < 1e-6, f"a film without movement moves: {cameras['still']}"
        assert cameras["grow"]["back"] > 1.5, f"the camera does not zoom out as the model grows: {cameras['grow']}"
        assert cameras["follow"]["last"] < 0.7, f"the camera does not go to the new parts: {cameras['follow']}"
        player = browser.new_page()
        # A see-through part is drawn on its own, and still in its color.
        api("look", {"refs": [POST], "color": "#ff0000", "opacity": 0.6})
        red = player.evaluate(RED, "data:image/png;base64," + base64.b64encode(picture()).decode())
        assert red > 0.005, f"a see-through part loses its color: {red}"
        api("look", {"refs": [POST], "color": None, "opacity": None})
        player.set_content("<video muted></video>")
        length, *size = player.evaluate(PLAY, "data:video/mp4;base64," + base64.b64encode(film.read_bytes()).decode())
        assert abs(length - 1) < 0.05 and size == [320, 240], (length, size)
        player.close()

        # Pictures and the report come from a studio of their own: the window stays as it is.
        box = page.locator("#viewport").bounding_box()
        middle = {"x": box["x"] + box["width"] * 0.3, "y": box["y"] + box["height"] * 0.3,
                  "width": box["width"] * 0.4, "height": box["height"] * 0.4}
        before = page.screenshot(clip=middle)
        parts = {}
        for name, scene in {"whole": {}, "post": {"refs": [POST]}, "front": {"view": "front"}}.items():
            file = model.with_name(f"{name}.png")
            assert api("shot", {"width": 400, "height": 300, "scene": scene, "path": str(file)})["size"] == file.stat().st_size
            parts[name] = file.read_bytes()
        assert len(set(parts.values())) == 3, "pictures of different things look the same"
        api("record", {"entries": [{"kind": "request", "t": 1.8e12, "text": "A bracket for a 20 mm post"},
                                   {"kind": "time", "category": "Modeling", "seconds": 90.5}]})
        model.with_name("requirements.md").write_text(
            "| Requirement | Value | Source | Check | Result |\n|---|---|---|---|---|\n| Holds the post | 20 mm | Request | measured | met |\n", "utf-8")
        pdf = model.with_name("report.pdf")
        answer = api("report", {"path": str(pdf), "purpose": "Holds a post.", "result": "It fits."})
        assert pdf.read_bytes()[:5] == b"%PDF-" and answer["pages"] > 4, answer
        assert not {"requirements", "requests", "pictures"} & set(answer["missing"]), answer
        assert page.screenshot(clip=middle) == before, "a report changes the window"

        fixed(page, api, load, picture, model.parent)
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"

        spacing, faults = (HERE / "test_spacing.js").read_text("utf-8"), []

        def measure(name):
            page.wait_for_timeout(250)
            faults.extend(f"{name}: {fault}" for fault in page.evaluate(spacing))

        for (width, height), theme in itertools.product([(850, 1290), (420, 800)], ["light", "dark"]):
            page.set_viewport_size({"width": width, "height": height})
            load(theme)
            api("view", {"selection": [POST]})
            for name in screens(page):
                measure(f"{width} {theme}, {name}")
        for width in 420, 320:
            page.set_viewport_size({"width": width, "height": 720})
            page.wait_for_timeout(500)
            assert page.evaluate("document.documentElement.scrollWidth") <= width, f"sideways scrolling at {width} px"
        model.write_text("show(", "utf-8")
        page.locator("#sFailed").wait_for(timeout=60_000)
        measure("failed build")
        assert not faults, "\n".join(faults)
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
