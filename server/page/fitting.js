// Asks paths.js for the way arriving parts take, beside the window, and says where a part is on its way. Until the answer
// is there, and for a part without a free way, a part stays at its place and only fades.
const asked = new WeakMap(); // build -> refs -> fit
const waiting = new Map();   // id -> fit
let worker = null, count = 0;

function done(fit, answer) {
  Object.assign(fit, answer, { done: true });
  fit.settle();
}

function start() {
  worker = new Worker('/static/paths.js', { type: 'module' });
  worker.onmessage = ({ data }) => {
    const fit = waiting.get(data.id);
    waiting.delete(data.id);
    if (fit) done(fit, { waves: data.waves, paths: data.paths });
  };
  worker.onerror = event => {
    console.error(event.message);
    for (const fit of waiting.values()) done(fit);
    waiting.clear();
    worker.terminate();
    worker = null;
  };
}

// The ways of the parts `refs` of a build, each part of it that is not among them in its place. Answers at once; `done`
// and `ready` tell when `waves` and `paths` are there.
export function fitOf(build, refs) {
  if (!asked.has(build)) asked.set(build, new Map());
  const key = refs.join('\n');
  let fit = asked.get(build).get(key);
  if (fit) return fit;
  fit = { waves: 1, paths: {}, done: !refs.length };
  fit.ready = new Promise(resolve => fit.settle = resolve);
  asked.get(build).set(key, fit);
  if (fit.done) return fit.settle(), fit;
  if (!worker) start();
  const meshes = {};
  for (const { mesh } of build.parts) meshes[mesh.hash] = { positions: mesh.positions, normals: mesh.normals, index: mesh.index, faces: mesh.faces };
  const parts = build.parts.map(p => ({ ref: p.ref, mesh: p.mesh.hash, matrix: p.info.matrix, bbox: [p.bbox.min.toArray(), p.bbox.max.toArray()] }));
  waiting.set(++count, fit);
  worker.postMessage({ id: count, parts, meshes, arriving: refs });
  return fit;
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
