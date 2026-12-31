// A scrolling list of equal rows that holds elements only for those in view.
import { el } from './ui.js';

export function virtualList(host, height, make, fill) {
  const inner = el('div', { className: 'vlist', role: 'presentation' });
  host.append(inner);
  let count = 0, rows = [], queued = 0;

  function draw() {
    queued = 0;
    const need = Math.ceil(host.clientHeight / height) + 6;
    while (rows.length < need) { const row = make(); rows.push(row); inner.append(row); }
    const first = Math.max(0, Math.min(Math.floor(host.scrollTop / height) - 3, count - rows.length));
    // A row keeps its element while it stays in view, so hover and transitions are not disturbed.
    rows.forEach((row, slot) => {
      const i = first + (slot - first % rows.length + rows.length) % rows.length;
      row.hidden = i >= count;
      if (row.hidden) return;
      row.style.top = `${i * height}px`;
      row.dataset.i = i;
      fill(row, i);
    });
  }
  const later = () => { queued ||= requestAnimationFrame(draw); };
  host.addEventListener('scroll', later, { passive: true });
  new ResizeObserver(later).observe(host);

  return {
    draw,
    set(n) { count = n; inner.style.height = `${n * height}px`; draw(); },
    reveal(i) {
      const top = i * height, page = host.clientHeight;
      if (top < host.scrollTop) host.scrollTop = top;
      else if (top + height > host.scrollTop + page) host.scrollTop = top + height - page;
      draw();
    },
    row: i => rows.find(r => !r.hidden && Number(r.dataset.i) === i),
  };
}
export const rowIndex = event => { const row = event.target.closest('[data-i]'); return row ? Number(row.dataset.i) : -1; };
