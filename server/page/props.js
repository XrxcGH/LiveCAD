// The Properties panel: the selection, or the whole model, as one aligned table with edits in place.
import { el, button, iconButton, setIcon } from './ui.js';
import * as units from './units.js';
import { app } from './store.js';
import { modelName, nameOf, partRefs, sameAs, shownName } from './refs.js';
import { massProperties } from './looks.js';
import { longHex } from './color.js';
import { info, measurement, measureRows, SHAPES } from './readout.js';
import { appearanceDialog, materialDialog, colorOf } from './lookui.js';
import { copy, copiesOf } from './menus.js';

const { length, area, volume, mass, density, num } = units;

// A row with a label, a number at the right and its unit; `get` is asked again after each change.
function facts(list, updates) {
  return list.map(([label, get]) => {
    const value = el('span', { className: 'v' }), unit = el('span', { className: 'u' });
    updates.push(() => {
      const got = get(), [v, u = ''] = Array.isArray(got) ? got : [got];
      value.textContent = v ?? '';
      value.title = String(v ?? '').length > 24 ? v : '';
      unit.textContent = u;
    });
    return row(label, value, unit);
  });
}
const group = (title, ...rows) => el('section', { className: 'factgroup', role: 'group', 'aria-label': title || 'Values' }, ...title ? [el('h3', { textContent: title })] : [], ...rows);
const row = (label, ...nodes) => el('div', { className: 'fact' }, el('span', { className: 'k', textContent: label }), ...nodes);
const field = (...all) => { const node = row(...all); node.classList.add('field'); return node; };
const xyz = (get, axes = ['X', 'Y', 'Z']) => axes.map((axis, i) => [axis, () => length(get()[i])]);

// A field saves only a value that differs from the one it showed. Putting that back before it loses the
// focus saves nothing, though Chrome still fires `change`. `save` answers false for what it cannot take.
function input(props, save) {
  const node = el('input', { ...props, onchange: () => { if (node.value !== node.dataset.was && save(node.value) !== false) node.dataset.was = node.value; } });
  return node;
}
export function revert(node) {
  node.value = node.dataset.was ?? '';
  node.blur();
}

// Material, density, color and opacity of these parts; several parts take one value together.
function lookFields(refs, updates) {
  const parts = refs.map(r => app.viewer.model.byRef.get(r)).filter(Boolean), past = !!app.past;
  const same = get => { const first = get(app.look(parts[0])); return parts.every(p => get(app.look(p)) === first) ? first : undefined; };
  const open = dialog => () => { dialog(refs); app.refresh(); };
  const material = button('', open(materialDialog), { className: 'pick', disabled: past });
  const dens = input({ type: 'number', min: 0, step: 'any', disabled: past, 'aria-label': 'Density' }, text => {
    const d = units.fromDensity(text);
    if (text && !(d > 0)) return false;
    app.setLook({ refs, density: text ? d : null });
  });
  const swatch = button('', open(appearanceDialog), { className: 'swatch', disabled: past, title: 'Edit the appearance', 'aria-label': 'Edit the appearance' });
  const hex = input({ type: 'text', maxLength: 7, spellcheck: false, disabled: past, 'aria-label': 'Color' }, text => {
    const value = longHex(text);
    if (!value) { app.refresh(); return false; }
    app.setLook({ refs, color: value });
  });
  const opacity = input({ type: 'number', min: 10, max: 100, step: 5, disabled: past, 'aria-label': 'Opacity' },
    text => app.setLook({ refs, opacity: Math.max(0.1, Math.min(1, (Number(text) || 100) / 100)) }));
  const put = (node, value) => { if (document.activeElement !== node) { node.value = value ?? ''; node.dataset.was = node.value; node.placeholder = value === undefined ? 'Mixed' : ''; } };
  updates.push(() => {
    const title = same(l => l.title);
    material.textContent = title ?? (title === undefined ? 'Mixed' : 'None');
    material.title = `${material.textContent}. Click to change it.`;
    put(dens, same(l => units.densityField(l.density)));
    const color = same(l => l.color);
    put(hex, color && (longHex(color) ?? color));
    swatch.style.setProperty('--c', app.look(parts[0]).color);
    put(opacity, same(l => Math.round(l.opacity * 100)));
  });
  return group('Appearance and material', field('Material', material), field('Density', dens, el('span', { className: 'u', textContent: density(0)[1] })),
    field('Color', el('span', { className: 'line' }, swatch, hex)), field('Opacity', opacity, el('span', { className: 'u', textContent: '%' })));
}

const boxOf = parts => parts.reduce((box, p) => p.info.bbox[0].map((v, i) => [Math.min(box?.[i][0] ?? v, v), Math.max(box?.[i][1] ?? -Infinity, p.info.bbox[1][i])]), null);
const extent = get => () => (get() ?? [[0, 0], [0, 0], [0, 0]]).map(([a, b]) => b - a);

function solids(parts, updates) {
  const all = massProperties(parts, app.look), box = boxOf(parts);
  return [group('Mass properties', ...facts([
    ['Mass', () => { const m = massProperties(parts, app.look); return m.missing.length === parts.length ? ['No material'] : mass(m.mass); }],
    ['Volume', () => volume(all.volume)], ['Surface area', () => area(all.area)]], updates)),
  group('Size', ...facts(xyz(extent(() => box)), updates))];
}

function onePart(ref, updates) {
  const { part } = info(ref), copies = copiesOf([ref]), { number } = nameOf(ref);
  return [head('part', shownName(ref)),
    group('', ...number ? facts([['Number', () => number]], updates) : [], row('Reference', el('span', { className: 'v ref', textContent: ref, title: ref }), iconButton('copy', 'Copy reference', () => copy(ref))),
      ...copies.length > 1 ? [row('Copies', button(num(copies.length), () => app.update({ selection: copies }), { className: 'link', title: 'Select all copies' }))] : []),
    lookFields([ref], updates), ...solids([part], updates),
    group('Position of the center', ...facts(xyz(() => part.info.center), updates))];
}

function subPart(ref, updates) {
  const { part, kind, index, item } = info(ref), rows = [['Of part', () => shownName(part.ref)], ['Shape', () => SHAPES[item.type] ?? 'Curved']];
  if (item.radius != null) rows.push(['Diameter', () => length(item.radius * 2)]);
  if (item.length != null) rows.push(['Length', () => length(item.length)]);
  if (item.area != null) rows.push(['Area', () => area(item.area)]);
  const color = button('', () => { appearanceDialog([ref]); app.refresh(); }, { className: 'swatch', disabled: !!app.past, title: 'Face appearance', 'aria-label': 'Face appearance' });
  if (kind === 'face') updates.push(() => color.style.setProperty('--c', colorOf(ref).color));
  return [head(kind, `${kind === 'face' ? 'Face' : 'Edge'} ${index + 1}`),
    group('', row('Reference', el('span', { className: 'v ref', textContent: ref, title: ref }), iconButton('copy', 'Copy reference', () => copy(ref))),
      ...facts(rows, updates), ...kind === 'face' ? [field('Color', el('span', { className: 'line' }, color))] : [])];
}

function wholeModel(updates) {
  const state = app.state, { summary } = state?.build ?? {}, { model } = app.viewer;
  if (!model) return [el('p', { className: 'none', textContent: 'Nothing is open yet.' })];
  const parts = model.parts, different = new Set(parts.map(sameAs)).size, all = app.past || !summary ? massProperties(parts, app.look) : null;
  const box = summary && !all ? summary.bbox[0].map((v, i) => [v, summary.bbox[1][i]]) : boxOf(parts);
  const total = () => all ? { total: all.mass, center: all.center, missing: all.missing } : state && app.state.mass || { total: 0, missing: [] };
  const center = iconButton(app.center ? 'eye' : 'eyeOff', 'Mark the center of mass in the view', () => { app.center = !app.center; app.refresh(); });
  updates.push(() => { setIcon(center, app.center ? 'eye' : 'eyeOff'); center.setAttribute('aria-pressed', app.center); });
  const warnings = app.past ? [] : summary?.warnings ?? [], missing = total().missing.length;
  const heading = el('h3', { textContent: 'Center of mass' });
  const middle = group('', ...facts(xyz(() => total().center ?? [0, 0, 0]), updates));
  middle.prepend(el('div', { className: 'headrow' }, heading, center));
  return [head('assembly', modelName()?.name ?? state?.model?.name ?? 'Model'),
    group('', ...facts([['Instances', () => num(parts.length)], ['Different parts', () => num(different)], ['Triangles', () => num(app.viewer.triangles ?? 0)]], updates)),
    group('Mass properties', ...facts([['Mass', () => total().total ? mass(total().total) : ['No material']], ['Volume', () => volume(all?.volume ?? summary.volume)],
      ['Surface area', () => area(all?.area ?? summary.area)]], updates),
    ...missing ? [el('div', { className: 'warning' }, setMark('warn'), el('span', { textContent: `${num(missing)} ${missing === 1 ? 'part has' : 'parts have'} no material and count as nothing.` }),
      ...app.past ? [] : [button('Assign', () => { const refs = [...app.state.mass.missing]; app.update({ selection: refs }); materialDialog(refs); app.refresh(); })])] : []),
    group('Size', ...facts(xyz(extent(() => box)), updates)), middle,
    ...warnings.length ? [group(warnings.length === 1 ? '1 warning' : `${num(warnings.length)} warnings`,
      ...warnings.slice(0, 50).map(w => el('div', { className: 'warning' }, setMark('warn'), el('span', { textContent: w }))))] : []];
}
const setMark = name => { const span = el('span', { className: 'mark' }); setIcon(span, name); return span; };
const head = (name, title) => el('h2', { className: 'dockhead' }, setMark(name), el('span', { textContent: title, title }));

export function propertiesPanel(host) {
  let built = null, updates = [];
  return () => {
    const selected = app.view.selection.filter(r => info(r)?.item), m = measurement();
    const key = JSON.stringify([app.viewer.model?.id, selected, !!m, !!app.past, units.inInches(), selected.length ? 0 : [app.state?.model?.name, app.state?.build.summary, app.state?.mass?.missing]]);
    if (key !== built) {
      // Someone is typing in a field here: rebuild once they are done.
      // A half-typed value is not saved.
      if (built && host.contains(document.activeElement) && document.activeElement.matches('input')) revert(document.activeElement);
      built = key;
      updates = [];
      const parts = partRefs(selected);
      host.replaceChildren(...!selected.length ? wholeModel(updates)
        : selected.length === 1 ? (selected[0].includes('#') ? subPart : onePart)(selected[0], updates)
          : [head('copies', `${num(selected.length)} selected`),
            ...m ? [group('Measured', ...facts(measureRows().map(([k, v]) => [k, () => v]), updates))] : [],
            ...selected.every(r => !r.includes('#')) ? [lookFields(parts, updates), ...solids(parts.map(r => app.viewer.model.byRef.get(r)), updates)]
              : selected.slice(0, 20).flatMap(ref => ref.includes('#') ? subPart(ref, updates) : onePart(ref, updates))]);
    }
    for (const update of updates) update();
  };
}
