// A film: every frame drawn at its exact time, encoded to H.264 and packed as MP4.
import * as THREE from 'three';
import { Muxer, ArrayBufferTarget } from './vendor/mp4-muxer.mjs';
import { createViewer, STUDIO } from './viewer.js';
import { createReplay } from './replay.js';
import { makeTimeline, beginning, elapsed } from './timeline.js';
import { between, basis, look } from './camera.js';
import { SHAPES, kindOf } from './marks.js';
import { faceColors, resolve, groupsFor } from './looks.js';
import { isPosed, limitsOf, placer, valueOf, within } from './joints.js';
import { loadRun } from './simulation.js';
import { loadBuild } from './meshes.js';
import { findSteps, lengthOf, made, tracksOf } from './steps.js';
import { api } from './net.js';
import { app } from './store.js';
import * as refs from './refs.js';

const FOV = 18;
const TALL = Math.tan(FOV * Math.PI / 360);
// How much of the frame the model fills at most.
const WIDE = 0.86, HIGH = 0.73;
const ORBIT_SPEED = 6; // degrees a second
const LEG = 2; // seconds from one pose to the next
const SOFT = 0.25; // seconds: how softly the floor and its shadow follow what comes and goes
const NEAREST = 0.4; // how close the camera goes to new parts, as a share of its distance from the whole model
export const AHEAD = 2; // seconds the camera sees a build coming

export const codecFor = ([w, h]) => w * h > 2_100_000 ? 'avc1.640033' : 'avc1.640028';
export const bitrateFor = ([w, h], fps) => Math.round(w * h * fps * 0.13);

export async function canEncode(size, fps = 30) {
  if (!('VideoEncoder' in window)) return false;
  const config = { codec: codecFor(size), width: size[0], height: size[1], bitrate: bitrateFor(size, fps), framerate: fps };
  return !!(await VideoEncoder.isConfigSupported(config).catch(() => null))?.supported;
}

// Hidden pages slow timers; a message does not wait.
const breathe = () => new Promise(done => {
  const channel = new MessageChannel();
  channel.port1.onmessage = () => { channel.port1.close(); done(); };
  channel.port2.postMessage(null);
});

// ---- Camera ----

export const plain = { camera: null, hidden: [], ghost: [], highlight: {}, selection: [], section: null, explode: 0, mode: 'shaded', compare: 0, moves: {}, pose: {} };

// The recorded camera, averaged over 0.8 s so that it glides.
function recordedAt(views, t) {
  const at = time => {
    let i = 0;
    while (i + 1 < views.length && views[i + 1].at <= time) i++;
    const a = views[i], b = views[i + 1];
    return b && time > a.at ? between(a.camera, b.camera, (time - a.at) / (b.at - a.at)) : a.camera;
  };
  let out = at(t - 0.4);
  for (let k = 1; k < 9; k++) out = between(out, at(t - 0.4 + k * 0.1), 1 / (k + 1));
  return out;
}

const nameOf = label => refs.nameOf?.(label) ?? { number: null, name: label };
const stem = build => build.name.replace(/\.[^.]*$/, '');

// How the finished machine runs: through these poses, or with `true` each joint through its range, and back to as
// built. Null when nothing can move.
export function runOf({ joints = [], parts }, poses) {
  if (poses === true) poses = joints.filter(j => !j.follows && (j.limits || j.kind === 'hinge'))
    .flatMap(j => [...[...limitsOf(j)].reverse().filter(Boolean).map(value => ({ [j.name]: value })), {}]);
  if (!joints.length || !poses.length) return null;
  const named = new Map(joints.map(j => [j.name, j])), stops = [{}, ...poses, {}], legs = stops.length - (isPosed(poses.at(-1)) ? 1 : 2);
  const each = Math.min(LEG, 60 / legs), seconds = legs * each;
  const names = joints.filter(j => !j.follows).map(j => j.name), value = (n, name) => stops[n][name] ?? 0;
  const legAt = t => Math.min(legs - 1, Math.max(0, Math.floor(t / each)));
  const at = t => {
    const n = legAt(t), k = ease(t / each - n);
    return { pose: Object.fromEntries(names.map(name => [name, value(n, name) + (value(n + 1, name) - value(n, name)) * k])) };
  };
  const told = t => {
    const n = legAt(t), { pose } = at(t);
    return names.filter(name => value(n, name) !== value(n + 1, name))
      .map(name => `${nameOf(name).name} ${Math.round(valueOf(named, name, pose))}${named.get(name).kind === 'hinge' ? '°' : ' mm'}`).join(', ');
  };
  return { seconds, at, told, boxes: roomOf({ joints, parts }, { seconds, at }, legs * 12) };
}

// The room a run needs: a box round all that moves as one, at every step of the way. What flies off is let go.
function roomOf({ joints = [], parts }, { seconds, at }, steps) {
  const named = new Map(joints.map(j => [j.name, j])), loose = (at(0).free ?? []).map(([ref]) => ref);
  const bodies = new Map(), all = new THREE.Box3();
  for (const { ref, joint, bbox } of parts) {
    const n = loose.findIndex(above => within(ref, above)), key = n < 0 ? joint : n;
    if (!bodies.has(key)) bodies.set(key, { ref, joint, box: new THREE.Box3() });
    bodies.get(key).box.union(new THREE.Box3(...bbox.map(corner => new THREE.Vector3(...corner))));
  }
  for (const { box } of bodies.values()) all.union(box);
  const near = all.clone().expandByScalar(all.getSize(new THREE.Vector3()).length()), boxes = [];
  for (let k = 0; k <= steps; k++) {
    const place = placer(named, at(k / steps * seconds));
    for (const { ref, joint, box } of bodies.values()) {
      const moved = place(ref, joint), now = moved ? box.clone().applyMatrix4(moved) : box;
      if ((moved || !k) && near.intersectsBox(now)) boxes.push(now);
    }
  }
  return boxes;
}

// The last simulation, as a film shows it.
async function simulated(model, { id }) {
  const run = await loadRun(id);
  return { ...run, told: t => `Simulation, ${Math.min(run.seconds, t).toFixed(1)} s`, boxes: roomOf(model, run, 120) };
}

// The parts of a build that show how they were made, found first where they are missing.
async function traced(id, { progress, signal }) {
  const { parts } = await loadBuild('model', id);
  let last = 0;
  const found = await findSteps(id, [...new Set(parts.filter(made).map(p => p.mesh.hash))], {
    alive: () => !signal?.aborted,
    // The server ends a film that says nothing for 60 s.
    tick: () => Date.now() - last >= 5000 && (last = Date.now(), progress?.(0)),
  });
  signal?.throwIfAborted();
  if (found.job?.error) throw new Error(`could not find the steps: ${found.job.error}`);
  return tracksOf(parts.filter(made), found.steps);
}

// One run that plays the steps of these parts, alone, and then, after 1 s, what `then` runs.
function chapter(tracks, then) {
  const length = lengthOf(tracks), steps = then ? length + 1 : length;
  const after = s => then && s >= steps;
  return {
    seconds: then ? steps + then.seconds : steps,
    at: s => after(s) ? then.at(s - steps) : { stage: s, section: null, hidden: [], ghost: [], explode: 0, pose: {} },
    told: s => after(s) ? then.told(s - steps) : 'How the parts were made',
    boxes: [...tracks.map(t => t.box.clone().applyMatrix4(t.part.world)), ...then?.boxes ?? []],
  };
}

// The timeline of a film, with the model's own name, and after the last build how parts were made (`traced` answers
// the tracks) and the machine that runs.
export async function layOut(history, options, traced) {
  const timeline = makeTimeline(history, options);
  if (!timeline) return null;
  const build = timeline.builds.at(-1), model = await (await api(`model.json?b=${build.id}`)).json();
  timeline.own = refs.modelName(model.parts) ?? nameOf(stem(build));
  const { simulation } = app.state;
  if (options.motion === 'simulation' && !(simulation?.build === build.id && simulation.summary)) throw new Error('the simulation is of another build');
  const motion = options.motion === 'simulation' ? await simulated(model, simulation)
    : options.motion ? runOf(model, options.motion) : null;
  const tracks = traced ? await traced(build.id) : [];
  // `seconds` is the history and the motion: the history gets what the motion leaves, and no less than a fifth.
  // How the parts were made comes on top.
  const whole = options.seconds > 0 ? options.seconds : 30;
  const shown = !motion || options.speed > 0 ? timeline
    : Object.assign(makeTimeline(history, { ...options, seconds: Math.max(whole - motion.seconds - 1, whole / 5) }), { own: timeline.own });
  if (!tracks.length) return withRun(shown, motion);
  shown.tracks = tracks;
  return withRun(shown, chapter(tracks, motion));
}
export const withRun = (timeline, run) => run ? Object.assign(timeline, { run, built: timeline.seconds, seconds: timeline.seconds + run.seconds + 1, hold: 1 }) : timeline;

// Where the specs table goes, at the top right. Its rows are fixed, so that nothing moves as values change.
function table(timeline, [w, h]) {
  const unit = Math.min(w, h) / 1080, edge = Math.round(44 * unit);
  const { number } = timeline.own;
  const rows = [...number ? ['Number'] : [], 'Size', 'Mass', 'Parts', 'Builds', 'Time'];
  const width = Math.round(365 * unit), row = Math.round(40 * unit);
  return { unit, edge, rows, width, row, number, x: w - edge - width, y: edge, height: row * rows.length };
}

// The part of the frame, in -1 to 1 both ways, that the model may fill: clear of the table and the text.
function safeArea(timeline, size, specs) {
  const [w, h] = size;
  const area = { wide: WIDE, bottom: -HIGH, top: HIGH };
  if (!specs) return area;
  const box = table(timeline, size), gap = 20 * box.unit;
  if (w > h) area.wide = Math.min(WIDE, (box.x - gap) * 2 / w - 1);
  else area.top = Math.min(HIGH, 1 - (box.y + box.height + gap) * 2 / h);
  return area;
}

// The view to draw film time t with, in perspective through a long lens. The camera option sets the
// direction and what is in frame: the whole model of the time (orbit, grow, recorded), the largest one of
// the film (still), or the new parts (follow). `current` is the page's camera, for still and grow.
// `boxesOf(i, fresh)` gives the part boxes of build i, or only of the parts that are new or changed in it.
export function viewAt(timeline, t, options, size, current, boxesOf) {
  const how = options.camera, own = how === 'still' || how === 'grow', closer = how === 'follow', follows = how === 'recorded' && timeline.views.length;
  const aimAt = own ? () => current : follows ? t => recordedAt(timeline.views, t) : t => turned(t, timeline.seconds);
  // Cuts and hidden parts came and went while the work was done: only the recorded camera shows them.
  const { camera: _, build, time, at, ...kept } = follows ? timeline.views.findLast(v => v.time <= timeline.realAt(t)) ?? {} : {};
  // still and grow take only their angle from the window (`current`), not its explode, colors, or see-through parts.
  const base = { ...plain, ...kept };
  const area = safeArea(timeline, size, options.specs !== false);
  // Each build has one place for the camera, good for all the time it shows. The camera glides from one
  // to the next, ahead of the build, so that the frame is wide enough before a part appears.
  const target = new THREE.Vector3(), { seconds, run, built = seconds, places = timeline.places = new Map() } = timeline;
  // After the last new parts, the whole model, and then room for it to run.
  const count = timeline.starts.length, still = how === 'still';
  const starts = [...timeline.starts, ...closer ? [built - 0.5] : [], ...run && !still ? [built] : []];
  let distance = 0, sum = 0;
  for (let i = timeline.indexAt(t); i < starts.length && (starts[i] < t + AHEAD || !sum); i++) {
    const share = glide((starts[i + 1] ?? Infinity) - t) - (i ? glide(starts[i] - t) : 0);
    const boxes = places.has(i) ? null : still ? [...largest(timeline.builds), ...run?.boxes ?? []]
      : run && i === starts.length - 1 ? run.boxes : boxesOf(Math.min(i, count - 1));
    if (boxes) {
      // An orbit fits the whole turn, so that it moves back only when the model grows.
      const part = follows || closer, from = part ? Math.max(0, starts[i] - AHEAD) : 0, to = part ? starts[i + 1] ?? seconds : seconds;
      const aims = Array.from({ length: 13 }, (_, k) => aimAt(from + (to - from) * k / 12));
      const all = framed(aims, boxes, size, area), near = closer && i < count && framed(aims, boxesOf(i, true), size, area);
      places.set(i, near ? { target: near.target, distance: Math.max(near.distance, all.distance * NEAREST) } : all);
    }
    const place = places.get(i);
    if (!place || share <= 0) continue;
    target.addScaledVector(place.target, share);
    distance += place.distance * share;
    sum += share;
  }
  target.divideScalar(sum || 1);
  distance = distance / (sum || 1) || 100;
  const { f, u } = basis(aimAt(t));
  // Looking a little lower puts the model higher in the frame.
  target.addScaledVector(u, -(area.top + area.bottom) / 2 * TALL * distance);
  const camera = { target: target.toArray(), position: target.clone().addScaledVector(f, -distance).toArray(), up: u.toArray(),
    height: 2 * distance * TALL, projection: 'perspective', fov: FOV };
  return { ...base, ...run && t >= built ? run.at(t - built) : {}, camera };
}

// One box round every build of the film.
const largest = builds => [builds.reduce((box, { summary }) =>
  summary?.bbox ? box.union(new THREE.Box3(...summary.bbox.map(corner => new THREE.Vector3(...corner)))) : box, new THREE.Box3())];

// How much of the glide is done `left` seconds before its end: 0 to 1, without a start or a stop to notice.
function glide(left) {
  return ease(left / AHEAD);
}
function ease(share) {
  const k = Math.min(1, Math.max(0, share));
  return k * k * k * (k * (6 * k - 15) + 10);
}

// Turns slowly round the model, from low over the ground and rising a little.
function turned(t, seconds) {
  // It ends on a three-quarter view, which shows the most of a model and looms the least.
  const around = ((t - seconds) * ORBIT_SPEED - 55) * Math.PI / 180, above = (25 + 4 * t / seconds) * Math.PI / 180;
  const direction = [Math.cos(above) * Math.cos(around), Math.cos(above) * Math.sin(around), Math.sin(above)];
  return look({ position: [0, -1, 0], target: [0, 0, 0], up: [0, 0, 1], height: 100, projection: 'orthographic' }, direction, [0, 0, 1]);
}

// Where to look, and from how far, so that the parts fill the area from all these directions. Null when there is nothing.
function framed(aims, boxes, [w, h], area) {
  if (!boxes.length) return null;
  const tall = TALL * (area.top - area.bottom) / 2, wide = TALL * w / h * area.wide;
  const points = [], all = new THREE.Box3(), p = new THREE.Vector3();
  for (const box of boxes) {
    all.union(box);
    for (let i = 0; i < 8; i++) points.push(new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z));
  }
  const far = ({ f, r, u }, target) => points.reduce((most, point) => {
    p.subVectors(point, target);
    return Math.max(most, Math.max(Math.abs(p.dot(r)) / wide, Math.abs(p.dot(u)) / tall) - p.dot(f));
  }, 1);
  const views = aims.map(basis), target = new THREE.Vector3();
  // Perspective makes the near half larger: fit, center what is seen, and fit again.
  for (const view of views) {
    const { f, r, u } = view, center = all.getCenter(new THREE.Vector3());
    for (let pass = 0; pass < 2; pass++) {
      const distance = far(view, center), low = [Infinity, Infinity], high = [-Infinity, -Infinity];
      for (const point of points) {
        p.subVectors(point, center);
        const near = distance + p.dot(f);
        [p.dot(r) / near, p.dot(u) / near].forEach((v, k) => { low[k] = Math.min(low[k], v); high[k] = Math.max(high[k], v); });
      }
      center.addScaledVector(r, (low[0] + high[0]) / 2 * distance).addScaledVector(u, (low[1] + high[1]) / 2 * distance);
    }
    target.addScaledVector(center, 1 / views.length);
  }
  return { target, distance: Math.max(...views.map(view => far(view, target))) };
}

// ---- One frame ----

// A viewer of its own, so that the page stays usable while a film is made.
export function makeStudio(background, colors) {
  const canvas = document.createElement('canvas');
  const viewer = createViewer(canvas, () => {}, () => {});
  viewer.manual = true;
  viewer.studio = true;
  const materials = app.materials;
  viewer.lookOf = part => ({ ...resolve(part.info, app.state?.look, materials, groupsFor(colors, viewer.model)), faces: faceColors(part.ref, app.state?.look) });
  viewer.background(...STUDIO[background === 'dark' ? 'dark' : 'light']);
  return { canvas, viewer };
}

const mass = grams => grams < 1000 ? `${grams.toFixed(grams < 10 ? 1 : 0)} g` : `${(grams / 1000).toFixed(2)} kg`;

function fit(ctx, text, width) {
  if (ctx.measureText(text).width <= width) return text;
  let cut = text.length;
  while (cut > 1 && ctx.measureText(`${text.slice(0, cut)}…`).width > width) cut--;
  return `${text.slice(0, cut)}…`;
}

function changed(change) {
  return ['added', 'changed', 'removed'].filter(k => change?.[k]?.length)
    .map(k => change[k].length === 1 ? `${nameOf(change[k][0].split('/').at(-1)).name} ${k}` : `${change[k].length} parts ${k}`).join(', ');
}

// Caption and timeline at the bottom left, the model's name at the top left. No boxes: a soft shade
// carries one line on what is being done, above a hairline with a mark per build.
function captions(ctx, timeline, t, [w, h], dark) {
  const unit = Math.min(w, h) / 1080, size = Math.round(26 * unit), edge = Math.round(44 * unit);
  const i = timeline.indexAt(t), build = timeline.builds[i];
  const { ink, quiet, ground } = tones(dark);

  const shade = ctx.createLinearGradient(0, h - 190 * unit, 0, h);
  shade.addColorStop(0, `${ground}00`);
  shade.addColorStop(1, `${ground}f2`);
  ctx.fillStyle = shade;
  ctx.fillRect(0, h - 190 * unit, w, 190 * unit);

  // All text stands on the alphabetic baseline: the em box is not centered on the letters.
  ctx.textBaseline = 'alphabetic';
  ctx.textAlign = 'left';
  ctx.font = font(600, Math.round(30 * unit));
  ctx.fillStyle = ink;
  // Its capitals start level with the top of the table. Short of the table, which shares that edge.
  const { name } = build.path === timeline.builds.at(-1).path ? timeline.own : nameOf(stem(build));
  ctx.fillText(fit(ctx, name, w / 2), edge, edge + Math.round(capOf(ctx)));

  const rule = h - edge;
  marks(ctx, timeline, t, i, { x: edge, y: rule, width: w - edge * 2, unit, ink, quiet, ground });

  // What Claude said it was doing; else what this build changed.
  const said = t >= timeline.built ? timeline.run.told(t - timeline.built) : timeline.said.findLast(s => s.at <= t + 1e-9 && t - s.at < 6)?.text ?? changed(build.change);
  if (t >= timeline.seconds - timeline.hold || !said) return;
  ctx.fillStyle = ink;
  ctx.font = font(500, size);
  // The lowest descender stays this far above the marks.
  const baseline = rule - 7 * unit - 10 * unit - ctx.measureText('gjpqy').actualBoundingBoxDescent;
  ctx.fillText(fit(ctx, String(said).replace(/\s+/g, ' ').replace(/\b[A-Z]{2,}-\d+ (?=[A-Z])/g, ''), w - edge * 2), edge, Math.round(baseline));
}

// The line fills as the film runs, with one mark per build on it; i is the build now shown.
function marks(ctx, timeline, t, i, { x, y, width, unit, ink, quiet, ground }) {
  const line = Math.max(1, Math.round(2 * unit)), top = Math.round(y - line / 2);
  ctx.fillStyle = quiet;
  ctx.globalAlpha = 0.45;
  ctx.fillRect(x, top, width, line);
  ctx.globalAlpha = 1;
  ctx.fillStyle = ink;
  ctx.fillRect(x, top, width * Math.min(1, t / timeline.seconds), line);
  const at = timeline.starts.map(start => x + width * start / timeline.seconds);
  at.forEach((px, n) => {
    const color = n <= i ? ink : quiet;
    // Marks that would touch are plain ticks.
    if (Math.min(px - (at[n - 1] ?? -Infinity), (at[n + 1] ?? Infinity) - px) < 20 * unit) {
      ctx.fillStyle = color;
      ctx.fillRect(Math.round(px), y - 4 * unit, Math.max(1, unit), 8 * unit);
      return;
    }
    const kind = kindOf(timeline.builds[n], timeline.builds[n - 1]), shape = new Path2D(SHAPES[kind]);
    ctx.save();
    ctx.translate(px, y);
    ctx.scale(1.2 * unit, 1.2 * unit);   // about 12 px across at 1080p
    // A gap in the line, or a minus would be lost in it.
    ctx.fillStyle = ground;
    ctx.beginPath();
    ctx.arc(0, 0, 8, 0, 2 * Math.PI);
    ctx.fill();
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineWidth = kind === 'removed' ? 3 : 1.75;   // a thin minus reads as part of the line
    ctx.lineCap = 'round';
    if (kind === 'changed' || kind === 'same') ctx.fill(shape);
    else ctx.stroke(shape);
    ctx.restore();
  });
}

const capOf = ctx => ctx.measureText('H').actualBoundingBoxAscent;

// The figures, set out like the title block of a drawing.
function specs(ctx, timeline, t, size, dark) {
  const box = table(timeline, size), { x, y, width, row, unit } = box;
  const i = timeline.indexAt(t), build = timeline.builds[i];
  const { ink, quiet, wash } = tones(dark);
  const summary = build.summary, total = build.mass?.total;
  const values = {
    Number: box.number,
    Size: summary?.bbox ? `${summary.bbox[1].map((v, k) => Math.round(v - summary.bbox[0][k])).join(' × ')} mm` : '-',
    Mass: total ? mass(total) : '-',
    Parts: summary ? summary.parts.toLocaleString('en-US') : '-',
    Builds: String(timeline.numbers[i]),
    Time: elapsed(timeline.realAt(t) - timeline.start),
  };
  const line = Math.max(1, Math.round(unit)), split = Math.round(112 * unit);
  // Label, figure and unit share one baseline, which centers the capitals between the rules. The
  // space left above them is also the space at the sides.
  ctx.font = font(500, Math.round(22 * unit));
  const cap = capOf(ctx), baseline = Math.round((row + line + cap) / 2), pad = baseline - line - Math.round(cap);
  ctx.fillStyle = `${wash}b3`;
  ctx.fillRect(x, y, width, box.height);
  ctx.fillStyle = quiet;
  ctx.globalAlpha = 0.45;
  for (let n = 0; n <= box.rows.length; n++) ctx.fillRect(x, y + n * row, width, line);
  for (const at of [x, x + split, x + width - line]) ctx.fillRect(at, y, line, box.height);
  ctx.globalAlpha = 1;
  ctx.textBaseline = 'alphabetic';
  box.rows.forEach((label, n) => {
    const at = y + n * row + baseline;
    ctx.textAlign = 'left';
    // The same size as the figures, so that both are centered by the one baseline.
    ctx.font = font(400, Math.round(22 * unit));
    ctx.fillStyle = quiet;
    ctx.fillText(label, x + line + pad, at);
    // Units are quiet; a part number is a name, not a figure with a unit.
    const runs = label === 'Number' ? [values[label]] : values[label].split(/([a-z]+)/).filter(Boolean);
    let px = Math.round(22 * unit), right = x + width - line - pad;
    ctx.font = font(500, px);
    const room = right - (x + split + line + pad), wide = ctx.measureText(values[label]).width;
    if (wide > room) ctx.font = font(500, Math.floor(px * room / wide));
    ctx.textAlign = 'right';
    for (const run of runs.reverse()) {
      ctx.fillStyle = label !== 'Number' && /^[a-z]+$/.test(run) ? quiet : ink;
      ctx.fillText(run, right, at);
      right -= ctx.measureText(run).width;
    }
  });
}

const tones = dark => ({ ink: dark ? '#eef1f4' : '#1e242b', quiet: dark ? '#b4bdc8' : '#4c5663', wash: STUDIO[dark ? 'dark' : 'light'][0], ground: STUDIO[dark ? 'dark' : 'light'][1] });
const font = (weight, px) => `${weight} ${px}px system-ui, "Segoe UI", sans-serif`;

// Draws film time t onto ctx at `size`.
export async function drawFrame(studio, replay, t, options, size, current, ctx) {
  await replay.prepare(t);
  const view = viewAt(replay.timeline, t, options, size, current, replay.boxes);
  studio.viewer.cam = view.camera;
  // Only from one frame to the next: a preview that jumps in time shows that time as it is.
  studio.viewer.ease = t > studio.at && t - studio.at < 0.5 ? 1 - Math.exp((studio.at - t) / SOFT) : 1;
  studio.at = t;
  replay.draw(t, view);
  ctx.drawImage(studio.viewer.frameAt(...size), 0, 0, ...size);
  const dark = options.background === 'dark';
  if (options.captions !== false) captions(ctx, replay.timeline, t, size, dark);
  if (options.specs !== false) specs(ctx, replay.timeline, t, size, dark);
}

export function disposeStudio(studio) {
  studio.viewer.dispose();
}

// ---- The film ----

// history: GET /api/history. progress(done 0..1) may throw to stop. Answers { blob, seconds, frames, leftOut }, and with
// options.steps also `stepped`, how many parts show how they were made.
export async function makeFilm(history, options, { progress, signal, stall = 60 } = {}) {
  const size = (options.size ?? [1920, 1080]).map(v => v - v % 2), fps = options.fps ?? 30;
  if (!await canEncode(size, fps)) throw new Error('This browser cannot encode H.264 video, so it cannot make a film.');
  const timeline = await layOut(history, { ...options, from: options.from ?? history.builds[beginning(history.builds)]?.id },
    options.steps && (id => traced(id, { progress, signal })));
  if (!timeline) throw new Error('There is no build to film yet.');
  const studio = makeStudio(options.background, options.colors);
  const replay = createReplay(studio.viewer, timeline, AHEAD, true);
  // In plain memory: an encoder that has to fetch each picture from a busy graphics chip can take seconds for one.
  const canvas = new OffscreenCanvas(...size), ctx = canvas.getContext('2d', { willReadFrequently: true });
  const current = app.viewer.cam;
  // shortcut: the file is held in memory until it is saved; write it in pieces if films pass a few hundred MB.
  const muxer = new Muxer({ target: new ArrayBufferTarget(), video: { codec: 'avc', width: size[0], height: size[1], frameRate: fps }, fastStart: 'in-memory' });
  let failed = null;
  // A film of Claude's has no Cancel: an encoder that has stopped must end it by itself.
  const stalled = () => new Error('The video encoder stopped taking pictures. Make the film again.');
  const encoder = new VideoEncoder({ output: (chunk, meta) => muxer.addVideoChunk(chunk, meta), error: e => { failed = e; } });
  try {
    encoder.configure({ codec: codecFor(size), width: size[0], height: size[1], bitrate: bitrateFor(size, fps), framerate: fps });
    const frames = Math.max(1, Math.round(timeline.seconds * fps));
    for (let i = 0; i < frames; i++) {
      if (signal?.aborted) throw new DOMException('Canceled', 'AbortError');
      if (failed) throw failed;
      if (studio.viewer.lost()) throw new Error('The graphics context was lost. Make the film again.');
      await drawFrame(studio, replay, i / fps, options, size, current, ctx);
      const picture = new VideoFrame(canvas, { timestamp: Math.round(i * 1e6 / fps), duration: Math.round(1e6 / fps) });
      try { encoder.encode(picture, { keyFrame: i % (fps * 2) === 0 }); }
      finally { picture.close(); }  // also when a failed encoder refuses it
      // An encoder that fails takes nothing off its queue: look again each second, so that its error is told.
      let queued = encoder.encodeQueueSize, since = performance.now();
      while (!failed && encoder.encodeQueueSize > 8) {
        if (signal?.aborted) throw new DOMException('Canceled', 'AbortError');
        await new Promise(done => { encoder.addEventListener('dequeue', done, { once: true }); setTimeout(done, 1000); });
        if (encoder.encodeQueueSize < queued) { queued = encoder.encodeQueueSize; since = performance.now(); }
        else if (performance.now() - since > stall * 1000) throw stalled();
      }
      if (i % 15 === 0) await progress?.((i + 1) / frames);
      await breathe();
    }
    // A stalled encoder never ends its flush either, and Cancel still has to get out.
    let late;
    await Promise.race([encoder.flush(), new Promise((_, stop) => {
      late = setTimeout(() => stop(stalled()), stall * 1000);
      const cancel = () => stop(new DOMException('Canceled', 'AbortError'));
      if (signal?.aborted) cancel(); else signal?.addEventListener('abort', cancel, { once: true });
    })]).finally(() => clearTimeout(late));
    if (failed) throw failed;
    muxer.finalize();
    return { blob: new Blob([muxer.target.buffer], { type: 'video/mp4' }), seconds: frames / fps, frames, leftOut: timeline.leftOut,
      stepped: options.steps ? timeline.tracks?.length ?? 0 : undefined };
  } catch (error) {
    throw failed ?? error;  // what a failed encoder says next is only that it is closed
  } finally {
    if (encoder.state !== 'closed') encoder.close();
    replay.forget();
    disposeStudio(studio);
    app.sweep();
  }
}
