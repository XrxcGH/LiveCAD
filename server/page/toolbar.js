// The row of tools, what moves into "More" when it gets narrow, and the box that finds any command by name.
import { $, el, iconButton, menuButton, closeDialog, dialogId } from './ui.js';
import { app } from './store.js';
import { nameOf, partRefs } from './refs.js';
import { setPanel } from './tree.js';
import { openDock, PANELS } from './dock.js';
import { togglePlay } from './playback.js';
import { displayItems, historyItems, isLive, mainItems } from './menus.js';
import { filmDialog } from './filmui.js';
import { appearanceDialog, materialDialog } from './lookui.js';
import { sectionDialog, explodeDialog, compareDialog, moveDialog, measureDialog, exportDialog } from './tools.js';

const FILTERS = [['auto', 'Face or edge'], ['part', 'Part'], ['face', 'Face'], ['edge', 'Edge']];
// A second press while its dialog is open cancels it.
const dialogTool = (id, open, edits) => () => {
  if (dialogId() === id) closeDialog(false);
  else if (!edits || isLive()) open();
  app.refresh();
};
function massProperties() {
  app.center = !app.center;
  if (app.center) openDock('properties');
  app.refresh();
}

// A lower-case key means without Shift.
export const TOOLS = {
  panel: { icon: 'tree', label: 'Model tree', key: 'p', run: () => setPanel($('panel').hidden), on: () => !$('panel').hidden },
  fit: { icon: 'fit', label: 'Zoom to fit', key: 'f', run: () => app.fit([]) },
  filter: { icon: 'select', label: 'What a click selects', menu: () => FILTERS.map(([value, label]) => ({ label, checked: app.filter === value, run: () => { app.filter = value; } })) },
  section: { icon: 'section', label: 'Section view', key: 'X', run: dialogTool('section', () => sectionDialog()), on: () => !!app.view.section },
  explode: { icon: 'explode', label: 'Exploded view', key: 'e', run: dialogTool('explode', explodeDialog), on: () => app.view.explode > 0 },
  compare: { icon: 'compare', label: 'Compare with the earlier build', key: 'c', run: dialogTool('compare', compareDialog, true), on: () => app.view.compare > 0 },
  move: { icon: 'move', label: 'Move', key: 'm', run: dialogTool('move', moveDialog, true), on: () => dialogId() === 'move' },
  appearance: { icon: 'appearance', label: 'Appearance', key: 'a', run: dialogTool('appearance', () => appearanceDialog(app.view.selection), true), on: () => dialogId() === 'appearance' },
  material: { icon: 'material', label: 'Material', key: 'M', run: dialogTool('material', () => materialDialog(app.view.selection), true), on: () => dialogId() === 'material' },
  measure: { icon: 'measure', label: 'Measure', key: 'r', run: dialogTool('measure', measureDialog), on: () => dialogId() === 'measure' },
  mass: { icon: 'mass', label: 'Mass properties and center', key: 'w', run: massProperties, on: () => app.center },
  note: { icon: 'note', label: 'Add a note for Claude', key: 'n', run: () => { if (isLive()) app.setPlacing(!app.placing); }, on: () => app.placing || dialogId() === 'note' },
  film: { icon: 'film', label: 'Make a film', run: () => filmDialog().then(app.refresh), on: () => dialogId() === 'film' },
  // Not on the bar: the keyboard and the search box reach them.
  play: { icon: 'play', label: 'Play the history', key: 'h', run: togglePlay },
  export: { icon: 'export', label: 'Export', run: dialogTool('export', () => exportDialog(partRefs(app.view.selection)), true) },
};
const hint = key => !key ? '' : key === key.toLowerCase() ? key.toUpperCase() : `Shift+${key}`;
const GROUPS = [['panel', 'fit', 'filter'], ['section', 'explode', 'compare', 'move'], ['appearance', 'material'], ['measure', 'mass'], ['note', 'film']];

export function updateToolbar() {
  for (const { button: b, on } of Object.values(TOOLS)) if (b && on) b.setAttribute('aria-pressed', !!on());
}
app.toolbarChanged = updateToolbar;

const item = id => {
  const tool = TOOLS[id];
  return tool.menu ? [{ heading: tool.label }, ...tool.menu()] : [{ label: tool.label, icon: tool.icon, hint: hint(tool.key), run: tool.run, ...tool.on?.() && { checked: true } }];
};

let groups = [], more = null;
// Groups move into "More" from the right until the rest fits.
function fold() {
  const bar = $('tools');
  for (const g of groups) g.hidden = false;
  more.hidden = true;
  for (let i = groups.length - 1; i > 0 && bar.scrollWidth > bar.clientWidth; i--) { more.hidden = false; groups[i].hidden = true; }
}

export function initToolbar() {
  groups = GROUPS.map(names => el('div', { className: 'group' }, ...names.map(id => {
    const tool = TOOLS[id];
    tool.button = tool.menu ? menuButton(tool.icon, tool.label, () => item(id)) : iconButton(tool.icon, `${tool.label}${tool.key ? ` (${hint(tool.key)})` : ''}`, tool.run);
    return tool.button;
  })));
  more = menuButton('more', 'More tools', () => GROUPS.filter((_, i) => groups[i].hidden).flatMap((names, i) => [...i ? ['-'] : [], ...names.flatMap(item)]), 'tool more');
  $('tools').append(...groups, more);
  new ResizeObserver(fold).observe($('tools'));
  initFinder();
}

// ---- Search tools ----

function commands() {
  const panels = Object.entries(PANELS).map(([id, p]) => ({ label: `${p.label} panel`, icon: p.icon, run: () => openDock(id) }));
  const all = [...Object.keys(TOOLS).filter(id => !TOOLS[id].menu).flatMap(item), ...panels, ...displayItems(),
    ...[...'xyz'].map(axis => ({ label: `Section across ${axis.toUpperCase()}`, icon: 'section', run: () => { sectionDialog(axis); app.refresh(); } })),
    ...FILTERS.map(([value, label]) => ({ label: `Select: ${label.toLowerCase()}`, icon: 'select', run: () => { app.filter = value; } })),
    { label: 'Show all', icon: 'eye', run: () => app.update({ hidden: [], ghost: [], highlight: {} }) }, ...mainItems(), ...historyItems()];
  const seen = new Set(), parts = new Map();
  for (const { ref } of app.viewer.model?.parts ?? []) {
    const { name, number } = nameOf(ref), key = `${number} ${name}`;
    if (!parts.has(key)) parts.set(key, { label: name, hint: number ?? '', refs: [], run: () => app.showRefs(parts.get(key).refs) });
    parts.get(key).refs.push(ref);
  }
  return [...all, ...parts.values()].filter(c => c.run && !c.disabled && !seen.has(`${c.label} ${c.refs ? c.hint : ''}`) && seen.add(`${c.label} ${c.refs ? c.hint : ''}`));
}

function initFinder() {
  const input = $('find'), list = $('found');
  let hits = [], at = 0, from = null;
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); };
  // Back to where the focus was, so that a dialog opened from here can return it there.
  const leave = () => { input.blur(); from?.focus(); };
  const run = i => { const hit = hits[i]; if (!hit) return; input.value = ''; close(); leave(); hit.run(); };
  function mark(i) {
    at = (i + hits.length) % (hits.length || 1);
    [...list.children].forEach((li, k) => li.setAttribute('aria-selected', k === at));
    list.children[at]?.scrollIntoView({ block: 'nearest' });
    if (hits.length) input.setAttribute('aria-activedescendant', `found${at}`);
  }
  function search() {
    const words = input.value.trim().toLowerCase().split(/\s+/);
    hits = commands().filter(c => words.every(w => `${c.refs ? c.hint : ''} ${c.label}`.toLowerCase().includes(w))).slice(0, 40);
    list.replaceChildren(...hits.map((c, i) => {
      const li = el('li', { role: 'option', id: `found${i}`, onpointerdown: e => { e.preventDefault(); run(i); } }, el('span', { textContent: c.label, title: c.label }), el('kbd', { textContent: c.hint ?? '' }));
      return li;
    }));
    if (!hits.length) list.append(el('li', { className: 'none', textContent: 'No tool or part has that name.' }));
    const box = input.parentNode.getBoundingClientRect();
    list.hidden = false;
    list.style.top = `${box.bottom + 2}px`;
    list.style.width = `${Math.max(290, box.width)}px`;
    list.style.left = `${Math.max(4, Math.min(box.left, innerWidth - list.offsetWidth - 4))}px`;
    input.setAttribute('aria-expanded', 'true');
    mark(0);
  }
  input.oninput = search;
  input.onfocus = e => { from = e.relatedTarget; search(); };
  input.onblur = () => { close(); input.value = ''; $('toolbar').classList.remove('finding'); };
  input.onkeydown = e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') mark(at + (e.key === 'ArrowDown' ? 1 : -1));
    else if (e.key === 'Enter') run(at);
    else if (e.key === 'Escape') leave();
    else return;
    e.preventDefault();
    e.stopPropagation();
  };
  $('bFind').append(...iconButton('search', '').childNodes);
  $('bFind').onclick = findTool;
}
// On a narrow window the box takes the place of the tools while it is used.
export function findTool() {
  $('toolbar').classList.add('finding');
  $('find').focus();
}
