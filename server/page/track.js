// The marks on the timeline: one per build, or a count where many builds share a place.
import { $ } from './ui.js';
import { svg } from './icons.js';
import { SHAPES } from './marks.js';

const MARK = 16, WIDE = 28, GROUP = 32, PAUSE = 10;

// Where each build goes: cells { from, to, x, w } of builds from..to. Long waits between builds
// end a group and, when there is room, leave a gap.
export function layout(times, width) {
  const n = times.length, pauses = seconds => times.map((t, i) => i > 0 && t - times[i - 1] > seconds);
  if (n * MARK <= width) {
    const gaps = pauses(600), waits = gaps.filter(Boolean).length * PAUSE, room = n * MARK + waits <= width;
    const w = Math.max(MARK, Math.min(WIDE, Math.floor((width - waits) / n)));
    let x = 0;
    return times.map((_, i) => { if (room && gaps[i]) x += PAUSE; const cell = { from: i, to: i, x, w }; x += w; return cell; });
  }
  const most = Math.ceil(n / Math.max(1, Math.floor(width / GROUP)));
  for (const seconds of [600, 3600, 86400, Infinity]) {
    const breaks = pauses(seconds), cells = [];
    let x = 0;
    for (let i = 0; i < n;) {
      let to = i;
      while (to + 1 < n && to + 1 - i < most && !breaks[to + 1]) to++;
      const w = to > i ? GROUP : MARK;
      cells.push({ from: i, to, x, w });
      x += w;
      i = to + 1;
    }
    if (x <= width || seconds === Infinity) return cells;
  }
}

const markShape = kind => svg('g', { class: `b-${kind}` }, svg('path', { d: SHAPES[kind] }));

// items: { time, kind }. `choose(i)` is asked for the build under the hand, `tell(cell items)` for the hover text.
export function createTrack({ choose, tell, zoomed }) {
  const host = $('track'), art = svg('svg', { class: 'marks', 'aria-hidden': 'true' }), tip = $('tip');
  host.prepend(art);
  let items = [], range = null, cells = [], current = -1, hot = null;
  const first = () => range?.[0] ?? 0;

  function draw() {
    const width = host.clientWidth, view = range ? items.slice(range[0], range[1] + 1) : items;
    cells = layout(view.map(i => i.time), width).map(c => ({ ...c, from: c.from + first(), to: c.to + first() }));
    art.setAttribute('width', width);
    art.replaceChildren(svg('line', { class: 'base', x1: 0, x2: width, y1: 20, y2: 20 }), ...cells.map(cell => {
      const g = svg('g', { transform: `translate(${cell.x + cell.w / 2},20)`, class: 'slot' });
      cell.node = g;
      g.append(svg('rect', { class: 'back', x: -cell.w / 2 + 0.5, y: -12, width: cell.w - 1, height: 24, rx: 2 }));
      if (cell.from === cell.to) g.append(markShape(items[cell.from].kind));
      else {
        g.append(svg('rect', { class: 'many', x: -cell.w / 2 + 2, y: -9, width: cell.w - 4, height: 18, rx: 2 }),
          svg('text', { 'text-anchor': 'middle', 'dominant-baseline': 'central', y: 0.5 }, `${cell.to - cell.from + 1}`));
        if (items.slice(cell.from, cell.to + 1).some(i => i.kind === 'failed')) g.append(svg('path', { class: 'bad', d: `M${2 - cell.w / 2 + 2} 9h${cell.w - 8}` }));
      }
      return g;
    }));
    light();
    zoomed(!!range);
  }
  function light() { for (const c of cells) { c.node.classList.toggle('now', c.from <= current && current <= c.to); c.node.classList.toggle('hot', c === hot); } }

  const cellAt = e => { const x = e.clientX - host.getBoundingClientRect().left; return cells.find(c => x >= c.x && x < c.x + c.w); };
  function hover(cell) {
    hot = cell ?? null;
    light();
    tip.hidden = !cell;
    if (!cell) return;
    tip.replaceChildren(...tell(items.slice(cell.from, cell.to + 1)));
    const box = host.getBoundingClientRect(), x = box.left + cell.x + cell.w / 2;
    tip.style.left = `${Math.max(4, Math.min(x - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 4))}px`;
    tip.style.top = `${box.top - tip.offsetHeight - 6}px`;
  }
  let held = false;
  host.onpointerdown = e => {
    if (e.button) return;
    const cell = cellAt(e);
    if (!cell) return;
    $('time').focus({ preventScroll: true });
    if (cell.from !== cell.to) { range = [cell.from, cell.to]; hover(null); draw(); return choose(cell.to); }
    held = true;
    host.setPointerCapture(e.pointerId);
    choose(cell.from);
  };
  host.onpointermove = e => {
    const cell = cellAt(e);
    if (held && cell && cell.from === cell.to && cell !== hot) choose(cell.from);
    if (cell !== hot) hover(cell);
  };
  host.onpointerup = host.onpointercancel = () => { held = false; };
  host.onpointerleave = () => { if (!held) hover(null); };
  new ResizeObserver(draw).observe(host);

  return {
    set(next) { items = next; if (range && range[1] >= items.length) range = null; draw(); },
    current(i) {
      if (i === current) return;
      current = i;
      if (range && (i < range[0] || i > range[1])) { range = null; draw(); } else light();
    },
    all() { range = null; draw(); },
  };
}
