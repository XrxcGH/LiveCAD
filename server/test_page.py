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
WAYS = """async () => {
  const [{ fitOf }, { app }] = await Promise.all(['fitting', 'store'].map(m => import(`/static/${m}.js`))), { model } = app.viewer;
  const fit = fitOf(model, model.parts.map(p => p.ref));
  await fit.ready;
  const ways = Object.values(fit.paths ?? {});
  return { parts: model.parts.length, found: ways.length, moving: ways.filter(w => w.legs.length).length };
}"""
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
# A plate with a round and a square hole, a block with a blind hole cut into it, and a bought pin.
MADE = """from build123d import *
plate = extrude(Rectangle(60, 40) - Pos(10, 0) * Circle(4) - Pos(-10, 0) * Rectangle(8, 8), 6)
plate.label = "plate"
cut = Pos(0, 60, 0) * Box(40, 30, 10) - Pos(0, 60, 5) * Cylinder(4, 6)
cut.label = "cut"
pin = Pos(50, 0, 0) * Box(5, 5, 20)
pin.label = "pin"
pin.process = "bought"
show(Compound(label="made", children=[plate, cut, pin]))
"""
# What is on the stage through the steps of a part, as [mesh, flat, how far it is grown]: the outline, the growth,
# the blank, its round holes, the part; and how long that takes, and what reduced motion shows at the same time.
STAGES = """async () => {
  const [{ stageAt, lengthOf }, THREE] = await Promise.all(['/static/steps.js', 'three'].map(m => import(m)));
  const one = new THREE.Matrix4(), box = new THREE.Box3(new THREE.Vector3(), new THREE.Vector3(1, 1, 1));
  const states = [{ mesh: 'blank', matrix: new THREE.Matrix4().makeScale(1, 1, 0), flat: true },
    { mesh: 'blank', matrix: one }, { mesh: 'holes', matrix: one }, { mesh: 'done', matrix: one }];
  const tracks = [{ part: { world: one }, box, states }];
  const at = (s, still) => { const [i] = stageAt(tracks, s, still); return [i.mesh, !!i.flat, i.matrix.elements[10]]; };
  return { states: [0.3, 0.95, 1.3, 2, 9].map(s => at(s)), length: lengthOf(tracks), still: at(1.3, true) };
}"""
# What is new between two builds when copies of a part change their names: each part is written as name@place.
CHANGES = """import('/static/timeline.js').then(({ changes }) => {
  const build = text => ({ parts: text.split(' ').map(p => p.split('@')).map(([ref, x]) => ({ ref, mesh: { hash: 'm' }, base: { elements: [+x] } })) });
  return [['a@1', 'a@2 a~2@1'], ['a@1', 'a@2'], ['a@1 a~2@2', 'a@2'], ['a@1', 'b@1'], ['a@1 a~2@2', 'a@3 a~2@4 a~3@1 a~4@2']]
    .map(([from, to]) => { const c = changes(build(from), build(to));
      return [c.added.join(), c.changed.join(), c.removed.map(p => p.ref).join()].join(' | '); });
})"""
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
    # The build before the newest. The history holds every model that this server opened, so its first build may be
    # of another part, with a joint of this name.
    page.locator("#time").evaluate("t => { t.value = t.max - 1; t.dispatchEvent(new Event('input')); }")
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


def made(page, api, load, folder, errors):
    """A part shows how it was made, in the window and in a film."""
    def until(js, seconds=240):
        """What the page answers once it is not false. wait_for_function would need eval, which the page refuses."""
        for _ in range(seconds * 20):
            if answer := page.evaluate(js):
                return answer
            page.wait_for_timeout(50)
        raise AssertionError(f"never: {js}")

    model = folder / "made.py"
    model.write_text(MADE, "utf-8")

    def unmade():
        """Without what the build found by itself, so that choosing the menu entry has to find it."""
        for _ in range(600):
            if not (api("state")["tracing"] or {}).get("running"):
                break
            page.wait_for_timeout(100)
        for file in (folder / "data" / "mesh").glob("*.steps"):
            file.unlink()

    def build(path):
        assert api("open", {"path": str(path), "wait": 240})["build"]["status"] == "ok"
        unmade()

    build(model)
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    until("!!window.app")
    posts = []
    page.on("request", lambda r: r.method == "POST" and r.url.endswith("/api/steps") and posts.append(r.url))
    entry = page.get_by_role("menuitem", name="Show how it was made")

    staged = "app.viewer.staged()?.items.length"
    camera = lambda: page.evaluate("app.viewer.cam")
    selection = lambda: api("state")["view"]["selection"]

    def menu(name):
        page.locator("#tree .node.part", has_text=name).click(button="right")
        entry.wait_for()

    def play(name="plate"):
        menu(name)
        entry.click()
        until(staged)

    def says(text, timeout=240_000):
        page.locator("#now", has_text=text).wait_for(timeout=timeout)

    def over():
        until("!app.viewer.staged()", 60)
        page.wait_for_timeout(700)  # the camera glides back

    shown = page.evaluate(STAGES)
    flat, early, late, holes, done = shown["states"]
    assert flat == ["blank", True, 0] and early[:2] == ["blank", False] and 0 < early[2] < 1, shown
    assert (late, holes, done) == (["blank", False, 1], ["holes", False, 1], ["done", False, 1]), shown
    assert abs(shown["length"] - 2.6) < 1e-9 and shown["still"] == ["blank", False, 1], shown

    menu("pin")
    assert entry.is_disabled(), "a bought part shows how it was made"
    page.keyboard.press("Escape")
    page.evaluate("app.enterPast()")
    menu("plate")
    assert entry.is_disabled(), "an old build shows how it was made"
    page.keyboard.press("Escape")
    page.evaluate("app.past = null, app.showLive()")

    page.wait_for_timeout(700)
    before, server = camera(), api("state")["view"]["camera"]
    menu("plate")
    entry.click()
    first = until("""app.viewer.staged()?.items.length && {
      flat: app.viewer.staged().items.map(i => i.flat), visible: app.viewer.model.parts.filter(p => p.visible).length }""")
    assert first == {"flat": [True], "visible": 0}, first
    says("Showing how plate was made. Escape stops.")
    over()
    says("Back to the model.")
    assert page.evaluate("app.viewer.model.parts.every(p => p.visible)"), "not every part came back"
    assert camera() == before and api("state")["view"]["camera"] == server, "the camera is not where it was"

    del posts[:]
    play()
    assert not posts, "a second look starts a job"
    kept = selection()
    page.locator("#gl").click(position={"x": 60, "y": 400})
    page.wait_for_timeout(500)
    assert not page.evaluate(staged) and selection() == kept, "a click does not only end it"
    play()
    kept = selection()
    page.keyboard.press("Escape")
    assert page.evaluate("!app.viewer.staged()"), "Escape does not end it"
    page.wait_for_timeout(500)
    assert selection() == kept and kept, "Escape clears the selection"
    before = camera()
    play()
    page.keyboard.press("Escape")
    assert camera() == before, "Escape during the glide leaves the camera elsewhere"

    def picture():
        file = folder / "made.png"
        api("shot", {"width": 400, "height": 300, "path": str(file), "overwrite": True})
        return file.read_bytes()

    page.wait_for_timeout(2000)  # the glow of the build
    still = picture()
    play()
    assert picture() == still, "a picture during a play shows the play"
    assert page.evaluate(staged) is not None, "a picture ends the play"
    over()

    play()
    api("view", {"section": {"axis": "x", "offset": 0, "flip": False}, "by": "claude"})
    until("!app.viewer.staged()", 2)
    assert "Claude changed the view" in page.locator("#now").inner_text(), "a section does not end it"
    api("view", {"section": None, "by": "claude"})

    page.emulate_media(reduced_motion="reduce")
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    until("!!window.app")
    page.evaluate("""() => { window.seen = []; const look = () => {
      for (const item of app.viewer.staged()?.items ?? []) seen.push(Math.abs(item.matrix.determinant()));
      requestAnimationFrame(look); }; look(); }""")
    play()
    over()
    seen = page.evaluate("window.seen")
    assert seen and all(d < 1e-6 or abs(d - 1) < 1e-6 for d in seen), "reduced motion still grows"
    page.emulate_media(reduced_motion="no-preference")

    def variant(text):
        old = page.evaluate("app.state.build.shown")
        model.write_text(text, "utf-8")
        until(f"app.viewer.model.id !== {old} && app.viewer.model.id === app.state.build.shown", 120)
        page.wait_for_timeout(700)
        unmade()

    play()
    variant(MADE.replace(", 6)", ", 7)"))
    assert not page.evaluate(staged), "a new build does not end it"
    assert camera() == page.evaluate("app.view.camera"), "the camera of the play stays after a build"

    menu("plate")
    entry.click()
    page.keyboard.press("Shift")
    says("The steps of plate are ready. Choose Show how it was made again.")
    assert not page.evaluate(staged), "it starts although a key was pressed"

    variant('import sys\nassert "_live_cad_again" not in sys.__dict__\n' + MADE.replace(", 6)", ", 8)"))
    menu("plate")
    entry.click()
    says("Could not find how it was made: AssertionError")

    variant(MADE)
    film = folder / "made.mp4"
    page.evaluate(NOTE_TEXT)
    answer = api("film", {"path": str(film), "seconds": 1, "size": [320, 240], "fps": 10, "steps": True, "wait": 240})["film"]
    assert answer["done"] == 1 and not answer["error"], answer
    assert "How the parts were made" in page.evaluate("[...window.drawn]"), "the film does not show how the parts were made"
    length = page.evaluate("""async () => {
      const [{ lengthOf, tracksOf }, { api }] = await Promise.all([import('/static/steps.js'), import('/static/net.js')]);
      const steps = await (await api(`steps?b=${app.state.build.shown}`)).json();
      return lengthOf(await tracksOf(app.viewer.model.parts, steps));
    }""")
    player = page.context.browser.new_page()
    player.set_content("<video muted></video>")
    seconds = player.evaluate(PLAY, "data:video/mp4;base64," + base64.b64encode(film.read_bytes()).decode())[0]
    player.close()
    assert length >= 2.6 - 1e-9 and abs(seconds - 1 - length - 1) < 0.15, (seconds, length)

    step = folder / "made.step"
    api("export", {"path": str(step)})
    build(step)
    until("app.state.model.path.endsWith('.step') && app.viewer.model.id === app.state.build.shown", 120)
    assert not errors, errors
    answer = api("film", {"path": str(film), "seconds": 1, "size": [320, 240], "fps": 5, "steps": True, "overwrite": True, "wait": 120})["film"]
    assert "only a script has steps" in (answer["error"] or ""), answer
    page.wait_for_timeout(1000)  # the console hears of the refused request only now
    assert errors and all("400" in e for e in errors), errors
    errors.clear()


# Three parts saved one by one, as Claude works.
PARTS = ["from build123d import *\n",
         "plate = Box(60, 40, 6) - Pos(10, 0, 3) * Cylinder(4, 8)\nplate.label = 'plate'\n",
         "block = Pos(0, 60, 0) * (Box(40, 30, 10) - Pos(0, 0, 5) * Cylinder(4, 6))\nblock.label = 'block'\n",
         "post = Pos(60, 0, 0) * (Cylinder(6, 30) - Cylinder(2, 30))\npost.label = 'post'\n"]
# A video of these builds: what it stages as [outline, parts that do not show, parts staged, build] while it draws
# them, how many sets of step meshes it still holds at its end, and when each part of the last build is there, finished.
# `last`: only of that many builds.
FILMED = """async last => {
  const [{ layOut, makeStudio, disposeStudio, plain }, { createReplay }, { loadHistory }] = await Promise.all(
    ['/static/film.js', '/static/replay.js', '/static/playback.js'].map(m => import(m)));
  const history = await loadHistory();
  const own = history.builds.filter(b => b.path.endsWith('parts.py') && b.summary.parts), from = own.at(-last || 0).id;
  const timeline = await layOut(history, { from, seconds: 30 }), studio = makeStudio('light');
  const replay = createReplay(studio.viewer, timeline, 2, true), seen = [], came = {};
  for (let t = 0; t < timeline.seconds; t += 0.1) {
    await replay.prepare(t);
    replay.draw(t, { ...plain, camera: studio.viewer.cam });
    const staged = studio.viewer.staged();
    if (staged?.items.length) seen.push([staged.items[0].flat, [...staged.keep], staged.items.map(i => i.part.ref), studio.viewer.model.id]);
    if (studio.viewer.model.id === timeline.builds.at(-1).id) for (const p of studio.viewer.model.parts) if (p.visible) came[p.ref] ??= t;
  }
  const kept = replay.held().filter(h => !h.id).length;
  replay.forget();
  disposeStudio(studio);
  return { seen, kept, came };
}"""
# Every frame: what is staged as [ref, flat, as it is in the build], what stands there faintly until its turn, what shows
# in the model, and the line.
RECORD = """() => { window.seen = []; const look = () => {
  const v = app.viewer, model = v.model;
  if (model) seen.push({ b: model.id, items: (v.staged()?.items ?? []).filter(i => !i.quiet).map(i => [i.part.ref, !!i.flat,
    i.mesh.hash === model.byRef.get(i.part.ref)?.mesh.hash && i.matrix.equals(i.matrix.clone().identity())]),
    ghosts: (v.staged()?.items ?? []).filter(i => i.quiet).map(i => i.part.ref),
    visible: model.parts.filter(p => p.visible).map(p => p.ref), line: app.making, at: performance.now(),
    aim: JSON.stringify([app.heading().height, app.heading().target]),  // where the camera is going
    // what a screen reader is given of the line
    said: [...document.getElementById('nowText').childNodes].filter(n => n.ariaHidden !== 'true').map(n => n.textContent).join('') });
  requestAnimationFrame(look); }; look(); }"""


def being_made(page, api, load, base, folder, errors):
    """New and changed parts are made in front of the person, by themselves."""
    model = folder / "parts.py"

    def save(*parts, wait=True):
        old = page.evaluate("app.state.build.shown")
        model.write_text("".join([PARTS[0], *parts]) + f"show({', '.join(p.split(' = ')[0] for p in parts)})\n", "utf-8")
        if wait:
            wait_until(page, f"app.viewer.model?.id > {old} && app.viewer.model.id === app.state.build.shown", 120)

    def done():
        wait_until(page, "!app.viewer.staged() && app.viewer.model.parts.every(p => p.visible)", 40)
        page.wait_for_timeout(200)  # for the recording to see it

    def frames():
        seen = page.evaluate("window.seen")
        page.evaluate("window.seen.length = 0")
        return [f for f in seen if f["b"] == page.evaluate("app.viewer.model.id")]

    def made_first(seen, ref):
        """The part shows first as it is being made, outline first, and only then in the model."""
        shown = next(i for i, f in enumerate(seen) if ref in f["visible"])
        before = [item for f in seen[:shown] for item in f["items"] if item[0] == ref]
        assert before and before[0][1] and not before[0][2], f"{ref} shows finished out of nowhere: {before[:3]}"
        assert ref in seen[-1]["visible"], f"{ref} stays hidden"

    def picture():
        file = folder / "parts.png"
        api("shot", {"width": 400, "height": 300, "path": str(file), "overwrite": True})
        return file.read_bytes()

    def staged_at(seen, ref):
        return [i for i, f in enumerate(seen) if any(item[0] == ref for item in f["items"])]

    def begin():
        page.context.add_cookies([{"name": "cad-making", "value": "on", "url": base}])
        load("light")
        page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
        wait_until(page, "window.app")
        page.evaluate(RECORD)

    before = folder / "before.py"  # a page can be loaded once something is built
    before.write_text("from build123d import *\nresult = Box(1, 1, 1)\n", "utf-8")
    assert api("open", {"path": str(before), "wait": 240})["build"]["status"] == "ok"
    empty = folder / "empty.py"
    empty.write_text("from build123d import *\nresult = Compound(label='New')\n", "utf-8")
    begin()  # before the new project, which has nothing that a page could be loaded on
    assert api("open", {"path": str(empty), "wait": 240})["build"]["status"] == "new"
    model.write_text(empty.read_text("utf-8"), "utf-8")
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "new"
    page.wait_for_timeout(1000)
    page.evaluate("window.seen.length = 0")
    plate, block, post = PARTS[1:]

    for parts, ref in ([plate], "plate"), ([plate, block], "block"), ([plate, block, post], "post"):
        save(*parts)
        done()
        seen = frames()
        made_first(seen, ref)
        assert all(set(seen[-1]["visible"]) - {ref} <= set(f["visible"]) for f in seen), "the other parts go away"
        assert any(f["line"] and f["line"].startswith(f"Making {ref}") for f in seen), "the line does not name the part"
        assert any(f["said"] == f"Making {ref}" for f in seen), "the line is not read out"
        assert not any(f["line"] and ":" in f["said"] for f in seen), "every stage of a part is read out"

    filmed = page.evaluate(FILMED)
    seen = filmed["seen"]
    assert seen and any(flat for flat, *_ in seen) and all(held for _, held, *_ in seen), f"a video does not show it: {seen[:3]}"
    assert filmed["kept"] <= 2, f"a video holds on to the steps of every build: {filmed['kept']}"

    # Two in one save come one after the other, and a change starts from what was there.
    save(plate)
    done()
    frames()
    save(plate, block, post)
    done()
    seen = frames()
    made_first(seen, "block")
    made_first(seen, "post")
    assert max(staged_at(seen, "block")) < min(staged_at(seen, "post")), "two parts are made at once"
    assert all("post" not in f["visible"] for f in seen[:max(staged_at(seen, "block"))]), "the second shows before its turn"
    assert seen[-1]["at"] - seen[0]["at"] < 14_000, "it falls behind"
    save(plate, block.replace("(4, 6)", "(8, 6)"), post)
    done()
    seen = frames()
    staged = [item for f in seen for item in f["items"]]
    assert staged and not any(flat for _, flat, _ in staged) and {i[0] for i in staged} == {"block"}, staged[:5]
    assert any(f["line"] == "Changing block" for f in seen), "the line does not say what changes"

    # Two changed parts in one save: each keeps its old shape until its turn.
    save(plate, block, post)
    done()
    frames()
    # a second hole each, so that the shape before is one of the states, which a video needs
    wider = [plate.replace("(4, 8)", "(4, 8) - Pos(-15, 0, 0) * Cylinder(5, 12)"),
             block.replace("(4, 6))", "(4, 6) - Pos(10, 0, 5) * Cylinder(3, 6))")]
    save(*wider, post)
    done()
    gone = [ref for f in frames() for ref in ("plate", "block") if ref not in f["visible"] and ref not in [i[0] for i in f["items"]]]
    assert not gone, f"a changed part vanishes until its turn: {gone[:5]}"
    changed = page.evaluate("app.viewer.model.id")
    seen = [f for f in page.evaluate(FILMED)["seen"] if f[3] == changed]
    assert seen and all(set(held) <= set(items) for _, held, items, _ in seen), f"a changed part vanishes from a video: {seen[:3]}"

    # A part that only moved is at its new place at once.
    save(*wider, post.replace("Pos(60, 0, 0)", "Pos(60, 20, 0)"))
    done()
    seen = frames()
    assert seen and all(not f["items"] and "post" in f["visible"] for f in seen), "a part that only moved is made again"

    def playing():
        wait_until(page, "app.viewer.staged()?.items.length", 30)

    # A build in the middle of a play: what was not shown yet goes on.
    save(post)
    done()
    frames()
    save(post, plate)
    playing()
    save(post, plate, block, wait=False)
    wait_until(page, "app.viewer.model.parts.length === 3", 120)
    done()
    seen = frames()
    assert staged_at(seen, "plate"), "what was not shown yet appears finished with the next build"
    assert {"plate", "block"} <= set(seen[-1]["visible"])

    def restart():
        save(post)
        done()
        page.wait_for_timeout(500)
        save(post, plate, block)
        playing()

    # A small part takes the camera close, and a second save keeps the view to go back to.
    save(plate, block, post)
    done()
    page.wait_for_timeout(700)
    height = page.evaluate("app.viewer.cam.height")
    tip = "tip = Pos(30, 30, 0) * Box(1, 1, 1)\ntip.label = 'tip'\n"
    nib = "nib = Pos(30, 30, 10) * Box(1, 1, 2)\nnib.label = 'nib'\n"
    save(plate, block, post, tip, wait=False)
    wait_until(page, f"app.viewer.cam.height < {height / 2}", 60)
    save(plate, block, post, tip, nib)
    done()
    page.wait_for_timeout(700)
    assert page.evaluate("app.viewer.cam.height") > height * 0.8, "the camera stays close after a second save"
    save(plate, block, post)
    done()
    # Also when the second save leaves nothing to make. This tip is inside the model's box, so nothing frames all again.
    save(plate, block, post, tip.replace("Pos(30, 30, 0)", "Pos(25, 30, 0)"), wait=False)
    wait_until(page, f"app.viewer.cam.height < {height / 2}", 60)
    save(plate, block, post)
    done()
    page.wait_for_timeout(700)
    assert page.evaluate("app.viewer.cam.height") > height * 0.8, "the camera stays close when there is nothing to make"

    save(plate, block, post)
    done()
    # A view without a fit, aimed during a close view, starts from where the view was before.
    save(plate, block, post, tip, wait=False)
    wait_until(page, f"app.viewer.cam.height < {height / 2}", 60)
    api("view", {"goto": {"view": "front"}, "by": "claude"})
    done()
    page.wait_for_timeout(700)
    assert page.evaluate("app.viewer.cam.height") > height * 0.8, "a view aimed during a making stays close up"
    begin()  # aimed: this page leaves the camera there from now on

    # Hidden during its making, a part leaves the stage at once.
    restart()
    api("view", {"hidden": ["plate", "block"]})
    wait_until(page, "app.view.hidden.length === 2", 5)
    page.wait_for_timeout(100)
    assert page.evaluate("!(app.viewer.staged()?.items.length)"), "a hidden part is still being made"
    api("view", {"hidden": []})
    done()

    # 0.9.0, one view for a wave: two small parts far apart, which the camera does not go to one after the other.
    begin()
    save(plate, block, post)
    done()
    page.wait_for_timeout(700)
    frames()
    small = ["dot = Pos(-25, 15, 10) * Box(1, 1, 1)\ndot.label = 'dot'\n",
             "bit = Pos(40, -15, -10) * Box(2, 2, 2)\nbit.label = 'bit'\n"]
    save(plate, block, post, *small)
    done()
    seen = frames()
    aims = {f["aim"] for f in seen if f["items"]}
    assert staged_at(seen, "dot") and staged_at(seen, "bit") and len(aims) == 1, f"the view goes in and out: {aims}"

    # Someone aims the camera during a making: the fit has every part, and the camera stays there.
    save(post)
    done()
    save(post, plate, block, tip)
    playing()
    api("view", {"goto": {"view": "front", "fit": []}, "by": "claude"})
    wait_until(page, "!app.view.goto && !app.state.view.goto", 10)
    page.wait_for_timeout(100)
    during = picture()
    done()
    page.wait_for_timeout(2500)  # the glow, and any move back
    aimed = page.evaluate("app.viewer.cam.height")
    assert picture() == during, "a picture during a play shows another view"
    api("view", {"goto": {"view": "front", "fit": []}, "by": "claude"})
    page.wait_for_timeout(1000)
    assert abs(page.evaluate("app.viewer.cam.height") - aimed) < 1e-3, f"the camera moved after it was aimed: {aimed}"

    # While saves keep coming, what was saved first is still shown within 10 s or so.
    save(post)
    done()
    frames()
    batch = [f"a{i} = Pos({i * 25}, 100, 0) * (Box(20, 20, {4 + i}) - Cylinder(3, 20))\na{i}.label = 'a{i}'\n" for i in range(8)]
    for n in range(8):
        more = [f"q{k} = Pos({k * 25}, -100, 0) * Box(10, 10, {2 + k})\nq{k}.label = 'q{k}'\n" for k in range(n)]
        save(post, *batch, *more)
        page.wait_for_timeout(1500)
    done()
    seen = page.evaluate("window.seen")
    first = next(f["at"] for f in seen if any(i[0] == "a0" for i in f["items"]))
    shown = next(f["at"] for f in seen if f["at"] > first and all(f"a{i}" in f["visible"] for i in range(8)))
    assert shown - first < 13_000, f"it falls behind while saves keep coming: {(shown - first) / 1000:.1f} s"
    frames()

    # Forty different parts in one save: several are made at once, and none shows finished because time ran out.
    save(post)
    done()
    frames()
    many = [f"m{i} = Pos({i % 8 * 30}, {100 + i // 8 * 30}, 0) * (Box(20, 20, {3 + i / 4}) - Cylinder(3, 40))\nm{i}.label = 'm{i}'\n"
            for i in range(40)]
    save(post, *many)
    done()
    seen = frames()
    popped = []
    for ref in (f"m{i}" for i in range(40)):
        shown = next(k for k, f in enumerate(seen) if ref in f["visible"])
        # every one of these has steps: it shows as an outline first
        if not any(item[0] == ref and item[1] for f in seen[:shown] for item in f["items"]):
            popped.append(ref)
    assert not popped, f"parts appear finished out of nowhere: {popped}"

    # 0.9.0, how long the window stands still as parts start: the longest gap between frames around each start. It is
    # printed, not held to a limit, as test machines differ.
    gaps, known = [], set()
    for i, f in enumerate(seen):
        new = {item[0] for item in f["items"]} - known
        known |= new
        if new:
            near = seen[max(i - 1, 0):i + 4]
            gaps.append(max((b["at"] - a["at"] for a, b in zip(near, near[1:])), default=0))
    usual = sorted(b["at"] - a["at"] for a, b in zip(seen, seen[1:]))[len(seen) // 2]
    paces = []
    page.on("console", lambda m: m.text.startswith("cad-making") and paces.append(json.loads(m.text[11:])))
    print(f"making: {len(gaps)} starts, the longest gap at one {max(gaps):.0f} ms, a usual frame {usual:.0f} ms", flush=True)

    # 0.9.0, no shader program is compiled again for a light that was lit before.
    light = "app.viewer.glow([app.viewer.model.parts[0].ref], true)"
    newest = []
    for _ in range(3):
        page.evaluate(light)
        page.wait_for_timeout(500)
        newest.append(page.evaluate("app.viewer.programs()"))
    assert newest[0] == newest[2], f"a glow compiles its shaders again: {newest}"

    # A bought part is added, not made.
    pin = "pin = Pos(0, 140, 0) * Box(4, 4, 12)\npin.label = 'pin'\npin.process = 'bought'\n"
    save(post)
    done()
    frames()
    save(post, pin)
    done()
    lines = {f["line"] for f in frames() if f["line"]}
    assert lines == {"Adding pin"}, f"the line of a bought part: {lines}"
    assert paces and paces[-1]["frames"] and paces[-1]["longest"] >= 0, f"the pace of a playback in the console: {paces}"
    print("pace:", paces[-1], flush=True)

    # A see-through part is so while it is made, and the meshes of a play are let go after it.
    save(post, plate)
    done()
    api("look", {"refs": ["plate"], "opacity": 0.5})
    save(post)
    done()
    save(post, plate)
    wait_until(page, "app.viewer.stagedAlone().includes('plate')", 30)
    done()
    api("look", {"refs": ["plate"], "opacity": None})
    asked = []
    page.on("request", lambda r: "/api/mesh/" in r.url and asked.append(r.url))
    page.evaluate("import('/static/steps.js').then(m => m.showSteps(['plate']))")
    wait_until(page, "app.viewer.staged()?.items.length", 60)
    assert asked, "the meshes of a play stay in the memory of the page"
    page.keyboard.press("Escape")

    restart()
    page.keyboard.press("Escape")
    assert page.evaluate("!app.viewer.staged() && app.viewer.model.parts.every(p => p.visible)"), "Escape does not show all"
    restart()
    page.locator("#gl").click(position={"x": 60, "y": 400})
    assert page.evaluate("!app.viewer.staged() && app.viewer.model.parts.every(p => p.visible)"), "a click does not show all"

    # A play that the person asks for ends the parts being made.
    restart()
    page.evaluate("import('/static/steps.js').then(m => m.showSteps(['post']))")
    wait_until(page, "app.viewer.staged()?.items.length && app.viewer.model.parts.every(p => !p.visible)", 60)
    assert page.evaluate("import('/static/making.js').then(m => !m.heldMaking())"), "parts are still made behind the play"
    page.keyboard.press("Escape")
    assert page.evaluate("!app.viewer.staged() && app.viewer.model.parts.every(p => p.visible)")

    # Claude's picture is of the finished model, and the play goes on.

    restart()
    during = picture()
    assert page.evaluate("!!app.viewer.staged()"), "a picture ends the play"
    done()
    page.wait_for_timeout(2500)  # the glow
    assert picture() == during, "a picture during a play shows the play"

    # Without steps a new part glides in, and nothing stays hidden.
    page.route("**/api/steps?*", lambda route: route.abort())
    save(post)
    done()
    frames()
    save(post, plate)
    done()
    seen = frames()
    assert staged_at(seen, "plate") and "plate" in seen[-1]["visible"], "a part does not come in without steps"
    assert not any(flat for f in seen for _, flat, _ in f["items"])
    page.unroute("**/api/steps?*")
    errors.clear()

    # A plate gets a hole and what goes into it in one save: the new shape is there before the screw comes.
    drilled = "plate = Box(60, 40, 6) - Pos(-15, 0, 0) * Cylinder(2, 6)\nplate.label = 'plate'\n"
    screw = ("screw = Pos(-15, 0, 3) * (Cylinder(3, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))"
             " + Pos(0, 0, -6) * Cylinder(2, 12))\nscrew.label, screw.process = 'screw', 'bought'\n")
    begin()
    save(plate)
    done()
    frames()
    save(drilled, screw)
    done()
    seen = frames()
    first = next(i for i, f in enumerate(seen) if "screw" in f["visible"] or any(n[0] == "screw" for n in f["items"]))
    assert "plate" in seen[first]["visible"], "a screw comes while the plate still has its old shape"

    # With several new parts, their order is waited for while the search runs: a late answer still puts them right.
    base_plate = "base = Pos(0, -60, 0) * (Box(40, 20, 6) - Pos(-12, 0, 0) * Cylinder(2, 6) - Pos(12, 0, 0) * Cylinder(2, 6))\nbase.label = 'base'\n"
    pins = [(f"{name} = Pos({x}, -60, 3) * (Cylinder(3, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))"
             f" + Pos(0, 0, -6) * Cylinder(2, 12))\n{name}.label, {name}.process = '{name}', 'bought'\n") for name, x in (("left", -12), ("right", 12))]
    slow_answers = """() => { const Real = Worker; window.Worker = class extends Real {
      set onmessage(told) { super.onmessage = event => setTimeout(() => told(event), 6000); } }; }"""
    begin()
    page.evaluate(slow_answers)  # before the first search, which starts the worker
    save(post)
    done()
    frames()
    save(post, *pins, base_plate)  # the screws first in the script
    done()
    seen = frames()
    assert any(f["line"] == "Working out the order of assembly" for f in seen), "the line does not say what is waited for"
    shown = {ref: next(i for i, f in enumerate(seen) if ref in f["visible"]) for ref in ("base", "left", "right")}
    assert shown["base"] < min(shown["left"], shown["right"]), f"a screw is there before what it goes into: {shown}"

    # A whole set in one save: the search for steps and the one for the order are both under way, and neither goes
    # without its answer: the made parts start from their outlines, and everything goes on in the order of assembly.
    holes = " - ".join(f"Pos({x}, {y}, 0) * Cylinder(2, 6)" for x in (-30, 30) for y in (-20, 20))
    drilled = f"Box(80, 60, 6) - {holes}"
    corners = [(x, y) for x in (-30, 30) for y in (-20, 20)]
    stack = [f"deck = {drilled}\ndeck.label = 'deck'\n", f"lid = Pos(0, 0, 26) * ({drilled})\nlid.label = 'lid'\n"]
    stack += [f"post{n} = Pos({x}, {y}, 13) * (Cylinder(5, 20) - Cylinder(2, 20))\npost{n}.label = 'post{n}'\n"
              for n, (x, y) in enumerate(corners)]
    stack += [f"screw{n} = Pos({x}, {y}, 29) * (Cylinder(3, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))"
              f" + Pos(0, 0, -6) * Cylinder(2, 12))\nscrew{n}.label, screw{n}.process = 'screw{n}', 'bought'\n"
              for n, (x, y) in enumerate(corners)]
    begin()
    save(post)
    done()
    frames()
    save(post, *reversed(stack))  # the screws first in the script
    done()
    seen = frames()
    # one of each shape is made from its outline; its copies only come in
    for shapes in {"deck", "lid"}, {f"post{n}" for n in range(4)}:
        assert any(item[0] in shapes and item[1] for f in seen for item in f["items"]), f"{shapes}: not made from their steps"
    shown = {ref: next(i for i, f in enumerate(seen) if ref in f["visible"])
             for ref in ["deck", "lid", *(f"{k}{n}" for k in ("post", "screw") for n in range(4))]}
    assert shown["deck"] <= shown["post0"] <= shown["lid"] < min(shown[f"screw{n}"] for n in range(4)), shown
    came = page.evaluate(FILMED, 2)["came"]
    # the screws set out at the moment when the lid is finished
    assert came["deck"] <= came["post0"] <= came["lid"] <= min(came[f"screw{n}"] for n in range(4)), f"in a video: {came}"

    # Parts that come to their places from below do not drag the floor after them.
    holes = " - ".join(f"Pos({x}, -60, 0) * Cylinder(2, 6)" for x in (-20, 0, 20))
    shelf = f"shelf = Pos(0, -60, 0) * Box(60, 20, 6) - {holes}\nshelf.label = 'shelf'\n"
    pegs = [(f"peg{n} = Pos({x}, -60, -3) * (Cylinder(3, 3, align=(Align.CENTER, Align.CENTER, Align.MAX))"
             f" + Pos(0, 0, 6) * Cylinder(2, 12))\npeg{n}.label, peg{n}.process = 'peg{n}', 'bought'\n") for n, x in enumerate((-20, 0, 20))]
    begin()
    save(shelf)
    done()
    frames()
    page.evaluate("() => { window.floors = []; (function note() { floors.push(app.viewer.floor()); requestAnimationFrame(note); })(); }")
    save(shelf, *pegs)
    done()
    page.wait_for_timeout(2000)
    floors = page.evaluate("window.floors")
    seen = frames()
    assert any(item[0] == "peg0" for f in seen for item in f["items"]), "the pegs do not come in"
    assert min(floors) > floors[-1] - 1, f"the floor follows parts on their way: {min(floors):.1f}, rests at {floors[-1]:.1f}"

    clip = "clip = Pos(0, -40, 0) * Box(5, 5, 5)\nclip.label, clip.process = 'clip', 'bought'\n"
    page.route("**/static/paths.js", lambda route: route.fulfill(content_type="text/javascript", body=""))
    begin()
    save(post)
    done()
    frames()
    save(post, clip)
    done()
    seen = frames()
    ghost = next(f["at"] for f in seen if "clip" in f["ghosts"])
    came = next(f["at"] for f in seen if "clip" in f["visible"])
    assert ghost - seen[0]["at"] < 6000, f"nothing stands for a part for {ghost - seen[0]['at']:.0f} ms"
    assert came - seen[0]["at"] < 32_000, f"a part waits {came - seen[0]['at']:.0f} ms for its way"
    page.unroute("**/static/paths.js")

    page.emulate_media(reduced_motion="reduce")
    begin()
    # a search starts a worker or goes to one: note who asks
    page.evaluate("""() => { window.searches = []; const Real = Worker; window.Worker = class extends Real {
      postMessage(job) { window.searches.push(new Error().stack); super.postMessage(job); } }; }""")
    save(post)
    done()
    page.evaluate("window.seen.length = 0")
    page.evaluate("""() => { window.grown = []; const look = () => {
      for (const item of app.viewer.staged()?.items ?? []) grown.push(Math.abs(item.matrix.determinant()));
      requestAnimationFrame(look); }; look(); }""")
    save(post, plate)
    done()
    grown = page.evaluate("window.grown")
    assert grown and all(d < 1e-6 or abs(d - 1) < 1e-6 for d in grown), "reduced motion still grows"
    searches = page.evaluate("window.searches")
    assert not searches, f"reduced motion asks for ways that it does not use: {searches}"
    page.emulate_media(reduced_motion="no-preference")

    # Off in the menu, and a page that is opened later shows what is there.
    begin()
    page.locator("#bMenu").click()
    page.get_by_role("menuitemcheckbox", name="Show parts being made").click()
    save(post, plate, block)
    page.wait_for_timeout(1000)
    assert all(not f["items"] for f in frames()), "it plays although it is off"
    begin()
    page.wait_for_timeout(1000)
    assert all(not f["items"] for f in frames()), "an opened page plays a build that it did not see come"
    page.context.add_cookies([{"name": "cad-making", "value": "off", "url": base}])
    assert not errors, errors


# "Sub-assemblies" gives each its own color. A screw or another bought part stays as it is, whatever a made part is
# called, and a color that the script chose stays. A build of 0.6.0 holds the old grays, which nobody chose.
COLORED = """async () => {
  const { resolve, groupsFor } = await import('/static/looks.js');
  const alu = { material: 'alu_g6061_t6' }, made = { process: 'mill', painted: false };
  const parts = Object.entries({
    'drive/shaft': {}, 'frame/plate': {}, 'frame/Socket Head Cap Screw ISO 4762': {}, 'frame/red': { color: '#ff0000' },
    'frame/saved by 0.6.0': { ...alu, color: '#a9aeb5' }, 'frame/built now': { ...alu, ...made, color: '#123456' },
    'frame/Bearing Block': made, 'frame/Lead Screw Mount': made, 'frame/Motor': { process: 'bought' }, 'frame/Lead': { catalog: true },
  }).map(([path, info]) => ({ ref: `m/${path}`, info: { ref: `m/${path}`, label: path.split('/')[1], color: null, ...info } }));
  const materials = new Map([['alu_g6061_t6', { color: '#d4d7db' }]]);
  return ['materials', 'assemblies'].map(by => Object.fromEntries(parts.map(p =>
    [p.info.label, resolve(p.info, {}, materials, groupsFor(by, { parts })).color])));
}"""


def basics(page, api, load, picture, model):
    """The view, a film, pictures, and a report."""
    state = api("open", {"path": str(model), "wait": 240})
    assert state["build"]["status"] == "ok", state["build"]
    load("light")
    assert page.locator("#tree .part").count() >= 3, "the tree lacks parts"
    readable(page)
    plain, grouped = page.evaluate(COLORED)
    stays = ["Socket Head Cap Screw ISO 4762", "red", "Motor", "Lead"]
    assert grouped["shaft"] != grouped["plate"] != plain["plate"], ("no color of its own", plain, grouped)
    assert [grouped[n] for n in stays] == [plain[n] for n in stays], ("a bought part or a chosen color changed", plain, grouped)
    assert plain["Socket Head Cap Screw ISO 4762"] == "#2c2e33" and plain["red"] == "#ff0000", plain
    assert plain["saved by 0.6.0"] == plain["built now"] == "#d4d7db", ("an old gray counts as chosen", plain)
    assert {grouped[n] for n in ("saved by 0.6.0", "built now", "Bearing Block", "Lead Screw Mount")} == {grouped["plate"]}, grouped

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

    # The way each part takes in, which the window and films share, is worked out beside the page.
    ways = page.evaluate(WAYS)
    assert ways["parts"] >= 3 and ways["found"] == ways["parts"] and ways["moving"], f"no ways in: {ways}"

    page.evaluate(NOTE_TEXT)
    film = model.with_name("film.mp4")
    answer = api("film", {"path": str(film), "seconds": 1, "size": [320, 240], "wait": 180})["film"]
    assert answer["done"] == 1 and not answer["error"], answer
    drawn = page.evaluate("[...window.drawn]")
    assert "Post Bracket" in drawn and "BRK-000" in drawn, f"the film does not name the model: {drawn}"
    assert page.evaluate(CHANGES) == ["a |  | ", " | a | ", " |  | a", " |  | ", "a,a~2 |  | "], page.evaluate(CHANGES)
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


# Six kept parts as a designer makes them, none of them a plain prism, one more with each save.
RHYTHM = """
from build123d import *
import gears
from keep import kept

@kept
def pinion():
    body = gears.spur(2, 16, 12) + Pos(0, 0, 12) * Cylinder(14, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))
    body -= Cylinder(5, 60)
    return body - Pos(0, 0, 17) * Rot(0, 90, 0) * Cylinder(2.5, 40)

@kept
def wheel():
    body = gears.spur(2, 40, 12, bore=10, keyway=(3, 1.4))
    return body - Pos(0, 0, 12) * Cylinder(25, 8)

@kept
def shaft():
    body = Cylinder(10, 120) + Pos(0, 0, 65) * Cylinder(7, 10)
    for z in (-40, 20):
        body -= Pos(0, 0, z) * (Cylinder(11, 2) - Cylinder(8.5, 2))
    return body - Pos(10, 0, -10) * Box(5, 5, 30) - Pos(7, 0, 65) * Box(3, 3, 8)

@kept
def second():
    body = gears.spur(2, 20, 16, bore=10) + Pos(0, 0, 16) * Cylinder(16, 6, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return body - Pos(0, 0, 19) * Cylinder(5, 10)

@kept
def output():
    body = Cylinder(12, 90) - Pos(0, 0, 45) * Cylinder(4, 40) - Pos(12, 0, 0) * Box(6, 6, 40)
    return chamfer(body.edges().filter_by(GeomType.CIRCLE).group_by(Axis.Z)[0], 1)

@kept
def fourth():
    body = gears.spur(2, 30, 14, bore=24)
    return body - Pos(0, 0, 14) * (Cylinder(24, 8) - Cylinder(16, 8))
"""
SIX = ("pinion", "wheel", "shaft", "second", "output", "fourth")


def rhythm(page, api, load, base, folder, errors):
    """A designer who saves again at once: every part is still made, also the kept ones. Then two faults of the making."""
    model = folder / "six.py"
    page.context.add_cookies([{"name": "cad-making", "value": "on", "url": base}])

    def save(text):
        model.write_text(text, "utf-8")
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"

    def done():
        # the build that was just answered: the page may not have heard of it yet
        shown = api("state")["build"]["shown"]
        wait_until(page, f"app.viewer.model?.id === {shown} && !app.state.tracing?.running "
                         "&& !app.viewer.staged()", 120)
        page.wait_for_timeout(300)

    base_part = "plate = Box(60, 40, 6)\nplate.label = 'plate'\n"
    head = "from build123d import *\n" + base_part
    save(head + "show(plate)\n")
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app")
    done()
    # What is on the stage in another shape than it ends up: the parts that are seen being made, and the lines.
    page.evaluate("""() => { window.made = new Set(); window.flat = new Set(); window.lines = new Set();
      const look = () => {
        for (const i of app.viewer.staged()?.items ?? []) {
          if (i.flat) flat.add(i.part.ref);
          if (i.flat || i.mesh.hash !== i.part.mesh.hash) made.add(i.part.ref);
        }
        if (app.making) lines.add(app.making);
        requestAnimationFrame(look); };
      look(); }""")

    began = time.monotonic()
    for count in range(1, len(SIX) + 1):
        shows = "".join(f"{name}_ = Pos({80 + 90 * i}, 0, 0) * {name}()\n{name}_.label = '{name}'\n"
                        for i, name in enumerate(SIX[:count]))
        save(RHYTHM + base_part + shows + f"show(plate, {', '.join(n + '_' for n in SIX[:count])})\n")
        print(f"rhythm: save {count} answered after {time.monotonic() - began:.1f} s", flush=True)
        time.sleep(0.5)
    done()
    print(f"rhythm: all shown after {time.monotonic() - began:.1f} s", flush=True)
    # Each has steps. One that only glides in, in its finished shape, does not count.
    unmade = set(SIX) - set(page.evaluate("[...made]"))
    assert not unmade, f"parts appear finished out of nowhere when saves come at once: {sorted(unmade)}"
    assert set(SIX) <= set(page.evaluate("[...flat]")), "a part comes in without its outline"

    # The first hole of a plain plate grows from the blank: the plate never falls back to a flat outline.
    save(head + "show(plate)\n")
    done()
    page.evaluate("flat.clear(); made.clear()")
    save("from build123d import *\nplate = Box(60, 40, 6) - Cylinder(5, 6)\nplate.label = 'plate'\nshow(plate)\n")
    wait_until(page, "app.viewer.model?.id === app.state.build.shown", 60)
    done()
    assert page.evaluate("made.has('plate')"), f"the first hole of a plate is not made: {page.evaluate('[[...made], [...lines]]')}"
    assert not page.evaluate("[...flat]"), "a plate that gets its first hole collapses to its outline"

    # A new part stays new when a bought one that comes with it changed.
    screw = "screw = Pos(0, 60, 0) * Box(4, 4, {})\nscrew.label = 'screw'\nscrew.process = 'bought'\n"
    save(head + screw.format(12) + "show(plate, screw)\n")
    done()
    page.evaluate("lines.clear()")
    save(head + screw.format(16) + "bracket = Pos(0, 72, 0) * (Box(20, 20, 8) - Cylinder(3, 8))\n"
         "bracket.label = 'bracket'\nshow(plate, screw, bracket)\n")
    wait_until(page, "app.viewer.model?.id === app.state.build.shown", 60)
    done()
    lines = page.evaluate("[...lines]")
    assert lines and not any(line.startswith("Changing bracket") for line in lines), f"a new part is called changed: {lines}"

    # A helical gear shows its outline and then stands there: no flatter gear grows into it, which would be another one.
    save(head + "show(plate)\n")
    done()
    page.evaluate("""() => { window.squashed = window.outlined = false; const look = () => {
        for (const i of app.viewer.staged()?.items ?? []) if (i.part.ref === 'helix') {
          if (i.flat) outlined = true;
          else if (i.matrix.determinant() < 0.99) squashed = true;
        }
        requestAnimationFrame(look); };
      look(); }""")
    save("from build123d import *\nimport gears\n" + base_part
         + "helix = Pos(90, 0, 0) * gears.spur(2, 30, 12, helix=20)\nhelix.label = 'helix'\nshow(plate, helix)\n")
    done()
    assert page.evaluate("outlined"), "a helical gear comes in without its outline"
    assert not page.evaluate("squashed"), "a helical gear grows out of its outline as another gear"


# Each frame: which of these parts are nowhere, ghosts, being made or moved, and flat.
WATCH = """() => { window.frames = []; const look = () => {
  const model = app.viewer.model, items = app.viewer.staged()?.items ?? [];
  const moving = i => !i.quiet && (i.flat || i.mesh.hash !== i.part.mesh.hash || !i.matrix.equals(i.matrix.clone().identity()));
  if (model) frames.push({ at: performance.now(), refs: model.parts.map(p => p.ref),
    visible: model.parts.filter(p => p.visible).map(p => p.ref), ghost: items.filter(i => i.quiet).map(i => i.part.ref),
    moving: items.filter(moving).map(i => i.part.ref), staged: items.map(i => i.part.ref), model: model.id,
    flat: items.filter(i => i.flat).map(i => i.part.ref) });
  requestAnimationFrame(look); }; look(); }"""


def slow(page, api, load, base, folder, errors):
    """Saves come and builds take long: a new part is never missing for long, and none appears without having moved."""
    model = folder / "slow.py"
    page.context.add_cookies([{"name": "cad-making", "value": "on", "url": base}])
    part = lambda i: (f"p{i} = Pos({i % 10 * 30}, {i // 10 * 30}, 0) * (Box(20, 20, 6) - Pos(0, 0, 3) * Cylinder(4, 6) "
                      f"- Pos(6, 6, 0) * Cylinder(2, {6 + i % 7}))\np{i}.label = 'p{i}'\n")

    def write(count, sleep=0, extra=""):
        text = "import time\nfrom build123d import *\n" + (f"time.sleep({sleep})\n" if sleep else "")
        shown = [f"p{i}" for i in range(count)] + (["big"] if extra else [])
        model.write_text(text + "".join(part(i) for i in range(count)) + extra + f"show({', '.join(shown)})\n", "utf-8")

    def save(count, sleep=0):
        write(count, sleep)
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"

    def over():
        shown = api("state")["build"]["shown"]
        wait_until(page, f"app.viewer.model?.id === {shown} && !app.viewer.staged()", 120)
        page.wait_for_timeout(300)

    def check(refs, what):
        frames = page.evaluate("window.frames")
        for ref in refs:
            mine = [f for f in frames if ref in f["refs"]]
            gone = since = 0
            for f in mine:
                if ref in f["visible"] or ref in f["staged"]:
                    since = 0
                else:
                    since = since or f["at"]
                    gone = max(gone, f["at"] - since)
            assert gone < 4500, f"{what}: {ref} is missing for {gone / 1000:.1f} s"
            shown = next(i for i, f in enumerate(mine) if ref in f["visible"])
            assert any(ref in f["moving"] for f in mine[:shown]), f"{what}: {ref} appears without having moved"
            # no jump back to the outline once it has grown out of it
            grown = next((i for i, f in enumerate(mine) if ref in f["moving"] and ref not in f["flat"]), len(mine))
            assert not any(ref in f["flat"] for f in mine[grown:]), f"{what}: {ref} falls back to its outline"
        return frames

    save(1)
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app")
    over()
    # The page is busy for longer than the making had, just as parts begin to be made: its copies still move.
    page.evaluate(WATCH)
    page.evaluate("""() => { const look = () => { if (!app.viewer.staged()?.items.some(i => !i.quiet)) return requestAnimationFrame(look);
      const t = performance.now(); while (performance.now() - t < 13000); }; look(); }""")
    copies = "".join(f"c{i} = Pos({i * 30}, -60, 0) * (Box(20, 20, 6) - Cylinder(4, 6))\nc{i}.label = 'c{i}'\n" for i in range(5))
    model.write_text("from build123d import *\n" + part(0) + copies + "show(p0, c0, c1, c2, c3, c4)\n", "utf-8")
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    over()
    check([f"c{i}" for i in range(5)], "a busy page")
    save(1)
    over()
    # A save in the middle of a making, with the parts in another order: what is under way plays on first.
    # The first has four holes and takes its time; the others have one each, of a size of their own.
    at = [(-10, -10), (10, -10), (-10, 10), (10, 10)]
    holes = lambda i: (f"a{i} = Pos({i * 60}, 60, 0) * (Box(40, 40, 6)" + "".join(f" - Pos({x}, {y}, 0) * Cylinder({3 + i}, 6)" for x, y in (at if i == 0 else at[:1]))
                       + f")\na{i}.label = 'a{i}'\n")
    five = [f"a{i}" for i in range(5)]
    turned = lambda order: "from build123d import *\n" + part(0) + "".join(holes(i) for i in range(5)) + f"show(p0, {', '.join(order)})\n"
    page.evaluate(WATCH)
    model.write_text(turned(five), "utf-8")
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    wait_until(page, "app.viewer.staged()?.items.some(i => i.part.ref === 'a0' && !i.quiet && !i.flat)", 60)
    model.write_text(turned(five[::-1]), "utf-8")
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    over()
    frames = check(five, "a save in the middle")
    mine = [f for f in frames if "a0" in f["refs"]]
    began = next(i for i, f in enumerate(mine) if "a0" in f["moving"])
    assert len({f["model"] for f in mine if "a0" in f["staged"]}) > 1, "the save did not come while a0 was being made"
    assert all("a0" in f["visible"] or "a0" in f["staged"] for f in mine[began:]), "a save in the middle: a0 stops in its making"
    save(1)
    over()
    # A copy of a part that is being made comes with one save, and the next save comes before it is over: the copy goes in
    # on its own, and not from where the first is.
    long = "Box(90, 90, 6)" + "".join(f" - Pos({x}, {y}, 0) * Cylinder({2 + (x + y) / 100}, 6)" for x in range(-30, 31, 20) for y in range(-30, 31, 20))
    plates = lambda count: ("from build123d import *\n" + part(0) + "".join(f"m{i} = Pos({i * 120}, 120, 0) * ({long})\nm{i}.label = 'm{i}'\n" for i in range(count))
                            + f"show(p0, {', '.join(f'm{i}' for i in range(count))})\n")
    page.evaluate(WATCH)
    for count in (1, 2, 3):
        model.write_text(plates(count), "utf-8")
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
        wait_until(page, f"app.viewer.model.id === {api('state')['build']['shown']}", 60)
        if count == 1:
            wait_until(page, "app.viewer.staged()?.items.some(i => i.part.ref === 'm0' && !i.quiet && !i.flat)", 60)
    over()
    check(["m0", "m1", "m2"], "a copy of what is being made")
    save(1)
    over()
    # One new part whose search takes seconds, a second save at once, and that build takes 40 s.
    big = "import gears\nbig = Pos(200, 0, 0) * gears.spur(2, 150, 10, bore=20, keyway=(6, 2.8))\nbig.label = 'big'\n"
    page.evaluate(WATCH)
    write(1, extra=big)
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    write(1, 40, big)
    wait_until(page, "app.viewer.stagedAlone().includes('big')", 30)  # the ghost
    wait_until(page, "app.viewer.model.parts.find(p => p.ref === 'big').visible", 60)
    frames = check(["big"], "a slow build")
    assert any("big" in f["ghost"] for f in frames), "no ghost stands in for a part that is not made"
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    over()
    # Ten new parts with each save, a save every 5 s.
    save(1)
    over()
    page.evaluate("window.frames.length = 0")
    for round_ in range(1, 7):
        began = time.monotonic()
        save(1 + 10 * round_)
        time.sleep(max(0, 5 - (time.monotonic() - began)))
    over()
    check([f"p{i}" for i in range(1, 61)], "saves every 5 s")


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
# A black post under an aluminum plate, seen from the front: how much the brightness changes round the post, and
# from one end of the plate's face to the other.
LAMP = """from build123d import *
plate = Pos(0, 0, 50) * Box(120, 20, 20)
plate.label, plate.material = "plate", "alu_g6061_t6"
post = Cylinder(30, 60)
post.label, post.color = "post", "#25272b"
show(Compound(label="lamp", children=[plate, post]))
"""
LIT = """async () => {
  const { look, frame, VIEWS } = await import('/static/camera.js'), { viewer } = app;
  app.setCamera(frame(look(viewer.cam, ...VIEWS.front), viewer.boxOf([]), 4 / 3));
  const image = new Image();
  image.src = viewer.shot(800, 600, () => {});
  await image.decode();
  const ctx = new OffscreenCanvas(800, 600).getContext('2d');
  ctx.drawImage(image, 0, 0);
  const gray = (x, y) => { const p = ctx.getImageData(x, y, 1, 1).data; return (p[0] + p[1] + p[2]) / 3; };
  const post = Array.from({ length: 45 }, (_, i) => gray(290 + 5 * i, 390));
  return [Math.max(...post) - Math.min(...post), Math.abs(gray(630, 120) - gray(170, 120))];
}"""


def lit(page, api, load, folder):
    lamp = folder / "lamp.py"
    lamp.write_text(LAMP, "utf-8")
    assert api("open", {"path": str(lamp), "wait": 240})["build"]["status"] == "ok"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app?.viewer.model.parts.length === 2")
    post, plate = page.evaluate(LIT)
    print(f"a black post changes by {post:.0f} of 255 round it, an aluminum face by {plate:.0f} along it", flush=True)
    # Without the highlight on black and the gradient on metal these are 11 and 10.
    assert post >= 25 and plate >= 14, f"black reads flat, or a large face is one tone: {post:.0f}, {plate:.0f}"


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
STEPS = """async name => {
  const [{ layOut, makeStudio, disposeStudio, drawFrame }, { createReplay }, { loadHistory }] = await Promise.all(
    ['/static/film.js', '/static/replay.js', '/static/playback.js'].map(m => import(m)));
  const history = await loadHistory();
  const from = history.builds.find(b => b.path.endsWith(name) && b.summary.parts).id;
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
    # A post that is made from its steps, and a bought one, which comes up to its place from below.
    for name, extra in ("under.py", ""), ("carried.py", "post.process = 'bought'\n"):
        filmed_floor(page, api, folder / name, UNDER.replace("show(", extra + "show("))


def filmed_floor(page, api, under, source):
    for children in "plate", "plate, post", 'plate, Compound(label="drive", children=[post])':
        old = page.evaluate("app.state.build.shown")
        under.write_text(source.replace("{}", children), "utf-8")
        assert api("open", {"path": str(under), "wait": 240})["build"]["status"] == "ok"
        wait_until(page, f"app.viewer.model?.id > {old} && app.viewer.model.id === app.state.build.shown", 120)
    seen = page.evaluate(STEPS, under.name)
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


# 0.9.0: where the floor of the window is at each frame.
FLOOR = "() => { window.floors = []; const look = () => { floors.push(app.viewer.floor()); requestAnimationFrame(look); }; look(); }"
STUDIO_ON = "on => { app.viewer.studio = on; app.viewer.apply(app.view); }"


def window_floor(page, api, load, folder):
    """In the window too the floor moves softly and rests where a still frame has it; Studio puts it there at once."""
    model = folder / "floor.py"

    def save(children):
        old = page.evaluate("app.state.build.shown")
        model.write_text(UNDER.replace("{}", children), "utf-8")
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
        wait_until(page, f"app.viewer.model?.id > {old} && app.viewer.model.id === app.state.build.shown", 120)

    def rest():
        seen = None
        while seen != (seen := page.evaluate("app.viewer.floor()")):
            page.wait_for_timeout(1000)
        return seen

    def moves():
        """What the floor did as the post came: each step as a share of the whole way."""
        before = rest()
        page.evaluate("window.floors.length = 0")
        save("plate, post")
        page.wait_for_timeout(1000)
        after = rest()
        seen = [before, *page.evaluate("floors")]
        way = before - after
        assert way > 60, (before, after)
        return [(a - b) / way for a, b in zip(seen, seen[1:]) if abs(a - b) > 1e-6], after

    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app?.viewer.model")
    save("plate")
    page.evaluate(STUDIO_ON, True)
    page.wait_for_timeout(500)
    page.evaluate(FLOOR)
    steps, soft = moves()
    print(f"window: the floor goes down in {len(steps)} frames, at most {max(steps):.0%} in one", flush=True)
    assert len(steps) > 3 and max(steps) < 0.5 and min(steps) > -0.02, f"the floor jumps: {[round(m, 2) for m in steps]}"
    # Switched off and on again it is there at once, and where it came to rest.
    page.evaluate(STUDIO_ON, False)
    page.wait_for_timeout(500)
    page.evaluate(STUDIO_ON, True)
    page.wait_for_timeout(500)
    assert abs(page.evaluate("app.viewer.floor()") - soft) < 1e-3, "the floor rests elsewhere than a still one"
    save("plate")
    page.emulate_media(reduced_motion="reduce")
    steps, _ = moves()
    assert len(steps) == 1, f"the floor moves with reduced motion: {steps}"
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate(STUDIO_ON, False)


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
    window_floor(page, api, load, folder)
    lit(page, api, load, folder)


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
        # The checks of the window below are about finished parts; `being_made` turns it on.
        page.context.add_cookies([{"name": "cad-making", "value": "off", "url": base}])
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
            "made": lambda: made(page, api, load, model.parent, errors),
            "being_made": lambda: being_made(page, api, load, base, model.parent, errors),
            "rhythm": lambda: rhythm(page, api, load, base, model.parent, errors),
            "slow": lambda: slow(page, api, load, base, model.parent, errors),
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
