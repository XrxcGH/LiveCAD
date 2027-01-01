// The Activity and Notes panels, and the line that says what Claude is doing.
import { $, el, iconButton, say, stand } from './ui.js';
import { icon } from './icons.js';
import { num } from './units.js';
import { app } from './store.js';
import { api } from './net.js';
import { nameOf } from './refs.js';
import { badge } from './dock.js';

export const clock = seconds => new Date(seconds * 1000).toTimeString().slice(0, 5);

// Newest first; equal lines that follow each other are one, with a count.
function grouped(lines) {
  const out = [];
  for (const line of lines) {
    const last = out.at(-1);
    // `first` keeps naming the group while equal lines join it.
    if (last && last.text === line.text && last.by === line.by && last.ok === line.ok) Object.assign(last, { ...line, times: last.times + 1, refs: [...new Set([...last.refs, ...line.refs ?? []])] });
    else out.push({ ...line, first: line.id, times: 1, refs: line.refs ?? [] });
  }
  return out.reverse();
}

export function activityPanel(host) {
  const list = el('ul', { className: 'log', 'aria-label': 'Activity, newest first' });
  host.append(list);
  let newest = null, opened = 0;
  return () => {
    const lines = app.state?.activity ?? [], last = lines.at(-1)?.id ?? 0;
    if (last === newest) return;
    newest = last;
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.line : null;
    list.replaceChildren(...grouped(lines).map(line => {
      const ok = line.ok !== false, detail = line.detail ? el('p', { textContent: line.detail }) : null;
      const mark = icon(ok ? 'check' : 'cross');
      mark.setAttribute('role', 'img');
      mark.setAttribute('aria-label', ok ? 'ok' : 'failed');
      mark.removeAttribute('aria-hidden');
      const head = el('button', { type: 'button', title: line.detail || line.text, onclick: () => {
        opened = opened === line.id ? 0 : line.id;
        open();
        if (line.refs.length && opened) app.showRefs(line.refs);
      } }, mark, el('span', { textContent: line.text }), ...line.times > 1 ? [el('small', { textContent: `× ${num(line.times)}` })] : [],
      el('time', { textContent: clock(line.time), dateTime: new Date(line.time * 1000).toISOString() }));
      const open = () => { head.setAttribute('aria-expanded', opened === line.id); if (detail) detail.hidden = opened !== line.id; };
      open();
      head.dataset.line = line.first;
      return el('li', { className: `${ok ? '' : 'failed'}${line.by === 'claude' ? ' claude' : ''}` }, head, ...detail ? [detail] : []);
    }));
    if (!lines.length) list.append(el('li', { className: 'none', textContent: 'Nothing has happened yet.' }));
    if (focused) list.querySelector(`[data-line="${focused}"]`)?.focus({ preventScroll: true });
  };
}

export function notesPanel(host) {
  const list = el('ul', { className: 'notes' });
  host.append(list, el('button', { type: 'button', textContent: 'Add a note for Claude', className: 'wide', onclick: () => app.setPlacing(true) }));
  let drawn = '';
  return () => {
    const notes = app.state?.notes ?? [], key = JSON.stringify(notes);
    if (key === drawn) return;
    drawn = key;
    // Marking a note done removes its button: the focus stays on the note.
    const focused = list.contains(document.activeElement) ? document.activeElement.closest('li').dataset.id : null;
    list.replaceChildren(...notes.map(note => {
      const li = el('li', { className: note.done ? 'done' : '', tabIndex: -1 }, el('b', { textContent: `${note.id}` }),
        el('span', { textContent: note.text, title: note.ref ?? '' }));
      li.dataset.id = note.id;
      if (!note.done) li.append(iconButton('check', `Mark note ${note.id} done`, () => api('notes/done', { id: note.id }).catch(error => say(error.message))));
      return li;
    }));
    if (!notes.length) list.append(el('li', { className: 'none', textContent: 'No notes yet. A note is pinned to a face, and Claude can read it.' }));
    if (focused) list.querySelector(`[data-id="${focused}"]`)?.focus({ preventScroll: true });
  };
}
export function showNote(id) {
  app.openDock('notes');
  const li = $('dockBody').querySelector(`[data-id="${Number(id)}"]`);
  li?.focus();
  li?.scrollIntoView({ block: 'nearest' });
}

// ---- What is going on ----

let heard = null, heardAt = 0, quiet = 0;
export function renderNow(state) {
  const { build, activity = [], notes = [], film, simulation } = state;
  badge('notes', notes.filter(n => !n.done).length);
  const line = activity.findLast(a => a.by === 'claude');
  if (line && line.id !== heard) {
    // What was said before this page opened is old news.
    if (heard !== null) heardAt = Date.now();
    heard = line.id;
  } else heard ??= 0;
  const busy = build.status === 'building' || build.status === 'setup', { progress } = build;
  const fresh = line && Date.now() - heardAt < 20_000;
  $('progress').hidden = !busy;
  $('progress').classList.toggle('known', !!(busy && progress));
  if (progress) $('progress').style.setProperty('--done', Math.min(1, progress.done / (progress.total || 1)));
  clearTimeout(quiet);
  // An empty view says it in the middle.
  if (build.status === 'new') stand(null);
  else if (build.status === 'setup') stand(app.viewer.model ? { busy: true, text: 'Starting the CAD tools' } : null);
  else if (app.making) stand({ text: app.making, more: app.makingPhase && `: ${app.makingPhase}` });
  else if (busy) stand({ busy: true, text: progress ? `Building, ${num(progress.done)} of ${num(progress.total)}${progress.label ? `: ${nameOf(progress.label).name}` : ''}` : fresh ? line.text : `Building ${state.model?.name ?? ''}` });
  else if (simulation?.running) stand({ busy: true, text: `Simulating, ${num(simulation.done * 100, 0)}%` });
  else if (state.steps?.running) stand({ busy: true, text: 'Finding how the parts were made' });
  else if (film && !film.error && film.done < 1) stand({ busy: true, text: `Making the film, ${num(film.done * 100, 0)}%` });
  else {
    stand(fresh ? { text: line.text } : null);
    if (fresh) quiet = setTimeout(() => stand(null), 20_000);
  }
}
