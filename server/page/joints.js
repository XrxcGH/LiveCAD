// Joints: where each one puts the parts that hang on it. The same math as server/cad_motion.py.
import * as THREE from 'three';

const given = (pose, name) => Object.hasOwn(pose ?? {}, name) ? pose[name] : 0;
export const isPosed = pose => Object.values(pose ?? {}).some(Boolean);

// Degrees or mm. A joint that follows another has no value of its own.
export function valueOf(joints, name, pose) {
  const { follows } = joints.get(name);
  return follows ? follows[1] * valueOf(joints, follows[0], pose) : given(pose, name);
}

function motion({ kind, point, direction }, value) {
  const d = new THREE.Vector3(...direction);
  if (kind === 'slide') return new THREE.Matrix4().makeTranslation(...d.multiplyScalar(value));
  const turn = new THREE.Matrix4().makeRotationAxis(d, value * Math.PI / 180), p = new THREE.Vector3(...point);
  return turn.setPosition(p.clone().sub(p.clone().applyMatrix4(turn)));
}

// joint name -> what to multiply the place of its parts with, as built. Empty when nothing is moved.
export function placesOf(joints, pose) {
  const places = new Map();
  const place = name => {
    if (!places.has(name)) {
      const joint = joints.get(name), own = motion(joint, valueOf(joints, name, pose));
      places.set(name, joint.on ? place(joint.on).clone().multiply(own) : own);
    }
    return places.get(name);
  };
  if (isPosed(pose)) for (const name of joints.keys()) place(name);
  return places;
}
