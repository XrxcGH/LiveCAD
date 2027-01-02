// Every new or changed part is made in front of the person: after a build they play one after another, in the order of
// the script, from their steps where the server found them. See docs/protocol.md, Steps.
import * as THREE from 'three';
import { api } from './net.js';
import { basis, frame, vec } from './camera.js';
import { keyCamera } from './nav.js';
import { fitOf, offsetAt, unknown } from './fitting.js';
import { inWaves, paced } from './order.js';
import { made, secondsOf, stateAt, statesSince, tracksOf, newFacesOf, sameShape } from './steps.js';
import { changes } from './timeline.js';
import { $, store } from './ui.js';
import { app } from './store.js';

const BEHIND = 10; // seconds: however much was made, it is all shown this long after its build
const LATE = 30; // seconds: unless its steps are still being searched, as they are while saves keep coming
const GHOST = 3; // seconds: a new part that is not made by then stands as a quiet ghost, so that nothing is missing
const ORDER = LATE - BEHIND; // seconds: the most that parts wait for their order, which leaves the time to play them in
const GLIDE = 0.9, LIT = 1, STILL = 0.3, UNKNOWN = 2.5; // natural lengths of an item, before any rate
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const AS_BUILT = new THREE.Matrix4();

let queue = null;

export const showingMade = () => store('cad-making') !== 'off';
export const setShowingMade = on => { store('cad-making', on ? 'on' : 'off'); if (!on) finishMaking(); };
// Where the view was before it moved in: someone who aims it now starts from there.
export const movedFrom = () => queue?.moved && !app.personMoved ? queue.saved : null;
export const heldMaking = () => queue && { parts: queue.items.flatMap(i => [...i.parts, ...i.old.values(), ...i.states ?? []]) };

// Everything shows at once. True when something played. `keep`: what it fetched is about to be used again.
export function finishMaking(keep) {
  if (!queue) return false;
  const { saved, watchdog, next, moved, items, pace } = queue;
  queue = null;
  clearTimeout(watchdog);
  cancelAnimationFrame(next);
  app.viewer.stage(null);
  app.making = null;
  app.makingPhase = '';
  if (moved && !app.personMoved) app.animate(saved, null, 400);
  app.statusChanged();
  app.viewer.request();
  if (keep !== true) app.sweep(); // the meshes of the steps
  console.debug('cad-making', JSON.stringify({ items: items.length, ...pace, programs: app.viewer.programs() - pace.programs }));
  return true;
}

// The build before this one was still playing: what it had not shown goes on with the next, with its time and as far
// as it came. Answers { parts: ref -> that, camera: where the view was before it moved in, or null }.
export function carryMaking() {
  const me = queue, parts = new Map();
  for (const item of me?.items ?? []) {
    const done = item.at ?? item.from; // under way if there is one: as far as it was seen to come, not as far as the clock says
    for (const part of item.parts) {
      if (me.held.has(part.ref)) parts.set(part.ref, { old: item.old.get(part.ref) ?? null, mesh: part.mesh.hash, deadline: item.deadline, fit: item.fit, last: item.last, born: item.born, states: done === undefined ? item.states ?? undefined : item.states, done }); // not found yet: asked again
    }
  }
  const camera = me?.moved && !app.personMoved ? me.saved : null;
  if (me) me.moved = false; // the next queue takes it from here
  finishMaking(true);
  return { parts, camera };
}

const entry = (part, mesh, matrix, flat = false, opacity = 1) =>
  ({ part, mesh, matrix, flat, opacity, box: mesh.box.clone().applyMatrix4(part.world.clone().multiply(matrix)) });

const away = item => performance.now() - item.born > GHOST * 1000;
const ghost = part => ({ ...entry(part, part.mesh, AS_BUILT), quiet: true });
// Until its turn a changed part keeps its old shape, and a new one that has been away for a while stands as a ghost.
const waiting = (me, items) => items.flatMap(i => i.parts.filter(p => me.held.has(p.ref)).flatMap(p => {
  const old = i.old.get(p.ref);
  return old ? [entry(old, old.mesh, AS_BUILT)] : away(i) ? [ghost(p)] : [];
}));

// What the person or Claude hides leaves the stage at once.
const draw = (me, shown) => app.viewer.stage(shown.filter(i => !app.view.hidden.includes(i.part.ref)), me.held, true);

// Faces of a changed part that the shape before did not have.
const newFaces = (part, old) => newFacesOf(part.mesh, old.mesh).map(i => `${part.ref}#face${i + 1}`);

// One item per made shape, with its copies; bought parts come with the nearest of them. Parts that were carried over
// from the build before have items of their own, and what was under way is not joined by what had not begun: nothing
// starts where another part is, or goes by a way in that was found without it.
function itemsOf(parts, old, carried) {
  const items = new Map(), loose = [], stage = ref => carried.has(ref) ? `${carried.get(ref).done}` : '';
  for (const part of parts) {
    if (!made(part)) { loose.push(part); continue; }
    const before = old.get(part.ref), key = `${part.mesh.hash} ${before?.mesh.hash} ${stage(part.ref)}`;
    if (!items.has(key)) items.set(key, { lead: part, parts: [] });
    items.get(key).parts.push(part);
  }
  const list = [...items.values()];
  for (const part of loose) {
    let best = null, least = Infinity;
    for (const item of list) {
      const far = item.lead.bbox.distanceToPoint(part.center);
      if (far < least && stage(item.lead.ref) === stage(part.ref)) [best, least] = [item, far];
    }
    if (!best) list.push(best = { lead: part, parts: [] });
    best.parts.push(part);
  }
  return list.map(item => ({ ...item, old: new Map(item.parts.flatMap(p => old.get(p.ref) ? [[p.ref, old.get(p.ref)]] : [])) }));
}

// `before`: the model shown until now, or null when this one was just opened. `change`: what the build says it changed.
export function startMaking(model, before, change, left) {
  const now = new Map(model.parts.map(p => [p.ref, p]));
  const diff = before ? changes(before, model) : change ?? { added: [...now.keys()], changed: [] };
  // What was under way goes on under the name that it has now.
  const under = new Map(left.parts), names = diff.was ?? new Map();
  for (const name of [...names.keys(), ...names.values()]) left.parts.delete(name);
  for (const [ref, name] of names) if (under.has(name)) left.parts.set(ref, under.get(name));
  const old = new Map([...left.parts].map(([ref, was]) => [ref, was.old]));
  for (const ref of diff.added) if (!old.has(ref)) old.set(ref, null);
  for (const ref of diff.changed) if (!old.has(ref)) old.set(ref, before?.byRef.get(ref) ?? null);
  // A part that only moved, or was only written anew, needs no making: it is at its place at once.
  const same = p => old.get(p.ref) && sameShape(old.get(p.ref).mesh, p.mesh);
  const parts = model.parts.filter(p => old.has(p.ref) && !same(p) && !app.view.hidden.includes(p.ref));
  if (!parts.length || document.hidden || app.past || !showingMade()) {
    if (left.camera) app.animate(left.camera, null, 400);
    return false;
  }
  const items = itemsOf(parts, old, left.parts), at = performance.now();
  for (const item of items) {
    // A carried part keeps its first deadline, and its progress while its shape is the same.
    item.deadline = Math.min(at + BEHIND * 1000, ...item.parts.flatMap(p => left.parts.get(p.ref)?.deadline ?? []));
    item.last = Math.min(at + LATE * 1000, ...item.parts.flatMap(p => left.parts.get(p.ref)?.last ?? []));
    item.born = Math.min(at, ...item.parts.flatMap(p => left.parts.get(p.ref)?.born ?? []));
    const was = left.parts.get(item.lead.ref);
    if (was?.mesh === item.lead.mesh.hash) [item.states, item.from] = [was.states, was.done];
    if (item.from !== undefined) item.fit = was.fit; // it goes on the way that it was going
  }
  // What was under way plays on, before all that has not begun.
  items.sort((a, b) => (b.from !== undefined) - (a.from !== undefined) || a.deadline - b.deadline);
  const arriving = parts.filter(p => !old.get(p.ref));
  queue = { build: model.id, items, at: 0, held: new Set(parts.map(p => p.ref)), saved: left.camera ?? app.heading(), moved: !!left.camera, framed: null, size: 0,
    // The ways that new parts go in also say in which order. One or two parts that are made in place need no order.
    fit: reduced.matches ? unknown() : fitOf(model, arriving.map(p => p.ref), true), born: Math.min(...items.map(i => i.born)),
    needed: arriving.length > 2 || arriving.some(p => !made(p)),
    pace: { frames: 0, longest: 0, stops: [], programs: app.viewer.programs() } };
  // Whatever goes wrong or stops drawing, nothing stays hidden.
  queue.watchdog = setTimeout(finishMaking, Math.max(at, ...items.map(i => i.last)) - at + 12_000);
  step(at); // at once: what was under way does not go for a frame
  return true;
}

// One answer for the build, shared, and asked again only when a mesh is not in it.
function stepsFor(me, mesh) {
  const ask = () => {
    const asking = me.asking = api(`steps?b=${me.build}`).then(r => r.json());
    asking.catch(() => { if (me.asking === asking) me.asking = null; }); // the next part asks for itself
    return asking;
  };
  const first = me.asking ?? ask();
  // An answer that was on its way may be older than this mesh.
  return first.then(steps => steps[mesh] ? steps : me.asking === first ? ask() : me.asking);
}

// Is this mesh still to be searched? One set for each word of the server: there can be thousands.
let told = null, owed = new Set();
function owes(run, mesh) {
  if (run !== told) {
    const ready = new Set(run.ready);
    [told, owed] = [run, new Set(Object.values(run.parts).filter(m => !ready.has(m)))];
  }
  return owed.has(mesh);
}

// Whether the server may still have steps to tell of. A save ends the search and the next build goes on with it: until
// that one is here, the part waits.
function searching(me, mesh) {
  const { build, tracing: run } = app.state;
  return build.shown !== me.build || run?.build === me.build && (run.running || build.status === 'building') && owes(run, mesh);
}

// What is to be seen of an item: its states when its steps are there, false while they are being found.
function prepare(me, item) {
  if (item.states !== undefined) return true;
  const part = item.lead, mesh = part.mesh.hash, was = item.old.get(part.ref);
  const none = () => { if (item.states === undefined) item.states = null; };
  if (!made(part) || was?.mesh.hash === mesh) return none(), true;
  if (searching(me, mesh)) return false;
  // Also a part of an earlier build may have them.
  if (!item.asked) {
    item.asked = true;
    stepsFor(me, mesh).then(steps => tracksOf([part], steps)).then(([track]) => {
      // An answer from before a save ended the search is not the last word.
      if (item.states !== undefined) return; // it was given up, and glides: an answer this late does not restart it
      if (!track) return searching(me, mesh) ? item.asked = false : none();
      const states = statesSince(track.states, part, was);
      item.states = states && states.length > 1 ? states : null;
    }).catch(none);
  }
  return false;
}

// Seconds an item takes at its own pace.
function natural(item, still) {
  if (item.states) return secondsOf(item.states, still) + STILL;
  if (item.states === undefined && made(item.lead)) return UNKNOWN;
  return still ? STILL : item.old.has(item.lead.ref) ? LIT : GLIDE;
}

// Where a new part glides in from, k of the way there: along the way it is put in.
function gliding(part, fit, k) {
  // the way is found in the axes of the part as built: it turns with what the part is on
  const offset = new THREE.Vector3(...offsetAt(fit, part.ref, (1 - k) ** 3)).applyMatrix3(new THREE.Matrix3().setFromMatrix4(part.pose));
  const matrix = new THREE.Matrix4().makeTranslation(offset);
  return part.inverse.clone().multiply(matrix.multiply(part.world));
}

// The order of what has not begun: by waves, as far as `fit` knows them, and in any case a changed shape before what is
// new. What was under way stays in front.
function order(me, fit, now) {
  const start = me.at + me.size, coming = me.items.slice(start);
  const rest = inWaves(coming.filter(i => i.from === undefined), fit);
  // what has waited for its order gets its time from now
  if (me.waited) for (const item of rest) item.deadline = Math.max(item.deadline, now + BEHIND * 1000);
  me.items = [...me.items.slice(0, start), ...coming.filter(i => i.from !== undefined), ...rest];
  me.ordered = fit;
  me.until ??= now + BEHIND * 1000;
}

// The line: what is made, and the stage of it, which is not read out.
function say(line, phase = '') {
  if (app.making === line && app.makingPhase === phase) return;
  [app.making, app.makingPhase] = [line, phase];
  app.statusChanged();
}

// The stage s seconds of its own pace into an item that takes `whole`.
function scene(me, item, s, whole, still) {
  const shown = [];
  const add = (...what) => shown.push(entry(...what));
  let phase = '';
  const lead = item.lead, was = item.old.get(lead.ref);
  for (const part of item.parts) {
    if (!me.held.has(part.ref)) continue;
    const before = item.old.get(part.ref);
    if (part === lead && item.states) {
      const state = stateAt(item.states, Math.min(s, whole - STILL), still);
      add(part, state.mesh, state.matrix, state.flat);
      phase = before ? '' : state.flat ? 'outline' : item.states[0].flat && state.mesh === item.states[1].mesh ? 'blank' : 'features';
    } else if (before) {
      // The old shape stays until the new one takes its place.
      if (s < whole / 2) add(before, before.mesh, AS_BUILT);
      else add(part, part.mesh, AS_BUILT);
    } else if (!still) {
      // Copies and bought parts come in as the part that they belong to is finished, for as long as one glide takes
      // however fast that part is made.
      const long = Math.min(GLIDE * item.rate, whole);
      const k = Math.max(0, Math.min(1, (s - whole + long) / long));
      // one without a free way only fades in, at its place, from the ghost that may have stood there
      const opacity = item.fit.paths[part.ref]?.legs.length ? 1 : away(item) ? Math.max(k, 0.14) : k;
      if (!item.states || s > whole - long) {
        add(part, part.mesh, gliding(part, item.fit, k), false, opacity);
        shown.at(-1).box = part.worldBox.clone(); // the floor and the view count it where it comes to rest
      }
    }
    // A copy that waits for the end of its part does not go away again.
    if (!before && away(item) && !shown.some(i => i.part === part)) shown.push(ghost(part));
  }
  return { shown, phase: was ? '' : phase };
}

// Only when what is being made is out of view or very small, and never once the person moved the camera.
function look(me, box) {
  if (app.personMoved) return;
  const cam = app.heading(), { r, u } = basis(cam), target = vec(cam.target), aspect = app.viewer.size[0] / app.viewer.size[1];
  const { min, max } = box, low = [Infinity, Infinity], high = [-Infinity, -Infinity];
  for (let i = 0; i < 8; i++) {
    const p = new THREE.Vector3(i & 1 ? max.x : min.x, i & 2 ? max.y : min.y, i & 4 ? max.z : min.z).sub(target);
    [p.dot(r) / (cam.height * aspect / 2), p.dot(u) / (cam.height / 2)].forEach((v, k) => { low[k] = Math.min(low[k], v); high[k] = Math.max(high[k], v); });
  }
  const out = [...low, ...high].some(v => Math.abs(v) > 1), small = Math.max(high[0] - low[0], high[1] - low[1]) < 0.12;
  if (!out && !small) return;
  const size = box.getSize(new THREE.Vector3()).length();
  me.moved = true;
  app.settle();
  app.animate(frame(cam, box.clone().expandByScalar(size), aspect), null, 300);
}

// What the line says of an item, and of how many more are made at the same time.
function tell(item, more = 0, phase = '') {
  const verb = item.old.has(item.lead.ref) ? 'Changing' : made(item.lead) ? 'Making' : 'Adding';
  say(`${verb} ${item.lead.info.label}${more ? ` and ${more} more` : ''}`, more ? '' : phase);
}

// The items that play next: one, or as many at once as it takes for none to run out of time.
function begin(me, rest, now, still) {
  let sum = 0, need = 0;
  for (const item of rest) {
    sum += Math.max(0, natural(item, still) - (item.from ?? 0));
    need = Math.max(need, sum / Math.max(0.3, (item.deadline - now) / 1000 - 0.5));
  }
  const many = Math.max(1, Math.ceil(need)), { wave } = rest[0];
  let rate = Math.max(1, need * Math.ceil(rest.length / many) / rest.length), least = 0, size = 1;
  // A wave is together, and no more than it. Without waves: as many as the time asks for, and none that still waits for
  // its order beside what was under way: it would have no way in yet.
  while (size < rest.length && rest[size].wave === wave && (wave !== undefined || me.ordered && size < many || rest[size].from !== undefined)
    && prepare(me, rest[size])) size++;
  if (wave !== undefined) ({ rate, least } = paced(rest, now, (me.until - now) / 1000, item => natural(item, still)));
  const batch = rest.slice(0, size);
  for (const item of batch) {
    item.rate = rate;
    item.fit ??= me.ordered ?? unknown(); // an answer that comes later moves nothing that has begun
    item.whole = Math.max(least, natural(item, still));
    item.began = now - (item.from ?? 0) / rate * 1000;
  }
  // One view for a whole wave, or for all that is left without waves: it does not go in and out between its parts.
  if (me.framed !== wave) {
    me.framed = wave;
    const box = new THREE.Box3();
    for (const item of rest) if (item.wave === wave) for (const part of item.parts) box.union(part.worldBox);
    look(me, box);
  }
  return size;
}

// How smoothly it plays, for the console at its end: the stops are [ms, of which drawing, what was showing].
function timed(me, now) {
  const { pace } = me, gap = Math.round(now - (me.before ?? now));
  me.before = now;
  pace.frames++;
  pace.longest = Math.max(pace.longest, gap);
  if (gap > 100 && pace.stops.length < 50) pace.stops.push([gap, Math.round(app.viewer.frameMs), app.making || '']);
}

function step(now) {
  const me = queue;
  try {
    const still = reduced.matches, { viewer } = app;
    if (viewer.model?.id !== me.build) return finishMaking();
    timed(me, now);
    // Ahead of their turns, so that none waits for its meshes. What is still searched for gets time to be played, and
    // when that time runs out it glides in: nothing appears without having moved.
    for (const item of me.items.slice(me.at)) {
      if (prepare(me, item)) continue;
      if (now < item.last) item.deadline = Math.max(item.deadline, Math.min(item.last, now + 3000));
      else [item.states, item.deadline] = [null, now + 3000];
    }
    if (me.fit.done && me.ordered !== me.fit) order(me, me.fit, now);
    else if (!me.ordered && (!me.needed || now - me.born > ORDER * 1000)) order(me, unknown(), now);
    const rest = me.items.slice(me.at);
    if (!rest.length) return finishMaking();
    me.next = requestAnimationFrame(step);
    if (!me.size) {
      // What was under way plays on; all else waits for its order, while the search for it runs.
      if (!me.ordered && rest[0].from === undefined) {
        me.waited = true;
        // not said for an answer that is about to come
        if (now - me.born < 1000) tell(rest[0]);
        else say('Working out the order of assembly');
        return draw(me, waiting(me, rest));
      }
      // none of a later wave goes before this one
      const next = rest.findIndex(item => item.wave === rest[0].wave && prepare(me, item));
      if (next < 0) {
        tell(rest[0]);
        return draw(me, waiting(me, rest));
      }
      // One whose steps are there does not wait behind one that is still searched.
      rest.unshift(...rest.splice(next, 1));
      me.items.splice(me.at, rest.length, ...rest);
      me.size = begin(me, rest, now, still);
    }
    const batch = rest.slice(0, me.size), shown = [], lit = [];
    let open = null, more = -1, phase = '';
    for (const item of batch) {
      if (item.done) continue;
      // No frame goes further than half a glide: however long the page was busy, every part is seen to move.
      const seenAt = item.at ?? item.from ?? 0; // it does not go back, and not further than half a glide
      const s = Math.max(seenAt, Math.min((now - item.began) / 1000 * item.rate, seenAt + GLIDE / 2 * item.rate)), { whole } = item, was = item.old.get(item.lead.ref);
      // A changed part lights up where it changed as the new shape takes over.
      const swapped = !item.states && was && s >= whole / 2 && me.held.has(item.lead.ref);
      if (s >= whole || swapped) {
        const out = item.parts.filter(p => me.held.has(p.ref));
        me.held = without(me.held, out);
        if (out.length) lit.push(...was ? newFaces(item.lead, was) : out.map(p => p.ref));
      }
      if (s >= whole) {
        item.done = true;
        continue;
      }
      item.at = s;
      const seen = scene(me, item, s, whole, still);
      shown.push(...seen.shown);
      more++;
      if (!open) [open, phase] = [item, seen.phase];
    }
    if (batch.every(item => item.done)) [me.at, me.size] = [me.at + me.size, 0];
    draw(me, [...shown, ...waiting(me, me.items.slice(me.at + me.size))]);
    if (lit.length) viewer.glow(me.lit = lit, still);
    if (open) tell(open, more, phase);
    if (me.at === me.items.length) {
      finishMaking();
      viewer.glow(me.lit ?? [], still); // it went with the stage
    }
  } catch (error) {
    console.error(error);
    finishMaking();
  }
}

// A new set each time: the viewer tells by it that what shows changed.
const without = (held, parts) => { const left = new Set(held); for (const part of parts) left.delete(part.ref); return left; };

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
