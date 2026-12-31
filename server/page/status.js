// The title bar, the strips over the view, and what the view says while it is empty.
import { $, setIcon, menuUnder, closeDialog, dialogId } from './ui.js';
import { num, inInches } from './units.js';
import { app } from './store.js';
import { clock, renderNow } from './log.js';
import { modelName, nameOf } from './refs.js';
import { mainItems, unitItems } from './menus.js';
import { errorDialog } from './tools.js';
import { TOOLS } from './toolbar.js';

const FIRST = 'The first start gets the CAD tools ready, which can take a minute and a half. Later starts take a few seconds.';

function emptyText(state, lost) {
  const { build, model } = state ?? {};
  if (!state) return lost ? ['No connection', 'The CAD server does not answer. Ask Claude to open the CAD window again.'] : ['Connecting', ''];
  if (build.status === 'setup') return ['Starting the CAD tools', FIRST];
  if (build.status === 'error') return ['Nothing to show yet', 'The first build failed. Details are above, and Claude sees them too.'];
  if (build.status === 'building') return [`Building ${model?.name ?? ''}`, 'The first build of a large model can take a minute.'];
  if (build.status === 'new') return [nameOf(model.title).name, state.activity.findLast(a => a.by === 'claude')?.text ?? 'Parts appear here as they are made.'];
  if (model) return [`Loading ${model.name}`, ''];
  return ['No model yet', 'Tell Claude what to design, or ask it to open a .py, .step, or .brep file.'];
}

export function renderStatus(lost) {
  const state = app.state, { status, shown, error, seconds } = state?.build ?? {}, past = app.pastBuild;
  const busy = status === 'building' || status === 'setup', failed = status === 'error';
  const [tone, text] = lost ? ['bad', 'No connection'] : !state ? ['', 'Connecting'] : app.past ? ['old', 'Old build'] : status === 'setup' ? ['busy', 'Starting']
    : busy ? ['busy', shown == null ? 'Building' : 'Building, earlier version shown'] : failed ? ['bad', 'Build failed'] : status === 'new' ? ['', 'New project'] : status === 'ok' ? ['ok', 'Up to date'] : app.viewer.model ? ['old', 'Not open'] : ['', 'Ready'];
  $('docState').className = tone;
  $('docState').lastElementChild.textContent = text;
  $('docState').title = status === 'ok' && seconds != null ? `${text}, built in ${num(seconds, 1)} s` : text === 'Not open' ? 'The CAD server started again. Ask Claude to open the file.' : text;
  const file = state?.model?.name, own = modelName() ?? (state?.model?.title ? nameOf(state.model.title) : null);
  // Until the model is here its own name is not known: nothing, rather than the file's for a moment.
  $('docName').textContent = $('docName').title = own?.name ?? (!file ? 'No model' : app.viewer.model || failed ? file : '');
  $('docFile').textContent = $('docFile').title = own ? [own.number, file].filter(Boolean).join('  ') : '';
  $('docBuild').textContent = past ? `Build ${past.id}` : shown == null ? '' : `Build ${shown}`;
  document.title = file ? `${own?.name ?? file} - CAD viewer` : 'CAD viewer';
  $('bUnits').textContent = inInches() ? 'in, lb' : 'mm, g';

  $('sLost').hidden = !lost;
  $('sFailed').hidden = !failed || lost;
  // The alert is read out again only when its words change.
  const line = failed ? `${error?.file ? `${error.file.split(/[\\/]/).pop()}${error.line ? `, line ${error.line}` : ''}: ` : ''}${(error?.message ?? 'no message').split('\n')[0]}${shown == null ? '' : '. The view shows the earlier version.'}` : '';
  if ($('errLine').textContent !== line) $('errLine').textContent = $('errLine').title = line;
  $('stage').classList.toggle('stale', failed && shown != null && !app.past);
  if (!failed && dialogId() === 'error') closeDialog(true);
  $('sPast').hidden = !app.past;
  if (past) $('pastLine').textContent = `Build ${past.id}, ${clock(past.time)}. This is not the current model.`;
  const moved = Object.keys(app.view.moves).length;
  $('sMoved').hidden = !moved || !!app.past;
  $('movedLine').textContent = `${num(moved)} ${moved === 1 ? 'part is' : 'parts are'} moved for a look. The script is unchanged.`;

  const [title, more] = emptyText(state, lost);
  $('empty').hidden = !!app.viewer.model;
  $('empty').firstElementChild.textContent = title;
  $('empty').lastElementChild.textContent = more;
  $('bExport').disabled = shown == null || !!app.past || lost;
  if (state) renderNow(state);
}

export function initStatus() {
  // The view cube stays clear of the strips, however many and however tall.
  new ResizeObserver(([entry]) => { const h = entry.target.offsetHeight; $('navigator').style.top = h ? `${h + 8}px` : ''; }).observe($('strips'));
  setIcon($('bMenu'), 'menu');
  $('bMenu').onclick = () => menuUnder($('bMenu'), mainItems());
  $('bUnits').onclick = () => menuUnder($('bUnits'), unitItems());
  $('bExport').onclick = () => TOOLS.export.run();
  $('bError').onclick = () => { errorDialog(); app.refresh(); };
  $('bUnmove').onclick = () => app.update({ moves: {} });
}
