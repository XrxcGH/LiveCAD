// Asks paths.js for the way arriving parts take, beside the window, and says where a part is on its way. Until the answer
// is there, and for a part without a free way, a part stays at its place and only fades.
const asked = new WeakMap(); // build -> refs -> fit
const workers = {};          // channel -> { worker, waiting: id -> fit }
let count = 0;

// No way for anything: every part stays at its place and only fades.
export const unknown = () => ({ waves: 1, paths: {}, done: true });

function done(fit, answer) {
  Object.assign(fit, answer, { done: true });
  fit.settle();
}

function drop(channel) {
  const { worker, waiting } = workers[channel];
  delete workers[channel];
  worker.terminate();
  for (const fit of waiting.values()) {
    fit.forget(); // whoever asks again gets a new search
    done(fit);
  }
}

function start(channel) {
  const worker = new Worker('/static/paths.js', { type: 'module' }), waiting = new Map();
  worker.onmessage = ({ data }) => {
    const fit = waiting.get(data.id);
    waiting.delete(data.id);
    if (fit) done(fit, { waves: data.waves, paths: data.paths });
  };
  worker.onerror = event => { console.error(event.message); drop(channel); };
  return workers[channel] = { worker, waiting };
}

// The ways of the parts `refs` of a build, each part of it that is not among them in its place. Answers at once; `done`
// and `ready` tell when `waves` and `paths` are there. `live`: for the window as it makes parts, where a newer question
// ends the search for an older one.
export function fitOf(build, refs, live = false) {
  if (!asked.has(build)) asked.set(build, new Map());
  const key = refs.join('\n');
  let fit = asked.get(build).get(key);
  if (fit) return fit;
  fit = { waves: 1, paths: {}, done: !refs.length };
  fit.ready = new Promise(resolve => fit.settle = resolve);
  fit.forget = () => asked.get(build).delete(key);
  asked.get(build).set(key, fit);
  if (fit.done) return fit.settle(), fit;
  const channel = live ? 'live' : 'other';
  if (live && workers.live?.waiting.size) drop('live');
  const { worker, waiting } = workers[channel] ?? start(channel);
  const meshes = {};
  for (const { mesh } of build.parts) meshes[mesh.hash] = { positions: mesh.positions, normals: mesh.normals, index: mesh.index, faces: mesh.faces };
  const parts = build.parts.map(p => ({ ref: p.ref, mesh: p.mesh.hash, matrix: p.info.matrix, bbox: [p.bbox.min.toArray(), p.bbox.max.toArray()] }));
  waiting.set(++count, fit);
  worker.postMessage({ id: count, parts, meshes, arriving: refs });
  return fit;
}

// The answer that a part goes by, k of the way in: the one of when it first showed, so that a late one moves nothing
// that is there already. `kept`: ref -> that.
export function kept(map, ref, k, fit) {
  if (k <= 0) map.delete(ref);
  else if (!map.has(ref)) map.set(ref, fit.done ? fit : unknown());
  return map.get(ref) ?? fit;
}

// Of the way of `ref`, the share `far` (1: at its start) as an offset from its place.
export function offsetAt(fit, ref, far) {
  const legs = [[0, 0, 0], ...fit.paths[ref]?.legs ?? []];
  const lengths = legs.slice(1).map((p, i) => Math.hypot(...p.map((v, k) => v - legs[i][k])));
  let left = far * lengths.reduce((a, b) => a + b, 0), i = 0;
  while (i < lengths.length - 1 && left > lengths[i]) left -= lengths[i++];
  if (!lengths[i]) return legs[0];
  return legs[i].map((v, k) => v + (legs[i + 1][k] - v) * left / lengths[i]);
}
