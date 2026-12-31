// The Appearance and Material dialogs. Both show each choice at once; the header keeps or cancels it.
import { el, button, iconButton, openDialog, say, store, tabRow } from './ui.js';
import { num, density, densityField, fromDensity } from './units.js';
import { app } from './store.js';
import { splitRef, partRefs, shownName } from './refs.js';
import { resolve } from './looks.js';
import { info } from './readout.js';
import { PALETTE, longHex, toHex, fromHex, toHsv, fromHsv } from './color.js';

export const named = refs => {
  if (refs.length > 1) return `${num(refs.length)} ${refs.every(r => r.includes('#')) ? 'faces' : 'parts'}`;
  const { part, kind, index } = splitRef(refs[0] ?? '');
  const label = shownName(part);
  return kind === 'part' ? label : `${label}, ${kind} ${index + 1}`;
};
const need = (refs, what) => refs.length ? true : (say(`Select ${what} first.`), false);

// Whether the open dialog changed anything, so that Cancel has something to put back.
let touched = false;
export const give = body => { touched = true; app.setLook(body); };

// Puts back what these refs had before the dialog.
export const restore = (refs, keys) => {
  const before = refs.map(ref => ({ ...app.state?.look?.[ref] })), groups = new Map();
  // Parts that had the same look go back in one request.
  refs.forEach((ref, i) => {
    const look = Object.fromEntries(keys.filter(k => k !== 'opacity' || !ref.includes('#')).map(k => [k, before[i][k] ?? null])), key = JSON.stringify(look);
    if (!groups.has(key)) groups.set(key, { ...look, refs: [] });
    groups.get(key).refs.push(ref);
  });
  touched = false;
  // A part or face that a build removed meanwhile would have the whole request refused.
  return () => {
    if (touched) for (const look of groups.values()) {
      const left = look.refs.filter(r => info(r)?.item);
      if (left.length) app.setLook({ ...look, refs: left });
    }
  };
};

export const colorOf = ref => {
  const { part, kind } = splitRef(ref), found = app.viewer.model?.byRef.get(part);
  if (!found) return { color: '#b9c0ca', opacity: 1 };
  const base = app.look(found);
  return kind === 'face' ? { ...base, color: app.state?.look?.[ref]?.color ?? base.color } : base;
};

// The color of a part's present material, whatever the script or a person made of it; null without a material.
function ownColor(ref) {
  const part = app.viewer.model?.byRef.get(ref), { material } = part ? app.look(part) : {};
  return app.materials.has(material) ? resolve(part.info, { [ref]: { material } }, app.materials).color : null;
}
// The material goes along: once it is set here, the script's own color no longer counts.
function matchMaterial(refs) {
  const by = new Map();
  for (const ref of refs) if (ownColor(ref)) { const { material } = app.look(app.viewer.model.byRef.get(ref)); by.set(material, [...by.get(material) ?? [], ref]); }
  for (const [material, some] of by) give({ refs: some, material, color: null });
}

function swatchButton(color, choose) {
  const b = button('', () => choose(color), { className: 'cell', title: color, 'aria-label': `Color ${color}` });
  b.style.setProperty('--c', color);
  b.dataset.color = color;
  return b;
}

// Hue, saturation and brightness. `choose` gets each color while the hand moves.
function mixer(choose) {
  let hsv = [210, 0.5, 0.7];
  const thumb = el('i'), field = el('div', { className: 'field2d', tabIndex: 0, role: 'slider', 'aria-label': 'Saturation and brightness' }, thumb);
  const hue = el('input', { type: 'range', className: 'hue', min: 0, max: 359, 'aria-label': 'Hue', oninput: () => { hsv[0] = Number(hue.value); show(); give(); } });
  const give = () => choose(toHex(fromHsv(hsv)));
  function show() {
    const [h, s, v] = hsv;
    field.style.setProperty('--hue', toHex(fromHsv([h, 1, 1])));
    thumb.style.left = `${s * 100}%`;
    thumb.style.top = `${(1 - v) * 100}%`;
    hue.value = h;
    field.setAttribute('aria-valuenow', Math.round(s * 100));
    field.setAttribute('aria-valuetext', `Saturation ${Math.round(s * 100)}%, brightness ${Math.round(v * 100)}%`);
  }
  const clamp = v => Math.max(0, Math.min(1, v));
  field.onpointerdown = e => {
    field.setPointerCapture(e.pointerId);
    const to = p => { const box = field.getBoundingClientRect(); hsv = [hsv[0], clamp((p.clientX - box.left) / box.width), clamp(1 - (p.clientY - box.top) / box.height)]; show(); give(); };
    field.onpointermove = to;
    field.onpointerup = field.onpointercancel = () => { field.onpointermove = null; };
    to(e);
  };
  field.onkeydown = e => {
    const by = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key];
    if (!by) return;
    e.preventDefault();
    hsv = [hsv[0], clamp(hsv[1] + by[0] / 50), clamp(hsv[2] + by[1] / 50)];
    show();
    give();
  };
  return { node: el('div', { className: 'mixer' }, field, hue), set(color) {
    const next = toHsv(fromHex(color));
    // A gray has no hue and black no saturation: keep the ones chosen here.
    if (toHex(fromHsv(hsv)) !== color) hsv = [next[1] ? next[0] : hsv[0], next[2] ? next[1] : hsv[1], next[2]];
    show();
  } };
}

const kept = () => (store('cad-colors') ?? '').split(',').map(c => longHex(c)).filter(Boolean);

export function appearanceDialog(selection) {
  if (!need(selection, 'a part or face')) return;
  const faces = selection.filter(r => r.includes('#face'));
  // Faces take a color only; anything else stands for its part.
  const refs = faces.length === selection.length ? faces : partRefs(selection), onFaces = refs[0].includes('#');
  const cancel = restore(refs, onFaces ? ['color'] : ['material', 'color', 'opacity']);
  let mine = null;
  const set = color => { mine = color; give({ refs, color }); show(color); };
  const row = colors => el('div', { className: 'cells' }, ...colors.map(c => swatchButton(c, set)));

  const used = new Map();
  for (const part of app.viewer.model?.parts ?? []) { const c = longHex(app.look(part).color); if (c) used.set(c, (used.get(c) ?? 0) + 1); }
  const present = [...used].sort((a, b) => b[1] - a[1]).slice(0, 11).map(([c]) => c);
  // A part can match its material, and a face its part.
  const natural = ref => onFaces ? colorOf(splitRef(ref).part).color : ownColor(ref);
  const matched = () => refs.every(r => onFaces ? app.state?.look?.[r]?.color == null : longHex(colorOf(r).color) === longHex(ownColor(r) ?? ''));
  const match = button('', () => { mine = null; if (onFaces) give({ refs, color: null }); else matchMaterial(refs); show(longHex(natural(refs[0]) ?? colorOf(refs[0]).color), true); }, { className: 'match' });
  match.disabled = !natural(refs[0]);
  match.append(el('i', { className: 'chip' }), onFaces ? 'Same as the part' : match.disabled ? 'No material set' : 'Match material');
  const palette = el('div', { className: 'palette', role: 'group', 'aria-label': 'Palette' }, match, el('h3', { className: 'small', textContent: 'In this model' }), row(present),
    el('div', { className: 'gap' }), ...PALETTE.map(row));
  const mix = mixer(set), tabs = tabRow('Choose by', [['Palette', palette], ['Mixer', mix.node]]);

  const preview = el('i', { className: 'preview' });
  const opacity = el('input', { type: 'range', min: 10, max: 100, step: 5, 'aria-label': 'Opacity', oninput: () => { percent.value = opacity.value; give({ refs, opacity: opacity.value / 100 }); } });
  const percent = el('input', { type: 'number', min: 10, max: 100, 'aria-label': 'Opacity in percent', title: "Empty takes the material's own",
    onchange: () => give({ refs, opacity: percent.value ? Math.max(10, Math.min(100, Number(percent.value))) / 100 : null }) });
  const hex = el('input', { type: 'text', 'aria-label': 'Hex color', maxLength: 7, spellcheck: false,
    oninput: () => { const value = longHex(hex.value); if (value && hex.value.replace('#', '').length === 6) set(value); },
    onchange: () => { const value = longHex(hex.value); if (value) set(value); } });
  const channels = ['R', 'G', 'B'].map((name, i) => {
    const input = el('input', { type: 'number', min: 0, max: 255, 'aria-label': ['Red', 'Green', 'Blue'][i], onchange: () => {
      const rgb = fromHex(longHex(colorOf(refs[0]).color));
      rgb[i] = Math.max(0, Math.min(255, Number(input.value) || 0)) / 255;
      set(toHex(rgb));
    } });
    return { input, label: el('label', { textContent: name }, input) };
  });
  const custom = el('div', { className: 'cells', role: 'group', 'aria-label': 'Custom colors' });
  function showKept() {
    custom.replaceChildren(...kept().map(c => swatchButton(c, set)), iconButton('plus', 'Keep this color', () => {
      const now = longHex(mine ?? colorOf(refs[0]).color);
      store('cad-colors', [now, ...kept().filter(c => c !== now)].slice(0, 21).join());
      showKept();
      show(now);
    }, 'cell add'));
  }
  const field = (node, value) => { if (document.activeElement !== node) node.value = value; };
  function show(color, plain = false) {
    match.setAttribute('aria-pressed', plain);
    match.firstChild.style.background = natural(refs[0]) ?? 'none';
    preview.style.background = color;
    field(hex, color.slice(1).toUpperCase());
    fromHex(color).forEach((v, i) => field(channels[i].input, Math.round(v * 255)));
    mix.set(color);
    for (const b of body.querySelectorAll('.cell[data-color]')) b.setAttribute('aria-pressed', !plain && b.dataset.color === color);
  }
  const body = el('div', { className: 'appearance' }, el('p', { className: 'about', textContent: named(refs) }), tabs.row, palette, mix.node,
    el('div', { className: 'line' }, preview, ...onFaces ? [] : [opacity, percent, el('span', { className: 'u', textContent: '%' })]),
    el('div', { className: 'line codes' }, el('label', { textContent: '#' }, hex), ...channels.map(c => c.label)),
    el('h3', { className: 'small', textContent: 'Custom colors' }), custom);
  // Before the dialog opens, so that it is placed by its real size.
  tabs.open(0);
  showKept();
  openDialog({
    id: 'appearance', title: onFaces ? 'Face appearance' : 'Appearance', body: [body], cancel, focus: tabs.row.firstChild,
    sync() {
      const now = colorOf(refs[0]);
      show(longHex(now.color) ?? '#b9c0ca', matched());
      field(opacity, Math.round(now.opacity * 100));
      field(percent, Math.round(now.opacity * 100));
    },
  });
  show(longHex(colorOf(refs[0]).color) ?? '#b9c0ca', matched());
}

export function materialDialog(selection) {
  if (!need(selection, 'a part')) return;
  const refs = partRefs(selection), cancel = restore(refs, ['material', 'density', 'color']);
  const own = () => app.state?.look?.[refs[0]] ?? {}, scripted = app.viewer.model?.byRef.get(refs[0])?.info;
  const present = () => own().material ?? scripted?.material ?? null;

  // Library
  const search = el('input', { type: 'search', placeholder: 'Search by material or category', 'aria-label': 'Search by material or category' });
  const list = el('div', { className: 'materials', role: 'listbox', 'aria-label': 'Materials', tabIndex: -1 });
  // The color follows the material unless one was set; then that one stays.
  const choose = material => give({ refs, material, density: null });
  const colored = el('p', { className: 'small' }, 'The color set earlier stays. ', button('Match material', () => matchMaterial(refs), { className: 'link' }));
  const said = d => d == null ? 'No density' : `Density: ${density(d).join(' ')}`;
  let rows = [];
  function fill() {
    const query = search.value.trim().toLowerCase(), fits = [...app.materials.values()].filter(m => `${m.title} ${m.group}`.toLowerCase().includes(query));
    const row = (name, title, d, group) => {
      const b = el('button', { type: 'button', role: 'option', onclick: () => choose(name) }, el('span', { textContent: title }), el('small', { textContent: said(d) }), el('small', { textContent: group ?? '' }));
      rows.push([name, b]);
      return b;
    };
    rows = [];
    list.replaceChildren(...query ? [] : [scripted?.material ? row(null, 'As in the script', scripted.density) : row(null, 'None')], ...fits.map(m => row(m.name, m.title, m.density, m.group)));
    if (!fits.length) list.append(el('p', { className: 'none', textContent: app.materials.size ? 'Nothing matches.' : 'The list of materials is still loading.' }));
    mark();
  }
  const mark = () => rows.forEach(([name, b]) => b.setAttribute('aria-selected', name === (own().material ?? (scripted?.material && app.materials.has(scripted.material) ? scripted.material : null))));
  search.oninput = fill;
  search.onkeydown = e => { if (e.key === 'ArrowDown') { e.preventDefault(); list.querySelector('button')?.focus(); } };
  list.onkeydown = e => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key], all = rows.map(r => r[1]);
    if (!step) return;
    e.preventDefault();
    (all[all.indexOf(document.activeElement) + step] ?? search).focus();
  };
  const library = el('div', { className: 'library' }, search, list);

  // Custom
  const plain = el('input', { type: 'number', min: 0, step: 'any', 'aria-label': 'Density', oninput: () => {
    const d = fromDensity(plain.value);
    if (!plain.value) give({ refs, density: null });
    else if (d > 0) give({ refs, density: d });
  } });
  const base = el('select', { 'aria-label': 'Printed in', onchange: () => infill() });
  const share = el('input', { type: 'number', min: 1, max: 100, step: 5, value: 40, 'aria-label': 'Infill in percent', oninput: () => infill() });
  const infill = () => {
    const m = app.materials.get(base.value), part = Number(share.value) / 100;
    if (m?.density && part > 0 && part <= 1) give({ refs, material: m.name, density: Math.round(m.density * part * 1e4) / 1e4 });
  };
  const custom = el('div', { className: 'custom' }, el('div', { className: 'form' },
    el('label', { textContent: 'Density' }), el('span', { className: 'with' }, plain, el('span', { className: 'u', textContent: density(0)[1] }))),
  el('h3', { textContent: 'Printed with infill' }), el('div', { className: 'form' },
    el('label', { textContent: 'Material' }), base, el('label', { textContent: 'Infill' }), el('span', { className: 'with' }, share, el('span', { className: 'u', textContent: '%' }))),
  el('p', { className: 'small', textContent: 'Sets the density to this share of the material. Walls and solid layers make a print heavier than its infill alone, so weigh one part to be sure.' }));
  function fillBase() {
    const groups = new Map();
    for (const m of app.materials.values()) { if (!groups.has(m.group)) groups.set(m.group, []); groups.get(m.group).push(el('option', { value: m.name, textContent: m.title })); }
    base.replaceChildren(el('option', { value: '', textContent: 'Choose a material' }), ...[...groups].map(([label, options]) => el('optgroup', { label }, ...options)));
    base.value = present() ?? '';
    if (base.selectedIndex < 0) base.value = '';
  }

  const tabs = tabRow('Material from', [['Library', library], ['Custom', custom]]);
  tabs.open(0);
  openDialog({
    id: 'material', title: 'Material', cancel, focus: search,
    body: [el('p', { className: 'about', textContent: named(refs) }), tabs.row, library, custom, colored],
    sync() { mark(); colored.hidden = refs.every(r => app.state?.look?.[r]?.color == null); if (document.activeElement !== plain) plain.value = densityField(app.viewer.model?.byRef.get(refs[0]) && app.look(app.viewer.model.byRef.get(refs[0])).density); },
  });
  const ready = () => { fill(); fillBase(); const row = list.querySelector('[aria-selected=true]'); if (row) list.scrollTop = row.offsetTop - 3 * row.offsetHeight; };
  ready();
  if (!app.materials.size) app.loadMaterials().then(() => { if (list.isConnected) ready(); });
}
