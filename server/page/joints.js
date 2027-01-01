// Joints: where each one puts the parts that hang on it. The same math as server/cad_motion.py.
import * as THREE from 'three';

const given = (pose, name) => Object.hasOwn(pose ?? {}, name) ? pose[name] : 0;
export const isPosed = pose => Object.values(pose ?? {}).some(Boolean);

// Without limits: half a turn to each side, or `reach` mm.
export const limitsOf = (joint, reach) => joint.limits ?? (joint.kind === 'hinge' ? [-180, 180] : [-reach, reach]);

// Degrees or mm. A joint that follows another has no value of its own.
export function valueOf(joints, name, pose) {
  const { follows } = joints.get(name);
  return follows ? follows[1] * valueOf(joints, follows[0], pose) : given(pose, name);
}

// The joint at the start of the chain that this one follows; itself when it follows none.
export function leaderOf(joints, name) {
  const { follows } = joints.get(name);
  return follows ? leaderOf(joints, follows[0]) : name;
}

function motion({ kind, point, direction }, value) {
  const d = new THREE.Vector3(...direction);
  if (kind === 'slide') return new THREE.Matrix4().makeTranslation(...d.multiplyScalar(value));
  const turn = new THREE.Matrix4().makeRotationAxis(d, value * Math.PI / 180), p = new THREE.Vector3(...point);
  return turn.setPosition(p.clone().sub(p.clone().applyMatrix4(turn)));
}

// joint name -> what to multiply the place of its parts with, as built. Empty when nothing is moved.
function placesOf(joints, pose) {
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

// The same for each part, as (ref, joint) => matrix. A simulation also moves loose parts (`free`) and the whole
// machine (`base`).
export function placer(joints, { pose, free = [], base = null }) {
  const places = placesOf(joints, pose);
  if (base) for (const [name, place] of places) places.set(name, base.clone().multiply(place));
  return (ref, joint) => free.find(([r]) => within(ref, r))?.[1] ?? places.get(joint) ?? base;
}
export const within = (ref, above) => ref === above || ref.startsWith(`${above}/`);
