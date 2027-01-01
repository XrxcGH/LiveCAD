// The timeline under the view: every build as a mark, looking at an old one, and playing them all. Local to this page.
import { $, el, button, setIcon, say, openDialog, closeDialog, menuUnder } from './ui.js';
import { num, mass, words } from './units.js';
import { app } from './store.js';
import { api } from './net.js';
import { makeTimeline } from './timeline.js';
import { createReplay } from './replay.js';
import { createTrack } from './track.js';
import { kindOf } from './marks.js';
import { clock } from './log.js';
import { nameOf } from './refs.js';
import { historyItems } from './menus.js';
import { filmDialog } from './filmui.js';

// items: the builds and the failed builds between them, oldest first: { time, kind, build?, index?, text?, said? }.
let history = null, items = [], replay = null, stale = true, track = null;
let seen = null, asking = false, again = false, failedLoad = false;
let playing = 0, time = 0, wanted = null, busy = false;

export const heldBuilds = () => replay?.held() ?? [];
export const loadHistory = async () => (await api('history')).json();

// ---- What happened ----

function arrange() {
  const { builds, activity } = history;
  items = [...builds.map((build, index) => ({ time: build.time, kind: kindOf(build, builds[index - 1]), build, index })),
    ...activity.filter(a => a.kind === 'build' && a.ok === false).map(a => ({ time: a.time, kind: 'failed', text: a.text }))]
    .sort((a, b) => a.time - b.time);
  // What Claude said since the build before is what the build was for.
  const said = activity.filter(a => a.by === 'claude' && a.kind !== 'build' && a.kind !== 'export');
  let k = 0;
  for (const item of items) for (; k < said.length && said[k].time <= item.time; k++) item.said = said[k].text;
  stale = true;
  track.set(items);
  $('time').max = Math.max(0, items.length - 1);
  describe();
}

async function reload() {
  if (asking) { again = true; return; }
  asking = true;
  try {
    do { again = false; history = await loadHistory(); } while (again);
    failedLoad = false;
    arrange();
  } catch (error) { failedLoad = true; say(`The history did not load: ${error.message}`); }
  asking = false;
}

// Called with every state. Only what is new is added: after 1,000 builds the whole history is large.
export function historyChanged(state) {
  const lines = state.activity ?? [], last = lines.at(-1)?.id ?? 0, before = seen;
  seen = last;
  if (before === null || last < before || failedLoad) return reload();
  const fresh = lines.filter(line => line.id > before);
  if (!fresh.length) return;
  const built = fresh.filter(line => line.kind === 'build' && line.ok), { shown, seconds, summary, change } = state.build;
  if (asking || !history || fresh[0].id > before + 1 || built.length > 1 || built.some(line => line.build !== shown)) return reload();
  history.activity.push(...fresh);
  if (built.length) history.builds.push({ id: shown, time: built[0].time, path: state.model.path, name: state.model.name, seconds, summary, change, mass: state.mass });
  if (fresh.some(line => line.kind === 'build' || line.by === 'claude')) arrange();
}
// The server was started again: its history may be another one.
export function forgetHistory() { seen = null; }

// ---- Looking back ----

function ready() {
  if (stale) {
    const n = history?.builds.length ?? 0;
    const timeline = n && makeTimeline(history, { seconds: Math.max(6, Math.min(60, n), n / 15), gap: 2 });
    replay = timeline ? createReplay(app.viewer, timeline) : null;
    stale = false;
  }
  return replay;
}

let index = -1; // the build on screen while looking back
function describe() {
  const total = history?.builds.length ?? 0;
  if (!app.past) index = total - 1;
  const at = items.findIndex(i => i.index === index), build = items[at]?.build;
  track.current(at);
  $('time').value = Math.max(0, at);
  $('time').setAttribute('aria-valuetext', build ? `Build ${build.id}, ${clock(build.time)}` : 'No builds yet');
  $('bLive').setAttribute('aria-pressed', !app.past);
  $('bPlay').disabled = !total;
  app.pastBuild = app.past && build ? build : null;
  if (app.past) app.statusChanged();
}

// Names with how many of each, the first three.
function names(refs) {
  const count = new Map();
  for (const ref of refs) { const { name } = nameOf(ref); count.set(name, (count.get(name) ?? 0) + 1); }
  const all = [...count].map(([name, n]) => n > 1 ? `${name} (${num(n)})` : name);
  return all.slice(0, 3).join(', ') + (all.length > 3 ? ` and ${num(all.length - 3)} more` : '');
}
// The hover text of one build, or of a group.
function tell(some) {
  const p = (text, className = '') => el('p', { textContent: text, className });
  if (some.length > 1) {
    const count = kind => some.filter(i => i.kind === kind).length;
    const what = [['added', 'with new parts'], ['changed', 'changed'], ['removed', 'with parts removed'], ['failed', 'failed']].filter(([k]) => count(k)).map(([k, text]) => `${num(count(k))} ${text}`);
    return [el('b', { textContent: `${num(some.length)} builds, ${clock(some[0].time)} to ${clock(some.at(-1).time)}` }), p(what.join(', ')), p('Click to open the group', 'small')];
  }
  const [item] = some, { build } = item;
  if (!build) return [el('b', { textContent: `Failed, ${clock(item.time)}` }), p(item.text)];
  const { change } = build, rows = item.kind === 'opened' ? [p(`Opened ${build.name}`)]
    : ['added', 'changed', 'removed'].filter(k => change[k].length).map(k => p(`${k[0].toUpperCase()}${k.slice(1)}: ${names(change[k])}`));
  return [el('b', { textContent: `Build ${build.id}, ${clock(build.time)}` }), ...item.said ? [p(item.said)] : [], ...rows.length ? rows : [p('No change')],
    p([`${num(build.summary.parts)} ${build.summary.parts === 1 ? 'part' : 'parts'}`, ...build.mass?.total ? [words(mass(build.mass.total))] : [], `built in ${num(build.seconds, 1)} s`].join(', '), 'small')];
}

// Draws the newest time asked for; times asked while one is loading are skipped.
async function seek(t) {
  wanted = t;
  if (busy) return;
  busy = true;
  try {
    while (wanted !== null && app.past) {
      const next = wanted, from = replay;
      wanted = null;
      await from.prepare(next);
      if (!app.past || from !== replay) continue;
      time = next;
      const shown = app.viewer.model?.of;
      from.draw(time, app.pastView());
      if (app.viewer.model?.of !== shown) app.pastShown();
    }
  } catch (error) {
    say(`Could not load that build: ${error.message}`);
  }
  busy = false;
}

function go(t) {
  if (!app.past) app.enterPast();
  time = t;
  const now = replay.timeline.indexAt(t);
  // The marks and the title change only from build to build.
  if (now !== index || !app.pastBuild) { index = now; describe(); }
  seek(t);
}

// Runs from one time to another at the timeline's own pace.
function run(from, to, done) {
  let began = null;
  cancelAnimationFrame(playing);
  const step = now => {
    began ??= now;
    const t = from + (now - began) / 1000;
    if (t >= to) { playing = 0; return done(); }
    go(t);
    playing = requestAnimationFrame(step);
  };
  playing = requestAnimationFrame(step);
}

const still = matchMedia('(prefers-reduced-motion: reduce)');
// Shows one item: what its build changed plays once, then it rests.
function choose(i) {
  stop();
  const item = items[i];
  if (!item) return;
  if (item.kind === 'failed') say(`This build failed, so the one before it is shown. ${item.text}`, 8000);
  const to = item.index ?? items.slice(0, i).findLast(x => x.build)?.index;
  if (to === undefined || !history) return;
  if (to === history.builds.length - 1 && item.build) return live();
  const { timeline } = ready(), start = timeline.starts[to], end = (timeline.starts[to + 1] ?? timeline.seconds) - 1e-3, rest = Math.min(start + 1.3, end);
  if (still.matches || document.hidden) return go(rest);
  run(start, rest, () => go(rest));
}

export function live() {
  if (!app.past) return false;
  stop();
  app.past = null;
  wanted = null;
  describe();
  app.showLive();
  return true;
}

function setPlay(name, label) {
  setIcon($('bPlay'), name);
  $('bPlay').title = `${label} (H)`;
  $('bPlay').setAttribute('aria-label', label);
}
let rolling = false;
function stop() {
  cancelAnimationFrame(playing);
  playing = 0;
  rolling = false;
  setPlay('play', 'Play');
}
export function togglePlay() {
  if (rolling) return stop();
  const { timeline } = ready() ?? {};
  if (!timeline) return say('There is no build to play yet.');
  setPlay('pause', 'Pause');
  rolling = true;
  run(app.past && time < timeline.seconds - 0.05 ? time : 0, timeline.seconds, live);
}

export function clearHistory() {
  stop();
  openDialog({
    id: 'clear', title: 'Clear the history', closeOnly: true,
    body: [el('p', { textContent: 'Deletes every build except the one shown and the one before it. They can no longer be played or filmed. This cannot be undone.' }),
      el('div', { className: 'buttons' }, button('Keep the history', () => closeDialog(false)), button('Delete the builds', () => {
        closeDialog(true);
        live();
        api('history/clear', {}).then(reload).then(() => say('The history is cleared')).catch(error => say(`Could not clear it: ${error.message}`, 6000));
      }, { className: 'danger' }))],
  });
}

export function initPlayback() {
  track = createTrack({ choose, tell, zoomed: on => { $('bAll').hidden = !on; } });
  setPlay('play', 'Play');
  setIcon($('bFilm'), 'film');
  setIcon($('bHistory'), 'more');
  $('bPlay').onclick = togglePlay;
  $('bLive').onclick = () => live();
  $('bBack').onclick = () => live();
  $('bAll').onclick = () => track.all();
  $('time').oninput = () => choose(Number($('time').value));
  $('bFilm').onclick = () => { stop(); filmDialog().then(app.refresh); };
  $('bHistory').onclick = () => { stop(); menuUnder($('bHistory'), historyItems()); };
}
