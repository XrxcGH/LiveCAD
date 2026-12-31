// Checks how text sits in what holds it, in pixels. Returns one line for each problem.
(() => {
  const ctx = document.createElement('canvas').getContext('2d'), found = new Map();
  const visible = el => el.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  const name = el => el.id ? `#${el.id}` : el.tagName.toLowerCase() + [...el.classList].map(c => `.${c}`).join('');
  const path = el => { const names = []; for (let e = el; e && e !== document.body && names.length < 4; e = e.parentElement) { names.unshift(name(e)); if (e.id) break; } return names.join(' > '); };
  const note = (kind, el, by, text) => { const key = `${kind} ${path(el)}`; const old = found.get(key); if (!old || Math.abs(by) > Math.abs(old.by)) found.set(key, { kind, by: +by.toFixed(1), text: text.slice(0, 40), n: (old?.n ?? 0) + 1 }); };
  const metrics = {};
  const font = s => metrics[`${s.fontWeight} ${s.fontSize} ${s.fontFamily}`] ??= (ctx.font = `${s.fontStyle} ${s.fontWeight} ${s.fontSize} ${s.fontFamily}`, (m => ({ up: m.fontBoundingBoxAscent, cap: m.actualBoundingBoxAscent }))(ctx.measureText('H')));
  // Where the capitals of a text are: from their top to the baseline. A text trimmed to its capitals ends at its baseline.
  const caps = (rect, style, el) => { const { up, cap } = font(style); const base = style.textBoxTrim === 'trim-both' ? el.getBoundingClientRect().bottom - parseFloat(style.paddingBottom) : rect.top + Math.round(up); return { top: base - cap, base, left: rect.left, right: rect.right }; };
  const texts = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const node = walk.currentNode, el = node.parentElement;
    if (!node.data.trim() || !visible(el) || el.closest('svg, script, style, sub, sup')) continue;
    const range = document.createRange(); range.selectNodeContents(node);
    const rects = [...range.getClientRects()].map(r => {
      let { left, right, top, bottom } = r;
      for (let e = el; e && e !== document.body; e = e.parentElement) if (getComputedStyle(e).overflowX !== 'visible') { const c = e.getBoundingClientRect(); left = Math.max(left, c.left); right = Math.min(right, c.right); top = Math.max(top, c.top); bottom = Math.min(bottom, c.bottom); }
      return { left, right, top, bottom, width: right - left, height: bottom - top, full: r.height };
    }).filter(r => r.width > 1 && r.height > r.full - 1);
    if (rects.length) texts.push({ el, text: node.data.trim(), rects, ...caps(rects[0], getComputedStyle(el), el) });
  }
  for (const el of document.querySelectorAll('input:not([type=checkbox], [type=range], [type=radio], [type=color]), select')) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el), left = parseFloat(s.paddingLeft);
    if (left < 6) note('narrow left padding', el, left, el.value || el.placeholder || '');
    if (el.tagName === 'INPUT' && el.scrollWidth > el.clientWidth + 1 && document.activeElement !== el) note('cut', el, el.scrollWidth - el.clientWidth, el.value);
    // Chrome draws the text of an input 1 px lower than the text beside it, so 1 px of padding may even that out.
    if (Math.abs(parseFloat(s.paddingTop) - parseFloat(s.paddingBottom)) > 1) note('uneven padding', el, parseFloat(s.paddingTop) - parseFloat(s.paddingBottom), el.value);
  }
  // The box a line of text belongs to: the nearest one that draws an edge or is a row, button, tab, or cell.
  const drawn = el => { const s = getComputedStyle(el); return ['Top', 'Bottom'].some(k => parseFloat(s[`border${k}Width`]) && s[`border${k}Color`] !== 'rgba(0, 0, 0, 0)') || (s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== getComputedStyle(el.parentElement).backgroundColor); };
  const row = el => { for (let e = el; e && e !== document.body; e = e.parentElement) { const h = e.getBoundingClientRect().height; if (h > 60) return null; if (e.matches('button, li, tr, [role=row], [role=treeitem], [role=menuitem], [role=tab], [role=option], .row, .node, header, footer') || drawn(e)) return e; } return null; };
  const rows = new Map();
  for (const t of texts) {
    const box = t.rects.length === 1 && row(t.el);
    if (!box) continue;
    (rows.get(box) ?? rows.set(box, []).get(box)).push(t);
    const r = box.getBoundingClientRect(), s = getComputedStyle(box);
    const top = r.top + parseFloat(s.borderTopWidth), bottom = r.bottom - parseFloat(s.borderBottomWidth);
    const off = (t.top - top) - (bottom - t.base); // above minus below
    const lines = texts.filter(o => box.contains(o.el) && Math.abs(o.base - t.base) > 4).length;
    // Two sizes on one baseline cannot both be centered: the larger one counts.
    const larger = texts.some(o => box.contains(o.el) && Math.abs(o.base - t.base) <= 0.6 && o.top < t.top - 0.5);
    if (!lines && !larger && Math.abs(off) > 2.4) note('not centered (above minus below)', t.el, off, t.text);
    if (box.matches('button, [role=tab]') && s.textAlign === 'center' && box.textContent.trim() === t.text && !box.querySelector('svg') && !(s.display.includes('flex') && s.justifyContent !== 'center')) {
      const side = (t.left - r.left) - (r.right - t.right);
      if (Math.abs(side) > 2) note('not centered sideways', t.el, side, t.text);
    }
    if (drawn(box)) { const gap = Math.min(t.left - r.left, r.right - t.right); if (gap < 5 && r.width > 30) note('close to an edge', t.el, gap, t.text); }
  }
  for (const [box, list] of rows) for (const t of list) {
    const other = list.find(o => o !== t && Math.abs(o.base - t.base) > 0.6 && Math.abs(o.base - t.base) < 5);
    if (other) note('baselines differ', t.el, other.base - t.base, `${t.text} / ${other.text}`);
    for (const svg of box.querySelectorAll('svg')) { const v = svg.getBoundingClientRect(); if (!v.height || !visible(svg) || v.height > 40) continue;
      const by = (v.top + v.bottom) / 2 - (t.top + t.base) / 2; if (Math.abs(by) > 1.6) note('icon and text not level', t.el, by, t.text); }
  }
  for (const t of texts) {
    const s = getComputedStyle(t.el);
    if (t.el.scrollWidth > t.el.clientWidth + 1 && t.el.clientWidth && s.overflowX !== 'visible' && s.textOverflow !== 'ellipsis') note('cut without dots', t.el, t.el.scrollWidth - t.el.clientWidth, t.text);
    if (t.el.scrollWidth > t.el.clientWidth + 1 && t.el.clientWidth && s.textOverflow === 'ellipsis' && !t.el.closest('[title], [data-tip], [aria-label]')) note('shortened without a tooltip', t.el, t.el.scrollWidth - t.el.clientWidth, t.text);
    for (const o of texts) if (o !== t && o.el !== t.el && !t.el.contains(o.el) && !o.el.contains(t.el)) for (const a of t.rects) for (const b of o.rects) {
      const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (w > 1 && h > 5 && t.el.closest('dialog, [role=dialog], [role=menu], .panel, .menu') === o.el.closest('dialog, [role=dialog], [role=menu], .panel, .menu')) note('texts overlap', t.el, w, `${t.text} / ${o.text}`);
    }
  }
  return [...found].map(([key, f]) => `${key}: ${f.by} px, "${f.text}"${f.n > 1 ? ` and ${f.n - 1} more` : ''}`);
})()
