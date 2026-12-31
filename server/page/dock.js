// The rail at the right edge and the one panel it opens beside itself.
import { $, iconButton, setIcon, store } from './ui.js';
import { app } from './store.js';
import { initGrip, setPanel } from './tree.js';
import { propertiesPanel } from './props.js';
import { looksPanel, partsTable } from './lists.js';
import { checksPanel } from './checksui.js';
import { motionPanel } from './motionui.js';
import { activityPanel, notesPanel } from './log.js';

// Each panel builds its content once it opens, and answers a function that brings it up to date.
export const PANELS = {
  properties: { icon: 'properties', label: 'Properties', make: propertiesPanel },
  looks: { icon: 'appearance', label: 'Appearance and material', make: looksPanel },
  table: { icon: 'table', label: 'Parts table', make: partsTable },
  motion: { icon: 'motion', label: 'Motion', make: motionPanel },
  checks: { icon: 'checks', label: 'Checks', make: checksPanel },
  activity: { icon: 'activity', label: 'Activity', make: activityPanel },
  notes: { icon: 'note', label: 'Notes', make: notesPanel },
};
let shown = null, update = null;

export function openDock(name, toggle = false) {
  shown = toggle && shown === name ? null : name;
  const panel = PANELS[shown];
  $('dock').hidden = $('dockGrip').hidden = !panel;
  for (const [id, p] of Object.entries(PANELS)) p.button.setAttribute('aria-expanded', id === shown);
  store('cad-dock', shown ?? 'none');
  $('dockBody').replaceChildren();
  $('dockBody').scrollTop = 0;
  update = null;
  if (!panel) return;
  // On a narrow window both sides are drawers over the view.
  if (innerWidth < 700) setPanel(false);
  $('dockTitle').textContent = panel.label;
  $('dock').setAttribute('aria-label', panel.label);
  update = panel.make($('dockBody'));
  update();
}
export const updateDock = () => update?.();

export function initDock() {
  setIcon($('dockClose'), 'close');
  $('dockClose').onclick = () => {
    const from = PANELS[shown].button;
    openDock(null);
    // Below 700 px there is no rail.
    (from.offsetParent ? from : $('bMenu')).focus();
  };
  for (const [id, panel] of Object.entries(PANELS)) {
    panel.button = iconButton(panel.icon, panel.label, () => openDock(id, true));
    panel.button.setAttribute('aria-controls', 'dock');
    $('rail').append(panel.button);
  }
  initGrip($('dockGrip'), $('dock'), 'dock-width', innerWidth < 1000 ? 280 : 300, -1);
  const last = store('cad-dock');
  openDock(PANELS[last] && innerWidth >= 700 ? last : !last && innerWidth >= 1200 ? 'properties' : null);
}
export function badge(name, count) {
  const b = PANELS[name].button;
  b.dataset.count = count || '';
  b.setAttribute('aria-label', count ? `${PANELS[name].label}, ${count}` : PANELS[name].label);
}
// The button of a panel that has nothing for this model is left out, unless that panel is open.
export function showButton(name, useful) { PANELS[name].button.hidden = !useful && shown !== name; }
app.openDock = openDock;
