// The history laid out in film time. No drawing here.
export const FPS = 30;

// What was done between two builds, per ref. `was`: the earlier name of each part that only has a new name.
export function changes(before, after) {
  const old = new Map((before?.parts ?? []).map(p => [p.ref, p])), rest = [], added = [], changed = [], was = new Map();
  for (const p of after.parts) {
    const q = old.get(p.ref);
    if (q && q.mesh.hash === p.mesh.hash && q.base.elements.every((v, i) => Math.abs(v - p.base.elements[i]) <= 1e-6)) old.delete(p.ref);
    else rest.push(p);
  }
  // The same shape at the same place under another name, as after a move in the tree or when more copies come before it in
  // the script, is neither new nor gone. Only what is left then goes by its name.
  const where = p => `${p.mesh.hash} ${p.base.elements.map(v => Math.round(v * 1e5) + 0).join()}`, there = new Map();
  for (const p of rest.length ? old.values() : []) (there.get(where(p)) ?? there.set(where(p), []).get(where(p))).push(p.ref);
  const left = rest.filter(p => {
    const name = there.get(where(p))?.pop();
    if (name !== undefined) { was.set(p.ref, name); old.delete(name); }
    return name === undefined;
  });
  for (const p of left) (old.delete(p.ref) ? changed : added).push(p.ref);
  return { added, changed, removed: [...old.values()], was };
}

// Straight-line lookup of y at x in points sorted by x.
function along(points, x, from, to) {
  let lo = 0, hi = points.length - 1;
  if (x <= points[0][from]) return points[0][to];
  if (x >= points[hi][from]) return points[hi][to];
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (points[mid][from] <= x) lo = mid; else hi = mid; }
  const a = points[lo], b = points[hi];
  return a[to] + (b[to] - a[to]) * (x - a[from]) / (b[from] - a[from] || 1);
}

// Where the model that was built last began: the history also holds the other models of this folder.
export const beginning = builds => builds.findIndex(b => b.path === builds.at(-1).path);

// options: from, to (build ids), speed or seconds, gap (null keeps the waits), camera, fps.
export function makeTimeline(history, options = {}) {
  const fps = options.fps ?? FPS;
  let builds = history.builds.filter(b => (options.from == null || b.id >= options.from) && (options.to == null || b.id <= options.to));
  if (!builds.length) return null;
  const total = builds.length, all = builds;
  const start = builds[0].time, end = builds.at(-1).time;
  const said = history.activity.filter(a => a.by === 'claude' && a.kind !== 'export' && a.time >= start - 5 && a.time <= end + 60);  // a file is not what it says
  // Also the one that was in force at the start, if it was a view of this model.
  const ours = new Set(history.builds.filter(b => b.path === builds[0].path).map(b => b.id));
  const set = history.views.findLast(v => v.time <= start);
  const views = history.views.filter(v => v.time > start && v.time <= end + 60 || v === set && ours.has(v.build));
  const gap = options.gap === undefined ? 2 : options.gap;
  const times = [...new Set([...builds, ...said, ...options.camera === 'recorded' ? views : []].map(e => Math.max(start, e.time)))].sort((a, b) => a - b);
  const waits = times.slice(1).map((t, i) => t - times[i]);
  // In a timelapse, builds that came quickly still get the time to be seen.
  const built = new Set(builds.map(b => b.time)), least = options.speed > 0 ? 0 : Math.min(0.5, 0.35 * (options.seconds || 30) / waits.length);
  const wait = (i, speed) => Math.min(Math.max(waits[i] / speed, built.has(times[i]) && built.has(times[i + 1]) ? 2 * least : least), gap ?? Infinity);
  const span = speed => waits.reduce((sum, _, i) => sum + wait(i, speed), 0);

  // At the end the model stands for a moment. A camera on the new parts needs time to go back to all of it.
  const rest = options.camera === 'follow' ? 4 : 1.5;
  let speed = options.speed, seconds, stretch = 1, hold;
  if (speed > 0) {
    hold = rest;
    seconds = span(speed) + hold;
  } else {
    seconds = options.seconds > 0 ? options.seconds : 30;
    hold = Math.min(rest, seconds * 0.2);
    const room = seconds - hold;
    // The speed at which the shortened waits fill the film.
    let lo = 1e-6, hi = 1e9;
    for (let i = 0; i < 80; i++) { const mid = Math.sqrt(lo * hi); if (span(mid) > room) lo = mid; else hi = mid; }
    speed = hi;
    const got = span(speed);
    if (got > 0) stretch = room / got;
  }

  // Every build gets at least two frames. With too many builds, step through them evenly.
  const frames = Math.max(2, Math.round(seconds * fps));
  const most = Math.max(1, Math.floor(frames / 2));
  if (options.speed > 0) seconds = Math.max(seconds, total * 2 / fps);
  else if (total > most) {
    builds = Array.from({ length: most }, (_, i) => builds[most === 1 ? total - 1 : Math.round(i * (total - 1) / (most - 1))]);
  }

  let at = 0;
  const points = [[start, 0]];
  times.slice(1).forEach((t, i) => {
    at += wait(i, speed) * stretch;
    points.push([t, at]);
  });
  const film = t => along(points, Math.max(start, t), 0, 1);
  const starts = builds.map(b => film(b.time));
  const step = 2 / fps;
  for (let i = 1; i < starts.length; i++) starts[i] = Math.max(starts[i], starts[i - 1] + step);
  for (let i = starts.length - 1; i >= 0; i--) starts[i] = Math.max(0, Math.min(starts[i], seconds - (starts.length - i) * step));

  return {
    builds, starts, seconds, hold, fps, leftOut: total - builds.length, start,
    // Where each kept build stands among all of them: the ones left out are spread evenly.
    numbers: builds.map(b => all.indexOf(b) + 1),
    said: said.map(a => ({ at: film(a.time), text: a.text })),
    views: views.filter(v => v.camera).map(v => ({ ...v, at: film(v.time) })),
    realAt: t => along(points, t, 1, 0),
    indexAt: t => { let i = 0; while (i + 1 < starts.length && starts[i + 1] <= t + 1e-9) i++; return i; },
  };
}

export function elapsed(seconds) {
  const s = Math.round(seconds), m = Math.floor(s / 60), h = Math.floor(m / 60), d = Math.floor(h / 24);
  if (d) return `${d} d ${h % 24} h`;
  if (h) return `${h} h ${m % 60} min`;
  return m ? `${m} min ${s % 60} s` : `${s} s`;
}
