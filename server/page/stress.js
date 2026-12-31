// A part in the colors of its stress, drawn on its own over the see-through rest, with a legend.
import * as THREE from 'three';
import { api } from './net.js';
import { el } from './ui.js';
import { length, words, num } from './units.js';

// Matplotlib's viridis at ten even steps: equal steps look equal, also to color-blind people.
const VIRIDIS = ['#440154', '#482878', '#3e4989', '#31688e', '#26828e', '#1f9e89', '#35b779', '#6ece58', '#b5de2b', '#fde725'];
const RGB = VIRIDIS.map(hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)));
const colorAt = t => {
  const x = Math.min(1, Math.max(0, t)) * (RGB.length - 1), i = Math.min(Math.floor(x), RGB.length - 2);
  return RGB[i].map((v, k) => Math.round(v + (RGB[i + 1][k] - v) * (x - i)));
};

let on = null, ticket = 0;

// The largest of 1, 2, 5, 10, 20 … that keeps the bend within a twentieth of the part's size; never below 1.
function exaggeration(across, bend) {
  const most = bend > 0 ? across / 20 / bend : 1;
  if (!(most > 1)) return 1;
  const step = 10 ** Math.floor(Math.log10(most));
  return step * (most >= 5 * step ? 5 : most >= 2 * step ? 2 : 1);
}

// `part`: a ref or a part, or several that the result is for. `field`: an entry of state.checks.strength.
// `scale`: how many times the bend is drawn; 0 not bent, left out to choose one.
export async function showStress(viewer, part, field, scale) {
  clearStress(viewer);
  const mine = ++ticket;
  const buffer = await (await api(`field?key=${encodeURIComponent(field.field)}`)).arrayBuffer();
  if (mine !== ticket) return;
  const parts = [part].flat().map(p => viewer.model?.byRef.get(p.ref ?? p)).filter(Boolean);
  if (!parts.length) throw new Error('That part is not in the model now.');
  const { mesh } = parts[0];
  // The surface as it was solved, in the part's own coordinates: the display mesh has no corners inside a flat face.
  const [count, sides] = new Uint32Array(buffer, 0, 2), data = new Float32Array(buffer, 8, count * 7);
  const home = new Float32Array(count * 3), moved = new Float32Array(count * 3), stress = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    home.set(data.subarray(i * 7, i * 7 + 3), i * 3);
    stress[i] = data[i * 7 + 3];
    moved.set(data.subarray(i * 7 + 4, i * 7 + 7), i * 3);
  }
  const factor = scale ?? exaggeration(mesh.across, field.deflection);

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(home.slice(), 3));
  geometry.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(count * 2).fill(0.5), 2));
  geometry.setIndex(new THREE.BufferAttribute(new Uint32Array(buffer, 8 + count * 28, sides * 3), 1));
  const texels = new Uint8Array(256 * 4);
  for (let i = 0; i < 256; i++) texels.set([...colorAt(i / 255), 255], i * 4);
  const map = new THREE.DataTexture(texels, 256, 1);
  Object.assign(map, { colorSpace: THREE.SRGBColorSpace, magFilter: THREE.LinearFilter, minFilter: THREE.LinearFilter, needsUpdate: true });
  // The color comes from the value at each pixel, not from blending the colors of the corners.
  const paint = new THREE.MeshBasicMaterial({ map, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
  const ink = new THREE.LineBasicMaterial({ color: '#14101c' });
  const group = new THREE.Group();
  for (const p of parts.filter(p => p.mesh.hash === mesh.hash)) {
    const surface = new THREE.Mesh(geometry, paint), edges = new THREE.LineSegments(new THREE.BufferGeometry(), ink);
    surface.matrixAutoUpdate = edges.matrixAutoUpdate = false;
    surface.userData.ref = p.ref;
    group.add(surface, edges);
  }
  const shown = new Set(group.children.map(o => o.userData.ref).filter(Boolean));

  function shape(times) {
    const position = geometry.getAttribute('position');
    for (let i = 0; i < count * 3; i++) position.array[i] = home[i] + moved[i] * times;
    position.needsUpdate = true;
    geometry.computeBoundingSphere();
    const outline = new THREE.EdgesGeometry(geometry, 30);
    let old = null;
    for (const o of group.children) if (o.isLineSegments) { old = o.geometry; o.geometry = outline; }
    old?.dispose();
    viewer.request();
  }

  function color(top) {
    const uv = geometry.getAttribute('uv');
    for (let i = 0; i < count; i++) uv.setX(i, (Math.min(1, stress[i] / (top || 1)) * 255 + 0.5) / 256);
    uv.needsUpdate = true;
    viewer.request();
  }

  // The batched drawing hides these parts and shows the rest see-through, for as long as this lasts.
  const apply = viewer.apply, plane = new THREE.Plane();
  const wrapped = view => {
    const real = view.of ?? view;
    const now = viewer.model?.byRef;
    group.visible = [...shown].every(ref => now?.get(ref)?.mesh.hash === mesh.hash);
    if (!group.visible) return apply(real);
    apply({ ...real, of: real, hidden: [...real.hidden, ...shown], ghost: viewer.model.parts.map(p => p.ref).filter(ref => !shown.has(ref)) });
    const clip = [];
    if (real.section) {
      const { axis, offset, flip } = real.section;
      plane.normal.set(0, 0, 0)[axis] = flip ? 1 : -1;
      plane.constant = flip ? -offset : offset;
      clip.push(plane);
    }
    for (const material of [paint, ink]) {
      if ((material.clippingPlanes?.length ?? 0) !== clip.length) material.needsUpdate = true;
      material.clippingPlanes = clip;
    }
    let at = null;
    for (const o of group.children) {
      if (o.userData.ref) at = now.get(o.userData.ref);
      o.matrix.copy(at.world);
      o.matrixWorldNeedsUpdate = true;
      o.visible = !real.hidden.includes(at.ref);
    }
    // Drawn here instead of in the batches, but still there to click, select, and fit.
    for (const ref of shown) now.get(ref).visible = !real.hidden.includes(ref);
    viewer.overlay();
  };

  const legend = makeLegend(field, factor, color, times => shape(times));
  // viewer.helpers is emptied by the origin and planes, so this hangs on the scene itself.
  viewer.helpers.parent.add(group);
  shape(factor);
  viewer.apply = wrapped;
  on = { viewer, apply, wrapped, group, geometry, paint, ink, map, legend };
  if (viewer.view) wrapped(viewer.view);
}

export function clearStress(viewer) {
  ticket++;
  if (!on || on.viewer !== viewer) return;
  const { apply, group, geometry, paint, ink, map, legend } = on;
  on = null;
  viewer.apply = apply;
  group.removeFromParent();
  for (const o of group.children) if (o.isLineSegments) o.geometry.dispose();
  for (const thing of [geometry, paint, ink, map]) thing.dispose();
  legend.remove();
  if (viewer.view) apply(viewer.view.of ?? viewer.view);
  viewer.request();
}

function makeLegend(entry, factor, color, shape) {
  // As the finding states it: at the rim of a fixed face the picture can show more, which does not count.
  const highest = entry.stress;
  const full = Math.max(entry.yield || 0, highest) || 1;
  const ramp = el('canvas', { width: 14, height: 160, className: 'stress-ramp', 'aria-hidden': 'true' }), ticks = el('ol', { className: 'stress-ticks' });
  const draw = top => {
    const pen = ramp.getContext('2d');
    for (let y = 0; y < 160; y++) {
      pen.fillStyle = `rgb(${colorAt(1 - y / 159).join()})`;
      pen.fillRect(0, y, 14, 1);
    }
    if (entry.yield < top) {
      const y = Math.round((1 - entry.yield / top) * 159);
      pen.fillStyle = '#ffffff';
      pen.fillRect(0, y - 1, 14, 3);
      pen.fillStyle = '#b3261e';
      pen.fillRect(0, y, 14, 1);
    }
    ticks.replaceChildren(...[4, 3, 2, 1, 0].map(i => el('li', { textContent: num(top * i / 4, top < 10 ? 2 : top < 100 ? 1 : 0) })));
    color(top);
  };
  const check = (text, checked, changed) => {
    const box = el('input', { type: 'checkbox', checked, onchange: () => changed(box.checked) });
    return el('label', { className: 'check' }, box, el('span', { textContent: text }));
  };
  const fact = (label, value) => el('p', { className: 'stress-fact' }, el('span', { textContent: label }), el('b', { textContent: value }));
  const node = el('section', { className: 'stress-legend', 'aria-label': 'Stress colors' },
    el('h3', {}, 'Von Mises stress ', el('span', { className: 'u', textContent: 'MPa' })),
    el('div', { className: 'stress-scale' }, ramp, ticks),
    fact('Safety factor', `${num(entry.safety, 1)}${entry.needs ? `, needs ${num(entry.needs, 1)}` : ''}`),
    fact('Highest', `${num(highest, 1)} MPa`),
    fact('Yield', `${num(entry.yield, 1)} MPa`),
    fact('Bends', words(length(entry.deflection))),
    ...entry.frequency == null ? [] : [
      fact('Buckles at', entry.buckling == null ? 'No buckling' : `${num(entry.buckling, 2)}× the loads`),
      fact('Lowest frequency', `${num(entry.frequency, entry.frequency < 10 ? 1 : 0)} Hz`)],
    ...highest > 0 && highest < entry.yield ? [check('Colors up to the highest', false, narrow => draw(narrow ? highest : full))] : [],
    check(factor === 1 ? 'Show bent shape' : `Bent ${num(factor)}× for show`, factor > 0, bent => shape(bent ? factor || 1 : 0)));
  draw(full);
  document.getElementById('stage').append(node);
  return node;
}
