// The Motion panel: a slider for each joint of the machine.
import { el, button, iconButton, setIcon } from './ui.js';
import { num, length, words, lengthField, fromLength } from './units.js';
import { app } from './store.js';
import { isPosed, valueOf } from './joints.js';

const shown = (joint, value) => joint.kind === 'hinge' ? `${num(value, 1)}°` : words(length(value));
const field = (joint, value) => joint.kind === 'hinge' ? Number(value.toFixed(2)) : lengthField(value);

// How far its slider goes. Without limits: half a turn to each side, or the size of the model.
function rangeOf(joint) {
  if (joint.limits) return joint.limits;
  if (joint.kind === 'hinge') return [-180, 180];
  const { box } = app.viewer.model, reach = Math.ceil(box.min.distanceTo(box.max));
  return [-reach, reach];
}

let playing = null;

// Through the whole range and back to where it was, on this page only.
function play(name, joint, changed) {
  const home = valueOf(app.viewer.model.joints, name, app.view.pose), [low, high] = rangeOf(joint);
  const stops = joint.limits ? [home, high, low, home] : [home, home + 360];
  const lengths = stops.slice(1).map((v, i) => Math.abs(v - stops[i])), all = lengths.reduce((a, b) => a + b), start = performance.now();
  const set = value => { app.view.pose = { ...app.view.pose, [name]: value }; };
  const stop = () => {
    cancelAnimationFrame(playing.frame);
    playing = null;
    set(home);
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

export function motionPanel(host) {
  const reset = button('Put all back', () => { playing?.stop(); app.update({ pose: {} }); });
  const list = el('div', { className: 'joints' }), none = el('p', { className: 'joints-none', textContent: 'Nothing in this model moves. Ask Claude to add a hinge or a slide.' });
  host.append(none, list, el('div', { className: 'buttons' }, reset));
  let built = null, rows = [];

  function row(name, joint, followers) {
    const [low, high] = rangeOf(joint), set = value => {
      playing?.stop();
      app.update({ pose: { ...app.view.pose, [name]: Math.min(high, Math.max(low, value)) } });
    };
    const slider = el('input', { type: 'range', min: low, max: high, step: 'any', 'aria-label': name, oninput: () => set(Number(slider.value)) });
    // An arrow key moves it by a hundredth, which `any` leaves to the browser.
    slider.onkeydown = e => {
      const way = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[e.key];
      if (way) { e.preventDefault(); set(Number(slider.value) + way * (high - low) / 100); }
    };
    const value = el('input', { type: 'number', step: 'any', 'aria-label': `${name}, ${joint.kind === 'hinge' ? 'degrees' : length(0)[1]}` });
    value.onchange = () => set(joint.kind === 'hinge' ? Number(value.value) || 0 : fromLength(value.value));
    const run = iconButton('play', `Play ${name}`, () => {
      const same = playing?.name === name;
      playing?.stop();
      if (!same) play(name, joint, () => list.isConnected && (sync(), true));
    });
    const follows = followers.map(([other, j]) => ({ other, joint: j, text: el('span') }));
    list.append(el('div', { className: 'joint', role: 'group', 'aria-label': name },
      el('b', { textContent: name, title: name }), value, el('span', { className: 'quiet', textContent: joint.kind === 'hinge' ? '°' : length(0)[1] }), run, slider,
      el('div', { className: 'joint-ends' }, ...joint.limits ? [low, high].map(v => el('span', { textContent: shown(joint, v) })) : [el('span', { textContent: 'No limits' })]),
      ...follows.map(f => el('div', { className: 'joint-ends' }, el('span', { textContent: `${f.other} follows` }), f.text))));
    return { name, joint, slider, value, run, follows };
  }

  function sync() {
    const { joints } = app.viewer.model, { pose } = app.view;
    for (const { name, joint, slider, value, run, follows } of rows) {
      const now = valueOf(joints, name, pose), on = playing?.name === name;
      slider.value = now;
      slider.setAttribute('aria-valuetext', shown(joint, now));
      if (document.activeElement !== value) value.value = field(joint, now);
      if (run.dataset.on !== String(on)) { run.dataset.on = on; setIcon(run, on ? 'pause' : 'play'); }
      slider.disabled = value.disabled = !!app.past;
      run.disabled = !!app.past || (!joint.limits && joint.kind === 'slide');
      for (const f of follows) f.text.textContent = shown(f.joint, valueOf(joints, f.other, pose));
    }
    reset.disabled = !isPosed(pose) || !!app.past;
  }

  return () => {
    const joints = app.viewer.model?.joints ?? new Map(), key = JSON.stringify([[...joints], length(0)[1]]);
    if (key !== built) {
      built = key;
      playing?.stop();
      list.replaceChildren();
      const leads = [...joints].filter(([, j]) => !j.follows);
      const leaderOf = name => joints.get(name).follows ? leaderOf(joints.get(name).follows[0]) : name;
      rows = leads.map(([name, joint]) => row(name, joint, [...joints].filter(([other, j]) => j.follows && leaderOf(other) === name)));
      none.hidden = rows.length > 0;
      reset.parentElement.hidden = !rows.length;
    }
    if (rows.length) sync();
  };
}
