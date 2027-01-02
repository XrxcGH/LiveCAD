// The Film dialog, and films that Claude asks for.
import { $, el, say, openDialog, closeDialog, store } from './ui.js';
import { num } from './units.js';
import { app } from './store.js';
import { api } from './net.js';
import { loadHistory } from './playback.js';
import { beginning, elapsed } from './timeline.js';
import { createReplay } from './replay.js';
import { AHEAD, layOut, makeFilm, makeStudio, drawFrame, disposeStudio, canEncode, bitrateFor } from './film.js';

const FORMATS = { '1080p (16:9)': [1920, 1080], '4K (16:9)': [3840, 2160], 'Vertical (9:16)': [1080, 1920], 'Square (1:1)': [1080, 1080] };
const NO_H264 = 'This browser cannot encode H.264 video, so it cannot make a film.';

const choice = (label, entries, value, onchange) => {
  const select = el('select', { onchange, 'aria-label': label }, ...entries.map(([v, text]) => el('option', { value: v, textContent: text })));
  select.value = value;
  return { select, row: [el('span', { textContent: label }), select] };
};

// The person's film being made, if any. It goes on when the dialog gives way to another tool.
let running = null; // { controller, bar }

export async function filmDialog() {
  let history;
  try { history = await loadHistory(); } catch (error) { return say(`No history: ${error.message}`); }
  if (!history.builds?.length) return say('There is no build to film yet.');
  const count = history.builds.length;
  let preview = null, frame = 0, ticket = 0;

  const by = choice('Length in', [['seconds', 'seconds'], ['speed', 'times real speed']], 'seconds', () => {
    amount.value = by.select.value === 'speed' ? 60 : 30;
    changed();
  });
  const amount = el('input', { type: 'number', min: 1, value: 30, 'aria-label': 'Length or speed', onchange: () => changed() });
  const gap = el('input', { type: 'number', min: 0.1, step: 0.5, value: 2, 'aria-label': 'Longest wait in seconds', title: 'Empty keeps the real waits', onchange: () => changed() });
  const camera = choice('Camera', [['orbit', 'Orbit'], ['follow', 'Follow new parts'], ['grow', 'Zoom out as it grows'], ['still', 'No movement'], ['recorded', 'As recorded']], 'orbit', () => changed());
  const format = choice('Format', Object.keys(FORMATS).map(k => [k, k]), '1080p (16:9)', () => changed());
  const background = choice('Background', [['light', 'Light'], ['dark', 'Dark']],
    document.documentElement.dataset.theme, () => changed());
  const colors = choice('Colors', [['materials', 'Materials'], ['assemblies', 'Sub-assemblies']], store('cad-colors') ?? 'materials', () => changed());
  const captions = el('input', { type: 'checkbox', checked: true, onchange: () => changed() }), specs = el('input', { type: 'checkbox', checked: true, onchange: () => changed() });
  // Only a script can be run again to find how its parts were made.
  const steps = el('input', { type: 'checkbox', onchange: () => changed() }), script = /\.py$/i.test(app.state?.model?.path);
  // What the machine does after the last build.
  const { simulation } = app.state, ran = simulation?.summary && simulation.build === history.builds.at(-1).id;
  const motion = choice('Motion', [['', 'None'], ...app.viewer.model?.joints.size ? [['joints', 'Move each joint']] : [], ...ran ? [['simulation', 'Simulation']] : []], '', () => changed());
  const pick = (label, value) => {
    const input = el('input', { type: 'range', min: 0, max: count - 1, step: 1, value, 'aria-label': label, oninput: () => changed() });
    const text = el('span', { className: 'u' });
    return { input, text, row: [el('span', { textContent: label }), el('span', { className: 'with' }, input, text)] };
  };
  const first = pick('First build', beginning(history.builds)), last = pick('Last build', count - 1);
  const canvas = el('canvas', { id: 'filmPreview', role: 'img', 'aria-label': 'Film preview' });
  const estimate = el('p', { role: 'status', className: 'small' });
  const bar = running?.bar ?? el('progress', { max: 1, value: 0, hidden: true, 'aria-label': 'Making the film' });
  const save = el('button', { type: 'button', textContent: 'Save the film', className: 'primary', onclick: () => make() });

  const options = () => {
    for (const p of [first, last]) p.text.textContent = history.builds[p.input.value].id;
    const a = Number(first.input.value), b = Number(last.input.value);
    const value = Number(amount.value);
    // The simulation is of the last build.
    for (const o of motion.select.options) if (o.value === 'simulation' && (o.disabled = Math.max(a, b) < count - 1) && o.selected) motion.select.value = '';
    return {
      from: history.builds[Math.min(a, b)].id, to: history.builds[Math.max(a, b)].id,
      ...by.select.value === 'speed' ? { speed: value > 0 ? value : 1 } : { seconds: value > 0 ? Math.min(value, 3600) : 30 },
      gap: Number(gap.value) > 0 ? Number(gap.value) : null,
      camera: camera.select.value, size: FORMATS[format.select.value], fps: 30, captions: captions.checked, specs: specs.checked, steps: steps.checked, background: background.select.value, colors: colors.select.value, motion: motion.select.value === 'joints' || motion.select.value || false,
    };
  };

  const stopPreview = () => {
    ticket++;
    cancelAnimationFrame(frame);
    if (preview) { preview.replay.forget(); disposeStudio(preview.studio); preview = null; }
  };

  // One film at a time, made with the settings it started with.
  const lock = () => { for (const node of [...$('dialogBody').querySelectorAll('input, select'), save]) node.disabled = !!running; };

  async function changed() {
    stopPreview();
    const chosen = options(), asked = ticket, timeline = await layOut(history, chosen);
    if (asked !== ticket) return; // another choice came in between, or the dialog closed
    const bytes = bitrateFor(chosen.size, chosen.fps) * timeline.seconds / 8;
    estimate.textContent = `${elapsed(timeline.seconds)} long, about ${num(bytes / 1e6, bytes < 1e7 ? 1 : 0)} MB.`
      + (timeline.leftOut ? ` ${num(timeline.leftOut)} builds are left out to fit.` : '')
      + (chosen.steps ? ' Up to 5 s longer when saved. Steps that are missing are found first, which takes about a first build.' : '');
    const scale = 480 / Math.max(...chosen.size);
    const size = chosen.size.map(v => Math.round(v * scale));
    [canvas.width, canvas.height] = size;
    const studio = makeStudio(chosen.background, chosen.colors);
    const mine = preview = { studio, replay: createReplay(studio.viewer, timeline, AHEAD, true) };
    const ctx = canvas.getContext('2d'), current = app.viewer.cam;
    let began = null;
    // Loops the film at its real pace, skipping what it cannot draw in time.
    const step = async now => {
      began ??= now;
      try {
        await drawFrame(studio, mine.replay, (now - began) / 1000 % timeline.seconds, chosen, size, current, ctx);
      } catch { return; }
      if (preview === mine) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    const ok = await canEncode(chosen.size, chosen.fps);
    if (preview !== mine) return;
    save.disabled = !ok || !!running;
    if (!ok) estimate.textContent = NO_H264;
  }

  async function make() {
    const chosen = options();
    stopPreview();
    const controller = new AbortController(), { signal } = controller;
    running = { controller, bar };
    bar.value = 0;
    bar.hidden = false;
    lock();
    try {
      const film = await makeFilm(history, chosen, { signal, progress: done => { bar.value = done; } });
      const link = el('a', { href: URL.createObjectURL(film.blob), download: `${(app.state?.model?.name ?? 'model').replace(/\.[^.]*$/, '')}.mp4` });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      const shown = film.stepped === undefined ? '' : !film.stepped ? '. No part had steps to show.'
        : film.stepped === 1 ? '. 1 part shows how it was made.' : `. ${num(film.stepped)} parts show how they were made.`;
      say(`Film saved, ${num(film.blob.size / 1e6, 1)} MB${shown}`, 6000);
      if (bar.isConnected) closeDialog(true);
    } catch (error) {
      if (error.name !== 'AbortError') say(`Could not make the film: ${error.message}`, 8000);
    } finally {
      // A canceled film has already made way, maybe for another.
      if (running?.controller === controller) running = null;
      // The dialog may be a later one, showing this film's progress.
      if (bar.isConnected && !running) { bar.hidden = true; for (const node of $('dialogBody').querySelectorAll('input, select, .primary')) node.disabled = false; }
    }
  }

  // Only the cross and Escape cancel the film.
  const cancel = () => { running?.controller.abort(); running = null; stopPreview(); };
  openDialog({
    id: 'film', title: 'Make a film', closeOnly: true, ok: stopPreview, cancel,
    body: [canvas, el('div', { className: 'form' }, el('span', { textContent: 'Length' }), el('span', { className: 'with' }, amount, by.select), el('span', { textContent: 'Longest wait' }), el('span', { className: 'with' }, gap, el('span', { className: 'u', textContent: 's' })),
      ...camera.row, ...motion.select.options.length > 1 ? motion.row : [], ...format.row, ...background.row, ...colors.row, ...count > 1 ? [...first.row, ...last.row] : []),
    el('div', { className: 'line' }, el('label', { className: 'check' }, captions, 'Captions'), el('label', { className: 'check' }, specs, 'Specs table'),
      ...script ? [el('label', { className: 'check' }, steps, 'Show how parts are made')] : []), estimate, bar, el('div', { className: 'buttons' }, save)],
  });
  lock();
  changed();
}

// The server's `film` event: make it, and send it back.
let working = false;
export async function filmForClaude(request) {
  const post = (path, body, type) => api(`film/${encodeURIComponent(request.id)}${path}`, body, type);
  if (working) return post('/error', { error: 'the window is already making a film' });
  working = true;
  try {
    const history = await loadHistory();
    // A refused progress post means the film was canceled.
    const film = await makeFilm(history, request, { progress: done => post('/progress', { done }) });
    await post('', film.blob, 'video/mp4');
  } catch (error) {
    await post('/error', { error: error.message }).catch(() => {});
  } finally {
    working = false;
  }
}
