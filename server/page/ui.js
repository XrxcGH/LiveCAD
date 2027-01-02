// Small interface parts: elements, kept settings, the one line of messages, the one menu and the one dialog.
import { icon } from './icons.js';

export const $ = id => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('aria-') || key === 'role' || key === 'list') node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children);
  return node;
}
export const button = (text, onclick, props = {}) => el('button', { type: 'button', textContent: text, onclick, ...props });

export function iconButton(name, label, onclick, className = 'tool') {
  const b = el('button', { type: 'button', className, title: label, 'aria-label': label });
  if (onclick) b.onclick = onclick;
  b.append(icon(name));
  return b;
}
export function setIcon(node, name) {
  if (node.dataset.icon === name) return;
  node.dataset.icon = name;
  node.replaceChildren(icon(name));
}

// Settings are kept in cookies, because the port changes and other storage goes by port.
export function store(key, value) {
  try {
    if (value === undefined) return decodeURIComponent(new RegExp(`(?:^|; )${key}=([^;]*)`).exec(document.cookie)?.[1] ?? '') || null;
    document.cookie = `${key}=${encodeURIComponent(value)}; path=/; max-age=31536000; SameSite=Strict`;
  } catch { /* cookies are blocked: the setting lasts until the page closes */ }
  return null;
}

// ---- The line at the bottom left of the view ----

let standing = null, said = null, timer = 0;
const more = Object.assign(document.createElement('span'), { ariaHidden: 'true' });
function showLine() {
  const line = said ?? standing;
  $('now').hidden = !line?.text;
  $('now').classList.toggle('busy', !said && !!standing?.busy);
  if (!line) return;
  // `more` is seen and not read out. The text is set only when it changes, or it would be read out again.
  const text = $('nowText');
  if (text.firstChild?.data !== line.text) text.replaceChildren(line.text, more);
  more.textContent = line.more ?? '';
}
// A short answer to what the person just did.
export function say(text, ms = 4000) {
  said = { text };
  clearTimeout(timer);
  timer = setTimeout(() => { said = null; showLine(); }, ms);
  showLine();
}
// What goes on until something else does: { text, busy } or null.
export function stand(line) { standing = line; showLine(); }

// ---- Menu ----

let opener = null;
export function closeMenu(refocus = true) {
  const menu = $('menu');
  if (menu.hidden) return false;
  menu.hidden = true;
  opener?.setAttribute?.('aria-expanded', 'false');
  if (refocus) opener?.focus?.({ preventScroll: true });
  opener = null;
  return true;
}

// items: { label, icon?, hint?, checked?, disabled?, run }, { heading } or '-'. `from` gets the focus back.
export function openMenu(x, y, items, from = document.activeElement) {
  closeMenu(false);
  const menu = $('menu');
  menu.replaceChildren(...items.map(item => {
    if (item === '-') return el('hr');
    if (item.heading) return el('div', { className: 'heading', textContent: item.heading });
    const checkable = 'checked' in item;
    const b = el('button', { type: 'button', role: checkable ? 'menuitemcheckbox' : 'menuitem', disabled: !!item.disabled, tabIndex: -1 });
    if (checkable) b.setAttribute('aria-checked', !!item.checked);
    const mark = el('span', { className: 'mark' });
    if (item.checked) mark.append(icon('check'));
    else if (item.icon) mark.append(icon(item.icon));
    b.append(mark, el('span', { textContent: item.label }), el('kbd', { textContent: item.hint ?? '' }));
    b.onclick = () => { closeMenu(); item.run(); };
    return b;
  }));
  menu.hidden = false;
  opener = from;
  from?.setAttribute?.('aria-expanded', 'true');
  menu.style.left = `${Math.max(4, Math.min(x, innerWidth - menu.offsetWidth - 4))}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - menu.offsetHeight - 4))}px`;
  menu.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
}

export function menuUnder(from, items) {
  const box = from.getBoundingClientRect();
  openMenu(box.left, box.bottom + 2, items, from);
}
export function menuButton(name, label, items, className = 'tool caret') {
  const b = iconButton(name, label, null, className);
  b.append(icon('caret'));
  b.setAttribute('aria-haspopup', 'menu');
  b.onclick = () => menuUnder(b, items());
  return b;
}

export function initMenu() {
  const menu = $('menu');
  menu.addEventListener('keydown', e => {
    const items = [...menu.querySelectorAll('button:not(:disabled)')], at = items.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[e.key];
    if (to !== undefined) items.at(to % items.length)?.focus();
    else if (e.key === 'Escape' || e.key === 'Tab') closeMenu();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  document.addEventListener('pointerdown', e => { if (!menu.contains(e.target)) closeMenu(false); }, true);
  addEventListener('resize', () => closeMenu(false));
  addEventListener('blur', () => closeMenu(false));
}

// Tabs with an underline; answers the row and a function that opens one by its number.
export function tabRow(label, tabs, changed = () => {}) {
  const open = i => {
    tabs.forEach(([, page], k) => { page.hidden = k !== i; buttons[k].setAttribute('aria-selected', k === i); buttons[k].tabIndex = k === i ? 0 : -1; });
    changed(i);
  };
  const buttons = tabs.map(([name], i) => button(name, () => open(i), { role: 'tab' }));
  const row = el('div', { className: 'tabrow', role: 'tablist', 'aria-label': label }, ...buttons);
  row.onkeydown = e => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    const i = (buttons.indexOf(document.activeElement) + step + tabs.length) % tabs.length;
    open(i);
    buttons[i].focus();
    e.preventDefault();
  };
  return { row, open };
}

// ---- Dialog ----

let current = null, place = null;
export const dialogId = () => current?.id ?? null;
// app.js answers where a dialog of this size goes: [left, top].
export const setPlacer = to => { place = to; };

// Every tool uses this one dialog. The tick keeps what was previewed, the cross and Escape
// call `cancel`. `sync` runs after each change to the shared state.
export function openDialog({ id, title, body, ok, cancel, sync, closeOnly = false, focus }) {
  closeDialog(true);
  const dialog = $('dialog');
  current = { id, ok, cancel, sync, from: document.activeElement };
  $('dialogTitle').textContent = title;
  $('dialogBody').replaceChildren(...body);
  $('dialogOk').hidden = closeOnly;
  dialog.setAttribute('aria-label', title);
  dialog.dataset.id = id;
  dialog.hidden = false;
  sync?.();
  placeDialog();
  (focus ?? $('dialogBody').querySelector('input:not([type=range]), textarea') ?? $('dialogBody').querySelector('input, button') ?? $('dialogCancel'))
    .focus({ preventScroll: true });
}
export function placeDialog() {
  const dialog = $('dialog'), [x, y] = place(dialog.offsetWidth, dialog.offsetHeight);
  dialog.style.left = `${x}px`;
  dialog.style.top = `${y}px`;
}

export function closeDialog(keep) {
  if (!current) return false;
  const { ok, cancel, from } = current;
  // A tick that returns false keeps the dialog open.
  if (keep && ok?.() === false) return true;
  const hadFocus = $('dialog').contains(document.activeElement);
  current = null;
  $('dialog').hidden = true;
  $('dialogBody').replaceChildren();
  if (!keep) cancel?.();
  if (hadFocus && from?.isConnected) from.focus({ preventScroll: true });
  return true;
}
export const syncDialog = () => current?.sync?.();

export function initDialog(changed) {
  const dialog = $('dialog'), stage = $('stage');
  $('dialogOk').append(icon('check'));
  $('dialogCancel').append(icon('cross'));
  $('dialogOk').onclick = () => { closeDialog(true); changed(); };
  $('dialogCancel').onclick = () => { closeDialog(false); changed(); };
  dialog.addEventListener('keydown', e => {
    // A dialog without a tick has nothing for Enter to keep.
    if (e.key !== 'Enter' || e.shiftKey || $('dialogOk').hidden || !e.target.matches('input, textarea')) return;
    e.preventDefault();
    closeDialog(true);
    changed();
  });
  // Its header drags it out of the way.
  dialog.firstElementChild.onpointerdown = e => {
    if (e.target.closest('button')) return;
    const dx = e.clientX - dialog.offsetLeft, dy = e.clientY - dialog.offsetTop, head = e.currentTarget;
    head.setPointerCapture(e.pointerId);
    head.onpointermove = move => {
      dialog.style.left = `${Math.max(0, Math.min(move.clientX - dx, stage.clientWidth - dialog.offsetWidth))}px`;
      dialog.style.top = `${Math.max(0, Math.min(move.clientY - dy, stage.clientHeight - 36))}px`;
    };
    head.onpointerup = head.onpointercancel = () => { head.onpointermove = null; };
  };
}
