// The camera is kept in the protocol's own form: { position, target, up, height, projection }.
import { Vector3, Quaternion, Matrix4 } from 'three';

export const VIEWS = {
  iso: [[1, -1, 1], [0, 0, 1]], front: [[0, -1, 0], [0, 0, 1]], back: [[0, 1, 0], [0, 0, 1]],
  left: [[-1, 0, 0], [0, 0, 1]], right: [[1, 0, 0], [0, 0, 1]],
  top: [[0, 0, 1], [0, 1, 0]], bottom: [[0, 0, -1], [0, -1, 0]],
};
const Z = new Vector3(0, 0, 1);
const DEG = Math.PI / 180;
export const vec = a => new Vector3().fromArray(a);

export function basis(cam) {
  const f = vec(cam.target).sub(vec(cam.position)).normalize();
  const r = new Vector3().crossVectors(f, vec(cam.up));
  if (r.lengthSq() < 1e-9) r.crossVectors(f, Math.abs(f.z) < 0.9 ? Z : new Vector3(0, 1, 0));
  r.normalize();
  return { f, r, u: new Vector3().crossVectors(r, f) };
}

function make(cam, target, offset, up, height = cam.height) {
  return { position: target.clone().add(offset).toArray(), target: target.toArray(), up: up.toArray(), height, projection: cam.projection };
}
const offsetOf = cam => vec(cam.position).sub(vec(cam.target));

// yaw > 0 moves the camera to the right, lift > 0 moves it up; degrees.
export function orbit(cam, yaw, lift) {
  const { r, u } = basis(cam);
  const offset = offsetOf(cam);
  const elevation = Math.asin(Math.max(-1, Math.min(1, offset.z / offset.length()))) / DEG;
  const step = Math.max(-90, Math.min(90, elevation + lift)) - elevation;
  const q = new Quaternion().setFromAxisAngle(Z, yaw * DEG)
    .multiply(new Quaternion().setFromAxisAngle(r, -step * DEG));
  return make(cam, vec(cam.target), offset.applyQuaternion(q), u.applyQuaternion(q));
}

// Turn the picture about the line of sight; degrees, anticlockwise.
export function roll(cam, degrees) {
  const { f, u } = basis(cam);
  return make(cam, vec(cam.target), offsetOf(cam), u.applyAxisAngle(f, -degrees * DEG));
}

// dx, dy in mm along the screen: the picture follows the hand.
export function pan(cam, dx, dy) {
  const { r, u } = basis(cam);
  return make(cam, vec(cam.target).addScaledVector(r, -dx).addScaledVector(u, dy), offsetOf(cam), u);
}

// Scale the height by factor, keeping the point (nx, ny) mm right and up of the center where it is.
export function zoom(cam, factor, nx = 0, ny = 0) {
  const { r, u } = basis(cam);
  const target = vec(cam.target).addScaledVector(r, nx * (1 - factor)).addScaledVector(u, ny * (1 - factor));
  return make(cam, target, offsetOf(cam).multiplyScalar(factor), u, Math.max(1e-3, cam.height * factor));
}

export function look(cam, dir, up) {
  const offset = vec(dir).normalize().multiplyScalar(offsetOf(cam).length() || cam.height * 4);
  return make(cam, vec(cam.target), offset, vec(up));
}

// Center the box and size the view to it, keeping the direction of view.
export function frame(cam, box, aspect) {
  if (box.isEmpty()) return cam;
  const { r, u } = basis(cam);
  const center = box.getCenter(new Vector3());
  let w = 0, h = 0;
  for (let i = 0; i < 8; i++) {
    const p = new Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z).sub(center);
    w = Math.max(w, Math.abs(p.dot(r)) * 2);
    h = Math.max(h, Math.abs(p.dot(u)) * 2);
  }
  const height = Math.max(h, w / aspect, 1e-3) * 1.25;
  const radius = box.getSize(new Vector3()).length();
  return make(cam, center, offsetOf(cam).setLength(Math.max(height, radius) * 2), u, height);
}

export function between(a, b, t) {
  const quat = c => { const { f, r, u } = basis(c); return new Quaternion().setFromRotationMatrix(new Matrix4().makeBasis(r, u, f.negate())); };
  const q = quat(a).slerp(quat(b), t);
  const target = vec(a.target).lerp(vec(b.target), t);
  const dist = offsetOf(a).length() * (1 - t) + offsetOf(b).length() * t;
  return make(b, target, new Vector3(0, 0, dist).applyQuaternion(q), new Vector3(0, 1, 0).applyQuaternion(q),
    a.height * (b.height / a.height) ** t);
}
