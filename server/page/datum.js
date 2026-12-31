// The origin and the three planes, drawn in the view when the tree shows them. Local to this page.
import * as THREE from 'three';
import { app } from './store.js';

// Named as the view cube names its sides.
export const DATUMS = [
  { id: '@origin', kind: 'origin', label: 'Origin' },
  { id: '@top', kind: 'plane', label: 'Top plane', turn: [0, 0, 0] },
  { id: '@front', kind: 'plane', label: 'Front plane', turn: [Math.PI / 2, 0, 0] },
  { id: '@right', kind: 'plane', label: 'Right plane', turn: [0, Math.PI / 2, 0] },
];
const shown = new Set();
export const datumShown = id => shown.has(id);

export function toggleDatum(id) {
  if (!shown.delete(id)) shown.add(id);
  drawDatums();
}

const line = (points, color) => new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(points.map(p => new THREE.Vector3(...p))),
  new THREE.LineBasicMaterial({ color, transparent: true, depthWrite: false }));

export function drawDatums() {
  const { helpers, model } = app.viewer;
  if (!helpers) return;
  for (const o of helpers.children) { o.geometry.dispose(); o.material.dispose(); }
  helpers.clear();
  const box = model?.box;
  // Large enough to reach past the model from the origin on every side.
  const r = box && !box.isEmpty() ? Math.max(...box.min.toArray().map(Math.abs), ...box.max.toArray().map(Math.abs)) * 1.15 : 50;
  const color = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  for (const { id, turn } of DATUMS) {
    if (!shown.has(id)) continue;
    if (!turn) {
      const s = r * 0.12;
      helpers.add(line([[-s, 0, 0], [s, 0, 0]], '#d23b3b'), line([[0, -s, 0], [0, s, 0]], '#2f9e44'), line([[0, 0, -s], [0, 0, s]], '#2f62d9'));
      continue;
    }
    const sheet = new THREE.Mesh(new THREE.PlaneGeometry(r * 2, r * 2),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.07, side: THREE.DoubleSide, depthWrite: false }));
    const rim = line([[-r, -r, 0], [r, -r, 0], [r, -r, 0], [r, r, 0], [r, r, 0], [-r, r, 0], [-r, r, 0], [-r, -r, 0]], color);
    for (const o of [sheet, rim]) { o.rotation.set(...turn); helpers.add(o); }
  }
  app.viewer.request();
}
