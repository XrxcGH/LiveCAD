// The way each arriving part takes to its place, from the meshes alone. Runs as a worker of fitting.js, and in node for
// server/test_paths.py. It takes the assembly apart: what can leave first comes in last.
//
// A clash is a point of one part that gets into new material of another on the way. Points lie just inside their part,
// so that touching is none. Material that a point is in at its place it may leave, and on a line along the way through
// both parts where they overlap at their place (a thread, a press fit), others may follow them.

const TOL = 0.05;   // mm: touching, and what tessellation makes of it
const MOST = 400000; // points of one part against one other, and a way that needs more is not known to be free
const KEPT = 4e7;   // numbers of turned triangles that are kept, which is 320 MB

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = a => { const n = Math.hypot(...a); return n > 1e-9 ? a.map(v => v / n) : null; };

// The parts, ready to be asked. `m`: column by column, or none.
function prepare(parts, meshes) {
  return parts.map(({ ref, mesh, matrix: m, bbox }) => {
    const turn = m ? [[m[0], m[1], m[2]], [m[4], m[5], m[6]], [m[8], m[9], m[10]]] : [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
    const turned = p => [0, 1, 2].map(k => turn[0][k] * p[0] + turn[1][k] * p[1] + turn[2][k] * p[2]);
    const move = m ? [m[12], m[13], m[14]] : [0, 0, 0];
    const { positions, normals, index, faces } = meshes[mesh];
    const at = (array, i) => [array[3 * i], array[3 * i + 1], array[3 * i + 2]];
    const round = [], flat = [];
    for (const face of faces) {
      if (!face.count) continue;
      if (face.type === 'plane') flat.push({ way: unit(turned(face.normal)), area: face.area });
      else if (face.axis && (face.type === 'cylinder' || face.type === 'cone' || face.type === 'torus')) {
        // the middle of the face is on its axis only where it goes all the way round
        let on = face.center;
        if (face.type === 'cylinder') {
          const i = index[face.start], p = at(positions, i), n = at(normals, i);
          const side = face.radius * Math.sign(dot([0, 1, 2].map(k => face.center[k] - p[k]), n) || 1);
          on = p.map((v, k) => v + side * n[k]);
        }
        const way = unit(turned(face.axis));
        if (way) round.push({ way, at: turned(on).map((v, k) => v + move[k]), area: face.area });
      }
    }
    flat.sort((a, b) => b.area - a.area);
    const size = [0, 1, 2].map(k => bbox[1][k] - bbox[0][k]);
    return { ref, mesh, key: `${mesh} ${turn.flat().map(v => v.toFixed(5))}`, turned, move, positions, index, box: bbox, size: Math.hypot(...size), round,
      thin: Math.min(...size) < 0.2 * Math.max(...size), volume: size[0] * size[1] * size[2], flat: flat.slice(0, 6) };
  });
}

// Directions, each once, and a basis across each of them.
function directions() {
  const list = [];
  return {
    list,
    of(way) {
      const found = list.findIndex(d => dot(d.w, way) > 0.99995);
      if (found >= 0) return found;
      const u = unit(cross(way, Math.abs(way[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0]));
      return list.push({ w: way, u, v: cross(way, u) }) - 1;
    },
  };
}

// The triangles of a mesh, turned as a part is, in (across, across, along) of a direction, with a grid over them. Shared
// by copies: `placed` adds where one stands.
function frameOf(cache, part, d, n) {
  const key = `${part.key} ${n}`;
  let frame = cache.of.get(key);
  if (frame) return frame;
  const { positions, index } = part, tri = new Float64Array(index.length * 3);
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < index.length; i++) {
    const p = part.turned([positions[3 * index[i]], positions[3 * index[i] + 1], positions[3 * index[i] + 2]]);
    [dot(p, d.u), dot(p, d.v), dot(p, d.w)].forEach((value, k) => {
      tri[3 * i + k] = value;
      if (value < low[k]) low[k] = value;
      if (value > high[k]) high[k] = value;
    });
  }
  const grid = Math.max(4, Math.min(64, Math.round(Math.sqrt(index.length / 3))));
  const cell = [0, 1].map(k => (high[k] - low[k]) / grid || 1);
  const cells = Array.from({ length: grid * grid }, () => []);
  const across = (v, k) => Math.max(0, Math.min(grid - 1, Math.floor((v - low[k]) / cell[k])));
  for (let t = 0; t < tri.length; t += 9) {
    const us = [tri[t], tri[t + 3], tri[t + 6]], vs = [tri[t + 1], tri[t + 4], tri[t + 7]];
    for (let i = across(Math.min(...us), 0); i <= across(Math.max(...us), 0); i++) {
      for (let j = across(Math.min(...vs), 1); j <= across(Math.max(...vs), 1); j++) cells[i * grid + j].push(t);
    }
  }
  frame = { tri, low, high, cells, across, grid };
  if ((cache.size += tri.length) > KEPT) { cache.of.clear(); cache.size = tri.length; }
  cache.of.set(key, frame);
  return frame;
}

const placed = (cache, part, d, n) => ({ ...frameOf(cache, part, d, n), origin: [dot(part.move, d.u), dot(part.move, d.v), dot(part.move, d.w)] });

// Where the line from (u, v, w) of a frame goes through its part, ahead: [how far, +1 out of it or -1 into it].
function hits(frame, u, v, w, sign) {
  const { tri, low, high, across, cells, grid } = frame, out = [];
  if (u < low[0] || u > high[0] || v < low[1] || v > high[1]) return out;
  for (const t of cells[across(u, 0) * grid + across(v, 1)]) {
    const ax = tri[t] - u, ay = tri[t + 1] - v, bx = tri[t + 3] - u, by = tri[t + 4] - v, cx = tri[t + 6] - u, cy = tri[t + 7] - v;
    const a = bx * cy - by * cx, b = cx * ay - cy * ax, c = ax * by - ay * bx, area = a + b + c;
    if (area > -1e-9 && area < 1e-9 || !(a >= 0 && b >= 0 && c >= 0 || a <= 0 && b <= 0 && c <= 0)) continue;
    const s = sign * ((a * tri[t + 2] + b * tri[t + 5] + c * tri[t + 8]) / area - w);
    if (s > 0) out.push([s, Math.sign(area) * sign]);
  }
  return out.sort((a, b) => a[0] - b[0]);
}

// Points just inside a part, in its frame, of the triangles that the box [u0, u1, v0, v1, w0, w1] meets, `step` apart.
function points(frame, step, box, each) {
  const { tri, origin } = frame;
  const lo = [box[0] - origin[0], box[2] - origin[1], box[4] - origin[2]], hi = [box[1] - origin[0], box[3] - origin[1], box[5] - origin[2]];
  let left = MOST, stop = false;
  const split = (p, q, r, normal) => {
    for (let k = 0; k < 3; k++) {
      if (p[k] < lo[k] && q[k] < lo[k] && r[k] < lo[k] || p[k] > hi[k] && q[k] > hi[k] && r[k] > hi[k]) return;
    }
    if (stop || left < 0) return;
    const pq = Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]), qr = Math.hypot(q[0] - r[0], q[1] - r[1], q[2] - r[2]);
    const rp = Math.hypot(r[0] - p[0], r[1] - p[1], r[2] - p[2]), long = Math.max(pq, qr, rp);
    if (long <= step) {
      if (left-- <= 0) return;
      // a little off the middle, so that no line runs along an edge of a mesh that is cut the same way
      stop = each(...[0, 1, 2].map(k => 0.34 * p[k] + 0.3297 * q[k] + 0.3303 * r[k] - TOL * normal[k] + origin[k]));
      return;
    }
    if (long === qr) [p, q, r] = [q, r, p];
    else if (long === rp) [p, q, r] = [r, p, q];
    const m = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2, (p[2] + q[2]) / 2];
    split(p, m, r, normal);
    split(m, q, r, normal);
  };
  const { low, high, across, cells, grid } = frame, met = new Set();
  if (lo[0] > high[0] || hi[0] < low[0] || lo[1] > high[1] || hi[1] < low[1]) return;
  for (let i = across(lo[0], 0); i <= across(hi[0], 0); i++) {
    for (let j = across(lo[1], 1); j <= across(hi[1], 1); j++) for (const t of cells[i * grid + j]) met.add(t);
  }
  for (const t of met) {
    if (stop) return;
    const p = [tri[t], tri[t + 1], tri[t + 2]], q = [tri[t + 3], tri[t + 4], tri[t + 5]], r = [tri[t + 6], tri[t + 7], tri[t + 8]];
    const normal = unit(cross([q[0] - p[0], q[1] - p[1], q[2] - p[2]], [r[0] - p[0], r[1] - p[1], r[2] - p[2]]));
    if (normal) split(p, q, r, normal);
  }
  return left < 0;
}

// How far part A can go along a direction before it clashes with B, and no further than `limit`: Infinity if that far.
// `axes`: where the direction runs along the axis of a fit of the two, those axes, across the direction. Around one of
// them, what overlaps at the place may be followed by more of the same (a thread, a press fit), at that radius only:
// an overlap that is no thin ring about the axis is not such a fit.
function reachOf(a, b, limit, step, axes) {
  const low = [0, 1].map(k => Math.max(a.low[k] + a.origin[k], b.low[k] + b.origin[k]));
  const high = [0, 1].map(k => Math.min(a.high[k] + a.origin[k], b.high[k] + b.origin[k]));
  if (low[0] >= high[0] || low[1] >= high[1]) return Infinity;
  if (b.high[2] + b.origin[2] <= a.low[2] + a.origin[2] || b.low[2] + b.origin[2] >= a.high[2] + a.origin[2] + limit) return Infinity;
  let first = Infinity;
  const entries = [], bands = axes.map(() => [Infinity, -Infinity]);
  const ring = k => bands[k][1] - bands[k][0] < 1.5;
  const about = (u, v) => {
    let which = 0, least = Infinity;
    for (let k = 0; k < axes.length; k++) {
      const x = u - axes[k][0], y = v - axes[k][1], square = x * x + y * y;
      if (square < least) { least = square; which = k; }
    }
    return [which, Math.sqrt(least)];
  };
  // sign 1: a point of A goes along the direction into B. sign -1: one of B comes against it into A.
  const ask = (from, into, sign, w0, w1) => points(from, step, [low[0], high[0], low[1], high[1], w0, w1], (u, v, w) => {
    const found = hits(into, u - into.origin[0], v - into.origin[1], w - into.origin[2], sign);
    let depth = 0;
    for (const [, side] of found) depth += side;
    if (depth > 0 && axes.length) {
      const [k, r] = about(u, v);
      bands[k] = [Math.min(bands[k][0], r), Math.max(bands[k][1], r)];
    }
    let entry = null;
    for (const [s, side] of found) {
      if (side < 0) {
        if (depth === 0) entry = s;
        depth++;
      } else if (--depth === 0 && entry !== null) {
        if (s - entry > TOL && entry < Math.min(limit, first)) {
          if (axes.length && ring(about(u, v)[0])) entries.push([entry, u, v]);
          else first = entry;
          break;
        }
        entry = null;
      }
    }
    return first < 20 * TOL; // in the way at once: nothing more to learn
  });
  // Points that ran out have seen only some of a part: what is not known to be free is not.
  if (ask(a, b, 1, a.low[2] + a.origin[2], b.high[2] + b.origin[2])) return 0;
  if (first >= 20 * TOL && ask(b, a, -1, a.low[2] + a.origin[2], a.high[2] + a.origin[2] + limit)) return 0;
  for (const [s, u, v] of entries) {
    const [k, r] = about(u, v);
    if (s < first && !(ring(k) && r > bands[k][0] - 2 * TOL && r < bands[k][1] + 2 * TOL)) first = s;
  }
  return first;
}

// Round faces of two parts on one line.
function coaxial(a, b) {
  if (Math.abs(dot(a.way, b.way)) < 0.999) return false;
  return Math.hypot(...cross(b.at.map((v, k) => v - a.at[k]), a.way)) < 0.5;
}

const meet = (a, b, play) => [0, 1, 2].every(k => a[0][k] <= b[1][k] + play && b[0][k] <= a[1][k] + play);
const low = (box, w) => w.reduce((sum, v, k) => sum + v * box[v > 0 ? 0 : 1][k], 0);
const high = (box, w) => w.reduce((sum, v, k) => sum + v * box[v > 0 ? 1 : 0][k], 0);

// The directions of a part, the likeliest first: along the axis of a fit, then off a face or along its own axis, then
// along the axes of the model.
function candidates(dirs, part, near) {
  const found = new Map(); // direction -> tier
  const add = (way, tier) => {
    for (const sign of [1, -1]) {
      const n = dirs.of(way.map(v => v * sign + 0));
      if (!(found.get(n) <= tier)) found.set(n, tier);
    }
  };
  for (const own of part.round) {
    if (near.some(other => other.round.some(face => coaxial(own, face)))) add(own.way, 0);
    else add(own.way, 1);
  }
  for (const face of part.flat.slice(0, 3)) add(face.way, 1);
  for (const other of near) for (const face of other.flat.slice(0, 2)) add(face.way, 2);
  for (let k = 0; k < 3; k++) add([0, 1, 2].map(i => +(i === k)), 1);
  return [...found].sort((a, b) => a[1] - b[1]).slice(0, 16);
}

// Is the part wider in the half that comes last along w: the head of a screw.
function headed(cache, part, d, n) {
  const frame = frameOf(cache, part, d, n);
  const mid = [0, 1, 2].map(k => (frame.low[k] + frame.high[k]) / 2), wide = [0, 0];
  for (let i = 0; i < frame.tri.length; i += 3) {
    const half = frame.tri[i + 2] > mid[2] ? 1 : 0;
    wide[half] = Math.max(wide[half], Math.hypot(frame.tri[i] - mid[0], frame.tri[i + 1] - mid[1]));
  }
  return wide[1] > wide[0] + TOL;
}

// `arriving`: refs. Answers { waves, paths: ref -> { wave, legs } }: parts of one wave come in together, and `legs` are
// the offsets from the part's place that it comes by, the nearest first; none: it does not move.
export function pathsFor({ parts, meshes, arriving, seconds = 20 }) {
  const until = Date.now() + seconds * 1000;
  const all = prepare(parts, meshes), dirs = directions(), frames = { of: new Map(), size: 0 }, known = new Map(), heads = new Map();
  const index = new Map(all.map((p, i) => [p.ref, i]));
  const whole = [0, 1].map(end => [0, 1, 2].map(k => (end ? Math.max : Math.min)(...all.map(p => p.box[end][k]))));
  const diagonal = Math.hypot(...[0, 1, 2].map(k => whole[1][k] - whole[0][k])), reach = diagonal * 0.15;
  const present = new Set(all.keys()), todo = new Set(arriving.filter(r => index.has(r)).map(r => index.get(r)));
  const near = new Map([...todo].map(i => [i, all.filter((p, j) => j !== i && meet(all[i].box, p.box, 0.5))]));
  const ways = new Map();
  const waysOf = i => {
    if (!ways.has(i)) ways.set(i, candidates(dirs, all[i], near.get(i)));
    return ways.get(i);
  };

  // How far part i, moved by `from`, goes along direction n until it clashes with part j. Copies share the answer.
  function clear(i, j, n, limit, from) {
    const a = all[i], b = all[j], d = dirs.list[n];
    // what its box on the way does not meet needs no closer look
    for (let k = 0; k < 3; k++) {
      const at = from?.[k] ?? 0, go = d.w[k] * limit;
      if (a.box[0][k] + at + Math.min(0, go) >= b.box[1][k] || a.box[1][k] + at + Math.max(0, go) <= b.box[0][k]) return Infinity;
    }
    const key = `${a.key}|${b.key}|${b.move.map((v, k) => (v - a.move[k] - (from?.[k] ?? 0)).toFixed(2))}|${n}`;
    let found = known.get(key);
    if (found && (found.s < Infinity || found.limit >= limit)) return found.s;
    const fa = placed(frames, a, d, n), fb = placed(frames, b, d, n);
    const moved = from ? { ...fa, origin: [d.u, d.v, d.w].map((axis, k) => fa.origin[k] + dot(from, axis)) } : fa;
    const step = Math.min(5, Math.max(0.3, Math.min(a.size, b.size) / 14));
    const axes = from ? [] : a.round.filter(own => Math.abs(dot(own.way, d.w)) > 0.999 && b.round.some(face => coaxial(own, face)))
      .map(own => [dot(own.at, d.u), dot(own.at, d.v)]);
    known.set(key, found = { s: reachOf(moved, fb, limit, step, axes), limit });
    return found.s;
  }

  // Along direction n: how far it takes to be out of what it touches, and how far it starts from.
  function span(i, n) {
    const w = dirs.list[n].w, own = low(all[i].box, w);
    let exit = 0;
    for (const other of near.get(i)) if (present.has(index.get(other.ref))) exit = Math.max(exit, high(other.box, w) - own);
    exit = Math.min(exit, diagonal);
    let out = 0;
    for (const j of present) if (j !== i) out = Math.max(out, high(all[j].box, w) - own);
    const long = Math.max(reach, exit + 2);
    return { exit, long, clear: Math.max(long, out + 1) };
  }

  // The nearest clash along direction n, and how many parts there are in the way.
  function test(i, n, count, from, limit = span(i, n).clear, along) {
    let first = Infinity, blockers = 0;
    const way = [];
    for (const j of present) {
      if (j === i || along?.has(j)) continue;
      const s = clear(i, j, n, limit, from);
      if (s >= limit) continue;
      first = Math.min(first, s);
      blockers++;
      way.push(j);
      if (!count && first < TOL * 20) break;
    }
    return { first, blockers, way };
  }

  const head = (i, n) => {
    const key = `${all[i].key} ${n}`;
    if (!heads.has(key)) heads.set(key, headed(frames, all[i], dirs.list[n], n));
    return heads.get(key);
  };

  // The best straight way out of part i: its offset, or null. `any`: also past the axis of its fit.
  function out(i, any) {
    const list = waysOf(i), fitted = list.some(([, tier]) => tier === 0);
    const ranked = list.filter(([, tier]) => any || !fitted || tier === 0)
      .map(([n, tier]) => ({ n, tier, ...span(i, n) }))
      .sort((a, b) => a.tier - b.tier || a.exit - b.exit
        || head(i, b.n) - head(i, a.n));
    for (const { n, long, clear } of ranked) {
      if (test(i, n, false).first >= clear) return [dirs.list[n].w.map(v => v * long)];
    }
    return null;
  }

  // The parts of a sub-assembly that are still to go, out together along one way: a motor with its shaft.
  function together() {
    const groups = new Map();
    for (const i of todo) {
      const names = all[i].ref.split('/'), name = names.slice(0, Math.min(2, names.length - 1)).join('/');
      if (names.length > 1) (groups.get(name) ?? groups.set(name, new Set()).get(name)).add(i);
    }
    for (const group of groups.values()) {
      if (group.size < 2) continue;
      const ways = new Map([...group].flatMap(i => waysOf(i)).sort((a, b) => b[1] - a[1]));
      for (const [n] of [...ways].sort((a, b) => a[1] - b[1])) {
        if (late()) return null;
        let long = reach, clear = 0;
        for (const i of group) {
          const its = span(i, n);
          [long, clear] = [Math.max(long, its.long), Math.max(clear, its.clear)];
        }
        if ([...group].every(i => test(i, n, false, null, clear, group).first >= clear)) {
          return new Map([...group].map(i => [i, [dirs.list[n].w.map(v => v * long)]]));
        }
      }
    }
    return null;
  }

  // The parts that alone stand in the way of another that is to go.
  function holding() {
    const alone = new Map(); // part -> what it holds
    if (todo.size > 60) return alone;
    for (const i of todo) {
      if (late()) break;
      for (const [n] of waysOf(i)) {
        const { way } = test(i, n, true);
        if (way.length === 1 && todo.has(way[0])) alone.set(way[0], i);
      }
    }
    return alone;
  }

  // These come in without moving, and their copies among `from` with them.
  const still = (least, from) => new Map([...todo].filter(i => i === least || all[i].mesh === all[least].mesh && from.includes(i)).map(i => [i, []]));
  const smallest = list => list.reduce((a, b) => all[b].size < all[a].size ? b : a);

  // Two straight moves: as far as the first way goes, then another.
  function round(i) {
    for (const [n] of waysOf(i)) {
      const { first } = test(i, n, false);
      if (!(first < Infinity && first > 2)) continue;
      const one = dirs.list[n].w.map(v => v * (first - 0.5));
      for (const [m] of waysOf(i)) {
        if (Math.abs(dot(dirs.list[n].w, dirs.list[m].w)) > 0.5) continue;
        if (test(i, m, false, one, diagonal).first >= diagonal) return [one, one.map((v, k) => v + dirs.list[m].w[k] * diagonal * 0.3)];
      }
    }
    return null;
  }

  // A set that stands on nothing already there has a base, the lowest of its largest parts: it leaves last, so that
  // nothing hangs in the air before it.
  const large = Math.max(...[...todo].map(i => all[i].size)) / 1.2;
  const lowest = [...todo].filter(i => all[i].size >= large).sort((a, b) => all[a].box[0][2] - all[b].box[0][2])[0];
  const on = near.get(lowest)?.map(p => index.get(p.ref));
  const base = on?.length && on.every(j => todo.has(j)) ? lowest : undefined;

  // Does part j rest on part i: on top of it, or in a hole of it, out of which it comes below by less than i is high?
  const rests = (j, i) => {
    const a = all[j].box, b = all[i].box, top = b[1][2];
    if (a[0][2] > top + 0.5 || a[0][2] + a[1][2] <= 2 * top) return false;
    if (a[0][2] >= top - 0.5) return [0, 1].every(k => a[0][k] < b[1][k] - 0.5 && b[0][k] < a[1][k] - 0.5);
    return a[0][2] >= 2 * b[0][2] - top && all[i].size > all[j].size * 1.2 && [0, 1].every(k => a[0][k] >= b[0][k] && a[1][k] <= b[1][k]);
  };

  const rounds = [];
  const late = () => Date.now() > until;
  while (todo.size && !late()) {
    let ready = new Map();
    for (const any of [false, true]) {
      for (const i of todo) {
        if (late()) break;
        const legs = out(i, any);
        if (legs) ready.set(i, legs);
      }
      if (ready.size) break;
    }
    // What is smaller comes off first, so that it goes on after what holds it.
    // A part does not come after a smaller one that sits in or on it alone, as a key does its shaft: it stays until
    // that one has left.
    const holders = j => near.get(j).map(p => index.get(p.ref)).filter(k => present.has(k) && all[k].size > all[j].size * 1.2);
    const carries = i => near.get(i).some(p => {
      const j = index.get(p.ref);
      if (!todo.has(j) || ready.has(j)) return false;
      const held = holders(j);
      return held.length === 1 && held[0] === i;
    });
    const empty = new Map([...ready].filter(([i]) => !carries(i)));
    if (empty.size) ready = empty;
    // What carries a part that is still to go does not leave before it, so that nothing arrives before what it rests on.
    const bare = new Map([...ready].filter(([i]) => !near.get(i).some(p => {
      const j = index.get(p.ref);
      return todo.has(j) && rests(j, i);
    })));
    if (bare.size) ready = bare;
    const smaller = new Map([...ready].filter(([i]) => !near.get(i).some(p => {
      const j = index.get(p.ref);
      return ready.has(j) && all[j].size * 1.2 < all[i].size;
    })));
    ready = smaller;
    if (ready.size > 1) ready.delete(base);
    // Nothing is free. A ring or a clip that alone holds something bigger is left out first; else a sub-assembly goes as
    // one; else one part takes two moves; else one is left out: a part that holds another, or else the smallest.
    const alone = ready.size ? new Map() : holding();
    const clips = [...alone].filter(([i, held]) => all[i].thin && all[i].volume < all[held].volume).map(([i]) => i);
    if (!ready.size) ready = clips.length ? still(smallest(clips), clips) : together() ?? ready;
    if (!ready.size) {
      for (const i of todo) {
        if (late()) break;
        const legs = round(i);
        if (legs) { ready.set(i, legs); break; }
      }
    }
    if (!ready.size && !late()) {
      const from = alone.size ? [...alone.keys()] : [...todo];
      ready = still(smallest(from), from);
    }
    if (!ready.size) break;
    rounds.push(ready);
    for (const i of ready.keys()) { todo.delete(i); present.delete(i); }
  }
  if (todo.size) rounds.push(new Map([...todo].map(i => [i, []]))); // out of time
  const paths = {};
  rounds.forEach((ready, r) => { for (const [i, legs] of ready) paths[all[i].ref] = { wave: rounds.length - 1 - r, legs }; });
  return { waves: rounds.length, paths };
}

if (typeof self !== 'undefined') self.onmessage = ({ data }) => self.postMessage({ id: data.id, ...pathsFor(data) });
