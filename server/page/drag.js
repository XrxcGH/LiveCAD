// A hand on a part that a joint moves: the joint takes the value that brings the grabbed point nearest to the pointer.
import { dialogId } from './ui.js';
import { app } from './store.js';
import { leaderOf, valueOf } from './joints.js';
import { clamp, halt, moveJoint, reachOf } from './motionui.js';

// Downhill from where it is: steps double while they help, turn and halve when not.
export function nearest(off, value, range) {
  value = clamp(value, range);
  let best = off(value), step = 0.01;
  for (let n = 0; n < 80 && Math.abs(step) > 1e-3; n++) {
    const next = clamp(value + step, range), there = off(next);
    if (there < best - 1e-9) { value = next; best = there; step *= 2; } else step *= -0.5;
  }
  return value;
}

// The joint that moves this part, { part, name, joint }, or null.
export function jointOf(ref) {
  const { model } = app.viewer, part = model?.byRef.get(ref);
  if (!part?.info.joint) return null;
  const name = leaderOf(model.joints, part.info.joint);
  return { part, name, joint: model.joints.get(name) };
}

// The same while a hand can move it. Not while a newer build is on its way, which may have other limits, while a
// simulation has moved the whole machine away from where it is built, or while another tool has the pointer.
export function movable(ref) {
  const { model, placed } = app.viewer;
  if (app.past || app.view.compare > 0 || placed?.base || model?.id !== app.state?.build.shown) return null;
  return app.placing || ['measure', 'move'].includes(dialogId()) ? null : jointOf(ref);
}

// What a left press at this point starts: 'orbit' on empty space, null on a part that stays, or a part in the hand.
export function grab([x, y]) {
  const { viewer } = app, hit = viewer.pick(x, y, 'face')[0];
  if (!hit) return 'orbit';
  const { ref } = hit.part;
  if (!movable(ref)) return null;
  let was = null;
  return {
    // The part is looked up at every step: Claude may build again meanwhile.
    to([x, y]) {
      const found = movable(ref);
      if (!found) return;
      const { part, name, joint } = found, { joints } = viewer.model, now = valueOf(joints, name, (viewer.placed ?? app.view).pose);
      if (was === null) { halt(); was = valueOf(joints, name, app.view.pose); }
      const off = value => {
        const at = viewer.landing(hit.point, part, { ...app.view.pose, [name]: value });
        return (at.x - x) ** 2 + (at.y - y) ** 2;
      };
      const value = nearest(off, now, reachOf(joint));
      // At a limit nothing changes, but the last try has moved the part.
      if (value === valueOf(joints, name, app.view.pose)) off(value);
      else moveJoint(name, value);
    },
    back() {
      const found = jointOf(ref); // also while a newer build is on its way
      if (found && was !== null) moveJoint(found.name, clamp(was, reachOf(found.joint)));
    },
  };
}
