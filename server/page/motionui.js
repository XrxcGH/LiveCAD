// The Motion panel: a slider for each joint of the machine.
import { el, button, iconButton, setIcon } from './ui.js';
import { num, length, words, lengthField, fromLength } from './units.js';
import { app } from './store.js';
import { isPosed, leaderOf, limitsOf, valueOf } from './joints.js';
import { leave, pause, play as playRun, player, seek } from './simulation.js';

const shown = (joint, value) => joint.kind === 'hinge' ? `${num(value, 1)}°` : words(length(value));
const field = (joint, value) => joint.kind === 'hinge' ? Number(value.toFixed(2)) : lengthField(value);

// How far its slider goes. A slide without limits gets the size of the model.
function rangeOf(joint) {
  const { box } = app.viewer.model;
  return limitsOf(joint, Math.ceil(box.min.distanceTo(box.max)));
}
// A hinge without limits goes round and round; its slider shows one turn.
const isWheel = joint => joint.kind === 'hinge' && !joint.limits;
export const reachOf = joint => isWheel(joint) ? [-Infinity, Infinity] : rangeOf(joint);
export const clamp = (value, [low, high]) => Math.min(high, Math.max(low, value));

let playing = null;

// Ends a play or a simulation: every joint goes back to where it was set.
export function halt() { playing?.stop(); leave(); }
// At 0 it is as built, which a pose does not list: a joint put back leaves the pose as it was.
function posed(pose, name, value) {
  const next = { ...pose, [name]: value };
  if (!value) delete next[name];
  return next;
}
// By the slider, the number, or a hand in the view. The caller keeps the value within the limits.
export function moveJoint(name, value) {
  halt();
  app.update({ pose: posed(app.view.pose, name, value) });
}
// The keyboard starts at the slider of this joint.
export const focusJoint = name => [...document.querySelectorAll('.joints input[type=range]')].find(s => s.getAttribute('aria-label') === name)?.focus();

// Through the whole range and back to where it was, on this page only.
function play(name, joint, changed) {
  const home = valueOf(app.viewer.model.joints, name, app.view.pose), [low, high] = rangeOf(joint);
  const stops = joint.limits ? [home, high, low, home] : [home, home + 360];
  const lengths = stops.slice(1).map((v, i) => Math.abs(v - stops[i])), all = lengths.reduce((a, b) => a + b), start = performance.now();
  const set = value => { app.view.pose = { ...app.view.pose, [name]: value }; };
  const stop = () => {
    cancelAnimationFrame(playing.frame);
    playing = null;
    app.view.pose = posed(app.view.pose, name, home);
    app.refresh();
  };
  const step = now => {
    let gone = (now - start) / 4000 * all, i = 0;
    while (i < lengths.length && gone > lengths[i]) gone -= lengths[i++];
    if (i === lengths.length || !changed()) return stop();
    set(stops[i] + Math.sign(stops[i + 1] - stops[i]) * gone);
    app.viewer.apply(app.view);
    playing.frame = requestAnimationFrame(step);
  };
  playing = { name, stop, frame: requestAnimationFrame(step) };
}

// The last simulation: its time, which can be dragged, and what each motor did.
function simulation() {
  const clock = el('span', { className: 'quiet clock' }), run = iconButton('play', 'Play the simulation', () => {
    playing?.stop();
    if (player.playing) pause(); else playRun();
  });
  const time = el('input', { type: 'range', min: 0, step: 'any', 'aria-label': 'Time of the simulation', oninput: () => { playing?.stop(); seek(Number(time.value)); } });
  const facts = el('div', { className: 'run-facts' });
  const section = el('div', { className: 'joint', role: 'group', 'aria-label': 'Simulation' }, el('b', { textContent: 'Simulation' }), clock, run, time, facts);
  let told = null;
  function syncRun() {
    section.hidden = !player.run;
    if (!player.run) return;
    const { id, seconds } = player.run, now = `${num(player.time, 1)} of ${num(seconds, 1)} s`;
    time.max = seconds;
    time.value = player.time;
    time.setAttribute('aria-valuetext', now);
    clock.textContent = now;
    if (run.dataset.on !== String(player.playing)) { run.dataset.on = player.playing; setIcon(run, player.playing ? 'pause' : 'play'); }
    const { joints } = app.viewer.model, summary = app.state.simulation?.summary;
    if (told === id || !summary) return;
    told = id;
    facts.replaceChildren(...Object.entries(summary.joints).filter(([, j]) => j.torque ?? j.drive).map(([name, j]) => el('div', { className: 'joint-ends' },
      el('span', { textContent: name }), el('span', { textContent: `${num((j.torque ?? j.drive)[0], 1)} ${joints.get(name)?.kind === 'slide' ? 'N' : 'N·m'}${j.torque ? `, ${num(j.stall * 100, 0)}% of stall` : ''}` }))),
      ...(summary.notes ?? []).map(note => el('p', { className: 'quiet', textContent: note })));
  }
  return { section, syncRun };
}

export function motionPanel(host) {
  const reset = button('Put all back', () => { halt(); app.update({ pose: {} }); });
  const list = el('div', { className: 'joints' }), none = el('p', { className: 'joints-none', textContent: 'Nothing in this model moves. Ask Claude to add a hinge or a slide.' });
  const { section, syncRun } = simulation();
  host.append(section, none, list, el('div', { className: 'buttons' }, reset));
  let built = null, rows = [];

  function row(name, joint, followers) {
    const [low, high] = rangeOf(joint), set = value => moveJoint(name, clamp(value, reachOf(joint)));
    let turns = 0; // the whole turns of a wheel, in degrees, which its slider leaves out
    const slider = el('input', { type: 'range', min: low, max: high, step: 'any', 'aria-label': name, oninput: () => set(turns + Number(slider.value)) });
    const stand = now => {
      if (isWheel(joint) && Math.abs(now - turns) > 180) turns = 360 * Math.round(now / 360);
      slider.value = now - turns;
    };
    // An arrow key moves it by a hundredth, which `any` leaves to the browser.
    slider.onkeydown = e => {
      const way = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
      if (way) { e.preventDefault(); set(turns + Number(slider.value) + way * (high - low) / 100); }
    };
    const value = el('input', { type: 'number', step: 'any', 'aria-label': `${name}, ${joint.kind === 'hinge' ? 'degrees' : length(0)[1]}` });
    value.onchange = () => set(joint.kind === 'hinge' ? Number(value.value) || 0 : fromLength(value.value));
    const run = iconButton('play', `Play ${name}`, () => {
      const same = playing?.name === name;
      halt();
      if (!same) play(name, joint, () => list.isConnected && (sync(), true));
    });
    const follows = followers.map(([other, j]) => ({ other, joint: j, text: el('span') }));
    list.append(el('div', { className: 'joint', role: 'group', 'aria-label': name },
      el('b', { textContent: name, title: name }), value, el('span', { className: 'quiet', textContent: joint.kind === 'hinge' ? '°' : length(0)[1] }), run, slider,
      el('div', { className: 'joint-ends' }, ...joint.limits ? [low, high].map(v => el('span', { textContent: shown(joint, v) })) : [el('span', { textContent: 'No limits' })]),
      ...follows.map(f => el('div', { className: 'joint-ends' }, el('span', { textContent: `${f.other} follows` }), f.text))));
    return { name, joint, slider, stand, value, run, follows };
  }

  function sync() {
    const { joints } = app.viewer.model, { pose } = app.viewer.placed ?? app.view;
    for (const { name, joint, slider, stand, value, run, follows } of rows) {
      const now = valueOf(joints, name, pose), on = playing?.name === name;
      stand(now);
      slider.setAttribute('aria-valuetext', shown(joint, now));
      if (document.activeElement !== value) value.value = field(joint, now);
      if (run.dataset.on !== String(on)) { run.dataset.on = on; setIcon(run, on ? 'pause' : 'play'); }
      slider.disabled = value.disabled = !!app.past;
      run.disabled = !!app.past || (!joint.limits && joint.kind === 'slide');
      for (const f of follows) f.text.textContent = shown(f.joint, valueOf(joints, f.other, pose));
    }
  }

  const all = () => {
    syncRun();
    if (rows.length) sync();
    reset.parentElement.hidden = !rows.length && !player.run;
    reset.disabled = !app.viewer.placed && !isPosed(app.view.pose) || !!app.past;
  };
  player.changed = () => { if (section.isConnected) all(); };
  return () => {
    const joints = app.viewer.model?.joints ?? new Map(), key = JSON.stringify([[...joints], length(0)[1]]);
    if (key !== built) {
      built = key;
      playing?.stop();
      list.replaceChildren();
      const leads = [...joints].filter(([, j]) => !j.follows);
      rows = leads.map(([name, joint]) => row(name, joint, [...joints].filter(([other, j]) => j.follows && leaderOf(joints, other) === name)));
      none.hidden = rows.length > 0;
    }
    all();
  };
}
