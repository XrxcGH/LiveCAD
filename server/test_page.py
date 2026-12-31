"""uv run --with playwright python server/test_page.py  (needs Chrome: Playwright's Chromium has no H.264)"""
import base64
import itertools
import json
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
# What a film writes on its frames.
NOTE_TEXT = """() => {
  const { prototype } = OffscreenCanvasRenderingContext2D, { fillText } = prototype;
  window.drawn = new Set();
  prototype.fillText = function (text, ...rest) { window.drawn.add(text); return fillText.call(this, text, ...rest); };
}"""
BEGINNING = "import('/static/timeline.js').then(m => m.beginning([{ path: 'a' }, { path: 'b' }, { path: 'b' }]))"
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
            page.wait_for_timeout(1000)

        def picture():
            page.wait_for_timeout(600)
            return page.locator("#gl").screenshot()

        state = api("open", {"path": str(model), "wait": 240})
        assert state["build"]["status"] == "ok", state["build"]
        load("light")
        assert page.locator("#tree .part").count() >= 3, "the tree has no parts"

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
        player = browser.new_page()
        player.set_content("<video muted></video>")
        length, *size = player.evaluate(PLAY, "data:video/mp4;base64," + base64.b64encode(film.read_bytes()).decode())
        assert abs(length - 1) < 0.05 and size == [320, 240], (length, size)
        player.close()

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
