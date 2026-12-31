// The view cube: a cube with rounded edges in which every face, edge and corner is a button, and the three axes.
import { basis, vec, look, orbit, roll } from './camera.js';
import { svg } from './icons.js';
import { iconButton, menuButton, $ } from './ui.js';
import { app } from './store.js';
import { displayItems } from './menus.js';

// name, normal, and the directions right and down on the face
const FACES = [
  ['Front', [0, -1, 0], [1, 0, 0], [0, 0, -1]], ['Back', [0, 1, 0], [-1, 0, 0], [0, 0, -1]],
  ['Right', [1, 0, 0], [0, 1, 0], [0, 0, -1]], ['Left', [-1, 0, 0], [0, -1, 0], [0, 0, -1]],
  ['Top', [0, 0, 1], [1, 0, 0], [0, -1, 0]], ['Bottom', [0, 0, -1], [1, 0, 0], [0, 1, 0]],
];
const HALF = 26, FLAT = 0.74; // half its size in pixels, and how much of a side is flat
const AXES = [['X', [1, 0, 0]], ['Y', [0, 1, 0]], ['Z', [0, 0, 1]]];

export function createCube(host, onPick) {
  const drawing = svg('svg', { viewBox: '-66 -66 132 132', class: 'cube' });
  const frame = svg('g'), plates = svg('g'), axes = () => svg('g', { class: 'axes', 'aria-hidden': 'true' }), behind = axes(), before = axes();
  drawing.append(behind, frame, plates, before);
  host.append(drawing);

  function press(node, dir) {
    const names = FACES.filter(f => f[1].some((v, k) => v && v === Math.sign(dir[k]))).map(f => f[0].toLowerCase()).join(' ');
    node.setAttribute('role', 'button');
    node.setAttribute('aria-label', `View from ${names}`);
    node.append(svg('title', {}, names));
    node.addEventListener('click', () => onPick(dir, !dir[0] && !dir[1] ? [0, dir[2], 0] : [0, 0, 1]));
    node.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); node.dispatchEvent(new MouseEvent('click')); } });
  }

  // Edges and corners: one flat piece each between the sides that meet there.
  const pieces = [];
  for (let x = -1; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = -1; z <= 1; z++) {
    const dir = [x, y, z], used = [0, 1, 2].filter(k => dir[k]);
    if (used.length < 2) continue;
    // On each side it touches, the piece ends where the flat part of that side begins.
    const on = k => dir.map((v, i) => i === k ? v : v * FLAT);
    let points = used.map(on);
    if (used.length === 2) {
      const free = [0, 1, 2].find(k => !dir[k]), at = (p, s) => p.map((v, i) => i === free ? s * FLAT : v);
      points = [at(points[0], -1), at(points[0], 1), at(points[1], 1), at(points[1], -1)];
    }
    const node = svg('polygon', { class: 'piece', tabindex: -1 });
    press(node, dir);
    frame.append(node);
    pieces.push({ node, n: vec(dir).normalize(), points: points.map(vec) });
  }
  const sides = FACES.map(([name, n, a, d]) => {
    const text = svg('text', { 'text-anchor': 'middle', 'dominant-baseline': 'central', 'font-size': 0.44 }, name);
    const node = svg('g', { class: 'side', tabindex: 0 }, svg('rect', { x: -FLAT - 0.06, y: -FLAT - 0.06, width: 2 * FLAT + 0.12, height: 2 * FLAT + 0.12, rx: 0.2 }), text);
    press(node, n);
    plates.append(node);
    return { node, n: vec(n), a: vec(a), d: vec(d) };
  });
  // They start at the corner left, front and below, just outside of the cube.
  const corner = vec([-1.14, -1.14, -1.14]);
  const lines = AXES.map(([name, d]) => {
    const line = svg('line', { class: `axis ${name}` }), text = svg('text', { class: `axis ${name}`, 'text-anchor': 'middle', 'dominant-baseline': 'central' }, name);
    behind.append(line, text);
    return { line, text, beside: AXES.filter(a => a[0] !== name).map(a => vec(a[1])), shown: false, end: corner.clone().addScaledVector(vec(d), 2.7), label: corner.clone().addScaledVector(vec(d), 3.05) };
  });

  // Light falls from the upper left, as on the model.
  const shade = (node, [x, y, z]) => node.style.setProperty('--lit', `${Math.round(Math.max(0, Math.min(1, 0.5 + 0.32 * z - 0.3 * y - 0.2 * x)) * 100)}%`);
  return cam => {
    const { f, r, u } = basis(cam);
    const screen = v => [v.dot(r), -v.dot(u), -v.dot(f)];
    for (const { node, n, points } of pieces) {
      const s = screen(n);
      node.style.display = s[2] < 0.02 ? 'none' : '';
      if (s[2] < 0.02) continue;
      node.setAttribute('points', points.map(p => screen(p).slice(0, 2).map(v => (v * HALF).toFixed(1)).join()).join(' '));
      shade(node, s);
    }
    for (const { node, n, a, d } of sides) {
      const [across, down, out] = [a, d, n].map(screen);
      node.style.display = out[2] < 0.04 ? 'none' : '';
      node.setAttribute('transform', `matrix(${[across[0], across[1], down[0], down[1], out[0], out[1]].map(v => (v * HALF).toFixed(3)).join()})`);
      shade(node, out);
    }
    const from = screen(corner);
    for (const axis of lines) {
      const { line, text, end, label } = axis, to = screen(end), at = screen(label);
      line.setAttribute('x1', from[0] * HALF); line.setAttribute('y1', from[1] * HALF);
      line.setAttribute('x2', to[0] * HALF); line.setAttribute('y2', to[1] * HALF);
      text.setAttribute('x', at[0] * HALF); text.setAttribute('y', at[1] * HALF);
      // An axis runs along an edge: it is in front of the cube when one of the two sides that meet there faces the camera.
      const shown = axis.beside.some(v => screen(v)[2] < 0);
      if (shown !== axis.shown) { axis.shown = shown; (shown ? before : behind).append(line, text); }
    }
  };
}

export function initNavigator() {
  const host = $('cube');
  const cube = createCube(host, (dir, up) => app.go(look(app.viewer.cam, dir, up)));
  const turn = (name, label, to) => host.append(iconButton(name, label, () => app.go(to(app.viewer.cam)), `turn ${name}`));
  turn('up', 'Rotate up', c => orbit(c, 0, 15));
  turn('down', 'Rotate down', c => orbit(c, 0, -15));
  turn('left', 'Rotate left', c => orbit(c, -15, 0));
  turn('right', 'Rotate right', c => orbit(c, 15, 0));
  turn('rollLeft', 'Roll counterclockwise', c => roll(c, 15));
  turn('rollRight', 'Roll clockwise', c => roll(c, -15));
  const display = menuButton('display', 'Display and views', displayItems);
  display.id = 'viewButton';
  $('navigator').append(display);
  return cube;
}
