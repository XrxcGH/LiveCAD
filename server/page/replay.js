// Draws a timeline at any film time. The page's playback and the film both use this.
import * as THREE from 'three';
import { api } from './net.js';
import { loadBuild } from './meshes.js';
import { changes } from './timeline.js';
import { made, secondsOf, stageAt, statesSince, tracksOf, sameShape } from './steps.js';

const MAKING = 10; // seconds: the most that making the parts of one build takes
const AS_BUILT = new THREE.Matrix4();
const ALONE = new Set(); // while steps play, no part of the model shows

// The axis it would be put in along: its long axis if it is slender, else the one it sits furthest out on.
export function insertion(box, whole) {
  const size = box.getSize(new THREE.Vector3()).toArray(), all = whole.getSize(new THREE.Vector3()).toArray();
  const from = box.getCenter(new THREE.Vector3()).sub(whole.getCenter(new THREE.Vector3())).toArray();
  const long = size.indexOf(Math.max(...size));
  const slender = size.every((s, k) => k === long || size[long] > s * 1.3);
  const out = from.map((d, k) => Math.abs(d) / (all[k] || 1));
  const k = slender ? long : out.every(o => o < 0.02) ? 2 : out.indexOf(Math.max(...out));
  return new THREE.Vector3().setComponent(k, from[k] < -0.02 * (all[k] || 1) ? -1 : 1);
}

// The new and changed parts of a build that have steps, in the order of the script, a turn for each made shape.
async function turnsOf(before, now) {
  const diff = before ? changes(before, now) : { added: now.parts.map(p => p.ref), changed: [] };
  // a part that only moved needs no making
  const same = p => before?.byRef.get(p.ref) && sameShape(before.byRef.get(p.ref).mesh, p.mesh);
  const fresh = [...diff.added, ...diff.changed].map(ref => now.byRef.get(ref)).filter(p => made(p) && !same(p));
  if (!fresh.length) return [];
  const steps = await (await api(`steps?b=${now.id}`)).json();
  const turns = new Map(); // mesh -> { states, parts }
  for (const part of fresh) {
    if (!turns.has(part.mesh.hash)) {
      const [track] = await tracksOf([part], steps);
      turns.set(part.mesh.hash, { states: track && statesSince(track.states, before?.byRef.get(part.ref)?.mesh), parts: [], old: [] });
    }
    const turn = turns.get(part.mesh.hash), was = before?.byRef.get(part.ref);
    turn.parts.push(part);
    if (was) turn.old.push(was);
  }
  return [...turns.values()].filter(t => t.states?.length > 1);
}

// ahead: how many seconds before a build shows its parts are needed, for a camera that makes room for them.
// making: parts are made from their steps as their build comes, where the steps are there.
export function createReplay(viewer, timeline, ahead = 0, making = false) {
  const turns = new Map();  // build -> its turns
  const pending = new Map(); // build -> [how many turns are done, the refs that do not show yet]
  const loads = new Map(); // index -> promise
  const got = new Map();   // index -> build
  let shownKey = '';

  const load = i => {
    if (!loads.has(i)) {
      loads.set(i, loadBuild('model', timeline.builds[i].id).then(build => { got.set(i, build); return build; })
        .catch(error => { loads.delete(i); throw error; }));
    }
    return loads.get(i);
  };

  // Loads what time t needs, a little ahead, and drops what is behind.
  async function prepare(t) {
    const i = timeline.indexAt(t), first = Math.max(0, i - 1);
    const last = Math.min(timeline.builds.length - 1, Math.max(i + 1, timeline.indexAt(t + ahead)));
    await Promise.all(Array.from({ length: last - first + 1 }, (_, k) => load(first + k)));
    for (let n = i; making && n >= 0 && n <= last; n++) {
      const now = got.get(n);
      // Without them the parts glide in.
      if (!turns.has(now)) turns.set(now, await turnsOf(got.get(n - 1) ?? (n ? await load(n - 1) : null), now).catch(() => []));
    }
    for (const n of loads.keys()) if (n < first || n > last) { loads.delete(n); got.delete(n); }
    // The step meshes of a build that the film has passed are let go.
    const here = new Set(got.values());
    for (const build of turns.keys()) if (!here.has(build)) { turns.delete(build); pending.delete(build); }
  }

  // Parts that touch travel together: one cluster, one direction. Across sub-assemblies they do not.
  const grouped = new WeakMap(); // array of parts -> groups
  function clusters(parts) {
    if (grouped.has(parts)) return grouped.get(parts);
    const list = parts.map(part => ({ part, box: part.bbox.clone().expandByScalar(0.3), owner: part.ref.split('/').slice(0, 2).join('/') }))
      .sort((a, b) => a.box.min.x - b.box.min.x);
    const up = list.map((_, i) => i);
    const root = i => { while (up[i] !== i) i = up[i] = up[up[i]]; return i; };
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length && list[j].box.min.x <= list[i].box.max.x; j++) {
        if (list[i].owner === list[j].owner && list[i].box.intersectsBox(list[j].box)) up[root(j)] = root(i);
      }
    }
    const groups = new Map();
    list.forEach(({ part }, i) => {
      const group = groups.get(root(i)) ?? groups.set(root(i), { parts: [], box: new THREE.Box3() }).get(root(i));
      group.parts.push(part);
      group.box.union(part.bbox);
    });
    const out = [...groups.values()];
    grouped.set(parts, out);
    return out;
  }

  // New parts glide in along the way they are put in, one group a little after the other, and removed
  // ones leave the same way. Changed parts keep an accent edge for a moment.
  const moving = new WeakMap(); // build -> { added, removed }
  function motion(now, diff, age, next) {
    const reach = now.box.getSize(new THREE.Vector3()).length() * 0.15;
    const spread = Math.min(0.35, next * 0.3), long = Math.max(1e-3, Math.min(0.9, next - spread));
    const effects = new Map();
    if (!moving.has(now)) moving.set(now, { added: diff.added.map(ref => now.byRef.get(ref)), removed: [...diff.removed] });
    const move = (parts, leaving) => clusters(parts).forEach((group, n, all) => {
      const k = Math.min(1, Math.max(0, (age - spread * n / Math.max(1, all.length - 1)) / long));
      if (k === 1 && !leaving) return;
      const far = leaving ? k * k : (1 - k) ** 3;
      const offset = insertion(group.box, now.box).multiplyScalar(reach * far);
      const effect = { offset, opacity: leaving ? 1 - k : Math.min(1, k * 3), hidden: leaving ? k === 1 : k === 0 };
      for (const part of group.parts) effects.set(part.ref, effect);
    });
    move(moving.get(now).added, false);
    move(moving.get(now).removed, true);
    if (age < Math.min(1.2, next)) for (const ref of diff.changed) effects.set(ref, { glow: 1 });
    return effects;
  }

  // What is being made `age` seconds into a build that has `room` until the next.
  function makingAt(now, age, room) {
    const all = turns.get(now) ?? [], lengths = all.map(turn => secondsOf(turn.states));
    const scale = Math.min(1, Math.min(MAKING, room * 0.9) / lengths.reduce((a, b) => a + b, 0));
    let n = 0, from = 0;
    while (n < all.length && age >= from + lengths[n] * scale) from += lengths[n++] * scale;
    if (n === all.length) return null;
    if (pending.get(now)?.[0] !== n) pending.set(now, [n, new Set(all.slice(n).flatMap(turn => turn.parts.map(p => p.ref)))]);
    const { states, parts } = all[n];
    // Until its turn a changed part keeps its old shape.
    const waiting = all.slice(n + 1).flatMap(turn => turn.old.map(part => ({ part, mesh: part.mesh, matrix: AS_BUILT, flat: false, box: part.bbox })));
    // stageAt takes a box in the part's own frame and places it; `bbox` is placed already.
    const built = parts.flatMap(part => stageAt([{ part, states, box: part.bbox }], (age - from) / scale).map(item => ({ ...item, box: part.bbox })));
    return { held: pending.get(now)[1], items: [...built, ...waiting] };
  }

  // view: the camera and look to draw with. Call prepare(t) first.
  function draw(t, view) {
    const i = timeline.indexAt(t), now = got.get(i), before = got.get(i - 1);
    if (!now) return;
    const age = t - timeline.starts[i];
    const next = (timeline.starts[i + 1] ?? timeline.seconds) - timeline.starts[i];
    const diff = i ? changes(before, now) : { added: now.parts.map(p => p.ref), changed: [], removed: [] };
    const effects = motion(now, diff, age, next);
    const leaving = diff.removed.filter(p => effects.get(p.ref)?.hidden === false);
    const parts = leaving.length ? [...now.parts, ...leaving] : now.parts;

    const key = `${timeline.builds[i].id} ${parts.length}`;
    if (key !== shownKey || viewer.model?.of !== now) {
      shownKey = key;
      const byRef = new Map(parts.map(p => [p.ref, p]));
      viewer.setModel({ of: now, id: now.id, parts, box: now.box, byRef, joints: now.joints });
    }
    // The chapter at the end has the stage to itself.
    const chapter = view.stage !== undefined, being = making && !chapter ? makingAt(now, age, next) : null;
    for (const ref of being?.held ?? []) effects.delete(ref);
    viewer.effects = effects;
    viewer.apply(view);
    if (chapter) viewer.stage(stageAt(timeline.tracks, view.stage), ALONE);
    else viewer.stage(being?.items.filter(i => !view.hidden?.includes(i.part.ref)) ?? null, being?.held, true);
  }

  // The boxes of build i's parts, or null before it is loaded. fresh: only of those that are new or changed in it.
  const boxes = (i, fresh) => {
    const now = got.get(i), before = got.get(i - 1);
    if (!now) return null;
    const diff = fresh && before && changes(before, now);
    return (diff ? [...diff.added, ...diff.changed].map(ref => now.byRef.get(ref)) : now.parts).map(p => p.bbox);
  };

  return { timeline, prepare, draw, boxes, held: () => [...got.values(), ...[...timeline.tracks ?? [], ...[...turns.values()].flat()].map(t => ({ parts: t.states }))], forget() { shownKey = ''; loads.clear(); got.clear(); turns.clear(); pending.clear(); } };
}
