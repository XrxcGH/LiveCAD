// The page's state: what the server sends, what the person does, and what follows from both.
import { VIEWS, between, frame, look, orbit, vec, zoom } from './camera.js';
import { createViewer } from './viewer.js';
import { createNav, PRESETS } from './nav.js';
import { api, listen, lookQueue, viewSync } from './net.js';
import { $, say, store, dialogId, closeDialog, syncDialog, placeDialog, setPlacer, initDialog, initMenu } from './ui.js';
import { loadBuild, sweep } from './meshes.js';
import { faceColors, groupsFor, resolve } from './looks.js';
import { splitRef, partRefs } from './refs.js';
import { app } from './store.js';
import { buildTree, updateTree, initTree } from './tree.js';
import { drawDatums } from './datum.js';
import { buildTabs, updateTabs, initTabs } from './tabs.js';
import { badge, initDock, showButton, updateDock } from './dock.js';
import { badge as problems, follow as followFinding, unlight } from './checksui.js';
import { showStress, clearStress } from './stress.js';
import { initPlayback, historyChanged, forgetHistory, heldBuilds } from './playback.js';
import { filmForClaude } from './filmui.js';
import { followRuns, leave, oldRun } from './simulation.js';
import { picture } from './pictures.js';
import * as readout from './readout.js';
import { cutRange, movePart, setSection, dialogPlace } from './tools.js';
import { contextMenu } from './menus.js';
import { TOOLS, initToolbar, updateToolbar } from './toolbar.js';
import { initNavigator } from './cube.js';
import { hover, click, rightClick, forgetClick } from './select.js';
import { grab } from './drag.js';
import { initKeys } from './keys.js';
import { initStatus, renderStatus } from './status.js';
import { heldSteps, stopSteps } from './steps.js';
import { carryMaking, finishMaking, heldMaking, movedFrom, startMaking } from './making.js';

const { view } = app;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');

let serverMeasure = 'null', serverNotes = '', seenState = '', drawnState = '', lost = false;
let atStart = null, modelPath = null, wanted = null, liveModel = null, diff = null, diffId = null, loading = Promise.resolve(), goto = null;
let animation = null;
// What the camera keeps in view when the window or the model changes its size: these refs, all for [], null once
// the person zooms or pans, or Claude aims it.
let follow = [];

const complain = message => say(message, 6000);
const sync = viewSync(complain);
const sendLook = lookQueue(complain);
app.preset = PRESETS[store('cad-mouse')] ? store('cad-mouse') : 'onshape';
const viewer = app.viewer = createViewer($('gl'), () => { cube(viewer.cam); readout.placeOverlays(); },
  (ref, move) => update({ moves: { ...view.moves, [ref]: move } }), offset => setSection({ offset }));
const lookOf = part => resolve(part.info, app.state?.look, app.materials, groupsFor(store('cad-colors'), app.viewer.model));
viewer.lookOf = part => ({ ...lookOf(part), faces: faceColors(part.ref, app.state?.look) });
viewer.cutRange = cutRange;
Object.assign(app, { update, refresh, go, fit, fitted, setCamera, animate, stopAnimation, heading: () => animation?.to ?? viewer.cam, settle: () => animation?.finish(), aimFrom: () => movedFrom() ?? app.heading(), look: lookOf, contextMenu, statusChanged: () => renderStatus(lost) });

initMenu();
initDialog(() => refresh());
setPlacer(dialogPlace);
const cube = initNavigator();
initTree();
initTabs();
initToolbar();
initPlayback();
readout.initGauges(id => TOOLS[id].run());
initStatus();
initDock();

const nav = app.nav = createNav($('gl'), viewer, {
  preset: () => app.preset,
  camera: () => viewer.cam,
  setCamera,
  hover,
  // A click shows all that is still being made. While steps play, a click or a right click only ends them.
  click: (point, add) => { finishMaking(); return stopSteps() || click(point, add); },
  menu: point => { finishMaking(); return stopSteps() || rightClick(point); },
  grab,
});

// ---- Camera ----

const shareCamera = changes => { if (!app.past) sync.send(changes); };

function stopAnimation() {
  if (!animation) return;
  cancelAnimationFrame(animation.frame);
  clearTimeout(animation.timer);
  animation = null;
}

function setCamera(camera) {
  // Orbiting and rolling keep height and target; zoom and pan do not.
  if (camera.height !== viewer.cam.height || camera.target.some((v, i) => v !== viewer.cam.target[i])) follow = null;
  stopAnimation();
  app.aimed = app.personMoved = true; // steps.js and making.js leave the camera there
  view.camera = viewer.cam = camera;
  shareCamera({ camera });
  viewer.request();
}

function animate(to, done, ms = 300) {
  stopAnimation();
  const from = viewer.cam, start = performance.now();
  const finish = () => {
    stopAnimation();
    viewer.cam = to;
    viewer.request();
    done?.();
  };
  if (reduced.matches || document.hidden) return finish();
  const step = now => {
    const t = Math.min(1, (now - start) / ms);
    if (t === 1) return finish();
    viewer.cam = between(from, to, t * t * (3 - 2 * t));
    viewer.request();
    animation.frame = requestAnimationFrame(step);
  };
  // The timer ends the move if the page is hidden part way.
  animation = { to, frame: requestAnimationFrame(step), timer: setTimeout(finish, ms + 200), finish };
}

// A move the person asked for: go there, then share it. `following`: what it frames.
function go(to, following = follow) {
  follow = following;
  app.personMoved = true; // aimed: making.js leaves the camera there
  view.camera = to;
  animate(to, () => shareCamera({ camera: to }));
}

// After a build changed the model's box, frame it again from the same direction.
function refit(was) {
  if (follow?.length !== 0 || goto || nav.busy() || viewer.boxOf([]).equals(was)) return false;
  const to = fitted(animation?.to ?? viewer.cam, []);
  view.camera = to;
  animate(to, () => shareCamera({ camera: to }), 400);
  return true;
}

function fitted(cam, refs) { return frame(cam, viewer.boxOf(refs), viewer.size[0] / viewer.size[1]); }
function fit(refs) { if (viewer.model) go(fitted(viewer.cam, refs), refs); }

// The view changed its size: a panel opened, or the window did.
function resized() {
  stopSteps();
  const shape = viewer.size[0] / viewer.size[1];
  viewer.resize();
  if (viewer.size[0] / viewer.size[1] !== shape && follow && viewer.model && !goto && !nav.busy()) {
    const to = fitted(animation?.to ?? viewer.cam, follow), was = view.camera;
    stopAnimation();
    app.refitted?.(was, to);
    view.camera = viewer.cam = to;
    shareCamera({ camera: viewer.cam });
  }
  if (dialogId()) placeDialog();
}

function runGoto() {
  // A fit for a build whose meshes are still on their way waits for them.
  if (!goto || !viewer.model || (!app.past && liveModel?.id !== app.state.build.shown)) return;
  const request = goto;
  goto = null;
  let cam = movedFrom() ?? viewer.cam;
  if (VIEWS[request.view]) cam = look(cam, ...VIEWS[request.view]);
  if (request.orbit) cam = orbit(cam, ...request.orbit);
  if (request.fit) cam = fitted(cam, request.fit);
  if (request.zoom > 0) cam = zoom(cam, 1 / request.zoom);
  if (request.zoom > 0) follow = null;
  else if (request.fit || VIEWS[request.view]) follow = request.fit ?? [];
  view.camera = cam;
  app.personMoved = true; // aimed by Claude or the person
  animate(cam, () => sync.send({ camera: cam, goto: null }));
}

// ---- Changes from here and from the server ----

function update(changes) {
  if ('selection' in changes) readout.clearMeasure();
  Object.assign(view, changes);
  // An old build's selection and view stay on this page.
  if (!app.past) sync.send(changes);
  if ('compare' in changes) loadDiff();
  refresh();
}

let lastRev = 0;
function onState(next) {
  if (next.rev < lastRev) { sync.reset(); forgetHistory(); wanted = modelPath = liveModel = null; }
  lastRev = next.rev;
  const first = !app.state, rebuilt = app.state && next.build.shown !== app.state.build.shown;
  app.state = next;
  if (first) atStart = next.build.shown; // what was there when the page opened was not made in front of it
  const changes = sync.external(next.view);
  // Before the camera is applied: a new build, or a view that someone else changed, ends the steps.
  if (rebuilt || Object.keys(changes).length) stopSteps();
  if (first) oldRun(next.simulation);
  const { camera, goto: target, ...rest } = changes;
  const moved = camera || target;

  if (nav.busy() && moved) shareCamera({ camera: viewer.cam, goto: null });
  else {
    if (target) goto = target;
    // Claude aimed the camera: leave it where it was put.
    if (camera && next.view.by === 'claude' && !first) {
      follow = null;
      app.personMoved = true;
    }
    if (camera) {
      view.camera = camera;
      if (first || !viewer.model) { stopAnimation(); viewer.cam = camera; }
      else animate(camera);
    } else if (camera === null) view.camera = null;
  }
  if ('selection' in rest) readout.clearMeasure();
  if ('pose' in rest) leave(); // a simulation on screen would hide it
  Object.assign(view, rest);

  const measure = JSON.stringify(next.measure);
  if (measure !== serverMeasure) { serverMeasure = measure; if (!first) readout.showMeasure(next.measure); }
  if (!first && !rebuilt && next.view.by === 'claude' && (moved || Object.keys(rest).length)) {
    say(moved ? 'Claude moved the view' : 'Claude changed the view');
  }

  if (rebuilt) { readout.clearMeasure(); forgetClick(); diffId = diff = null; viewer.setDiff(null); }
  if (first) app.loadMaterials();
  loadModel();
  loadDiff();
  const notes = JSON.stringify(next.notes);
  if (notes !== serverNotes) { serverNotes = notes; readout.buildPins(); }
  historyChanged(next);
  // Our own camera comes back ten times a second while it moves; nothing else needs work then.
  const { rev, pages, tracing, view: { camera: _, goto: __, by, ...shared }, ...others } = next, seen = JSON.stringify([shared, others]);
  if (seen !== seenState || Object.keys(rest).length) {
    seenState = seen;
    // Most messages tell of work under way: the picture is drawn again only for what shows in it.
    const picture = JSON.stringify([shared, next.look, next.build.shown, next.build.previous, next.mass?.center]);
    refresh(picture !== drawnState || Object.keys(rest).length > 0);
    drawnState = picture;
  }
  if (!nav.busy()) runGoto();
}

// Meshes no longer drawn anywhere are freed; an open timeline keeps what it has fetched.
app.sweep = () => sweep([liveModel, diff, heldSteps(), heldMaking(), ...heldBuilds()]);

function show(model) {
  viewer.setModel(model);
  viewer.apply(view);
  listParts();
}
function listParts() { buildTree(); drawDatums(); buildTabs(); readout.buildPins(); }

function loadModel() {
  const { shown } = app.state.build;
  if (shown === wanted) return;
  wanted = shown;
  if (shown == null) { liveModel = null; finishMaking(); if (!app.past) show(null); return; }
  loading = loadBuild('model', shown).then(model => {
    if (wanted !== shown) return;
    const path = app.state.model?.path ?? null;
    const opened = modelPath !== null && path !== modelPath;
    const before = opened ? null : liveModel;
    const first = !liveModel;
    modelPath = path;
    liveModel = model;
    if (app.past) return;
    // These keep what was there before them, which was of the other model.
    if (opened && ['section', 'explode', 'compare', 'move'].includes(dialogId())) closeDialog(true);
    leave();
    stopSteps(); // it hides the parts that the box is of
    const left = carryMaking();
    if (opened) [left.parts, left.camera] = [new Map(), null]; // of another file
    const was = viewer.boxOf([]);
    show(model);
    app.sweep();
    if (opened) viewer.cutFloor();
    if (opened || !view.camera) frameNew();
    else if (first) {
      // The page was reopened, maybe in another shape: follow if the camera it finds still frames the whole model.
      const fit = fitted(view.camera, []), least = frame(view.camera, viewer.boxOf([]), Infinity).height;
      follow = view.camera.height > least * 0.95 && vec(view.camera.target).distanceTo(vec(fit.target)) < fit.height * 0.05 ? [] : null;
      if (follow && !goto) { view.camera = viewer.cam = fit; shareCamera({ camera: fit }); }
    } else if (refit(was)) left.camera = null; // it frames all again
    refresh();
    const change = app.state.build.change;
    const making = shown !== atStart && startMaking(model, before, change, left);
    if (!making && before && change) viewer.glow([...change.changed, ...change.added], reduced.matches);
    runGoto();
  }).catch(error => {
    wanted = null;
    complain(`Could not load the model: ${error.message}`);
  });
}

// A model without a camera yet: all of it, from the isometric corner.
function frameNew() {
  follow = [];
  app.personMoved = false;
  stopAnimation();
  viewer.cam = fitted(look(viewer.cam, ...VIEWS.iso), []);
  view.camera = viewer.cam;
  sync.send({ camera: viewer.cam });
}

// The added and removed bodies, fetched when the comparison is first shown.
function loadDiff() {
  const { shown, previous } = app.state?.build ?? {};
  if (app.past || !(view.compare > 0) || shown == null || previous == null || diffId === shown) return;
  diffId = shown;
  const fetching = loadBuild('diff', shown).then(model => {
    if (diffId !== shown) return;
    diff = model;
    viewer.setDiff(model);
    refresh();
  }).catch(error => {
    diffId = null;
    complain(`Could not compare: ${error.message}`);
  });
  loading = Promise.all([loading, fetching]);
}

// Playback: an old build on screen, and back. playback.js drives the drawing.
app.enterPast = () => {
  finishMaking();
  unlight();
  closeDialog(true);
  readout.clearMeasure();
  view.compare = 0;
  app.past = {};
  refresh();
};
app.pastView = () => ({ ...view, compare: 0, moves: {} });
app.pastShown = () => { listParts(); refresh(); };
app.showLive = () => {
  const { camera, goto: _, by, ...rest } = { ...app.state.view, ...sync.waiting() };
  Object.assign(view, rest);
  readout.clearMeasure();
  viewer.effects = null;
  show(liveModel);
  app.sweep();
  loadDiff();
  // Another file may have been opened meanwhile. If not, the camera may have moved while looking back.
  if (!app.state.view.camera) frameNew();
  else sync.send({ camera: viewer.cam });
  refresh();
};

app.showRefs = refs => {
  const known = refs.filter(r => viewer.model?.byRef.has(splitRef(r).part));
  if (!known.length) return say('Those parts are not in the model now.');
  update({ selection: known, hidden: view.hidden.filter(r => !partRefs(known).includes(r)) });
  fit(partRefs(known));
};

let materialsLoading = null;
app.loadMaterials = () => materialsLoading ??= api('materials').then(r => r.json()).then(list => {
  app.materials = new Map(list.map(m => [m.name, m]));
  refresh();
}).catch(() => { materialsLoading = null; });

app.setLook = body => { if (!app.past) sendLook(body); };

// The part in the colors of its stress, once the shown build and its result are here.
let stressed = null;
function drawStress() {
  const { build, checks } = app.state ?? {};
  const entry = view.stress && !app.past && liveModel?.id === build?.shown && checks?.build === build.shown
    && checks.strength.find(s => s.field && s.refs.includes(view.stress));
  const now = entry ? entry.field : null;
  if (now === stressed) return;
  stressed = now;
  if (!entry) return clearStress(viewer);
  showStress(viewer, entry.refs, entry).catch(error => {
    stressed = null;
    complain(error.message);
    unlight();  // what the finding changed is put back
    if (view.stress) update({ stress: null });
  });
}

function refresh(draw = true) {
  viewer.gizmoRef = dialogId() === 'move' && viewer.model?.byRef.has(movePart()) ? movePart() : null;
  viewer.outlineOnly = ['appearance', 'material', 'transparent'].includes(dialogId());
  drawStress();
  followRuns(app.state?.simulation, liveModel?.id);
  if (draw) viewer.apply(app.past ? app.pastView() : view);
  syncDialog();
  if (draw) viewer.center(app.center && !app.past ? app.state?.mass?.center ?? null : null);
  readout.renderReadout();
  renderStatus(lost);
  updateToolbar();
  updateTree();
  updateTabs();
  followFinding();
  updateDock();
  badge('checks', problems(app.state));
  showButton('motion', viewer.model?.joints.size > 0 || !!app.state?.simulation);
}

app.themeChanged = () => { applyTheme(); viewer.theme(); drawDatums(); };
app.unitsChanged = () => { closeDialog(true); refresh(); };

// ---- Pictures ----

async function shot({ id, width, height, scene }) {
  await loading.catch(() => {});
  if (scene) {
    const canvas = await picture({ width, height, scene });
    return api(`shot/${encodeURIComponent(id)}`, new Uint8Array(await (await new Promise(done => canvas.toBlob(done))).arrayBuffer()), 'image/png');
  }
  runGoto();
  animation?.finish();
  // Claude's picture is of the current model, also while the person looks at an old build.
  const past = app.past && { model: viewer.model, effects: viewer.effects, cam: viewer.cam };
  // Nor of the steps that play: all parts, as the server has the view.
  const played = !past && viewer.staged(), cam = viewer.cam;
  if (past) {
    viewer.setModel(liveModel);
    viewer.effects = null;
  }
  if (played) viewer.stage(null);
  if (past || played) {
    // A camera that is on its way to the server counts: after a build it may still be reframing.
    const current = { ...app.state.view, ...sync.waiting() };
    viewer.cam = current.camera ?? fitted(look(viewer.cam, ...VIEWS.iso), []);
    viewer.apply({ ...view, ...current });
    readout.buildPins();
  }
  const url = viewer.shot(width, height, ctx => readout.paintOverlays(ctx, [width, height]));
  if (past) {
    viewer.setModel(past.model);
    viewer.effects = past.effects;
    viewer.cam = past.cam;
    refresh();
    readout.buildPins();
  }
  if (played) {
    viewer.cam = cam;
    viewer.stage(played.items, played.keep, played.held);
    refresh();
  }
  const png = Uint8Array.from(atob(url.slice(url.indexOf(',') + 1)), c => c.charCodeAt(0));
  await api(`shot/${encodeURIComponent(id)}`, png, 'image/png');
}

// ---- Page events ----

initKeys();
// The browser's own menu would cover ours.
addEventListener('contextmenu', e => { if (!e.target.closest('input, textarea')) e.preventDefault(); });
// A goto that arrived mid-drag runs when the hand lets go.
addEventListener('pointerup', () => setTimeout(runGoto));

new ResizeObserver(resized).observe($('viewport'));
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', app.themeChanged);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopSteps();
  viewer.request();
});

buildTree();
buildTabs();
renderStatus(lost);
listen({
  state: onState,
  film: data => filmForClaude(data).catch(error => complain(`Film failed: ${error.message}`)),
  shot: data => shot(data).catch(error => complain(`Picture failed: ${error.message}`)),
  lost: on => { lost = on; renderStatus(lost); },
});
