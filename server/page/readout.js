// The selection in numbers: the measurement between two things, the gauges in the corner, and the note pins.
import { $, el, say } from './ui.js';
import { icon } from './icons.js';
import { length, area, mass, degrees, num, words } from './units.js';
import { app } from './store.js';
import { splitRef, partRefs, shownName, moveOf } from './refs.js';
import { isPosed } from './joints.js';
import { api } from './net.js';
import { showNote } from './log.js';

const { view } = app;
export const SHAPES = { plane: 'Flat', cylinder: 'Round', cone: 'Conical', sphere: 'Spherical', torus: 'Torus', line: 'Straight', circle: 'Circular' };

let measured = null, asked = '', drawn = null;
const sent = new Set(); // the pairs this page asked to have measured

export function clearMeasure() { measured = null; asked = ''; }
// The state also carries the answers to our own questions, which can arrive after the selection moved on.
export function showMeasure(answer) {
  const pair = `${answer?.a} ${answer?.b}`;
  if (!sent.has(pair) || pair === view.selection.join(' ')) measured = answer;
}
export const measurement = () => measured?.points ? measured : null;

export function info(ref) {
  const { part, kind, index } = splitRef(ref);
  const found = app.viewer.model?.byRef.get(part);
  if (!found) return null;
  return { part: found, kind, index, item: kind === 'face' ? found.info.faces[index] : kind === 'edge' ? found.info.edges[index] : found.info };
}

// Measurements are of the model as built, so the line is not drawn over moved or exploded parts.
const asBuilt = m => !view.explode && ![m.a, m.b].some(r => {
  const { part } = splitRef(r ?? '');
  return moveOf(view, part) || isPosed(view.pose) && app.viewer.model?.byRef.get(part)?.info.joint;
});

function askMeasure() {
  const selected = view.selection;
  // The server measures the current shapes, not an old build's.
  if (selected.length !== 2 || !app.viewer.model || measured || app.past) return;
  // What the server has measured of this build already, as when the page loads again: to ask would wake its workers.
  const known = app.state.measure;
  if (known?.a === selected[0] && known.b === selected[1]) { measured = known; return; }
  const key = `${app.viewer.model.id} ${selected.join(' ')}`;
  if (key === asked) return;
  asked = key;
  sent.add(selected.join(' '));
  api('measure', { a: selected[0], b: selected[1] }).then(r => r.json()).then(answer => {
    if (asked !== key) return;
    measured = answer;
    app.refresh();
  }).catch(error => say(`Could not measure: ${error.message}`));
}

// [label, [number, unit]] for each value between the two things.
export function measureRows() {
  const m = measurement();
  if (!m) return [];
  const rows = [];
  if (m.distance != null) rows.push(['Distance', length(m.distance)]);
  if (m.axis_distance != null) rows.push(['Axis to axis', length(m.axis_distance)]);
  if (m.angle != null) rows.push(['Angle', degrees(m.angle)]);
  const [a, b] = m.points;
  return [...rows, ...['X', 'Y', 'Z'].map((axis, i) => [`Distance in ${axis}`, length(Math.abs(b[i] - a[i]))])];
}

// The values of one face, edge or part.
export function itemRows(ref) {
  const found = info(ref);
  if (!found?.item) return [];
  const { kind, item, part } = found, rows = [];
  if (kind === 'part') {
    const { density } = app.look(part), { bbox } = part.info;
    return [['Mass', density ? mass(density * item.volume / 1000) : ['No material', '']], ...['X', 'Y', 'Z'].map((axis, i) => [`Size in ${axis}`, length(bbox[1][i] - bbox[0][i])])];
  }
  if (item.radius != null) rows.push(['Diameter', length(item.radius * 2)]);
  if (item.length != null) rows.push(['Length', length(item.length)]);
  if (item.area != null) rows.push(['Area', area(item.area)]);
  return rows;
}
export function itemName(ref) {
  const { part, kind, index, item } = info(ref) ?? {};
  const name = shownName(part?.ref ?? ref);
  return !part || kind === 'part' ? name : `${SHAPES[item?.type] ?? 'Curved'} ${kind} ${index + 1} of ${name}`;
}
export const measureNote = () => measured?.points && !asBuilt(measured) ? 'Measured as built, without moves, joints, or explode.' : '';

// ---- Mass, angle and length at the bottom right ----

const gauges = {};
export function initGauges(open) {
  for (const [id, label] of [['mass', 'Mass'], ['angle', 'Angle'], ['length', 'Length']]) {
    const text = el('span'), b = el('button', { type: 'button', onclick: () => open(id === 'mass' ? 'mass' : 'measure') }, icon(id), text);
    gauges[id] = { b, text, label };
    $('gauges').append(b);
  }
}
// `missing`: parts that count as nothing in the figure. A star marks it, and the title says how many.
function showGauge(id, value, what, missing = 0) {
  const { b, text, label } = gauges[id];
  text.textContent = value ? `${words(value)}${missing ? ' *' : ''}` : '';
  b.title = value ? `${what ?? label}: ${words(value)}${missing ? `. ${num(missing)} without material, not counted` : ''}`
    : `${label}: select ${id === 'mass' ? 'a part' : 'an edge or two faces'}`;
  b.setAttribute('aria-label', b.title);
}

export function renderReadout() {
  askMeasure();
  const m = measurement(), selected = view.selection, one = selected.length === 1 ? info(selected[0]) : null, { model } = app.viewer;
  const whole = (app.past ? app.pastBuild : app.state)?.mass;
  let grams = whole?.total, missing = whole?.missing?.length ?? 0, about = 'Mass of the model';
  if (selected.length && model) {
    // Added up once per change of the selection would be enough, but even 2,500 parts take well under a millisecond.
    const parts = partRefs(selected).map(r => model.byRef.get(r)).filter(Boolean);
    grams = parts.reduce((sum, p) => sum + (app.look(p).density ?? 0) * p.info.volume / 1000, 0);
    missing = parts.filter(p => app.look(p).density == null).length;
    about = 'Mass of the selection';
  }
  showGauge('mass', grams ? mass(grams) : null, about, missing);
  showGauge('angle', m?.angle != null ? degrees(m.angle) : null, 'Angle between them');
  const { item, kind } = one ?? {};
  showGauge('length', m?.distance != null ? length(m.distance) : kind && kind !== 'part' && item ? item.radius != null ? length(item.radius * 2) : item.length != null ? length(item.length) : null : null,
    m ? 'Distance' : item?.radius != null ? 'Diameter' : 'Length');

  const line = m && asBuilt(m) ? m.points : null, key = JSON.stringify(line);
  if (key !== drawn) { drawn = key; app.viewer.dimension(line); }
  $('dim').textContent = line ? words(length(m.distance)) + (m.angle ? `, ${num(m.angle)}°` : '') : '';
  $('dim').hidden = !line;
}

export const dimensionAt = size => {
  const [a, b] = measured.points.map(p => app.viewer.project(p, null, size));
  return [(a.x + b.x) / 2, (a.y + b.y) / 2];
};

// ---- Note pins ----

let pins = [];
export function buildPins() {
  pins = [];
  for (const note of app.state?.notes ?? []) {
    if (note.done || !app.viewer.model) continue;
    const found = note.ref && info(note.ref);
    // A face or part center is in the mesh's own place; a pin wants the model's.
    const own = found?.item?.center;
    const point = note.point ?? (own && (found.kind === 'part' ? own : found.part.center.clone().set(...own).applyMatrix4(found.part.base).toArray()));
    if (!point) continue;
    const pin = el('button', { type: 'button', className: 'pin', textContent: `${note.id}`, title: note.text, 'aria-label': `Note ${note.id}: ${note.text}` });
    pin.onclick = () => showNote(note.id);
    pins.push({ pin, note, point, part: note.ref ? splitRef(note.ref).part : null });
  }
  $('pins').replaceChildren(...pins.map(p => p.pin));
  app.viewer.request();
}

const pinPart = pin => app.viewer.model?.byRef.get(pin.part);
const pinShown = pin => app.viewer.model && pinPart(pin)?.visible !== false;

let behindTimer = 0;
export function placeOverlays() {
  for (const pin of pins) {
    pin.pin.hidden = !pinShown(pin);
    const { x, y } = app.viewer.project(pin.point, pinPart(pin));
    pin.pin.style.left = `${x}px`;
    pin.pin.style.top = `${y}px`;
  }
  if (!$('dim').hidden) {
    const [x, y] = dimensionAt();
    $('dim').style.left = `${x}px`;
    $('dim').style.top = `${y}px`;
  }
  clearTimeout(behindTimer);
  behindTimer = setTimeout(() => {
    for (const pin of pins) pin.pin.classList.toggle('behind', app.viewer.behind(pin.point, pinPart(pin)));
  }, 150);
}

// Pins and the dimension, drawn into a picture.
export function paintOverlays(ctx, size) {
  const css = getComputedStyle(document.documentElement);
  const color = name => css.getPropertyValue(name).trim();
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = '600 13px system-ui, sans-serif';
  for (const pin of pins.filter(pinShown)) {
    const { x, y } = app.viewer.project(pin.point, pinPart(pin), size);
    ctx.globalAlpha = app.viewer.behind(pin.point, pinPart(pin)) ? 0.3 : 1;
    ctx.beginPath();
    ctx.arc(x, y, 12, 0, Math.PI * 2);
    ctx.fillStyle = color('--accent');
    ctx.strokeStyle = color('--raised');
    ctx.lineWidth = 2;
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = color('--raised');
    ctx.fillText(pin.note.id, x, y);
  }
  ctx.globalAlpha = 1;
  if ($('dim').hidden) return;
  const [x, mid] = dimensionAt(size), y = mid - 18, text = $('dim').textContent, w = ctx.measureText(text).width + 12;
  ctx.fillStyle = color('--raised');
  ctx.strokeStyle = color('--select');
  ctx.lineWidth = 1;
  ctx.fillRect(x - w / 2, y - 10, w, 20);
  ctx.strokeRect(x - w / 2, y - 10, w, 20);
  ctx.fillStyle = color('--ink');
  ctx.fillText(text, x, y);
}
