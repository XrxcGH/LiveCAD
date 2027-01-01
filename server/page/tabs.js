// The tabs at the bottom: the whole model, then one per top-level sub-assembly, shown alone.
import { $, el, button, menuUnder, setIcon } from './ui.js';
import { icon } from './icons.js';
import { num } from './units.js';
import { app } from './store.js';
import { nested } from './tree.js';
import { nameOf, shownName } from './refs.js';

let tabs = [], current = null, chosen = null, hid = [], before = [], drawn = '';  // hid: what the chosen tab last kept hidden

const refsOf = node => node.kids.size ? [...node.kids.values()].flatMap(refsOf) : [node.ref];

// The parts changed: find the sub-assemblies again, and keep a tab's others hidden when new parts came.
export function buildTabs() {
  let top = nested(app.viewer.model?.parts ?? []);
  while (top.kids.size === 1 && [...top.kids.values()][0].kids.size) top = [...top.kids.values()][0];
  tabs = [...top.kids.values()].filter(n => n.kids.size).map(n => ({ label: shownName(n.label, r => top.kids.has(r)), number: nameOf(n.label).number, key: n.ref, refs: new Set(refsOf(n)) }));
  // `chosen` is the tab of the current model: an old build on screen can show another one as current.
  if (chosen && !app.past) {
    const tab = tabs.find(t => t.key === chosen);
    if (!tab) return pick(null);
    const hidden = new Set(app.view.hidden);
    // Someone showed them while an old build was on screen: the tab is over.
    if (hid.some(r => app.viewer.model.byRef.has(r) && !hidden.has(r))) chosen = null;
    else {
      const missing = outside(tab).filter(r => !hidden.has(r));
      if (missing.length) app.update({ hidden: [...app.view.hidden, ...missing] });
    }
  }
  updateTabs();
}

const outside = tab => (app.viewer.model?.parts ?? []).map(p => p.ref).filter(r => !tab.refs.has(r));

function pick(key) {
  const tab = tabs.find(t => t.key === key);
  if (!current) before = app.view.hidden;
  const known = app.viewer.model?.byRef;
  current = tab ? key : null;
  if (!app.past) chosen = current;  // a tab of an old build is not that of the model
  app.update({ hidden: tab ? outside(tab) : before.filter(r => known?.has(r)), selection: [] });
  app.fit(tab ? [...tab.refs] : []);
}

// Someone else may have shown or hidden parts: the tab follows what is really shown.
function shownTab() {
  const hidden = new Set(app.view.hidden);
  const showing = tabs.find(t => [...t.refs].some(r => !hidden.has(r)));
  return showing && outside(showing).length && outside(showing).every(r => hidden.has(r)) ? showing.key : null;
}

export function updateTabs() {
  current = shownTab();
  if (!app.past) {
    chosen = current;
    hid = current ? outside(tabs.find(t => t.key === current)) : [];
  }
  const key = `${current} ${tabs.map(t => t.key).join()}`;
  if (key === drawn) return;
  drawn = key;
  // The number tells tabs of one name apart.
  const text = t => t.number && tabs.some(o => o !== t && o.label === t.label) ? `${t.label} ${t.number}` : t.label;
  const make = (label, id, name, number) => {
    const b = button('', () => pick(id), { role: 'tab', tabIndex: current === id ? 0 : -1, title: number ? `${label}, ${number}` : label, 'aria-selected': current === id });
    b.append(icon(name), el('span', { textContent: label }));
    return b;
  };
  $('tabList').replaceChildren(make('Whole model', null, 'views'), ...tabs.map(t => make(text(t), t.key, 'assembly', t.number)));
  $('tabList').querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

export function initTabs() {
  setIcon($('bTabs'), 'menu');
  $('bTabs').onclick = () => menuUnder($('bTabs'), [{ label: 'Whole model', checked: !current, run: () => pick(null) },
    ...tabs.map(t => ({ label: `${t.label} (${num(t.refs.size)})`, checked: current === t.key, run: () => pick(t.key) }))]);
  $('tabList').onkeydown = e => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const all = [null, ...tabs.map(t => t.key)];
    pick(all[(all.indexOf(current) + step + all.length) % all.length]);
    $('tabList').querySelector('[aria-selected=true]').focus();
  };
  $('tabList').onwheel = e => { $('tabList').scrollLeft += e.deltaY; };
}
