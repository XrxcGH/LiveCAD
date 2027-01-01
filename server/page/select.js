// What a hover, a click and a right click on the view mean, and pinning a note.
import { $, say, closeDialog, dialogId } from './ui.js';
import { app } from './store.js';
import { splitRef, partRefs } from './refs.js';
import { markTree, revealSelection, setPanel } from './tree.js';
import { noteDialog } from './tools.js';
import { contextMenu, isLive } from './menus.js';
import { movable } from './drag.js';

const { view } = app;
let frame = 0, timer = 0, cost = 0, at = null, last = null;

export function hover(point) {
  at = point;
  clearTimeout(timer);
  const run = () => {
    frame = 0;
    if (app.nav.busy()) return; // what was under the pointer may be in the hand by now
    let found = [];
    if (at && !app.placing) {
      const start = performance.now();
      found = app.viewer.pick(...at, app.filter);
      cost = performance.now() - start;
    }
    const ref = found[0]?.ref ?? null;
    // A press takes the nearest face, also when an edge lights up. shortcut: no hand while only edges are picked,
    // pick faces as well if that is ever missed.
    $('stage').classList.toggle('movable', !!movable(found.find(f => splitRef(f.ref).kind !== 'edge')?.part.ref));
    if (ref === app.viewer.hover) return;
    app.viewer.setHover(ref);
    markTree();
  };
  // A heavy model is only picked once the pointer rests.
  if (cost > 12) timer = setTimeout(run, 120);
  else frame ||= requestAnimationFrame(run);
}

const toggle = (list, item) => list.includes(item) ? list.filter(x => x !== item) : [...list, item];
const select = selection => { app.update({ selection }); revealSelection(); };
export const forgetClick = () => { last = null; };

export function click([x, y], add) {
  const { viewer } = app;
  if (app.placing) return placeNote(x, y);
  const found = viewer.pick(x, y, app.filter);
  if (!found.length) { last = null; if (!add && view.selection.length) select([]); return; }
  const top = found[0].ref;
  if (add) { last = null; return select(toggle(view.selection, top)); }
  // While measuring, a plain click pairs with the one before.
  if (dialogId() === 'measure') return select(view.selection.includes(top) ? toggle(view.selection, top) : [...view.selection.slice(-1), top]);
  const same = last && last.cam === viewer.cam && last.pose === view.pose && Math.hypot(x - last.x, y - last.y) < 5;
  // Clicks on one spot alternate: select, deselect, then the next thing behind.
  const count = same ? last.count + 1 : view.selection.length === 1 && view.selection[0] === top ? 1 : 0;
  last = { x, y, cam: viewer.cam, pose: view.pose, count };
  select(count % 2 ? [] : [found[(count / 2) % found.length].ref]);
}

const rounded = point => point.map(v => Math.round(v * 1000) / 1000);

// A right click that did not drag: the menu for what is under it, selecting it so it shows.
export function rightClick([x, y]) {
  const box = $('gl').getBoundingClientRect(), hit = app.viewer.pick(x, y, 'face')[0];
  app.viewer.setHover(null);
  if (!hit) return contextMenu(null, box.left + x, box.top + y, $('viewport'));
  const inSelection = view.selection.some(r => splitRef(r).part === hit.part.ref);
  if (!inSelection) select([app.filter === 'part' ? hit.part.ref : hit.ref]);
  contextMenu({ refs: inSelection ? partRefs(view.selection) : [hit.part.ref], face: hit.ref.includes('#face') ? hit.ref : undefined, point: rounded(hit.point) }, box.left + x, box.top + y, $('viewport'));
}
export function selectionMenu(x, y, from) {
  const refs = partRefs(view.selection), face = view.selection.length === 1 && view.selection[0].includes('#face') ? view.selection[0] : undefined;
  contextMenu(refs.length ? { refs, face } : null, x, y, from);
}

export function setPlacing(on) {
  app.placing = on;
  $('stage').classList.toggle('placing', on);
  // On a narrow window the drawers would cover both the model and the instruction.
  if (on && innerWidth < 700 && !($('dock').hidden && $('panel').hidden)) { app.openDock(null); setPanel(false); $('viewport').focus(); }
  if (on) { closeDialog(true); app.viewer.setHover(null); say('Click a face to pin a note for Claude. Esc cancels.', 60_000); }
  else say('', 0);
  app.refresh(); // the handles of the dialog that closed go with it
}
app.setPlacing = setPlacing;

function placeNote(x, y) {
  const found = app.viewer.pick(x, y, 'face')[0];
  if (!found) return;
  setPlacing(false);
  // The history can be entered after placing began, and face numbers differ from build to build.
  if (!isLive()) return;
  select([found.ref]);
  noteDialog({ ref: found.ref, point: rounded(found.point) });
  app.toolbarChanged();
}
