// How a part was made, played in the window: the outline of its sketch, the blank it grows to, then its features.
// See docs/protocol.md, Steps.
import * as THREE from 'three';
import { api } from './net.js';
import { fetchMesh } from './meshes.js';
import { frame } from './camera.js';
import { keyCamera } from './nav.js';
import { $, say, dialogId } from './ui.js';
import { nameOf } from './refs.js';
import { finishMaking } from './making.js';
import { app } from './store.js';

const MOST = 12, OUTLINE = 0.7, GROW = 0.5, EACH = 0.7, STILL = 1.2;
const AS_BUILT = new THREE.Matrix4();
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const wait = ms => new Promise(done => setTimeout(done, ms));

export const made = part => !!part && !['bought', 'wire'].includes(part.info.process);
const largest = (a, b) => b.info.volume - a.info.volume;

// The 12 largest of these parts that have steps, each with its states, the finished part last, and the box round them.
export async function tracksOf(parts, steps) {
  const chosen = parts.filter(p => steps[p.mesh.hash]).sort(largest).slice(0, MOST);
  return Promise.all(chosen.map(async part => {
    const states = await Promise.all(steps[part.mesh.hash].map(async ({ mesh, matrix }) => {
      const to = matrix ? new THREE.Matrix4().fromArray(matrix) : AS_BUILT;
      // A matrix that presses a mesh flat stands for the outline of the sketch.
      return { mesh: await fetchMesh(mesh), matrix: to, flat: Math.abs(to.determinant()) < 1e-6 };
    }));
    states.push({ mesh: part.mesh, matrix: AS_BUILT, flat: false });
    const box = new THREE.Box3();
    for (const state of states) box.union(state.mesh.box.clone().applyMatrix4(state.matrix));
    return { part, states, box };
  }));
}

// `at`: a matrix that takes the face to where the ones it is compared with are.
function faceKey(f, at) {
  const center = at ? new THREE.Vector3(...f.center).applyMatrix4(at).toArray() : f.center;
  return `${f.type} ${f.area.toFixed(2)} ${center.map(c => Math.round(c * 100))}`; // -0 reads as 0
}
// The numbers (from 0) of the faces of a mesh that another one does not have.
export function newFacesOf(mesh, old, at) {
  const had = new Set(old.faces.map(f => faceKey(f)));
  return mesh.faces.flatMap((f, i) => had.has(faceKey(f, at)) ? [] : [i]);
}
// The same shape, whether or not it is written the same: a state of a part, or a kept part that was made again, has
// another hash.
export const sameShape = (a, b, at) => !at && a.hash === b.hash || a.faces.length === b.faces.length && !newFacesOf(a, b, at).length;

// A changed part starts from what was there, when that is one of its states; null when it is not.
export function statesSince(states, part, old) {
  // A state stands where its matrix puts it, so the two are compared where they are in the model. The outline that a
  // blank grows out of is its own mesh pressed flat: no part was ever that.
  const back = old && old.base.clone().invert().multiply(part.base); // as built: not as the view has them apart
  const from = old ? states.findIndex(s => !s.flat && sameShape(s.mesh, old.mesh, back.clone().multiply(s.matrix))) : 0;
  return from < 0 ? null : states.slice(from);
}

// `still`: for reduced motion, each state is a cut of its own, and nothing grows.
export const secondsOf = (states, still) => {
  const steps = states.length - 1;
  return still ? STILL * steps : states[0].flat ? OUTLINE + GROW + EACH * (steps - 1) : EACH * steps;
};
export const lengthOf = (tracks, still) => Math.max(0, ...tracks.map(t => secondsOf(t.states, still)));

export function stateAt(states, s, still) {
  const at = i => states[Math.min(states.length - 1, i)];
  if (still) return at(Math.floor(s / STILL + 1e-9));
  if (!states[0].flat) return at(Math.floor(s / EACH + 1e-9));
  if (s < OUTLINE) return states[0];
  if (s >= OUTLINE + GROW - 1e-9) return at(1 + Math.floor((s - OUTLINE - GROW) / EACH + 1e-9));
  const to = states[1];
  // The outline of another shape, as of a helical gear, stays until the part takes its place.
  if (!(to.grows ??= sameShape(states[0].mesh, to.mesh))) return states[0];
  // It grows out of the outline, and is never quite flat while its faces show.
  const t = (s - OUTLINE) / GROW, k = Math.max(0.02, t * t * (3 - 2 * t));
  const matrix = new THREE.Matrix4();
  matrix.elements = states[0].matrix.elements.map((from, i) => from + (to.matrix.elements[i] - from) * k);
  return { mesh: to.mesh, matrix, flat: false };
}

// What is on the stage s seconds in. A part that is finished waits for the others.
export function stageAt(tracks, s, still = false) {
  return tracks.map(({ part, states, box }) => {
    const { mesh, matrix, flat } = stateAt(states, s, still);
    return { part, mesh, matrix, flat, box: box.clone().applyMatrix4(part.world) };
  });
}

// The steps of a build, found first when one of these meshes lacks them. `alive` false ends the wait, and `tick` is
// called while it goes on. Answers { steps, job, waited }, where job is what the search of this build said, or null
// when the build is no longer shown or the server started again. Null once `alive` is false.
export async function findSteps(build, meshes, { alive = () => true, tick } = {}) {
  const get = async () => (await api(`steps?b=${build}`)).json();
  let steps = await get(), since = null, waited = false, seen = 0;
  while (alive()) {
    if (meshes.every(m => steps[m])) return { steps, job: { left: 0 }, waited };
    const { steps: job, rev, build: { shown } } = app.state;
    // `since`: the state from which on it knows that we asked.
    const heard = since === null || rev >= since;
    // The build may still be telling how its parts were made: a second run only for what that did not find.
    const telling = app.state.tracing?.build === build && app.state.tracing.running;
    if (heard && job?.build === build && !job.running && (since !== null || !job.error && !job.left)) return { steps: await get(), job, waited };
    if (shown !== build || rev < seen || since !== null && heard && !job) return { steps, job: null, waited };
    seen = rev;
    waited = true;
    await tick?.();
    if (heard && !job?.running && !telling) {
      try { since = (await (await api('steps', {})).json()).rev; }
      // One job at a time: ask again when that one has ended.
      catch (error) { if (error.status !== 409) throw error; await wait(500); }
    } else await wait(200);
  }
  return null;
}

// ---- The window ----

let asked = null, play = null, touched = false;

export const canShow = refs => !app.past && /\.py$/i.test(app.state?.model?.path) && refs.some(r => made(app.viewer.model?.byRef.get(r)));
export const playing = () => !!play;
export const heldSteps = () => play && { parts: play.tracks.flatMap(t => t.states) };

// True when a request was waiting.
export function forgetSteps() {
  if (!asked) return false;
  asked = null;
  say('Stopped waiting.');
  return true;
}

export async function showSteps(refs) {
  const { model } = app.viewer, build = app.state.build.shown;
  const parts = refs.map(r => model.byRef.get(r)).filter(made).sort(largest).slice(0, MOST);
  const [what, was] = parts.length === 1 ? [nameOf(parts[0].info.label).name, 'was'] : ['these parts', 'were'];
  const request = asked = {}, simulation = JSON.stringify(app.state.simulation);
  const again = 'Choose Show how it was made again.';
  touched = false;
  let told = false;
  try {
    const found = await findSteps(build, [...new Set(parts.map(p => p.mesh.hash))], { alive: () => asked === request, tick: () => {
      if (!told) say(`Finding how ${what} ${was} made. This takes about as long as a first build. Escape stops waiting.`, 8000);
      told = true;
    } });
    if (!found) return;
    const { steps, job, waited } = found, some = parts.some(p => steps[p.mesh.hash]);
    if (job?.error) return say(`Could not find how it was made: ${job.error}`, 8000);
    if (!job || !some && job.left) return say(`No steps for ${what} yet. ${again}`, 8000);
    if (!some) return say(parts.length === 1 ? `${what} has no earlier state to show.` : 'These parts have no earlier states to show.');
    // After a wait it starts by itself only when the person has done nothing since, and sees what they saw.
    const moved = () => app.past || app.state.build.shown !== build || app.viewer.model?.id !== build;
    const busy = () => touched || dialogId() || document.hidden || JSON.stringify(app.state.simulation) !== simulation;
    if (moved() || waited && busy()) return say(`The steps of ${what} are ready. ${again}`, 8000);
    const tracks = await tracksOf(parts.map(p => app.viewer.model.byRef.get(p.ref)), steps);
    if (asked !== request || moved()) return;
    if (waited && busy()) return say(`The steps of ${what} are ready. ${again}`, 8000); // while their meshes came
    start(tracks);
    say(`Showing how ${what} ${was} made. Escape stops.`);
  } catch (error) {
    if (asked === request) say(`Could not find how it was made: ${error.message}`, 8000);
  } finally {
    if (asked === request) asked = null;
  }
}

function start(tracks) {
  stopSteps();
  finishMaking(true); // what the person asked for takes the stage
  const { viewer } = app, still = reduced.matches, length = lengthOf(tracks, still), refs = tracks.map(t => t.part.ref);
  const saved = app.heading(), keep = new Set(), box = new THREE.Box3();
  const me = play = { saved, tracks };
  app.aimed = false;
  viewer.stage(stageAt(tracks, 0, still), keep);
  for (const item of viewer.staged().items) box.union(item.box);
  $('viewport').classList.add('playing');
  app.animate(frame(saved, box, viewer.size[0] / viewer.size[1]), null, 400);
  const from = performance.now() + (still ? 0 : 400);
  const step = now => {
    const s = Math.max(0, now - from) / 1000;
    if (s < length) {
      viewer.stage(stageAt(tracks, s, still), keep);
      me.frame = requestAnimationFrame(step);
      return;
    }
    // The finished parts light up, then the others return.
    viewer.stage([], new Set(refs));
    viewer.glow(refs, still);
    me.timer = setTimeout(() => { stopSteps(400); say('Back to the model.'); }, 1200);
  };
  me.frame = requestAnimationFrame(step);
}

// Everything returns, and the camera too unless the person has moved it. True when something played.
export function stopSteps(glide = 0) {
  if (!play) return false;
  const { saved, frame: next, timer } = play;
  play = null;
  cancelAnimationFrame(next);
  clearTimeout(timer);
  app.viewer.stage(null);
  app.stopAnimation();
  $('viewport').classList.remove('playing');
  if (!app.aimed) {
    if (glide) app.animate(saved, null, glide);
    else app.viewer.cam = saved;
  }
  app.viewer.request();
  return true;
}

// Before every other listener: the next thing the person does ends a play, and only moving the camera does not.
addEventListener('wheel', () => { touched = true; }, { capture: true, passive: true });
document.addEventListener('pointerdown', e => {
  touched = true;
  if (e.target !== $('gl')) stopSteps();
}, true);
document.addEventListener('keydown', e => {
  touched = true;
  if (!play || ['Tab', 'Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return;
  if (e.key === 'Escape') {
    if (!$('menu').hidden) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    stopSteps();
  } else if (!keyCamera(e.key, e.shiftKey, app.viewer.cam)) stopSteps();
}, true);
