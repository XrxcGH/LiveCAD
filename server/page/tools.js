// The dialogs of the other tools. Each shows what it does at once; the header keeps or cancels it.
import { $, el, button, openDialog, closeDialog, dialogId, say } from './ui.js';
import { num, length, lengthField, fromLength, volume, words } from './units.js';
import { app } from './store.js';
import { splitRef, partRefs, shownName, moveOf } from './refs.js';
import { api, downloadUrl } from './net.js';
import { info, measureRows, measureNote, itemRows, itemName } from './readout.js';
import { centerOf } from './meshes.js';
import { give, named, restore } from './lookui.js';

// Where a dialog opens: at the top left of the view, or in the corner that covers the least of the selection.
export function dialogPlace(w, h) {
  const { clientWidth, clientHeight } = $('stage'), top = 8 + $('strips').offsetHeight, { offsetTop, offsetHeight } = $('navigator');
  const right = Math.max(0, clientWidth - w - 8), low = Math.max(top, clientHeight - h - 8), corners = [[Math.min(8, right), top], [Math.min(8, right), low], [right, Math.min(offsetTop + offsetHeight + 8, low)], [right, low]];
  const refs = partRefs(app.view.selection), box = refs.length && app.viewer.model ? app.viewer.boxOf(refs) : null;
  if (!box || box.isEmpty()) return corners[0];
  const points = Array.from({ length: 8 }, (_, i) => app.viewer.project([i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z]));
  const span = k => [Math.min(...points.map(p => p[k])), Math.max(...points.map(p => p[k]))], [x0, x1] = span('x'), [y0, y1] = span('y');
  const covers = ([x, y]) => Math.max(0, Math.min(x + w, x1) - Math.max(x, x0)) * Math.max(0, Math.min(y + h, y1) - Math.max(y, y0));
  // A sliver under the dialog does no harm.
  return corners.find(c => covers(c) < 0.1 * (x1 - x0) * (y1 - y0)) ?? corners.sort((a, b) => covers(a) - covers(b))[0];
}

const changed = () => app.refresh();
const off = changes => button('Turn off', () => { app.update(changes); closeDialog(true); changed(); });
const form = (...pairs) => el('div', { className: 'form' }, ...pairs.flatMap(([label, node, unit]) => [el('span', { textContent: label }),
  unit ? el('span', { className: 'with' }, node, el('span', { className: 'u', textContent: unit })) : node]));
const buttons = (...nodes) => el('div', { className: 'buttons' }, ...nodes);
const about = text => el('p', { className: 'small', textContent: text });
const segments = (label, items) => el('div', { className: 'seg', role: 'group', 'aria-label': label }, ...items);

// ---- Section, explode, compare ----

// How far a box goes along an axis: that of the parts as they are shown, unless another is given.
const axisRange = (axis, box = app.viewer.boxOf([])) => {
  const i = 'xyz'.indexOf(axis);
  return box.isEmpty() ? [-100, 100] : [box.min.getComponent(i), box.max.getComponent(i)];
};
// Through what is selected first, where it is shown, or through the middle of the model.
function middle(axis) {
  const found = info(app.view.selection[0] ?? ''), { part, kind, item } = found?.part.visible ? found : {}, [a, b] = axisRange(axis, part?.worldBox);
  const at = item && kind !== 'part' ? centerOf(part.mesh, item).applyMatrix4(part.world)[axis] : a;
  // Along an outer face, or through the far axis of a gentle curve, the cut would miss the part.
  return Math.round((at > a + 0.01 && at < b - 0.01 ? at : (a + b) / 2) * 100) / 100;
}
// Keep the half that turns its cut face to the camera.
const facing = axis => app.viewer.cam.position['xyz'.indexOf(axis)] < app.viewer.cam.target['xyz'.indexOf(axis)];
const fresh = axis => ({ axis, offset: middle(axis), flip: facing(axis) });
export const setSection = changes => app.update({ section: { ...app.view.section ?? fresh('x'), ...changes } });
// How far the arrow on the cut goes; it is there while this dialog is open.
export const cutRange = () => dialogId() === 'section' && app.view.section ? axisRange(app.view.section.axis) : null;

export function sectionDialog(axis) {
  const before = app.view.section;
  if (!before || axis) app.update({ section: fresh(axis ?? 'x') });
  const axes = [...'xyz'].map(a => button(a.toUpperCase(), () => setSection(fresh(a)), { title: `Cut across ${a.toUpperCase()}` }));
  const flip = button('Flip', () => setSection({ flip: !app.view.section?.flip }));
  const slider = el('input', { type: 'range', 'aria-label': 'Section position', oninput: () => setSection({ offset: Number(slider.value) }) });
  const field = el('input', { type: 'number', step: 'any', 'aria-label': 'Section position', onchange: () => setSection({ offset: fromLength(field.value) }) });
  openDialog({
    id: 'section', title: 'Section view',
    body: [form(['Across', segments('Axis', axes)], ['Position', field, length(0)[1]]), slider, buttons(flip, off({ section: null }))],
    cancel: () => app.update({ section: before }),
    sync() {
      const s = app.view.section;
      if (!s) return;
      const [min, max] = axisRange(s.axis);
      Object.assign(slider, { min, max, step: (max - min) / 500 || 1 });
      slider.value = s.offset;
      if (document.activeElement !== field) field.value = lengthField(s.offset);
      axes.forEach((b, i) => b.setAttribute('aria-pressed', 'xyz'[i] === s.axis));
      flip.setAttribute('aria-pressed', s.flip);
    },
  });
}

export function explodeDialog() {
  const before = app.view.explode;
  if (!before) app.update({ explode: 0.5 });
  const slider = el('input', { type: 'range', min: 0, max: 1, step: 0.01, 'aria-label': 'Distance', oninput: () => app.update({ explode: Number(slider.value) }) });
  openDialog({
    id: 'explode', title: 'Exploded view', body: [form(['Distance', slider]), buttons(off({ explode: 0 }))],
    cancel: () => app.update({ explode: before }),
    sync() { slider.value = app.view.explode; },
  });
}

export function compareDialog() {
  if (app.state?.build.previous == null) return say('There is no earlier build to compare yet.');
  const before = app.view.compare;
  if (!before) app.update({ compare: 0.5 });
  // Stays just above 0 so that dragging to "New" does not end the comparison.
  const slider = el('input', { type: 'range', min: 0, max: 1, step: 0.01, 'aria-label': 'Fade from new to earlier version',
    oninput: () => app.update({ compare: Math.max(0.001, Number(slider.value)) }) });
  const text = el('p');
  const key = (className, label) => el('span', {}, el('i', { className: `key ${className}` }), label);
  openDialog({
    id: 'compare', title: 'Compare with the earlier build',
    body: [el('div', { className: 'line' }, 'New', slider, 'Earlier'),
      el('p', { className: 'legend' }, key('added', 'Added'), key('removed', 'Removed, dashed')), text, buttons(off({ compare: 0 }))],
    cancel: () => app.update({ compare: before }),
    sync() {
      slider.value = app.view.compare;
      const change = app.state.build.change;
      const list = (label, refs) => refs.length ? ` ${label}: ${refs.slice(0, 12).map(r => shownName(r)).join(', ')}${refs.length > 12 ? ` and ${refs.length - 12} more` : ''}.` : '';
      const v = change?.volume ?? 0;
      text.textContent = !change ? 'No earlier build yet.'
        : `Volume ${v > 0 ? '+' : v < 0 ? '−' : ''}${words(volume(Math.abs(v)))} (${v > 0 ? 'more material' : v < 0 ? 'less material' : 'no change'}).`
          + list('Changed', change.changed) + list('New parts', change.added) + list('Removed parts', change.removed);
    },
  });
}

// ---- Move ----

export const movePart = () => app.view.selection.length ? splitRef(app.view.selection.at(-1)).part : null;

export function moveDialog() {
  const before = app.view.moves, name = el('p', { className: 'about' });
  const inputs = ['X', 'Y', 'Z', 'X', 'Y', 'Z'].map((label, i) => {
    const input = el('input', { type: 'number', step: 'any', 'aria-label': `${i < 3 ? 'Move' : 'Turn'} ${label}` });
    return { input, label: el('label', { textContent: label }, input) };
  });
  for (const { input } of inputs) input.onchange = () => {
    const values = inputs.map((x, i) => i < 3 ? fromLength(x.input.value) : Number(x.input.value) || 0);
    app.update({ moves: { ...app.view.moves, [movePart()]: { position: values.slice(0, 3), rotation: values.slice(3) } } });
  };
  const modes = [['Move', 'translate'], ['Turn', 'rotate']].map(([text, value]) => {
    const b = button(text, () => { app.viewer.gizmo.setMode(value); changed(); });
    b.dataset.mode = value;
    return b;
  });
  const reset = button('Put back', () => {
    const moves = { ...app.view.moves };
    delete moves[movePart()];
    app.update({ moves });
  });
  openDialog({
    id: 'move', title: 'Move',
    body: [name, form(['Handles', segments('Handle', modes)]), el('h3', { textContent: `Move, ${length(0)[1]}` }), el('div', { className: 'grid3' }, ...inputs.slice(0, 3).map(i => i.label)),
      el('h3', { textContent: 'Turn, degrees' }), el('div', { className: 'grid3' }, ...inputs.slice(3).map(i => i.label)), buttons(reset),
      about('A preview. The script does not have this move yet.')],
    cancel: () => app.update({ moves: before }),
    sync() {
      const ref = movePart(), part = ref && app.viewer.model?.byRef.get(ref);
      name.textContent = part ? shownName(ref) : 'Select a part to move it.';
      const move = moveOf(app.view, ref) ?? { position: [0, 0, 0], rotation: [0, 0, 0] };
      [...move.position.map(lengthField), ...move.rotation].forEach((value, i) => {
        inputs[i].input.disabled = !part;
        if (document.activeElement !== inputs[i].input) inputs[i].input.value = part ? value : '';
      });
      reset.disabled = !moveOf(app.view, ref);
      modes.forEach(b => b.setAttribute('aria-pressed', app.viewer.gizmo.mode === b.dataset.mode));
    },
  });
}

// ---- Make transparent ----

export function transparentDialog(refs) {
  const { ghost } = app.view, mine = new Set(refs), back = restore(refs, ['opacity']);
  const set = opacity => give({ refs, opacity });
  const opacity = () => { const part = app.viewer.model?.byRef.get(refs[0]); return part ? app.look(part).opacity : 1; };
  const slider = el('input', { type: 'range', min: 10, max: 100, step: 5, 'aria-label': 'Opacity', oninput: () => { set(slider.value / 100); show(); } });
  const value = el('span', { className: 'u' }), show = () => { value.textContent = `${slider.value}%`; };
  const through = el('input', { type: 'checkbox', onchange: () => app.update({ ghost: through.checked ? [...new Set([...app.view.ghost, ...refs])] : app.view.ghost.filter(r => !mine.has(r)) }) });
  if (opacity() === 1 && !refs.every(r => ghost.includes(r))) set(0.3);
  openDialog({
    id: 'transparent', title: 'Make transparent', focus: slider,
    body: [el('p', { className: 'about', textContent: named(refs) }), form(['Opacity', el('span', { className: 'with' }, slider, value)]),
      el('label', { className: 'check' }, through, 'Only a trace, and clicks go through it')],
    cancel() { back(); app.update({ ghost }); },
    sync() {
      slider.value = Math.round(opacity() * 100);
      show();
      through.checked = refs.every(r => app.view.ghost.includes(r));
    },
  });
}

// ---- Measure, notes, export, errors ----

export function measureDialog() {
  const out = el('div', { className: 'measured' });
  const table = rows => el('div', { className: 'facts' }, ...rows.map(([k, [v, u = '']]) => el('div', { className: 'fact' },
    el('span', { className: 'k', textContent: k }), el('span', { className: 'v', textContent: v }), el('span', { className: 'u', textContent: u }))));
  openDialog({
    id: 'measure', title: 'Measure', closeOnly: true, body: [out],
    sync() {
      const selected = app.view.selection, note = measureNote();
      out.replaceChildren(...!selected.length ? [about('Click one or two faces, edges, or parts.')] : [
        ...selected.length === 2 ? [table(measureRows())] : [], ...note ? [about(note)] : [],
        ...selected.length > 2 ? [about(`${num(selected.length)} selected. Two can be measured.`)]
          : selected.flatMap(ref => [el('h3', { textContent: itemName(ref) }), table(itemRows(ref))]),
        ...selected.length === 1 ? [about('Click a second one for the distance and angle.')] : []]);
    },
  });
}

export function noteDialog(at) {
  const text = el('textarea', { rows: 3, maxLength: 500, 'aria-label': 'Note', placeholder: 'What should Claude know or change here?' });
  openDialog({
    id: 'note', title: 'Note for Claude', body: [el('p', { className: 'about', textContent: named([at.ref]) }), text],
    ok() {
      const value = text.value.trim();
      if (!value) return false;
      api('notes', { ...at, text: value, by: 'person' }).catch(error => say(`Note not saved: ${error.message}`, 6000));
    },
  });
}

const FORMATS = [['step', 'STEP, exact shapes'], ['stl', 'STL, for printing'], ['3mf', '3MF, with colors'], ['glb', 'GLB, for the web'], ['pdf', 'PDF, engineering drawings'], ['dxf', 'DXF, flat patterns'], ['sheets', 'DXF, on stock sheets'], ['csv', 'CSV, cut list']];
let format = 'step';
export function exportDialog(refs) {
  const all = app.viewer.model?.parts.length ?? 0;
  if (!all) return say('There is nothing to export yet.');
  const kind = el('select', { 'aria-label': 'Format' }, ...FORMATS.map(([value, text]) => el('option', { value, textContent: text })));
  kind.value = format;
  const what = el('select', { 'aria-label': 'What to export' }, el('option', { value: 'all', textContent: `The whole model (${num(all)})` }),
    ...refs.length ? [el('option', { value: 'some', textContent: `The selection (${named(refs)})` })] : []);
  what.value = refs.length ? 'some' : 'all';
  let wanted = false;
  const each = el('input', { type: 'checkbox', onchange: () => { wanted = each.checked; } });
  const eachText = el('span');
  // A cut list is one file; a DXF file holds one part, so different parts take a file each, as the server tells them apart.
  const fit = () => {
    const chosen = what.value === 'some' ? partRefs(refs) : [];
    const shapes = new Set(app.viewer.model.parts.filter(p => !chosen.length || chosen.some(r => p.ref === r || p.ref.startsWith(`${r}/`))).map(p => [p.mesh.hash, p.info.process, p.info.k, app.look(p).material, p.info.label].join()));
    const csv = kind.value === 'csv', forced = kind.value === 'sheets' || kind.value === 'dxf' && shapes.size > 1;
    each.disabled = csv || forced;
    each.checked = !csv && (forced || wanted);
    eachText.textContent = kind.value === 'sheets' ? 'One file per sheet (.zip)' : 'One file per part (.zip)';
  };
  kind.onchange = what.onchange = fit;
  fit();
  const go = button('Export', async () => {
    format = kind.value;
    const chosen = what.value === 'some' ? refs : [];
    const sheets = format === 'sheets';
    const url = downloadUrl('export', [['format', sheets ? 'dxf' : format], ...sheets ? [['sheets', '1']] : [], ...each.checked ? [['each', '1']] : [], ...chosen.map(r => ['ref', r])]);
    closeDialog(true);
    changed();
    say('Preparing the file. It goes to your downloads.');
    // Fetched first, so that a refusal is shown instead of a download that never arrives.
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.error || `Request failed (${res.status})`);
      const name = /filename="(.*)"/.exec(res.headers.get('Content-Disposition'))?.[1] ?? 'model';
      const link = el('a', { href: URL.createObjectURL(await res.blob()), download: name });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      const left = decodeURIComponent(res.headers.get('X-Left') ?? '');
      const gaps = Number(res.headers.get('X-Gaps'));
      const told = [left && `Left out: ${left}`, gaps && `${gaps} ${gaps === 1 ? 'thing' : 'things'} to settle on the drawings: see Activity`];
      if (told.some(Boolean)) say(told.filter(Boolean).join('. '), 12_000);
    } catch (error) {
      say(`Could not export: ${error.message}`, 8000);
    }
  }, { className: 'primary' });
  openDialog({
    id: 'export', title: 'Export', closeOnly: true, focus: kind,
    body: [form(['Format', kind], ['Parts', what]), el('label', { className: 'check' }, each, eachText), buttons(go)],
  });
}

export function errorDialog() {
  const { error, log } = app.state.build;
  const trace = [error?.traceback, log].filter(Boolean).join('\n');
  openDialog({
    id: 'error', title: 'Build failed', closeOnly: true,
    body: [el('p', { className: 'message', textContent: error?.message ?? 'The build failed without a message.' }),
      ...error?.file ? [el('p', { className: 'small', textContent: `${error.file}${error.line ? `, line ${error.line}` : ''}` })] : [],
      about('Claude sees this too. Ask for a fix, or change the file and save it: it builds again by itself.'),
      ...trace ? [el('details', {}, el('summary', { textContent: 'Traceback and output' }), el('pre', { textContent: trace }))] : []],
  });
}
