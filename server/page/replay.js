// Draws a timeline at any film time. The page's playback and the film both use this.
import * as THREE from 'three';
import { api } from './net.js';
import { loadBuild } from './meshes.js';
import { changes } from './timeline.js';
import { fitOf, kept, offsetAt } from './fitting.js';
import { made, secondsOf, stageAt, statesSince, tracksOf, sameShape } from './steps.js';

const MAKING = 10; // seconds: the most that making the parts of one build takes
const AS_BUILT = new THREE.Matrix4();
const ALONE = new Set(); // while steps play, no part of the model shows

// The new and changed parts of a build that have steps, in the order of the script, a turn for each made shape.
async function turnsOf(before, now) {
  const diff = before ? changes(before, now) : { added: now.parts.map(p => p.ref), changed: [] };
  const old = new Map(diff.changed.map(ref => [ref, before.byRef.get(ref)]));
  // a part that only moved needs no making
  const same = p => old.has(p.ref) && sameShape(old.get(p.ref).mesh, p.mesh);
  const fresh = [...diff.added, ...diff.changed].map(ref => now.byRef.get(ref)).filter(p => made(p) && !same(p));
  if (!fresh.length) return [];
  const steps = await (await api(`steps?b=${now.id}`)).json();
  const turns = new Map(); // mesh -> { states, parts }
  for (const part of fresh) {
    if (!turns.has(part.mesh.hash)) {
      const [track] = await tracksOf([part], steps);
      turns.set(part.mesh.hash, { states: track && statesSince(track.states, part, old.get(part.ref)), box: track?.box, parts: [], old: [] });
    }
    const turn = turns.get(part.mesh.hash), was = old.get(part.ref);
    turn.parts.push(part);
    if (was) turn.old.push(was);
  }
  return [...turns.values()].filter(t => t.states?.length > 1);
}

// What a part that leaves is called meanwhile: one that stays may have its name by now.
const gone = (now, part) => now.byRef.has(part.ref) ? `-${part.ref}` : part.ref;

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
    // The ways that parts take. A film waits for them; playback goes on, and they fade until then.
    for (let n = i; n <= last; n++) {
      const now = got.get(n), before = got.get(n - 1);
      if (!now || n && !before) continue;
      const asked = fits(now, before, n ? changes(before, now) : { added: now.parts.map(p => p.ref), removed: [] });
      // Not so long that the server takes the film for dead: what is not known by then fades.
      if (making) await Promise.all(asked.map(fit => fit && Promise.race([fit.ready, fit.late ??= new Promise(done => setTimeout(done, 15_000))])));
    }
    for (const n of loads.keys()) if (n < first || n > last) { loads.delete(n); got.delete(n); }
    // The step meshes of a build that the film has passed are let go.
    const here = new Set(got.values());
    for (const build of turns.keys()) if (!here.has(build)) { turns.delete(build); pending.delete(build); }
  }

  // New parts come in along the way they are put in, one wave a little after the other, and removed ones leave the same
  // way. Changed parts keep an accent edge for a moment.
  const moving = new WeakMap(); // build -> { added, removed }
  const fits = (now, before, diff) => [fitOf(now, diff.added), before && fitOf(before, diff.removed.map(p => p.ref))];
  function motion(now, before, diff, age, next) {
    const effects = new Map();
    if (!moving.has(now)) moving.set(now, { added: diff.added.map(ref => now.byRef.get(ref)), removed: [...diff.removed], shown: new Map() });
    const [into, away] = fits(now, before, diff);
    const move = (parts, leaving, asked) => {
      if (!parts.length) return;
      for (const part of parts) {
        const key = (leaving ? '-' : '') + part.ref, known = moving.get(now).shown.get(key) ?? asked;
        const long = Math.max(1e-3, Math.min(0.9, Math.min(next, 4) / (1 + 0.6 * (known.waves - 1))));
        const fit = kept(moving.get(now).shown, key, leaving ? age : age - 0.6 * long * (known.paths[part.ref]?.wave ?? 0), known);
        const way = fit.paths[part.ref], wave = !way ? 0 : leaving ? fit.waves - 1 - way.wave : way.wave;
        const k = Math.min(1, Math.max(0, (age - 0.6 * long * wave) / long));
        if (k === 1 && !leaving) continue;
        const offset = new THREE.Vector3(...offsetAt(fit, part.ref, leaving ? k * k : (1 - k) ** 3));
        effects.set(leaving ? gone(now, part) : part.ref, { offset, opacity: leaving ? 1 - k : Math.min(1, k * (way?.legs.length ? 3 : 1)), hidden: leaving ? k === 1 : k === 0 });
      }
    };
    move(moving.get(now).added, false, into);
    move(moving.get(now).removed, true, away);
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
    const { states, box, parts } = all[n];
    // Until its turn a changed part keeps its old shape.
    const waiting = all.slice(n + 1).flatMap(turn => turn.old.map(part => ({ part, mesh: part.mesh, matrix: AS_BUILT, flat: false, box: part.bbox })));
    return { held: pending.get(now)[1], items: [...parts.flatMap(part => stageAt([{ part, states, box }], (age - from) / scale)), ...waiting] };
  }

  // view: the camera and look to draw with. Call prepare(t) first.
  function draw(t, view) {
    const i = timeline.indexAt(t), now = got.get(i), before = got.get(i - 1);
    if (!now) return;
    const age = t - timeline.starts[i];
    const next = (timeline.starts[i + 1] ?? timeline.seconds) - timeline.starts[i];
    const diff = i ? changes(before, now) : { added: now.parts.map(p => p.ref), changed: [], removed: [] };
    const effects = motion(now, before, diff, age, next);
    const leaving = diff.removed.filter(p => effects.get(gone(now, p))?.hidden === false)
      .map(p => now.byRef.has(p.ref) ? Object.create(p, { ref: { value: gone(now, p) } }) : p);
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
