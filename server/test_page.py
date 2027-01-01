"""uv run --with playwright python server/test_page.py  (needs Chrome: Playwright's Chromium has no H.264)"""
import base64
import itertools
import json
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
POST = "BRK-000 Post Bracket/BRK-102 Post"
PANELS = "Properties", "Appearance and material", "Parts table", "Motion", "Activity", "Notes"
DIALOGS = "Material", "Appearance", "Section view", "Exploded view", "Move", "Export", "Make a film"
# One sub-assembly of two copies beside a loose part.
MACHINE = """from build123d import *
from motion import hinge
pins = [Pos(x, 0, 0) * Box(10, 10, 10) for x in (0, 20)]
for pin in pins:
    pin.label = "pin"
plate = Pos(10, 30, 0) * Box(30, 30, 5)
plate.label = "plate"
hinge(plate, Axis.X, "Swing", limits=(0, 90))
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
  // What the window has exploded or see-through stays out of the film.
  const { app } = await import('/static/store.js'), kept = app.view;
  app.view = { ...kept, explode: 1, ghost: ['a'] };
  let edge = 0, whole = true;
  const far = [];
  for (let t = 0; t < 20; t += 1 / 30) {
    const view = viewAt(timeline, t, { camera: how }, size, now, boxes), c = view.camera, i = timeline.indexAt(t);
    whole &&= !view.section && !view.hidden.length && !view.explode && !view.ghost.length;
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
  app.view = kept;
  const uneven = seen.slice(2).map((p, i) => p.clone().sub(seen[i + 1]).sub(seen[i + 1].clone().sub(seen[i])).length() / p.length());
  const path = seen.slice(1).reduce((sum, p, i) => sum + p.distanceTo(seen[i]), 0);
  return { uneven: Math.max(...uneven), edge, whole, path, back: far.at(-1) / far[0], last: far[Math.ceil(timeline.starts.at(-1) * 30)] / far.at(-1) };
}"""
# A film whose arm then swings from level to straight up: how unevenly the camera moves, how far it goes, how much of
# the frame the machine fills at most, how long it is, and where the arm is on the way.
RUN = """async how => {
  const [{ viewAt, runOf, withRun }, { makeTimeline }, { placer }, THREE] = await Promise.all(
    ['/static/film.js', '/static/timeline.js', '/static/joints.js', 'three'].map(m => import(m)));
  const joint = { name: 'Arm', kind: 'hinge', point: [0, 0, 0], direction: [0, 1, 0], limits: [-90, 0], on: null, follows: null };
  const parts = [{ bbox: [[-20, -20, -20], [0, 20, 0]] }, { joint: 'Arm', bbox: [[0, -5, 0], [200, 5, 10]] }];
  const boxes = parts.map(p => new THREE.Box3(...p.bbox.map(c => new THREE.Vector3(...c))));
  const builds = [{ id: 1, time: 0, path: 'a', name: 'a', summary: { bbox: [[-20, -20, -20], [200, 20, 10]] } }];
  const run = runOf({ joints: [joint], parts }, true);
  const timeline = withRun(makeTimeline({ builds, views: [], activity: [] }, { seconds: 6, camera: how }), run);
  timeline.own = { number: '', name: 'a' };
  const now = { position: [100, -400, 200], target: [0, 0, 0], up: [0, 0, 1], height: 100, projection: 'orthographic' };
  const seen = [], poses = [], p = new THREE.Vector3(), size = [640, 360];
  let edge = 0;
  for (let t = 0; t < timeline.seconds; t += 1 / 30) {
    const { camera: c, pose } = viewAt(timeline, t, { camera: how }, size, now, () => boxes);
    seen.push(new THREE.Vector3(...c.position));
    poses.push(pose.Arm ?? 0);
    const camera = new THREE.PerspectiveCamera(c.fov, size[0] / size[1], 1, 1e5), turn = placer(new Map([['Arm', joint]]), { pose })('', 'Arm');
    camera.position.copy(seen.at(-1));
    camera.up.set(...c.up);
    camera.lookAt(...c.target);
    camera.updateMatrixWorld();
    boxes.forEach(({ min, max }, i) => [0, 1, 2, 3, 4, 5, 6, 7].forEach(k => {
      p.set(k & 1 ? min.x : max.x, k & 2 ? min.y : max.y, k & 4 ? min.z : max.z);
      if (i && turn) p.applyMatrix4(turn);
      p.project(camera);
      edge = Math.max(edge, Math.abs(p.x), Math.abs(p.y));
    }));
  }
  const uneven = seen.slice(2).map((q, i) => q.clone().sub(seen[i + 1]).sub(seen[i + 1].clone().sub(seen[i])).length() / q.length());
  return { uneven: Math.max(...uneven), edge, path: seen.slice(1).reduce((sum, q, i) => sum + q.distanceTo(seen[i]), 0),
    seconds: timeline.seconds, before: poses[179], up: poses[240], end: poses.at(-1), told: run.told(1) };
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
# The part in the colors of its stress is drawn on its own, and stays there to click and fit.
STRESS = """async ref => {
  const [{ app }, { showStress, clearStress }] = await Promise.all(['store', 'stress'].map(m => import(`/static/${m}.js`)));
  await showStress(app.viewer, ref, { field: 'flat', safety: 24, needs: 2, stress: 10, yield: 240, deflection: 0.5 });
  const seen = { visible: app.viewer.model.byRef.get(ref).visible, legend: document.querySelector('.stress-legend').innerText };
  clearStress(app.viewer);
  return seen;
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


def fixed(page, api, load, picture, folder, errors):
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

    corners = [(0, 0, 0, 1, 0, 0, 0), (40, 0, 0, 5, 0, 0, -0.2), (0, 40, 0, 10, 0, 0, -0.5)]
    solved = struct.pack("<2I21f3I", 3, 1, *sum(corners, ()), 0, 1, 2)
    page.route("**/api/field?*", lambda route: route.fulfill(body=solved))
    seen = page.evaluate(STRESS, "machine/plate")
    page.unroute("**/api/field?*")
    assert seen["visible"] and "10 MPa" in seen["legend"] and "Bent" in seen["legend"], seen

    assert page.evaluate("import('/static/checksui.js').then(m => [m.names(['a/pin', 'a/pin~2']), m.names(['a/Block', 'a/Base'])])") == [
        "pin × 2", "Block and 1 more"]

    run_tool(page, "Export")
    one_each = page.get_by_label("One file per part")
    page.get_by_label("What to export").select_option("all")
    page.get_by_label("Format").select_option("csv")
    assert one_each.is_disabled() and not one_each.is_checked(), "a cut list can be asked for per part"
    page.get_by_label("Format").select_option("sheets")
    assert page.get_by_label("One file per sheet").is_checked(), "sheet layouts are asked for as one file"
    page.get_by_label("Format").select_option("dxf")
    assert one_each.is_disabled() and one_each.is_checked(), "one DXF file for different parts"
    page.locator("#dialog").get_by_role("button", name="Export").click()
    page.get_by_text("Could not export:").wait_for()
    errors.remove(next(e for e in errors if "400 (Bad Request)" in e))  # the refusal just asked for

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
    page.keyboard.press("Escape")

    # A joint is moved by its slider and its number, never past its limits, and moves in a film.
    run_tool(page, "Motion panel")
    swing = page.get_by_role("group", name="Swing")
    swing.get_by_role("slider").focus()
    page.keyboard.press("End")
    assert settle()["view"]["pose"] == {"Swing": 90}, "the slider does not move the joint"
    swing.get_by_role("spinbutton").fill("30")
    page.keyboard.press("Enter")
    assert settle()["view"]["pose"] == {"Swing": 30}, "the number does not move the joint"
    page.locator("#dockClose").click()
    page.evaluate(NOTE_TEXT)
    answer = api("film", {"path": str(folder / "run.mp4"), "seconds": 1, "size": [320, 240], "fps": 5, "motion": True, "overwrite": True, "wait": 180})["film"]
    assert answer["done"] == 1 and not answer["error"], answer
    assert "Swing 45°" in page.evaluate("[...window.drawn]"), "the machine does not run in the film"
    # A simulation plays by itself, can be dragged, and moves in a film.
    run_tool(page, "Motion panel")
    pieces = ["machine/plate", "machine/Gearbox/pin", "machine/Gearbox/pin~2"]
    api("look", {"refs": pieces, "density": 1.2})  # the script has no material: the window's counts
    ran = api("simulate", {"code": "motor('Swing', torque=50, speed=300)\ngoal('Swing', 60)", "seconds": 1, "wait": 600})["simulation"]
    assert ran["summary"], ran["error"]
    simulation = page.get_by_role("group", name="Simulation")
    simulation.get_by_role("button", name="Play the simulation").wait_for(timeout=30_000)
    simulation.get_by_role("slider").focus()
    page.keyboard.press("Home")  # it plays by itself: at its end already, End alone would change nothing
    page.keyboard.press("End")
    assert abs(float(swing.get_by_role("spinbutton").input_value()) - 60) < 2, "the simulation does not move the joint"
    assert settle()["view"]["pose"] == {"Swing": 30}, "a simulation changes the pose"
    api("view", {"pose": {"Swing": 10}, "by": "claude"})
    page.wait_for_timeout(700)
    assert float(swing.get_by_role("spinbutton").input_value()) == 10, "a simulation hides the pose that Claude shows"
    page.get_by_role("button", name="Put all back").click()
    page.locator("#dockClose").click()
    answer = api("film", {"path": str(folder / "run.mp4"), "seconds": 1, "size": [320, 240], "fps": 5, "motion": "simulation", "overwrite": True, "wait": 180})["film"]
    assert answer["done"] == 1 and not answer["error"], answer
    assert "Simulation, 0.4 s" in page.evaluate("[...window.drawn]"), "the simulation is not in the film"
    api("view", {"pose": {}, "by": "claude"})
    api("look", {"refs": pieces, "density": None})

    # A lit finding whose rebuild drops a see-through part still puts the view back.
    run_tool(page, "Checks panel")
    page.locator(".check-row.entry", has_text="pin").first.click()
    assert len(settle()["view"]["ghost"]) == 2, "the other parts are not see-through"
    sound = MACHINE.replace("(0, 20)", "(0, 10)").replace("[Compound(label=\"Gearbox\", children=pins), plate]",
                                                          "[Compound(label=\"Gearbox\", children=pins)]")
    machine.write_text(sound, "utf-8")
    page.locator(".checks-head.passed").wait_for(timeout=240_000)
    assert settle()["view"]["ghost"] == [], "parts stay see-through after the finding is gone"

    # A mass limit that is over shows in the panel as soon as a density is set in the window.
    limited = sound.replace("plate = Pos", "pins[1].max_mass = 0.0005\nplate = Pos")
    machine.write_text(limited, "utf-8")
    page.locator(".check-row.entry", has_text="Not known to be kept: 1 part has no mass.").wait_for(timeout=240_000)
    page.locator(".checks-head b", has_text="Passed, 1 limit not checked").wait_for(timeout=240_000)
    assert page.locator(".checks-head.passed").count() == 0, "a limit that nobody can check passes"
    api("look", {"refs": ["machine/Gearbox/pin~2"], "density": 1})
    page.locator(".check-row.entry.bad", has_text="1.00 of 0.50 g").click()
    assert settle()["view"]["ghost"] == ["machine/Gearbox/pin"], "the finding does not light its parts"
    # What someone changes and changes back is still put back.
    for ghost in [], ["machine/Gearbox/pin"]:
        api("view", {"ghost": ghost, "by": "claude"})
        settle()
    page.keyboard.press("Escape")
    assert settle()["view"]["ghost"] == [], "parts stay see-through after a change that was taken back"
    page.locator(".check-row.entry.bad", has_text="1.00 of 0.50 g").click()
    # A part that a build adds beside the lit ones is see-through too.
    beside = limited.replace("children=pins)]", "children=pins), plate]")
    assert beside != limited
    for text, ghost in (beside, {"machine/Gearbox/pin", "machine/plate"}), (limited, {"machine/Gearbox/pin"}):
        machine.write_text(text, "utf-8")
        for _ in range(240):
            view = settle()["view"]
            if set(view["ghost"]) == ghost:
                break
        assert set(view["ghost"]) == ghost and list(view["highlight"]) == ["machine/Gearbox/pin~2"], view
    assert page.locator(".checks-head.passed").count() == 0, "a limit that is over passes"
    red = settle()["view"]["highlight"]["machine/Gearbox/pin~2"]
    api("look", {"refs": ["machine/Gearbox/pin~2"], "density": 0.500004})
    page.locator(".check-row.entry.bad", has_text="0.500004 of 0.500000 g").wait_for()
    assert page.get_by_text("Over its limit by 0.000004 g.").count(), "the excess reads as nothing"
    api("look", {"refs": ["machine/Gearbox/pin~2"], "density": 0.4})
    page.locator(".checks-head.passed").wait_for()
    assert settle()["view"]["highlight"]["machine/Gearbox/pin~2"] != red, "a limit that is kept now stays red"
    # Someone shows the other parts again: a later build that colors the lit one anew leaves that alone.
    api("view", {"ghost": [], "by": "claude"})
    settle()
    machine.write_text(sound.replace("plate = Pos", "pins[1].max_mass = 0.0003\nplate = Pos"), "utf-8")
    page.locator(".check-row.entry.bad", has_text="0.40 of 0.30 g").wait_for(timeout=240_000)
    for _ in range(60):  # the row is there before the new model is, which takes a slow computer a while
        view = settle()["view"]
        if view["highlight"] == {"machine/Gearbox/pin~2": red}:
            break
    assert (view["highlight"], view["ghost"]) == ({"machine/Gearbox/pin~2": red}, []), view
    api("look", {"refs": ["machine/Gearbox/pin~2"], "density": None})
    page.locator("#dockClose").click()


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
        runs = {how: page.evaluate(RUN, how) for how in cameras}
        for how, run in runs.items():
            assert run["uneven"] < 0.003 and run["edge"] < 0.9, f"the running machine leaves the frame with {how}: {run}"
            assert (run["seconds"], run["before"], round(run["up"]), run["end"], run["told"]) == (11, 0, -90, 0, "Arm -45°"), run
        assert runs["still"]["path"] < 1e-6, f"a film without movement moves as the machine runs: {runs['still']}"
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
        for _ in range(20):  # the fine shading comes back a moment after a redraw
            if (after := page.screenshot(clip=middle)) == before:
                break
            page.wait_for_timeout(500)
        assert after == before, "a report changes the window"

        fixed(page, api, load, picture, model.parent, errors)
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
