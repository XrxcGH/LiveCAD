"""uv run --with playwright python server/test_page.py  (needs Chrome: Playwright's Chromium has no H.264)"""
import base64
import itertools
import contextlib
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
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
# A screw with a nut that holds, beside a loose part.
BOLTED = """from build123d import *
from bd_warehouse.fastener import HexNut, SocketHeadCapScrew
plate = Box(20, 20, 10, align=(Align.CENTER, Align.CENTER, Align.MIN)) - Cylinder(2.75, 30)
screw = Pos(0, 0, 10) * SocketHeadCapScrew("M5-0.8", 16)
nut = HexNut("M5-0.8")
nut = Pos(0, 0, -nut.nut_thickness) * nut
block = Pos(50, 0, 0) * Box(5, 5, 5)
plate.label, block.label = "plate", "block"
show(Compound(label="bolted", children=[plate, screw, nut, block]))
"""
# A plate on a hinge, a tip that slides on it, a wheel that follows it the other way round, a rotor without limits, and
# a block whose hole is open at the front.
HAND = """from build123d import *
from motion import hinge, slide
plate = Pos(0, 30, 0) * Box(30, 40, 5)
plate.label = "plate"
hinge(plate, Axis.X, "Swing", limits=(0, 90))
tip = Pos(0, 60, 0) * Box(10, 10, 10)
tip.label = "tip"
slide(tip, Axis.Y, "Reach", limits=(0, 20), on="Swing")
wheel = Pos(40, 10, 0) * Box(10, 30, 10)
wheel.label = "wheel"
hinge(wheel, Axis((40, 0, 0), (1, 0, 0)), "Wheel", follows=("Swing", -1))
rotor = Pos(40, 45, 0) * Box(10, 30, 4)
rotor.label = "rotor"
hinge(rotor, Axis((40, 45, 0), (0, 0, 1)), "Spin")
block = Pos(-50, 0, 0) * Box(30, 30, 20) - Pos(-50, -12, 0) * Cylinder(6, 40)
block.label = "block"
show(Compound(label="hand", children=[plate, tip, wheel, rotor, block]))
"""
LOADED = """from build123d import *
import strength
from motion import hinge
arm = Pos(200, 130, 50) * Box(100, 10, 10)
arm.label, arm.material, arm.process = "arm", "alu_g6061_t6", "mill"
ends = arm.faces().sort_by(Axis.X)
strength.study(arm, ends[0], [strength.force(ends[-1], (0, 0, -3000))])
block = Pos(230, 200, 50) * Box(SIZE, 10, 10)
block.label = "block"
show(Compound(label="loaded", children=[arm, block]))
"""
# Where a point is in the window: of a part as it was built, or without a part, of the model as it is seen.
WHERE = """([ref, point]) => {
  const { viewer } = app, box = document.querySelector('#gl').getBoundingClientRect();
  const { x, y } = viewer.project(point, viewer.model.byRef.get(ref));
  return [box.x + x, box.y + y];
}"""
# What a drag makes of a joint, in numbers, at 5 pixels for each mm. The part is on a joint that follows the one that
# moves, at `speed`. How far it stays behind the pointer: a lid on a hinge 2 mm above its top, seen from above, also at a
# tenth of the speed of its crank, an arm seen edge-on that goes round by 270 degrees, and a latch that moves by 20 pixels
# with the pointer up to 100 beside it. A full turn seen from a corner, and a hinge seen almost edge-on: the largest step
# while the pointer moves on by 5 degrees and shakes. A slide seen along its line, also through a lens: where it ends. A
# pinion that turns 7 times as fast: where it is when the pointer is at 90 degrees, outside of it.
NEAREST = """async () => {
  const [{ nearest, turnOf }, { placer }, { Vector3, OrthographicCamera, PerspectiveCamera }] = await Promise.all(['/static/drag.js', '/static/joints.js', 'three'].map(m => import(m)));
  const joint = (kind, point, direction) => ({ kind, point, direction, on: null, follows: null });
  function seen(joint, point, eye, up, lens, speed = 1) {
    const camera = lens ? new PerspectiveCamera(30, 1, 1, 2000) : new OrthographicCamera(-100, 100, 100, -100, 1, 2000);
    camera.position.set(...eye).setLength(400);
    camera.up.set(...up);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    const joints = new Map([['J', joint], ['P', { ...joint, follows: ['J', speed] }]]);
    return Object.assign(value => {
      const p = new Vector3(...point), moved = placer(joints, { pose: { J: value } })('', 'P');
      if (moved) p.applyMatrix4(moved);
      return p.project(camera).multiplyScalar(500).setZ(0);
    }, { joints });
  }
  const drag = (at, pointer, from, range) => nearest(value => at(value).sub(pointer), from, range, turnOf(at.joints, 'P', range));
  const late = (at, goal, from, range) => at(drag(at, at(goal), from, range)).distanceTo(at(goal));
  const behind = [[0, 1], [5, 1], [0, 0.1]].map(([from, speed]) => {
    const lid = seen(joint('hinge', [0, 0, 2], [1, 0, 0]), [0, 40, 0], [0, 0, 1], [0, 1, 0], false, speed);
    return Math.max(...[10, 30, 60, 90, 115].map(goal => late(lid, goal / speed, from / speed, [0, 120 / speed])));
  });
  const round = joint('hinge', [0, 0, 0], [0, 0, 1]), steps = (eye, from, to, range) => {
    const at = seen(round, [40, 0, 0], eye, [0, 0, 1]);
    let value = from, most = 0;
    for (let goal = from; goal <= to; goal += 5) {
      const next = drag(at, at(goal).add(new Vector3(0, goal % 10 ? 10 : -10, 0)), value, range);
      most = Math.max(most, Math.abs(next - value));
      value = next;
    }
    return [most, value];
  };
  behind.push(late(seen(round, [0, 40, 0], [0, -1, 0], [0, 0, 1]), 270, 0, [0, 270]));
  const latch = seen(joint('slide', [0, 0, 0], [1, 0, 0]), [0, 0, 0], [0, 0, 1], [0, 1, 0]);
  behind.push(Math.max(...[30, 60, 100].map(beside => {
    let value = 0, most = 0;
    for (let goal = 0; goal <= 4; goal += 0.2) {
      value = drag(latch, latch(goal).add(new Vector3(0, beside, 0)), value, [0, 4]);
      most = Math.max(most, latch(value).distanceTo(latch(goal)));
    }
    return most;
  })));
  const pinion = range => 7 * drag(seen(round, [40, 0, 0], [0, 0, 1], [0, 1, 0], false, 7), new Vector3(0, 220, 0), 0, range);
  const slide = lens => { const at = seen(joint('slide', [0, 0, 0], [0, 1, 0]), [3, 0, 5], [0, -1, 0], [0, 0, 1], lens); return drag(at, at(5).add(new Vector3(-80, 40, 0)), 5, [0, 20]); };
  return { behind, turn: steps([1, -1, 1], 0, 190, [-180, 180]), edge: steps([0, -1, 0.1], 30, 90, [-180, 180]), slides: [slide(false), slide(true)], pinions: [pinion([-180, 180]), pinion([-Infinity, Infinity])] };
}"""
# As if a simulation had moved the whole machine.
AWAY = """() => import('three').then(({ Matrix4 }) => {
  app.viewer.placed = { pose: { Swing: 20 }, free: [], base: new Matrix4().makeTranslation(0, 12, 0) };
  app.viewer.apply(app.view);
})"""
# The menu of a part that leaves together with its joint, as the history draws it.
LEAVING = """() => {
  const { viewer } = app, { model } = viewer;
  viewer.model = { ...model, joints: new Map() };
  try { app.contextMenu({ refs: ['hand/plate'] }, 100, 100); } finally { viewer.model = model; }
}"""
LOSE = """async () => {
  const lose = document.querySelector('#gl').getContext('webgl2').getExtension('WEBGL_lose_context');
  const wait = ms => new Promise(done => setTimeout(done, ms));
  lose.loseContext();
  await wait(300);
  lose.restoreContext();
  await wait(1500);
}"""
# A finding is clicked and Escape pressed within a tenth of a second, and a build drops one of the see-through parts
# meanwhile; then the same with a change by Claude: what the page takes over, and what it sends. Last, a part is shown and
# hidden again before either was sent, and later Claude shows it.
LATE = """async () => {
  const { viewSync, pageId } = await import('/static/net.js'), { fetch } = window, sent = [], taken = [];
  window.fetch = async (path, { body }) => { sent.push(JSON.parse(body).ghost); return new Response('{}'); };
  for (const by of [pageId, 'claude']) {
    const sync = viewSync(() => {});
    sync.external({ ghost: [], by: 'claude' });
    sync.send({ ghost: ['a', 'b'] });
    sync.send({ ghost: [] });
    taken.push(sync.external({ ghost: ['a', 'b'], by: pageId }), sync.external({ ghost: ['a'], by }));
    await new Promise(done => setTimeout(done, 300));
  }
  const sync = viewSync(() => {});
  sync.external({ hidden: ['e'], by: 'claude' });
  for (const change of [{ compare: 1 }, { hidden: [] }, { hidden: ['e'] }]) sync.send(change);
  await new Promise(done => setTimeout(done, 300));
  sync.external({ compare: 1, hidden: ['e'], by: pageId });
  taken.push(sync.waiting(), sync.external({ hidden: [], by: 'claude' }));
  window.fetch = fetch;
  return [taken, sent];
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
# Comes back once the page has the state with this number.
SEEN = """async rev => {
  const { app } = await import('/static/store.js');
  for (let i = 0; app.state.rev < rev; i++) {
    if (i > 600) throw Error('the page does not get the state');
    await new Promise(done => setTimeout(done, 50));
  }
}"""
# The least contrast of the letters on the view cube, seen from every side: a name on its face, also the one under the
# mouse, and an axis letter on its outline, or without one on all that can be behind it.
CONTRAST = """async () => {
  const [{ createCube }, { STUDIO }] = await Promise.all(['cube', 'viewer'].map(m => import(`/static/${m}.js`)));
  const ctx = new OffscreenCanvas(1, 1).getContext('2d', { willReadFrequently: true }), known = {}, least = {};
  const light = color => known[color] ??= (() => {
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = [...ctx.getImageData(0, 0, 1, 1).data].map(v => v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  })();
  const see = (what, letter, behind) => {
    const [a, b] = [light(letter), light(behind)].sort((x, y) => y - x);
    least[what] = Math.min(least[what] ?? 99, (a + 0.05) / (b + 0.05));
  };
  const fill = node => getComputedStyle(node).fill, root = document.documentElement;
  const over = document.querySelector('#cube .side:hover');
  see('under the mouse', fill(over.querySelector('text')), fill(over.querySelector('rect')));
  const view = [getComputedStyle(root).getPropertyValue('--canvas').trim(), ...STUDIO[root.dataset.theme]];
  const host = document.createElement('div');
  document.querySelector('#navigator').append(host);
  const turn = createCube(host, () => {}), at = d => d * Math.PI / 180;
  for (let up = -90; up <= 90; up += 15) for (let round = 0; round < 360; round += 15) {
    turn({ position: [Math.cos(at(up)) * Math.cos(at(round)), Math.cos(at(up)) * Math.sin(at(round)), Math.sin(at(up))], target: [0, 0, 0], up: [0, 0, 1] });
    const sides = [...host.querySelectorAll('.side')].filter(s => s.style.display !== 'none');
    for (const side of sides) see(side.querySelector('text').textContent, fill(side.querySelector('text')), fill(side.querySelector('rect')));
    for (const text of host.querySelectorAll('text.axis')) {
      const { stroke, strokeWidth, paintOrder } = getComputedStyle(text), lined = stroke !== 'none' && parseFloat(strokeWidth) >= 3 && paintOrder.startsWith('stroke');
      for (const behind of lined ? [stroke] : [...view, ...sides.map(s => fill(s.querySelector('rect')))]) see(text.textContent, fill(text), behind);
    }
  }
  host.remove();
  return least;
}"""
# Each font sits at its own height in a line, and the browser rounds that for each size, so texts of two sizes can part by
# a pixel. The spacing is the page's own, so it is measured with every font at one height: that of Segoe UI. Normal and bold
# text keep a face each, so that their widths stay what they are.
WEIGHTS = """() => document.body.append(...[400, 600].map(weight => {
  const text = Object.assign(document.createElement('p'), { id: `w${weight}`, textContent: 'Text' });
  text.style.fontWeight = weight;
  return text;
}))"""
STEADY = """async ([normal, bold]) => {
  document.querySelectorAll('#w400, #w600').forEach(text => text.remove());
  for (const [weight, font, other] of [['400', normal, 'Arial'], ['600 900', bold, 'Arial Bold']]) document.styleSheets[0].insertRule(
    `@font-face { font-family: Steady; font-weight: ${weight}; src: local("${font}"), local("${other}");
      ascent-override: 108%; descent-override: 23%; line-gap-override: 0%; }`);
  document.body.style.fontFamily = 'Steady';
  await Promise.all([400, 600].map(weight => document.fonts.load(`${weight} 13px Steady`)));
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


def wait_until(page, what, seconds=60):
    """wait_for_function runs text as code inside the page, which its content rules forbid."""
    for _ in range(seconds * 10):
        if page.evaluate(f"!!({what})"):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"still not so after {seconds} s: {what}")


def readable(page):
    page.locator("#cube").get_by_role("button", name="View from top", exact=True).hover()
    least = page.evaluate(CONTRAST)
    assert min(least.values()) >= 4.5, f"letters on the view cube are hard to read: {least}"


def steady(page):
    page.evaluate(WEIGHTS)
    tools = page.context.new_cdp_session(page)
    for domain in "DOM", "CSS":
        tools.send(f"{domain}.enable")
    root = tools.send("DOM.getDocument")["root"]["nodeId"]
    texts = [tools.send("DOM.querySelector", {"nodeId": root, "selector": f"#w{weight}"}) for weight in (400, 600)]
    for _ in range(50):    # a text that is not drawn yet has no font
        fonts = [tools.send("CSS.getPlatformFontsForNode", text)["fonts"] for text in texts]
        if all(fonts):
            break
        page.wait_for_timeout(100)
    page.evaluate(STEADY, [found[0]["postScriptName"] for found in fonts])
    tools.detach()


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
    assert api("open", {"path": str(folder / "bracket.py"), "wait": 240})["build"]["status"] == "ok"  # an earlier build to play back
    machine = folder / "machine.py"
    machine.write_text(MACHINE, "utf-8")
    assert api("open", {"path": str(machine), "wait": 240})["build"]["status"] == "ok"
    load("light")
    api("view", {"selection": [], "by": "claude"})

    def settle():
        page.wait_for_timeout(700)
        while True:  # a page on a slow machine hears of a change later
            state = api("state")
            page.evaluate(SEEN, state["rev"])
            if api("state")["rev"] == state["rev"]:
                return state

    before = picture()
    page.evaluate(LOSE)
    assert picture() == before, "a lost graphics context does not come back"

    twist = page.locator("#tree .node[aria-expanded] .twist").first
    for name in "Collapse", "Expand":
        assert {twist.get_attribute("aria-label"), twist.get_attribute("title")} == {name}, f"a row of the tree does not say {name}"
        twist.click()
    assert page.locator("nav:not([aria-label])").count() == 0, "a region of the window has no name"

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

    told = [page.evaluate("refs => import('/static/checksui.js').then(m => m.names(refs))", [f"a/{label}" for label in labels]) for labels in (
        ("pin", "pin~2"), ("Block", "Base"), ("TST-101 Bar", "TST-101 Bar~2"), ("TST-101 Bar", "TST-102 Bar"))]
    assert told == ["pin × 2", "Block and 1 more", "Bar × 2", "Bar TST-101 and 1 more"], told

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
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")

    def older():
        page.locator("#track .slot").first.click()
        wait_until(page, "app.past")
        page.locator("#bBack").click()

    def glimpse():  # back before the server has answered
        page.evaluate("""async () => {
          document.querySelector('#bPlay').click();
          while (!app.past) await new Promise(requestAnimationFrame);
          document.querySelector('#bLive').click();
        }""")

    for look in older, glimpse:
        look()
        view = settle()["view"]
        for seen in view, page.evaluate("app.view"):
            assert (seen["highlight"], seen["ghost"]) == ({}, []), f"{look.__name__} leaves the colors of a finding behind"
        page.locator(".check-row.entry", has_text="pin").first.click()
        assert len(settle()["view"]["ghost"]) == 2, "a finding does not light up after playback"
    assert page.evaluate(LATE) == [[{}, {}, {}, {"ghost": ["a"]}, {}, {"hidden": []}], [["a", "b"], [], ["a", "b"], None, None, None]], \
        "Escape right after a click is lost, or a later change by Claude"
    # It stays lit while a new build is checked that still has it, also in a narrow window with the panel closed.
    page.set_viewport_size({"width": 600, "height": 1290})
    page.locator("#dockClose").click()
    lit, shown = settle()["view"], api("state")["build"]["shown"]
    machine.write_text(MACHINE + "# again\n", "utf-8")
    for _ in range(240):
        state = settle()
        assert (state["view"]["highlight"], state["view"]["ghost"]) == (lit["highlight"], lit["ghost"]), "a finding goes out while it is checked again"
        if state["build"]["shown"] != shown and (state["checks"] or {}).get("build") == state["build"]["shown"] and not state["checks"]["running"]:
            break
    assert state["build"]["shown"] != shown and not state["checks"]["running"], "the new build was not checked"
    page.set_viewport_size({"width": 850, "height": 1290})
    run_tool(page, "Checks panel")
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
    blue = settle()["view"]["highlight"]["machine/Gearbox/pin~2"]
    assert blue != red, "a limit that is kept now stays red"
    # In a narrow window the finding is looked at with the panel closed.
    page.set_viewport_size({"width": 600, "height": 1290})
    page.locator("#dockClose").click()
    for density, color in (1, red), (0.4, blue):
        api("look", {"refs": ["machine/Gearbox/pin~2"], "density": density})
        assert settle()["view"]["highlight"] == {"machine/Gearbox/pin~2": color}, "a finding keeps its old color while the panel is closed"
    page.set_viewport_size({"width": 850, "height": 1290})
    run_tool(page, "Checks panel")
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

    # A surface stops no check, and is named as the one that was not checked.
    skin = sound.replace("plate = Pos", "skin = Pos(0, 0, 5) * Face.make_rect(10, 10)\nskin.label = 'skin'\nplate = Pos")
    machine.write_text(skin.replace("children=pins)]", "children=pins), skin]"), "utf-8")
    page.locator(".check-row.entry", has_text="Not a closed solid: overlaps with it can be missed, as built or in motion.").wait_for(timeout=240_000)
    page.locator(".checks-head b", has_text="Passed, 1 part not checked").wait_for(timeout=240_000)
    assert page.locator(".checks-head.passed").count() == 0, "a surface that is not checked passes"

    # What the script requires comes first, and a click shows it in the pose that it was measured in.
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    last = machine.read_text("utf-8")
    machine.write_text(sound.replace("children=pins)]", "children=pins), plate]").replace("show(", "from require import require\n"
                       "require(plate, 'Clear', gap=12, to='pin', pose={'Swing': 90})\nrequire(plate, 'Width', size=(30, None, None))\n"
                       "require(pins[0], 'Pin mass', mass=0.0005)\nshow("), "utf-8")
    broken = page.locator(".check-row.entry.bad", has_text="10 mm between plate and pin")
    broken.wait_for(timeout=240_000)
    for i, texts in enumerate((("Requirements", "1 of 3 broken"), ("Clear", "Broken"), ("Pin mass", "1 part has no mass"), ("Width", "Kept"))):
        row = page.locator(f"#check-{i}").inner_text()
        assert all(text in row for text in texts), row
    wait_until(page, "app.viewer.model.parts.length === 3 && app.viewer.model.id === app.state.build.shown")
    broken.click()
    view = settle()["view"]
    assert view["pose"] == {"Swing": 90} and "machine/plate" in view["highlight"] and len(view["highlight"]) == 2, view
    page.keyboard.press("Escape")
    assert settle()["view"]["pose"] == {}, "the model stays in the pose of a requirement"
    machine.write_text(last, "utf-8")
    broken.wait_for(state="detached", timeout=240_000)
    wait_until(page, "app.viewer.model.id === app.state.build.shown")
    page.locator("#dockClose").click()

    # A build that is played back lists its own parts, without those that it took out.
    taken = 0
    for slot in page.locator("#track .slot").all()[:-1]:
        slot.click()
        page.wait_for_timeout(2000)
        own, gone = page.evaluate("[app.viewer.model.of?.parts.length, app.pastBuild?.change?.removed.length]")
        if own:
            taken += gone or 0
            assert page.locator("#partsCount").inner_text() == f"({own})", "the tree lists parts that the build no longer has"
    assert taken, "no build that took a part out was played"
    page.locator("#bLive").click()

    # Parts of one name are told apart by their numbers: in a limit, in an overlap that two pairs have, and alone.
    run_tool(page, "Checks panel")
    machine.write_text(MACHINE.replace("(0, 20)", "(0, 20, 60)").replace("plate = Pos", '''bases = [Pos(x, -8, 0) * Box(4, 10, 4) for x in (0, 20)]
for number, pin in enumerate(pins, 101):
    pin.label = f"TST-{number} Bar"
for base in bases:
    base.label = "Base"
pins[0].max_mass = 1
pins += bases
plate = Pos'''), "utf-8")
    twice = page.locator(".check-row.entry", has_text="Take the same space")
    twice.wait_for(timeout=240_000)
    page.locator(".check-row.entry", has_text="Touches nothing else.").first.wait_for(timeout=240_000)
    told = page.locator(".check-row.entry .what").all_inner_texts()
    assert {"Bar TST-101", "Bar TST-103", "plate"} <= set(told), told
    both = twice.locator(".what").inner_text()
    bar, base = r"Bar TST-10[12]", "Base <[12]>"  # which comes first is up to the shapes
    assert re.fullmatch(f"({bar} and {base}|{base} and {bar}), and 1 more", both), both
    twice.click()
    assert re.search(f"{bar}, {bar}", page.locator(".checks-detail").inner_text()), "the second part of an overlap is not named"
    page.keyboard.press("Escape")
    page.locator("#dockClose").click()
    settle()  # the finding puts the selection back first
    # Nor do they share one DXF file, whatever they have in common.
    api("view", {"selection": ["machine/Gearbox/TST-101 Bar", "machine/Gearbox/TST-102 Bar"]})
    settle()
    run_tool(page, "Export")
    page.get_by_label("Format").select_option("dxf")
    assert page.get_by_label("What to export").input_value() == "some", "the selection is not what is exported"
    assert one_each.is_checked() and one_each.is_disabled(), "one DXF file for two numbers"
    page.keyboard.press("Escape")


    # A group with only its heading, as when every screw holds: the keys step over it, and the page goes on.
    machine.write_text(BOLTED, "utf-8")
    run_tool(page, "Checks panel")
    # by its part: the rows of the model before are still there until this one is checked, and hidden ones stay in the list
    loose = page.locator(".check-row.entry:visible", has_text="block").filter(has_text="Touches nothing else.")
    loose.wait_for(timeout=240_000)
    for key in ("Home", "ArrowUp"):
        page.get_by_role("listbox", name="Findings").press(key)
        assert "Touches nothing else." in page.locator(".check-row.active").inner_text(timeout=10_000), key
    # A heading and the number beside it stand on one line, though their sizes differ.
    uneven = [f for f in page.evaluate((HERE / "test_spacing.js").read_text("utf-8")) if f.startswith("baselines differ #check-")]
    assert not uneven, uneven
    page.locator("#dockClose").click()


def turned(point, degrees):
    """A point after a turn about the X axis."""
    (x, y, z), a = point, math.radians(degrees)
    return [x, y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)]


# What a second look at the window found, each on a page of its own: a plate on a hinge, two boxes that overlap, and one
# above the hinge that the plate swings into.
WINDOW = """from build123d import *
from motion import hinge
plate = Pos(0, 30, 0) * Box(30, 40, HIGH)
plate.label = "plate"
hinge(plate, Axis.X, "Swing", limits=(0, LIMIT))
a, b = Pos(-60, 0, 0) * Box(20, 20, 20), Pos(-45, 0, 0) * Box(20, 20, 20)
a.label, b.label = "a", "b"
stop = Pos(0, 25, 30) * Box(10, 10, 10)
stop.label = "stop"
for part in plate, a, b, stop:
    part.material = "alu_g6061_t6"
show(Compound(label="win", children=[plate, a, b, stop]))
"""


def window_text(high=5, limit=90):
    return WINDOW.replace("HIGH", str(high)).replace("LIMIT", str(limit))


def settled(page, api):
    page.wait_for_timeout(700)
    while True:  # a page on a slow machine hears of a change later
        state = api("state")
        page.evaluate(SEEN, state["rev"])
        if api("state")["rev"] == state["rev"]:
            return state


def checked(page, api):
    for _ in range(480):
        state = api("state")
        if (state["checks"] or {}).get("build") == state["build"]["shown"] and not state["checks"]["running"]:
            return state
        page.wait_for_timeout(500)
    raise AssertionError("the checks do not end")


def opened(page, api, load, folder, name, text):
    """A model in a page that was just loaded, with a plain view and no panel."""
    file = folder / name
    file.write_text(text, "utf-8")
    assert api("open", {"path": str(file), "wait": 240})["build"]["status"] == "ok"
    checked(page, api)
    api("view", {"pose": {}, "selection": [], "highlight": {}, "ghost": [], "hidden": [], "section": None, "stress": None, "by": "claude"})
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "app.viewer.model && app.viewer.model.id === app.state.build.shown")
    if page.locator("#dock").is_visible():
        page.locator("#dockClose").click()
    return file


def finding(page, text):
    run_tool(page, "Checks panel")
    page.locator(".check-row.entry:visible", has_text=text).first.click(timeout=240_000)


# A film made with an encoder that fails after its first picture, as one does while the next build loads, or that takes
# pictures and never finishes one. What the film then says.
ENCODER = """async ([how, alone]) => {
  const [{ makeFilm }, { loadHistory }] = await Promise.all(['/static/film.js', '/static/playback.js'].map(m => import(m)));
  const real = window.VideoEncoder, stop = new AbortController();
  window.VideoEncoder = class extends EventTarget {
    static isConfigSupported = async () => ({ supported: true });
    constructor({ error }) { super(); this.fail = error; this.state = 'configured'; this.encodeQueueSize = 0; }
    configure() {}
    encode() {
      if (how === 'flushes') return;  // takes every picture, and its last flush never ends
      if (how === 'stalls') return void (this.encodeQueueSize = 100);
      if (this.state === 'closed') throw new DOMException("Cannot call 'encode' on a closed codec.", 'InvalidStateError');
      this.state = 'closed';
      this.fail(new Error('the reason'));
      throw new DOMException("Cannot call 'encode' on a closed codec.", 'InvalidStateError');
    }
    flush() { return new Promise(() => {}); }
    close() { this.state = 'closed'; }
  };
  if (!alone) setTimeout(() => stop.abort(), 5000);
  try {
    const film = makeFilm(await loadHistory(), { size: [320, 240], fps: 5, seconds: 2 }, { signal: stop.signal, stall: alone ? 3 : 60 }).then(() => 'a film', e => e.message);
    return await Promise.race([film, new Promise(done => setTimeout(done, 60000, 'still waiting'))]);
  } finally { window.VideoEncoder = real; }
}"""

def reset_under_a_finding(page, api, load, folder, errors):
    """Claude resets the view while a strength finding is lit: the page must not put its own old view over that."""
    text = LOADED.replace("SIZE", "10").replace("show(", 'hinge(block, Axis((230, 200, 50), (0, 0, 1)), "Swing", limits=(0, 90))\nshow(')
    opened(page, api, load, folder, "reset.py", text)
    drawn = "!!app.view.stress && !!document.querySelector('.stress-legend')?.getClientRects().length"
    own = {"pose": {"Swing": 40}, "selection": ["loaded/block"]}

    def view():
        seen = settled(page, api)["view"]
        return {"pose": seen["pose"], "selection": seen["selection"]}

    # The page's own picture fails: what the finding changed is put back.
    assert not errors, errors
    api("view", {**own, "by": "claude"})
    settled(page, api)
    page.route("**/api/field?*", lambda route: route.abort())
    finding(page, "arm")
    page.wait_for_timeout(1500)
    assert view() == own, f"a stress picture that fails leaves the view of its finding: {view()}"
    page.unroute("**/api/field?*")
    errors.clear()  # of the fetch that was cut on purpose
    page.locator(".check-row.entry:visible", has_text="arm").first.click()
    wait_until(page, drawn)
    api("view", {"pose": {}, "selection": [], "stress": None, "by": "claude"})
    page.wait_for_timeout(1500)
    assert view() == {"pose": {}, "selection": []}, f"the page puts its old view over Claude's reset: {view()}"



def escape_after_a_build(page, api, load, folder, errors):
    """Escape after a build puts back neither a face of a changed part nor a joint position past its new limit."""
    file = opened(page, api, load, folder, "escape.py", window_text())
    api("view", {"pose": {"Swing": 80}, "selection": ["win/plate#face1"], "by": "claude"})
    settled(page, api)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    file.write_text(window_text(high=7, limit=60), "utf-8")
    wait_until(page, "app.viewer.model.joints.get('Swing').limits[1] === 60 && app.viewer.model.id === app.state.build.shown", 240)
    checked(page, api)
    settled(page, api)
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    view = settled(page, api)["view"]
    assert (view["highlight"], view["ghost"], view["selection"]) == ({}, [], []), f"after Escape: {view}"



def colors_after_a_reload(page, api, load, folder, errors):
    """A page that loads again while a finding is lit keeps its colors, and Show all takes them away."""
    opened(page, api, load, folder, "reload.py", window_text())
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "!!app.viewer.model")
    page.evaluate("app.contextMenu(null, 100, 100)")
    page.get_by_role("menuitem", name="Show all").click()
    view = settled(page, api)["view"]
    assert (view["highlight"], view["ghost"]) == ({}, []), f"Show all leaves colors: {view}"



def live_after_an_older_build(page, api, load, folder, errors):
    """Live after a look at a build that had only one sub-assembly hides nothing that nobody hid."""
    file = opened(page, api, load, folder, "tabs.py", MACHINE)
    grown = MACHINE.replace("show(", 'motor = Pos(60, 0, 0) * Box(5, 5, 5)\nmotor.label = "motor"\nshow(').replace("children=pins), plate]", "children=pins), plate, motor]")
    # The build that is looked at takes no part out: one that did would still hold them, and its tab would not be current.
    shown = api("state")["build"]["shown"]
    file.write_text(MACHINE.replace("Box(30, 30, 5)", "Box(30, 30, 6)"), "utf-8")
    wait_until(page, f"app.viewer.model.id !== {json.dumps(shown)}", 240)
    file.write_text(grown, "utf-8")
    wait_until(page, "app.viewer.model.parts.length === 4", 240)
    api("view", {"hidden": ["machine/plate"], "by": "claude"})
    settled(page, api)
    page.locator("#track .slot").all()[-2].click()
    wait_until(page, "!!app.past && app.viewer.model.parts.length === 3")
    page.wait_for_timeout(700)
    page.locator("#bLive").click()
    view = settled(page, api)["view"]
    assert view["hidden"] == ["machine/plate"], f"Live hid more parts: {view['hidden']}"



def a_tab_picked_on_an_older_build(page, api, load, folder, errors):
    """A tab that is picked while an older build is on screen does not hide the parts of the one picked before."""
    two = MACHINE.replace("show(", 'motor = Pos(60, 0, 0) * Box(5, 5, 5)\nmotor.label = "motor"\nshow(').replace(
        "children=pins), plate]", 'children=pins), Compound(label="Drive", children=[plate, motor])]')
    file = opened(page, api, load, folder, "two.py", two)
    # two changes: the build that is looked at takes no part out, one that did would still hold them
    for high in (9, 7):
        shown = api("state")["build"]["shown"]
        file.write_text(two.replace("Box(30, 30, 5)", f"Box(30, 30, {high})"), "utf-8")
        wait_until(page, f"app.viewer.model.id !== {json.dumps(shown)}", 240)
    page.get_by_role("tab", name="Gearbox").click()
    hidden = settled(page, api)["view"]["hidden"]
    page.locator("#track .slot").all()[-2].click()
    wait_until(page, "!!app.past")
    page.wait_for_timeout(700)
    page.get_by_role("tab", name="Drive").click()
    page.wait_for_timeout(700)
    page.locator("#bLive").click()
    view = settled(page, api)["view"]
    assert sorted(view["hidden"]) == sorted(hidden), f"Live hid more parts: {view['hidden']}, not {hidden}"


def escape_while_a_build_loads(page, api, load, folder, errors):
    """Escape while the meshes of a new build load puts back no joint position that the build no longer allows."""
    file = opened(page, api, load, folder, "slow.py", window_text())
    api("view", {"pose": {"Swing": 80}, "by": "claude"})
    settled(page, api)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    held = []
    page.route("**/api/model.json*", held.append)
    file.write_text(window_text(high=7, limit=60), "utf-8")
    wait_until(page, "app.state.build.shown !== app.viewer.model.id", 240)
    checked(page, api)
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    page.wait_for_timeout(700)
    here = page.evaluate("app.view.pose")
    page.unroute("**/api/model.json*")
    for route in held:
        with contextlib.suppress(Exception):  # unroute may have let it go already
            route.continue_()
    assert here == {}, f"the page after Escape: {here}, the server {settled(page, api)['view']['pose']}"


def worst_position_under_a_simulation(page, api, load, folder, errors):
    """An In motion finding that is clicked while a simulation is on screen shows its worst position."""
    opened(page, api, load, folder, "sim.py", window_text())
    ran = api("simulate", {"code": "motor('Swing', torque=50, speed=300)\ngoal('Swing', 5)", "seconds": 1, "wait": 600})["simulation"]
    assert ran["summary"], ran["error"]
    run_tool(page, "Motion panel")
    simulation = page.get_by_role("group", name="Simulation")
    simulation.get_by_role("button", name="Play the simulation").wait_for(timeout=30_000)
    simulation.get_by_role("slider").focus()
    page.keyboard.press("Home")
    page.keyboard.press("End")
    wait_until(page, "!!app.viewer.placed")
    finding(page, "Collide as Swing")
    assert settled(page, api)["view"]["pose"].get("Swing"), "no finding is lit"
    assert not page.evaluate("!!app.viewer.placed"), "the parts stay where the simulation put them"



def section_of_another_model(page, api, load, folder, errors):
    """Escape after another model was opened does not cut the new model where the old one was cut."""
    opened(page, api, load, folder, "cut.py", window_text())
    api("view", {"section": {"axis": "x", "offset": 5, "flip": False}, "by": "claude"})
    settled(page, api)
    run_tool(page, "Section view")
    page.locator("#dialog").wait_for()
    other = folder / "uncut.py"
    other.write_text(MACHINE, "utf-8")
    assert api("open", {"path": str(other), "wait": 240})["build"]["status"] == "ok"
    wait_until(page, "app.viewer.model.id === app.state.build.shown && app.viewer.model.parts.length === 3", 240)
    settled(page, api)
    page.keyboard.press("Escape")
    view = settled(page, api)["view"]
    assert view["section"] is None, f"the new model is cut as the old one was: {view['section']}"



def a_joint_played_under_a_finding(page, api, load, folder, errors):
    """In a narrow window, a joint that is played while a finding is lit keeps the position it had before the finding."""
    page.set_viewport_size({"width": 600, "height": 1290})
    opened(page, api, load, folder, "played.py", window_text())
    api("view", {"pose": {"Swing": 30}, "by": "claude"})
    settled(page, api)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["pose"] == {}, "the finding is not of the model as built"
    run_tool(page, "Motion panel")
    page.get_by_role("button", name="Play Swing").click()
    page.wait_for_timeout(6000)  # it plays for 4 s
    page.locator("#dockClose").click()
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    view = settled(page, api)["view"]
    assert view["pose"] == {"Swing": 30}, f"the joint is not where it was before the finding: {view['pose']}"



CAPTIONS = """async () => {
  const [{ makeTimeline }, { loadHistory }] = await Promise.all(['/static/timeline.js', '/static/playback.js'].map(m => import(m)));
  return makeTimeline(await loadHistory()).said.map(s => s.text);
}"""


def said_for_a_build(page, api, load, folder, errors):
    """A file that Claude wrote is not what the next build was for."""
    file = opened(page, api, load, folder, "said.py", window_text())
    api("export", {"path": str(folder / "said.step"), "by": "claude"})
    shown = api("state")["build"]["shown"]
    file.write_text(window_text(high=7), "utf-8")
    wait_until(page, f"app.viewer.model.id !== {json.dumps(shown)}", 240)
    checked(page, api)
    settled(page, api)
    page.locator("#track .slot").all()[-1].hover()
    told = page.locator("#tip").inner_text()
    assert "Build" in told and "said.step" not in told, f"the build is said to be for: {told}"
    said = page.evaluate(CAPTIONS)
    assert not any("said.step" in text for text in said), f"a film says: {said}"



def a_film_with_motion_lasts_as_long_as_asked(page, api, load, folder, errors):
    """`seconds` is the whole film, the machine running at its end included."""
    opened(page, api, load, folder, "swung.py", MACHINE)
    got = page.evaluate("""async () => {
        const [{ layOut }, { loadHistory }] = await Promise.all(['/static/film.js', '/static/playback.js'].map(m => import(m)));
        const film = await layOut(await loadHistory(), { seconds: 30, motion: true });
        return [film.seconds, film.run.seconds];
    }""")
    assert got[1] > 0 and abs(got[0] - 30) < 1e-6, f"a film of 30 s with motion: {got}"


def film_of_an_encoder_that_fails_or_stalls(page, api, load, folder, errors):
    """A film whose encoder fails while a build loads gives its reason, and one whose encoder stalls can be canceled."""
    opened(page, api, load, folder, "filmed.py", window_text())
    for how, want in (("stalls", "Canceled"), ("flushes", "Canceled"), ("fails", "the reason")):
        got = page.evaluate(ENCODER, [how, False])
        assert got == want, f"an encoder that {how} gives: {got}"
    for how in "stalls", "flushes":  # as in a film of Claude's, which nobody cancels
        got = page.evaluate(ENCODER, [how, True])
        assert "stopped taking pictures" in got, f"an encoder that {how} with nobody to cancel gives: {got}"



def the_camera_when_a_finding_goes_out(page, api, load, folder, errors):
    """A finding that goes out when the checks end leaves a camera that was moved since where it is."""
    text = window_text()
    file = opened(page, api, load, folder, "moved.py", text)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    page.evaluate("app.fit(['win/stop'])")
    page.wait_for_timeout(700)
    camera = settled(page, api)["view"]["camera"]
    file.write_text(text.replace("Pos(-45, 0, 0)", "Pos(-30, 0, 0)"), "utf-8")
    wait_until(page, "!Object.keys(app.view.highlight).length", 240)
    page.wait_for_timeout(700)
    after = settled(page, api)["view"]["camera"]
    assert math.dist(after["position"], camera["position"]) < 1, f"the camera flew back: {after['position']} from {camera['position']}"



def a_tab_shown_all_while_an_older_build_is_looked_at(page, api, load, folder, errors):
    """Live does not hide again what Claude showed while an older build was on screen."""
    file = opened(page, api, load, folder, "shown.py", MACHINE)
    shown = api("state")["build"]["shown"]
    file.write_text(MACHINE.replace("Box(30, 30, 5)", "Box(30, 30, 7)"), "utf-8")
    wait_until(page, f"app.viewer.model.id !== {json.dumps(shown)}", 240)
    page.get_by_role("tab", name="Gearbox").click()
    assert settled(page, api)["view"]["hidden"] == ["machine/plate"]
    page.locator("#track .slot").all()[-2].click()
    wait_until(page, "!!app.past")
    api("view", {"hidden": [], "by": "claude"})
    settled(page, api)
    page.locator("#bLive").click()
    view = settled(page, api)["view"]
    assert view["hidden"] == [], f"Live hid what Claude showed: {view['hidden']}"


def escape_after_a_build_that_takes_a_part_and_lowers_a_limit(page, api, load, folder, errors):
    """Escape puts back neither a joint position past its new limit nor a face of a part that is gone."""
    file = opened(page, api, load, folder, "gone.py", window_text())
    api("view", {"pose": {"Swing": 80}, "selection": ["win/stop#face1"], "by": "claude"})
    settled(page, api)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    file.write_text(window_text(limit=60).replace("[plate, a, b, stop]", "[plate, a, b]"), "utf-8")
    wait_until(page, "app.viewer.model.joints.get('Swing').limits[1] === 60 && app.viewer.model.id === app.state.build.shown", 240)
    checked(page, api)
    settled(page, api)
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    view, here = settled(page, api)["view"], page.evaluate("({ pose: app.view.pose, selection: app.view.selection })")
    assert (view["pose"], view["selection"]) == ({}, []), f"after Escape: {view}"
    assert here == {"pose": {}, "selection": []}, f"the page after Escape: {here}"


def a_reset_under_a_finding_without_colors(page, api, load, folder, errors):
    """Claude's reset also stands under a finding that has no stress picture."""
    opened(page, api, load, folder, "cleared.py", window_text())
    api("view", {"pose": {"Swing": 40}, "selection": ["win/stop"], "by": "claude"})
    settled(page, api)
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    # with another change in the same call
    api("view", {"pose": {}, "selection": [], "highlight": {}, "ghost": [], "hidden": ["win/stop"], "stress": None, "by": "claude"})
    settled(page, api)
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    view = settled(page, api)["view"]
    assert (view["pose"], view["selection"]) == ({}, []), f"the old view is over Claude's reset: {view}"


def the_camera_after_the_window_changed_its_size(page, api, load, folder, errors):
    """A finding that goes out takes the camera back also after the window changed its size."""
    text = window_text()
    file = opened(page, api, load, folder, "sized.py", text)
    before = settled(page, api)["view"]["camera"] or page.evaluate("app.viewer.cam")
    finding(page, "Take the same space")
    assert settled(page, api)["view"]["highlight"], "no finding is lit"
    page.set_viewport_size({"width": 700, "height": 1290})
    page.wait_for_timeout(700)
    file.write_text(text.replace("Pos(-45, 0, 0)", "Pos(-30, 0, 0)"), "utf-8")
    wait_until(page, "!Object.keys(app.view.highlight).length", 240)
    page.wait_for_timeout(700)
    after = settled(page, api)["view"]["camera"]
    assert math.dist(after["target"], before["target"]) < 1, f"the camera stayed at the finding: {after['target']} from {before['target']}"


def faults(page, api, load, folder, errors, each):
    for fault in each:
        page.set_viewport_size({"width": 850, "height": 1290})
        fault(page, api, load, folder, errors)
    page.set_viewport_size({"width": 850, "height": 1290})
    if page.locator("#dock").is_visible():  # which the window would open again
        page.locator("#dockClose").click()


def stressed(page, api, load, folder):
    """A strength finding keeps its picture through a build, with the arrow of a section in the middle of the part."""
    loaded = folder / "loaded.py"
    loaded.write_text(LOADED.replace("SIZE", "10"), "utf-8")
    assert api("open", {"path": str(loaded), "wait": 240})["build"]["status"] == "ok"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    drawn = "document.querySelector('.stress-legend')?.getClientRects().length"

    def checked():
        for _ in range(480):
            state = api("state")
            if (state["checks"] or {}).get("build") == state["build"]["shown"] and not state["checks"]["running"]:
                return state
            page.wait_for_timeout(500)
        raise AssertionError("the checks do not end")

    checked()
    run_tool(page, "Checks panel")
    page.locator(".check-row.entry", has_text="arm").first.click()
    wait_until(page, drawn)
    run_tool(page, "Section view")
    page.locator("#dialog").get_by_role("button", name="Y", exact=True).click()
    page.wait_for_timeout(700)
    place = [round(v) for v in page.evaluate("app.viewer.gizmo.object.position.toArray()")]
    assert (place[0], place[2]) == (200, 50), f"the arrow is not in the middle of the model: {place}"
    page.keyboard.press("Escape")
    page.wait_for_timeout(700)

    shown = api("state")["build"]["shown"]
    loaded.write_text(LOADED.replace("SIZE", "12"), "utf-8")
    wait_until(page, f"app.state.build.shown !== {json.dumps(shown)}", 240)
    checked()
    wait_until(page, f"app.view.stress === 'loaded/arm' && {drawn}", 30)
    assert page.locator(".check-row.entry.sel", has_text="arm").count() == 1, "the finding goes out at a build"
    page.locator("#gl").focus()
    page.keyboard.press("Escape")
    page.wait_for_timeout(700)
    assert api("state")["view"]["stress"] is None and not page.evaluate(drawn), "Escape leaves the stress picture"

    # A joint that only the newest build has still counts while an older one is looked at.
    turning = 'hinge(block, Axis((200, 165, 50), (0, 0, 1)), "Swing", limits=(0, 180))\nshow('
    loaded.write_text(LOADED.replace("SIZE", "12").replace("show(", turning), "utf-8")
    page.locator(".check-row.entry", has_text="Collide as Swing").wait_for(timeout=240_000)
    page.locator("#track .slot").first.click()
    wait_until(page, "app.past && !app.viewer.model.joints.has('Swing')")
    page.wait_for_timeout(700)
    assert page.locator(".check-row.entry", has_text="Collide as Swing").count() == 1, "a collision of the newest build is left out"
    page.locator("#bLive").click()
    page.locator("#dockClose").click()


def by_hand(page, api, load, folder, errors):
    """A part that a joint moves follows the mouse, and so does the section."""
    hand = folder / "hand.py"
    hand.write_text(HAND, "utf-8")
    assert api("open", {"path": str(hand), "wait": 240})["build"]["status"] == "ok"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    plate, grip, cursor = "hand/plate", (0, 40, 2.5), "getComputedStyle(document.querySelector('#gl')).cursor"
    arrow = "app.viewer.gizmo.getHelper().visible"

    def view(**changes):
        """The view once a change by Claude, if any, and what the page sends have arrived."""
        if changes:
            api("view", {**changes, "by": "claude"})
        page.wait_for_timeout(700)
        return api("state")["view"]

    def where(ref, point):
        return page.evaluate(WHERE, [ref, list(point)])

    def press(start, *stops):
        page.mouse.move(*start)
        page.mouse.down()
        for stop in stops:
            page.mouse.move(*stop, steps=8)

    def drag(start, *stops):
        press(start, *stops)
        page.mouse.up()
        return view()

    def until(text):
        for _ in range(240):
            if page.evaluate(text):
                return
            page.wait_for_timeout(500)
        raise AssertionError(f"never: {text}")

    found = page.evaluate(NEAREST)
    assert max(found["behind"]) < 1, f"a part does not follow the mouse: {found}"
    assert all(abs(at - 90) < 1 for at in found["pinions"]), f"a pinion does not follow the mouse: {found}"
    assert found["turn"][0] < 20 and found["turn"][1] == 180 and found["edge"][0] < 20, f"a part jumps to the other side: {found}"
    assert found["slides"] == [5, 5], f"a slide seen along its line moves: {found}"
    for explode in 0, 0.5:
        view(explode=explode, pose={})
        shift = page.evaluate("app.viewer.model.byRef.get('hand/plate').offset.toArray()")
        goal = where(None, [a + b for a, b in zip(turned(grip, 40), shift)])
        pose = drag(where(plate, grip), goal)["pose"]
        assert math.dist(where(plate, grip), goal) < 2, f"the plate is not under the mouse, exploded by {explode}: {pose}"
        assert abs(pose["Swing"] - 40) < 1, pose

    view(explode=0, selection=["hand/block"])
    press(where(plate, grip), where(None, turned(grip, 60)), where(None, turned(grip, 110)))
    page.evaluate("window.kept = app.view.pose")
    page.mouse.move(*where(None, turned(grip, 150)), steps=8)
    assert page.evaluate("window.kept === app.view.pose"), "a drag past the limit sets the limit at every step"
    page.mouse.up()
    far = view()
    assert far["pose"] == {"Swing": 90}, f"a drag does not end at the limit: {far['pose']}"
    page.mouse.move(*where(plate, grip))
    view()
    assert page.evaluate(cursor) == "grab", "no open hand over a part that moves"
    press(where(plate, grip), where(None, turned(grip, 30)))
    assert abs(page.evaluate("app.view.pose.Swing") - 30) < 1, "the joint does not come back from its limit"
    assert page.evaluate(cursor) == "grabbing", "no closed hand during a drag"
    page.keyboard.press("Escape")
    page.mouse.move(*where(None, turned(grip, 60)))
    page.mouse.up()
    after = view()
    assert after["pose"] == {"Swing": 90}, f"Escape does not put the joint back: {after['pose']}"
    assert after["selection"] == ["hand/block"], "Escape during a drag clears the selection"
    page.mouse.click(*where(plate, grip))
    after = view()
    assert after["selection"][0].startswith(plate) and after["pose"] == {"Swing": 90}, f"a click on the plate: {after}"

    camera = page.evaluate("app.viewer.cam")
    after = drag(where("hand/block", (-55, 5, 10)), where(None, (0, 0, 0)))
    assert after["pose"] == {"Swing": 90}, "a part without a joint moves one"
    assert page.evaluate("app.viewer.cam") == camera, "a drag on a part turns the view"
    page.mouse.move(*where("hand/block", (-55, 5, 10)))
    view()
    assert page.evaluate(cursor) not in ("grab", "grabbing"), "a hand over a part that stays"

    view(pose={})
    x, y = where(plate, (0, 10, -2.5))
    page.mouse.move(x, y + 3)
    view()
    assert "#edge" in (page.evaluate("app.viewer.hover") or ""), "no edge lights up just outside the plate"
    assert page.evaluate(cursor) != "grab", "an open hand beside a part, where a drag turns the view"
    spot = where("hand/tip", (3, 60, 5))
    page.mouse.click(*spot)
    covered = view()["selection"]
    drag(spot, where(None, (3, 70, 5)))
    page.mouse.click(*spot)
    found = view()["selection"]
    assert found and found != covered, f"a click where a part was before a drag: {found} after {covered}"
    view(pose={})
    page.evaluate(AWAY)
    after = drag(where(plate, grip), where(None, (0, 0, 0)))
    assert after["pose"] == {} and page.evaluate("!!app.viewer.placed"), "a drag ends a simulation that moved the machine"
    page.evaluate("() => { app.viewer.placed = null; app.refresh(); }")

    pose = drag(where("hand/wheel", (40, 20, 5)), where(None, turned((40, 20, 5), -25)))["pose"]
    assert set(pose) == {"Swing"} and abs(pose["Swing"] - 25) < 1, f"a wheel that follows does not move its leader: {pose}"
    swing = pose["Swing"]
    pose = drag(where("hand/tip", (0, 60, 5)), where(None, turned((0, 70, 5), swing)))["pose"]
    assert pose["Swing"] == swing and abs(pose["Reach"] - 10) < 1, f"a joint that is carried: {pose}"

    # Claude builds again while the plate is in the hand.
    press(where(plate, grip), where(None, turned(grip, 28)))
    hand.write_text(HAND.replace("(0, 90)", "(0, 30)"), "utf-8")
    until("app.viewer.model.joints.get('Swing').limits[1] === 30")
    page.mouse.move(*where(None, turned(grip, 60)), steps=8)
    page.mouse.up()
    pose = view()["pose"]
    assert pose["Swing"] == 30, f"the limit of a build during the drag does not hold: {pose}"
    # Escape also works while the parts of the new build are still on their way.
    waiting = []
    page.route("**/api/model.json?*", lambda route: waiting.append(route))
    press(where(plate, grip), where(None, turned(grip, 10)))
    hand.write_text(HAND, "utf-8")
    until("app.viewer.model.id !== app.state.build.shown")
    page.keyboard.press("Escape")
    page.mouse.up()
    for route in waiting:
        route.continue_()
    page.unroute("**/api/model.json?*")
    until("app.viewer.model.id === app.state.build.shown")
    pose = view()["pose"]
    assert pose["Swing"] == 30, f"Escape does not put the joint back during a build: {pose}"
    assert not errors, errors

    # Escape puts the part back while a finding is lit, and the next one clears the finding.
    view(pose={"Swing": 30})
    run_tool(page, "Checks panel")
    page.locator(".check-row.entry", has_text="wheel").first.click(timeout=240_000)
    assert view()["highlight"], "no finding is lit"
    camera = page.evaluate("app.viewer.cam")
    tread = (40, 20, 5)
    # Also when the part has only been pressed.
    for stops in [], [where(None, turned(tread, -20))]:
        press(where("hand/wheel", tread), *stops)
        assert not stops or abs(page.evaluate("app.view.pose.Swing") - 20) < 1, "the wheel does not move while a finding is lit"
        page.keyboard.press("Escape")
        page.mouse.move(*where(None, turned(tread, -40)))
        page.mouse.up()
        after = view()
        assert after["pose"] == {} and after["highlight"], f"Escape belongs to the finding, not to the hand: {after}"
    assert page.evaluate("app.viewer.cam") == camera, "Escape during a drag moves the camera"
    page.evaluate("app.setPlacing(true)")
    page.keyboard.press("Escape")
    assert view()["highlight"] and not page.evaluate("app.placing"), "Escape does not end the placing of a note first"
    page.keyboard.press("Escape")
    after = view()
    assert (after["highlight"], after["pose"]) == ({}, {"Swing": 30}), f"the next Escape does not clear the finding: {after}"
    page.locator("#dockClose").click()
    view()  # which is wider now

    # Once round and a bit more: the panel goes on from there.
    rim = [where(None, (40 - 13 * math.sin(a * math.pi / 4), 45 + 13 * math.cos(a * math.pi / 4), 2)) for a in range(10)]
    spun = drag(*rim)["pose"]["Spin"]
    assert abs(spun - 405) < 5, f"a rotor without limits does not go round with the mouse: {spun}"

    page.mouse.click(*where("hand/block", (-55, 5, 10)), button="right")
    page.get_by_role("menuitem", name="Move…").wait_for()
    assert page.get_by_role("menuitem", name="Turn or slide…").count() == 0, "a part without a joint can be turned"
    page.keyboard.press("Escape")
    page.evaluate(LEAVING)
    page.get_by_role("menuitem", name="Move…").wait_for()
    assert page.get_by_role("menuitem", name="Turn or slide…").count() == 0, "a part whose joint is gone can be turned"
    page.keyboard.press("Escape")
    page.mouse.click(*where(plate, grip), button="right")
    page.get_by_role("menuitem", name="Turn or slide…").click()
    swing = page.get_by_role("group", name="Swing").get_by_role("slider")
    swing.wait_for()
    assert swing.evaluate("slider => slider === document.activeElement"), "the keyboard is not at the joint of the part"
    spin = page.get_by_role("group", name="Spin")
    spin.get_by_role("slider").focus()
    page.keyboard.press("ArrowRight")
    pose = view()["pose"]
    assert abs(pose["Spin"] - spun - 3.6) < 0.01, f"an arrow key does not start where the rotor stands: {pose}"
    spin.get_by_role("spinbutton").fill("500")
    page.keyboard.press("Enter")
    assert view()["pose"]["Spin"] == 500, "a number past half a turn is cut off"
    assert abs(float(spin.get_by_role("slider").input_value()) - 140) < 0.01, "the slider is not where the rotor stands"
    page.locator("#dockClose").click()

    # The cut goes through what is selected first, and an arrow pulls it.
    block, flat = page.evaluate("['block', 'plate'].map(name => app.viewer.model.byRef.get(`hand/${name}`).info.faces)")
    hole = f"hand/block#face{[face['type'] for face in block].index('cylinder') + 1}"
    depth = [face["center"][1] for face in flat]
    front, back = (f"{plate}#face{depth.index(end(depth)) + 1}" for end in (min, max))
    run_tool(page, "Section view")

    def across(axis):
        page.locator("#dialog").get_by_role("button", name=axis, exact=True).click()
        return view()["section"]["offset"]

    # A cut along an outer face would show nothing: that one goes through the middle of the part.
    for selection, middle in ([hole], -12), ([front], 30), ([back], 30), (["hand/block", plate], 0), ([], 25):
        view(selection=selection, pose={})
        assert abs(across("Y") - middle) < 0.02, f"the cut is not through the middle of {selection or 'the model'}"
    view(selection=[plate], pose={"Swing": 30})
    middle = turned((0, 30, 0), 30)[2]
    assert abs(across("Z") - middle) < 0.02, "the cut is not through the plate where it stands now"
    reach = page.evaluate("app.viewer.cam.height") * 0.06  # from the cut to the middle of the arrow
    x, y, z = page.evaluate("app.viewer.gizmo.object.position.toArray()")
    offset = drag(where(None, (x, y, z + reach)), where(None, (x, y, z + reach + 5)))["section"]["offset"]
    assert abs(offset - middle - 5) < 1, f"the arrow loses the cut of a machine in another pose: {offset}"
    page.mouse.click(*where(None, (x, y, offset + reach)), button="right")
    page.locator("#menu").wait_for(timeout=5000)  # the arrow takes only the left button
    page.keyboard.press("Escape")
    view(selection=[], pose={})
    across("Y")
    offset = drag(where(None, (-10, 25 + reach, 0)), where(None, (-10, 37 + reach, 0)))["section"]["offset"]
    assert abs(offset - 37) < 1, f"the arrow does not pull the cut: {offset}"
    offset = drag(where(None, (-10, offset + reach, 0)), where(None, (-10, offset + reach + 60, 0)))["section"]["offset"]
    assert abs(offset - 65) < 0.01, f"the cut leaves the model: {offset}"
    across("Y")
    # Where the Move dialog has a handle for two axes.
    page.mouse.click(*where(None, (3, 30, 2.5)))
    assert view()["selection"][0].startswith(plate), "a click beside the arrow selects nothing"
    page.keyboard.press("Escape")
    assert view()["section"] is None and not page.evaluate(arrow), "the arrow outlives its dialog"
    run_tool(page, "Section view")
    assert page.evaluate(arrow), "no arrow while the Section dialog is open"
    page.locator("#bMenu").click()
    page.get_by_role("menuitem", name="Clear the history…").click()
    page.get_by_role("button", name="Keep the history").wait_for()
    assert not page.evaluate(arrow), "the arrow stays when another dialog takes the place of its own"
    page.keyboard.press("Escape")
    # A page that loads again shows what was measured, and wakes no worker for it.
    view(section=None, pose={}, selection=[plate, "hand/block"])
    page.locator("#dim", has_text="mm").wait_for()
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    load("light")
    page.locator("#dim", has_text="mm").wait_for()
    assert not [url for url in asked if url.endswith("/api/measure")], "the page measures again when it loads again"


def basics(page, api, load, picture, model):
    """The view, a film, pictures, and a report."""
    state = api("open", {"path": str(model), "wait": 240})
    assert state["build"]["status"] == "ok", state["build"]
    load("light")
    assert page.locator("#tree .part").count() >= 3, "the tree lacks parts"
    readable(page)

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
    readable(page)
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
    player = page.context.browser.new_page()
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


def spaced(page, api, load, model):
    """Every panel, menu, and dialog has its text in the middle and room around it, in four kinds of windows."""
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"

    spacing, faults = (HERE / "test_spacing.js").read_text("utf-8"), []

    def measure(name):
        page.wait_for_timeout(250)
        faults.extend(f"{name}: {fault}" for fault in page.evaluate(spacing))

    for (width, height), theme in itertools.product([(850, 1290), (420, 800)], ["light", "dark"]):
        page.set_viewport_size({"width": width, "height": height})
        load(theme)
        steady(page)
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


# Thin walls close together on a base: much of what is seen is where parts meet.
COMB = """from build123d import *
base = Box(80, 60, 4)
base.label = "base"
walls = [Pos(x, 0, 12) * Box(3, 50, 20) for x in range(-35, 36, 7)]
for wall in walls:
    wall.label = "wall"
show(Compound(label="comb", children=[base, *walls]))
"""
# The mean brightness of the canvas, each time something is put on it.
SHADES = """() => {
  const gl = document.querySelector('#gl').getContext('webgl2'), draw = gl.drawElements.bind(gl);
  window.shades = [];
  gl.drawElements = (...args) => {
    draw(...args);
    if (gl.getParameter(gl.FRAMEBUFFER_BINDING)) return;
    const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight, pixels = new Uint8Array(w * h * 4);
    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    let sum = 0;
    for (let i = 0; i < pixels.length; i += 4) sum += pixels[i] + pixels[i + 1] + pixels[i + 2];
    shades.push(sum / (w * h * 3));
  };
}"""
# A picture from above, drawn on its own: how many pixels, left of the model in the middle row, are a little darker
# than the background. That is the soft shadow on the floor; without one, only the smooth edge of the model is.
SHADOW = """async () => {
  const { look, frame, VIEWS } = await import('/static/camera.js'), { viewer } = app;
  app.setCamera(frame(look(viewer.cam, ...VIEWS.top), viewer.boxOf([]), 4 / 3));
  const image = new Image();
  image.src = viewer.shot(800, 600, () => {});
  await image.decode();
  const ctx = new OffscreenCanvas(800, 600).getContext('2d');
  ctx.drawImage(image, 0, 0);
  const row = ctx.getImageData(0, 300, 800, 1).data, gray = x => (row[x * 4] + row[x * 4 + 1] + row[x * 4 + 2]) / 3;
  let soft = 0;
  for (let x = 1; x < 400 && gray(0) - gray(x) < 40; x++) soft += gray(0) - gray(x) > 3;
  return soft;
}"""
# One wall is made anew for nine frames, each of which takes 150 ms.
SLOW = """async () => {
  const { Matrix4 } = await import('three'), { viewer } = app;
  const part = viewer.model.parts.at(-1), keep = new Set([part.ref]);
  for (let i = 0; i < 9; i++) {
    await new Promise(requestAnimationFrame);
    viewer.stage([{ part, mesh: part.mesh, matrix: new Matrix4().makeTranslation(0, i / 1000, 0), flat: false, box: part.bbox }], keep, true);
    for (const until = performance.now() + 150; performance.now() < until;);
  }
  await new Promise(done => setTimeout(done, 500));
  viewer.stage(null);
}"""
TURN = """async () => {
  const { orbit } = await import('/static/camera.js');
  for (let i = 0; i < 6; i++) {
    app.setCamera(orbit(app.viewer.cam, 0.05, 0));
    await new Promise(done => setTimeout(done, 400));
  }
}"""

# A plate, then a post that comes under it, then the same post as part of a group.
UNDER = """from build123d import *
plate = Box(80, 60, 6)
plate.label = "plate"
post = Pos(0, 0, -43) * Cylinder(15, 80)
post.label = "post"
show(Compound(label="rig", children=[{}]))
"""
# A video with a camera that stands still: how much each frame differs from the one before, and when builds come.
STEPS = """async () => {
  const [{ layOut, makeStudio, disposeStudio, drawFrame }, { createReplay }, { loadHistory }] = await Promise.all(
    ['/static/film.js', '/static/replay.js', '/static/playback.js'].map(m => import(m)));
  const history = await loadHistory();
  const from = history.builds.find(b => b.path.endsWith('under.py') && b.summary.parts).id;
  const options = { from, seconds: 9, camera: 'still', captions: false, specs: false, background: 'light' };
  const timeline = await layOut(history, options), studio = makeStudio('light');
  const replay = createReplay(studio.viewer, timeline, 2, true), size = [480, 270], steps = [], floor = [];
  const ctx = new OffscreenCanvas(...size).getContext('2d', { willReadFrequently: true });
  let before = null;
  for (let i = 0; i < timeline.seconds * 15; i++) {
    await drawFrame(studio, replay, i / 15, options, size, app.viewer.cam, ctx);
    const now = ctx.getImageData(0, 0, ...size).data;
    let sum = 0;
    for (let k = 0; before && k < now.length; k += 4) sum += Math.abs(now[k] - before[k]);
    steps.push(sum / (now.length / 4));
    floor.push(studio.viewer.floor());
    before = now;
  }
  // One second and more after the post has come, nothing moves: the frame as the video reaches it, and drawn alone.
  const late = Math.round(timeline.starts[2] * 15) / 15 - 0.2, frames = [];
  for (const from of [timeline.starts[1] - 0.2, late]) {
    for (let t = from; t < late - 1e-9; t += 1 / 15) await drawFrame(studio, replay, t, options, size, app.viewer.cam, ctx);
    await drawFrame(studio, replay, late, options, size, app.viewer.cam, ctx);
    frames.push(ctx.getImageData(0, 0, ...size).data);
  }
  let short = 0;
  for (let k = 0; k < frames[0].length; k += 4) short += Math.abs(frames[0][k] - frames[1][k]);
  replay.forget();
  disposeStudio(studio);
  return { steps, floor, starts: timeline.starts, short: short / (frames[0].length / 4), after: late - timeline.starts[1] };
}"""


def filmed_shading(page, api, folder):
    """In a video the floor moves softly, and a part that only got another place in the tree stays."""
    under = folder / "under.py"
    for children in "plate", "plate, post", 'plate, Compound(label="drive", children=[post])':
        old = page.evaluate("app.state.build.shown")
        under.write_text(UNDER.replace("{}", children), "utf-8")
        assert api("open", {"path": str(under), "wait": 240})["build"]["status"] == "ok"
        wait_until(page, f"app.viewer.model?.id > {old} && app.viewer.model.id === app.state.build.shown", 120)
    seen = page.evaluate(STEPS)
    steps, floor, starts = seen["steps"], seen["floor"], seen["starts"]
    assert len(starts) >= 3, f"the video lacks builds: {starts}"
    second, third = (round(s * 15) for s in starts[1:3])
    # How far the floor goes as the post comes, and the shares of that way in one frame: the first, and the most.
    way = floor[second - 3] - floor[third - 3]
    moves = [(a - b) / way for a, b in zip(floor[second - 3:third - 3], floor[second - 2:third - 2])]
    first, most = next(m for m in moves if m > 1e-6), max(moves)
    moved = max(steps[third - 3:third + 12])
    print(f"video: the floor goes {way:.0f} mm as the post comes, {first:.0%} in its first frame and at most "
          f"{most:.0%} in one; the frames as the post changes its group differ by {moved:.2f} of 255", flush=True)
    print(f"video: {seen['after']:.1f} s after the post came, {seen['short']:.2f} from where it comes to rest", flush=True)
    assert seen["after"] > 1 and seen["short"] < 0.1, f"the floor stops partway: {seen['short']:.2f}"
    assert moved < 0.1, f"a part that changed its group leaves and comes again: {moved:.2f}"
    assert way > 60 and first < 0.1 and most < 0.2 and min(moves) > -0.02, f"the floor jumps: {[round(m, 2) for m in moves if m]}"


def shading(page, api, load, folder):
    """The darkening where parts meet neither goes off and on, nor is drawn again for nothing."""
    comb = folder / "comb.py"
    comb.write_text(COMB, "utf-8")
    assert api("open", {"path": str(comb), "wait": 240})["build"]["status"] == "ok"
    page.set_viewport_size({"width": 850, "height": 1290})  # `spaced` leaves another one
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app?.viewer.model")

    def settled():
        seen = -1
        while seen != (seen := page.evaluate("shades.length")):
            page.wait_for_timeout(3000)
        return page.evaluate("shades.splice(0)")

    soft = page.evaluate(SHADOW)
    print(f"a picture on its own: {soft} pixels of floor shadow beside the model", flush=True)
    assert soft > 15, "a lone picture has no floor shadow"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app?.viewer.model")
    page.evaluate("import('/static/camera.js').then(m => app.setCamera(m.frame(m.look(app.viewer.cam, ...m.VIEWS.iso), app.viewer.boxOf([]), 0.7)))")
    page.evaluate(SHADES)
    page.evaluate("app.viewer.request()")
    rest = settled()[-1]
    for i in range(10):
        api("activity", {"text": f"still at work, {i}"})
        page.wait_for_timeout(200)
    wait_until(page, "app.state.activity.at(-1).text === 'still at work, 9'")
    drawn = settled()
    print(f"ten messages that change nothing drew {len(drawn)} times", flush=True)
    assert not drawn, "a message that changes nothing in the picture draws it again"
    for name, moving in ("a making with slow frames", SLOW), ("an orbit", TURN):
        page.evaluate(moving)
        seen = settled()
        off = max(abs(shade - rest) for shade in seen)
        print(f"{name}: {len(seen)} frames, at most {off:.2f} of 255 from the resting {rest:.2f}", flush=True)
        # Software rendering gives the same numbers from run to run: 0.07 at most, and 0.19 when the edge lines of a
        # moving frame are stronger than at rest.
        assert off < 0.12, f"the shading goes off and on during {name}: {[round(s, 2) for s in seen]}"
    filmed_shading(page, api, folder)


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

        for name, part in {
            "basics": lambda: basics(page, api, load, picture, model),
            "fixed": lambda: fixed(page, api, load, picture, model.parent, errors),
            "by_hand": lambda: by_hand(page, api, load, model.parent, errors),
            "stressed": lambda: stressed(page, api, load, model.parent),
            "findings": lambda: faults(page, api, load, model.parent, errors, (
                reset_under_a_finding, escape_after_a_build, colors_after_a_reload, worst_position_under_a_simulation,
                a_joint_played_under_a_finding, the_camera_when_a_finding_goes_out)),
            "others": lambda: faults(page, api, load, model.parent, errors, (
                live_after_an_older_build, section_of_another_model, said_for_a_build, a_film_with_motion_lasts_as_long_as_asked,
                film_of_an_encoder_that_fails_or_stalls,
                a_tab_shown_all_while_an_older_build_is_looked_at,
                escape_after_a_build_that_takes_a_part_and_lowers_a_limit,
                a_reset_under_a_finding_without_colors, a_tab_picked_on_an_older_build, escape_while_a_build_loads,
                the_camera_after_the_window_changed_its_size)),
            "spaced": lambda: spaced(page, api, load, model),
            "shading": lambda: shading(page, api, load, model.parent),
        }.items():
            if name in (sys.argv[1:] or [name]):
                began = time.monotonic()
                print(f"{name} …", flush=True)
                part()
                print(f"{name}: {time.monotonic() - began:.0f} s", flush=True)
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
