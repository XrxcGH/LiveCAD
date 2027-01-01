// A hand on a part that a joint moves: the joint takes the value that brings the grabbed point nearest to the pointer.
import { dialogId } from './ui.js';
import { app } from './store.js';
import { leaderOf, valueOf } from './joints.js';
import { clamp, halt, moveJoint, reachOf } from './motionui.js';

// Downhill from where it is: steps double while they help, turn and halve when not.
function downhill(miss, value, range) {
  let best = miss(value), step = 0.01;
  for (let n = 0; n < 80 && Math.abs(step) > 1e-3; n++) {
    const next = clamp(value + step, range), there = miss(next);
    if (there < best - 1e-9) { value = next; best = there; step *= 2; } else step *= -0.5;
  }
  return value;
}

// The value that brings the point nearest to the pointer. `at` tells where the point then is on the screen, as { x, y }
// from the pointer, and `turn` is from `turnOf`. From where the joint is, or else from a few values across its reach:
// seen from some sides the point first moves away.
export function nearest(at, value, range, turn) {
  value = clamp(value, range);
  const far = p => Math.hypot(p.x, p.y), miss = v => far(at(v)), near = downhill(miss, value, range), left = miss(near);
  if (left < 1) return near;
  // Once round at most, about where it is.
  const way = Math.min(range[1] - range[0], turn), low = clamp(value - way / 2, [range[0], range[1] - way]);
  const tries = Array.from({ length: 7 }, (_, n) => low + way * (n + 0.5) / 7), spots = tries.map(at), misses = spots.map(far);
  // Seen along its line, the point hardly moves on the screen, and no value is really nearer.
  if (Math.max(...spots.map(({ x, y }) => far({ x: x - spots[0].x, y: y - spots[0].y }))) < 4) return value;
  const least = Math.min(...misses), other = downhill(miss, tries[misses.indexOf(least)], range);
  // The farther it is, the more it has to gain, up to a quarter: of two that are about as good, the part stays at the
  // one where it is.
  return left - miss(other) > (Math.max(...misses) - least) * Math.min(0.5, 1.5 * Math.abs(other - near) / turn) ** 2 ? other : near;
}

// How far a joint with this range goes until a part on `own`, the joint itself or one that follows it at another speed,
// has been everywhere: once round, or the whole way of a slide.
export function turnOf(joints, own, range) {
  const way = range[1] - range[0];
  if (joints.get(own).kind === 'slide' && way < Infinity) return way;
  return 360 / Math.abs(valueOf(joints, own, { [leaderOf(joints, own)]: 1 }));
}

// The joint that moves this part, { part, name, joint }, or null.
export function jointOf(ref) {
  const { model } = app.viewer, part = model?.byRef.get(ref);
  // While the history plays, a part that leaves is still here when its joint is gone.
  if (!model?.joints.has(part?.info.joint)) return null;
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
      const at = value => {
        const spot = viewer.landing(hit.point, part, { ...app.view.pose, [name]: value });
        return { x: spot.x - x, y: spot.y - y };
      };
      const range = reachOf(joint), value = nearest(at, now, range, turnOf(joints, part.info.joint, range));
      // At a limit nothing changes, but the last try has moved the part.
      if (value === valueOf(joints, name, app.view.pose)) at(value);
      else moveJoint(name, value);
    },
    back() {
      const found = jointOf(ref); // also while a newer build is on its way
      if (found && was !== null) moveJoint(found.name, clamp(was, reachOf(found.joint)));
    },
  };
}
