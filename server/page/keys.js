// The keyboard: Escape, the tools' letters, and the camera keys.
import { $, closeMenu, closeDialog } from './ui.js';
import { app } from './store.js';
import { keyCamera } from './nav.js';
import { setPanel } from './tree.js';
import { live } from './playback.js';
import { measurement } from './readout.js';
import { TOOLS, findTool } from './toolbar.js';
import { selectionMenu, setPlacing } from './select.js';
import { revert } from './props.js';
import { forgetSteps } from './steps.js';

function onKey(e) {
  if (e.key === 'Escape') {
    e.preventDefault();
    if (app.nav.putBack()) return;
    if (closeMenu()) return;
    // First the field: a search is cleared, and a property goes back to what it was.
    if (e.target.matches('input[type=search]') && e.target.value) { e.target.value = ''; return e.target.dispatchEvent(new Event('input')); }
    if (e.target.matches('#dockBody input')) return revert(e.target);
    if (closeDialog(false)) return app.refresh();
    if (innerWidth < 700 && !$('dock').hidden) return $('dockClose').click();
    if (innerWidth < 700 && !$('panel').hidden) return setPanel(false);
    if (app.placing) return setPlacing(false);
    if (forgetSteps()) return;
    if (live()) return;
    if (app.view.selection.length || measurement()) app.update({ selection: [] });
    return;
  }
  if (e.altKey && e.code === 'KeyC') { e.preventDefault(); return findTool(); }
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input, select, textarea, #menu')) return;
  if (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) {
    if (e.target.closest('#tree, .tbody')) return;
    e.preventDefault();
    const box = $('viewport').getBoundingClientRect();
    return selectionMenu(box.left + box.width / 2, box.top + box.height / 2, $('viewport'));
  }
  // Letters are the toolbar's shortcuts, only in the view and the tree, so that dictated words start nothing. A lower-case key in TOOLS means without Shift.
  const tool = e.target.closest('#stage, #tree') && /^[a-z]$/i.test(e.key) && Object.values(TOOLS).find(t => t.key === (e.shiftKey ? e.key.toUpperCase() : e.key.toLowerCase()));
  if (tool) { e.preventDefault(); return tool.run(); }
  if (e.target.closest('#tree, #dialog, #panel, .grip, #timeline, #dock, #tabs, .cube')) return;
  const camera = keyCamera(e.key, e.shiftKey, app.viewer.cam);
  if (camera) { e.preventDefault(); app.setCamera(camera); }
}

export function initKeys() {
  document.addEventListener('keydown', onKey);
  // A frame around the view shows where Tab went; a click needs none.
  let tabbed = false;
  document.addEventListener('keydown', e => { tabbed = e.key === 'Tab'; }, true);
  document.addEventListener('pointerdown', () => { tabbed = false; }, true);
  $('viewport').addEventListener('focus', () => $('viewport').classList.toggle('tabbed', tabbed));
}
