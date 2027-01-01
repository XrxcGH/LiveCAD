// Every new or changed part is made in front of the person: after a build they play one after another, in the order of
// the script, from their steps where the server found them. See docs/protocol.md, Steps.
import * as THREE from 'three';
import { api } from './net.js';
import { basis, frame, vec } from './camera.js';
import { keyCamera } from './nav.js';
import { insertion } from './replay.js';
import { made, secondsOf, stateAt, tracksOf } from './steps.js';
import { changes } from './timeline.js';
import { $, store } from './ui.js';
import { app } from './store.js';

const BEHIND = 10; // seconds: however much was made, it is all shown this long after its build
const GLIDE = 0.9, LIT = 1, STILL = 0.3, UNKNOWN = 2.5; // natural lengths of an item, before any rate
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const AS_BUILT = new THREE.Matrix4();

let queue = null;

export const showingMade = () => store('cad-making') !== 'off';
export const setShowingMade = on => { store('cad-making', on ? 'on' : 'off'); if (!on) finishMaking(); };
export const heldMaking = () => queue && { parts: queue.items.flatMap(i => [...i.parts, ...i.old.values(), ...i.states ?? []]) };

// Everything shows at once. True when something played.
export function finishMaking() {
  if (!queue) return false;
  const { saved, watchdog, next, moved } = queue;
  queue = null;
  clearTimeout(watchdog);
  cancelAnimationFrame(next);
  app.viewer.stage(null);
  app.making = null;
  if (moved && !app.personMoved) app.animate(saved, null, 400);
  app.statusChanged();
  app.viewer.request();
  return true;
}

// The build before this one was still playing: what it had not shown goes on with the next. Ref -> the part as it
// was shown last, or null for a new one.
export function carryMaking() {
  const left = new Map(queue?.items.flatMap(i => i.parts.filter(p => queue.held.has(p.ref)).map(p => [p.ref, i.old.get(p.ref) ?? null])));
  if (queue) queue.moved = false; // the next queue takes the camera from where it is
  finishMaking();
  return left;
}

// Faces of a changed part that the shape before did not have.
function newFaces(part, old) {
  const key = f => `${f.type} ${f.area.toFixed(2)} ${f.center.map(c => c.toFixed(2))}`;
  const had = new Set(old.mesh.faces.map(key));
  return part.mesh.faces.flatMap((f, i) => had.has(key(f)) ? [] : [`${part.ref}#face${i + 1}`]);
}

// One item per made shape, with its copies; bought parts come with the nearest of them.
function itemsOf(parts, old) {
  const items = new Map(), loose = [];
  for (const part of parts) {
    if (!made(part)) { loose.push(part); continue; }
    const before = old.get(part.ref), key = `${part.mesh.hash} ${before?.mesh.hash}`;
    if (!items.has(key)) items.set(key, { lead: part, parts: [] });
    items.get(key).parts.push(part);
  }
  const list = [...items.values()];
  if (!list.length && loose.length) list.push({ lead: loose[0], parts: [] });
  for (const part of loose) {
    let best = null, least = Infinity;
    for (const item of list) {
      const far = item.lead.bbox.distanceToPoint(part.center);
      if (far < least) [best, least] = [item, far];
    }
    best.parts.push(part);
  }
  return list.map(item => ({ ...item, old: new Map(item.parts.flatMap(p => old.get(p.ref) ? [[p.ref, old.get(p.ref)]] : [])) }));
}

// `before`: the model shown until now, or null when this one was just opened. `change`: what the build says it changed.
export function startMaking(model, before, change, left) {
  const old = new Map(left), now = new Map(model.parts.map(p => [p.ref, p]));
  const diff = before ? changes(before, model) : change ?? { added: [...now.keys()], changed: [] };
  for (const ref of diff.added) if (!old.has(ref)) old.set(ref, null);
  for (const ref of diff.changed) if (!old.has(ref)) old.set(ref, before?.byRef.get(ref) ?? null);
  const parts = model.parts.filter(p => old.has(p.ref) && !app.view.hidden.includes(p.ref));
  if (!parts.length || document.hidden || app.past || !showingMade()) return false;
  const items = itemsOf(parts, old);
  queue = { build: model.id, items, at: 0, held: new Set(parts.map(p => p.ref)), deadline: performance.now() + BEHIND * 1000,
    saved: app.heading(), moved: false, steps: {}, asked: 0 };
  // Whatever goes wrong or stops drawing, nothing stays hidden.
  queue.watchdog = setTimeout(finishMaking, BEHIND * 1000 + 2000);
  app.viewer.stage([], queue.held, true);
  queue.next = requestAnimationFrame(step);
  return true;
}

// What is to be seen of the item at hand: its states when its steps are there, false while they are being found.
function prepare(me, item) {
  if (item.states !== undefined) return true;
  const part = item.lead, mesh = part.mesh.hash, was = item.old.get(part.ref);
  const none = () => { item.states = null; };
  if (!made(part) || was?.mesh.hash === mesh) return none(), true;
  const run = app.state.tracing;
  if (run?.build === me.build && run.running && !run.ready.includes(mesh) && Object.values(run.parts).includes(mesh)) return false;
  // Also a part of an earlier build may have them.
  if (!item.asked) {
    item.asked = true;
    api(`steps?b=${me.build}`).then(r => r.json()).then(steps => tracksOf([part], steps)).then(([track]) => {
      if (!track) return none();
      let { states } = track;
      if (was) {
        const from = states.findIndex(s => s.mesh.hash === was.mesh.hash);
        states = from < 0 ? null : states.slice(from);
      }
      item.states = states && states.length > 1 ? states : null;
    }).catch(none);
  }
  return false;
}

// Seconds an item takes at its own pace.
function natural(item, still) {
  if (item.states) return secondsOf(item.states, still) + STILL;
  if (item.states === undefined && made(item.lead)) return UNKNOWN;
  return still ? STILL : item.old.size ? LIT : GLIDE;
}

// Where a part glides in from, k of the way there: along the way it is put in, or from where it was.
function gliding(part, was, model, k) {
  const far = (1 - k) ** 3, matrix = new THREE.Matrix4();
  if (was) {
    const [p, q, s] = [new THREE.Vector3(), new THREE.Quaternion(), new THREE.Vector3()];
    const [p2, q2, s2] = [p.clone(), q.clone(), s.clone()];
    part.world.decompose(p, q, s);
    was.world.decompose(p2, q2, s2);
    matrix.compose(p.lerp(p2, far), q.slerp(q2, far), s);
  } else {
    const reach = model.box.getSize(new THREE.Vector3()).length() * 0.15;
    matrix.makeTranslation(insertion(part.bbox, model.box).multiplyScalar(reach * far)).multiply(part.world);
  }
  return part.inverse.clone().multiply(matrix);
}

// The stage s seconds of its own pace into an item that takes `whole`.
function scene(me, item, s, whole, still) {
  const model = app.viewer.model, shown = [];
  const add = (part, mesh, matrix, flat = false) =>
    shown.push({ part, mesh, matrix, flat, box: mesh.box.clone().applyMatrix4(part.world.clone().multiply(matrix)) });
  let phase = '';
  const lead = item.lead, was = item.old.get(lead.ref);
  for (const part of item.parts) {
    if (!me.held.has(part.ref)) continue;
    const before = item.old.get(part.ref), same = before && before.mesh.hash === part.mesh.hash;
    if (part === lead && item.states) {
      const state = stateAt(item.states, Math.min(s, whole - STILL), still);
      add(part, state.mesh, state.matrix, state.flat);
      phase = before ? '' : state.flat ? 'outline' : item.states[0].flat && state.mesh === item.states[1].mesh ? 'blank' : 'features';
    } else if (same && !still) add(part, part.mesh, gliding(part, before, model, Math.min(1, s / whole)));
    else if (before) {
      // The old shape stays until the new one takes its place.
      if (s < whole / 2) add(before, before.mesh, AS_BUILT);
      else add(part, part.mesh, AS_BUILT);
    } else if (!still && (part.mesh === lead.mesh && item.states ? s > whole - GLIDE : true)) {
      // Copies and bought parts come in as the part that they belong to is finished.
      const long = Math.min(GLIDE, whole);
      if (!item.states || s > whole - long) add(part, part.mesh, gliding(part, null, model, Math.max(0, Math.min(1, (s - whole + long) / long))));
    }
  }
  const name = lead.info.label;
  app.making = was ? `Changing ${name}` : `Making ${name}${phase && `: ${phase}`}`;
  return shown;
}

// Only when the part being made is out of view or very small, and never once the person moved the camera.
function look(me, part) {
  if (app.personMoved) return;
  const cam = app.heading(), { r, u } = basis(cam), target = vec(cam.target), aspect = app.viewer.size[0] / app.viewer.size[1];
  const { min, max } = part.worldBox, low = [Infinity, Infinity], high = [-Infinity, -Infinity];
  for (let i = 0; i < 8; i++) {
    const p = new THREE.Vector3(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z).sub(target);
    [p.dot(r) / (cam.height * aspect / 2), p.dot(u) / (cam.height / 2)].forEach((v, k) => { low[k] = Math.min(low[k], v); high[k] = Math.max(high[k], v); });
  }
  const out = [...low, ...high].some(v => Math.abs(v) > 1), small = Math.max(high[0] - low[0], high[1] - low[1]) < 0.12;
  if (!out && !small) return;
  const size = part.worldBox.getSize(new THREE.Vector3()).length();
  me.moved = true;
  app.settle();
  app.animate(frame(cam, part.worldBox.clone().expandByScalar(size), aspect), null, 300);
}

function step(now) {
  const me = queue;
  try {
    const item = me.items[me.at], still = reduced.matches, { viewer } = app;
    if (!item || viewer.model?.id !== me.build || now > me.deadline) return finishMaking();
    me.next = requestAnimationFrame(step);
    if (!prepare(me, item)) {
      if (app.making !== `Making ${item.lead.info.label}`) {
        app.making = `Making ${item.lead.info.label}`;
        app.statusChanged();
      }
      return;
    }
    if (item.began === undefined) {
      // The rest is shortened as far as the time left asks.
      const rest = me.items.slice(me.at).reduce((sum, i) => sum + natural(i, still), 0);
      item.rate = Math.max(1, rest / Math.max(0.3, (me.deadline - now) / 1000));
      item.whole = natural(item, still);
      item.began = now;
      look(me, item.lead);
    }
    const s = (now - item.began) / 1000 * item.rate, { whole } = item, said = app.making;
    // A changed part lights up where it changed as the new shape takes over.
    const lit = !item.states && item.old.has(item.lead.ref) && item.old.get(item.lead.ref).mesh !== item.lead.mesh;
    const done = s >= whole || lit && s >= whole / 2 && me.held.has(item.lead.ref);
    if (done) {
      const out = item.parts.filter(p => me.held.has(p.ref));
      me.held = new Set(me.held);
      for (const part of out) me.held.delete(part.ref);
      viewer.stage([], me.held, true);
      const was = item.old.get(item.lead.ref);
      if (out.length) viewer.glow(me.lit = was && was.mesh !== item.lead.mesh ? newFaces(item.lead, was) : out.map(p => p.ref), still);
    }
    if (s >= whole) {
      me.at++;
      if (me.at === me.items.length) {
        finishMaking();
        return viewer.glow(me.lit ?? [], still); // it went with the stage
      }
    } else viewer.stage(scene(me, item, s, whole, still), me.held, true);
    if (app.making !== said) app.statusChanged();
  } catch (error) {
    console.error(error);
    finishMaking();
  }
}

// Before every other listener: what the person does shows everything, and only moving the camera does not.
document.addEventListener('pointerdown', e => { if (e.target !== $('gl')) finishMaking(); }, true);
document.addEventListener('keydown', e => {
  if (!queue || ['Tab', 'Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return;
  if (e.key === 'Escape') {
    if (!$('menu').hidden) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    finishMaking();
  } else if (!keyCamera(e.key, e.shiftKey, app.viewer.cam)) finishMaking();
}, true);
document.addEventListener('visibilitychange', () => { if (document.hidden) finishMaking(); });
