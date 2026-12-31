// A simulation of the machine, played back: its joints, its loose parts, and the whole of it, where physics put them.
import * as THREE from 'three';
import { api } from './net.js';
import { app } from './store.js';

// { id, seconds, at(t) }, where at(t) is what the viewer takes as `placed`.
export async function loadRun(id) {
  const { seconds, fps, joints, free, base } = await (await api(`simulation?id=${id}`)).json();
  const last = Math.floor(seconds * fps + 1e-9);
  const [p, p2, q, q2, s] = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Quaternion(), new THREE.Quaternion(), new THREE.Vector3()];
  const between = (a, b, k) => {
    new THREE.Matrix4().fromArray(b).decompose(p2, q2, s);
    new THREE.Matrix4().fromArray(a).decompose(p, q, s);
    return new THREE.Matrix4().compose(p.lerp(p2, k), q.slerp(q2, k), s);
  };
  return {
    id, seconds,
    at(t) {
      const x = Math.min(last, Math.max(0, t * fps)), i = Math.floor(x), next = Math.min(last, i + 1), k = x - i;
      return {
        pose: Object.fromEntries(Object.entries(joints).map(([name, v]) => [name, v[i] + (v[next] - v[i]) * k])),
        free: Object.entries(free).map(([ref, places]) => [ref, between(places[i], places[next], k)]),
        base: base && between(base[i], base[next], k),
      };
    },
  };
}

// ---- On this page ----

const still = matchMedia('(prefers-reduced-motion: reduce)');
let run = null, asked = null, old = null, frame = 0;
// `changed` is called for every picture; the Motion panel sets it.
export const player = { get run() { return run; }, time: 0, playing: false, changed: null };

function show(t) {
  player.time = t;
  app.viewer.placed = run.at(t);
  app.viewer.apply(app.view);
  player.changed?.();
}
export function pause() { cancelAnimationFrame(frame); player.playing = false; player.changed?.(); }
export function seek(t) { pause(); show(t); }
// Back to as built.
export function leave() {
  pause();
  if (!app.viewer.placed) return;
  app.viewer.placed = null;
  player.time = 0;
  app.refresh();
}
export function play() {
  pause();
  const from = player.time >= run.seconds ? 0 : player.time, start = performance.now();
  player.playing = true;
  const step = now => {
    const t = from + Math.max(0, now - start) / 1000;
    if (t > run.seconds + 1.5) return leave();
    show(Math.min(run.seconds, t));
    frame = requestAnimationFrame(step);
  };
  frame = requestAnimationFrame(step);
}

// What was there when the page opened is not played by itself.
export function oldRun(s) { old = s && !s.running ? s.id : null; }

// A new simulation of the shown build is played as soon as it is here.
export function followRuns(s, shown) {
  const id = s && !s.running && !s.error && s.build === shown && !app.past ? s.id : null;
  if (id === asked) return;
  asked = id;
  leave();
  run = null;
  player.changed?.();
  if (id) loadRun(id).then(loaded => {
    if (asked !== id) return;
    run = loaded;
    if (id === old || still.matches || document.hidden) player.changed?.();
    else play();
  }, () => { asked = null; });
}
