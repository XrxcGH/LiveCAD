// Ray casting against parts: bounding boxes first, so that only a few faces are ever tested.
import * as THREE from 'three';

const local = new THREE.Ray();
const a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), hit = new THREE.Vector3();
const grown = new THREE.Box3(), onRay = new THREE.Vector3(), onEdge = new THREE.Vector3(), normal = new THREE.Vector3();

function rayFaces(mesh, ray, visit) {
  mesh.faces.forEach((face, f) => {
    if (!ray.intersectsBox(mesh.faceBoxes[f])) return;
    for (let i = face.start; i < face.start + face.count; i += 3) {
      a.fromArray(mesh.positions, mesh.index[i] * 3);
      b.fromArray(mesh.positions, mesh.index[i + 1] * 3);
      c.fromArray(mesh.positions, mesh.index[i + 2] * 3);
      if (!ray.intersectTriangle(a, b, c, false, hit)) continue;
      // Triangles are wound to face out, so a normal along the ray is the inside of the solid.
      visit(f, hit.distanceTo(ray.origin), hit, THREE.Triangle.getNormal(a, b, c, normal).dot(ray.direction) > 0);
    }
  });
}

// World ray against the parts: face hits and, within tolerance(t) mm, edge hits.
// `point` on a hit is in the model's own place, without explode or moves.
export function cast(parts, ray, keep, tolerance) {
  const faces = [], edges = [];
  for (const part of parts) {
    if (!part.visible || part.ghost) continue;
    const reach = tolerance ? tolerance(ray.origin.distanceTo(part.center)) * 2 : 0;
    if (!ray.intersectsBox(grown.copy(part.worldBox).expandByScalar(reach))) continue;
    local.copy(ray).applyMatrix4(part.inverse);
    const mesh = part.mesh;
    const found = (kind, index, t, p, extra) => ({ part, kind, index, t, ...extra, point: p.clone().applyMatrix4(part.base).toArray() });
    const shown = p => keep(p.clone().applyMatrix4(part.world));
    rayFaces(mesh, local, (f, t, p, inside) => { if (shown(p)) faces.push(found('face', f, t, p, { inside })); });
    if (!tolerance) continue;
    mesh.edges.forEach((edge, e) => {
      const box = mesh.edgeBoxes[e];
      const within = tolerance(local.origin.distanceTo(box.getCenter(a)) + box.getSize(b).length() / 2);
      if (!local.intersectsBox(grown.copy(box).expandByScalar(within))) return;
      let best = null;
      for (let i = edge.start; i < edge.start + edge.count; i += 6) {
        a.fromArray(mesh.lines, i);
        b.fromArray(mesh.lines, i + 3);
        const d = Math.sqrt(local.distanceSqToSegment(a, b, onRay, onEdge));
        const t = onRay.distanceTo(local.origin), off = d / tolerance(t);
        if (off <= 1 && (!best || off < best.off) && shown(onEdge)) best = found('edge', e, t, onEdge, { off });
      }
      if (best) edges.push(best);
    });
  }
  faces.sort((x, y) => x.t - y.t);
  return { faces, edges };
}
