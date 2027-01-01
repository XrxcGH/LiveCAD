// The model tree: the origin and planes, then the parts by sub-assembly. Only the rows in view exist.
import { $, el, iconButton, setIcon, store } from './ui.js';
import { icon } from './icons.js';
import { num } from './units.js';
import { app } from './store.js';
import { virtualList, rowIndex } from './vlist.js';
import { DATUMS, datumShown, toggleDatum } from './datum.js';
import { nameOf, sameAs, shownName } from './refs.js';

const ROW = 26;
const open = new Map(); // node key -> expanded, kept across builds
let roots = [], rows = [], list = null, signature = null, active = 0, anchor = null;
let hidden = new Set(), chosen = new Set(), chosenParts = new Set();


// Siblings that are copies of one part, or of one sub-assembly, under one name become one row with a count.
function grouped(node) {
  const copies = new Map();
  for (const child of node.kids.values()) {
    const kids = grouped(child), label = shownName(child.label, r => node.kids.has(r));
    const same = child.part ? sameAs(child.part) : `${child.label.replace(/~\d+$/, '')} (${kids.map(k => k.same).join()})`;
    const item = { kind: kids.length ? 'assembly' : 'part', label, number: nameOf(child.label).number, key: child.ref, kids, same, refs: kids.length ? kids.flatMap(k => k.refs) : [child.ref] };
    if (!copies.has(same)) copies.set(same, []);
    copies.get(same).push(item);
  }
  return [...copies.values()].map(kids => kids.length === 1 ? kids[0]
    : { kind: 'copies', label: nameOf(kids[0].key).name, number: kids[0].number, key: `${kids[0].key}*`, kids, same: kids.map(k => k.same).join(), refs: kids.flatMap(k => k.refs) });
}

// The parts as nested labels: Map label -> { label, ref, kids, part? }.
export function nested(parts) {
  const root = { kids: new Map() };
  for (const part of parts) {
    let node = root;
    const labels = part.ref.split('/');
    labels.forEach((label, i) => {
      if (!node.kids.has(label)) node.kids.set(label, { label, ref: labels.slice(0, i + 1).join('/'), kids: new Map() });
      node = node.kids.get(label);
    });
    node.part = part;
  }
  return root;
}

const isOpen = node => open.get(node.key) ?? (node.kind === 'assembly' && (node.depth === 0 || (app.viewer.model?.parts.length ?? 0) <= 60));

function flatten() {
  rows = [];
  const walk = (nodes, depth) => { for (const node of nodes) { node.depth = depth; rows.push(node); if (node.kids.length && isOpen(node)) walk(node.kids, depth + 1); } };
  walk(roots, 0);
  active = Math.min(active, Math.max(0, rows.length - 1));
  list.set(rows.length);
  $('tree').setAttribute('aria-activedescendant', rows.length ? `row${active}` : '');
}

export function buildTree(force = false) {
  const { model } = app.viewer, { parts } = model?.of ?? model ?? { parts: [] }; // played back, a model also draws what just left
  const next = `${!!app.state?.model} ${parts.map(p => `${p.ref} ${p.mesh.hash}`).join()}`;
  // The same parts: leave the rows as they are.
  if (next === signature && !force) return updateTree();
  signature = next;
  $('partsCount').textContent = parts.length ? `(${num(parts.length)})` : '';
  const query = $('search').value.trim().toLowerCase();
  if (query) {
    roots = parts.filter(p => `${p.ref} ${app.look(p).title ?? ''}`.toLowerCase().includes(query))
      .map(p => ({ kind: 'part', label: shownName(p.ref), number: nameOf(p.ref).number, key: p.ref, kids: [], refs: [p.ref] }));
  } else {
    roots = [...parts.length ? DATUMS.map(d => ({ ...d, key: d.id, kids: [], refs: [] })) : [], ...grouped(nested(parts))];
  }
  $('treeNone').hidden = roots.length > 0;
  $('treeNone').textContent = query ? 'Nothing matches.' : app.state?.model ? 'No parts yet.' : 'The parts appear here.';
  updateTree();
}

export function updateTree() {
  hidden = new Set(app.view.hidden);
  chosen = new Set(app.view.selection);
  chosenParts = new Set(app.view.selection.map(s => s.split('#')[0]));
  flatten();
}

const allHidden = node => node.refs.length ? node.refs.every(r => hidden.has(r)) : !datumShown(node.key);
const allChosen = node => node.refs.length === 1 ? chosenParts.has(node.refs[0]) : node.refs.length > 0 && node.refs.every(r => chosen.has(r));

function makeRow() {
  const twist = iconButton('chevron', 'Expand', null, 'twist'), mark = el('span', { className: 'mark' });
  const eye = iconButton('eye', 'Hide', null, 'act eye'), more = iconButton('more', 'More', null, 'act more');
  for (const b of [twist, eye, more]) b.tabIndex = -1;
  const [name, count, number, meta] = ['name', 'count', 'number', 'meta'].map(className => el('span', { className }));
  const row = el('div', { className: 'node', role: 'treeitem' }, twist, mark, el('span', { className: 'title' }, el('span', { className: 'who' }, name, count), number), meta, eye, more);
  return Object.assign(row, { twist, mark, eye, more, name, count, number, meta });
}

function fillRow(row, i) {
  const node = rows[i], off = allHidden(node), sel = allChosen(node), datum = !node.refs.length;
  row.id = `row${i}`;
  row.className = `node ${node.kind}${off ? ' off' : ''}${sel ? ' sel' : ''}${datum ? ' datum' : ''}${node.number ? ' numbered' : ''}${i === active ? ' active' : ''}`
    + (!sel && node.kids.length && node.refs.some(r => chosenParts.has(r)) ? ' has' : '')
    + (node.kind === 'part' && app.viewer.hover?.split('#')[0] === node.refs[0] ? ' hover' : '');
  row.style.setProperty('--depth', node.depth);
  row.setAttribute('aria-level', node.depth + 1);
  row.setAttribute('aria-selected', sel);
  row.twist.style.visibility = node.kids.length ? '' : 'hidden';
  if (node.kids.length) row.setAttribute('aria-expanded', isOpen(node)); else row.removeAttribute('aria-expanded');
  row.twist.title = isOpen(node) ? 'Collapse' : 'Expand';
  row.twist.setAttribute('aria-label', row.twist.title);
  setIcon(row.mark, node.kind);
  row.name.textContent = node.label;
  row.number.textContent = node.number ?? '';
  row.name.title = node.refs.length === 1 ? node.refs[0] : `${node.number ?? ''} ${node.label}`.trim();
  const part = node.refs.length && !(node.kids[0] ?? node).kids.length && node.kind !== 'assembly' ? app.viewer.model?.byRef.get(node.refs[0]) : null;
  const look = part && app.look(part);
  row.count.textContent = node.kind === 'copies' ? `× ${num(node.kids.length)}` : '';
  row.meta.textContent = node.kind === 'part' ? look?.title ?? '' : '';
  if (look) row.mark.style.setProperty('--part', look.color); else row.mark.style.removeProperty('--part');
  setIcon(row.eye, off ? 'eyeOff' : 'eye');
  row.eye.title = `${off ? 'Show' : 'Hide'} ${node.label}`;
  row.eye.setAttribute('aria-label', row.eye.title);
  row.more.hidden = datum;
}

// Hover and selection from the view; the rows stay.
export const markTree = () => list.draw();

function choose(i, e) {
  const node = rows[i];
  setActive(i);
  if (!node.refs.length) return flipDatum(node.key);
  const add = e.ctrlKey || e.metaKey, mine = new Set(node.refs);
  // By key: folding and new builds move the rows.
  const from = rows.findIndex(n => n.key === anchor);
  if (e.shiftKey && from >= 0) {
    const range = rows.slice(Math.min(from, i), Math.max(from, i) + 1).flatMap(n => n.refs);
    return app.update({ selection: [...new Set([...app.view.selection, ...range])] });
  }
  anchor = node.key;
  const others = app.view.selection.filter(r => !mine.has(r));
  app.update({ selection: allChosen(node) ? others : add ? [...others, ...node.refs] : node.refs });
}
function flipDatum(id) { toggleDatum(id); list.draw(); }

function setActive(i) {
  active = i;
  $('tree').setAttribute('aria-activedescendant', `row${i}`);
  list.reveal(i);
}

function fold(i, expand) {
  const node = rows[i];
  if (!node?.kids.length) return;
  open.set(node.key, expand ?? !isOpen(node));
  flatten();
}

export function toggleHidden(refs) {
  const mine = new Set(refs), off = refs.every(r => hidden.has(r));
  app.update({ hidden: off ? app.view.hidden.filter(r => !mine.has(r)) : [...new Set([...app.view.hidden, ...refs])] });
}

// The menu acts on the whole selection; a row outside of it is selected first.
function rowMenu(i, x, y) {
  const node = rows[i];
  if (!node?.refs.length) return;
  setActive(i);
  if (!allChosen(node)) app.update({ selection: node.refs });
  app.contextMenu({ refs: node.refs.length > 1 && !node.refs.every(r => chosen.has(r)) ? node.refs : [...new Set(app.view.selection.map(r => r.split('#')[0]))] }, x, y, $('tree'));
}

function onKey(e) {
  const node = rows[active], step = { ArrowUp: -1, ArrowDown: 1, PageUp: -15, PageDown: 15, Home: -rows.length, End: rows.length }[e.key];
  if (!node) return;
  if (step) setActive(Math.max(0, Math.min(rows.length - 1, active + step)));
  else if (e.key === 'ArrowRight') { if (node.kids.length && !isOpen(node)) fold(active, true); else if (node.kids.length) setActive(active + 1); }
  else if (e.key === 'ArrowLeft') {
    if (node.kids.length && isOpen(node)) fold(active, false);
    else { for (let i = active; i >= 0; i--) if (rows[i].depth < node.depth) { setActive(i); break; } }
  } else if (e.key === 'Enter' || e.key === ' ') choose(active, e);
  else if (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) {
    const box = list.row(active)?.getBoundingClientRect();
    if (box) rowMenu(active, box.left + 40, box.bottom);
  } else return;
  e.preventDefault();
}

export function setPanel(show) {
  $('panel').hidden = $('grip').hidden = !show;
  app.toolbarChanged?.();
}

// A handle that changes a width: `sign` is -1 for a panel at the right.
export function initGrip(grip, panel, name, first, sign = 1) {
  const width = value => {
    const w = Math.round(Math.max(180, Math.min(value, innerWidth * 0.6)));
    document.documentElement.style.setProperty(`--${name}`, `${w}px`);
    grip.setAttribute('aria-valuenow', w);
    return w;
  };
  width(Number(store(`cad-${name}`)) || first);
  const keep = value => store(`cad-${name}`, width(value));
  grip.onpointerdown = e => {
    const start = panel.offsetWidth, x = e.clientX;
    grip.setPointerCapture(e.pointerId);
    grip.onpointermove = move => width(start + (move.clientX - x) * sign);
    grip.onpointerup = grip.onpointercancel = () => { grip.onpointermove = null; keep(panel.offsetWidth); };
  };
  grip.onkeydown = e => {
    const step = { ArrowLeft: -16, ArrowRight: 16 }[e.key];
    if (!step) return;
    e.preventDefault();
    e.stopPropagation();
    keep(panel.offsetWidth + step * sign);
  };
}

export function initTree() {
  const tree = $('tree');
  $('filter').prepend(icon('filter'));
  list = virtualList(tree, ROW, makeRow, fillRow);
  $('search').oninput = () => { tree.scrollTop = 0; buildTree(true); };
  tree.addEventListener('keydown', onKey);
  tree.onclick = e => {
    const i = rowIndex(e);
    if (i < 0) return;
    // The arrow keys go on from the row that was clicked.
    tree.focus({ preventScroll: true });
    if (e.target.closest('.twist')) { setActive(i); return fold(i); }
    if (e.target.closest('.eye')) return rows[i].refs.length ? toggleHidden(rows[i].refs) : flipDatum(rows[i].key);
    if (e.target.closest('.more')) { const box = e.target.closest('.more').getBoundingClientRect(); return rowMenu(i, box.left, box.bottom + 2); }
    choose(i, e);
  };
  tree.ondblclick = e => { const i = rowIndex(e); if (i >= 0 && !e.target.closest('button')) fold(i); };
  tree.oncontextmenu = e => { e.preventDefault(); if (e.clientX || e.clientY) rowMenu(rowIndex(e), e.clientX, e.clientY); };
  tree.onpointerover = e => {
    const node = rows[rowIndex(e)];
    app.viewer.setHover(node?.kind === 'part' ? node.refs[0] : null);
  };
  tree.onpointerleave = () => app.viewer.setHover(null);
  initGrip($('grip'), $('panel'), 'tree-width', innerWidth < 1000 ? 224 : 264);
  setPanel(innerWidth >= 700);
}

// Brings the row of a part picked in the view into sight, if its branch is open.
export function revealSelection() {
  if (app.view.selection.length !== 1) return;
  const part = app.view.selection[0].split('#')[0], i = rows.findIndex(n => n.kind === 'part' && n.refs[0] === part);
  if (i >= 0) setActive(i);
}
