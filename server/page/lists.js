// Two panels of the rail: the parts table, and the materials and colors in use.
import { el, button, setIcon } from './ui.js';
import { num, mass } from './units.js';
import { app } from './store.js';
import { nameOf, sameAs } from './refs.js';
import { virtualList, rowIndex } from './vlist.js';
import { materialDialog, appearanceDialog } from './lookui.js';

// Equal parts together: { name, number, refs, title, color, mass (of one, or null) }.
function items() {
  const found = new Map();
  for (const part of app.viewer.model?.parts ?? []) {
    const look = app.look(part), { name, number } = nameOf(part.ref), key = `${sameAs(part)} ${look.title} ${look.density} ${look.color}`;
    if (!found.has(key)) found.set(key, { name, number: number ?? '', refs: [], title: look.title ?? '', color: look.color, mass: look.density == null ? null : look.density * part.info.volume / 1000 });
    found.get(key).refs.push(part.ref);
  }
  return [...found.values()];
}
// Any change of these makes the lists new.
const stamp = () => JSON.stringify([app.viewer.model?.id, app.state?.look, app.materials.size]);
const isChosen = (refs, chosen) => refs.every(r => chosen.has(r));
const pick = (refs, e) => {
  const chosen = new Set(app.view.selection), mine = new Set(refs), others = app.view.selection.filter(r => !mine.has(r));
  app.update({ selection: isChosen(refs, chosen) ? others : e.ctrlKey || e.metaKey || e.shiftKey ? [...others, ...refs] : refs });
};

const COLUMNS = [['name', 'Part'], ['number', 'Number'], ['count', 'Qty'], ['title', 'Material'], ['total', 'Mass']];

export function partsTable(host) {
  host.classList.add('tablehost');
  let rows = [], key = '', by = 'name', down = false, chosen = new Set();
  const heads = COLUMNS.map(([id, label]) => el('div', { role: 'columnheader', className: `c-${id}` }, button(label, () => { down = by === id && !down; by = id; sort(); })));
  const head = el('div', { className: 'thead', role: 'row' }, ...heads), body = el('div', { className: 'tbody', role: 'rowgroup' }), foot = el('div', { className: 'tfoot', role: 'row' });
  host.append(el('div', { className: 'table', role: 'table', 'aria-label': 'Parts table' }, head, body, foot));
  const cell = id => el('span', { role: 'cell', className: `c-${id}` });
  const list = virtualList(body, 26,
    () => el('div', { className: 'trow', role: 'row', tabIndex: 0 }, ...COLUMNS.map(([id]) => cell(id))),
    (row, i) => {
      const item = rows[i], [name, number, count, title, total] = row.children;
      name.textContent = name.title = item.name;
      number.textContent = item.number;
      count.textContent = num(item.refs.length);
      title.textContent = title.title = item.title;
      total.textContent = item.mass == null ? '' : mass(item.mass * item.refs.length).join(' ');
      row.classList.toggle('sel', isChosen(item.refs, chosen));
    });
  body.onclick = e => { const i = rowIndex(e); if (i >= 0) pick(rows[i].refs, e); };
  body.onkeydown = e => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    const i = rowIndex(e);
    if (i >= 0) pick(rows[i].refs, e);
  };
  body.oncontextmenu = e => {
    const i = rowIndex(e);
    if (i < 0) return;
    if (!isChosen(rows[i].refs, chosen)) app.update({ selection: rows[i].refs });
    app.contextMenu({ refs: rows[i].refs }, e.clientX, e.clientY, body);
  };
  function sort() {
    const value = { name: i => i.name.toLowerCase(), number: i => i.number || '\uffff', count: i => i.refs.length, title: i => i.title.toLowerCase(), total: i => (i.mass ?? -1) * i.refs.length }[by];
    rows.sort((a, b) => (value(a) < value(b) ? -1 : value(a) > value(b) ? 1 : 0) * (down ? -1 : 1));
    heads.forEach((h, i) => h.setAttribute('aria-sort', COLUMNS[i][0] !== by ? 'none' : down ? 'descending' : 'ascending'));
    list.set(rows.length);
  }
  return () => {
    chosen = new Set(app.view.selection);
    const now = stamp() + mass(1)[1];
    if (now === key) return list.draw();
    key = now;
    rows = items();
    host.classList.toggle('unnumbered', rows.every(r => !r.number));
    const known = rows.filter(r => r.mass != null), count = list => list.reduce((n, r) => n + r.refs.length, 0), missing = count(rows) - count(known);
    foot.replaceChildren(el('span', { role: 'cell', textContent: `${num(count(rows))} parts${missing ? `, ${num(missing)} without material` : ''}`, title: `${num(rows.length)} different parts` }),
      el('b', { role: 'cell', textContent: known.length ? mass(known.reduce((sum, r) => sum + r.mass * r.refs.length, 0)).join(' ') : '' }));
    sort();
  };
}

// Materials and colors in use; a click selects the parts that have one.
export function looksPanel(host) {
  let key = '';
  const act = (label, open) => button(label, () => { open(app.view.selection); app.refresh(); });
  const edits = el('div', { className: 'pair' }, act('Assign material…', materialDialog), act('Edit appearance…', appearanceDialog));
  const list = el('div', { className: 'uses' });
  host.append(edits, list);
  let rows = [];
  const line = (mark, label, refs, right) => {
    const b = el('button', { type: 'button', className: 'use', onclick: e => pick(refs, e) }, mark, el('span', { textContent: label, title: label }), el('small', { textContent: right }));
    rows.push([b, refs]);
    return b;
  };
  return () => {
    for (const b of edits.children) b.disabled = !app.view.selection.length || !!app.past;
    const now = stamp() + mass(1)[1];
    if (now !== key) {
      key = now;
      rows = [];
      const materials = new Map(), colors = new Map(), add = (map, k, item) => { if (!map.has(k)) map.set(k, { refs: [], mass: 0, color: item.color }); const e = map.get(k); e.refs.push(...item.refs); e.mass += (item.mass ?? 0) * item.refs.length; };
      for (const item of items()) { add(materials, item.title, item); add(colors, item.color, item); }
      const chip = color => { const c = el('i', { className: 'chip' }); c.style.background = color; return c; };
      const bare = el('span', { className: 'mark' });
      setIcon(bare, 'warn');
      const sorted = map => [...map].sort((a, b) => b[1].refs.length - a[1].refs.length);
      list.replaceChildren(el('h3', { textContent: 'Materials' }), ...sorted(materials).map(([name, m]) => name
        ? line(chip(m.color), name, m.refs, `${num(m.refs.length)} · ${mass(m.mass).join(' ')}`) : line(bare, 'No material', m.refs, num(m.refs.length))),
      el('h3', { textContent: 'Colors' }), ...sorted(colors).map(([color, c]) => line(chip(color), color, c.refs, num(c.refs.length))));
    }
    const chosen = new Set(app.view.selection);
    for (const [b, refs] of rows) b.classList.toggle('sel', isChosen(refs, chosen));
  };
}
