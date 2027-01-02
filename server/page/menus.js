// The right-click menu, the window's own menu, and what each menu offers.
import { el, say, openMenu, store } from './ui.js';
import { num, inInches, setInches } from './units.js';
import { app } from './store.js';
import { sameAs } from './refs.js';
import { VIEWS, look } from './camera.js';
import { PRESETS } from './nav.js';
import { PANELS, openDock } from './dock.js';
import { toggleHidden } from './tree.js';
import { clearHistory } from './playback.js';
import { filmDialog } from './filmui.js';
import { appearanceDialog, materialDialog } from './lookui.js';
import { sectionDialog, moveDialog, transparentDialog, noteDialog, exportDialog } from './tools.js';
import { jointOf } from './drag.js';
import { focusJoint } from './motionui.js';
import { canShow, showSteps } from './steps.js';
import { unlight } from './checksui.js';
import { setShowingMade, showingMade } from './making.js';

const then = run => () => { run(); app.refresh(); };
export const isLive = () => !app.past || (say('This is an old build. Go back to live to change it.'), false);

export async function copy(text) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const area = el('textarea', { value: text });
    document.body.append(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    if (!ok) return say(`Copying is blocked here: ${text}`, 8000);
  }
  say('Copied');
}

// Every part with the same shape and name as one of these.
export function copiesOf(refs) {
  const { model } = app.viewer, keys = new Set(refs.map(r => model?.byRef.get(r)).filter(Boolean).map(sameAs));
  return (model?.parts ?? []).filter(p => keys.has(sameAs(p))).map(p => p.ref);
}

// target: { refs: the parts it acts on, face?: a face ref, point?: on it }. null is empty space.
export function contextMenu(target, x, y, from) {
  const showAll = () => app.update({ hidden: [], ghost: [], highlight: {} });
  if (!target) {
    return openMenu(x, y, [
      { label: 'Zoom to fit', hint: 'F', run: () => app.fit([]) },
      { label: 'Isometric', run: () => goView('iso') },
      '-',
      { label: 'Show all', icon: 'eye', run: showAll },
      { label: 'Section view…', icon: 'section', hint: 'Shift+X', run: then(() => sectionDialog()) },
      { label: 'Export…', disabled: !!app.past, run: then(() => exportDialog([])) },
    ], from);
  }
  const { refs, face, point } = target, past = !!app.past, hidden = new Set(app.view.hidden), mine = new Set(refs);
  const off = refs.every(r => hidden.has(r)), others = (app.viewer.model?.parts ?? []).map(p => p.ref).filter(r => !mine.has(r));
  const copies = copiesOf(refs), moved = refs.map(jointOf).find(Boolean);
  openMenu(x, y, [
    { label: 'Properties…', run: () => openDock('properties') },
    { label: 'Assign material…', hint: 'Shift+M', disabled: past, run: then(() => materialDialog(refs)) },
    { label: 'Edit appearance…', hint: 'A', disabled: past, run: then(() => appearanceDialog(refs)) },
    ...face ? [{ label: 'Edit face appearance…', disabled: past, run: then(() => appearanceDialog([face])) }] : [],
    '-',
    { label: 'Copy reference', icon: 'copy', run: () => copy((face ? [face] : refs).join(', ')) },
    { label: 'Export…', disabled: past, run: then(() => exportDialog(refs)) },
    '-',
    { label: off ? 'Show' : 'Hide', icon: off ? 'eye' : 'eyeOff', run: () => toggleHidden(refs) },
    { label: 'Hide other parts', disabled: !others.length, run: () => app.update({ hidden: others }) },
    { label: 'Show all', run: showAll },
    { label: 'Isolate', disabled: !others.length, run: () => { app.update({ hidden: others }); app.fit(refs); } },
    { label: 'Make transparent…', disabled: past, run: then(() => transparentDialog(refs)) },
    { label: 'Move…', hint: 'M', disabled: past, run: then(() => { app.update({ selection: refs }); moveDialog(); }) },
    ...moved ? [{ label: 'Turn or slide…', disabled: past, run: () => { openDock('motion'); focusJoint(moved.name); } }] : [],
    '-',
    { label: 'Add a note for Claude', icon: 'note', disabled: past, run: then(() => noteDialog(face ? { ref: face, point } : { ref: refs[0] })) },
    '-',
    { label: 'Zoom to selection', run: () => app.fit(refs) },
    { label: `Select copies${copies.length > refs.length ? ` (${num(copies.length)})` : ''}`, disabled: copies.length <= refs.length, run: () => app.update({ selection: copies }) },
    { label: 'Show how it was made', disabled: !canShow(refs), run: () => { unlight(); showSteps(refs); } },
  ], from);
}

// ---- Views and display ----

export const goView = name => app.go(app.fitted(look(app.viewer.cam, ...VIEWS[name]), []), []);
const NAMES = { iso: 'Isometric', front: 'Front', back: 'Back', left: 'Left', right: 'Right', top: 'Top', bottom: 'Bottom' };
const MODES = [['shaded', 'Shaded with edges'], ['plain', 'Shaded'], ['xray', 'Translucent'], ['wireframe', 'Wireframe']];

export function displayItems() {
  const { projection } = app.viewer.cam;
  const project = (value, label) => ({ label, checked: projection === value, run: () => app.setCamera({ ...app.viewer.cam, projection: value }) });
  return [
    ...MODES.map(([value, label]) => ({ label, checked: app.view.mode === value, run: () => app.update({ mode: value }) })),
    '-', { label: 'Studio, with a floor and shadow', checked: !!app.viewer.studio, run: then(() => { app.viewer.studio = !app.viewer.studio; }) },
    '-', project('orthographic', 'Parallel'), project('perspective', 'Perspective'),
    '-', ...Object.keys(VIEWS).map(name => ({ label: NAMES[name], run: () => goView(name) })),
  ];
}

// ---- The window's menu ----

const THEMES = [['light', 'Light'], ['dark', 'Dark'], ['app', 'Same as the app']];
// What the parts are colored by. Only how they are shown: materials, masses, and files stay as they are.
const COLORS = [['materials', 'Materials'], ['assemblies', 'Sub-assemblies']];
export const unitItems = () => [['Millimeters and grams', false], ['Inches and pounds', true]].map(([label, on]) =>
  ({ label, checked: inInches() === on, run: () => { setInches(on); app.unitsChanged(); } }));
export const historyItems = () => [
  { label: 'Make a film…', icon: 'film', run: () => filmDialog().then(app.refresh) },
  { label: 'Clear the history…', disabled: !!app.past, run: then(clearHistory) },
];

export function mainItems() {
  return [
    // Below 700 px the rail is here.
    ...innerWidth < 700 ? [{ heading: 'Panels' }, ...Object.entries(PANELS).map(([id, p]) => ({ label: p.label, icon: p.icon, run: () => openDock(id) })), '-'] : [],
    { heading: 'Theme' },
    ...THEMES.map(([value, label]) => ({ label, checked: (store('cad-theme') ?? 'light') === value, run: () => { store('cad-theme', value); app.themeChanged(); } })),
    '-', { heading: 'Colors' },
    ...COLORS.map(([value, label]) => ({ label, checked: (store('cad-colors') ?? 'materials') === value, run: () => { store('cad-colors', value); app.refresh(); } })),
    '-', { heading: 'Units' }, ...unitItems(),
    '-', { label: 'Show parts being made', checked: showingMade(), run: () => setShowingMade(!showingMade()) },
    '-', { heading: 'Mouse' },
    ...Object.entries(PRESETS).map(([name, preset]) => ({ label: preset.title, checked: app.preset === name, run: () => {
      app.preset = name;
      store('cad-mouse', name);
      say(`${preset.help} Left-drag orbits on empty space, and turns or slides a part that a joint moves.`, 8000);
    } })),
    '-', ...historyItems(),
  ];
}
