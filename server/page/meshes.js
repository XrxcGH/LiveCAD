// Builds and their meshes. A mesh is fetched once per hash and shared by every copy and every build.
import * as THREE from 'three';
import { api } from './net.js';

const cache = new Map();   // hash -> mesh
const pending = new Map(); // hash -> promise

function boxes(entries, array, index) {
  const p = new THREE.Vector3();
  return entries.map(e => {
    const box = new THREE.Box3();
    for (let i = e.start; i < e.start + e.count; i += index ? 1 : 3) box.expandByPoint(p.fromArray(array, index ? index[i] * 3 : i));
    return box;
  });
}

function parse(hash, buffer) {
  const length = new DataView(buffer).getUint32(0, true);
  const json = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, length)));
  let offset = 4 + Math.ceil(length / 4) * 4;
  const take = (Type, count) => { const out = new Type(buffer, offset, count); offset += count * 4; return out; };
  const positions = take(Float32Array, json.positions), normals = take(Float32Array, json.normals);
  const lines = take(Float32Array, json.lines), index = take(Uint32Array, json.indices);
  const box = new THREE.Box3().setFromArray(positions), across = box.getSize(new THREE.Vector3()).length();
  // How much edge there is for its size: what share of the part ink covers at one pixel per mm.
  const inked = json.edges.reduce((sum, e) => sum + (e.length ?? 0), 0) / (across * across || 1);
  return { hash, json, positions, normals, lines, index, box, across, inked,
    faces: json.faces, edges: json.edges, faceBoxes: boxes(json.faces, positions, index), edgeBoxes: boxes(json.edges, lines) };
}

// Edges where two faces run smoothly into each other are drawn lighter: a factor per line vertex.
function tones(mesh) {
  const key = (array, i) => `${Math.round(array[i] * 500)} ${Math.round(array[i + 1] * 500)} ${Math.round(array[i + 2] * 500)}`;
  const wanted = new Map();
  for (const edge of mesh.edges) if (edge.count) wanted.set(key(mesh.lines, edge.start + Math.floor(edge.count / 6) * 3), []);
  for (let i = 0; i < mesh.positions.length; i += 3) wanted.get(key(mesh.positions, i))?.push(i);
  const out = new Float32Array(mesh.lines.length).fill(1);
  for (const edge of mesh.edges) {
    if (!edge.count) continue;
    const at = wanted.get(key(mesh.lines, edge.start + Math.floor(edge.count / 6) * 3));
    const n = mesh.normals;
    const smooth = at.length > 1 && at.every(i => n[i] * n[at[0]] + n[i + 1] * n[at[0] + 1] + n[i + 2] * n[at[0] + 2] > 0.985);
    if (smooth) out.fill(2.4, edge.start, edge.start + edge.count);
  }
  return out;
}

// GPU geometry is made when first drawn and freed with the mesh.
export function geometryOf(mesh) {
  if (!mesh.geometry) {
    mesh.geometry = new THREE.BufferGeometry();
    mesh.geometry.setAttribute('position', new THREE.BufferAttribute(mesh.positions, 3));
    mesh.geometry.setAttribute('normal', new THREE.BufferAttribute(mesh.normals, 3));
    mesh.geometry.setIndex(new THREE.BufferAttribute(mesh.index, 1));
    mesh.geometry.boundingBox = mesh.box;
  }
  return mesh.geometry;
}
export function lineGeometryOf(mesh) {
  if (!mesh.lineGeometry) {
    mesh.lineGeometry = new THREE.BufferGeometry();
    mesh.lineGeometry.setAttribute('position', new THREE.BufferAttribute(mesh.lines, 3));
    // For dashed edges: each segment starts its own dash.
    const distance = new Float32Array(mesh.lines.length / 3);
    const a = new THREE.Vector3(), b = new THREE.Vector3();
    for (let i = 0; i < distance.length; i += 2) distance[i + 1] = a.fromArray(mesh.lines, i * 3).distanceTo(b.fromArray(mesh.lines, i * 3 + 3));
    mesh.lineGeometry.setAttribute('lineDistance', new THREE.BufferAttribute(distance, 1));
    mesh.lineGeometry.setAttribute('color', new THREE.BufferAttribute(tones(mesh), 3));
  }
  return mesh.lineGeometry;
}

export function fetchMesh(hash) {
  if (cache.has(hash)) return cache.get(hash);
  if (!pending.has(hash)) {
    pending.set(hash, api(`mesh/${encodeURIComponent(hash)}`).then(r => r.arrayBuffer())
      .then(buffer => { const mesh = parse(hash, buffer); cache.set(hash, mesh); return mesh; })
      .finally(() => pending.delete(hash)));
  }
  return pending.get(hash);
}

function makePart(entry, mesh) {
  const base = new THREE.Matrix4();
  if (entry.matrix) base.fromArray(entry.matrix);
  const bbox = new THREE.Box3(new THREE.Vector3(...entry.bbox[0]), new THREE.Vector3(...entry.bbox[1]));
  return {
    ref: entry.ref, side: entry.side, mesh, base, bbox, center: bbox.getCenter(new THREE.Vector3()),
    // Volume, area and faces come with the mesh; where it is comes with the part.
    info: { ...mesh.json, ...entry, label: entry.label },
    pose: new THREE.Matrix4(), world: base.clone(), inverse: base.clone().invert(), worldBox: bbox.clone(),
    offset: new THREE.Vector3(), visible: true, ghost: false,
  };
}

// kind: 'model' or 'diff'. A few meshes are fetched at a time.
export async function loadBuild(kind, id) {
  const json = await (await api(`${kind}.json?b=${id}`)).json();
  const queue = [...new Set(json.parts.map(p => p.mesh))];
  const got = new Map();
  await Promise.all(Array.from({ length: 6 }, async () => {
    for (let hash; (hash = queue.pop()) !== undefined;) got.set(hash, await fetchMesh(hash));
  }));
  const parts = json.parts.map(entry => makePart(entry, got.get(entry.mesh)));
  const box = new THREE.Box3();
  parts.forEach(p => box.union(p.bbox));
  return { id: json.id, parts, box, byRef: new Map(parts.map(p => [p.ref, p])), joints: new Map((json.joints ?? []).map(j => [j.name, j])), limits: json.limits ?? [] };
}

// Forget the meshes that none of these builds uses.
export function sweep(builds) {
  const used = new Set(builds.flatMap(b => b ? b.parts.map(p => p.mesh.hash) : []));
  for (const [hash, mesh] of cache) {
    if (used.has(hash)) continue;
    mesh.geometry?.dispose();
    mesh.lineGeometry?.dispose();
    cache.delete(hash);
  }
}

// The triangles of one face as their own geometry, in mesh coordinates.
export function faceGeometry(mesh, face) {
  const out = new Float32Array(face.count * 3);
  for (let i = 0; i < face.count; i++) out.set(mesh.positions.subarray(mesh.index[face.start + i] * 3, mesh.index[face.start + i] * 3 + 3), i * 3);
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(out, 3));
  return g;
}

// The middle of a face or an edge, in mesh coordinates. That of a round face is on its axis, also when it goes only
// part of the way round.
export function centerOf(mesh, item) {
  const center = new THREE.Vector3(...item.center);
  if (item.type !== 'cylinder' || !item.count) return center;
  const i = mesh.index[item.start] * 3, axis = new THREE.Vector3(...item.axis);
  const point = new THREE.Vector3().fromArray(mesh.positions, i), normal = new THREE.Vector3().fromArray(mesh.normals, i);
  // The whole face is on the side of this point where the axis is.
  point.addScaledVector(normal, item.radius * Math.sign(center.clone().sub(point).dot(normal)));
  return point.addScaledVector(axis, center.sub(point).dot(axis));
}

// Does every mesh edge have a partner? Only a closed part can be capped where it is cut.
export function isClosed(mesh) {
  if (mesh.closed !== undefined) return mesh.closed;
  const ids = new Map(), balance = new Map();
  const welded = Array.from(mesh.index, i => {
    const key = `${mesh.positions[i * 3].toFixed(3)} ${mesh.positions[i * 3 + 1].toFixed(3)} ${mesh.positions[i * 3 + 2].toFixed(3)}`;
    if (!ids.has(key)) ids.set(key, ids.size);
    return ids.get(key);
  });
  for (let t = 0; t < welded.length; t += 3) {
    for (let k = 0; k < 3; k++) {
      const p = welded[t + k], q = welded[t + (k + 1) % 3];
      if (p === q) continue;
      const key = p < q ? p * 1e7 + q : q * 1e7 + p;
      balance.set(key, (balance.get(key) ?? 0) + (p < q ? 1 : -1));
    }
  }
  return mesh.closed = [...balance.values()].every(v => v === 0);
}
