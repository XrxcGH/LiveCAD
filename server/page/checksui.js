// The Checks panel: what the server found wrong, and on a click, where.
import { $, el, say } from './ui.js';
import { icon } from './icons.js';
import { num, length, volume, mass, words, inInches } from './units.js';
import { app } from './store.js';
import { shownName, nameOf } from './refs.js';
import { virtualList, rowIndex } from './vlist.js';

// A 20 px drawing for icons.js: a clipboard in ink, and its tick for the accent.
export const checksIcon = 'M7 3.500H4v14h12v-14h-3M7 2h6v3H7z';
export const checksIconAccent = 'M7 11.250l2.250 2.250 4-4.750';

const FIRST = '#d9352c', SECOND = '#1a6fd1', ROW = 36;

// Copies are counted; a group of different parts is not shown as copies of its first.
export function names(refs) {
  const first = shownName(refs[0]);
  if (refs.length === 1) return first;
  return refs.every(r => nameOf(r).name === nameOf(refs[0]).name) ? `${first} × ${num(refs.length)}` : `${first} and ${num(refs.length - 1)} more`;
}

// "8.900 of 8.600 kg": the unit once when both have it.
function ofLimit(grams, max) {
  const [a, unit] = mass(grams), [b, other] = mass(max);
  return unit === other ? `${a} of ${b} ${other}` : `${a} ${unit} of ${b} ${other}`;
}

// The mass limits, over ones first. A limit counts its parts by index, as model.json lists them.
function limited(limits) {
  const { model } = app.viewer ?? {};
  return [...limits].sort((a, b) => (b.mass > b.max) - (a.mass > a.max)).map(one => {
    const over = one.mass > one.max, i = model?.limits?.findIndex(l => l.ref === one.ref);
    const refs = (model?.parts ?? []).filter(p => p.info.limits?.includes(i)).map(p => p.ref);
    const unknown = `${num(one.missing)} ${one.missing === 1 ? 'part has' : 'parts have'} no mass`;
    return { key: `limit ${one.ref}`, title: shownName(one.ref), value: ofLimit(one.mass, one.max), bad: over, refs,
      text: over ? `Over its limit by ${words(mass(one.mass - one.max))}.${one.missing ? ` ${unknown}, not counted.` : ''}`
        : one.missing ? `Not known to be kept: ${unknown}.` : 'Kept.',
      highlight: Object.fromEntries(refs.map(r => [r, over ? FIRST : SECOND])) };
  });
}

// What there is to show, as groups of entries, the most serious first.
function found(checks, limits = []) {
  const { overlaps = [], loose = [], motion = [], making = [], strength = [] } = checks ?? {};
  const name = ref => shownName(ref);
  const paint = (refs, color) => Object.fromEntries(refs.map(r => [r, color]));
  const overlap = o => {
    const pairs = o.pairs?.length ? o.pairs : [[o.a, o.b]], a = pairs.map(p => p[0]), b = pairs.map(p => p[1]);
    const count = o.count ?? pairs.length, fit = o.kind === 'fit';
    return {
      key: `overlap ${o.a} ${o.b} ${o.kind}`, title: `${name(o.a)} and ${name(o.b)}${count > 1 ? ` × ${num(count)}` : ''}`,
      value: words(length(o.depth)), text: `${fit ? 'Fit or thread' : 'Take the same space'}, ${words(volume(o.volume))}`,
      more: [`Red: ${name(o.a)}. Blue: ${name(o.b)}.`], refs: [...a, ...b], highlight: { ...paint(a, FIRST), ...paint(b, SECOND) },
    };
  };
  const byVolume = [...overlaps].sort((a, b) => b.volume - a.volume);
  const clashes = byVolume.filter(o => o.kind !== 'fit').map(overlap), fits = byVolume.filter(o => o.kind === 'fit').map(overlap);
  // Whose joint is gone by now is of a build that is being replaced.
  const moving = motion.filter(m => app.viewer?.model?.joints.has(m.joint)).map(m => {
    const at = v => m.kind === 'hinge' ? `${num(v, 1)}°` : words(length(v));
    return { key: `motion ${m.joint} ${m.a} ${m.b}`, title: `${name(m.a)} and ${name(m.b)}`, value: at(m.worst), text: `Collide as ${m.joint} goes from ${at(m.from)} to ${at(m.to)}`,
      more: [`Shown where it is worst: ${words(volume(m.volume))}.`], refs: [m.a, m.b], highlight: { [m.a]: FIRST, [m.b]: SECOND }, pose: { [m.joint]: m.worst } };
  });
  // One loose item is a part, or a group of parts that hang together.
  const lone = loose.map(item => [item].flat()).map(refs => ({ key: `loose ${refs.join()}`, title: names(refs), value: '',
    text: refs.length > 1 ? 'Together they touch nothing else.' : 'Touches nothing else.', refs, highlight: paint(refs, FIRST) }));
  const made = making.flatMap(m => m.findings.map((f, i) => {
    const faces = m.refs.flatMap(ref => (f.faces ?? []).map(n => `${ref}#face${n}`));
    return { key: `making ${m.refs[0]} ${m.process} ${f.rule} ${i}`, title: names(m.refs), value: m.name, text: f.text,
      refs: m.refs, highlight: paint(faces.length ? faces : m.refs, FIRST), many: m.findings.length };
  })).sort((a, b) => b.many - a.many);
  const strong = [...strength].sort((a, b) => a.ok - b.ok || (a.safety ?? -1) - (b.safety ?? -1)).map(s => {
    // The numbers are null when it could not be solved; the notes then say why.
    const solved = s.safety != null;
    const hz = v => `${num(v, v < 10 ? 2 : 1)} Hz`;
    const modes = s.frequency == null ? '' : `, ${s.buckling == null ? 'no buckling' : `buckles at ${num(s.buckling, 2)} times the loads`}, ${hz(s.frequency)}${s.above == null ? '' : ` of ${num(s.above, 3)} Hz needed`}`;
    // The row's value is what fails first, or else the safety factor.
    const value = !solved ? 'Not solved' : s.buckling != null && s.buckling < s.needs && s.buckling < s.safety ? `Buckles ${num(s.buckling, 2)}×`
      : s.safety >= s.needs && s.above != null && s.frequency < s.above ? hz(s.frequency) : `Safety ${num(s.safety, 1)}`;
    return {
      key: `strength ${s.refs.join()}`, title: names(s.refs), value, bad: !s.ok,
      text: solved ? `${s.ok ? 'Passes' : 'Fails'}: needs ${num(s.needs, 1)}, ${num(s.stress, 1)} MPa, bends ${words(length(s.deflection))}${s.limit == null ? '' : ` of ${words(length(s.limit))} allowed`}${modes}`
        : s.notes?.[0] ?? 'Could not be solved.',
      more: solved ? s.notes ?? [] : [], refs: s.refs, highlight: paint(s.refs, s.ok ? SECOND : FIRST), stress: solved && s.field ? s.refs[0] : null,
    };
  });
  const weak = strong.filter(s => s.bad).length;
  const heavy = limited(limits), over = heavy.filter(s => s.bad).length;
  return {
    things: clashes.length + moving.length + lone.length + made.length + weak + over,
    groups: [
      { title: 'Mass limits', count: over ? `${num(over)} of ${num(heavy.length)} over` : num(heavy.length), entries: heavy },
      { title: 'Overlaps', count: num(clashes.length), entries: clashes, fits },
      { title: 'In motion', count: num(moving.length), entries: moving },
      { title: 'Loose parts', count: num(lone.length), entries: lone },
      { title: 'Making', count: num(made.length), entries: made },
      { title: 'Strength', count: weak ? `${num(weak)} of ${num(strong.length)} failed` : `${num(strong.length)} passed`, entries: strong },
    ].filter(g => g.entries.length || g.fits?.length),
  };
}

export const badge = state => found(state?.checks, state?.mass?.limits).things;

// ---- One finding lit up in the view ----

const KEYS = ['highlight', 'ghost', 'hidden', 'selection', 'pose', 'stress'];
let lit = null, redraw = null, unfolded = false;

// Claude can show a part's stress too: that entry counts as lit.
const isLit = entry => lit?.key === entry.key || !!app.view.stress && entry.refs.includes(app.view.stress) && !!entry.stress;

// Puts back what the finding changed, unless someone has changed it since.
function release() {
  if (!lit) {
    if (app.view.stress) app.update({ stress: null });
    return;
  }
  const { before, set, build } = lit;
  lit = null;
  // After a build the server has dropped what is gone from the view: what is left of ours is still ours.
  const pruned = (now, was) => app.state.build.shown !== build && !!now && typeof now === 'object'
    && (Array.isArray(now) ? now.every(x => was.includes(x)) : Object.entries(now).every(([k, v]) => was[k] === v));
  const ours = k => JSON.stringify(app.view[k]) === JSON.stringify(set[k]) || pruned(app.view[k], set[k]);
  app.update(Object.fromEntries(KEYS.filter(ours).map(k => [k, before[k]])));
  app.go(before.camera, null);
}

function light(entry) {
  const before = lit?.before ?? { ...Object.fromEntries(KEYS.map(k => [k, app.view[k]])), camera: structuredClone(app.viewer.cam) };
  // A ref may name a group: it stands for its parts.
  const all = app.viewer.model?.parts.map(p => p.ref) ?? [];
  const roots = entry.refs.map(r => r.split('#')[0]);
  const parts = all.filter(ref => roots.some(r => ref === r || ref.startsWith(`${r}/`)));
  if (!parts.length) return say('Those parts are not in the model now.');
  const mine = new Set(parts);
  // A stress picture makes the rest see-through by itself.
  const set = {
    highlight: entry.stress ? {} : entry.highlight,
    ghost: entry.stress ? [] : all.filter(ref => !mine.has(ref)),
    hidden: before.hidden.filter(ref => !mine.has(ref)),
    selection: [],
    pose: entry.pose ?? {},  // the other checks are of the model as built
    stress: entry.stress ?? null,
  };
  lit = { key: entry.key, before, set, build: app.state.build.shown };
  app.update({ ...set });
  app.fit(parts);
}

// Before keys.js, so that Escape first puts the view back.
document.addEventListener('keydown', e => {
  if (e.key !== 'Escape' || !(lit || app.view.stress) || !$('menu').hidden || !$('dialog').hidden
    || e.target.closest?.('input[type=search], #dockBody input, #finder')) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  release();
  redraw?.();
}, true);

// ---- The panel ----

export function checksPanel(host) {
  const outcome = el('b'), took = el('span', { className: 'small' }), bar = el('progress', { 'aria-label': 'Checking' });
  const head = el('div', { className: 'checks-head', role: 'status' }, outcome, took, bar);
  const scroller = el('div', { className: 'checks-list', role: 'listbox', tabIndex: 0, 'aria-label': 'Findings' });
  const detail = el('div', { className: 'checks-detail', 'aria-live': 'polite' });
  const root = el('div', { className: 'checks' }, head, scroller, detail);
  host.append(root);
  let rows = [], cursor = 0, drawn = null;

  const list = virtualList(scroller, ROW, () => el('div', {}), (row, i) => {
    const item = rows[i], entry = item.entry;
    row.id = `check-${i}`;
    row.className = `check-row ${item.kind}${entry?.bad ? ' bad' : ''}${entry && isLit(entry) ? ' sel' : ''}${i === cursor ? ' active' : ''}`;
    row.setAttribute('role', 'option');
    // Only the rows in view are in the page, so each says where it stands.
    row.setAttribute('aria-setsize', rows.length);
    row.setAttribute('aria-posinset', i + 1);
    row.setAttribute('aria-selected', !!entry && isLit(entry));
    row.setAttribute('aria-disabled', item.kind === 'group');
    row.removeAttribute('aria-expanded');
    if (item.kind === 'group') {
      row.title = '';
      row.replaceChildren(el('b', { textContent: item.title }), el('span', { className: 'small', textContent: item.count }));
    } else if (item.kind === 'fold') {
      row.title = '';
      row.setAttribute('aria-expanded', unfolded);
      row.replaceChildren(icon('chevron'), el('span', { textContent: 'Fits and threads' }), el('span', { className: 'small', textContent: num(item.count) }));
    } else {
      row.title = `${entry.title}\n${entry.text}`;
      row.replaceChildren(el('span', { className: 'what', textContent: entry.title }), el('span', { className: 'key-number', textContent: entry.value }),
        el('span', { className: 'why', textContent: entry.text }));
    }
  });

  const about = () => {
    const entry = rows.find(r => r.entry && isLit(r.entry))?.entry;
    detail.hidden = !entry;
    detail.replaceChildren(...entry ? [el('b', { textContent: entry.title }), ...[entry.text, ...entry.more ?? []].map(text => el('p', { textContent: text })),
      el('p', { className: 'small', textContent: 'Click it again or press Escape to go back.' })] : []);
  };
  const paint = () => {
    list.set(rows.length);
    scroller.setAttribute('aria-activedescendant', rows[cursor] ? `check-${cursor}` : '');
    about();
  };

  function activate(i) {
    const item = rows[i];
    if (!item || item.kind === 'group') return;
    cursor = i;
    if (item.kind === 'fold') { unfolded = !unfolded; drawn = null; return update(); }
    if (app.past) return say('Go back to the current model to see this.');
    if (isLit(item.entry)) release();
    else light(item.entry);
    paint();
    list.reveal(cursor);  // the details that open take room from the list
  }
  scroller.onclick = e => activate(rowIndex(e));
  scroller.onkeydown = e => {
    const page = Math.max(1, Math.floor(scroller.clientHeight / ROW) - 1);
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: page, PageUp: -page, Home: -rows.length, End: rows.length }[e.key];
    if (e.key === 'Enter' || e.key === ' ') activate(cursor);
    else if (step) {
      const way = Math.sign(step);
      let i = Math.max(0, Math.min(rows.length - 1, cursor + step));
      // Headings are passed over.
      while (rows[i]?.kind === 'group') i += i + way < 0 || i + way >= rows.length ? -way : way;
      cursor = i;
      list.reveal(cursor);
      paint();
    } else return;
    e.preventDefault();
  };

  function update() {
    const checks = app.state?.checks, running = !!checks?.running;
    // The stress picture could not be drawn, or someone else changed it.
    if (lit?.set.stress && app.view.stress !== lit.set.stress) release();
    const limits = app.state?.mass?.limits;
    const key = JSON.stringify([checks, limits, app.viewer.model?.id, !!app.past, inInches()]);
    if (key === drawn) return paint();
    drawn = key;
    const { groups, things } = found(checks, limits);
    const entries = groups.flatMap(g => [...g.entries, ...g.fits ?? []]);
    if (lit && (app.past || !entries.some(e => e.key === lit.key))) release();
    const at = rows[cursor]?.entry?.key;
    rows = groups.flatMap(g => [{ kind: 'group', title: g.title, count: g.count }, ...g.entries.map(entry => ({ kind: 'entry', entry })),
      ...g.fits?.length ? [{ kind: 'fold', count: g.fits.length }, ...unfolded ? g.fits.map(entry => ({ kind: 'entry', entry })) : []] : []]);
    const same = at ? rows.findIndex(r => r.entry?.key === at) : -1;
    cursor = same >= 0 ? same : Math.min(cursor, Math.max(0, rows.length - 1));
    if (rows[cursor]?.kind === 'group') cursor++;

    const progress = checks?.progress;
    outcome.textContent = !checks ? 'No checks yet'
      : checks.error ? `The checks could not run. ${checks.error}`
      : running ? `Checking${progress?.label ? ` ${progress.label}` : ''}`
        : things ? `${num(things)} ${things === 1 ? 'thing' : 'things'} to look at` : 'All checks passed';
    took.textContent = running ? progress ? `${num(progress.done)} of ${num(progress.total)}` : ''
      : app.past ? 'Of the current model' : checks?.seconds != null ? `${num(checks.seconds, 1)} s` : '';
    bar.hidden = !running;
    if (progress) Object.assign(bar, { max: progress.total || 1, value: progress.done });
    else bar.removeAttribute('value');
    head.classList.toggle('passed', !!checks && !running && !checks.error && !things);
    scroller.hidden = !rows.length;
    let none = root.querySelector('.none');
    if (!checks) {
      none ??= el('p', { className: 'none', textContent: 'Checks run after a build. Overlaps, loose parts, and problems with making or strength show here.' });
      head.after(none);
    } else none?.remove();
    paint();
  }

  // Closing the panel or opening another puts back what this panel lit up. On a narrow window the panel
  // covers the view, so closing it is how the finding is looked at.
  const gone = new MutationObserver(() => {
    if (root.isConnected) return;
    gone.disconnect();
    redraw = null;
    if (lit && innerWidth >= 700) release();
  });
  gone.observe(host, { childList: true });
  redraw = paint;
  return update;
}
