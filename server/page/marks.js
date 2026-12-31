// What a mark on the timeline means, in the window and in the film: one shape for each kind of build.
export const SHAPES = {
  opened: 'M4 0a4 4 0 1 1-8 0a4 4 0 1 1 8 0z', added: 'M-4.5 0h9M0-4.5v9', changed: 'M0-5l5 5-5 5-5-5z', removed: 'M-4.5 0h9',
  failed: 'M-3.8-3.8l7.6 7.6M3.8-3.8l-7.6 7.6', same: 'M2 0a2 2 0 1 1-4 0a2 2 0 1 1 4 0z',
};
// What a build did to the one before it.
export function kindOf({ change, path }, before) {
  if (!before || before.path !== path || !change) return 'opened';
  return change.added.length ? 'added' : change.removed.length ? 'removed' : change.changed.length ? 'changed' : 'same';
}
